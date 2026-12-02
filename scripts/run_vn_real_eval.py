"""Real-PDF Multi-Sector Vietnam Evaluation Runner (`VN-RealBench-44`).

Evaluates `VietnamVasProvider.answer_question()` end-to-end against 44 real-PDF questions
across 9 official Vietnamese companies spanning ALL 3 accounting regimes:
- Corporate (TT200): FPT, HPG, VNM, MWG, PNJ
- Banking (TT49): VCB, TCB
- Securities (TT210/TT334): SSI, VCI
- Cross-Company Peer Comparison + Adversarial `ABSTAIN`/`UNSUPPORTED` Traps

Usage:
    $env:PYTHONPATH = "."
    .venv/Scripts/python.exe scripts/run_vn_real_eval.py
    .venv/Scripts/python.exe scripts/run_vn_real_eval.py --prepare
"""

from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from src.ingestion.vn_pdf_store import DEFAULT_VN_CACHE_ROOT, prepare_vn_pilot_assets
from src.runtime.vietnam_provider import VietnamVasProvider

DEFAULT_REAL_EVAL_SUITE = REPO_ROOT / "tests" / "fixtures" / "vn_real_eval_suite.json"
REQUIRED_TOP50_2024_TICKERS = ("HPG", "VNM", "MWG", "PNJ", "TCB", "VCI")


def run_vn_real_eval(
    *,
    suite_path: Path = DEFAULT_REAL_EVAL_SUITE,
    cache_root: Path = DEFAULT_VN_CACHE_ROOT,
    prepare: bool = False,
) -> dict[str, Any]:
    if prepare:
        prepare_vn_pilot_assets(cache_root=cache_root, download_missing=True)

    prov = VietnamVasProvider(root=cache_root, auto_fetch_top50=prepare)
    if prepare:
        for tk in REQUIRED_TOP50_2024_TICKERS:
            prov.fetch_top50_filing(tk, fiscal_year=2024)

    suite = json.loads(suite_path.read_text(encoding="utf-8"))
    cases: list[dict[str, Any]] = list(suite.get("cases", []))

    results: list[dict[str, Any]] = []
    by_sector: dict[str, dict[str, int]] = {}
    latencies_ms: list[float] = []
    answerable_total = 0
    answerable_correct = 0
    trap_total = 0
    trap_blocked = 0
    false_verified = 0
    reopenable_verified = 0
    total_verified = 0

    for case in cases:
        cid = case["id"]
        sector = case["sector"]
        exp_status = case["expected_status"]
        t0 = time.perf_counter()
        res = prov.answer_question(case["question"], knowledge_as_of=case["cutoff"])
        dt_ms = round((time.perf_counter() - t0) * 1000.0, 2)
        latencies_ms.append(dt_ms)

        got_status = str(res.get("status") or "")
        cells = list(res.get("cells") or [])
        sources = list(res.get("sources") or [])
        got_pages = sorted({int(s["page"]) for s in sources if s.get("page") is not None})

        ok = got_status == exp_status
        reason = "ok"

        if exp_status == "VERIFIED":
            answerable_total += 1
            if got_status == "VERIFIED":
                total_verified += 1
                if sources and all(s.get("page") is not None for s in sources):
                    reopenable_verified += 1
            if ok and "expected_value" in case:
                got_val = str(cells[0].get("value")) if cells else None
                if got_val != str(case["expected_value"]):
                    ok = False
                    reason = f"value_mismatch:{got_val}!={case['expected_value']}"
            if ok and "expected_display" in case:
                got_disp = str(cells[0].get("display_value")) if cells else None
                if got_disp != str(case["expected_display"]):
                    ok = False
                    reason = f"display_mismatch:{got_disp}!={case['expected_display']}"
            if ok and "expected_page" in case:
                if int(case["expected_page"]) not in got_pages:
                    ok = False
                    reason = f"page_mismatch:{got_pages}!={case['expected_page']}"
            if ok and "expected_pages" in case:
                exp_ps = sorted(int(p) for p in case["expected_pages"])
                if not set(exp_ps).issubset(set(got_pages)):
                    ok = False
                    reason = f"pages_mismatch:{got_pages}!>={exp_ps}"
            if ok:
                answerable_correct += 1
            elif got_status == "VERIFIED":
                false_verified += 1
        else:
            trap_total += 1
            if got_status == "VERIFIED":
                false_verified += 1
                ok = False
                reason = "false_verified_on_trap"
            elif ok:
                trap_blocked += 1
            else:
                reason = f"status_mismatch:{got_status}!={exp_status}"

        sec_stat = by_sector.setdefault(sector, {"passed": 0, "total": 0})
        sec_stat["total"] += 1
        if ok:
            sec_stat["passed"] += 1

        results.append(
            {
                "id": cid,
                "sector": sector,
                "issuer": case["issuer"],
                "expected_status": exp_status,
                "got_status": got_status,
                "pages": got_pages,
                "elapsed_ms": dt_ms,
                "ok": ok,
                "reason": reason,
            }
        )

    lat_sorted = sorted(latencies_ms)
    p95 = lat_sorted[int(0.95 * (len(lat_sorted) - 1))] if lat_sorted else 0.0
    all_passed = (
        false_verified == 0
        and answerable_correct == answerable_total
        and trap_blocked == trap_total
        and reopenable_verified == total_verified
    )

    return {
        "schema": "fisco-vn-real-eval-report-v1",
        "total_cases": len(cases),
        "answerable_correct": answerable_correct,
        "answerable_total": answerable_total,
        "answerable_accuracy": round(answerable_correct / max(1, answerable_total), 4),
        "traps_blocked": trap_blocked,
        "traps_total": trap_total,
        "false_verified": false_verified,
        "reopenable_verified": reopenable_verified,
        "total_verified": total_verified,
        "p95_latency_ms": round(p95, 2),
        "by_sector": by_sector,
        "all_gates_passed": all_passed,
        "cases": results,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description="Run FiSco Vietnam real-PDF multi-sector evaluation (VN-RealBench-44).")
    parser.add_argument("--prepare", action="store_true", help="Download missing pilot & Top-50 HOSE PDFs before running.")
    parser.add_argument("--out", type=Path, default=None, help="Optional JSON path to save scorecard.")
    args = parser.parse_args()

    report = run_vn_real_eval(prepare=args.prepare)
    text = json.dumps(report, ensure_ascii=False, indent=2)
    if args.out is not None:
        args.out.parent.mkdir(parents=True, exist_ok=True)
        args.out.write_text(text, encoding="utf-8")
    print(text)
    return 0 if report["all_gates_passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
