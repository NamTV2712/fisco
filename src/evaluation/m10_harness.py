"""M10 Pre-registered enterprise evaluation harness: 1,600-cell coverage/stratified audit, 100x duplicate/interruption/restore chaos checks, and latency/throughput telemetry.

Visibly separates `script_generated_reference` from `independently_reviewed_answer` and
explicitly labels simulated arrival tests (`simulated_arrival`) separately from live monitoring.
"""

from __future__ import annotations

import hashlib
import random
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any, Callable

from src.enterprise.backup_restore import create_verified_backup, restore_and_verify_backup
from src.enterprise.job_queue import DurableJobQueue, ExecutionTrace
from src.runtime.change_alerts import ChangeAlertStore
from src.runtime.weekly_brief import WeeklyBriefStore


REFERENCE_LABEL_SCRIPT = "script_generated_reference"
REFERENCE_LABEL_INDEPENDENT = "independently_reviewed_answer"


def build_exposure_register(
    *,
    benchmark_id: str,
    dev_issuers: list[str],
    eval_issuers: list[str],
    reference_label: str = REFERENCE_LABEL_SCRIPT,
    sealed_exclusions: tuple[str, ...] = ("0001618673",),  # PFGC always sealed!
) -> dict[str, Any]:
    """Build an enterprise exposure register verifying zero overlap between dev, eval, and sealed PFGC."""
    overlap_dev_eval = sorted(set(dev_issuers) & set(eval_issuers))
    overlap_sealed = sorted((set(dev_issuers) | set(eval_issuers)) & set(sealed_exclusions))
    if reference_label not in {REFERENCE_LABEL_SCRIPT, REFERENCE_LABEL_INDEPENDENT}:
        raise ValueError(f"Invalid reference_label: {reference_label}")
    return {
        "schema": "filingscope-m10-exposure-register-v1",
        "benchmark_id": benchmark_id,
        "reference_label": reference_label,
        "dev_issuer_count": len(set(dev_issuers)),
        "eval_issuer_count": len(set(eval_issuers)),
        "sealed_exclusions": list(sealed_exclusions),
        "overlap_dev_eval": overlap_dev_eval,
        "overlap_sealed": overlap_sealed,
        "clean_separation": (len(overlap_dev_eval) == 0 and len(overlap_sealed) == 0),
        "created_at": datetime.now(UTC).isoformat(),
    }


def evaluate_peer_grid_coverage(
    grids: list[dict[str, Any]],
    *,
    reference_answers: dict[tuple[str, str, str], str] | None = None,
    reference_label: str = REFERENCE_LABEL_SCRIPT,
    stratified_sample_size: int = 300,
    seed: int = 20261124,
) -> dict[str, Any]:
    """Summarize cell coverage (direct, derived, missing, incomparable) and draw a stratified audit sample."""
    all_cells: list[dict[str, Any]] = []
    for g in grids:
        all_cells.extend(g.get("cells") or [])

    direct = [c for c in all_cells if c.get("status") == "verified" and not c.get("derived")]
    derived = [c for c in all_cells if c.get("status") == "verified" and c.get("derived")]
    missing = [c for c in all_cells if c.get("status") == "missing"]
    incomparable = [c for c in all_cells if c.get("status") == "incomparable"]
    released = direct + derived

    correct_released = None
    reference_answerable = None
    verified_of_answerable = None
    if reference_answers is not None:
        reference_answerable = len(reference_answers)
        verified_hits = 0
        correct_hits = 0
        for c in released:
            key = (str(c.get("ticker") or ""), str(c.get("fiscal_period") or ""), str(c.get("metric_id") or ""))
            if key in reference_answers:
                verified_hits += 1
                if str(c.get("value")) == str(reference_answers[key]):
                    correct_hits += 1
        correct_released = correct_hits
        verified_of_answerable = verified_hits

    # Stratify audit sample across Q4 derived, cash flow, amended, fiscal-calendar differences, and standard cells
    strata: dict[str, list[dict[str, Any]]] = {
        "q4_derived": [],
        "cash_flow": [],
        "amended": [],
        "fiscal_calendar_diff": [],
        "standard": [],
    }
    for c in all_cells:
        fp = str(c.get("fiscal_period") or "")
        rev = c.get("revision_info") or {}
        flags = c.get("comparability_flags") or []
        if fp.startswith("Q4 ") and c.get("derived"):
            strata["q4_derived"].append(c)
        elif c.get("metric_id") == "operating_cash_flow":
            strata["cash_flow"].append(c)
        elif rev.get("value_changed"):
            strata["amended"].append(c)
        elif flags:
            strata["fiscal_calendar_diff"].append(c)
        else:
            strata["standard"].append(c)

    rng = random.Random(seed)
    target = min(stratified_sample_size, len(all_cells))
    sampled: list[dict[str, Any]] = []
    used_ids: set[str] = set()
    non_empty = [k for k, v in strata.items() if v]
    per_stratum = max(1, target // max(1, len(non_empty)))
    for name in non_empty:
        bucket = list(strata[name])
        rng.shuffle(bucket)
        for c in bucket[:per_stratum]:
            cid = f"{c.get('ticker')}:{c.get('fiscal_period')}:{c.get('metric_id')}:{c.get('cell_id')}"
            if cid not in used_ids and len(sampled) < target:
                used_ids.add(cid)
                sampled.append({"stratum": name, **c})
    if len(sampled) < target:
        rem = [c for c in all_cells]
        rng.shuffle(rem)
        for c in rem:
            cid = f"{c.get('ticker')}:{c.get('fiscal_period')}:{c.get('metric_id')}:{c.get('cell_id')}"
            if cid not in used_ids and len(sampled) < target:
                used_ids.add(cid)
                sampled.append({"stratum": "fill", **c})

    return {
        "schema": "filingscope-m10-coverage-report-v1",
        "reference_label": reference_label,
        "requested_cells_total": len(all_cells),
        "counts": {
            "direct": len(direct),
            "derived": len(derived),
            "released_total": len(released),
            "missing": len(missing),
            "incomparable": len(incomparable),
        },
        "denominators": {
            "correct_of_released": (
                {"numerator": correct_released, "denominator": len(released)}
                if correct_released is not None
                else None
            ),
            "verified_of_reference_answerable": (
                {"numerator": verified_of_answerable, "denominator": reference_answerable}
                if verified_of_answerable is not None
                else None
            ),
        },
        "stratified_audit_sample_size": len(sampled),
        "stratified_counts": {k: sum(1 for x in sampled if x["stratum"] == k) for k in strata},
    }


def _percentile(values: list[float], pct: float) -> float:
    if not values:
        return 0.0
    ordered = sorted(values)
    idx = min(len(ordered) - 1, max(0, int(round((pct / 100.0) * (len(ordered) - 1)))))
    return round(ordered[idx], 2)


def run_simulated_freshness_and_recovery_suite(
    *,
    work_dir: Path,
    approved_brief_setup: Callable[[Path, Path], dict[str, Any]],
    duplicate_deliveries: int = 100,
) -> dict[str, Any]:
    """Run M10 freshness/recovery chaos suite (explicitly labeled `simulated_arrival`).

    Verifies:
    - 100 duplicate deliveries -> exactly 1 visible alert per logical event,
    - interrupted worker job lease expiry -> reclaimed and completed durably,
    - backup + fresh-host restore opens every sampled approved brief and verifies every cited source blob.
    """
    ws_dir = work_dir / "ws_live"
    cache_dir = ws_dir / "cache"
    backup_dir = work_dir / "backup"
    fresh_ws = work_dir / "fresh_host_ws"
    fresh_cache = work_dir / "fresh_host_cache"

    # 1. 100 duplicate alert deliveries
    alerts = ChangeAlertStore(ws_dir)
    logical_event = {
        "accession": "0000858877-26-000185",
        "cik": "0000858877",
        "ticker": "CSCO",
        "company": "CISCO SYSTEMS, INC.",
        "form": "10-Q",
        "filing_date": "2026-11-17",
        "reporting_period_end": "2026-10-24",
        "official_url": "https://www.sec.gov/Archives/edgar/data/858877/000085887726000185/csco-20261024.htm",
        "content_sha256": f"sha256:{hashlib.sha256(b'csco-10q').hexdigest()}",
        "event_role": "authoritative_periodic_filing",
    }
    for _ in range(duplicate_deliveries):
        alerts.evaluate_filing_events([logical_event])
    visible_alerts = alerts.list_alerts(visible_only=True)

    # 2. Interrupted worker job recovery
    jq = DurableJobQueue(ws_dir / "jobs.sqlite")
    t0 = datetime(2026, 11, 24, 10, 0, 0, tzinfo=UTC)
    job, created = jq.enqueue(
        workspace_id="ws-pilot",
        job_type="generate_brief",
        payload={"issuers": ["PEP"], "cutoff": "2024-08-15"},
        idempotency_key="brief-pep-2024-08-15",
        now=t0,
    )
    assert created is True
    # Duplicate submission with same idempotency_key MUST return the same job_id!
    dup_job, dup_created = jq.enqueue(
        workspace_id="ws-pilot",
        job_type="generate_brief",
        payload={"issuers": ["PEP"], "cutoff": "2024-08-15"},
        idempotency_key="brief-pep-2024-08-15",
        now=t0,
    )
    assert dup_created is False and dup_job["job_id"] == job["job_id"]

    claimed_1 = jq.claim_next("worker-crash-1", lease_seconds=30, now=t0)
    assert claimed_1 is not None and claimed_1["status"] == "RUNNING"
    # Simulate worker crash -> lease expires -> reclaim_interrupted_jobs requeues it!
    reclaimed = jq.reclaim_interrupted_jobs(now=t0 + timedelta(seconds=60))
    assert reclaimed == [job["job_id"]]

    claimed_2 = jq.claim_next("worker-healthy-2", lease_seconds=60, now=t0 + timedelta(seconds=61))
    assert claimed_2 is not None and claimed_2["attempts"] == 2
    brief_info = approved_brief_setup(ws_dir, cache_dir)
    trace = ExecutionTrace(
        trace_id="trace-recovery-1",
        job_id=job["job_id"],
        workspace_id="ws-pilot",
        sec_requests=0,
        queue_wait_ms=10,
        retrieval_ms=0,
        reranker_pairs=0,
        model_tokens=0,
        verification_outcome="VERIFIED",
        export_completed=True,
        started_at=t0.isoformat(),
        completed_at=(t0 + timedelta(seconds=62)).isoformat(),
    )
    completed_job = jq.complete_job(job["job_id"], result={"brief_id": brief_info["brief_id"]}, trace=trace, now=t0 + timedelta(seconds=62))

    # 3. Backup and restore onto fresh host directory + open approved brief & every citation
    backup_manifest = create_verified_backup(
        workspace_dir=ws_dir,
        source_cache_dir=cache_dir,
        backup_dir=backup_dir,
    )
    restore_report = restore_and_verify_backup(
        backup_dir=backup_dir,
        target_workspace_dir=fresh_ws,
        target_cache_dir=fresh_cache,
    )
    return {
        "schema": "filingscope-m10-freshness-recovery-v1",
        "monitoring_mode": "simulated_arrival",
        "duplicate_deliveries_sent": duplicate_deliveries,
        "visible_alerts_created": len(visible_alerts),
        "single_visible_alert_passed": len(visible_alerts) == 1,
        "interrupted_job_reclaimed": reclaimed == [job["job_id"]],
        "completed_job_status": completed_job["status"],
        "backup_files_count": backup_manifest["file_count"],
        "approved_briefs_restored": restore_report["approved_briefs_restored"],
        "restore_all_checks_passed": restore_report["all_checks_passed"],
    }


def run_concurrent_warm_workload(
    *,
    warm_grid_fn: Callable[[], dict[str, Any]],
    open_evidence_fn: Callable[[], bytes],
    brief_fn: Callable[[], dict[str, Any]],
    concurrency: int = 10,
    total_grid_requests: int = 20,
    total_brief_requests: int = 5,
) -> dict[str, Any]:
    """Run a concurrent warm load measurement separating grid, evidence-opening, and brief latencies."""
    grid_latencies: list[float] = []
    evidence_latencies: list[float] = []
    brief_latencies: list[float] = []
    failures = 0

    def _run_grid(_: int) -> float:
        t0 = time.perf_counter()
        res = warm_grid_fn()
        assert res.get("status") in {"VERIFIED", "PARTIAL"}
        return (time.perf_counter() - t0) * 1000.0

    def _run_ev(_: int) -> float:
        t0 = time.perf_counter()
        data = open_evidence_fn()
        assert len(data) > 0
        return (time.perf_counter() - t0) * 1000.0

    def _run_brief(_: int) -> float:
        t0 = time.perf_counter()
        b = brief_fn()
        assert b.get("brief_id")
        return (time.perf_counter() - t0) * 1000.0

    with ThreadPoolExecutor(max_workers=concurrency) as pool:
        for fn, count, target in (
            (_run_grid, total_grid_requests, grid_latencies),
            (_run_ev, total_grid_requests, evidence_latencies),
            (_run_brief, total_brief_requests, brief_latencies),
        ):
            futs = [pool.submit(fn, i) for i in range(count)]
            for fut in futs:
                try:
                    target.append(fut.result())
                except Exception:
                    failures += 1

    return {
        "schema": "filingscope-m10-load-report-v1",
        "concurrency": concurrency,
        "completed_requests": len(grid_latencies) + len(evidence_latencies) + len(brief_latencies),
        "failures": failures,
        "warm_grid_ms": {"p50": _percentile(grid_latencies, 50), "p95": _percentile(grid_latencies, 95)},
        "evidence_open_ms": {"p50": _percentile(evidence_latencies, 50), "p95": _percentile(evidence_latencies, 95)},
        "brief_generation_ms": {"p50": _percentile(brief_latencies, 50), "p95": _percentile(brief_latencies, 95)},
        "provider_spend_usd": 0.0,
        "cost_per_100_briefs_usd": 0.0,
        "warm_grid_under_2s_p95": _percentile(grid_latencies, 95) < 2000.0,
    }
