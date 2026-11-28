"""Freeze a live SEC observation window and report persisted pilot timings."""

from __future__ import annotations

import argparse
import json
import os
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
    result = report(PilotStore(dsn), plan, now)
    result["window_sha256"] = sha256_file(args.window)
    SourceCache._atomic_write(args.output, canonical_json_bytes(result))
    print(sha256_file(args.output))


if __name__ == "__main__":
    main()
