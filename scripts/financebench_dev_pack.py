"""Provision and replay the historical FinanceBench development split in isolation."""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import shutil
from contextlib import contextmanager, nullcontext
from pathlib import Path
from typing import Any
from unittest.mock import patch
from uuid import uuid4

from configs.financebench import P1_PAGE_CACHE, P1_RUN
from scripts import run_filing_evidence_replay as frozen
from src.evaluation.filing_dev import (
    DEV_QUESTIONS_DIGEST,
    FINANCEBENCH_SOURCE_PATH,
    development_inputs,
    development_vectors,
    grader_fingerprint,
    judge_dev_answer,
    source_fingerprint,
)
from src.ingestion.vn_pdf_store import sha256_hex_file
from src.ingestion.financial_note_tables import read_note_tables
from src.ingestion.segment_note_tables import read_segment_note_tables
from src.retrieval.canonical_json import canonical_sha256


DEV_PACK = Path(".local/milestones/financebench-dev-pack")
M6_RECEIPT = Path(".local/milestones/m6-final/sec-serving-warm.json")
M6_GRADER = "dd429c0f1d77c1091a6ff9886fc6a3a199dd43a5542583dc4d9c7590aee6ef52"


def _load(path: Path) -> dict[str, Any]:
    return json.loads(path.read_bytes())


def _write(path: Path, record: dict[str, Any]) -> None:
    path.write_text(json.dumps(record, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")


@contextmanager
def _staged_pack(target: Path):
    target = target.resolve()
    root = target.with_name(f".{target.name}.{uuid4().hex}.part")
    root.mkdir()
    try:
        yield root
        root.rename(target)
    finally:
        if root.exists() and root.resolve().parent == target.parent:
            shutil.rmtree(root)


def _select_rows(
    source: Path, target: Path, *, field: str, allowed: set[str], original_hash: str,
) -> str:
    """Filter on the envelope before decoding any question, page or chunk."""
    field_re = re.compile(rb'"' + field.encode("ascii") + rb'"\s*:\s*("(?:[^"\\]|\\.)*")')
    selected_keys = {json.dumps(key).encode("ascii") for key in allowed}
    digest = hashlib.sha256()
    kept = 0
    with source.open("rb") as incoming, target.open("wb") as outgoing:
        for line in incoming:
            digest.update(line)
            key = field_re.search(line)
            if key and key[1] in selected_keys:
                outgoing.write(line)
                kept += 1
    if "sha256:" + digest.hexdigest() != original_hash:
        raise ValueError(f"{source} differs from the frozen source manifest")
    if not kept:
        raise ValueError(f"No development rows were selected from {source}")
    return "sha256:" + sha256_hex_file(target)


def build_dev_pack(target: Path, archive: Path = M6_RECEIPT) -> dict[str, Any]:
    if target.exists():
        raise FileExistsError(f"{target} already exists")
    if grader_fingerprint() != M6_GRADER:
        raise ValueError("The working grader differs from M6")
    archived = _load(archive)
    if archived["data_sha256"] != DEV_QUESTIONS_DIGEST:
        raise ValueError("The archived replay does not represent the M6 questions")
    cases = archived["arms"]["B"]["cases"]
    ids = {case["id"] for case in cases}
    questions = sorted((case["id"], case["question"]) for case in cases)
    question_hash = hashlib.sha256(json.dumps(questions, ensure_ascii=False, separators=(",", ":")).encode()).hexdigest()
    if len(ids) != 60 or question_hash != DEV_QUESTIONS_DIGEST:
        raise ValueError("The archive does not match the 60 pinned question IDs and texts")

    source_manifest = _load(FINANCEBENCH_SOURCE_PATH.parents[1] / "source_manifest.json")
    question_source = source_manifest["files"]["source_jsonl"]["data/financebench_open_source.jsonl"]
    target.parent.mkdir(parents=True, exist_ok=True)
    with _staged_pack(target) as root:
        label_path = root / "questions.jsonl"
        _select_rows(FINANCEBENCH_SOURCE_PATH, label_path, field="financebench_id",
                     allowed=ids, original_hash=question_source["sha256"])
        labels = {row["financebench_id"]: row for line in label_path.read_bytes().splitlines()
                  if (row := json.loads(line))}
        with (root / "question-order.jsonl").open("w", encoding="utf-8", newline="\n") as receipt:
            for case in cases:
                label = labels[case["id"]]
                row = dict(type="prediction", case_id=case["id"], question=case["question"],
                           company=label["company"], doc_name=label["doc_name"])
                receipt.write(json.dumps(row, ensure_ascii=False) + "\n")
        _, labels = load_dev_questions(root)
        issuers = {label["company"] for label in labels.values()}
        documents = {pdf["doc_name"]: pdf for pdf in source_manifest["files"]["source_pdfs"]
                     if pdf["company"] in issuers}
        (root / "pdfs").mkdir()
        pdf_hashes = {}
        for name, pdf in sorted(documents.items()):
            if not re.fullmatch(r"[A-Za-z0-9_.-]+", name):
                raise ValueError(f"Invalid frozen document name {name!r}")
            destination = root / "pdfs" / f"{name}.pdf"
            shutil.copyfile(pdf["path"], destination)
            actual = "sha256:" + sha256_hex_file(destination)
            if actual != pdf["sha256"]:
                raise ValueError(f"Frozen PDF hash mismatch for {name}")
            pdf_hashes[name] = actual

        embedding = _load(P1_RUN / "embedding_manifest.json")
        index = _load(P1_RUN / "index_manifest.json")
        if index["embedding_manifest_sha256"] != canonical_sha256(embedding):
            raise ValueError("Invalid M6 embedding manifest")
        run = _load(P1_RUN / "run_manifest.json")
        embedding["embedded_file_sha256"] = _select_rows(
            P1_RUN / "embedded_chunks.jsonl", root / "embedded_chunks.jsonl",
            field="document_id", allowed=set(documents), original_hash=embedding["embedded_file_sha256"],
        )
        pages_hash = _select_rows(
            P1_PAGE_CACHE, root / "pages.jsonl", field="doc_name", allowed=set(documents),
            original_hash=run["extracted_page_cache_sha256"],
        )
        index["embedding_manifest_sha256"] = canonical_sha256(embedding)
        _write(root / "embedding_manifest.json", embedding)
        _write(root / "index_manifest.json", index)
        _write(root / "run_manifest.json", {"extracted_page_cache_sha256": pages_hash, "pdf_sha256": pdf_hashes})
        shutil.copyfile(archive, root / "m6-archived-replay.json")
        files = ("questions.jsonl", "question-order.jsonl", "m6-archived-replay.json", "run_manifest.json",
                 "embedding_manifest.json", "index_manifest.json", "pages.jsonl", "embedded_chunks.jsonl")
        manifest = {
            "schema": "fisco-financebench-dev-pack-v1",
            "split": "development",
            "case_ids": sorted(ids),
            "question_sha256": DEV_QUESTIONS_DIGEST,
            "grader_sha256": M6_GRADER,
            "parent_index_id": index["index_id"],
            "parent_question_file_sha256": question_source["sha256"],
            "issuers": sorted(issuers),
            "pdf_sha256": pdf_hashes,
            "file_sha256": {name: sha256_hex_file(root / name) for name in files},
        }
        _write(root / "manifest.json", manifest)
    return manifest


def load_dev_questions(root: Path) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    return development_inputs(receipt=root / "question-order.jsonl", source_path=root / "questions.jsonl")


def verify_dev_pack(root: Path) -> dict[str, Any]:
    data = _load(root / "manifest.json")
    if data.get("split") != "development" or data.get("grader_sha256") != grader_fingerprint():
        raise ValueError("The development package split or frozen grader differs")
    for name in ("questions.jsonl", "question-order.jsonl", "m6-archived-replay.json", "run_manifest.json",
                 "embedding_manifest.json", "index_manifest.json"):
        if sha256_hex_file(root / name) != data["file_sha256"][name]:
            raise ValueError(f"Changed development artifact: {name}")
    rows, _ = load_dev_questions(root)
    if sorted(row["case_id"] for row in rows) != data["case_ids"]:
        raise ValueError("Development package case IDs differ from manifest")
    return data


def check_archived_judgments(root: Path) -> dict[str, Any]:
    """Pass the saved outputs back through the unchanged grader."""
    from src.agent.complexity_router import ComplexityRouter, CorpusMap
    from configs.financebench import P1_INDEX_ID

    _, gold = load_dev_questions(root)
    chunks, _ = development_vectors({v["company"] for v in gold.values()}, run=root)
    router = ComplexityRouter(CorpusMap.from_chunks(chunks, index_generation_id=P1_INDEX_ID))
    archive = _load(root / "m6-archived-replay.json")["arms"]["B"]["cases"]
    source_chunks = {c["chunk_id"]: c for c in chunks}
    disagreements = []
    for case in archive:
        answer = {**case, "verification": {"claims": case["claims"]}}
        label = gold[case["id"]]
        requested = router.extractor.extract(label["question"]).requested_scale
        en = judge_dev_answer(label, answer, requested_scale=requested, source_chunks=source_chunks)
        if en != case["judgment"]:
            disagreements.append({"id": case["id"], "original": case["judgment"], "replay": en})
    return {"matched": len(archive) - len(disagreements), "total": len(archive), "disagreements": disagreements}


def _read_flat_note_chunks(retriever, document, page):
    text = "\n".join(chunk["text"] for chunk in retriever.get_page_chunks(document, page))
    return read_note_tables(document, page, text) + read_segment_note_tables(document, page, text)


def run_dev_replay(root: Path, mode: str, out: Path, *, note_input: str = "layout") -> Path:
    pack = verify_dev_pack(root)
    root = root.resolve()
    out.mkdir(parents=True, exist_ok=True)
    if mode == "cold" and (out / "query-vectors.sqlite").exists():
        raise ValueError("Cold replay needs a fresh output directory")
    # The archived runner and grader are hashed together. Only substitute their input ports.
    input_arm = (
        patch.object(frozen.FrozenDenseRetriever, "get_note_tables", _read_flat_note_chunks)
        if note_input == "chunks" else nullcontext()
    )
    diagnostics = []
    public = frozen.public_result

    def capture_result(execution):
        result = public(execution)
        diagnostics.append({
            "route": result["route"], "source_capability": result["source_capability"],
            "execution_trace": result.get("execution_trace"),
            "verification_reasons": (result.get("verification") or {}).get("reason_codes", ()),
            "missing_operands": [item["reason"] for item in result["coverage"] if item.get("reason")],
            "coverage_issues": result["coverage_issues"],
        })
        return result

    with input_arm, patch.multiple(
        frozen, development_inputs=lambda: load_dev_questions(root),
        development_vectors=lambda companies: development_vectors(companies, run=root),
        P1_PAGE_CACHE=root / "pages.jsonl", P1_RUN=root,
        public_result=capture_result,
    ):
        result = frozen.run_sec(mode, out, serving_only=True)
    for case, diagnostic in zip(result["arms"]["B"]["cases"], diagnostics, strict=True):
        case["diagnostic"] = diagnostic
    result.update(mode=mode, market="sec", source_sha256=source_fingerprint(), grader_sha256=M6_GRADER,
                  dev_pack_manifest_sha256=canonical_sha256(pack), note_input=note_input)
    path = out / f"sec-serving-{mode}.json"
    _write(path, result)
    print(path, result["arms"]["B"]["summary"], flush=True)
    return path


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--pack", type=Path, default=DEV_PACK)
    sub = parser.add_subparsers(dest="action", required=True)
    sub.add_parser("build")
    sub.add_parser("verify-archive")
    run = sub.add_parser("replay")
    run.add_argument("--mode", choices=("cold", "warm", "ties"), required=True)
    run.add_argument("--out", type=Path, required=True)
    run.add_argument("--note-input", choices=("layout", "chunks"), default="layout")
    args = parser.parse_args()
    if args.action == "build":
        result = build_dev_pack(args.pack)
        print(f"Provisioned {len(result['case_ids'])} dev cases and {len(result['pdf_sha256'])} frozen PDFs")
    elif args.action == "verify-archive":
        verify_dev_pack(args.pack)
        result = check_archived_judgments(args.pack)
        print(json.dumps(result))
        return int(bool(result["disagreements"]))
    else:
        run_dev_replay(args.pack, args.mode, args.out, note_input=args.note_input)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
