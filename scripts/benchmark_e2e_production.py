"""Measure Cold, Warm, and Post-Restart End-to-End latency, cache hit rate, and Cost/Brief."""

from __future__ import annotations

import argparse
import json
import math
import time
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from src.retrieval.canonical_json import canonical_json_bytes
from src.runtime.live_sec import LiveSecService

# Reference unit pricing (USD per 1M tokens) for budgeted Groq / frontier narrative writer estimation
DEFAULT_INPUT_USD_PER_MTOK = 0.15
DEFAULT_OUTPUT_USD_PER_MTOK = 0.60


def _percentile(values: list[float], pct: float) -> float:
    if not values:
        return 0.0
    ordered = sorted(values)
    idx = max(0, min(len(ordered) - 1, math.ceil(pct * len(ordered)) - 1))
    return round(ordered[idx], 2)


def run_production_benchmark(
    *,
    cache_root: Path,
    queries: list[str],
    knowledge_as_of: str = "2026-03-31",
) -> dict[str, Any]:
    """Benchmark Cold, Warm, and Post-Restart latency on offline cached SEC queries."""
    def _run_pass(svc: LiveSecService) -> tuple[list[float], int]:
        latencies: list[float] = []
        verified = 0
        for q in queries:
            t0 = time.perf_counter()
            res = svc.answer_live_question(q, knowledge_as_of=knowledge_as_of)
            latencies.append((time.perf_counter() - t0) * 1000.0)
            if res.get("status") == "VERIFIED":
                verified += 1
        return latencies, verified

    # 1. Cold start (fresh LiveSecService instance, empty in-memory caches)
    svc_cold = LiveSecService(root=cache_root, client=None)
    cold_ms, cold_ver = _run_pass(svc_cold)

    # 2. Warm pass (same instance, warm in-memory caches)
    warm_ms, warm_ver = _run_pass(svc_cold)

    # 3. Post-restart pass (brand-new instance reading strictly from disk cache)
    svc_restart = LiveSecService(root=cache_root, client=None)
    restart_ms, restart_ver = _run_pass(svc_restart)

    # Deterministic path uses 0 LLM calls -> $0.0000; also compute budgeted LLM narrative estimate
    est_in_tok = 3_500
    est_out_tok = 650
    est_llm_brief_usd = round(
        (est_in_tok / 1_000_000) * DEFAULT_INPUT_USD_PER_MTOK
        + (est_out_tok / 1_000_000) * DEFAULT_OUTPUT_USD_PER_MTOK,
        6,
    )

    def _stats(vals: list[float], ver: int) -> dict[str, Any]:
        return {
            "n": len(vals),
            "verified": ver,
            "p50_ms": _percentile(vals, 0.50),
            "p95_ms": _percentile(vals, 0.95),
            "mean_ms": round(sum(vals) / max(1, len(vals)), 2),
        }

    return {
        "schema": "fisco-production-benchmark-v1",
        "generated_at": datetime.now(UTC).isoformat(),
        "cache_root": str(cache_root),
        "knowledge_as_of": knowledge_as_of,
        "query_count": len(queries),
        "cold": _stats(cold_ms, cold_ver),
        "warm": _stats(warm_ms, warm_ver),
        "post_restart": _stats(restart_ms, restart_ver),
        "cost_per_brief_usd": {
            "deterministic_mode_actual": 0.0,
            "budgeted_narrative_llm_estimate": est_llm_brief_usd,
            "assumptions": {
                "input_tokens": est_in_tok,
                "output_tokens": est_out_tok,
                "input_usd_per_mtok": DEFAULT_INPUT_USD_PER_MTOK,
                "output_usd_per_mtok": DEFAULT_OUTPUT_USD_PER_MTOK,
            },
        },
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--cache-root", type=Path, default=Path(".local/filingscope/m14-auto-public"))
    parser.add_argument(
        "--output",
        type=Path,
        default=Path(".local/release-20261220/production-benchmark/benchmark-receipt.json"),
    )
    args = parser.parse_args()

    sample_queries = [
        "What was the revenue of CIK 0001069183 in Q2 FY2025 as originally reported?",
        "What was the operating income of CIK 0001766502 in Q3 FY2025 as originally reported?",
        "Compare the operating margin of CIK 0001069183 and CIK 0001766502 in Q2 FY2025 as originally reported.",
        "What was the total assets of CIK 0001261333 in Q3 FY2025 as originally reported?",
        "Doanh thu của CIK 0001069183 trong Q2 FY2025 theo báo cáo gốc là bao nhiêu?",
    ]
    report = run_production_benchmark(cache_root=args.cache_root, queries=sample_queries)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_bytes(canonical_json_bytes(report))
    print(json.dumps(report, indent=2))


if __name__ == "__main__":
    main()
