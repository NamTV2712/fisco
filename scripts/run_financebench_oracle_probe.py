"""PR5 FinanceBench Dev 60 — Standard vs Oracle-Evidence Probe, First-Stop-Stage Trace & Margin-Change Upgrade.

Strictly respects the FinanceBench sealed boundary:
- Operates ONLY on the frozen 60-question `development` split.
- NEVER accesses, predicts, or scores the 45-question `validation` split, the
  45-question `held_out` split, or reserved `PFGC`.

Runs all 9 `ABSTAIN` cases under BOTH:
1. `standard_retrieval`: default `statement` retrieval (`FrozenDenseRetriever` + `FinancialStatementRanker`).
2. `oracle_gold_pages`: exact gold pages from the frozen P1 corpus via `_OracleGoldRetriever`.

Both modes execute through the IDENTICAL `SpecialistResearchGraph` (router, reader, calculator, verifier),
recording the exact `first_stop_stage` for all 9 cases, and measuring the 4 target margin-change cases
(`00684, 00720, 00723, 01226`) + full FinanceBench Dev 60 before vs after PR5.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any, Sequence

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from configs.financebench import P1_EMBEDDING_REVISION, P1_INDEX_ID, P1_PAGE_CACHE, P1_RUN
from src.agent.complexity_router import ComplexityRouter, CorpusMap
from src.agent.specialist_graph import SpecialistResearchGraph
from src.retrieval.embedder import Embedder
from src.evaluation.financebench_dataset import FinanceBenchCase
from src.evaluation.filing_dev import development_inputs, development_vectors, judge_dev_answer
from src.local_research import public_result
from src.retrieval.financial_statement_ranker import FinancialStatementRanker
from src.retrieval.frozen_dense import FrozenDenseRetriever
from src.retrieval.pdf_page_cache import FrozenPdfPages

DEFAULT_STATEMENT_RECEIPT = (
    REPO_ROOT / ".local" / "release-20261220" / "final-440c074" / "financebench-dev" / "statement.jsonl"
)
DEFAULT_OUT_MD = REPO_ROOT / "docs" / "FINANCEBENCH_ORACLE_PROBE_DIAGNOSIS.md"
TARGET_MARGIN_CASE_IDS: tuple[str, ...] = (
    "financebench_id_00684",
    "financebench_id_00720",
    "financebench_id_00723",
    "financebench_id_01226",
)


class _OracleGoldRetriever:
    """Oracle retriever serving ONLY exact gold pages from the frozen P1 corpus."""

    supports_concurrent_retrieval = False
    supports_document_scope = True

    def __init__(self, gold_chunks: Sequence[dict[str, Any]], doc_ids: Sequence[str]):
        self._chunks = [dict(c, score=1.0) for c in gold_chunks]
        self.statement_document_ids = tuple(dict.fromkeys(doc_ids))

    def retrieve(self, query: str, *, top_k: int = 10, document_ids: Sequence[str] | None = None, **_: Any) -> list[dict[str, Any]]:
        if document_ids is not None:
            allowed = set(document_ids)
            return [c for c in self._chunks if (c.get("document_id") or c.get("doc_name")) in allowed][:top_k]
        return self._chunks[:top_k]


def _classify_unsupported_bucket(question: str) -> str:
    q = question.casefold()
    if any(k in q for k in ("capital-intensive", "retain card members", "potential events", "guidance")):
        return "out_of_scope_subjective_or_guidance"
    if any(k in q for k in ("non gaap", "adjusted ebit", "exclude the impact", "exclude ", "ebitdar", "worst topline", "biggest drop")):
        return "out_of_scope_custom_nongaap_or_segment_exclusion"
    if any(k in q for k in ("quick ratio", "effective tax rate", "increased its debt", "largest liability", "most (or", "restructuring costs")):
        return "in_scope_candidate_quantitative_metric"
    if any(k in q for k in ("geographies", "registered to trade", "acquisitions", "acquired", "legal battles", "8k filing", "restructuring liability")):
        return "in_scope_candidate_disclosure_or_8k"
    return "other_unsupported"


def classify_first_stop_stage(exec_res: Any) -> str:
    """Determine the first pipeline stage that caused an execution to stop before VERIFIED."""
    status = str(getattr(exec_res, "status", "ABSTAIN"))
    if status == "VERIFIED":
        return "verified"
    sel_path = str(getattr(getattr(exec_res, "selected_path", None), "value", getattr(exec_res, "selected_path", "")))
    if status == "UNSUPPORTED" or sel_path.upper() == "UNSUPPORTED":
        return "routing_unsupported"
    cov = getattr(exec_res, "coverage", None)
    missing = list(getattr(cov, "missing_requirement_ids", ()) or ())
    ver = getattr(exec_res, "verification", None)
    ver_codes = list(getattr(ver, "reason_codes", ()) or ())
    if not getattr(exec_res, "evidence_ids", ()):
        return "retrieval_empty"
    if missing:
        if any("period" in m.casefold() for m in missing):
            return "wrong_period"
        if any("driver" in m.casefold() or "explain" in m.casefold() for m in missing):
            return "missing_explanation"
        return f"missing_operand:{missing[0]}"
    if ver_codes:
        joined = ",".join(ver_codes).casefold()
        if "period" in joined:
            return "wrong_period"
        if "citation" in joined or "support" in joined or "ground" in joined:
            return f"source_rejected:{ver_codes[0]}"
        return f"verifier_blocked:{ver_codes[0]}"
    return f"stopped:{status.lower()}"


def _build_standard_statement_components(companies):
    chunks, vectors = development_vectors(companies)
    pages = FrozenPdfPages.from_run(P1_PAGE_CACHE, P1_RUN, documents=frozenset(c["document_id"] for c in chunks))
    cmap = CorpusMap.from_chunks(chunks, index_generation_id=P1_INDEX_ID)
    router = ComplexityRouter(cmap)
    retriever = FrozenDenseRetriever(
        chunks,
        vectors,
        Embedder(device="cpu", revision=P1_EMBEDDING_REVISION),
        pdf_pages=pages,
        statement_ranker=FinancialStatementRanker(pages, router.extractor),
    )
    return chunks, router, retriever


def run_oracle_probe(
    *,
    statement_receipt: Path = DEFAULT_STATEMENT_RECEIPT,
    out_md: Path = DEFAULT_OUT_MD,
    run_full_dev_60: bool = True,
) -> dict[str, Any]:
    rows, gold = development_inputs(statement_receipt)
    all_cases = {cid: FinanceBenchCase(case_id=cid, company=r["company"], question=r["question"],
        doc_name=r["doc_name"], question_type=r["question_type"], split="development",
        gold_pages=tuple(sorted({e["evidence_page_num"] for e in r["evidence"]}))) for cid,r in gold.items()}
    frozen_chunks, router, std_retriever = _build_standard_statement_components({r["company"] for r in gold.values()})
    source_chunks = {c["chunk_id"]: c for c in frozen_chunks}
    chunks_by_doc_page: dict[tuple[str, int], list[dict[str, Any]]] = {}
    for ch in frozen_chunks:
        doc = str(ch.get("doc_name") or ch.get("document_id") or "")
        pg = int(ch.get("page_number", -1))
        chunks_by_doc_page.setdefault((doc, pg), []).append(ch)

    abstain_rows = [r for r in rows if (r.get("answer") or {}).get("status") == "ABSTAIN"]
    unsupported_rows = [r for r in rows if (r.get("answer") or {}).get("status") == "UNSUPPORTED"]
    verified_rows = [r for r in rows if (r.get("answer") or {}).get("status") == "VERIFIED"]

    std_graph_base = SpecialistResearchGraph(
        router=router, retriever=std_retriever, generator=None, max_correction_passes=1, enable_margin_variance_reader=False
    )
    std_graph_pr5 = SpecialistResearchGraph(
        router=router, retriever=std_retriever, generator=None, max_correction_passes=1, enable_margin_variance_reader=True
    )

    # 1. Run all 9 ABSTAIN cases in BOTH standard_retrieval and oracle_gold_pages modes (baseline vs PR5)
    abstain_diagnostics: list[dict[str, Any]] = []
    for r in abstain_rows:
        cid = r["case_id"]
        fc = all_cases[cid]
        gold_pages = sorted(set(fc.gold_pages))
        gold_chunks: list[dict[str, Any]] = []
        for pg in gold_pages:
            gold_chunks.extend(chunks_by_doc_page.get((fc.doc_name, pg), []))

        ora_ret = _OracleGoldRetriever(gold_chunks, [fc.doc_name])
        ora_graph_base = SpecialistResearchGraph(
            router=router, retriever=ora_ret, generator=None, max_correction_passes=1, enable_margin_variance_reader=False
        )
        ora_graph_pr5 = SpecialistResearchGraph(
            router=router, retriever=ora_ret, generator=None, max_correction_passes=1, enable_margin_variance_reader=True
        )

        std_base_res = std_graph_base.run(fc.question)
        ora_base_res = ora_graph_base.run(fc.question)
        std_pr5_res = std_graph_pr5.run(fc.question)
        ora_pr5_res = ora_graph_pr5.run(fc.question)

        abstain_diagnostics.append(
            {
                "case_id": cid,
                "is_target_margin_case": cid in TARGET_MARGIN_CASE_IDS,
                "company": fc.company,
                "doc_name": fc.doc_name,
                "gold_pages_0based": gold_pages,
                "gold_chunk_count": len(gold_chunks),
                "baseline_std_status": str(std_base_res.status),
                "baseline_std_first_stop": classify_first_stop_stage(std_base_res),
                "baseline_oracle_status": str(ora_base_res.status),
                "baseline_oracle_first_stop": classify_first_stop_stage(ora_base_res),
                "pr5_std_status": str(std_pr5_res.status),
                "pr5_std_first_stop": classify_first_stop_stage(std_pr5_res),
                "pr5_std_citations": [
                    f"{s['document']} p.{s['page']} {s['chunk_id']}"
                    + (f" row {s['table_row']} col {s['table_column']}" if s.get("table_column") is not None else "")
                    for s in public_result(std_pr5_res)["sources"] if s.get("citation")
                ],
                "pr5_std_answer_preview": (std_pr5_res.answer or "")[:240],
                "pr5_oracle_status": str(ora_pr5_res.status),
                "pr5_oracle_first_stop": classify_first_stop_stage(ora_pr5_res),
                "question": fc.question,
            }
        )

    # 2. Verify full FinanceBench Dev 60 under standard `statement` policy (compare exact same graph base vs PR5!)
    full_dev_summary: dict[str, Any] = {}
    if run_full_dev_60:
        counts_base = {"VERIFIED": 0, "PARTIAL": 0, "ABSTAIN": 0, "UNSUPPORTED": 0}
        counts_pr5 = {"VERIFIED": 0, "PARTIAL": 0, "ABSTAIN": 0, "UNSUPPORTED": 0}
        baseline_verified_preserved = 0
        baseline_verified_regressed: list[str] = []
        newly_verified: list[str] = []
        judgments = {}
        for r in rows:
            cid = r["case_id"]
            fc = all_cases[cid]
            base_res = std_graph_base.run(fc.question)
            pr5_res = std_graph_pr5.run(fc.question)
            bst, st = str(base_res.status), str(pr5_res.status)
            requirements = router.extractor.extract(fc.question)
            judgments[cid] = judge_dev_answer(gold[cid], public_result(pr5_res),
                                               requested_scale=requirements.requested_scale, source_chunks=source_chunks)
            counts_base[bst] = counts_base.get(bst, 0) + 1
            counts_pr5[st] = counts_pr5.get(st, 0) + 1
            if bst == "VERIFIED":
                if st == "VERIFIED":
                    baseline_verified_preserved += 1
                else:
                    baseline_verified_regressed.append(f"{cid}:{st}")
            elif st == "VERIFIED":
                newly_verified.append(cid)
        full_dev_summary = {
            "receipt_baseline_verified": len(verified_rows),
            "paired_base_counts": counts_base,
            "pr5_counts": counts_pr5,
            "grounded_correct": sum(v == "grounded_correct" for v in judgments.values()),
            "independent_judgments": judgments,
            "baseline_verified_preserved": baseline_verified_preserved,
            "baseline_verified_regressed": baseline_verified_regressed,
            "newly_verified_cases": newly_verified,
        }

    unsupported_buckets: dict[str, list[dict[str, Any]]] = {}
    for r in unsupported_rows:
        cid = r["case_id"]
        fc = all_cases[cid]
        b = _classify_unsupported_bucket(fc.question)
        unsupported_buckets.setdefault(b, []).append(
            {"case_id": cid, "company": fc.company, "doc_name": fc.doc_name, "question": fc.question}
        )

    target_rows = [x for x in abstain_diagnostics if x["is_target_margin_case"]]
    target_solved_std = sum(1 for x in target_rows if x["pr5_std_status"] == "VERIFIED")
    target_solved_ora = sum(1 for x in target_rows if x["pr5_oracle_status"] == "VERIFIED")

    summary = {
        "schema": "fisco-financebench-dev-oracle-probe-v2",
        "dev_cases_total": len(rows),
        "retrieval_policy_default": "statement",
        "sealed_validation_touched": False,
        "pfgc_touched": False,
        "baseline_counts": {
            "VERIFIED": len(verified_rows),
            "ABSTAIN": len(abstain_rows),
            "UNSUPPORTED": len(unsupported_rows),
        },
        "target_4_margin_cases": {
            "case_ids": list(TARGET_MARGIN_CASE_IDS),
            "solved_standard_retrieval": target_solved_std,
            "solved_oracle_retrieval": target_solved_ora,
        },
        "full_dev_60_comparison": full_dev_summary,
        "abstain_9_diagnostics": abstain_diagnostics,
        "unsupported_triage_counts": {k: len(v) for k, v in sorted(unsupported_buckets.items())},
        "unsupported_buckets": unsupported_buckets,
    }

    md = [
        "# FinanceBench Dev 60 — PR5 Standard vs Oracle Probe & Margin-Change Upgrade",
        "",
        "- **Scope:** Frozen FinanceBench `development` split ONLY (`60` cases). Sealed `validation` (`45`), `held_out` (`45`), and `PFGC` were **NOT** touched.",
        "- **Default Retrieval Policy:** `statement` (kept unchanged).",
        f"- Historical receipt counted {len(verified_rows)}/60 VERIFIED, {len(abstain_rows)} ABSTAIN and {len(unsupported_rows)} UNSUPPORTED. These are release statuses.",
        f"- **Target 4 Margin-Change Cases (`00684, 00720, 00723, 01226`):** **`{target_solved_std}/4`** `VERIFIED` under **standard `statement` retrieval** (`{target_solved_ora}/4` under oracle gold pages).",
    ]
    if full_dev_summary:
        md.append(
            f"- Paired run on 60 development questions: {counts_base['VERIFIED']} baseline releases, "
            f"{counts_pr5['VERIFIED']} candidate releases, {full_dev_summary['grounded_correct']} independently graded correct with linked evidence. "
            f"Previously released cases withheld: {baseline_verified_regressed}."
        )
    md.extend(
        [
            "",
            "## 1. Per-Case First-Stop-Stage Trace (`9 ABSTAIN`: Standard vs Oracle, Baseline vs PR5)",
            "",
            "| Case ID | Company | Target? | Base Std Stop | Base Oracle Stop | PR5 Std Status (Stop) | PR5 Oracle Status (Stop) |",
            "|---|---|---|---|---|---|---|",
        ]
    )
    for x in abstain_diagnostics:
        md.append(
            f"| `{x['case_id']}` | {x['company']} | {'**YES**' if x['is_target_margin_case'] else 'no'} | "
            f"`{x['baseline_std_first_stop']}` | `{x['baseline_oracle_first_stop']}` | "
            f"**`{x['pr5_std_status']}`** (`{x['pr5_std_first_stop']}`) | "
            f"**`{x['pr5_oracle_status']}`** (`{x['pr5_oracle_first_stop']}`) |"
        )
    md.extend(["", "## 2. Target 4 Margin-Change Answers (Standard `statement` Retrieval)", ""])
    for x in target_rows:
        md.append(f"- **`{x['case_id']}` ({x['company']})** → `{x['pr5_std_status']}` (sources: `{x['pr5_std_citations']}`): {x['pr5_std_answer_preview']}")
    md.extend(["", "## 3. Triage of `29 UNSUPPORTED` Cases", "", "| Product Scope Bucket | Count |", "|---|---:|"])
    for b, items in sorted(unsupported_buckets.items()):
        md.append(f"| `{b}` | {len(items)} |")
    out_md.write_text("\n".join(md) + "\n", encoding="utf-8")
    return summary


if __name__ == "__main__":
    res = run_oracle_probe()
    print(json.dumps({k: v for k, v in res.items() if k != "unsupported_buckets"}, ensure_ascii=False, indent=2))
