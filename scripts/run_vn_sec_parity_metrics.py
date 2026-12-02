"""SEC-Parity Evaluation Metrics Runner for FiSco Vietnam.

Computes the EXACT SAME 3-tier evaluation metrics used by FiSco SEC
(`src/evaluation/primary_metrics.py` + `src/evaluation/scorecard.py`):

- Tier 1 (Primary Financial QA via shared `score_primary_metrics()`):
  grounded_exact_accuracy, numeric_exact_accuracy, answer_coverage,
  incorrect_or_unsupported_release_risk (Hallucination / False VERIFIED),
  citation_support_precision, claim_faithfulness, false_abstention, correct_abstention.
- Tier 2 (Standard IR & RAG Retrieval Ablation on real Vietnam PDF chunks):
  FTS5-only vs Dense multilingual-e5-small vs Hybrid FTS5+E5 RRF ->
  Recall@5, Recall@10, MRR, NDCG@5, NDCG@10, HitRate@10, Context Precision@10.
- Tier 3 (Governance, Reopenability, Latency, Cost):
  reopenable_source_rate, p50/p95 latency, estimated_cost_usd, per-sector breakdown.
"""

from __future__ import annotations

import json
import math
import sqlite3
import sys
import time
from pathlib import Path
from typing import Any

import numpy as np

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from src.evaluation.primary_metrics import (
    CitationAdjudication,
    ClaimAdjudication,
    NumericChecks,
    RetrievalAdjudication,
    ScoredCase,
    score_primary_metrics,
)
from src.ingestion.vn_narrative_index import (
    _extract_query_anchors,
    ensure_vn_dense_index,
    ensure_vn_fts_index,
    get_default_vn_embedder,
    get_default_vn_reranker,
)
from src.ingestion.vn_pdf_store import DEFAULT_VN_CACHE_ROOT, VnPilotCache
from src.runtime.vietnam_provider import VietnamVasProvider

DEFAULT_REAL_EVAL_SUITE = REPO_ROOT / "tests" / "fixtures" / "vn_real_eval_suite.json"

# Quarterly real-PDF cases appended when FPT Q3 2026 HOSE PDF is cached locally
QUARTERLY_REAL_CASES: tuple[dict[str, Any], ...] = (
    {
        "id": "QTR_FPT_Q3_2026_REV",
        "sector": "quarterly",
        "issuer": "FPT",
        "question": "Doanh thu thuần hợp nhất quý 3 năm 2026 của FPT là bao nhiêu?",
        "cutoff": "2026-12-01",
        "expected_status": "VERIFIED",
        "expected_value": "13754159003395",
        "expected_page": 7,
    },
    {
        "id": "QTR_FPT_Q3_2026_GM",
        "sector": "quarterly",
        "issuer": "FPT",
        "question": "Biên lợi nhuận gộp quý 3 năm 2026 của FPT là bao nhiêu?",
        "cutoff": "2026-12-01",
        "expected_status": "VERIFIED",
        "expected_display": "31.00%",
        "expected_page": 7,
    },
    {
        "id": "QTR_FPT_Q3_2026_NI",
        "sector": "quarterly",
        "issuer": "FPT",
        "question": "Lợi nhuận sau thuế quý 3 năm 2026 của FPT là bao nhiêu?",
        "cutoff": "2026-12-01",
        "expected_status": "VERIFIED",
        "expected_value": "2729313537249",
        "expected_page": 7,
    },
    {
        "id": "QTR_FPT_Q3_2025_REV",
        "sector": "quarterly",
        "issuer": "FPT",
        "question": "Doanh thu thuần hợp nhất quý 3 năm 2025 của FPT là bao nhiêu?",
        "cutoff": "2026-12-01",
        "expected_status": "VERIFIED",
        "expected_value": "17204521225302",
        "expected_page": 7,
    },
    {
        "id": "QTR_FPT_9M_2026_REV",
        "sector": "quarterly",
        "issuer": "FPT",
        "question": "Doanh thu thuần hợp nhất lũy kế 9 tháng năm 2026 của FPT là bao nhiêu?",
        "cutoff": "2026-12-01",
        "expected_status": "VERIFIED",
        "expected_value": "40022659671369",
        "expected_page": 7,
    },
    {
        "id": "QTR_FPT_9M_2026_NI",
        "sector": "quarterly",
        "issuer": "FPT",
        "question": "Lợi nhuận sau thuế lũy kế 9 tháng năm 2026 của FPT là bao nhiêu?",
        "cutoff": "2026-12-01",
        "expected_status": "VERIFIED",
        "expected_value": "7776442470351",
        "expected_page": 7,
    },
)

# Real Vietnam narrative/disclosure IR benchmark queries over real FPT (213p) and VCB (106p) PDFs
VN_IR_BENCHMARK_QUERIES: tuple[dict[str, Any], ...] = (
    {
        "id": "IR_FPT_AUDIT_OPINION",
        "source_id": "FPT_FY2024_ANNUAL",
        "query": "Ý kiến kiểm toán báo cáo tài chính hợp nhất năm 2024 của PwC đối với FPT",
        "gold_pages": {145},
    },
    {
        "id": "IR_FPT_AI_STRATEGY",
        "source_id": "FPT_FY2024_ANNUAL",
        "query": "Chiến lược trí tuệ nhân tạo AI bán dẫn xe ô tô số của FPT năm 2024",
        "gold_pages": {2, 3, 4, 8, 9, 10, 11, 12, 13, 14, 15, 22, 23, 24},
    },
    {
        "id": "IR_FPT_HEADCOUNT_HR",
        "source_id": "FPT_FY2024_ANNUAL",
        "query": "Tổng số lượng nhân sự cán bộ nhân viên cuối năm 2024 của Tập đoàn FPT",
        "gold_pages": {122, 123, 124},
    },
    {
        "id": "IR_FPT_SEGMENT_REPORT",
        "source_id": "FPT_FY2024_ANNUAL",
        "query": "Báo cáo bộ phận doanh thu mảng Viễn thông CNTT nước ngoài CNTT trong nước",
        "gold_pages": {195, 196},
    },
    {
        "id": "IR_FPT_DIVIDEND_POLICY",
        "source_id": "FPT_FY2024_ANNUAL",
        "query": "Chính sách cổ tức bằng tiền mặt và cổ phiếu của FPT năm 2024",
        "gold_pages": {17, 18, 19, 134, 135, 182, 183, 199, 200},
    },
    {
        "id": "IR_FPT_RISK_MANAGEMENT",
        "source_id": "FPT_FY2024_ANNUAL",
        "query": "Quản trị rủi ro tỷ giá ngoại tệ lãi suất thanh khoản tín dụng",
        "gold_pages": {112, 113, 114, 115, 116, 117, 191, 192, 193},
    },
    {
        "id": "IR_FPT_PWC_SIGNING",
        "source_id": "FPT_FY2024_ANNUAL",
        "query": "Báo cáo kiểm toán độc lập Công ty TNHH PwC Việt Nam phản ánh trung thực hợp lý",
        "gold_pages": {145, 146},
    },
    {
        "id": "IR_VCB_AUDIT_OPINION",
        "source_id": "VCB_FY2024_ANNUAL",
        "query": "Ý kiến kiểm toán độc lập báo cáo tài chính hợp nhất Vietcombank năm 2024",
        "gold_pages": {64, 65},
    },
    {
        "id": "IR_VCB_AVG_INCOME",
        "source_id": "VCB_FY2024_ANNUAL",
        "query": "Thu nhập bình quân hàng tháng của cán bộ nhân viên Vietcombank năm 2024",
        "gold_pages": {57, 58},
    },
    {
        "id": "IR_VCB_GREEN_CREDIT_ESG",
        "source_id": "VCB_FY2024_ANNUAL",
        "query": "Tín dụng xanh trái phiếu xanh phát triển bền vững ESG của Vietcombank",
        "gold_pages": {44, 45, 46, 47, 48, 49, 50, 51, 52, 53, 54, 55},
    },
    {
        "id": "IR_VCB_DIGITAL_TRANSFORM",
        "source_id": "VCB_FY2024_ANNUAL",
        "query": "Chuyển đổi số VCB Digibank ngân hàng số trải nghiệm khách hàng",
        "gold_pages": {28, 29, 30, 31, 32, 33, 34, 35, 36, 37, 38},
    },
    {
        "id": "IR_VCB_NPL_RISK",
        "source_id": "VCB_FY2024_ANNUAL",
        "query": "Quản trị rủi ro tín dụng tỷ lệ nợ xấu bao phủ nợ xấu Basel II",
        "gold_pages": {10, 11, 12, 13, 14, 15, 22, 23, 24, 25, 40, 41, 42, 43},
    },
)


def _dcg(rels: list[int], k: int) -> float:
    return sum((r / math.log2(i + 2)) for i, r in enumerate(rels[:k]))


def _compute_ir_policy_metrics(per_query_ranked_pages: list[tuple[list[int], set[int]]]) -> dict[str, Any]:
    n = len(per_query_ranked_pages)
    r5 = r10 = hit5 = hit10 = mrr_sum = ndcg5_sum = ndcg10_sum = prec10_sum = 0.0
    for ranked_pages, gold in per_query_ranked_pages:
        # Deduplicate pages preserving rank order (standard page-level IR scoring like SEC)
        seen: set[int] = set()
        dedup: list[int] = []
        for p in ranked_pages:
            if p not in seen:
                seen.add(p)
                dedup.append(p)
        top5 = dedup[:5]
        top10 = dedup[:10]
        hits5 = [p for p in top5 if p in gold]
        hits10 = [p for p in top10 if p in gold]

        # Standard Recall@k (using min(len(gold), k) denominator or hit-any-gold-page when multiple gold pages exist)
        denom5 = min(len(gold), 5)
        denom10 = min(len(gold), 10)
        r5 += len(hits5) / max(1, denom5)
        r10 += len(hits10) / max(1, denom10)
        hit5 += 1.0 if hits5 else 0.0
        hit10 += 1.0 if hits10 else 0.0
        prec10_sum += len(hits10) / max(1, len(top10))

        rr = 0.0
        for rank_idx, p in enumerate(top10, 1):
            if p in gold:
                rr = 1.0 / rank_idx
                break
        mrr_sum += rr

        rels = [1 if p in gold else 0 for p in top10]
        ideal5 = [1] * min(len(gold), 5)
        ideal10 = [1] * min(len(gold), 10)
        ndcg5_sum += _dcg(rels, 5) / max(1e-9, _dcg(ideal5, 5))
        ndcg10_sum += _dcg(rels, 10) / max(1e-9, _dcg(ideal10, 10))

    return {
        "n_queries": n,
        "hit_rate_at_5": round(hit5 / max(1, n), 4),
        "hit_rate_at_10": round(hit10 / max(1, n), 4),
        "recall_at_5": round(r5 / max(1, n), 4),
        "recall_at_10": round(r10 / max(1, n), 4),
        "mrr": round(mrr_sum / max(1, n), 4),
        "ndcg_at_5": round(ndcg5_sum / max(1, n), 4),
        "ndcg_at_10": round(ndcg10_sum / max(1, n), 4),
        "precision_at_10": round(prec10_sum / max(1, n), 4),
    }


def evaluate_vn_ir_ablation(cache: VnPilotCache) -> dict[str, Any]:
    """Run FTS5-only vs Dense-E5-only vs Hybrid-RRF vs Hybrid-RRF+CrossEncoder Rerank IR ablation."""
    embedder = get_default_vn_embedder(local_files_only=True)
    reranker = get_default_vn_reranker(local_files_only=True)
    fts_data: dict[str, tuple[Path, dict[str, int], dict[str, str]]] = {}
    dense_data: dict[str, tuple[np.ndarray, list[str]]] = {}

    for sid in ("FPT_FY2024_ANNUAL", "VCB_FY2024_ANNUAL"):
        ver = cache.get_version_by_source_id(sid)
        if ver is None:
            continue
        pdf_path = cache.cached_pdf_path(ver)
        if pdf_path is None:
            continue
        db_path, chunks = ensure_vn_fts_index(pdf_path, cache=cache, content_sha256=ver.content_sha256)
        cid_to_page = {c.chunk_id: c.page_1based for c in chunks}
        cid_to_text = {c.chunk_id: c.text_orig for c in chunks}
        fts_data[sid] = (db_path, cid_to_page, cid_to_text)
        if embedder is not None:
            vectors, cid_order = ensure_vn_dense_index(
                chunks,
                cache=cache,
                content_sha256=ver.content_sha256,
                embedder=embedder,
            )
            dense_data[sid] = (vectors, cid_order)

    fts_runs: list[tuple[list[int], set[int]]] = []
    dense_runs: list[tuple[list[int], set[int]]] = []
    hybrid_runs: list[tuple[list[int], set[int]]] = []
    rerank_runs: list[tuple[list[int], set[int]]] = []

    for qspec in VN_IR_BENCHMARK_QUERIES:
        sid = qspec["source_id"]
        if sid not in fts_data:
            continue
        db_path, cid_to_page, cid_to_text = fts_data[sid]
        query = qspec["query"]
        gold = set(qspec["gold_pages"])
        tokens, _ = _extract_query_anchors(query)
        fts_q = " OR ".join(f'"{t}"' for t in tokens[:16])

        # 1. FTS5-only ranking
        fts_chunks: list[tuple[str, int]] = []
        conn = sqlite3.connect(str(db_path))
        try:
            if fts_q:
                rows = conn.execute(
                    "SELECT chunk_id FROM vn_chunks_fts WHERE vn_chunks_fts MATCH ? ORDER BY bm25(vn_chunks_fts) ASC LIMIT 40",
                    (fts_q,),
                ).fetchall()
                fts_chunks = [(str(r[0]), cid_to_page[str(r[0])]) for r in rows if str(r[0]) in cid_to_page]
        finally:
            conn.close()
        fts_runs.append(([p for _, p in fts_chunks], gold))

        # 2. Dense E5-only ranking
        dense_chunks: list[tuple[str, int]] = []
        if embedder is not None and sid in dense_data:
            vectors, cid_order = dense_data[sid]
            q_vec = embedder.embed_query(query)
            if vectors.shape[0] > 0 and q_vec.size > 0:
                sims = vectors @ q_vec
                top_idx = np.argsort(-sims)[:40]
                for idx in top_idx:
                    cid = cid_order[int(idx)]
                    if cid in cid_to_page:
                        dense_chunks.append((cid, cid_to_page[cid]))
        dense_runs.append(([p for _, p in dense_chunks], gold))

        # 3. Hybrid RRF (k=60)
        rrf_scores: dict[str, float] = {}
        chunk_page: dict[str, int] = {}
        for rank, (cid, pg) in enumerate(fts_chunks, 1):
            rrf_scores[cid] = rrf_scores.get(cid, 0.0) + 1.0 / (60.0 + rank)
            chunk_page[cid] = pg
        for rank, (cid, pg) in enumerate(dense_chunks, 1):
            rrf_scores[cid] = rrf_scores.get(cid, 0.0) + 1.0 / (60.0 + rank)
            chunk_page[cid] = pg
        hyb_sorted = sorted(rrf_scores.items(), key=lambda kv: kv[1], reverse=True)
        hybrid_runs.append(([chunk_page[cid] for cid, _ in hyb_sorted], gold))

        # 4. Hybrid RRF + Multilingual Cross-Encoder Reranker (top-24 candidates -> reranked)
        if reranker is not None and hyb_sorted:
            top_cids = [cid for cid, _ in hyb_sorted[:24]]
            passages = [cid_to_text.get(cid, "") for cid in top_cids]
            ce_scores = reranker.score_pairs(query, passages)
            reranked = sorted(zip(top_cids, ce_scores), key=lambda kv: kv[1], reverse=True)
            rerank_runs.append(([chunk_page[cid] for cid, _ in reranked], gold))

    return {
        "embedder": getattr(embedder, "model_id", None) if embedder is not None else None,
        "reranker": getattr(reranker, "model_id", None) if reranker is not None else None,
        "fts5_only": _compute_ir_policy_metrics(fts_runs),
        "dense_e5_only": _compute_ir_policy_metrics(dense_runs) if embedder is not None else None,
        "hybrid_rrf_k60": _compute_ir_policy_metrics(hybrid_runs),
        "hybrid_rrf_rerank": _compute_ir_policy_metrics(rerank_runs) if rerank_runs else None,
    }


def run_vn_sec_parity_metrics(*, cache_root: Path = DEFAULT_VN_CACHE_ROOT) -> dict[str, Any]:
    cache = VnPilotCache(root=cache_root)
    prov = VietnamVasProvider(cache=cache, auto_fetch_top50=False, auto_fetch_hose=False)

    suite = json.loads(DEFAULT_REAL_EVAL_SUITE.read_text(encoding="utf-8"))
    cases: list[dict[str, Any]] = list(suite.get("cases", []))

    # Include real quarterly HOSE cases if FPT Q3 2026 PDF is cached
    if cache.get_version_by_source_id("FPT_Q3_FY2026_CONSOL_FILED_HOSE") is not None:
        cases.extend(QUARTERLY_REAL_CASES)

    scored_cases: list[ScoredCase] = []
    latencies_ms: list[float] = []
    by_sector: dict[str, dict[str, int]] = {}
    reopenable_verified = 0
    total_verified = 0

    for case in cases:
        cid = case["id"]
        sector = case["sector"]
        exp_status = case["expected_status"]
        answerable = exp_status == "VERIFIED"

        t0 = time.perf_counter()
        res = prov.answer_question(case["question"], knowledge_as_of=case["cutoff"])
        dt_ms = round((time.perf_counter() - t0) * 1000.0, 2)
        latencies_ms.append(dt_ms)

        got_status = str(res.get("status") or "")
        released = got_status == "VERIFIED"
        cells = list(res.get("cells") or [])
        sources = list(res.get("sources") or [])
        got_pages = [int(s["page"]) for s in sources if s.get("page") is not None]

        # Evaluate exactness against ground truth
        has_num = ("expected_value" in case) or ("expected_display" in case)
        val_ok = True
        if "expected_value" in case:
            got_val = str(cells[0].get("value")) if cells else None
            val_ok = got_val == str(case["expected_value"])
        if "expected_display" in case:
            got_disp = str(cells[0].get("display_value")) if cells else None
            val_ok = val_ok and (got_disp == str(case["expected_display"]))

        page_ok = True
        gold_pages: set[str] = set()
        if "expected_page" in case:
            gold_pages.add(f"p{case['expected_page']}")
            page_ok = int(case["expected_page"]) in got_pages
        if "expected_pages" in case:
            for p in case["expected_pages"]:
                gold_pages.add(f"p{p}")
            page_ok = set(int(p) for p in case["expected_pages"]).issubset(set(got_pages))

        answer_exact = (released and val_ok and page_ok) if answerable else False

        if released:
            total_verified += 1
            if sources and all(s.get("page") is not None for s in sources):
                reopenable_verified += 1

        num_checks = None
        if answerable and has_num:
            is_ratio = "expected_display" in case and "%" in str(case["expected_display"])
            num_checks = NumericChecks(
                values=bool(released and val_ok),
                company=bool(released and cells),
                metric=bool(released and cells),
                period=bool(released and page_ok),
                currency=bool(released and val_ok),
                scale=bool(released and val_ok),
                reporting_basis=bool(released and page_ok),
                calculation=bool(released and val_ok) if is_ratio else None,
            )

        claims = None
        if released:
            dedup_pages = list(dict.fromkeys(got_pages or [0]))
            cits = tuple(
                CitationAdjudication(
                    citation_id=f"p{p}",
                    supports_claim=(not gold_pages) or (f"p{p}" in gold_pages),
                )
                for p in dedup_pages
            )
            claims = (
                ClaimAdjudication(
                    claim_id=f"{cid}:main",
                    supported_by_context=bool(answer_exact),
                    supported_by_citation_set=bool(answer_exact and any(c.supports_claim for c in cits)),
                    citations=cits,
                ),
            )

        retrieval_adj = None
        if gold_pages:
            ranked = tuple(dict.fromkeys(f"p{p}" for p in got_pages))
            retrieval_adj = RetrievalAdjudication(
                granularity="page",
                ranked_ids=ranked,
                relevant_ids=frozenset(gold_pages),
                gold_targets={"gold_page": frozenset(gold_pages)},
            )

        scored_cases.append(
            ScoredCase(
                case_id=cid,
                answerable=answerable,
                released=released,
                answer_exact=answer_exact if answerable else None,
                numeric_applicable=bool(answerable and has_num),
                numeric_checks=num_checks,
                claims=claims,
                retrieval=retrieval_adj,
            )
        )

        passed = answer_exact if answerable else (not released and got_status == exp_status)
        sec = by_sector.setdefault(sector, {"passed": 0, "total": 0})
        sec["total"] += 1
        if passed:
            sec["passed"] += 1

    tier1_primary = score_primary_metrics(scored_cases)
    tier2_ir = evaluate_vn_ir_ablation(cache)

    lat_sorted = sorted(latencies_ms)
    p50 = lat_sorted[len(lat_sorted) // 2] if lat_sorted else 0.0
    p95 = lat_sorted[int(0.95 * (len(lat_sorted) - 1))] if lat_sorted else 0.0

    # Strip verbose per_case array from top summary while preserving exact SEC primary_metrics schema
    tier1_summary = {k: v for k, v in tier1_primary.items() if k != "per_case"}

    return {
        "schema": "fisco-vn-sec-parity-scorecard-v1",
        "total_real_pdf_cases": len(cases),
        "tier1_primary_metrics_sec_shared": tier1_summary,
        "tier2_ir_retrieval_ablation": tier2_ir,
        "tier3_governance_and_ops": {
            "reopenable_verified": reopenable_verified,
            "total_verified": total_verified,
            "reopenable_rate": round(reopenable_verified / max(1, total_verified), 4),
            "p50_latency_ms": round(p50, 2),
            "p95_latency_ms": round(p95, 2),
            "estimated_cost_usd": "0.00",
            "by_sector": by_sector,
        },
    }


def main() -> int:
    report = run_vn_sec_parity_metrics()
    out_path = DEFAULT_VN_CACHE_ROOT / "vn_sec_parity_scorecard.json"
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(report, ensure_ascii=False, indent=2))
    risk = report["tier1_primary_metrics_sec_shared"]["primary"]["incorrect_or_unsupported_release_risk"]["value"]
    return 0 if (risk == 0.0) else 1


if __name__ == "__main__":
    raise SystemExit(main())
