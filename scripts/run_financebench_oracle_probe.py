"""FinanceBench Dev 60 Oracle-Evidence Probe (`9 ABSTAIN` + `29 UNSUPPORTED` Triage).

Strictly respects the FinanceBench sealed boundary:
- Operates ONLY on the frozen 60-question `development` split.
- NEVER accesses, predicts, or scores the 45-question `validation` split, the
  45-question `held_out` split, or reserved `PFGC`.

For each `ABSTAIN` case under the default `statement` policy:
- Feeds the exact gold evidence chunks from the frozen P1 corpus directly into
  `SpecialistResearchGraph` via an `_OracleGoldRetriever` (bypassing retrieval)
  under the identical `0 LLM` deterministic writer.
- Cleanly separates `retrieval_limited` cases (where perfect retrieval unlocks
  `VERIFIED`) from `reader_or_calculator_limited` cases (where even perfect
  gold pages still fail extraction/calculation/support).
"""

from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any, Sequence

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from configs.financebench import P1_RUN
from src.agent.specialist_graph import SpecialistResearchGraph
from src.evaluation.financebench_dataset import load_financebench_cases
from src.retrieval.frozen_artifacts import load_frozen_corpus

DEFAULT_STATEMENT_RECEIPT = (
    REPO_ROOT / ".local" / "release-20261220" / "final-440c074" / "financebench-dev" / "statement.jsonl"
)
DEFAULT_OUT_MD = REPO_ROOT / "docs" / "FINANCEBENCH_ORACLE_PROBE_DIAGNOSIS.md"


class _OracleGoldRetriever:
    """Test-only oracle retriever that serves ONLY the exact gold pages from the frozen P1 corpus."""

    supports_concurrent_retrieval = False

    def __init__(self, gold_chunks: Sequence[dict[str, Any]], doc_ids: Sequence[str]):
        self._chunks = [dict(c, score=1.0) for c in gold_chunks]
        self.statement_document_ids = tuple(dict.fromkeys(doc_ids))

    def retrieve(self, query: str, *, top_k: int = 10, document_ids: Sequence[str] | None = None, **_: Any) -> list[dict[str, Any]]:
        if document_ids:
            allowed = set(document_ids)
            filtered = [c for c in self._chunks if c.get("document_id") in allowed or c.get("doc_name") in allowed]
            if filtered:
                return filtered[:top_k]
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


def run_oracle_probe(
    *,
    statement_receipt: Path = DEFAULT_STATEMENT_RECEIPT,
    out_md: Path = DEFAULT_OUT_MD,
) -> dict[str, Any]:
    raw_fb = next(Path("data/financebench").rglob("financebench_open_source.jsonl"))
    all_cases = {c.case_id: c for c in load_financebench_cases(raw_fb)}

    rows = [
        json.loads(line)
        for line in statement_receipt.read_text(encoding="utf-8").splitlines()
        if line.strip() and '"case_id"' in line
    ]
    assert len(rows) == 60, f"Expected exact 60 FinanceBench Dev cases, got {len(rows)}"
    # Explicitly verify sealed boundary: PFGC must NEVER appear in the 60 dev cases
    for r in rows:
        c = all_cases[r["case_id"]]
        assert "performance food" not in c.company.casefold() and "pfgc" not in c.doc_name.casefold()

    frozen_chunks = load_frozen_corpus(P1_RUN)
    chunks_by_doc_page: dict[tuple[str, int], list[dict[str, Any]]] = {}
    for ch in frozen_chunks:
        doc = str(ch.get("doc_name") or ch.get("document_id") or "")
        pg = int(ch.get("page_number", -1))
        chunks_by_doc_page.setdefault((doc, pg), []).append(ch)

    abstain_rows = [r for r in rows if (r.get("answer") or {}).get("status") == "ABSTAIN"]
    unsupported_rows = [r for r in rows if (r.get("answer") or {}).get("status") == "UNSUPPORTED"]
    verified_rows = [r for r in rows if (r.get("answer") or {}).get("status") == "VERIFIED"]

    oracle_results: list[dict[str, Any]] = []
    for r in abstain_rows:
        cid = r["case_id"]
        fc = all_cases[cid]
        gold_pages = sorted(set(fc.gold_pages))
        gold_chunks: list[dict[str, Any]] = []
        for pg in gold_pages:
            gold_chunks.extend(chunks_by_doc_page.get((fc.doc_name, pg), []))

        retriever = _OracleGoldRetriever(gold_chunks, [fc.doc_name])
        graph = SpecialistResearchGraph(retriever=retriever, generator=None, max_correction_passes=1)
        exec_res = graph.run(fc.question)
        oracle_status = str(exec_res.status)
        ver_codes = list(exec_res.verification.reason_codes) if exec_res.verification else []
        cov_missing = list(exec_res.coverage.missing_requirement_ids) if exec_res.coverage else []

        if oracle_status == "VERIFIED":
            diagnosis = "retrieval_limited"
        elif not gold_chunks:
            diagnosis = "parser_or_empty_pdf_page_limited"
        else:
            diagnosis = "reader_or_calculator_limited"

        oracle_results.append(
            {
                "case_id": cid,
                "company": fc.company,
                "doc_name": fc.doc_name,
                "gold_pages_0based": gold_pages,
                "gold_chunk_count": len(gold_chunks),
                "baseline_status": "ABSTAIN",
                "oracle_status": oracle_status,
                "diagnosis": diagnosis,
                "verification_reasons": ver_codes,
                "coverage_missing": cov_missing,
                "question": fc.question,
                "oracle_answer_preview": (exec_res.answer or "")[:180],
            }
        )

    unsupported_buckets: dict[str, list[dict[str, Any]]] = {}
    for r in unsupported_rows:
        cid = r["case_id"]
        fc = all_cases[cid]
        b = _classify_unsupported_bucket(fc.question)
        unsupported_buckets.setdefault(b, []).append(
            {"case_id": cid, "company": fc.company, "doc_name": fc.doc_name, "question": fc.question}
        )

    retrieval_limited_cnt = sum(1 for x in oracle_results if x["diagnosis"] == "retrieval_limited")
    reader_limited_cnt = sum(1 for x in oracle_results if x["diagnosis"] == "reader_or_calculator_limited")
    empty_page_cnt = sum(1 for x in oracle_results if x["diagnosis"] == "parser_or_empty_pdf_page_limited")

    summary = {
        "schema": "fisco-financebench-dev-oracle-probe-v1",
        "dev_cases_total": len(rows),
        "sealed_validation_touched": False,
        "pfgc_touched": False,
        "baseline_counts": {
            "VERIFIED": len(verified_rows),
            "ABSTAIN": len(abstain_rows),
            "UNSUPPORTED": len(unsupported_rows),
        },
        "abstain_oracle_breakdown": {
            "retrieval_limited": retrieval_limited_cnt,
            "reader_or_calculator_limited": reader_limited_cnt,
            "parser_or_empty_pdf_page_limited": empty_page_cnt,
        },
        "oracle_cases": oracle_results,
        "unsupported_triage_counts": {k: len(v) for k, v in sorted(unsupported_buckets.items())},
        "unsupported_buckets": unsupported_buckets,
    }

    # Write concise human-readable Markdown report
    md = [
        "# FinanceBench Dev 60 — Oracle-Evidence Probe & UNSUPPORTED Triage",
        "",
        "- **Scope:** Frozen FinanceBench `development` split ONLY (`60` cases). Sealed `validation` (`45`), `held_out` (`45`), and `PFGC` were **NOT** touched.",
        f"- **Baseline (`statement`, 0 LLM):** `{len(verified_rows)} VERIFIED`, `{len(abstain_rows)} ABSTAIN`, `{len(unsupported_rows)} UNSUPPORTED`.",
        f"- **Oracle-Evidence Probe on the `{len(abstain_rows)}` `ABSTAIN` cases:**",
        f"  - `retrieval_limited` (unlocked to `VERIFIED` when given gold pages): **`{retrieval_limited_cnt}/{len(abstain_rows)}`**",
        f"  - `reader_or_calculator_limited` (still fails even with exact gold pages): **`{reader_limited_cnt}/{len(abstain_rows)}`**",
        f"  - `parser_or_empty_pdf_page_limited`: **`{empty_page_cnt}/{len(abstain_rows)}`**",
        "",
        "## 1. Per-Case Oracle Probe Results (`9 ABSTAIN`)",
        "",
        "| Case ID | Company | Gold Pages | Gold Chunks | Oracle Status | Diagnosis | Question |",
        "|---|---|---|---:|---|---|---|",
    ]
    for x in oracle_results:
        md.append(
            f"| `{x['case_id']}` | {x['company']} | `{x['gold_pages_0based']}` | {x['gold_chunk_count']} | `{x['oracle_status']}` | **`{x['diagnosis']}`** | {x['question'][:90]} |"
        )
    md.extend([
        "",
        "## 2. Triage of `29 UNSUPPORTED` Cases",
        "",
        "| Product Scope Bucket | Count |",
        "|---|---:|",
    ])
    for b, items in sorted(unsupported_buckets.items()):
        md.append(f"| `{b}` | {len(items)} |")
    md.append("")
    md.append("## 3. Engineering Decision Implication")
    md.append("")
    if retrieval_limited_cnt == 0:
        md.append(
            "- **0/9 `ABSTAIN` cases are retrieval-limited** under the deterministic writer: upgrading embeddings or rerankers alone would add **0** `VERIFIED` answers on FinanceBench Dev 60. Keep `statement` as default and invest in **reader/calculator & narrative-explanation capabilities** (especially margin-change explanation and Quick Ratio / debt / tax-rate calculations)."
        )
    else:
        md.append(
            f"- **{retrieval_limited_cnt}/{len(abstain_rows)} `ABSTAIN` cases are retrieval-limited**, while **{reader_limited_cnt}/{len(abstain_rows)}** require reader/calculator/narrative upgrades."
        )

    out_md.write_text("\n".join(md) + "\n", encoding="utf-8")
    return summary


if __name__ == "__main__":
    res = run_oracle_probe()
    print(json.dumps({k: v for k, v in res.items() if k != "unsupported_buckets"}, ensure_ascii=False, indent=2))
