"""Operate the PostgreSQL-backed FilingScope pilot."""

from __future__ import annotations

import argparse
import json
import logging
import os
from pathlib import Path

from src.enterprise.postgres import PilotStore


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    serve = commands.add_parser("serve")
    serve.add_argument("--host", default="127.0.0.1")
    serve.add_argument("--port", type=int, default=8765)
    commands.add_parser("worker")
    commands.add_parser("migrate")
    backup = commands.add_parser("backup")
    backup.add_argument("directory", type=Path)
    restore = commands.add_parser("restore")
    restore.add_argument("directory", type=Path)
    grant = commands.add_parser("grant")
    grant.add_argument("subject", help="Stable OIDC subject from the configured identity provider")
    grant.add_argument("role", choices=("viewer", "analyst", "reviewer", "administrator"))
    results = parser.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s %(message)s")
    # libpq also accepts PGHOST, PGDATABASE, PGUSER and PGPASSWORD for Compose.
    dsn = os.environ.get("DATABASE_URL", "")
    if not dsn and not os.environ.get("PGHOST"):
        parser.error("Set DATABASE_URL or the PostgreSQL connection environment.")
    store = PilotStore(dsn)
    workspace = os.environ.get("FILINGSCOPE_WORKSPACE", "pilot")
    cache = Path(os.environ.get("FILINGSCOPE_LIVE_SEC_DIR", ".local/filingscope/pilot-sec"))
    if results.command in {"backup", "restore"}:
        from src.enterprise.pilot_backup import create_backup, restore_backup

        operation = create_backup if results.command == "backup" else restore_backup
        print(json.dumps(operation(store, cache, results.directory)))
        return
    store.migrate(workspace)
    if results.command == "grant":
        store.grant_membership(workspace, os.environ["OIDC_ISSUER"], results.subject, results.role)
    elif results.command == "serve":
        import uvicorn

        from src.enterprise.pilot_api import PilotConfig, create_app

        config = PilotConfig(
            workspace=workspace, cache_root=cache, public_origin=os.environ["FILINGSCOPE_PUBLIC_ORIGIN"],
            oidc_issuer=os.environ["OIDC_ISSUER"], oidc_client_id=os.environ["OIDC_CLIENT_ID"],
            oidc_client_secret=os.environ["OIDC_CLIENT_SECRET"],
            session_secret=os.environ["FILINGSCOPE_SESSION_SECRET"],
        )
        uvicorn.run(create_app(config, store), host=results.host, port=results.port, access_log=False)
    elif results.command == "worker":
        from src.enterprise.pilot_worker import run_worker

        offline = os.environ.get("FILINGSCOPE_SEC_OFFLINE") == "1"
        user_agent = None if offline else os.environ.get("SEC_USER_AGENT", "")
        if user_agent is not None and "@" not in user_agent:
            parser.error("Set SEC_USER_AGENT with a real contact address, or use the replay cache in offline mode.")
        run_worker(store=store, workspace=workspace, cache_root=cache, user_agent=user_agent)


if __name__ == "__main__":
    main()
