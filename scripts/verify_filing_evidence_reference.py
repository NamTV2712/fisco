"""Replay the complete original Git tree against the same development inputs as the ablation."""

import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import sys
from zipfile import ZipFile


def write_json(path, content):
    path.write_text(json.dumps(content, ensure_ascii=False, default=str), encoding="utf8")


def archived_answers(directory, market):
    # Run in a fresh interpreter before any project modules have been imported.
    root = directory / "reference-code"
    sys.path.insert(0, str(root))
    import src
    if root not in Path(src.__file__).resolve().parents:
        raise RuntimeError("The reference interpreter did not load the archived project")
    cases = json.loads((directory / f"reference-{market}-questions.json").read_bytes())
    answers = {}
    if market == "vn":
        from src.ingestion.vn_pdf_store import VnPilotCache
        from src.runtime.vietnam_provider import VietnamVasProvider
        cache = VnPilotCache()
        cache.root = directory / "vn-index"
        provider = VietnamVasProvider(cache=cache, auto_fetch_hose=False, auto_fetch_top50=False,
                                      use_narrative_reranker=False)
        for case in cases:
            answers[case["id"]] = provider.answer_question(case["question"], selected_source_id=case["source_id"],
                                                          knowledge_as_of=case["cutoff"], language="vi")
    else:
        import numpy as np
        from configs.financebench import P1_EMBEDDING_REVISION, P1_INDEX_ID
        from src.agent.complexity_router import ComplexityRouter, CorpusMap
        from src.agent.specialist_graph import SpecialistResearchGraph
        from src.local_research import public_result
        from src.retrieval.embedder import Embedder
        from src.retrieval.financial_statement_ranker import FinancialStatementRanker
        from src.retrieval.frozen_dense import FrozenDenseRetriever
        from src.retrieval.pdf_page_cache import FrozenPdfPages
        chunks = json.loads((directory / "reference-chunks.json").read_bytes())
        path = directory / "reference-pages.jsonl"
        pages = FrozenPdfPages(path, expected_sha256="sha256:" + hashlib.sha256(path.read_bytes()).hexdigest())
        router = ComplexityRouter(CorpusMap.from_chunks(chunks, index_generation_id=P1_INDEX_ID))
        retriever = FrozenDenseRetriever(chunks, np.load(directory / "reference-vectors.npy"),
            Embedder(device="cpu", revision=P1_EMBEDDING_REVISION), pdf_pages=pages,
            statement_ranker=FinancialStatementRanker(pages, router.extractor))
        graph = SpecialistResearchGraph(router=router, retriever=retriever)
        for case in cases:
            execution = graph.run(case["question"], request_id="dev-" + case["case_id"])
            result = public_result(execution)
            records = {r.evidence_id: r for r in execution.ledger_snapshot.evidence_records}
            for source in result["sources"]:
                source["chunk_id"] = records[source["id"]].chunk_id
            result["requested_scale"] = router.extractor.extract(case["question"]).requested_scale
            answers[case["case_id"]] = result
    write_json(directory / f"reference-{market}-answers.json", answers)


def verify(directory):
    import numpy as np
    from configs.financebench import P1_PAGE_CACHE
    from scripts.run_filing_evidence_replay import BASE, DEV24, DEV24_HASH, grade_vn
    from src.evaluation.filing_dev import development_inputs, development_vectors, judge_dev_answer
    archive = directory / "reference-code.zip"
    subprocess.run(["git", "archive", "--format=zip", "-o", str(archive), BASE, "src", "configs"], check=True)
    with ZipFile(archive) as files:
        files.extractall(directory / "reference-code")
    rows, labels = development_inputs()
    chunks, vectors = development_vectors({v["company"] for v in labels.values()})
    write_json(directory / "reference-chunks.json", chunks)
    np.save(directory / "reference-vectors.npy", vectors)
    docs = {c["document_id"] for c in chunks}
    with P1_PAGE_CACHE.open("rb") as pages, (directory / "reference-pages.jsonl").open("wb") as filtered:
        for line in pages:
            name = re.search(rb'"doc_name"\s*:\s*("[^"]+")', line)
            if name and json.loads(name[1]) in docs:
                filtered.write(line)
    write_json(directory / "reference-sec-questions.json", [{"case_id":r["case_id"],"question":r["question"]} for r in rows])
    if hashlib.sha256(DEV24.read_bytes()).hexdigest() != DEV24_HASH:
        raise ValueError("VN development labels changed")
    cases = json.loads(DEV24.read_bytes())["cases"]
    write_json(directory / "reference-vn-questions.json", [{k:c[k] for k in ("id","question","source_id","cutoff")} for c in cases])
    by_id = {c["id"]:c for c in cases}
    originals = {c["chunk_id"]:c for c in chunks}
    summary = {}
    for market in ("sec", "vn"):
        env = dict(os.environ, HF_HUB_OFFLINE="1")
        if market == "sec" and Path(".local/hf-cache").is_dir():
            env["HF_HOME"] = str(Path(".local/hf-cache").resolve())
        subprocess.run([sys.executable, str(Path(__file__).resolve()), str(directory), "--archived", market], env=env, check=True)
        raw = json.loads((directory / f"reference-{market}-answers.json").read_bytes())
        overlay = json.loads((directory / f"{market}-cold.json").read_bytes())["arms"]["historical"]["cases"]
        judgments, disagreements = {}, []
        for case in overlay:
            cid = case["id"]
            result = raw[cid]
            if market == "vn":
                verdict = grade_vn(by_id[cid], result)
                previous = grade_vn(by_id[cid], case)
            else:
                verdict = judge_dev_answer(labels[cid], result, requested_scale=result["requested_scale"], source_chunks=originals)
                previous = case["judgment"]
            judgments[cid] = verdict
            if (result["status"], result["answer"], verdict) != (case["status"], case["answer"], previous):
                disagreements.append(cid)
        summary[market] = dict(commit=BASE, comparisons=len(overlay), disagreements=disagreements, judgments=judgments)
    write_json(directory / "reference-check.json", summary)
    print({m:v["disagreements"] for m,v in summary.items()})
    return any(v["disagreements"] for v in summary.values())


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("directory", type=Path)
    ap.add_argument("--archived", choices=("sec","vn"))
    args = ap.parse_args()
    if args.archived:
        archived_answers(args.directory.resolve(), args.archived)
    else:
        raise SystemExit(verify(args.directory.resolve()))
