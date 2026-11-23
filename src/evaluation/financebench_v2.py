"""FinanceBench public replay. Physical page indices are zero-based."""

import json
from collections import defaultdict
from pathlib import Path
from tempfile import TemporaryDirectory
from time import perf_counter


from configs.financebench import (
    FINANCEBENCH_EXPECTED_DOCUMENTS, FINANCEBENCH_GITHUB_REVISION, FINANCEBENCH_LICENSE,
    P1_CORPUS_FINGERPRINT, P1_EMBEDDING_REVISION, P1_INDEX_ID, P1_RUN,
)
from src.evaluation.financebench_dataset import build_company_splits, validate_case_records
from src.retrieval.canonical_json import canonical_json_bytes, sha256_file


def _read(path: Path):
    return json.loads(path.read_bytes())


def _write_new(path: Path, data: object) -> str:
    # Hard-link a completed file so concurrent runs never replace a receipt.
    path.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=path.parent) as scratch:
        staged = Path(scratch) / "staged"
        staged.write_bytes(canonical_json_bytes(data) + b"\n")
        path.hardlink_to(staged)
    return sha256_file(path)


def prepare(source: Path, output: Path) -> str:
    manifest = _read(source / "source_manifest.json")
    if manifest["dataset"]["github_revision"] != FINANCEBENCH_GITHUB_REVISION:
        raise ValueError("Unexpected FinanceBench revision")
    filename = "financebench_open_source.jsonl"
    path = source / "source" / filename
    if sha256_file(path) != manifest["files"]["source_jsonl"]["data/" + filename]["sha256"]:
        raise ValueError("FinanceBench question file differs from the acquisition manifest")
    rows = [json.loads(line) for line in path.read_bytes().splitlines() if line.strip()]
    validate_case_records(rows)
    splits = build_company_splits(rows)
    metadata_path = source / "source" / "financebench_document_information.jsonl"
    metadata_rows = [
        json.loads(line)
        for line in metadata_path.read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]
    metadata_values: dict[str, dict[str, set[str]]] = {}
    for row in metadata_rows:
        doc_name = row["doc_name"]
        record = metadata_values.setdefault(doc_name, {
            "company": set(), "doc_type": set(), "doc_periods": set(), "gics_sector": set(),
        })
        for field in ("company", "doc_type", "gics_sector"):
            if row.get(field) is not None:
                record[field].add(str(row[field]))
        if row.get("doc_period") is not None:
            record["doc_periods"].add(str(row["doc_period"]))
    metadata = {}
    for document, values in metadata_values.items():
        if any(len(values[field]) > 1 for field in ("company", "doc_type", "gics_sector")):
            raise ValueError(f"Conflicting public document metadata for {document}")
        metadata[document] = {
            "company": next(iter(values["company"]), None),
            "doc_type": next(iter(values["doc_type"]), None),
            "doc_periods": sorted(values["doc_periods"]),
            "gics_sector": next(iter(values["gics_sector"]), None),
        }
    documents = {}
    for pdf in manifest["files"]["source_pdfs"]:
        doc = pdf["doc_name"]
        digest = sha256_file(source / "pdfs" / (doc + ".pdf"))
        if doc in documents or digest != pdf["sha256"]:
            raise ValueError(f"Duplicate or changed PDF: {doc}")
        documents[doc] = digest
    if (len(documents) != FINANCEBENCH_EXPECTED_DOCUMENTS
            or set(documents) != {r["doc_name"] for r in rows}
            or set(metadata) & set(documents) != set(documents)
            or any(not metadata[doc]["company"] for doc in documents)):
        raise ValueError("Incomplete FinanceBench corpus")
    inputs = {"corpus": P1_CORPUS_FINGERPRINT, "documents": documents,
              "document_metadata": {doc: metadata[doc] for doc in sorted(documents)},
              "questions": {r["financebench_id"]: r["question"] for r in rows}}
    labels = {r["financebench_id"]: {"company": r["company"], "split": splits[r["company"]],
              "answer": r["answer"], "evidence": r["evidence"]} for r in rows}
    output.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=output.parent) as scratch:
        root = Path(scratch) / "bundle"
        runtime = root / "runtime"
        question_hashes = {}
        split_counts = {}
        for split in ("development", "validation", "held_out"):
            question_rows = [
                {"case_id": case_id, "question": inputs["questions"][case_id], "language": "en", "mode": "auto"}
                for case_id in sorted(inputs["questions"])
                if labels[case_id]["split"] == split
            ]
            questions_path = runtime / "questions" / f"{split}.jsonl"
            questions_path.parent.mkdir(parents=True, exist_ok=True)
            question_bytes = b"".join(canonical_json_bytes(row) + b"\n" for row in question_rows)
            questions_path.write_bytes(question_bytes)
            question_hashes[split] = sha256_file(questions_path)
            split_counts[split] = len(question_rows)
        hashes = {"inputs": _write_new(runtime / "inputs.json", inputs),
                  "acquisition_manifest": _write_new(runtime / "acquisition_manifest.json", manifest),
                  "labels": _write_new(root / "scoring/labels.json", labels)}
        workspace_manifest = {
            "schema": "filingscope-financebench-workspace-v1",
            "dataset": "financebench-public-open-source",
            "license": FINANCEBENCH_LICENSE,
            "source_manifest_sha256": sha256_file(source / "source_manifest.json"),
            "acquisition_manifest_sha256": hashes["acquisition_manifest"],
            "question_file_sha256": sha256_file(path),
            "document_metadata_sha256": sha256_file(metadata_path),
            "inputs_sha256": hashes["inputs"],
            "index_id": P1_INDEX_ID,
            "corpus_fingerprint": P1_CORPUS_FINGERPRINT,
            "document_count": len(documents),
            "document_sha256": documents,
            "question_files_sha256": question_hashes,
            "split_counts": split_counts,
        }
        hashes["workspace_manifest"] = _write_new(runtime / "workspace.json", workspace_manifest)
        hashes["question_files"] = question_hashes
        digest = _write_new(root / "freeze.json", hashes)
        root.rename(output)
    return digest


def rank_dense(inputs_path: Path, output: Path) -> str:
    import numpy as np
    import torch
    from src.retrieval.embedder import Embedder
    from src.retrieval.frozen_artifacts import load_frozen_corpus, load_frozen_vectors

    inputs = _read(inputs_path)
    chunks = load_frozen_corpus(P1_RUN)
    if inputs["corpus"] != P1_CORPUS_FINGERPRINT or set(inputs["documents"]) != {c["doc_name"] for c in chunks}:
        raise ValueError("Question corpus differs from the frozen dense index")
    torch.set_num_threads(6)
    vectors = load_frozen_vectors(P1_RUN, chunks)
    model = Embedder(device="cpu", revision=P1_EMBEDDING_REVISION)
    model.embed_query("annual financial statements")
    pages = [(c["doc_name"], c["page_number"]) for c in chunks]
    predictions = {}
    for case, question in inputs["questions"].items():
        start = perf_counter()
        query = np.asarray(model.embed_query(question), dtype=np.float32)
        order = np.argsort(-(vectors @ query), kind="stable")
        ranked: dict[tuple[str, int], None] = {}
        for position in order:
            ranked[pages[position]] = None
            if len(ranked) == 10:
                break
        predictions[case] = {"pages": list(ranked), "latency_ms": (perf_counter() - start) * 1000}
    return _write_new(output, {"inputs": sha256_file(inputs_path), "arm": "dense-global", "cases": predictions})


def score_pages(bundle: Path, ranking: Path, expected: str, output: Path) -> dict:
    freeze = _read(bundle / "freeze.json")
    labels_path = bundle / "scoring/labels.json"
    if sha256_file(ranking) != expected or sha256_file(labels_path) != freeze["labels"]:
        raise ValueError("Ranking or labels differ from receipt")
    ranked = _read(ranking)
    labels = _read(labels_path)
    if ranked["inputs"] != freeze["inputs"] or labels.keys() != ranked["cases"].keys():
        raise ValueError("Ranking does not cover the frozen questions")
    groups = defaultdict(list)
    details = {}
    for case, label in labels.items():
        gold = {(e["doc_name"], e["evidence_page_num"]) for e in label["evidence"]}
        observed = list(dict.fromkeys(tuple(p) for p in ranked["cases"][case]["pages"]))[:10]
        hits = gold.intersection(observed)
        scores = {"recall_at_10": len(hits) / len(gold), "all_evidence_at_10": int(gold == hits)}
        details[case] = scores
        for group in ("overall", label["split"]):
            groups[group].append(scores)
    summary = {group: {"n": len(rows), **{k: sum(r[k] for r in rows) / len(rows) for k in rows[0]}}
               for group, rows in groups.items()}
    _write_new(output, {"ranking_sha256": expected, "groups": summary, "cases": details})
    return summary
