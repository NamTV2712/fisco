"""Provision a synthetic workspace and run the M14 HTTP measurement locally."""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import platform
import secrets
import socket
from datetime import UTC, datetime, timedelta
from pathlib import Path
from threading import Event, Thread
from time import monotonic, sleep

import uvicorn

from configs.settings import settings
from scripts.run_m14_http_load import _run
from src.enterprise.auth_rbac import EnterprisePrincipal
from src.enterprise.pilot_api import PilotConfig, create_app
from src.enterprise.pilot_worker import PilotWorker
from src.enterprise.postgres import PilotStore
from src.ingestion.sec_client import SECEdgarClient
from src.ingestion.sec_corpus import SourceCache
from src.retrieval.canonical_json import canonical_json_bytes, sha256_file
from src.runtime.live_sec import LiveSecService


_CUTOFF = "2026-03-31"
_ISSUER = "http://127.0.0.1:19080"


def setup(store: PilotStore, worker: PilotWorker) -> tuple[dict, dict, str]:
    workspace = worker.workspace

    def completed(kind: str, payload: dict) -> dict:
        queued = store.enqueue(workspace, kind, payload, secrets.token_hex(12))
        while True:
            worker.run_one()
            result = store.job(workspace, queued["job_id"])
            if result["status"] == "COMPLETED":
                return result["result_json"]
            if result["status"] == "FAILED":
                raise RuntimeError(f"Could not prepare {kind}: {result['error_text']}")
            sleep(0.2)

    actor = {"actor": "fixture@example.test", "role": "analyst"}
    watchlist = completed("watchlist", {
        **actor, "name": "M14 five peers", "issuers": ["PEP", "KO", "KDP", "STZ", "MNST"],
    })
    scope = {"watchlist": watchlist, "cutoff": _CUTOFF}
    grid = completed("grid", scope)
    if len(grid["cells"]) != 320:
        raise RuntimeError("The warm-grid fixture must return 320 cells.")
    brief = completed("brief", {**actor, **scope, "title": "Approved load baseline"})
    active = store.brief(workspace, brief["brief_id"], viewer_only=False)["active_revision"]
    store.approve_brief(
        EnterprisePrincipal("review", "review@example.test", workspace, "reviewer", _ISSUER),
        brief["brief_id"], active["revision_id"], active["evidence_fingerprint"],
    )
    source_id = next(s["id"] for s in grid["sources"] if s.get("content_sha256"))
    return watchlist, brief, source_id


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--cache", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--seconds", type=int, default=1800)
    parser.add_argument("--interval", type=int, default=15)
    parser.add_argument("--offline", action="store_true")
    args = parser.parse_args()
    test_url = os.environ.get("FILINGSCOPE_TEST_DATABASE_URL")
    if not test_url:
        parser.error("Set FILINGSCOPE_TEST_DATABASE_URL to the disposable local PostgreSQL instance.")
    if not args.offline and "@" not in settings.sec_user_agent:
        parser.error("Set SEC_USER_AGENT for warmup acquisition.")
    workspace = "m14load-" + secrets.token_hex(8)
    store = PilotStore(test_url)
    store.migrate(workspace)
    edgar = None if args.offline else SECEdgarClient(settings.sec_user_agent)
    warmup = PilotWorker(store, LiveSecService(root=args.cache, client=edgar), workspace)
    watchlist, brief, source_id = setup(store, warmup)
    expiry = datetime.now(UTC) + timedelta(seconds=max(args.seconds + 600, 3600))
    sessions = []
    for idx in range(20):
        identity = f"load-{idx}"
        store.grant_membership(workspace, _ISSUER, identity, "analyst")
        sessions.append(store.open_session(workspace, _ISSUER, identity, f"{identity}@example.test", expiry))
    worker = PilotWorker(store, LiveSecService(root=args.cache, client=None), workspace)
    stop = Event()

    def work() -> None:
        while not stop.is_set():
            if not worker.run_one():
                stop.wait(.1)

    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as listener:
        listener.bind(("127.0.0.1", 0))
        listener.listen()
        origin = f"http://127.0.0.1:{listener.getsockname()[1]}"
        config = PilotConfig(workspace, origin, _ISSUER, "fixture", "fixture", secrets.token_hex(24), args.cache)
        server = uvicorn.Server(uvicorn.Config(create_app(config, store), log_level="warning", access_log=False))
        serve = Thread(target=server.run, kwargs={"sockets": [listener]}, daemon=True)
        run = Thread(target=work, daemon=True)
        serve.start()
        run.start()
        try:
            deadline = monotonic() + 10
            while not server.started and monotonic() < deadline:
                sleep(.05)
            if not server.started:
                raise RuntimeError("The localhost pilot server did not start.")
            scope = argparse.Namespace(
                origin=origin, workspace=workspace, watchlist=watchlist["watchlist_id"],
                brief=brief["brief_id"], source_id=source_id, cutoff=_CUTOFF, seconds=args.seconds,
                interval=args.interval, host_description=f"{platform.platform()}, {os.cpu_count()} logical CPUs, PostgreSQL",
            )
            print(f"Starting {args.seconds}s authenticated HTTP test in {workspace}", flush=True)
            report = asyncio.run(_run(scope, {"sessions": sessions}))
        finally:
            stop.set()
            server.should_exit = True
            run.join(timeout=10)
            serve.join(timeout=10)
    report["workspace_fixture"] = "synthetic test identities, real sessions and SEC evidence"
    report["warmup_sec_requests"] = edgar.request_count if edgar else 0
    report["provider_cost_usd"] = 0.0  # This rehearsal constructs no model provider.
    report["implementation_files"] = {
        name: sha256_file(Path(name)) for name in (
            "src/enterprise/pilot_api.py", "src/enterprise/pilot_worker.py", "src/enterprise/postgres.py",
            "scripts/run_m14_http_load.py",
        )
    }
    SourceCache._atomic_write(args.output, canonical_json_bytes(report))
    print(json.dumps({k: report[k] for k in ("scheduled", "completed", "failed", "dropped", "engineering_gate")}))
    if not report["engineering_gate"]:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
