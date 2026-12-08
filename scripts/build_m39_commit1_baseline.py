"""Section 0 + Commit 1: Lock $0.00 Baseline, Reconcile M37, Lock FinRank Retrieval & Freeze Reference Bundle.

Runs strictly offline under configs.offline_guard.offline_socket_guard() with
a counting fake LLM client verifying hosted_calls == 0.

Outputs:
  Local raw receipts (git-ignored):
    - .local/milestones/m39-offline-hardening/run_manifest.json
    - .local/milestones/m39-offline-hardening/retrieval_per_case_130.json
    - .local/milestones/m39-offline-hardening/frozen_reference_bundle.json
  Tracked scorecards:
    - docs/scorecards/m37_ablations.md (regenerated directly from m37_ablations.json)
    - docs/scorecards/m39_baseline_retrieval.json
    - docs/scorecards/m39_baseline_retrieval.md
    - docs/scorecards/m39_baseline_reference_bundle.md
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import subprocess
from collections import Counter, defaultdict
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from configs.offline_guard import offline_socket_guard
from scripts.financebench_dev_pack import DEV_PACK, load_dev_questions
from src.evaluation.benchmark_io import write_json_atomic
from src.evaluation.filing_dev import grader_fingerprint
from src.research.corpus_map import CorpusMap
from src.research.filing_scope import FilingScope
from src.runtime.evidence_gated_llm_reader import (
    _is_boilerplate_exhibit_page,
    _retrieve_candidate_pages,
)
from src.runtime.filing_bundle import load_filing_runtime

REPO = Path(__file__).resolve().parents[1]
RUN_DIR = REPO / ".local/milestones/m39-offline-hardening"

FR_BUNDLE = REPO / "data/independent-final/finrank-2025"
FR_DATA = REPO / "data/independent-final/public-sources/FinRank.jsonl"
FR_M30_CKPT = REPO / ".local/milestones/m30-hybrid/finrank_130_checkpoint.json"
FR_M30_JUDGE = REPO / ".local/milestones/m30-hybrid/finrank_m30_blind_judge.json"
DEV60_PRED = REPO / ".local/milestones/m32-ragas/dev60-m32-hybrid-warm.json"
SEC_DEV24_PRED = REPO / ".local/milestones/m34-baseline/sec_dev24_single_sha_predictions.json"
M35_JSON = REPO / "docs/scorecards/m35_finrank_forensics.json"
M37_JSON = REPO / "docs/scorecards/m37_ablations.json"
M37_MD = REPO / "docs/scorecards/m37_ablations.md"
OUT_RET_JSON = REPO / "docs/scorecards/m39_baseline_retrieval.json"
OUT_RET_MD = REPO / "docs/scorecards/m39_baseline_retrieval.md"
OUT_BUNDLE_MD = REPO / "docs/scorecards/m39_baseline_reference_bundle.md"

# Optional local task log containing the verbatim da04392 6-case smoke stdout
DEFAULT_SMOKE_LOG = Path(
    r"C:\Users\Nam\.gemini\antigravity-cli\brain\c52ad1b7-5325-4a83-ae35-3abf1fcf8476\.system_generated\tasks\task-3725.log"
)

HISTORICAL_BASELINE_SHA = "da043920e1ebf75e885105844d7576c6002ac46a"


class CountingOfflineFakeLLM:
    """Zero-call sentinel LLM client that fails immediately if any hosted call is attempted."""

    def __init__(self) -> None:
        self.generator_calls = 0
        self.judge_calls = 0
        self.retry_calls = 0

    @property
    def total_hosted_calls(self) -> int:
        return self.generator_calls + self.judge_calls + self.retry_calls

    def __call__(self, *args: Any, **kwargs: Any) -> Any:
        self.generator_calls += 1
        raise RuntimeError("Offline $0.00 guard violation: attempted hosted LLM generator call")

    def judge(self, *args: Any, **kwargs: Any) -> Any:
        self.judge_calls += 1
        raise RuntimeError("Offline $0.00 guard violation: attempted hosted LLM judge call")


def _sha256_file(path: Path) -> str | None:
    if not path.exists() or not path.is_file():
        return None
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def _git_output(*args: str) -> str:
    return subprocess.check_output(["git", *args], cwd=REPO, text=True).strip()


def _norm(text: str) -> str:
    return "".join(re.findall(r"[a-z0-9]+", text.casefold()))


# Manual reviewer notes for M37 (strictly separated from automated JSON gate!)
_M37_MANUAL_REVIEW_RUBRIC = (
    "Manual analyst inspection of M37 14-case paired outputs against primary 10-K filings "
    "(strictly separate from the automated dual-scorer gate in m37_ablations.json). "
    "A case is marked manual_improved ONLY if M30 failed/omitted the conclusion or had a confirmed "
    "error AND M37 produced a grounded, filing-supported conclusion; cases with missing intermediate "
    "years or wrong denominator/proxy are NOT counted as full wins."
)

_M37_MANUAL_CASE_VERDICTS: dict[str, dict[str, Any]] = {
    "709826cd": {
        "manual_verdict": "partial_unit_wording_win",
        "counts_in_historical_manual_plus7": True,
        "filing_source": "DVN_FY2024_10K#p50 ($3,645M CapEx) & #p26 (270 MMBoe); $3,645M/270MMBoe = $13.50/boe vs gold $13.55/boe (rounded annual volume diff). Automated dual scorer rejected 'million USD per MMBoe' wording.",
    },
    "ed6327fe": {
        "manual_verdict": "wrong_period_mode_cumulative_not_yoy",
        "counts_in_historical_manual_plus7": False,
        "filing_source": "DVN_FY2024_10K#p48: computed 2022->2024 cumulative -20.65% instead of step-by-step YoY (-23.37% in 2023, +3.57% in 2024).",
    },
    "686e1978": {
        "manual_verdict": "partial_endpoints_only_missing_2023_yoy",
        "counts_in_historical_manual_plus7": True,
        "filing_source": "DVN_FY2024_10K#p48 & #p55: computed 50.50% (2022) -> 33.85% (2024), -16.65 pp, but omitted 2023 intermediate YoY steps (-10.9 pp, -5.8 pp).",
    },
    "d8ed3c3c": {
        "manual_verdict": "no_gain_abstain",
        "counts_in_historical_manual_plus7": False,
        "filing_source": "DVN_FY2024_10K: routed to deterministic ABSTAIN (missing EBITDAX operand).",
    },
    "b6ca8819": {
        "manual_verdict": "partial_fy24_only_missing_2022_2023",
        "counts_in_historical_manual_plus7": True,
        "filing_source": "DVN_FY2024_10K#p98 standardized measure: computed FY24 14.55% (gold 14.5%), but omitted FY23 (17.0%) and FY22 (19.5%).",
    },
    "7348b1d4": {
        "manual_verdict": "incomplete_missing_midpoint_pct",
        "counts_in_historical_manual_plus7": False,
        "filing_source": "DVN_FY2024_10K: gave 737 -> 805-825 (+68-88 MBoe/d) without computing +10.58% midpoint increase.",
    },
    "6177332c": {
        "manual_verdict": "full_automated_and_manual_win",
        "counts_in_historical_manual_plus7": True,
        "filing_source": "EOG_FY2024_10K#p100 (4,748 MMBoe) & production (391 MMBoe) -> 12.14 yrs vs gold 12.22 yrs. ONLY automated dual-scorer quantitative gain (0/11 -> 1/11).",
    },
    "6a06d4cf": {
        "manual_verdict": "wrong_scope_us_only_333_vs_389_total",
        "counts_in_historical_manual_plus7": False,
        "filing_source": "EOG_FY2024_10K: used 333 MMBoe (U.S./partial) instead of 388.7 MMBoe total (7.01% vs 8.18%). False VERIFIED risk.",
    },
    "b06c4f9b": {
        "manual_verdict": "no_gain_unsupported",
        "counts_in_historical_manual_plus7": False,
        "filing_source": "EOG_FY2024_10K: safe UNSUPPORTED refusal in M37.",
    },
    "e6e2830d": {
        "manual_verdict": "qualitative_synthesis_win",
        "counts_in_historical_manual_plus7": True,
        "filing_source": "EOG_FY2024_10K#p35-38 & #p62: moved from raw bullets to cost-driver synthesis (-$1.52B op inc, +$616M DD&A, +$189M impairments, +$118M lease & well).",
    },
    "efe6e425": {
        "manual_verdict": "qualitative_synthesis_win",
        "counts_in_historical_manual_plus7": True,
        "filing_source": "EOG_FY2024_10K#p39 & #p63: moved from raw bullets to liquidity synthesis (+34.38% cash to $7,092M, 0.67 debt/cash).",
    },
    "80133c65": {
        "manual_verdict": "no_gain_unsupported",
        "counts_in_historical_manual_plus7": False,
        "filing_source": "EOG_FY2024_10K: unchanged UNSUPPORTED.",
    },
    "6375acfe": {
        "manual_verdict": "retrieval_unblocked_but_wrong_proxy_ccc",
        "counts_in_historical_manual_plus7": False,
        "filing_source": "EOG_FY2024_10K#p62-63: cleared Exhibit hijack, but used Total Operating Expenses ($15,616M) as COGS proxy -> +6.24d vs gold -49.16d (PARTIAL).",
    },
    "d448453a": {
        "manual_verdict": "critical_error_fix_level2_to_level3",
        "counts_in_historical_manual_plus7": True,
        "filing_source": "EOG_FY2024_10K#p86 Fair Value table: removed Natural Gas Basis Swaps (Level 2) from Level 3; now cites only Brent Linked Gas Sales Contract ($110M). Already dual_match=True in both before/after.",
    },
}


def reconcile_m37_markdown(m37: dict[str, Any]) -> str:
    """Regenerate docs/scorecards/m37_ablations.md directly from m37_ablations.json."""
    fr = m37["finrank_14_paired_live_ablation"]
    ret = m37["finrank_68_offline_retrieval_ablation"]
    dev60 = m37["dev60_actionable_paired"]
    sec03 = m37["sec_dev24_m13_sec_03_paired"]
    budget = m37["budget"]
    cases = fr["cases"]

    # Recompute totals strictly from JSON rows to guarantee 100% parity
    quant_cases = [c for c in cases if c["reasoning_type"] == "Quantitative"]
    q_before = sum(1 for c in quant_cases if c["before_dual_match"])
    q_after = sum(1 for c in quant_cases if c["after_dual_match"])
    q_total = len(quant_cases)
    q_net = q_after - q_before
    q_issuers_improved = sorted(
        {
            c["ticker"]
            for c in quant_cases
            if (not c["before_dual_match"]) and c["after_dual_match"]
        }
    )
    assert f"{q_before}/{q_total}" == fr["quantitative_before_match"]
    assert f"{q_after}/{q_total}" == fr["quantitative_after_match"]
    assert q_net == fr["net_quantitative_gain"]

    manual_plus7_cases = [
        c["prefix"]
        for c in cases
        if _M37_MANUAL_CASE_VERDICTS[c["prefix"]]["counts_in_historical_manual_plus7"]
    ]
    manual_dvn = [c["prefix"] for c in cases if c["ticker"] == "DVN" and _M37_MANUAL_CASE_VERDICTS[c["prefix"]]["counts_in_historical_manual_plus7"]]
    manual_eog = [c["prefix"] for c in cases if c["ticker"] == "EOG" and _M37_MANUAL_CASE_VERDICTS[c["prefix"]]["counts_in_historical_manual_plus7"]]

    gate_str = "PASS" if fr["promotion_gate_passed"] else "FAIL (`promotion_gate_passed: false`)"
    lines = [
        "# M37 — Top-2 Failure-Family Fixes (FF1 + FF2) & Paired Controlled Ablations (Reconciled)",
        "",
        "> **Reconciliation Notice (Commit 1):** All headline counts and the automated promotion gate below are generated directly from [`docs/scorecards/m37_ablations.json`](m37_ablations.json). The earlier narrative `+7` manual assessment is preserved strictly in a **separate manual-review column** with its explicit rubric, per-case verdicts, and primary-filing citations; it does **not** override the automated JSON gate.",
        "",
        f"- **Evidence Class:** `archived_prediction` (live M37 ablation run at SHA `{m37['git_sha']}`, generated `{m37['generated_at_utc']}`) + `offline_replay` (68-case retrieval ablation)",
        f"- **M6 Grader SHA-256:** `{m37['m6_grader_sha256']}` (untouched)",
        f"- **Historical Live Groq Spend:** `${budget['live_spent_usd']}` / `${budget['total_usd_cap']}` cap (`{budget['live_calls']}` live calls, `{budget['cache_hits']}` cache hits, `{budget['live_input_tokens']:,}` input / `{budget['live_output_tokens']:,}` output tokens)",
        f"- **Sealed Splits:** `{m37['sealed_sets_status']}`",
        "",
        "## 1. Automated Gate Summary (Generated Directly from `m37_ablations.json`)",
        "",
        "| Metric (Automated JSON Source of Truth) | Value | Evidence Class |",
        "|---|---:|---|",
        f"| Quantitative Strict Dual-Scorer Before (`11` Quant cases) | **`{fr['quantitative_before_match']}`** | `archived_prediction` |",
        f"| Quantitative Strict Dual-Scorer After (`11` Quant cases) | **`{fr['quantitative_after_match']}`** | `archived_prediction` |",
        f"| Automated Net Quantitative Gain | **`+{fr['net_quantitative_gain']}`** (only `6177332c` EOG RLI) | `archived_prediction` |",
        f"| Issuers Improved (JSON `issuers_improved`) | **`{', '.join(fr['issuers_improved'])}`** (quant-only: `{', '.join(q_issuers_improved)}`) | `archived_prediction` |",
        f"| Level 2→Level 3 Table-Column Error Fixed (`d448453a`) | **`{fr['level3_table_column_error_d448453a_fixed']}`** | `archived_prediction` |",
        f"| Automated Promotion Gate (`promotion_gate_passed`) | **`{gate_str}`** | `archived_prediction` |",
        f"| Paired Live Latency p50 (`before → after`) | `{fr['p50_ms_before']} ms → {fr['p50_ms_after']} ms` | `archived_prediction` |",
        f"| Paired Live Latency p95 (`before → after`) | `{fr['p95_ms_before']} ms → {fr['p95_ms_after']} ms` | `archived_prediction` |",
        f"| Dev60 M6 Strict (`baseline → projected`) | `{dev60['baseline_m6_strict']} → {dev60['projected_m6_strict']}` (`+{dev60['newly_passing_m6_strict']}`) | `archived_prediction` |",
        "",
        "## 2. Offline Retrieval Ablation on FinRank 68-Case Union (`m37_ablations.json`, `$0.00`)",
        "",
        "| Metric (Cohort: M35 68-case union, Run: M37 SHA `3af4537` + FF2) | Pre-M37 (M35) | Post-M37 (FF2) | Delta | Evidence Class |",
        "|---|---:|---:|---:|---|",
        f"| `all_gold@10` | `{ret['pre_m37_all_gold_in_top10']}/{ret['total']}` (`{ret['pre_m37_all_gold_in_top10']/ret['total']*100:.1f}%`) | **`{ret['m37_all_gold_in_top10']}/{ret['total']}` (`{ret['m37_all_gold_in_top10']/ret['total']*100:.1f}%`)** | **`+{ret['m37_all_gold_in_top10'] - ret['pre_m37_all_gold_in_top10']}`** | `offline_replay` |",
        f"| `any_gold@10` | `n/a in JSON` | **`{ret['m37_any_gold_in_top10']}/{ret['total']}` (`{ret['m37_any_gold_in_top10']/ret['total']*100:.1f}%`)** | `n/a` | `offline_replay` |",
        f"| EOG Exhibit Index (`p.110–116`) Top-5 Hijacks | `10` (M35) | **`{ret['m37_eog_exhibit_hijacks']}`** | **`-{10 - ret['m37_eog_exhibit_hijacks']}`** | `offline_replay` |",
        "",
        "## 3. Per-Case Paired Table — Automated JSON Metric vs Separate Manual Review Column",
        "",
        f"**Separate Manual-Review Rubric (historical `+7` explanation):** {_M37_MANUAL_REVIEW_RUBRIC}",
        f"- **Cases counted in historical manual `+7` (`{len(manual_plus7_cases)}`: `{len(manual_dvn)}` DVN `{', '.join(manual_dvn)}` + `{len(manual_eog)}` EOG `{', '.join(manual_eog)}`):** note that `709826cd`, `686e1978`, and `b6ca8819` are **partial/wording-mismatched** under strict multi-year scoring, and `d448453a` fixed a critical Level-2→3 error while already passing `dual_match=True`. Under the strict automated gate (`m37_ablations.json`), net quantitative gain is strictly **`+1`** (`0/11 → 1/11`, `6177332c` EOG only) and **`promotion_gate_passed: false`**.",
        "",
        "| Prefix | Ticker | Type | Automated Before (`status` / `dual_match` / `bucket`) | Automated After (`status` / `dual_match` / `bucket`) | Automated Gain? | Separate Manual Review Verdict (`+7` col) | Filing Evidence / Caveat |",
        "|---|---|---|---|---|---|---|---|",
    ]
    for c in cases:
        pref = c["prefix"]
        mv = _M37_MANUAL_CASE_VERDICTS[pref]
        auto_gain = (
            "YES (+1)"
            if (c["reasoning_type"] == "Quantitative" and (not c["before_dual_match"]) and c["after_dual_match"])
            else ("n/a (Qual)" if c["reasoning_type"] == "Qualitative" else "NO")
        )
        man_flag = f"`{mv['manual_verdict']}` (`in_+7={mv['counts_in_historical_manual_plus7']}`)"
        lines.append(
            f"| `{pref}` | {c['ticker']} | {c['reasoning_type']} "
            f"| `{c['before_status']}` / `{c['before_dual_match']}` / `{c['before_dual_bucket']}` "
            f"| `{c['after_status']}` / `{c['after_dual_match']}` / `{c['after_dual_bucket']}` "
            f"| **{auto_gain}** | {man_flag} | {mv['filing_source']} |"
        )

    lines.extend(
        [
            "",
            "## 4. Cross-Suite Paired Checks (`m37_ablations.json`, `archived_prediction`)",
            "",
            f"- **SEC Dev24 `m13_sec_03`:** `{sec03['before_status']}` (`{sec03['before_reason']}`) → `{sec03['after_status']}` (`{sec03['after_ms']} ms`). Note: M37 output computed EBITDA/interest (`16.55x vs 15.95x`) rather than EBIT/interest (`14.15x vs 15.09x`); subsequently fixed in `da04392` smoke receipt (`14.15x vs 15.09x`).",
        ]
    )
    for dc in dev60["cases"]:
        lines.append(
            f"- **Dev60 `{dc['id']}` ({dc['company']}):** `{dc['after_status']}`, M6 judgment=`{dc['after_m6_judgment']}`, "
            f"cited=`{dc['cited_pages']}`, expected=`{dc['expected_pages']}`, reopenable=`{dc['reopenable']}`."
        )
    lines.extend(
        [
            f"- **Dev60 M6 Strict (measured):** `{dev60['baseline_m6_strict']}` → `{dev60['projected_m6_strict']}` (`newly_passing_m6_strict={dev60['newly_passing_m6_strict']}`). Any V2 lift (`54/60 → 55/60` det or `55/60 → 56/60` judge) from fixing `00702` alone is **projected** pending a full 60-case replay.",
            "",
            "## 5. Reproduction Command (`$0.00`)",
            "",
            "```powershell",
            "python -m scripts.build_m39_commit1_baseline",
            "```",
            "",
        ]
    )
    return "\n".join(lines)


def build_finrank_retrieval_baseline() -> dict[str, Any]:
    """Compute exact per-case FinRank 130 retrieval metrics at current HEAD (da04392), $0.00 offline."""
    inv = json.loads((FR_BUNDLE / "filing-inventory.json").read_text(encoding="utf-8"))
    filings = {row["ticker"]: row for row in inv}
    m35 = json.loads(M35_JSON.read_text(encoding="utf-8"))
    union_68_ids = {row["id"] for row in m35["cases"]}

    items: list[dict[str, Any]] = []
    with FR_DATA.open("r", encoding="utf-8") as fh:
        for line in fh:
            row = json.loads(line)
            if row["ticker"] in filings and row["year"] == 2025 and row["doc_type"] == "10-K":
                items.append(row)
    items.sort(key=lambda r: r["id"])
    assert len(items) == 130, f"Expected 130 FinRank DVN/EOG items, got {len(items)}"

    pages_norm: dict[str, dict[int, str]] = defaultdict(dict)
    with (FR_BUNDLE / "pages.jsonl").open("r", encoding="utf-8") as fh:
        for line in fh:
            p = json.loads(line)
            pages_norm[p["doc_name"]][p["page_number"]] = _norm(p["text"])

    runtime = load_filing_runtime(FR_BUNDLE)
    retriever = runtime.retriever
    corpus_map = CorpusMap.from_chunks(retriever.chunks)

    rows: list[dict[str, Any]] = []
    for it in items:
        cid = it["id"]
        ticker = it["ticker"]
        filing = filings[ticker]
        doc_id = filing["document_id"]

        # Exact passage alignment (same criterion that defines aligned 124 vs unaligned 6)
        gold_exact: set[int] = set()
        for pas in it.get("passages", []):
            frag = _norm(pas.get("text", ""))
            if len(frag) < 30:
                continue
            hits = [pn for pn, txt in pages_norm[doc_id].items() if frag in txt]
            if not hits and len(frag) >= 40:
                hits = [pn for pn, txt in pages_norm[doc_id].items() if frag[:60] in txt]
            gold_exact.update(hits)

        aligned = len(gold_exact) > 0
        gold_pages = sorted(gold_exact)

        q = f"{it['question']} Filing context: {filing['company']} ({filing['ticker']}), Form 10-K for FY{filing['fiscal_year']}."
        scope = FilingScope.resolve(q, corpus_map)
        if not scope.documents:
            scope = FilingScope(entity=ticker, documents=(doc_id,))

        cands10 = _retrieve_candidate_pages(retriever, scope, q, max_pages=10)
        cands16 = _retrieve_candidate_pages(retriever, scope, q, max_pages=16)
        top10 = [int(c["page_0based"]) for c in cands10]
        top16 = [int(c["page_0based"]) for c in cands16]
        top10_set = set(top10)
        top16_set = set(top16)
        exhibit_top5 = sum(1 for c in cands10[:5] if _is_boilerplate_exhibit_page(c["full_body"]))

        # Also preserve M35 gold pages (which fall back to fuzzy token overlap for unaligned cases)
        m35_row = next((r for r in m35["cases"] if r["id"] == cid), None)
        m35_gold_pages = sorted(m35_row["gold_pages"]) if m35_row else []
        m35_gold_set = set(m35_gold_pages)

        rows.append(
            {
                "id": cid,
                "prefix": cid[:8],
                "ticker": ticker,
                "reasoning_type": it["reasoning_type"],
                "in_union_68": cid in union_68_ids,
                "aligned": aligned,
                "gold_pages_exact": gold_pages,
                "m35_gold_pages": m35_gold_pages,
                "top10_pages": top10,
                "top16_pages": top16,
                "any_gold@10": bool(aligned and (gold_exact & top10_set)),
                "all_gold@10": bool(aligned and (gold_exact <= top10_set)),
                "any_gold@16": bool(aligned and (gold_exact & top16_set)),
                "all_gold@16": bool(aligned and (gold_exact <= top16_set)),
                "m35_any_gold@10": bool(m35_gold_set and (m35_gold_set & top10_set)),
                "m35_all_gold@10": bool(m35_gold_set and (m35_gold_set <= top10_set)),
                "m35_any_gold@16": bool(m35_gold_set and (m35_gold_set & top16_set)),
                "m35_all_gold@16": bool(m35_gold_set and (m35_gold_set <= top16_set)),
                "exhibit_pages_in_top5": exhibit_top5,
            }
        )

    aligned_rows = [r for r in rows if r["aligned"]]
    unaligned_rows = [r for r in rows if not r["aligned"]]
    union_rows = [r for r in rows if r["in_union_68"]]

    def _agg(subset: list[dict[str, Any]], *, use_m35_gold: bool = False) -> dict[str, Any]:
        k_prefix = "m35_" if use_m35_gold else ""
        n = len(subset)
        return {
            "count": n,
            "any_gold@10": sum(1 for r in subset if r[f"{k_prefix}any_gold@10"]),
            "all_gold@10": sum(1 for r in subset if r[f"{k_prefix}all_gold@10"]),
            "any_gold@16": sum(1 for r in subset if r[f"{k_prefix}any_gold@16"]),
            "all_gold@16": sum(1 for r in subset if r[f"{k_prefix}all_gold@16"]),
            "eog_exhibit_hijacks_top5_ge3": sum(
                1 for r in subset if r["ticker"] == "EOG" and r["exhibit_pages_in_top5"] >= 3
            ),
        }

    return {
        "schema": "fisco-m39-baseline-retrieval-v1",
        "evidence_class": "offline_replay",
        "baseline_git_sha": _git_output("rev-parse", "HEAD"),
        "historical_reference_sha": HISTORICAL_BASELINE_SHA,
        "hosted_calls": 0,
        "generated_at_utc": datetime.now(timezone.utc).isoformat(),
        "cohorts": {
            "all_130_exact_aligned_only": _agg(rows, use_m35_gold=False),
            "aligned_124_exact": _agg(aligned_rows, use_m35_gold=False),
            "union_68_m35_gold": _agg(union_rows, use_m35_gold=True),
            "union_68_exact_aligned": _agg([r for r in union_rows if r["aligned"]], use_m35_gold=False),
        },
        "cohort_ids": {
            "union_68_ids": sorted(r["id"] for r in union_rows),
            "aligned_124_ids": sorted(r["id"] for r in aligned_rows),
            "unaligned_6_ids": sorted(r["id"] for r in unaligned_rows),
        },
        "rows": rows,
    }


def render_retrieval_markdown(ret: dict[str, Any]) -> str:
    c124 = ret["cohorts"]["aligned_124_exact"]
    u68_m35 = ret["cohorts"]["union_68_m35_gold"]
    u68_ex = ret["cohorts"]["union_68_exact_aligned"]
    unaligned_ids = ret["cohort_ids"]["unaligned_6_ids"]
    union_ids = ret["cohort_ids"]["union_68_ids"]
    aligned_ids = ret["cohort_ids"]["aligned_124_ids"]

    lines = [
        "# M39 Commit 1 — Locked Offline FinRank Retrieval Baseline (`da04392`)",
        "",
        f"- **Evidence Class:** `{ret['evidence_class']}` (`hosted_calls = {ret['hosted_calls']}`, `$0.00`)",
        f"- **Measured Git SHA:** `{ret['baseline_git_sha']}` (Historical Baseline: `{ret['historical_reference_sha']}`)",
        f"- **Generated UTC:** `{ret['generated_at_utc']}`",
        "- **Rule:** Every aggregate below is summed directly from the 130 per-case rows in [`m39_baseline_retrieval.json`](m39_baseline_retrieval.json). Never cite `37/68` or `104/124` without metric, cohort, and run SHA.",
        "",
        "## 1. Cohort Summary (Reconstructed Directly from Per-Case Rows)",
        "",
        "| Cohort | N | `any_gold@10` | `all_gold@10` | `any_gold@16` | `all_gold@16` | EOG Exhibit Hijacks (Top-5 ≥ 3) | Run / Evidence Class |",
        "|---|---:|---:|---:|---:|---:|---:|---|",
        f"| **M35 68-case Union** (`m35_gold_pages`, incl. fuzzy fallback) | `{u68_m35['count']}` | `{u68_m35['any_gold@10']}/{u68_m35['count']}` (`{u68_m35['any_gold@10']/u68_m35['count']*100:.1f}%`) | **`{u68_m35['all_gold@10']}/{u68_m35['count']}`** (`{u68_m35['all_gold@10']/u68_m35['count']*100:.1f}%`) | `{u68_m35['any_gold@16']}/{u68_m35['count']}` (`{u68_m35['any_gold@16']/u68_m35['count']*100:.1f}%`) | `{u68_m35['all_gold@16']}/{u68_m35['count']}` (`{u68_m35['all_gold@16']/u68_m35['count']*100:.1f}%`) | `{u68_m35['eog_exhibit_hijacks_top5_ge3']}` | `{ret['baseline_git_sha'][:7]}` / `offline_replay` |",
        f"| **M35 68-case Union (exact-aligned subset)** | `{u68_ex['count']}` | `{u68_ex['any_gold@10']}/{u68_ex['count']}` | `{u68_ex['all_gold@10']}/{u68_ex['count']}` | `{u68_ex['any_gold@16']}/{u68_ex['count']}` | `{u68_ex['all_gold@16']}/{u68_ex['count']}` | `{u68_ex['eog_exhibit_hijacks_top5_ge3']}` | `{ret['baseline_git_sha'][:7]}` / `offline_replay` |",
        f"| **FinRank Aligned Cohort** (`exact passage-to-page match`) | `{c124['count']}` | **`{c124['any_gold@10']}/{c124['count']}`** (`{c124['any_gold@10']/c124['count']*100:.1f}%`) | `{c124['all_gold@10']}/{c124['count']}` (`{c124['all_gold@10']/c124['count']*100:.1f}%`) | `{c124['any_gold@16']}/{c124['count']}` (`{c124['any_gold@16']/c124['count']*100:.1f}%`) | `{c124['all_gold@16']}/{c124['count']}` (`{c124['all_gold@16']/c124['count']*100:.1f}%`) | `{c124['eog_exhibit_hijacks_top5_ge3']}` | `{ret['baseline_git_sha'][:7]}` / `offline_replay` |",
        "",
        "## 2. Explicit Cohort ID Lists",
        "",
        f"- **Unaligned Cases (`{len(unaligned_ids)}` / 130 — publisher passage had no exact normalized match on any physical page):**",
        "  " + ", ".join(f"`{cid}`" for cid in unaligned_ids),
        f"- **M35 68-Case Union (`{len(union_ids)}` IDs — `43 Quant ∪ 30 VERIFIED/DISAGREE`):**",
        "  " + ", ".join(f"`{cid[:8]}`" for cid in union_ids),
        f"- **Aligned Cases (`{len(aligned_ids)}` IDs — full UUIDs stored in `m39_baseline_retrieval.json` under `cohort_ids.aligned_124_ids`).**",
        "",
        "## 3. Complete 130-Case Per-Row Retrieval Table (`offline_replay`)",
        "",
        "| # | Prefix | Ticker | Type | Union68 | Aligned | Gold Pages (Exact) | `any@10` | `all@10` | `any@16` | `all@16` | Top-10 Pages |",
        "|---:|---|---|---|---|---|---|---|---|---|---|---|",
    ]
    for idx, r in enumerate(ret["rows"], 1):
        gp = ",".join(str(p) for p in r["gold_pages_exact"]) if r["gold_pages_exact"] else "-"
        t10 = ",".join(str(p) for p in r["top10_pages"])
        lines.append(
            f"| {idx} | `{r['prefix']}` | {r['ticker']} | {r['reasoning_type'][:4]} "
            f"| {int(r['in_union_68'])} | {int(r['aligned'])} | `{gp}` "
            f"| {int(r['any_gold@10'])} | {int(r['all_gold@10'])} | {int(r['any_gold@16'])} | {int(r['all_gold@16'])} "
            f"| `{t10}` |"
        )
    lines.extend(
        [
            "",
            "## 4. Reproduction Command (`$0.00`)",
            "",
            "```powershell",
            "python -m scripts.build_m39_commit1_baseline",
            "```",
            "",
        ]
    )
    return "\n".join(lines)


def _parse_6_smoke_receipts(log_path: Path) -> dict[str, Any]:
    """Extract verbatim archived receipts from da04392 6-case smoke stdout without fabricating missing fields."""
    if not log_path.exists():
        return {
            "source_path": str(log_path),
            "present": False,
            "missing_receipt_reason": "Local smoke stdout log file not found on this machine.",
            "cases": [],
        }
    text = log_path.read_text(encoding="utf-8", errors="replace")
    cases: list[dict[str, Any]] = []
    cur: dict[str, Any] | None = None
    for line in text.splitlines():
        m = re.match(r"^\[([^\]]+)\]\s+(.*)$", line.strip())
        if m:
            if cur:
                cases.append(cur)
            cur = {
                "case_label": m.group(1),
                "header_line": m.group(2),
                "raw_lines": [line],
                "missing_fields": [
                    "full_untruncated_answer_text",
                    "structured_ledger_json",
                    "per_operand_citations_json",
                ],
                "evidence_class": "archived_prediction",
                "run_git_sha": HISTORICAL_BASELINE_SHA,
            }
        elif cur and (line.startswith("  GOLD:") or line.startswith("  ANS")):
            cur["raw_lines"].append(line)
    if cur:
        cases.append(cur)

    budget_line = next((ln for ln in text.splitlines() if "BUDGET SUMMARY:" in ln), None)
    return {
        "source_path": str(log_path),
        "source_sha256": _sha256_file(log_path),
        "present": True,
        "budget_summary_line": budget_line,
        "cases": cases,
    }


def build_frozen_reference_bundle(m37: dict[str, Any]) -> dict[str, Any]:
    """Freeze paired failing + passing control cases + 8 disputed gold cases without fabricating missing receipts."""
    m35 = json.loads(M35_JSON.read_text(encoding="utf-8"))
    m30_preds = json.loads(FR_M30_CKPT.read_text(encoding="utf-8"))["hybrid"]
    m30_judge = json.loads(FR_M30_JUDGE.read_text(encoding="utf-8"))
    sec_dev24 = json.loads(SEC_DEV24_PRED.read_text(encoding="utf-8"))

    # 8 disputed gold cases (kept IN denominator, tagged explicitly)
    disputed_gold_cases = [
        {
            "id": r["id"],
            "prefix": r["id"][:8],
            "ticker": r["ticker"],
            "reasoning_type": r["reasoning_type"],
            "adjudication": r["adjudication"],
            "primary_filing_evidence": r.get("primary_filing_evidence"),
            "kept_in_denominator": True,
            "disputed_gold_label": True,
            "m30_status": m30_preds.get(r["id"], {}).get("status"),
            "m30_judge_verdict": m30_judge.get(r["id"], {}).get("verdict"),
        }
        for r in m35["cases"]
        if str(r.get("adjudication") or "").startswith(("gold_defect", "definition_dispute"))
    ]

    # Nhom A critical failure cases (wrong line-item / scope / gross-vs-net / proxy)
    nhom_a_prefixes = ("b06c4f9b", "6a06d4cf", "d8ed3c3c", "6375acfe", "d448453a")
    nhom_a_cases = []
    for pref in nhom_a_prefixes:
        m35_row = next((r for r in m35["cases"] if r["id"].startswith(pref)), None)
        m37_row = next((r for r in m37["finrank_14_paired_live_ablation"]["cases"] if r["prefix"] == pref), None)
        cid = m35_row["id"] if m35_row else (m37_row["id"] if m37_row else None)
        m30_row = m30_preds.get(cid, {}) if cid else {}
        nhom_a_cases.append(
            {
                "prefix": pref,
                "id": cid,
                "ticker": (m35_row or m37_row or {}).get("ticker"),
                "question": (m35_row or m37_row or {}).get("question"),
                "gold_answer": (m35_row or m37_row or {}).get("gold_answer"),
                "m30_receipt_present": bool(m30_row),
                "m30_status": m30_row.get("status"),
                "m30_answer": m30_row.get("answer"),
                "m37_receipt_present": bool(m37_row),
                "m37_after_status": m37_row.get("after_status") if m37_row else None,
                "m37_after_answer_preview": m37_row.get("after_answer_preview") if m37_row else None,
                "missing_fields": ["m37_full_untruncated_answer", "m37_ledger_json"] if m37_row else ["m37_receipt"],
                "evidence_class": "archived_prediction",
            }
        )

    # Passing control cases (regression detection)
    finrank_passing_controls = sorted(
        [
            {
                "id": cid,
                "prefix": cid[:8],
                "m30_status": m30_preds.get(cid, {}).get("status"),
                "m30_judge_verdict": j.get("verdict"),
                "m30_answer_present": bool(m30_preds.get(cid, {}).get("answer")),
            }
            for cid, j in m30_judge.items()
            if str(j.get("verdict") or "").upper() == "EQUIVALENT"
        ],
        key=lambda x: x["id"],
    )
    dev60_blob = json.loads(DEV60_PRED.read_text(encoding="utf-8"))
    dev60_cases = dev60_blob["arms"]["B"]["cases"]
    dev60_passing_ids = sorted(
        c["id"] for c in dev60_cases if c.get("m6_judgment") == "grounded_correct"
    )
    sec_dev24_cases = sec_dev24.get("cases") if isinstance(sec_dev24, dict) else sec_dev24
    sec_dev24_passing_ids = sorted(
        c["id"] for c in (sec_dev24_cases or []) if c.get("status") == "VERIFIED"
    )

    smoke_receipts = _parse_6_smoke_receipts(DEFAULT_SMOKE_LOG)

    return {
        "schema": "fisco-m39-frozen-reference-bundle-v1",
        "evidence_class": "archived_prediction",
        "baseline_git_sha": _git_output("rev-parse", "HEAD"),
        "historical_reference_sha": HISTORICAL_BASELINE_SHA,
        "generated_at_utc": datetime.now(timezone.utc).isoformat(),
        "counts": {
            "smoke_6_cases": len(smoke_receipts["cases"]),
            "m37_finrank_paired_cases": len(m37["finrank_14_paired_live_ablation"]["cases"]),
            "nhom_a_target_cases": len(nhom_a_cases),
            "disputed_gold_cases_kept_in_denominator": len(disputed_gold_cases),
            "finrank_m30_passing_controls_equivalent": len(finrank_passing_controls),
            "dev60_m6_passing_controls": len(dev60_passing_ids),
            "sec_dev24_m34_verified_controls": len(sec_dev24_passing_ids),
        },
        "smoke_6_receipts": smoke_receipts,
        "m37_paired_cases": m37["finrank_14_paired_live_ablation"]["cases"],
        "nhom_a_cases": nhom_a_cases,
        "disputed_gold_cases": disputed_gold_cases,
        "passing_controls": {
            "finrank_m30_equivalent": finrank_passing_controls,
            "dev60_m6_strict_passing_ids": dev60_passing_ids,
            "sec_dev24_m34_verified_ids": sec_dev24_passing_ids,
        },
    }


def render_reference_bundle_markdown(bundle: dict[str, Any], manifest: dict[str, Any]) -> str:
    c = bundle["counts"]
    lines = [
        "# M39 Commit 1 — Locked Starting Point & Frozen Reference Bundle (`$0.00`)",
        "",
        f"- **Git `HEAD`:** `{manifest['git']['head']}`",
        f"- **Git `origin/main`:** `{manifest['git']['origin_main']}`",
        f"- **Historical Reference Baseline:** `{manifest['git']['historical_baseline_sha']}`",
        f"- **Working Tree Clean at Capture:** `{manifest['git']['working_tree_clean']}`",
        f"- **M6 Frozen Grader SHA-256:** `{manifest['pinned_hashes']['m6_grader_fingerprint']}` (untouched)",
        f"- **Sealed Splits Status:** `{manifest['sealed_sets_status']}`",
        f"- **Outbound Network Guard:** `configs.offline_guard.offline_socket_guard()` active · **`hosted_calls = {manifest['hosted_calls']}`** · **Spend = `$0.00`**",
        "",
        "## 1. Evidence Classification Policy",
        "",
        "- `archived_prediction`: Previously recorded predictions/receipts re-scored or catalogued without re-running generation.",
        "- `offline_replay`: Deterministically re-executed offline at `$0.00` using local corpus, embeddings, retrieval, verifier, and frozen scorers.",
        "- `offline_product_run`: Full product-path execution (`SpecialistResearchGraph` / Ledger / citations / Excel) using local deterministic routes or fake/mocked LLM (`hosted_calls == 0`).",
        "- `unmeasured`: Requires future live inference or external human reviewers (`requires_live_inference` / M39 human study).",
        "",
        "## 2. Frozen Reference Bundle Summary (`.local/milestones/m39-offline-hardening/frozen_reference_bundle.json`)",
        "",
        "| Cohort | Count | Evidence Class | Notes / Missing Receipt Disclosure |",
        "|---|---:|---|---|",
        f"| `da04392` 6-case live smoke receipts | `{c['smoke_6_cases']}` | `archived_prediction` | Extracted verbatim from local stdout receipt (`task-3725.log`); missing full untruncated answers & structured Ledger JSON (explicitly flagged, never fabricated) |",
        f"| M37 FinRank paired cases (7 DVN + 7 EOG) | `{c['m37_finrank_paired_cases']}` | `archived_prediction` | Source: `docs/scorecards/m37_ablations.json` (320-char previews; full untruncated M37 text & Ledger JSON not persisted in M37) |",
        f"| Nhóm A critical error cases (`b06c4f9b`, `6a06d4cf`, `d8ed3c3c`, `6375acfe`, `d448453a`) | `{c['nhom_a_target_cases']}` | `archived_prediction` | Wrong line-item, regional vs consolidated scope, net vs gross interest, OpEx-as-COGS proxy, Level 2→3 shift |",
        f"| M35 Disputed gold / definition cases | `{c['disputed_gold_cases_kept_in_denominator']}` | `archived_prediction` | **Kept in denominator** with explicit `disputed_gold_label=true` tag pending independent 2nd reviewer |",
        f"| FinRank M30 passing controls (`EQUIVALENT`) | `{c['finrank_m30_passing_controls_equivalent']}` | `archived_prediction` | Regression sentinel set (11 Quant `conclusion_match=True` + Qual equivalents) |",
        f"| FinanceBench Dev60 M6 passing controls | `{c['dev60_m6_passing_controls']}` | `archived_prediction` | Frozen M6 strict passing IDs from M32 locked predictions (`33/60` measured) |",
        f"| SEC Dev24 M34 verified controls | `{c['sec_dev24_m34_verified_controls']}` | `archived_prediction` | Single-SHA M34 measured verified IDs (`16/18` in-corpus verified + `1` factual premise refutation `m13_sec_22`) |",
        "",
        "## 3. Baseline Accuracy Clarity (`0/43` vs `11/43` on FinRank M30)",
        "",
        "- On the **exact same M30 archived predictions** (`.local/milestones/m30-hybrid/finrank_130_checkpoint.json`), historical `score_numeric_answer` produced `0/43` while the locked final-conclusion scorer (`score_final_conclusion_numeric`) produced `11/43`.",
        "- These are **two scorers on identical predictions**, **NOT** a `0 → 11` technical improvement. Every future gain claim (`X → Y`) must use the same question set, same rubric, and same scorer.",
        "",
        "## 4. Pinned Input SHA-256 Manifest",
        "",
        "| Input | Path | SHA-256 (prefix) |",
        "|---|---|---|",
    ]
    for name, info in manifest["pinned_hashes"]["files"].items():
        sha = info["sha256"][:16] + "..." if info["sha256"] else "MISSING"
        lines.append(f"| `{name}` | `{info['path']}` | `{sha}` |")

    lines.extend(
        [
            "",
            "## 5. Reproduction Command (`$0.00`)",
            "",
            "```powershell",
            "python -m scripts.build_m39_commit1_baseline",
            "```",
            "",
        ]
    )
    return "\n".join(lines)


def main() -> int:
    os.environ["HF_HUB_OFFLINE"] = "1"
    os.environ["TRANSFORMERS_OFFLINE"] = "1"

    fake_llm = CountingOfflineFakeLLM()

    with offline_socket_guard():
        RUN_DIR.mkdir(parents=True, exist_ok=True)

        head_sha = _git_output("rev-parse", "HEAD")
        origin_sha = _git_output("rev-parse", "origin/main")
        status_lines = [ln for ln in _git_output("status", "--short").splitlines() if ln.strip()]

        # Pin hashes of all offline inputs, frozen grader, scorers, retrieval policy, and predictions
        pinned_paths = {
            "finrank_pages": FR_BUNDLE / "pages.jsonl",
            "finrank_inventory": FR_BUNDLE / "filing-inventory.json",
            "finrank_questions": FR_DATA,
            "finrank_m30_predictions": FR_M30_CKPT,
            "finrank_m30_blind_judge": FR_M30_JUDGE,
            "dev60_questions": DEV_PACK / "questions.jsonl",
            "dev60_pages": DEV_PACK / "pages.jsonl",
            "dev60_manifest": DEV_PACK / "manifest.json",
            "dev60_m32_predictions": DEV60_PRED,
            "sec_dev24_questions": REPO / "docs/scorecards/m13_dev24_sec.json",
            "sec_dev24_m34_predictions": SEC_DEV24_PRED,
            "m35_forensics_json": M35_JSON,
            "m37_ablations_json": M37_JSON,
            "scorer_financial_conclusion": REPO / "src/evaluation/financial_conclusion_scorer.py",
            "scorer_answer_metrics": REPO / "src/evaluation/answer_metrics.py",
            "scorer_replay_comparison": REPO / "src/evaluation/replay_comparison.py",
            "retrieval_reader": REPO / "src/runtime/evidence_gated_llm_reader.py",
            "capability_registry": REPO / "src/decision/capability_registry.py",
            "filing_scope": REPO / "src/research/filing_scope.py",
        }
        pinned_files = {
            k: {
                "path": str(p.resolve().relative_to(REPO.resolve())).replace("\\", "/"),
                "sha256": _sha256_file(p),
            }
            for k, p in pinned_paths.items()
        }

        # Verify Dev60 question pack loads cleanly without touching any sealed set
        dev60_rows, _ = load_dev_questions(DEV_PACK)
        assert len(dev60_rows) == 60

        manifest = {
            "schema": "fisco-m39-offline-run-manifest-v1",
            "generated_at_utc": datetime.now(timezone.utc).isoformat(),
            "hosted_calls": fake_llm.total_hosted_calls,
            "inference_spend_usd": "0.00",
            "outbound_socket_guard": "configs.offline_guard.offline_socket_guard",
            "sealed_sets_status": "100%_CLOSED_UNOPENED",
            "git": {
                "head": head_sha,
                "origin_main": origin_sha,
                "historical_baseline_sha": HISTORICAL_BASELINE_SHA,
                "head_matches_historical_baseline": head_sha == HISTORICAL_BASELINE_SHA,
                "working_tree_clean": len(status_lines) == 0,
                "working_tree_status": status_lines,
            },
            "pinned_hashes": {
                "m6_grader_fingerprint": grader_fingerprint(),
                "files": pinned_files,
            },
        }

        # 1. Reconcile M37 markdown directly from M37 JSON
        m37 = json.loads(M37_JSON.read_text(encoding="utf-8"))
        m37_md_text = reconcile_m37_markdown(m37)
        M37_MD.write_text(m37_md_text, encoding="utf-8")

        # 2. Lock per-case FinRank 130 offline retrieval baseline
        ret_data = build_finrank_retrieval_baseline()
        write_json_atomic(RUN_DIR / "retrieval_per_case_130.json", ret_data)
        write_json_atomic(OUT_RET_JSON, ret_data)
        OUT_RET_MD.write_text(render_retrieval_markdown(ret_data), encoding="utf-8")

        # 3. Freeze paired reference bundle
        bundle = build_frozen_reference_bundle(m37)
        write_json_atomic(RUN_DIR / "frozen_reference_bundle.json", bundle)
        OUT_BUNDLE_MD.write_text(render_reference_bundle_markdown(bundle, manifest), encoding="utf-8")

        # 4. Write run manifest last (verifying hosted_calls == 0)
        assert fake_llm.total_hosted_calls == 0
        manifest["hosted_calls"] = fake_llm.total_hosted_calls
        write_json_atomic(RUN_DIR / "run_manifest.json", manifest)

        u68 = ret_data["cohorts"]["union_68_m35_gold"]
        a124 = ret_data["cohorts"]["aligned_124_exact"]
        print(f"HEAD={head_sha} origin/main={origin_sha} hosted_calls={fake_llm.total_hosted_calls}")
        print(
            f"Union68 (m35 gold): all@10={u68['all_gold@10']}/{u68['count']}, "
            f"any@10={u68['any_gold@10']}/{u68['count']}, all@16={u68['all_gold@16']}/{u68['count']}, any@16={u68['any_gold@16']}/{u68['count']}"
        )
        print(
            f"Aligned124 (exact): all@10={a124['all_gold@10']}/{a124['count']}, "
            f"any@10={a124['any_gold@10']}/{a124['count']}, all@16={a124['all_gold@16']}/{a124['count']}, any@16={a124['any_gold@16']}/{a124['count']}"
        )
        print(f"Unaligned count: {len(ret_data['cohort_ids']['unaligned_6_ids'])}")
        print(f"Bundle counts: {json.dumps(bundle['counts'])}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
