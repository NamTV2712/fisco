"""Build FiSco's 3-Tier Evaluation Scorecard (JSON + HTML Dashboard) from real evaluation receipts."""

from __future__ import annotations

import argparse
import json
from pathlib import Path

from src.evaluation.scorecard import build_fisco_scorecard, render_scorecard_dashboard_html
from src.retrieval.canonical_json import canonical_json_bytes

DEFAULT_M5 = Path(
    ".local/release-20261220/financebench-groq120b-2026-11-23/m5-paired-6policy-20261124-5d1570f/m5-paired-analysis.json"
)
DEFAULT_IR_SCORE = Path(
    ".local/release-20261220/financebench-groq120b-2026-11-23/retrieval-statement-dev-score-v2-184340e.json"
)
DEFAULT_M14_POST = Path(".local/release-20261220/m14-post-roadmap-v2/task-score.json")
DEFAULT_M14_POST_PREV = Path(".local/release-20261220/m14-post-roadmap/task-score.json")
DEFAULT_M14_FALLBACK = Path(".local/release-20261220/m14-automatic-models/task-score.json")
DEFAULT_AUDIT = Path(".local/release-20261220/m14-automatic-v2/audit.json")
DEFAULT_FORECAST = Path(".local/release-20261220/forecast-backtest/backtest-receipt.json")
DEFAULT_PROD_BENCH = Path(".local/release-20261220/production-benchmark/benchmark-receipt.json")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--m5", type=Path, default=DEFAULT_M5)
    parser.add_argument("--m14-score", type=Path, default=None)
    parser.add_argument("--m14-audit", type=Path, default=DEFAULT_AUDIT)
    parser.add_argument("--forecast", type=Path, default=DEFAULT_FORECAST)
    parser.add_argument("--ir-score", type=Path, default=DEFAULT_IR_SCORE)
    parser.add_argument("--prod-bench", type=Path, default=DEFAULT_PROD_BENCH)
    parser.add_argument(
        "--output-dir",
        type=Path,
        default=Path(".local/release-20261220/eval-scorecard"),
    )
    args = parser.parse_args()

    m14_path = args.m14_score
    if m14_path is None:
        m14_path = (
            DEFAULT_M14_POST
            if DEFAULT_M14_POST.is_file()
            else (DEFAULT_M14_POST_PREV if DEFAULT_M14_POST_PREV.is_file() else DEFAULT_M14_FALLBACK)
        )

    scorecard = build_fisco_scorecard(
        m5_analysis_path=args.m5,
        m14_task_score_path=m14_path,
        m14_audit_path=args.m14_audit,
        forecast_backtest_path=args.forecast,
        ir_score_path=args.ir_score,
        production_benchmark_path=args.prod_bench,
    )
    args.output_dir.mkdir(parents=True, exist_ok=True)
    json_path = args.output_dir / "scorecard.json"
    html_path = args.output_dir / "scorecard.html"
    json_path.write_bytes(canonical_json_bytes(scorecard))
    html_path.write_text(render_scorecard_dashboard_html(scorecard), encoding="utf-8")
    print(json.dumps({
        "json_path": str(json_path),
        "html_path": str(html_path),
        "tier1_safety_gates": scorecard["tier1_safety_gates"],
        "forecast_release_gate_passed": (scorecard["tier3_system_and_forecast"].get("forecast_rolling_origin") or {}).get("release_gate_passed"),
    }, indent=2))


if __name__ == "__main__":
    main()
