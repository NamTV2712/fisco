"""M10/M11.4 Pre-registered enterprise evaluation harness: CIK-canonicalized exposure register, Decimal typed scoring, pre-enumerated cell coverage & persisted stratified audit samples, and fail-closed latency/failure gates."""

from __future__ import annotations

import hashlib
import json
import random
import re
import time
from collections.abc import Sequence
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Any, Callable

from src.enterprise.backup_restore import create_verified_backup, restore_and_verify_backup
from src.enterprise.job_queue import DurableJobQueue, ExecutionTrace
from src.ingestion.company_facts import normalize_cik
from src.retrieval.canonical_json import canonical_json_bytes
from src.runtime.change_alerts import ChangeAlertStore


REFERENCE_LABEL_SCRIPT = "script_generated_reference"
REFERENCE_LABEL_INDEPENDENT = "independently_reviewed_answer"


def canonicalize_issuer_id(raw: str | int) -> str:
    """Normalize CIK variants ('858877', '0000858877', 'CIK0000858877', 858877) to 10-digit canonical CIK."""
    text = str(raw).strip()
    stripped = re.sub(r"^CIK\s*", "", text, flags=re.I)
    if re.fullmatch(r"\d{1,10}", stripped) and int(stripped) > 0:
        return normalize_cik(stripped)
    return text.upper()


def build_exposure_register(
    *,
    benchmark_id: str,
    dev_issuers: Sequence[str | int],
    eval_issuers: Sequence[str | int],
    reference_label: str = REFERENCE_LABEL_SCRIPT,
    sealed_exclusions: Sequence[str | int] = ("0001618673",),  # PFGC always sealed!
) -> dict[str, Any]:
    """Build an enterprise exposure register canonicalizing CIKs before checking dev/eval/PFGC overlap."""
    dev_canon = {canonicalize_issuer_id(x) for x in dev_issuers}
    eval_canon = {canonicalize_issuer_id(x) for x in eval_issuers}
    sealed_canon = {canonicalize_issuer_id(x) for x in sealed_exclusions}

    overlap_dev_eval = sorted(dev_canon & eval_canon)
    overlap_sealed = sorted((dev_canon | eval_canon) & sealed_canon)
    if reference_label not in {REFERENCE_LABEL_SCRIPT, REFERENCE_LABEL_INDEPENDENT}:
        raise ValueError(f"Invalid reference_label: {reference_label}")
    return {
        "schema": "filingscope-m10-exposure-register-v2",
        "benchmark_id": benchmark_id,
        "reference_label": reference_label,
        "dev_issuers_canonical": sorted(dev_canon),
        "eval_issuers_canonical": sorted(eval_canon),
        "dev_issuer_count": len(dev_canon),
        "eval_issuer_count": len(eval_canon),
        "sealed_exclusions": sorted(sealed_canon),
        "overlap_dev_eval": overlap_dev_eval,
        "overlap_sealed": overlap_sealed,
        "clean_separation": (len(overlap_dev_eval) == 0 and len(overlap_sealed) == 0),
        "created_at": datetime.now(UTC).isoformat(),
    }


def _typed_numeric_match(
    pred_value: Any,
    pred_unit: str | None,
    ref_entry: Any,
    *,
    tolerance: Decimal = Decimal("0.0001"),
) -> bool:
    """Compare numeric cell values using exact Decimal and typed unit compatibility (1.0 == 1.00)."""
    ref_unit: str | None = None
    if isinstance(ref_entry, dict):
        ref_val_raw = ref_entry.get("value")
        ref_unit = ref_entry.get("unit")
    elif isinstance(ref_entry, tuple) and len(ref_entry) == 2:
        ref_val_raw, ref_unit = ref_entry
    else:
        ref_val_raw = ref_entry

    if ref_unit is not None and pred_unit is not None and str(ref_unit).upper() != str(pred_unit).upper():
        return False
    try:
        p_dec = Decimal(str(pred_value))
        r_dec = Decimal(str(ref_val_raw))
    except (InvalidOperation, ValueError, TypeError):
        return False
    if p_dec == r_dec:
        return True
    return abs(p_dec - r_dec) <= tolerance


def evaluate_peer_grid_coverage(
    grids: list[dict[str, Any]],
    *,
    requested_cell_keys: Sequence[tuple[str, str, str]] | None = None,
    reference_answers: dict[tuple[str, str, str], Any] | None = None,
    reference_label: str = REFERENCE_LABEL_SCRIPT,
    stratified_sample_size: int = 300,
    audit_sample_path: Path | None = None,
    seed: int = 20261124,
) -> dict[str, Any]:
    """Summarize cell coverage with pre-enumerated denominators, Decimal matching, and persisted audit sample + selection probabilities."""
    observed_cells: list[dict[str, Any]] = []
    for g in grids:
        observed_cells.extend(g.get("cells") or [])

    # M11.4: Pre-enumerate every requested cell before scoring so short histories / missing filings never shrink denominators!
    all_cells: list[dict[str, Any]] = list(observed_cells)
    if requested_cell_keys is not None:
        observed_by_key: dict[tuple[str, str, str], dict[str, Any]] = {}
        for c in observed_cells:
            k = (
                canonicalize_issuer_id(c.get("cik") or c.get("ticker") or c.get("issuer_query") or ""),
                str(c.get("fiscal_period") or ""),
                str(c.get("metric_id") or ""),
            )
            observed_by_key[k] = c
            tkr_k = (
                str(c.get("ticker") or "").upper(),
                str(c.get("fiscal_period") or ""),
                str(c.get("metric_id") or ""),
            )
            observed_by_key.setdefault(tkr_k, c)

        enumerated: list[dict[str, Any]] = []
        for idx, (issuer_key, period, metric_id) in enumerate(requested_cell_keys, start=1):
            canon_iss = canonicalize_issuer_id(issuer_key)
            hit = observed_by_key.get((canon_iss, period, metric_id)) or observed_by_key.get((str(issuer_key).upper(), period, metric_id))
            if hit is not None:
                enumerated.append(hit)
            else:
                enumerated.append({
                    "cell_id": f"missing_req_{idx}",
                    "issuer_query": str(issuer_key),
                    "cik": canon_iss if canon_iss.isdigit() else None,
                    "ticker": str(issuer_key).upper() if not canon_iss.isdigit() else None,
                    "metric_id": metric_id,
                    "fiscal_period": period,
                    "status": "missing",
                    "reason": "short_history_or_missing_filing",
                    "derived": False,
                    "comparability_flags": [],
                })
        all_cells = enumerated

    direct = [c for c in all_cells if c.get("status") == "verified" and not c.get("derived")]
    derived = [c for c in all_cells if c.get("status") == "verified" and c.get("derived")]
    missing = [c for c in all_cells if c.get("status") == "missing"]
    incomparable = [c for c in all_cells if c.get("status") == "incomparable"]
    released = direct + derived

    correct_released = None
    reference_answerable = None
    verified_of_answerable = None
    if reference_answers is not None:
        # Canonicalize reference keys by ticker/CIK
        canon_refs: dict[tuple[str, str, str], Any] = {}
        for (rk_iss, rk_per, rk_met), rv in reference_answers.items():
            canon_refs[(canonicalize_issuer_id(rk_iss), str(rk_per), str(rk_met))] = rv
            canon_refs[(str(rk_iss).upper(), str(rk_per), str(rk_met))] = rv
        reference_answerable = len(reference_answers)
        verified_hits = 0
        correct_hits = 0
        for c in released:
            k_tkr = (str(c.get("ticker") or "").upper(), str(c.get("fiscal_period") or ""), str(c.get("metric_id") or ""))
            k_cik = (canonicalize_issuer_id(c.get("cik") or ""), str(c.get("fiscal_period") or ""), str(c.get("metric_id") or "")) if c.get("cik") else None
            ref_val = canon_refs.get(k_tkr)
            if ref_val is None and k_cik is not None:
                ref_val = canon_refs.get(k_cik)
            if ref_val is not None:
                verified_hits += 1
                if _typed_numeric_match(c.get("value"), c.get("unit"), ref_val):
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

    # First pass: allocate equal targets per non-empty stratum, then backfill proportionally
    allocated_by_stratum: dict[str, list[dict[str, Any]]] = {k: [] for k in strata}
    for name in non_empty:
        bucket = list(strata[name])
        rng.shuffle(bucket)
        for c in bucket[:per_stratum]:
            cid = f"{c.get('ticker')}:{c.get('cik')}:{c.get('fiscal_period')}:{c.get('metric_id')}:{c.get('cell_id')}"
            if cid not in used_ids and sum(len(v) for v in allocated_by_stratum.values()) < target:
                used_ids.add(cid)
                allocated_by_stratum[name].append(c)
    if sum(len(v) for v in allocated_by_stratum.values()) < target:
        for name in non_empty:
            bucket = list(strata[name])
            rng.shuffle(bucket)
            for c in bucket:
                cid = f"{c.get('ticker')}:{c.get('cik')}:{c.get('fiscal_period')}:{c.get('metric_id')}:{c.get('cell_id')}"
                if cid not in used_ids and sum(len(v) for v in allocated_by_stratum.values()) < target:
                    used_ids.add(cid)
                    allocated_by_stratum[name].append(c)

    stratum_probabilities: dict[str, dict[str, Any]] = {}
    for name, pop_list in strata.items():
        n_pop = len(pop_list)
        n_samp = len(allocated_by_stratum[name])
        prob = (n_samp / n_pop) if n_pop > 0 else 0.0
        weight = (n_pop / n_samp) if n_samp > 0 else 0.0
        stratum_probabilities[name] = {
            "population_count": n_pop,
            "sample_count": n_samp,
            "selection_probability": round(prob, 6),
            "sampling_weight": round(weight, 6),
        }
        for c in allocated_by_stratum[name]:
            sampled.append({
                "stratum": name,
                "selection_probability": round(prob, 6),
                "sampling_weight": round(weight, 6),
                **c,
            })

    if audit_sample_path is not None:
        audit_sample_path.parent.mkdir(parents=True, exist_ok=True)
        audit_payload = {
            "schema": "filingscope-m10-stratified-audit-sample-v1",
            "seed": seed,
            "reference_label": reference_label,
            "population_total": len(all_cells),
            "sample_size": len(sampled),
            "strata": stratum_probabilities,
            "sampled_cells": sampled,
        }
        audit_sample_path.write_bytes(canonical_json_bytes(audit_payload))

    return {
        "schema": "filingscope-m10-coverage-report-v2",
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
        "stratified_counts": {k: len(allocated_by_stratum[k]) for k in strata},
        "stratum_selection_probabilities": stratum_probabilities,
        "stratified_audit_sample": sampled,
        "audit_sample_path": str(audit_sample_path) if audit_sample_path is not None else None,
    }


def _percentile_or_none(values: list[float], pct: float) -> float | None:
    """Return percentile or None when there are zero successful measurements (NEVER 0.0!)."""
    if not values:
        return None
    ordered = sorted(values)
    idx = min(len(ordered) - 1, max(0, int(round((pct / 100.0) * (len(ordered) - 1)))))
    return round(ordered[idx], 2)


def _latency_summary(values: list[float], scheduled: int, failures: int, dropped: int = 0) -> dict[str, Any]:
    return {
        "available": len(values) > 0,
        "scheduled": scheduled,
        "completed": len(values),
        "failures": failures,
        "dropped": dropped,
        "p50": _percentile_or_none(values, 50),
        "p95": _percentile_or_none(values, 95),
        "p99": _percentile_or_none(values, 99),
    }


def run_simulated_freshness_and_recovery_suite(
    *,
    work_dir: Path,
    approved_brief_setup: Callable[[Path, Path], dict[str, Any]],
    duplicate_deliveries: int = 100,
) -> dict[str, Any]:
    """Run M10 freshness/recovery chaos suite (explicitly labeled `simulated_arrival`)."""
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
    total_evidence_requests: int | None = None,
    total_brief_requests: int = 5,
    max_error_rate: float = 0.01,
    min_completion_rate: float = 0.99,
    warm_grid_p95_budget_ms: float = 2000.0,
) -> dict[str, Any]:
    """M11.4: Concurrent load harness that marks 0-completion latencies unavailable and fails gates on errors/drops."""
    ev_scheduled = total_grid_requests if total_evidence_requests is None else total_evidence_requests
    grid_latencies: list[float] = []
    evidence_latencies: list[float] = []
    brief_latencies: list[float] = []
    grid_failures = 0
    ev_failures = 0
    brief_failures = 0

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

    with ThreadPoolExecutor(max_workers=max(1, concurrency)) as pool:
        for fn, count, target, bucket in (
            (_run_grid, total_grid_requests, grid_latencies, "grid"),
            (_run_ev, ev_scheduled, evidence_latencies, "ev"),
            (_run_brief, total_brief_requests, brief_latencies, "brief"),
        ):
            futs = [pool.submit(fn, i) for i in range(count)]
            for fut in futs:
                try:
                    target.append(fut.result())
                except Exception:
                    if bucket == "grid":
                        grid_failures += 1
                    elif bucket == "ev":
                        ev_failures += 1
                    else:
                        brief_failures += 1

    scheduled_total = total_grid_requests + ev_scheduled + total_brief_requests
    completed_total = len(grid_latencies) + len(evidence_latencies) + len(brief_latencies)
    failures_total = grid_failures + ev_failures + brief_failures
    dropped_total = max(0, scheduled_total - completed_total - failures_total)

    completion_rate = (completed_total / scheduled_total) if scheduled_total > 0 else 0.0
    error_rate = (failures_total / scheduled_total) if scheduled_total > 0 else 1.0

    grid_summary = _latency_summary(grid_latencies, total_grid_requests, grid_failures)
    ev_summary = _latency_summary(evidence_latencies, ev_scheduled, ev_failures)
    brief_summary = _latency_summary(brief_latencies, total_brief_requests, brief_failures)

    grid_p95 = grid_summary["p95"]
    # Fail closed: 0 successful measurements OR p95 >= budget -> False!
    warm_grid_under_2s_p95 = bool(
        grid_summary["available"]
        and grid_p95 is not None
        and grid_p95 <= warm_grid_p95_budget_ms
        and grid_failures == 0
    )
    gate_passed = bool(
        scheduled_total > 0
        and completed_total > 0
        and completion_rate >= min_completion_rate
        and error_rate < max_error_rate
        and dropped_total == 0
        and (total_grid_requests == 0 or warm_grid_under_2s_p95)
    )

    return {
        "schema": "filingscope-m10-load-report-v2",
        "concurrency": concurrency,
        "scheduled_requests": scheduled_total,
        "completed_requests": completed_total,
        "failures": failures_total,
        "dropped_requests": dropped_total,
        "completion_rate": round(completion_rate, 4),
        "error_rate": round(error_rate, 4),
        "warm_grid_ms": grid_summary,
        "evidence_open_ms": ev_summary,
        "brief_generation_ms": brief_summary,
        "provider_spend_usd": 0.0,
        "cost_per_100_briefs_usd": 0.0,
        "warm_grid_under_2s_p95": warm_grid_under_2s_p95,
        "gate_passed": gate_passed,
    }
