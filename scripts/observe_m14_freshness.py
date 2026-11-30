"""Freeze a live SEC observation window and report persisted pilot timings."""

from __future__ import annotations

import argparse
import json
import os
import time
from datetime import UTC, datetime, timedelta
from pathlib import Path

from src.enterprise.postgres import PilotStore
from src.ingestion.company_facts import normalize_cik
from src.ingestion.sec_client import assert_issuer_not_reserved
from src.ingestion.sec_corpus import SourceCache
from src.retrieval.canonical_json import canonical_json_bytes, sha256_file


def utc(value: str) -> datetime:
    timestamp = datetime.fromisoformat(value)
    if timestamp.tzinfo is None:
        raise ValueError("Supply a timestamp including its time zone.")
    return timestamp.astimezone(UTC)


def report(store: PilotStore, plan: dict, now: datetime) -> dict:
    start, end = utc(plan["start"]), utc(plan["end"])
    scope = set(plan["ciks"])
    observed: dict[tuple[str, str], dict] = {}
    issuer_slots = set()
    with store.connection() as db:
        jobs = db.execute(
            """SELECT status, result_json, trace_json FROM jobs WHERE workspace_id=%s AND job_type='poll'
               AND idempotency_key LIKE 'scheduled-poll:%%' AND created_at >= %s AND created_at < %s""",
            (plan["workspace"], start, end),
        ).fetchall()
        alerts = {
            row["source_accession"]: row["created_at"] for row in db.execute(
                """SELECT source_accession, created_at FROM alerts WHERE workspace_id=%s
                   AND trigger_type='new_earnings_filing' AND cik=ANY(%s)""",
                (plan["workspace"], list(scope)),
            )
        }
    successful = 0
    for job in jobs:
        trace = job["trace_json"] or {}
        payload = job["result_json"] or {}
        if job["status"] != "COMPLETED" or trace.get("source_mode") != "live_sec" or not trace.get("sec_requests"):
            continue
        polled_at = utc(payload["polled_at"])
        if not start <= polled_at < end:
            continue
        successful += 1
        slot = int((polled_at - start).total_seconds()) // 900
        issuer_slots.update((cik, slot) for cik in scope.intersection(payload["checked_ciks"]))
        newly_observed = set(payload["newly_observed_accessions"])
        for group in payload["period_groups"]:
            if group["cik"] not in scope:
                continue
            for event in group["events"]:
                if event["accession"] in newly_observed:
                    observed[(group["cik"], event["accession"])] = event

    events = []
    for (cik, accession), event in sorted(observed.items()):
        observed_at = utc(event["first_observed_at"])
        accepted = utc(event["acceptance_time"]) if event.get("acceptance_time") else None
        if accepted and accepted < start:
            continue
        alert_at = alerts.get(accession)
        events.append({
            "cik": cik, "accession": accession, "accepted_at": accepted.isoformat() if accepted else None,
            "first_observed_at": observed_at.isoformat(), "alert_persisted_at": alert_at.isoformat() if alert_at else None,
            "acceptance_to_observed_seconds": (observed_at - accepted).total_seconds() if accepted else None,
            "observed_to_alert_seconds": (alert_at - observed_at).total_seconds() if alert_at else None,
        })
    requested = len(scope) * int((end - start).total_seconds() // 900)
    return {
        "schema": "filingscope-m14-live-freshness-v1", "window": plan, "reported_at": now.isoformat(),
        "window_elapsed": now >= end, "completed_live_polls": successful,
        "unsuccessful_or_unobserved_poll_jobs": len(jobs) - successful,
        "scheduled_issuer_slots": requested, "observed_issuer_slots": len(issuer_slots),
        "event_count": len(events), "events_with_available_acceptance": sum(e["accepted_at"] is not None for e in events),
        "events_with_alert": sum(e["alert_persisted_at"] is not None for e in events), "events": events,
    }


def poll_once(store: PilotStore, plan: dict, cache: Path, *, prime: bool) -> dict:
    """Use the regular PostgreSQL worker to record one scheduled slot."""
    from configs.settings import settings
    from src.enterprise.pilot_worker import POLL_SECONDS, PilotWorker, _EdgarWorkerClient
    from src.runtime.live_sec import LiveSecService

    now = datetime.now(UTC)
    start, end = utc(plan["start"]), utc(plan["end"])
    if end - start != timedelta(days=14) or start.timestamp() % POLL_SECONDS:
        raise ValueError("Expected a 14-day window aligned to a UTC polling slot.")
    if now >= end:
        return {"status": "WINDOW_ENDED"}
    if (now < start) != prime:
        return {"status": "WAITING_FOR_START" if now < start else "PRIME_AFTER_START"}
    ciks = sorted({normalize_cik(cik) for cik in plan["ciks"]})
    if not ciks:
        raise ValueError("The frozen window must specify at least one issuer.")
    for cik in ciks:
        assert_issuer_not_reserved(cik=cik)
    if "@" not in settings.sec_user_agent:
        raise ValueError("Set SEC_USER_AGENT with a real contact email.")

    workspace = plan["workspace"]
    store.migrate(workspace)
    with store.connection(autocommit=True) as owner:
        lock = owner.execute("SELECT pg_try_advisory_lock(825487, 2) AS owned").fetchone()
        if not lock or not lock["owned"]:
            raise RuntimeError("The pilot database already has an EDGAR acquisition worker.")
        client = _EdgarWorkerClient(settings.sec_user_agent, owner)
        worker = PilotWorker(store, LiveSecService(root=cache, client=client), workspace)

        def execute(kind: str, payload: dict, key: str) -> dict:
            ref = store.enqueue(workspace, kind, payload, key)
            deadline = time.monotonic() + 240
            while time.monotonic() < deadline:
                job = store.job(workspace, ref["job_id"])
                if job and job["status"] in {"COMPLETED", "FAILED"}:
                    return job
                if not worker.run_one():
                    time.sleep(0.5)
            raise TimeoutError("The slot did not finish within its retry window.")

        if prime and not store.watchlists(workspace):
            watchlist = execute("watchlist", {
                "name": "Frozen M14 observation", "issuers": ciks,
                "actor": "m14-observation", "role": "administrator",
            }, "m14-observation-watchlist")
            if watchlist["status"] != "COMPLETED":
                raise RuntimeError("Could not provision the frozen watchlist.")
        registered = sorted({cik for watchlist in store.watchlists(workspace) for cik in watchlist["ciks"]})
        if registered != ciks:
            raise ValueError("The live watchlist does not match the frozen issuer cohort.")

        slot = int(now.timestamp()) // POLL_SECONDS
        key = "m14-observation-prime" if prime else f"scheduled-poll:{slot}"
        job = execute("poll", {}, key)
        payload = job.get("result_json") or {}
        return {
            "status": job["status"], "mode": "preflight" if prime else "scheduled_slot",
            "slot": slot, "job_id": job["job_id"], "sec_requests": (job.get("trace_json") or {}).get("sec_requests"),
            "checked_ciks": payload.get("checked_ciks", []), "error": job.get("error_text"),
        }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    actions = parser.add_subparsers(dest="action", required=True)
    freeze = actions.add_parser("freeze")
    freeze.add_argument("--window", required=True, type=Path)
    freeze.add_argument("--workspace", required=True)
    freeze.add_argument("--start", required=True, type=utc)
    freeze.add_argument("--cik", required=True, action="append")
    inspect = actions.add_parser("report")
    inspect.add_argument("--window", required=True, type=Path)
    inspect.add_argument("--output", required=True, type=Path)
    observe = actions.add_parser("poll", help="Run one scheduled poll through the PostgreSQL pilot worker")
    observe.add_argument("--window", required=True, type=Path)
    observe.add_argument("--output", required=True, type=Path)
    observe.add_argument("--cache", required=True, type=Path)
    observe.add_argument("--prime", action="store_true", help="Initialize the watchlist and verify acquisition before the window")
    args = parser.parse_args()
    now = datetime.now(UTC)
    if args.action == "freeze":
        if args.window.exists() or args.start < now or args.start.timestamp() % 900:
            parser.error("Use a new file and a future start aligned to a UTC 15-minute boundary.")
        ciks = sorted({normalize_cik(cik) for cik in args.cik})
        for cik in ciks:
            assert_issuer_not_reserved(cik=cik)
        args.window.parent.mkdir(parents=True, exist_ok=True)
        args.window.write_bytes(canonical_json_bytes({
            "schema": "filingscope-m14-freshness-window-v1", "workspace": args.workspace, "ciks": ciks,
            "start": args.start.isoformat(), "end": (args.start + timedelta(days=14)).isoformat(),
        }))
        print(sha256_file(args.window))
        return
    dsn = os.environ.get("DATABASE_URL", "")
    if not dsn and not os.environ.get("PGHOST"):
        parser.error("Set DATABASE_URL or the PostgreSQL connection environment.")
    plan = json.loads(args.window.read_bytes())
    if plan.get("schema") != "filingscope-m14-freshness-window-v1":
        parser.error("Use a frozen freshness window.")
    store = PilotStore(dsn)
    slot_result = poll_once(store, plan, args.cache, prime=args.prime) if args.action == "poll" else None
    result = report(store, plan, datetime.now(UTC))
    if slot_result is not None:
        result["last_poll"] = slot_result
    result["window_sha256"] = sha256_file(args.window)
    SourceCache._atomic_write(args.output, canonical_json_bytes(result))
    print(sha256_file(args.output))
    if slot_result and slot_result["status"] in {"FAILED", "PRIME_AFTER_START"}:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
