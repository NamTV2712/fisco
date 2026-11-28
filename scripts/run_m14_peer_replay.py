"""Acquire and replay the frozen M14 engineering coverage cohort."""

from __future__ import annotations

import argparse
import json
import subprocess
from collections import Counter
from datetime import UTC, datetime
from pathlib import Path

from configs.settings import settings
from src.evaluation.m10_harness import evaluate_peer_grid_coverage
from src.ingestion.sec_client import SECEdgarClient, assert_issuer_not_reserved
from src.ingestion.sec_corpus import SourceCache
from src.retrieval.canonical_json import canonical_json_bytes, sha256_file
from src.runtime.live_sec import LiveSecService
from src.runtime.peer_grid import build_peer_grid
from src.runtime.sec_fact_engine import PEER_GRID_KPIS


GROUPS = {
    "consumer": ("PEP", "KO", "KDP", "STZ", "MNST", "SBUX", "MDLZ", "KHC"),
    "retail": ("WMT", "COST", "TGT", "HD", "LOW", "TJX", "ROST", "BBY"),
    "technology": ("AAPL", "MSFT", "ORCL", "IBM", "CSCO", "ANET", "AKAM", "FFIV", "HPQ"),
}
PERIODS = tuple(f"Q{quarter} FY{year}" for year in (2024, 2025) for quarter in range(1, 5))
CUTOFF = "2026-03-31"


def write(path: Path, data: object) -> None:
    SourceCache._atomic_write(path, canonical_json_bytes(data))


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--cache", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--offline", action="store_true")
    args = parser.parse_args()
    if not args.offline and "@" not in settings.sec_user_agent:
        parser.error("Set SEC_USER_AGENT with a real contact email for acquisition.")
    client = None if args.offline else SECEdgarClient(settings.sec_user_agent)
    service = LiveSecService(root=args.cache, client=client)
    args.output.mkdir(parents=True, exist_ok=True)
    cohort_path = args.output / "cohort.json"
    cohort_manifest = {
        "schema": "filingscope-m14-coverage-cohort-v1",
        "purpose": "engineering coverage on public issuers",
        "knowledge_as_of": CUTOFF,
        "fiscal_periods": list(PERIODS),
        "metrics": list(PEER_GRID_KPIS),
        "issuer_groups": {group: list(tickers) for group, tickers in GROUPS.items()},
        "currency": "USD",
        "revision_policy": "as_originally_reported",
    }
    if cohort_path.exists() and json.loads(cohort_path.read_bytes()) != cohort_manifest:
        parser.error("The output contains a different frozen cohort.")
    write(cohort_path, cohort_manifest)
    source_revision = subprocess.check_output(["git", "rev-parse", "HEAD"], text=True).strip()
    for ticker in (ticker for tickers in GROUPS.values() for ticker in tickers):
        assert_issuer_not_reserved(ticker=ticker)
    keys = [
        (ticker, period, metric)
        for group in GROUPS.values() for ticker in group for period in PERIODS for metric in PEER_GRID_KPIS
    ]
    assert len(set(keys)) == len(keys) == 1600

    grids = []
    failures = {}
    artifacts = {}
    group_summary = {}
    for group, tickers in GROUPS.items():
        counts = Counter()
        for ticker in tickers:
            path = args.output / f"grid-{ticker}.json"
            try:
                grid = build_peer_grid(
                    service, [ticker], knowledge_as_of=CUTOFF, requested_currency="USD",
                    revision_policy="as_originally_reported", history_quarters=14, fiscal_periods=PERIODS,
                )
                write(path, grid)
            except Exception as exc:
                failures[ticker] = type(exc).__name__
                counts["failed_issuers"] += 1
                print(f"{ticker}: unavailable ({type(exc).__name__})", flush=True)
                continue
            grids.append(grid)
            artifacts[ticker] = {"file": path.name, "sha256": sha256_file(path)}
            counts.update(cell["status"] for cell in grid["cells"])
            print(f"{ticker}: {grid['status']} {len(grid['cells'])} returned cells", flush=True)
        group_summary[group] = counts
    audit_file = args.output / "audit-sample.json"
    coverage = evaluate_peer_grid_coverage(grids, requested_cell_keys=keys, audit_sample_path=audit_file)
    coverage.pop("stratified_audit_sample")
    write(args.output / "coverage.json", {
        "schema": "filingscope-m14-coverage-receipt-v1",
        "finished_at": datetime.now(UTC).isoformat(),
        "git_head": source_revision,
        "cohort_sha256": sha256_file(cohort_path),
        "source_mode": "offline_replay" if args.offline else "live_sec",
        "request_attempts": client.request_count if client else 0,
        "node_count": len(keys),
        "results": coverage,
        "groups": group_summary,
        "issuer_artifacts": artifacts,
        "issuer_failures": failures,
        "audit_sample_sha256": sha256_file(audit_file),
        "independent_review": "pending",
    })
    print(json.dumps({"counts": coverage["counts"], "issuer_failures": failures}, sort_keys=True))
    if failures:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
