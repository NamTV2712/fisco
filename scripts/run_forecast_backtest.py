"""Run offline rolling-origin revenue-growth forecast backtest over cached SEC Company Facts."""

from __future__ import annotations

import argparse
import json
import re
from datetime import date
from decimal import Decimal
from pathlib import Path
from typing import Any

from src.ingestion.company_facts import METRIC_CONCEPTS
from src.ingestion.sec_client import RESERVED_ACCEPTANCE_CIKS
from src.retrieval.canonical_json import canonical_json_bytes
from src.runtime.forecasting import QuarterRevenuePoint, evaluate_rolling_forecasts

_CF_URL_RE = re.compile(r"/companyfacts/CIK(\d{10})\.json$", re.I)


def extract_quarterly_revenue_history(facts_payload: dict[str, Any]) -> list[QuarterRevenuePoint]:
    """Extract deduplicated standalone quarterly revenue points (70-115 day duration) from Company Facts."""
    facts_root = facts_payload.get("facts") or {}
    candidates: list[dict[str, Any]] = []
    for concept in METRIC_CONCEPTS.get("revenue", ()):
        if ":" not in concept:
            continue
        tax, tag = concept.split(":", 1)
        units = ((facts_root.get(tax) or {}).get(tag) or {}).get("units") or {}
        for row in units.get("USD") or ():
            if isinstance(row, dict):
                candidates.append(row)

    # Filter to standalone quarterly observations (70..115 days) from 10-Q / 10-K filings,
    # keeping the earliest filing date (first comparable reported actual) per period_end.
    by_period_end: dict[str, dict[str, Any]] = {}
    for item in candidates:
        form = str(item.get("form") or "").upper()
        if form not in {"10-Q", "10-Q/A", "10-K", "10-K/A"}:
            continue
        start = item.get("start")
        end = item.get("end")
        filed = item.get("filed")
        val = item.get("val")
        if not start or not end or not filed or val is None:
            continue
        try:
            dur = (date.fromisoformat(str(end)) - date.fromisoformat(str(start))).days
        except ValueError:
            continue
        if not (70 <= dur <= 115):
            continue
        fy = item.get("fy")
        fp = str(item.get("fp") or "").upper()
        if fp not in {"Q1", "Q2", "Q3", "Q4"}:
            # Infer quarter label from calendar month if fp is FY on a Q4 standalone row
            month = int(str(end)[5:7])
            q_num = ((month - 1) // 3) + 1
            fp = f"Q{q_num}"
        year_str = str(fy) if fy else str(end)[:4]
        fiscal_period = f"{fp} FY{year_str}"
        prev = by_period_end.get(str(end))
        # Prefer earliest reported disclosure (first comparable actual) for strict point-in-time
        if prev is None or str(filed) < str(prev["filed"]):
            by_period_end[str(end)] = {
                "fiscal_period": fiscal_period,
                "period_end": str(end),
                "filed": str(filed),
                "val": Decimal(str(val)),
                "accn": str(item.get("accn") or ""),
            }

    pts = [
        QuarterRevenuePoint(
            fiscal_period=row["fiscal_period"],
            period_end=row["period_end"],
            publication_date=row["filed"],
            revenue=row["val"],
            filing_id=row["accn"],
            currency="USD",
        )
        for row in sorted(by_period_end.values(), key=lambda r: r["period_end"])
        if row["val"] > Decimal(0)
    ]
    # Remove duplicate near-adjacent period_end dates (< 45 days apart) keeping earlier
    deduped: list[QuarterRevenuePoint] = []
    for pt in pts:
        if deduped:
            gap = (date.fromisoformat(pt.period_end) - date.fromisoformat(deduped[-1].period_end)).days
            if gap < 45:
                continue
        deduped.append(pt)
    return deduped


def load_cached_histories(cache_dirs: list[Path]) -> dict[str, list[QuarterRevenuePoint]]:
    """Scan SourceCache directories offline for non-PFGC Company Facts JSONs."""
    histories: dict[str, list[QuarterRevenuePoint]] = {}
    for root in cache_dirs:
        urls_dir = root / "urls"
        sha_dir = root / "sha256"
        if not urls_dir.is_dir():
            continue
        for receipt_path in sorted(urls_dir.glob("*.json")):
            try:
                rec = json.loads(receipt_path.read_bytes())
            except Exception:
                continue
            url = str(rec.get("url") or "")
            m = _CF_URL_RE.search(url)
            if not m:
                continue
            cik = m.group(1)
            if int(cik) in RESERVED_ACCEPTANCE_CIKS:
                continue
            if cik in histories:
                continue
            digest = str(rec.get("sha256") or "")
            if not digest.startswith("sha256:"):
                continue
            blob = sha_dir / f"{digest[7:]}.blob"
            if not blob.is_file():
                continue
            try:
                payload = json.loads(blob.read_bytes())
            except Exception:
                continue
            pts = extract_quarterly_revenue_history(payload)
            if pts:
                histories[cik] = pts
    return histories


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--cache",
        type=Path,
        action="append",
        required=True,
        help="Path to a SourceCache directory (containing urls/ and sha256/)",
    )
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--reserved-origins", type=int, default=8)
    parser.add_argument("--min-quarters", type=int, default=20)
    args = parser.parse_args()

    histories = load_cached_histories(args.cache)
    with_events = evaluate_rolling_forecasts(
        histories,
        reserved_origins=args.reserved_origins,
        min_quarters=args.min_quarters,
        include_events=True,
    )
    without_events = evaluate_rolling_forecasts(
        histories,
        reserved_origins=args.reserved_origins,
        min_quarters=args.min_quarters,
        include_events=False,
    )
    report = {
        "schema": "fisco-forecast-backtest-receipt-v1",
        "cache_dirs": [str(p) for p in args.cache],
        "pfgc_excluded": True,
        "with_events": with_events,
        "without_events": without_events,
    }
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_bytes(canonical_json_bytes(report))
    print(
        json.dumps(
            {
                "total_issuers": with_events.get("total_issuers"),
                "eligible_issuers": with_events.get("eligible_issuers"),
                "eligible_issuer_fraction": with_events.get("eligible_issuer_fraction"),
                "issuer_weighted_mae": with_events.get("issuer_weighted_mae"),
                "direction_accuracy": with_events.get("direction_accuracy"),
                "interval_80_observed_coverage": with_events.get("interval_80_observed_coverage"),
                "gates": with_events.get("gates"),
                "release_gate_passed": with_events.get("release_gate_passed"),
            },
            indent=2,
        )
    )


if __name__ == "__main__":
    main()
