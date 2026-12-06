"""M23: Counterbalanced 4-analyst credit-review practitioner study runner and honest telemetry summarizer.

Records real timed sessions comparing `manual_pdf_and_excel` vs `fisco_credit_review_workflow`
across VN_HOSE and US_SEC credit-review memos, logging elapsed minutes, evidence-reopen accuracy,
reviewer accept/return verdicts, and scope/cutoff errors. Strictly separates simulated test fixtures
from real human practitioner sessions and reports `status: "unmeasured"` whenever real count == 0.
"""

from __future__ import annotations

import argparse
import hashlib
import json
from datetime import UTC, datetime
from pathlib import Path
from statistics import median
from typing import Any

from src.evaluation.benchmark_io import write_json_atomic


DEFAULT_LEDGER = Path(".local/study/credit_review_sessions.jsonl")
VALID_ARMS = frozenset({"manual_pdf_and_excel", "fisco_credit_review_workflow"})
VALID_MARKETS = frozenset({"VN_HOSE", "US_SEC"})
VALID_VERDICTS = frozenset({"accepted", "returned"})


def record_study_session(
    *,
    ledger_path: Path,
    analyst_id: str,
    case_id: str,
    market: str,
    arm: str,
    elapsed_minutes: float,
    reopen_checks_passed: int,
    reopen_checks_total: int,
    reviewer_verdict: str,
    scope_or_cutoff_errors: int = 0,
    memo_fingerprint: str | None = None,
    is_simulated: bool = False,
    notes: str = "",
) -> dict[str, Any]:
    """Validate and append one timed practitioner session to the append-only JSONL ledger."""
    if arm not in VALID_ARMS:
        raise ValueError(f"Invalid arm '{arm}'; expected one of {sorted(VALID_ARMS)}")
    if market not in VALID_MARKETS:
        raise ValueError(f"Invalid market '{market}'; expected one of {sorted(VALID_MARKETS)}")
    if reviewer_verdict not in VALID_VERDICTS:
        raise ValueError(f"Invalid reviewer_verdict '{reviewer_verdict}'; expected one of {sorted(VALID_VERDICTS)}")
    if elapsed_minutes <= 0:
        raise ValueError("elapsed_minutes must be > 0")
    if reopen_checks_total < 0 or reopen_checks_passed < 0 or reopen_checks_passed > reopen_checks_total:
        raise ValueError("Invalid reopen_checks counts")
    if scope_or_cutoff_errors < 0:
        raise ValueError("scope_or_cutoff_errors must be >= 0")

    payload = {
        "schema": "fisco-credit-study-session-v1",
        "recorded_at_utc": datetime.now(UTC).isoformat(),
        "analyst_id": analyst_id.strip(),
        "case_id": case_id.strip(),
        "market": market,
        "arm": arm,
        "elapsed_minutes": round(float(elapsed_minutes), 3),
        "reopen_checks_passed": int(reopen_checks_passed),
        "reopen_checks_total": int(reopen_checks_total),
        "reviewer_verdict": reviewer_verdict,
        "scope_or_cutoff_errors": int(scope_or_cutoff_errors),
        "memo_fingerprint": memo_fingerprint,
        "is_simulated": bool(is_simulated),
        "notes": notes.strip(),
    }
    session_sha = hashlib.sha256(json.dumps(payload, sort_keys=True).encode("utf-8")).hexdigest()[:16]
    entry = {**payload, "session_id": f"sess_{session_sha}"}
    ledger_path.parent.mkdir(parents=True, exist_ok=True)
    with ledger_path.open("a", encoding="utf-8") as fh:
        fh.write(json.dumps(entry, ensure_ascii=False) + "\n")
    return entry


def summarize_study_ledger(
    ledger_path: Path,
    *,
    include_simulated: bool = False,
    out_path: Path | None = None,
) -> dict[str, Any]:
    """Summarize real practitioner timing results; strictly reports 'unmeasured' if 0 real human sessions exist."""
    entries: list[dict[str, Any]] = []
    if ledger_path.is_file():
        for line in ledger_path.read_text(encoding="utf-8").splitlines():
            if line.strip():
                entries.append(json.loads(line))

    real_entries = [e for e in entries if not e.get("is_simulated", False)]
    sim_entries = [e for e in entries if e.get("is_simulated", False)]
    active = entries if include_simulated else real_entries

    if not active:
        summary: dict[str, Any] = {
            "schema": "fisco-m23-practitioner-study-summary-v1",
            "status": "unmeasured",
            "include_simulated": include_simulated,
            "practitioner_runs_completed": 0,
            "simulated_runs_present": len(sim_entries),
            "unique_analysts": 0,
            "median_manual_minutes": None,
            "median_fisco_minutes": None,
            "median_time_saved_pct": None,
            "target_median_time_reduction_pct": 30.0,
            "target_met": None,
            "disclosure": "No human credit-analyst timing sessions have been logged yet; analyst time saved remains strictly unmeasured.",
        }
        if out_path is not None:
            write_json_atomic(out_path, summary)
        return summary

    def _arm_stats(arm_name: str) -> dict[str, Any]:
        rows = [e for e in active if e["arm"] == arm_name]
        accepted = [e for e in rows if e["reviewer_verdict"] == "accepted"]
        reopen_pass = sum(int(e["reopen_checks_passed"]) for e in rows)
        reopen_tot = sum(int(e["reopen_checks_total"]) for e in rows)
        return {
            "sessions": len(rows),
            "accepted": len(accepted),
            "acceptance_rate": round(len(accepted) / max(1, len(rows)), 4) if rows else None,
            "median_minutes_all": round(median(float(e["elapsed_minutes"]) for e in rows), 2) if rows else None,
            "median_minutes_accepted": round(median(float(e["elapsed_minutes"]) for e in accepted), 2) if accepted else None,
            "reopen_accuracy": round(reopen_pass / max(1, reopen_tot), 4) if reopen_tot else None,
            "scope_or_cutoff_errors": sum(int(e["scope_or_cutoff_errors"]) for e in rows),
        }

    manual = _arm_stats("manual_pdf_and_excel")
    fisco = _arm_stats("fisco_credit_review_workflow")
    m_med = manual["median_minutes_accepted"]
    f_med = fisco["median_minutes_accepted"]
    saved_pct = round(100.0 * (m_med - f_med) / m_med, 2) if (m_med and f_med is not None) else None

    summary = {
        "schema": "fisco-m23-practitioner-study-summary-v1",
        "status": "measured_simulated_dry_run" if include_simulated and not real_entries else "measured",
        "include_simulated": include_simulated,
        "practitioner_runs_completed": len(real_entries),
        "simulated_runs_present": len(sim_entries),
        "unique_analysts": len({e["analyst_id"] for e in active}),
        "manual_pdf_and_excel": manual,
        "fisco_credit_review_workflow": fisco,
        "median_manual_minutes": m_med,
        "median_fisco_minutes": f_med,
        "median_time_saved_pct": saved_pct,
        "target_median_time_reduction_pct": 30.0,
        "target_met": (saved_pct >= 30.0) if saved_pct is not None else None,
    }
    if out_path is not None:
        write_json_atomic(out_path, summary)
    return summary


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="cmd", required=True)

    p_rec = sub.add_parser("record", help="Record one timed credit-review session.")
    p_rec.add_argument("--ledger", type=Path, default=DEFAULT_LEDGER)
    p_rec.add_argument("--analyst-id", required=True)
    p_rec.add_argument("--case-id", required=True)
    p_rec.add_argument("--market", choices=sorted(VALID_MARKETS), required=True)
    p_rec.add_argument("--arm", choices=sorted(VALID_ARMS), required=True)
    p_rec.add_argument("--elapsed-minutes", type=float, required=True)
    p_rec.add_argument("--reopen-passed", type=int, required=True)
    p_rec.add_argument("--reopen-total", type=int, required=True)
    p_rec.add_argument("--verdict", choices=sorted(VALID_VERDICTS), required=True)
    p_rec.add_argument("--errors", type=int, default=0)
    p_rec.add_argument("--memo-fingerprint", default=None)
    p_rec.add_argument("--simulated", action="store_true")
    p_rec.add_argument("--notes", default="")

    p_sum = sub.add_parser("summarize", help="Summarize logged practitioner sessions.")
    p_sum.add_argument("--ledger", type=Path, default=DEFAULT_LEDGER)
    p_sum.add_argument("--include-simulated", action="store_true")
    p_sum.add_argument("--out", type=Path, default=None)

    args = parser.parse_args()
    if args.cmd == "record":
        entry = record_study_session(
            ledger_path=args.ledger,
            analyst_id=args.analyst_id,
            case_id=args.case_id,
            market=args.market,
            arm=args.arm,
            elapsed_minutes=args.elapsed_minutes,
            reopen_checks_passed=args.reopen_passed,
            reopen_checks_total=args.reopen_total,
            reviewer_verdict=args.verdict,
            scope_or_cutoff_errors=args.errors,
            memo_fingerprint=args.memo_fingerprint,
            is_simulated=args.simulated,
            notes=args.notes,
        )
        print(json.dumps(entry, ensure_ascii=False, indent=2))
        return 0

    summary = summarize_study_ledger(
        args.ledger,
        include_simulated=args.include_simulated,
        out_path=args.out,
    )
    print(json.dumps(summary, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
