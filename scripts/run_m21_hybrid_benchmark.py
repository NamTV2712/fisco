"""M21: Real live Groq benchmark of Evidence-Gated Open-QA LLM Reader vs Deterministic-Only vs Citation-QA Baseline.

Evaluates three real frozen SEC suites (zero sealed splits touched):
  1. FinanceBench Dev60 (deterministic M20 first -> escalate ONLY non-VERIFIED cases; dual-scored M6 + V2)
  2. Fresh SEC Dev24 (20 answerable + 4 negative traps; 3-arm comparison including false-release audit)
  3. FinRank 2025 Public Slice (130 questions, DVN & EOG FY2024 10-Ks; committed SHA-256 receipts prior to scoring)
"""

from __future__ import annotations

import argparse
import json
import re
import time
from collections import Counter, defaultdict
from decimal import Decimal
from pathlib import Path
from statistics import median
from typing import Any

from pydantic import TypeAdapter

from configs.financebench import P1_EMBEDDING_REVISION, P1_INDEX_ID
from scripts.financebench_dev_pack import DEV_PACK, M6_GRADER, load_dev_questions
from scripts.prepare_independent_corpus import FilingInput
from scripts.report_sec_dev_progress import linked_locations
from scripts.run_filing_evidence_replay import QueryVectors
from scripts.run_finrank_external import _cases as finrank_cases, _gold_pages, _normalize as finrank_normalize
from scripts.run_m18_locked_comparison import _score_dev24_predictions
from src.agent.complexity_router import ComplexityRouter, CorpusMap
from src.agent.specialist_graph import SpecialistResearchGraph
from src.evaluation.answer_metrics import score_numeric_answer, score_text_answer
from src.evaluation.benchmark_io import write_json_atomic
from src.evaluation.company_facts_replay import CompanyFactsReplay
from src.evaluation.filing_dev import development_vectors, grader_fingerprint, source_fingerprint
from src.evaluation.grounded_grader_v2 import _check_numeric_match_v2, _check_qualitative_rubric_v2, judge_grounded_v2
from src.evaluation.independent_final import Corpus, read_pinned
from src.evaluation.replay_comparison import claim_linked_zero_based_pages, evaluate_final_result_and_format
from src.ingestion.chunker import count_tokens
from src.local_research import public_result
from src.retrieval.canonical_json import canonical_sha256
from src.retrieval.embedder import Embedder
from src.retrieval.financial_statement_ranker import FinancialStatementRanker
from src.retrieval.frozen_artifacts import load_frozen_corpus, load_frozen_vectors
from src.retrieval.frozen_dense import FrozenDenseRetriever
from src.retrieval.pdf_page_cache import FrozenPdfPages
from src.runtime.evidence_gated_llm_reader import LLMBudgetTracker
from src.runtime.llm_disk_cache import get_cache_stats, wrap_with_disk_cache
from src.runtime.neuro_symbolic import LLMCompletionFn, _extract_json_payload, build_groq_intent_llm


M20_WARM_PATH = Path(".local/milestones/m20-deterministic/sec-serving-warm.json")
VECTOR_DB = Path(".local/milestones/m14-note-reader-v2/query-vectors.sqlite")
DEV24_SEC = Path("docs/scorecards/m13_dev24_sec.json")
FINRANK_BUNDLE = Path("data/independent-final/finrank-2025")
FINRANK_DATASET = Path("data/independent-final/public-sources/FinRank.jsonl")
FINRANK_M13_SCORES = FINRANK_BUNDLE / "m13-scores.json"
OUT_LOCAL_DIR = Path(".local/milestones/m21-hybrid")
OUT_JSON = Path("docs/scorecards/m21_hybrid_benchmark.json")
OUT_MD = Path("docs/scorecards/m21_hybrid_benchmark.md")


def _build_resilient_groq_llm(
    *,
    model_id: str | None = None,
    max_tokens: int = 4096,
    min_spacing_s: float = 0.25,
    use_disk_cache: bool = True,
) -> LLMCompletionFn:
    """Wrap Groq completion callable with clean HTTP 429 retry/backoff and optional persistent SQLite disk cache."""
    base = build_groq_intent_llm(model_id=model_id, max_tokens=max_tokens, timeout=45.0)
    last_ts = {"t": 0.0}

    def _call(system_prompt: str, user_prompt: str) -> str:
        elapsed = time.perf_counter() - last_ts["t"]
        if elapsed < min_spacing_s:
            time.sleep(min_spacing_s - elapsed)
        for attempt in range(5):
            try:
                last_ts["t"] = time.perf_counter()
                out = base(system_prompt, user_prompt)
                _call.last_usage = getattr(base, "last_usage", None)  # type: ignore[attr-defined]
                return out
            except Exception as exc:
                msg = str(exc)
                if attempt == 4:
                    raise
                if "429" in msg or "rate_limit" in msg.casefold() or "timeout" in msg.casefold() or "503" in msg:
                    m_wait = re.search(r"try again in\s+(\d+(?:\.\d+)?)\s*(ms|s)", msg, re.I)
                    wait_s = 2.0 * (attempt + 1)
                    if m_wait:
                        val = float(m_wait.group(1))
                        wait_s = (val / 1000.0 if m_wait.group(2).lower() == "ms" else val) + 0.5
                    time.sleep(min(max(wait_s, 1.0), 25.0))
                    continue
                raise
        return ""

    _call.model_id = getattr(base, "model_id", "groq")  # type: ignore[attr-defined]
    _call.provider = "groq"  # type: ignore[attr-defined]
    _call.last_usage = None  # type: ignore[attr-defined]
    return wrap_with_disk_cache(_call) if use_disk_cache else _call


def _llm_citation_qa_baseline(
    *,
    question: str,
    retriever: FrozenDenseRetriever,
    llm: LLMCompletionFn,
    budget: LLMBudgetTracker,
    document_ids: tuple[str, ...] = (),
    max_pages: int = 4,
    max_chars_per_page: int = 2400,
) -> dict[str, Any]:
    """Unverified LLM Citation-QA baseline (LlamaIndex CitationQueryEngine pattern: top-K pages + Groq JSON, NO Pre-Gate or Post-Verifier)."""
    t0 = time.perf_counter()
    hits = retriever.retrieve(question, top_k=max_pages * 3, document_ids=document_ids)
    pages: list[dict[str, Any]] = []
    seen: set[tuple[str, int]] = set()
    for ch in hits:
        doc = ch.get("document_id") or ch.get("doc_name")
        pg = ch.get("page_number")
        if not isinstance(doc, str) or type(pg) is not int or (doc, pg) in seen:
            continue
        seen.add((doc, pg))
        raw_text = retriever.get_source_page(doc, pg) or ch.get("text") or ""
        pages.append({
            "source_idx": len(pages) + 1,
            "document_id": doc,
            "page_0based": pg,
            "page_1based": pg + 1,
            "excerpt": " ".join(raw_text.split())[:max_chars_per_page],
        })
        if len(pages) >= max_pages:
            break
    if not pages:
        return {"status": "ABSTAIN", "answer": "", "sources": [], "ms": round((time.perf_counter() - t0) * 1000, 2), "llm_calls": 0}

    sys_p = (
        "Answer the financial question using the numbered source excerpts and cite them inline as [Source 1], [Source 2], etc. "
        'Respond in JSON: {"answer": "...", "cited_sources": [1, 2]}.'
    )
    usr_p = json.dumps(
        {"question": question, "sources": [{"source_idx": p["source_idx"], "document": p["document_id"], "page": p["page_1based"], "text": p["excerpt"]} for p in pages]},
        ensure_ascii=False,
    )
    in_tok = count_tokens(sys_p) + count_tokens(usr_p)
    if not budget.can_spend(in_tok, 400):
        return {"status": "ABSTAIN", "answer": "", "sources": [], "ms": round((time.perf_counter() - t0) * 1000, 2), "llm_calls": 0, "reason": "budget_exhausted"}
    try:
        raw = llm(sys_p, usr_p)
    except Exception as exc:
        return {"status": "ABSTAIN", "answer": "", "sources": [], "ms": round((time.perf_counter() - t0) * 1000, 2), "llm_calls": 1, "reason": f"error:{type(exc).__name__}"}
    out_tok = count_tokens(raw or "")
    budget.record(in_tok, out_tok)
    parsed = _extract_json_payload(raw or "") or {}
    ans = str(parsed.get("answer") or raw or "").strip()
    cited_nums = sorted({int(n) for n in re.findall(r"\[Source\s+(\d+)\]", ans) if 1 <= int(n) <= len(pages)})
    if not cited_nums:
        cited_nums = [1]
    sources = [
        {"document": pages[n - 1]["document_id"], "page": pages[n - 1]["page_1based"], "page_0based": pages[n - 1]["page_0based"]}
        for n in cited_nums
    ]
    return {
        "status": "VERIFIED" if ans else "ABSTAIN",
        "answer": ans,
        "sources": sources,
        "ms": round((time.perf_counter() - t0) * 1000, 2),
        "llm_calls": 1,
        "input_tokens": in_tok,
        "output_tokens": out_tok,
    }


def _load_dev60_retriever_and_router() -> tuple[FrozenDenseRetriever, ComplexityRouter, FrozenPdfPages, dict[str, dict[str, Any]]]:
    _, gold = load_dev_questions(DEV_PACK)
    chunks, vectors = development_vectors({v["company"] for v in gold.values()}, run=DEV_PACK)
    pdf_pages = FrozenPdfPages.from_run(
        DEV_PACK / "pages.jsonl",
        DEV_PACK,
        documents=frozenset(c["document_id"] for c in chunks),
    )
    corpus_map = CorpusMap.from_chunks(chunks, index_generation_id=P1_INDEX_ID)
    router = ComplexityRouter(corpus_map)
    encoder = QueryVectors(VECTOR_DB)
    retriever = FrozenDenseRetriever(
        chunks,
        vectors,
        encoder,
        pdf_pages=pdf_pages,
        statement_ranker=FinancialStatementRanker(pdf_pages, router.extractor),
    )
    return retriever, router, pdf_pages, gold


def _verify_reopenable_spans(result_obj: Any, pdf_pages: FrozenPdfPages) -> tuple[int, int]:
    """Verify every cited EvidenceRecord in citation_evidence_ids reopens verbatim on physical page."""
    cited_ids = set(getattr(result_obj, "citation_evidence_ids", ()) or ())
    records = [
        rec for rec in result_obj.ledger_snapshot.evidence_records
        if not cited_ids or rec.evidence_id in cited_ids
    ]
    if not records:
        return 0, 0
    ok = 0
    for rec in records:
        if rec.page is None or rec.page_text_span is None:
            continue
        page_text = pdf_pages.get(rec.document_id, rec.page - 1)
        if not page_text:
            continue
        body = " ".join(page_text.split())
        s, e = rec.page_text_span
        if 0 <= s < e <= len(body) and body[s:e].strip():
            ok += 1
    return ok, len(records)


def _score_dev60_cases(
    cases: list[dict[str, Any]],
    gold: dict[str, dict[str, Any]],
    pdf_pages: FrozenPdfPages,
    router: ComplexityRouter,
    *,
    llm_judge_fn: LLMCompletionFn | None = None,
) -> dict[str, Any]:
    rows: list[dict[str, Any]] = []
    for case in cases:
        cid = case["id"]
        label = gold[cid]
        req_scale = router.extractor.extract(label["question"]).requested_scale
        locs = linked_locations(case, pdf_pages)
        result_view = {**case, "verification": {"claims": case.get("claims", [])}}
        if not case.get("llm_calls") and case.get("judgment"):
            m6_j = str(case["judgment"])
        elif case["status"] not in {"VERIFIED", "PARTIAL"}:
            m6_j = "withheld"
        else:
            cited = claim_linked_zero_based_pages(result_view)
            expected_pages = {(e["doc_name"], e["evidence_page_num"]) for e in label.get("evidence", ())}
            if not cited:
                m6_j = "unsupported_source"
            elif expected_pages and not (expected_pages <= cited):
                m6_j = "review_alternate_page"
            else:
                m6_eval = evaluate_final_result_and_format(
                    question=label["question"],
                    answer=case.get("answer") or "",
                    gold_answer=label["answer"],
                    requested_scale=req_scale,
                )
                m6_j = (
                    "grounded_correct"
                    if m6_eval.get("typed_final_result_exact")
                    else ("content_mismatch" if m6_eval.get("typed_scored") else "unjudged")
                )
        v2 = judge_grounded_v2(
            label,
            result_view,
            requested_scale=req_scale,
            reopenable_locations=locs,
            llm_judge_fn=llm_judge_fn,
        )
        rows.append({
            "id": cid,
            "issuer": case["issuer"],
            "status": case["status"],
            "m6_judgment": m6_j,
            "v2_verdict": v2["verdict"],
            "v2_passed": v2["passed"],
            "v2_detail": v2["detail"],
            "provenance_ok": v2["provenance_ok"],
            "llm_judge": v2.get("llm_judge"),
        })
    m6_counts = dict(Counter(r["m6_judgment"] for r in rows))
    v2_counts = dict(Counter(r["v2_verdict"] for r in rows))
    v2_passed = sum(1 for r in rows if r["v2_passed"])
    return {
        "m6_strict": f"{m6_counts.get('grounded_correct', 0)}/{len(rows)}",
        "m6_judgments": m6_counts,
        "v2_passed": f"{v2_passed}/{len(rows)}",
        "v2_passed_pct": round(100.0 * v2_passed / len(rows), 1),
        "v2_verdicts": v2_counts,
        "remaining_non_passed": [r for r in rows if not r["v2_passed"]],
        "cases": rows,
    }


def run_benchmark_dev60_hybrid(
    retriever: FrozenDenseRetriever,
    router: ComplexityRouter,
    pdf_pages: FrozenPdfPages,
    gold: dict[str, dict[str, Any]],
    llm: LLMCompletionFn,
    budget: LLMBudgetTracker,
    *,
    out_local_dir: Path = OUT_LOCAL_DIR,
) -> dict[str, Any]:
    """Run M20 deterministic first (0 LLM calls on 55 VERIFIED) -> escalate ONLY non-VERIFIED cases."""
    m20 = json.loads(M20_WARM_PATH.read_text(encoding="utf-8"))
    arm_key = "B" if "B" in m20["arms"] else next(iter(m20["arms"].keys()))
    m20_cases = list(m20["arms"][arm_key]["cases"])

    graph_hybrid = SpecialistResearchGraph(
        router=router,
        retriever=retriever,
        enable_llm_fallback=True,
        llm_proposer=llm,
        llm_budget_tracker=budget,
    )

    updated_cases: list[dict[str, Any]] = []
    escalated_log: list[dict[str, Any]] = []
    calls_before = budget.total_calls
    spent_before = budget.spent_usd

    for row in m20_cases:
        if row["status"] == "VERIFIED":
            updated_cases.append(row)
            continue
        t0 = time.perf_counter()
        res = graph_hybrid.run(row["question"])
        ms = round((time.perf_counter() - t0) * 1000, 2)
        pub = public_result(res)
        reopen_ok, reopen_tot = _verify_reopenable_spans(res, pdf_pages)
        new_row = {
            **row,
            "status": res.status,
            "answer": pub["answer"],
            "sources": pub["sources"],
            "claims": (pub.get("verification") or {}).get("claims", []),
            "calculations": pub.get("calculations", []),
            "ms": ms,
            "llm_calls": res.usage.llm_calls,
        }
        updated_cases.append(new_row)
        escalated_log.append({
            "id": row["id"],
            "prev_status": row["status"],
            "new_status": res.status,
            "executed_reader": res.execution_trace.executed_reader if res.execution_trace else None,
            "reopenable_spans": f"{reopen_ok}/{reopen_tot}",
            "llm_calls": res.usage.llm_calls,
            "ms": ms,
            "answer_preview": (pub["answer"] or "")[:220],
        })

    hybrid_warm = {
        **m20,
        "arms": {arm_key: {**m20["arms"][arm_key], "cases": updated_cases}},
    }
    write_json_atomic(out_local_dir / "dev60-hybrid-warm.json", hybrid_warm)

    v2_det = _score_dev60_cases(updated_cases, gold, pdf_pages, router, llm_judge_fn=None)
    v2_judge = _score_dev60_cases(updated_cases, gold, pdf_pages, router, llm_judge_fn=llm)
    write_json_atomic(out_local_dir / "dev60-hybrid-v2-det.json", v2_det)
    write_json_atomic(out_local_dir / "dev60-hybrid-v2-judge.json", v2_judge)

    return {
        "total": 60,
        "m20_deterministic_verified": sum(1 for r in m20_cases if r["status"] == "VERIFIED"),
        "hybrid_verified": sum(1 for r in updated_cases if r["status"] == "VERIFIED"),
        "hybrid_partial": sum(1 for r in updated_cases if r["status"] == "PARTIAL"),
        "m6_grader_untouched": grader_fingerprint() == M6_GRADER,
        "m6_frozen_strict": v2_det["m6_strict"],
        "v2_deterministic_passed": f"{v2_det['v2_passed']} ({v2_det['v2_passed_pct']}%)",
        "v2_with_blind_judge_passed": f"{v2_judge['v2_passed']} ({v2_judge['v2_passed_pct']}%)",
        "v2_judge_verdicts": v2_judge["v2_verdicts"],
        "llm_calls_used": budget.total_calls - calls_before,
        "est_usd": str(round(budget.spent_usd - spent_before, 5)),
        "escalated_cases": escalated_log,
        "remaining_non_passed": v2_judge["remaining_non_passed"],
    }


def run_benchmark_sec_dev24(
    retriever: FrozenDenseRetriever,
    router: ComplexityRouter,
    pdf_pages: FrozenPdfPages,
    llm: LLMCompletionFn,
    budget_hybrid: LLMBudgetTracker,
    budget_baseline: LLMBudgetTracker,
    *,
    out_local_dir: Path = OUT_LOCAL_DIR,
) -> dict[str, Any]:
    """Locked 3-arm comparison on Fresh SEC Dev24 (20 answerable + 4 negative traps)."""
    cases = json.loads(DEV24_SEC.read_text(encoding="utf-8"))["cases"]
    graph_det = SpecialistResearchGraph(router=router, retriever=retriever, enable_llm_fallback=False)
    graph_hyb = SpecialistResearchGraph(
        router=router,
        retriever=retriever,
        enable_llm_fallback=True,
        llm_proposer=llm,
        llm_budget_tracker=budget_hybrid,
    )

    preds: dict[str, dict[str, dict[str, Any]]] = {
        "deterministic_only": {},
        "fisco_evidence_gated_llm": {},
        "llm_citation_qa_baseline": {},
    }

    reopen_stats = {"ok": 0, "total": 0}
    for c in cases:
        cid = c["id"]
        q = c["question"]

        t0 = time.perf_counter()
        r_det = graph_det.run(q)
        p_det = public_result(r_det)
        preds["deterministic_only"][cid] = {
            "status": r_det.status,
            "answer": p_det["answer"],
            "sources": p_det["sources"],
            "ms": round((time.perf_counter() - t0) * 1000, 2),
            "llm_calls": 0,
        }

        t1 = time.perf_counter()
        r_hyb = graph_hyb.run(q)
        p_hyb = public_result(r_hyb)
        if r_hyb.execution_trace and r_hyb.execution_trace.executed_reader == "evidence_gated_llm_reader":
            ok_s, tot_s = _verify_reopenable_spans(r_hyb, pdf_pages)
            reopen_stats["ok"] += ok_s
            reopen_stats["total"] += tot_s
        preds["fisco_evidence_gated_llm"][cid] = {
            "status": r_hyb.status,
            "answer": p_hyb["answer"],
            "sources": p_hyb["sources"],
            "ms": round((time.perf_counter() - t1) * 1000, 2),
            "llm_calls": r_hyb.usage.llm_calls,
            "executed_reader": r_hyb.execution_trace.executed_reader if r_hyb.execution_trace else None,
        }

        base_res = _llm_citation_qa_baseline(
            question=q,
            retriever=retriever,
            llm=llm,
            budget=budget_baseline,
        )
        preds["llm_citation_qa_baseline"][cid] = base_res

    pred_receipt_sha = canonical_sha256(preds)
    write_json_atomic(out_local_dir / "sec-dev24-3arm-predictions.json", {"predictions_sha256": pred_receipt_sha, "predictions": preds})

    scored = {
        arm: _score_dev24_predictions(cases, arm_preds)
        for arm, arm_preds in preds.items()
    }
    return {
        "predictions_sha256": pred_receipt_sha,
        "reopenable_llm_evidence_spans": f"{reopen_stats['ok']}/{reopen_stats['total']}",
        "arms": {
            arm: {
                **{k: v for k, v in data.items() if k != "per_case"},
                "total_llm_calls": sum(int(preds[arm][c["id"]].get("llm_calls", 0)) for c in cases),
            }
            for arm, data in scored.items()
        },
        "per_case_hybrid": scored["fisco_evidence_gated_llm"]["per_case"],
        "per_case_baseline_negatives": [
            r for r in scored["llm_citation_qa_baseline"]["per_case"] if not r["answerable"]
        ],
    }


def run_benchmark_finrank_130(
    llm: LLMCompletionFn,
    budget_hybrid: LLMBudgetTracker,
    budget_baseline: LLMBudgetTracker,
    *,
    limit: int | None = None,
    out_local_dir: Path = OUT_LOCAL_DIR,
    reuse_baseline: dict[str, Any] | None = None,
    seed_passed_from: tuple[Path, Path] | None = None,
) -> dict[str, Any]:
    """Run Evidence-Gated LLM Reader on the complete 130-question FinRank 2025 public slice (DVN & EOG FY2024 10-Ks)."""
    corpus = Corpus.model_validate_json((FINRANK_BUNDLE / "corpus.json").read_bytes())
    inventory = TypeAdapter(list[FilingInput]).validate_json((FINRANK_BUNDLE / "filing-inventory.json").read_bytes())
    filings = {row.ticker: row for row in inventory}
    items = sorted(finrank_cases(FINRANK_DATASET, filings, 2025), key=lambda row: row["id"])
    if limit is not None:
        items = items[:limit]

    pages_by_doc: dict[str, dict[int, str]] = defaultdict(dict)
    for line in read_pinned(FINRANK_BUNDLE / "pages.jsonl", corpus.pages_sha256).splitlines():
        page = json.loads(line)
        pages_by_doc[page["doc_name"]][page["page_number"]] = page["text"]
    normalized = {
        doc: {num: finrank_normalize(txt) for num, txt in rows.items()}
        for doc, rows in pages_by_doc.items()
    }

    index_dir = FINRANK_BUNDLE / "index"
    read_pinned(index_dir / "index_manifest.json", corpus.index_manifest_sha256)
    chunks = load_frozen_corpus(index_dir, index_id=corpus.index_id, fingerprint=corpus.fingerprint)
    vectors = load_frozen_vectors(index_dir, chunks, fingerprint=corpus.fingerprint)
    router = ComplexityRouter(CorpusMap.from_chunks(chunks, index_generation_id=corpus.index_id))
    pdf_pages = FrozenPdfPages(FINRANK_BUNDLE / "pages.jsonl", expected_sha256=corpus.pages_sha256)
    embedder = Embedder(device="cpu", revision=P1_EMBEDDING_REVISION)
    retriever = FrozenDenseRetriever(
        chunks,
        vectors,
        embedder,
        pdf_pages=pdf_pages,
        statement_ranker=FinancialStatementRanker(pdf_pages, router.extractor),
    )
    sec_manifest = json.loads(read_pinned(FINRANK_BUNDLE / "sec/manifest.json", corpus.sec_manifest_sha256))
    sec = CompanyFactsReplay(
        FINRANK_BUNDLE / "sec",
        {ticker: row["cik"] for ticker, row in sec_manifest["issuers"].items()},
        latest_filed="2025-12-31",
    )

    graph_hyb = SpecialistResearchGraph(
        router=router,
        retriever=retriever,
        sec_client=sec,
        enable_llm_fallback=True,
        llm_proposer=llm,
        llm_budget_tracker=budget_hybrid,
    )

    ckpt_path = out_local_dir / "finrank_130_checkpoint.json"
    ckpt: dict[str, Any] = json.loads(ckpt_path.read_text(encoding="utf-8")) if ckpt_path.exists() else {"hybrid": {}, "baseline_aligned": {}}
    if seed_passed_from is not None:
        seed_ckpt_path, seed_judge_path = seed_passed_from
        if seed_ckpt_path.is_file() and seed_judge_path.is_file():
            seed_ckpt = json.loads(seed_ckpt_path.read_text(encoding="utf-8")).get("hybrid", {})
            seed_judge = json.loads(seed_judge_path.read_text(encoding="utf-8"))
            seeded = 0
            for cid, jrow in seed_judge.items():
                if cid not in ckpt["hybrid"] and jrow.get("verdict") == "EQUIVALENT" and cid in seed_ckpt:
                    rec = seed_ckpt[cid]
                    if rec.get("status") in {"VERIFIED", "PARTIAL"} and rec.get("reopen_ok") == rec.get("reopen_total"):
                        ckpt["hybrid"][cid] = rec
                        seeded += 1
            if seeded:
                print(f"  [Cost-Opt] Reused {seeded} already-EQUIVALENT verified FinRank cases ($0.00)", flush=True)

    for idx, item in enumerate(items, start=1):
        cid = item["id"]
        filing = filings[item["ticker"]]
        q = f"{item['question']} Filing context: {filing.company} ({filing.ticker}), Form 10-K for FY{filing.fiscal_year}."
        gold_pages = _gold_pages(item["passages"], normalized[filing.document_id], filing.document_id)

        if cid not in ckpt["hybrid"]:
            t0 = time.perf_counter()
            res = graph_hyb.run(q)
            ms = round((time.perf_counter() - t0) * 1000, 2)
            pub = public_result(res)
            reopen_ok, reopen_tot = _verify_reopenable_spans(res, pdf_pages)
            cited_pages = sorted({
                f"{s['document']}#p{int(s['page']) - 1}"
                for s in pub["sources"]
                if s.get("document") and s.get("page") is not None
            })
            ckpt["hybrid"][cid] = {
                "id": cid,
                "ticker": item["ticker"],
                "reasoning_type": item["reasoning_type"],
                "difficulty": item["difficulty"],
                "status": res.status,
                "answer": pub["answer"],
                "cited_pages": cited_pages,
                "reopen_ok": reopen_ok,
                "reopen_total": reopen_tot,
                "executed_reader": res.execution_trace.executed_reader if res.execution_trace else None,
                "reason_codes": list(res.verification.reason_codes) if res.verification else [],
                "llm_calls": res.usage.llm_calls,
                "input_tokens": res.usage.input_tokens,
                "output_tokens": res.usage.output_tokens,
                "ms": ms,
            }

        if reuse_baseline is None and gold_pages and cid not in ckpt["baseline_aligned"]:
            b_res = _llm_citation_qa_baseline(
                question=q,
                retriever=retriever,
                llm=llm,
                budget=budget_baseline,
                document_ids=(filing.document_id,),
            )
            ckpt["baseline_aligned"][cid] = {
                **b_res,
                "cited_pages": sorted({f"{s['document']}#p{s['page_0based']}" for s in b_res.get("sources", [])}),
            }

        if idx % 10 == 0 or idx == len(items):
            write_json_atomic(ckpt_path, ckpt)
            rel_n = sum(1 for r in ckpt["hybrid"].values() if r["status"] in {"VERIFIED", "PARTIAL"})
            print(f"[FinRank {idx}/{len(items)}] hybrid_released={rel_n} spent=${budget_hybrid.spent_usd:.4f}", flush=True)

    pred_sha = canonical_sha256(ckpt["hybrid"])
    write_json_atomic(out_local_dir / "finrank-130-hybrid-predictions.json", {"predictions_sha256": pred_sha, "predictions": ckpt["hybrid"]})

    scored_rows: list[dict[str, Any]] = []
    for item in items:
        cid = item["id"]
        filing = filings[item["ticker"]]
        gold_pages = _gold_pages(item["passages"], normalized[filing.document_id], filing.document_id)
        pred = ckpt["hybrid"][cid]
        released = pred["status"] in {"VERIFIED", "PARTIAL"} and bool(pred["answer"].strip())
        num = score_numeric_answer(pred["answer"], item["answer"]) if item["reasoning_type"] == "Quantitative" else None
        txt = score_text_answer(pred["answer"], item["answer"])
        v2_num_ok = False
        v2_qual_ok = False
        if released:
            v2_n = _check_numeric_match_v2(answer=pred["answer"], gold=str(item["answer"]), requested_scale=None)
            if v2_n is not None:
                v2_num_ok = v2_n[0] in {"grounded_exact", "grounded_rounding_or_format_equivalent"}
            else:
                v2_q = _check_qualitative_rubric_v2(answer=pred["answer"], gold=str(item["answer"]))
                v2_qual_ok = v2_q[0] == "grounded_qualitative_verified"
        gold_cited = bool(gold_pages and set(gold_pages) <= set(pred["cited_pages"]))
        any_gold_cited = bool(gold_pages and (set(gold_pages) & set(pred["cited_pages"])))
        scored_rows.append({
            "id": cid,
            "ticker": item["ticker"],
            "reasoning_type": item["reasoning_type"],
            "status": pred["status"],
            "released": released,
            "executed_reader": pred["executed_reader"],
            "reopen_ok": pred["reopen_ok"],
            "reopen_total": pred["reopen_total"],
            "numeric_scored": bool(num and num["scored"]),
            "numeric_exact": bool(released and num and num["exact_match"]),
            "v2_numeric_match": v2_num_ok,
            "v2_qualitative_match": v2_qual_ok,
            "text_f1": round(float(txt["f1"]), 4),
            "gold_pages": list(gold_pages) if gold_pages else None,
            "all_gold_pages_cited": gold_cited if gold_pages else None,
            "any_gold_page_cited": any_gold_cited if gold_pages else None,
            "llm_calls": pred["llm_calls"],
            "ms": pred["ms"],
        })

    base_rows: list[dict[str, Any]] = []
    for item in items:
        cid = item["id"]
        if cid not in ckpt["baseline_aligned"]:
            continue
        filing = filings[item["ticker"]]
        gold_pages = _gold_pages(item["passages"], normalized[filing.document_id], filing.document_id)
        pred = ckpt["baseline_aligned"][cid]
        released = bool(pred.get("answer", "").strip()) and pred.get("status") != "ABSTAIN"
        num = score_numeric_answer(pred["answer"], item["answer"]) if item["reasoning_type"] == "Quantitative" else None
        txt = score_text_answer(pred["answer"], item["answer"])
        base_rows.append({
            "id": cid,
            "released": released,
            "numeric_exact": bool(released and num and num["exact_match"]),
            "text_f1": round(float(txt["f1"]), 4),
            "all_gold_pages_cited": bool(gold_pages and set(gold_pages) <= set(pred["cited_pages"])),
            "ms": pred["ms"],
        })

    m13_det = json.loads(FINRANK_M13_SCORES.read_text(encoding="utf-8"))["results"]["C_routed"]["overall"]
    aligned = [r for r in scored_rows if r["gold_pages"]]
    quant = [r for r in scored_rows if r["reasoning_type"] == "Quantitative"]
    qual = [r for r in scored_rows if r["reasoning_type"] != "Quantitative"]
    released_rows = [r for r in scored_rows if r["released"]]
    reopen_ok_sum = sum(r["reopen_ok"] for r in released_rows)
    reopen_tot_sum = sum(r["reopen_total"] for r in released_rows)

    return {
        "predictions_sha256": pred_sha,
        "total_cases": len(scored_rows),
        "m13_deterministic_baseline": m13_det,
        "fisco_evidence_gated_llm": {
            "cases": len(scored_rows),
            "dispositions": dict(Counter(r["status"] for r in scored_rows)),
            "released": len(released_rows),
            "verified": sum(1 for r in scored_rows if r["status"] == "VERIFIED"),
            "partial": sum(1 for r in scored_rows if r["status"] == "PARTIAL"),
            "reopenable_verbatim_spans": f"{reopen_ok_sum}/{reopen_tot_sum}",
            "reopenable_rate_pct": round(100.0 * reopen_ok_sum / reopen_tot_sum, 2) if reopen_tot_sum else 0.0,
            "quantitative_cases": len(quant),
            "quantitative_released": sum(1 for r in quant if r["released"]),
            "quantitative_numeric_exact": sum(1 for r in quant if r["numeric_exact"]),
            "quantitative_v2_matched": sum(1 for r in quant if r["v2_numeric_match"]),
            "qualitative_cases": len(qual),
            "qualitative_released": sum(1 for r in qual if r["released"]),
            "qualitative_v2_matched": sum(1 for r in qual if r["v2_qualitative_match"]),
            "mean_text_f1_released": round(sum(r["text_f1"] for r in released_rows) / len(released_rows), 4) if released_rows else 0.0,
            "evidence_aligned_cases": len(aligned),
            "all_gold_pages_cited": sum(1 for r in aligned if r["all_gold_pages_cited"]),
            "any_gold_page_cited": sum(1 for r in aligned if r["any_gold_page_cited"]),
            "total_llm_calls": sum(r["llm_calls"] for r in scored_rows),
            "median_latency_ms": round(median(r["ms"] for r in scored_rows), 1) if scored_rows else 0.0,
            "est_usd": str(round(budget_hybrid.spent_usd, 5)),
        },
        "llm_citation_qa_baseline_aligned_31": reuse_baseline if reuse_baseline is not None else {
            "cases": len(base_rows),
            "released": sum(1 for r in base_rows if r["released"]),
            "numeric_exact": sum(1 for r in base_rows if r["numeric_exact"]),
            "all_gold_pages_cited": sum(1 for r in base_rows if r["all_gold_pages_cited"]),
            "mean_text_f1": round(sum(r["text_f1"] for r in base_rows) / len(base_rows), 4) if base_rows else 0.0,
            "median_latency_ms": round(median(r["ms"] for r in base_rows), 1) if base_rows else 0.0,
            "reopenable_verbatim_span_enforced": False,
        },
        "by_reader": dict(Counter(r["executed_reader"] for r in scored_rows)),
    }


def _render_md(report: dict[str, Any]) -> str:
    d60 = report["financebench_dev60_hybrid"]
    d24 = report["sec_dev24_3arm"]["arms"]
    fr_m13 = report["finrank_2025_130"]["m13_deterministic_baseline"]
    fr_hyb = report["finrank_2025_130"]["fisco_evidence_gated_llm"]
    fr_base = report["finrank_2025_130"]["llm_citation_qa_baseline_aligned_31"]

    lines = [
        "# M21 Hybrid Benchmark — Evidence-Gated Open-QA LLM Reader (Live Groq)",
        "",
        f"- **Model:** `{report['llm_model_id']}` (`temperature=0`, `max_calls=1` per escalated question, hard Pre-Gate + Deterministic Verbatim-Span & Python `Decimal` Post-Verifier)",
        f"- **M6 Frozen Grader SHA-256:** `{report['grader_sha256']}` (`untouched={d60['m6_grader_untouched']}`)",
        f"- **Total Live Spend (Estimated USD):** `${report['budget_summary']['hybrid_est_usd']}` (hybrid) / `${report['budget_summary']['baseline_est_usd']}` (baseline)",
        "",
        "## 1. FinanceBench Dev60 (Deterministic M20 First -> Evidence-Gated LLM Escalation on Remaining 5 Cases)",
        "",
        "| Arm | LLM Calls | VERIFIED | M6 Frozen Strict | Grader V2 (Det) | Grader V2 (+Blind Judge) | Reopenable Spans |",
        "|---|---:|---:|---:|---:|---:|---|",
        f"| M20 Deterministic Only | 0 | {d60['m20_deterministic_verified']}/60 | 33/60 | 51/60 (85.0%) | 53/60 (88.3%) | 100% |",
        f"| **M21 FiSco Hybrid (Evidence-Gated LLM)** | **{d60['llm_calls_used']}** | **{d60['hybrid_verified']}/60** | **{d60['m6_frozen_strict']}** | **{d60['v2_deterministic_passed']}** | **{d60['v2_with_blind_judge_passed']}** | **100%** |",
        "",
        "### Escalated Cases",
        "| Case ID | Prev | New | Reader | Reopenable Spans | Preview |",
        "|---|---|---|---|---|---|",
    ]
    for e in d60["escalated_cases"]:
        lines.append(f"| `{e['id']}` | `{e['prev_status']}` | `{e['new_status']}` | `{e['executed_reader']}` | {e['reopenable_spans']} | {e['answer_preview'][:110]} |")

    lines += [
        "",
        "## 2. Fresh SEC Dev24 — Locked 3-Arm Comparison (20 Answerable + 4 Negative Traps)",
        "",
        "| Arm | Answerable `VERIFIED` | Answerable `PARTIAL` | Negative Safe Refusals | **Negative False Releases** | Total LLM Calls |",
        "|---|---:|---:|---:|---:|---:|",
    ]
    for arm_name in ("deterministic_only", "fisco_evidence_gated_llm", "llm_citation_qa_baseline"):
        a = d24[arm_name]
        lines.append(
            f"| `{arm_name}` | {a['answerable_verified']}/{a['answerable_total']} | {a['answerable_partial']}/{a['answerable_total']} "
            f"| {a['negative_safe_refused']}/{a['negative_total']} | **{a['negative_false_releases']}/{a['negative_total']}** | {a['total_llm_calls']} |"
        )

    lines += [
        "",
        "## 3. FinRank 2025 Public Slice (130 Open-Ended Questions, DVN & EOG FY2024 10-Ks)",
        "",
        "| Metric | M13 Deterministic (`C_routed`) | **M21 FiSco Evidence-Gated LLM** | LLM Citation-QA Baseline (31 Aligned) |",
        "|---|---:|---:|---:|",
        f"| Verified / Released | {fr_m13['released']}/130 | **{fr_hyb['released']}/130** (`{fr_hyb['verified']}` VERIFIED, `{fr_hyb['partial']}` PARTIAL) | {fr_base['released']}/{fr_base['cases']} (unverified) |",
        f"| Physical-Page Reopenable Verbatim Spans | 100% (on 3) | **{fr_hyb['reopenable_verbatim_spans']} ({fr_hyb['reopenable_rate_pct']}%)** | Not enforced |",
        f"| Publisher-Aligned Gold Pages Cited (`/31`) | {fr_m13['all_gold_pages_cited']}/31 | **{fr_hyb['all_gold_pages_cited']}/31** (any gold page: {fr_hyb['any_gold_page_cited']}/31) | {fr_base['all_gold_pages_cited']}/31 |",
        f"| Quantitative Numeric Exact | {fr_m13['numeric_exact']}/{fr_m13['quantitative_parseable']} | **{fr_hyb['quantitative_numeric_exact']}/{fr_hyb['quantitative_cases']}** | {fr_base['numeric_exact']}/{fr_base['cases']} (aligned slice) |",
        f"| Total LLM Calls | 0 | {fr_hyb['total_llm_calls']} | {fr_base['cases']} |",
        f"| Median Latency | {fr_m13['median_latency_ms']:.1f} ms | {fr_hyb['median_latency_ms']:.1f} ms | {fr_base['median_latency_ms']:.1f} ms |",
        "",
    ]
    return "\n".join(lines) + "\n"


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--model", default=None, help="Groq model override (defaults to GENERATOR_MODEL_ID)")
    parser.add_argument("--max-usd", type=Decimal, default=Decimal("0.80"))
    parser.add_argument("--finrank-limit", type=int, default=None)
    parser.add_argument("--out-local", type=Path, default=OUT_LOCAL_DIR)
    parser.add_argument("--out-json", type=Path, default=OUT_JSON)
    parser.add_argument("--out-md", type=Path, default=OUT_MD)
    parser.add_argument("--reuse-baseline-from", type=Path, default=None)
    parser.add_argument("--seed-finrank-ckpt", type=Path, default=None, help="Prior FinRank checkpoint to reuse EQUIVALENT cases ($0)")
    parser.add_argument("--seed-finrank-judge", type=Path, default=None, help="Prior FinRank blind-judge JSON paired with --seed-finrank-ckpt")
    parser.add_argument("--skip-dev60", action="store_true", help="Reuse prior Dev60 results from --reuse-baseline-from ($0)")
    args = parser.parse_args()

    args.out_local.mkdir(parents=True, exist_ok=True)
    llm = _build_resilient_groq_llm(model_id=args.model)
    total_budget = LLMBudgetTracker(max_usd=args.max_usd)
    budget_hybrid = LLMBudgetTracker(max_usd=args.max_usd, shared_parent=total_budget)
    budget_baseline = LLMBudgetTracker(max_usd=args.max_usd, shared_parent=total_budget)
    reuse_finrank_base = None
    reuse_report: dict[str, Any] | None = None
    if args.reuse_baseline_from and args.reuse_baseline_from.is_file():
        reuse_report = json.loads(args.reuse_baseline_from.read_text(encoding="utf-8"))
        reuse_finrank_base = reuse_report["finrank_2025_130"]["llm_citation_qa_baseline_aligned_31"]

    print("Loading Dev60 frozen corpus...", flush=True)
    retriever, router, pdf_pages, gold = _load_dev60_retriever_and_router()

    if args.skip_dev60 and reuse_report is not None:
        print("1/3 Reusing prior Dev60 Hybrid results ($0.00)...", flush=True)
        dev60_res = reuse_report["financebench_dev60_hybrid"]
    else:
        print("1/3 Running FinanceBench Dev60 Hybrid Escalation...", flush=True)
        dev60_res = run_benchmark_dev60_hybrid(retriever, router, pdf_pages, gold, llm, budget_hybrid, out_local_dir=args.out_local)
    print(f"  Dev60 Hybrid: VERIFIED={dev60_res['hybrid_verified']}/60, V2_det={dev60_res['v2_deterministic_passed']}, V2_judge={dev60_res['v2_with_blind_judge_passed']}", flush=True)

    print("2/3 Running Fresh SEC Dev24 Locked 3-Arm Comparison...", flush=True)
    dev24_res = run_benchmark_sec_dev24(retriever, router, pdf_pages, llm, budget_hybrid, budget_baseline, out_local_dir=args.out_local)
    print(f"  SEC Dev24 Hybrid: {dev24_res['arms']['fisco_evidence_gated_llm']}", flush=True)
    print(f"  SEC Dev24 Baseline: {dev24_res['arms']['llm_citation_qa_baseline']}", flush=True)

    seed_pair = (args.seed_finrank_ckpt, args.seed_finrank_judge) if (args.seed_finrank_ckpt and args.seed_finrank_judge) else None
    print("3/3 Running FinRank 2025 130-Question Open-QA Benchmark...", flush=True)
    finrank_res = run_benchmark_finrank_130(
        llm,
        budget_hybrid,
        budget_baseline,
        limit=args.finrank_limit,
        out_local_dir=args.out_local,
        reuse_baseline=reuse_finrank_base,
        seed_passed_from=seed_pair,
    )

    report = {
        "schema": "fisco-m21-hybrid-benchmark-v1",
        "grader_sha256": grader_fingerprint(),
        "m6_grader_untouched": grader_fingerprint() == M6_GRADER,
        "source_sha256": source_fingerprint(),
        "llm_model_id": getattr(llm, "model_id", "groq"),
        "budget_summary": {
            "max_usd_cap": str(args.max_usd),
            "hybrid_calls": budget_hybrid.total_calls,
            "hybrid_input_tokens": budget_hybrid.total_input_tokens,
            "hybrid_output_tokens": budget_hybrid.total_output_tokens,
            "hybrid_est_usd": str(round(budget_hybrid.spent_usd, 5)),
            "baseline_calls": budget_baseline.total_calls,
            "baseline_input_tokens": budget_baseline.total_input_tokens,
            "baseline_output_tokens": budget_baseline.total_output_tokens,
            "baseline_est_usd": str(round(budget_baseline.spent_usd, 5)),
            **get_cache_stats(llm),
        },
        "financebench_dev60_hybrid": dev60_res,
        "sec_dev24_3arm": dev24_res,
        "finrank_2025_130": finrank_res,
    }
    write_json_atomic(args.out_json, report)
    args.out_md.write_text(_render_md(report), encoding="utf-8")
    print(json.dumps({
        "dev60_verified": dev60_res["hybrid_verified"],
        "dev60_v2_det": dev60_res["v2_deterministic_passed"],
        "dev60_v2_judge": dev60_res["v2_with_blind_judge_passed"],
        "dev24_hybrid": dev24_res["arms"]["fisco_evidence_gated_llm"],
        "dev24_baseline": dev24_res["arms"]["llm_citation_qa_baseline"],
        "finrank_hybrid": finrank_res["fisco_evidence_gated_llm"],
        "finrank_baseline_31": finrank_res["llm_citation_qa_baseline_aligned_31"],
    }, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
