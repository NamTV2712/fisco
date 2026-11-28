"""Schedule authenticated business actions against a running FilingScope pilot."""

from __future__ import annotations

import argparse
import asyncio
import json
import math
import platform
from collections import Counter, defaultdict
from datetime import UTC, datetime
from pathlib import Path
from time import perf_counter
from urllib.parse import quote, urlsplit
from uuid import uuid4

import httpx

from src.ingestion.sec_corpus import SourceCache
from src.retrieval.canonical_json import canonical_json_bytes


def _percentiles(samples: list[float]) -> dict[str, float | int | None]:
    values = sorted(samples)
    return {
        "n": len(values),
        **{
            f"p{p}": round(values[math.ceil(len(values) * p / 100) - 1], 2) if values else None
            for p in (50, 95, 99)
        },
    }


def _scenario(index: int) -> str:
    bucket = index % 20
    if bucket < 10:
        return "grid"
    if bucket < 15:
        return "open_evidence"
    if bucket < 19:
        return "approved_brief"
    return "new_brief"


async def _run(args: argparse.Namespace, private: dict) -> dict:
    origin = args.origin.rstrip("/")
    base = "/api/v1/workspaces/" + quote(args.workspace, safe="")
    watch = base + "/watchlists/" + quote(args.watchlist, safe="")
    brief = base + "/briefs/" + quote(args.brief, safe="")
    clients = [
        httpx.AsyncClient(
            base_url=origin, timeout=10, follow_redirects=False,
            cookies={"filingscope_session": item}, headers={"Origin": origin},
        )
        for item in private["sessions"]
    ]
    latency: dict[str, list[float]] = defaultdict(list)
    failures: Counter = Counter()
    completion: Counter = Counter()
    scheduled: Counter = Counter()
    dropped: Counter = Counter()
    traces = []
    actions = int(args.seconds / args.interval) * len(clients)
    started = datetime.now(UTC)

    async def perform(client: httpx.AsyncClient, operation: str, seq: int) -> None:
        start = perf_counter()
        try:
            if operation == "grid":
                response = await client.get(watch + "/grid", params={"knowledge_as_of": args.cutoff})
                response.raise_for_status()
                data = response.json()
                if data["status"] not in {"VERIFIED", "PARTIAL"} or len(data["cells"]) != 5 * 8 * 8:
                    raise ValueError("Unexpected warm grid payload")
            elif operation == "open_evidence":
                response = await client.get(brief + "/evidence/" + quote(args.source_id, safe=""))
                response.raise_for_status()
                if not response.json().get("sources"):
                    raise ValueError("The approved brief exposed no evidence")
            elif operation == "approved_brief":
                response = await client.get(brief, params={"revision": "approved"})
                response.raise_for_status()
                if response.json()["active_revision"]["status"] != "APPROVED":
                    raise ValueError("The endpoint returned an unapproved revision")
            else:
                response = await client.post(
                    watch + "/briefs",
                    headers={"Idempotency-Key": uuid4().hex},
                    json={"title": f"M14 load action {seq}", "knowledge_as_of": args.cutoff},
                )
                response.raise_for_status()
                job = response.json()["job_id"]
                deadline = perf_counter() + 90
                while perf_counter() < deadline:
                    response = await client.get(base + "/jobs/" + job)
                    response.raise_for_status()
                    current = response.json()
                    if current["status"] in {"COMPLETED", "FAILED"}:
                        break
                    await asyncio.sleep(0.5)
                else:
                    raise TimeoutError("Brief job did not complete")
                if current["status"] != "COMPLETED" or not current["result_json"].get("brief_id"):
                    raise ValueError("Brief generation failed")
                traces.append(current.get("trace_json") or {})
            completion[operation] += 1
            latency[operation].append((perf_counter() - start) * 1000)
        except (httpx.HTTPError, ValueError, TimeoutError, KeyError):
            failures[operation] += 1

    try:
        identity = await asyncio.gather(*(c.get("/api/v1/session") for c in clients))
        if any(
            not r.is_success or r.json().get("workspace") != args.workspace or r.json().get("role") != "analyst"
            for r in identity
        ):
            raise ValueError("Every load session must be an authenticated analyst in the test workspace.")
        if len({r.json()["email"] for r in identity}) != len(clients):
            raise ValueError("Use one distinct analyst identity per virtual user.")
        pending: dict[int, asyncio.Task] = {}
        schedule_started = perf_counter()
        for seq in range(actions):
            user = seq % len(clients)
            # Spread users through an interval. Rotate each user's action to avoid a fixed per-user operation.
            operation = _scenario(user + 7 * (seq // len(clients)))
            next_action = schedule_started + seq * args.interval / len(clients)
            await asyncio.sleep(max(0, next_action - perf_counter()))
            scheduled[operation] += 1
            if user in pending and not pending[user].done():
                dropped[operation] += 1
            else:
                pending[user] = asyncio.create_task(perform(clients[user], operation, seq))
        await asyncio.gather(*pending.values())
    finally:
        await asyncio.gather(*(c.aclose() for c in clients))

    done = sum(completion.values())
    failed = sum(failures.values())
    lost = sum(dropped.values())
    grid = _percentiles(latency["grid"])
    passed = (
        actions > 0 and done / actions >= 0.99 and failed / actions < 0.01
        and isinstance(grid["p95"], float) and grid["p95"] <= 2000 and all(scheduled[op] for op in (
            "grid", "open_evidence", "approved_brief", "new_brief",
        ))
    )
    return {
        "schema": "filingscope-m14-http-load-v1", "started_at": started.isoformat(),
        "finished_at": datetime.now(UTC).isoformat(), "host": args.host_description,
        "client_platform": platform.platform(), "cutoff": args.cutoff,
        "configured_duration_seconds": args.seconds, "interval_seconds": args.interval,
        "virtual_users": len(clients), "scheduled": actions, "completed": done, "failed": failed, "dropped": lost,
        "by_operation": {
            op: {"scheduled": scheduled[op], "completed": completion[op], "failed": failures[op],
                 "dropped": dropped[op], "latency_ms": _percentiles(latency[op])}
            for op in sorted(scheduled)
        },
        "queue_ms": _percentiles([float(t["queue_ms"]) for t in traces if "queue_ms" in t]),
        "worker_ms": _percentiles([float(t["worker_ms"]) for t in traces if "worker_ms" in t]),
        "sec_requests_in_completed_briefs": sum(t.get("sec_requests", 0) for t in traces),
        "provider_cost_usd": None,
        "engineering_gate": passed,
        "full_protocol": len(clients) == 20 and args.seconds == 1800 and args.interval == 15,
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("origin", "workspace", "watchlist", "brief", "source-id", "cutoff", "host-description"):
        parser.add_argument("--" + name, required=True)
    parser.add_argument("--session-file", type=Path, required=True, help="Private JSON containing a sessions array")
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--seconds", type=int, default=1800)
    parser.add_argument("--interval", type=int, default=15)
    args = parser.parse_args()
    address = urlsplit(args.origin)
    if address.scheme != "https" and not (address.scheme == "http" and address.hostname in {"localhost", "127.0.0.1"}):
        parser.error("Use a loopback HTTP origin or an HTTPS pilot origin.")
    if not args.seconds >= args.interval > 0:
        parser.error("Set positive scheduling parameters.")
    sessions = json.loads(args.session_file.read_bytes())
    if not isinstance(sessions.get("sessions"), list) or not 1 <= len(sessions["sessions"]) <= 20:
        parser.error("Supply between one and twenty private pilot sessions.")
    report = asyncio.run(_run(args, sessions))
    SourceCache._atomic_write(args.output, canonical_json_bytes(report))
    print(json.dumps({k: report[k] for k in ("scheduled", "completed", "failed", "dropped", "engineering_gate")}))
    if not report["engineering_gate"]:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
