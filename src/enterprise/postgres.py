"""PostgreSQL persistence for the self-hosted workspace and its worker."""

from __future__ import annotations

import hashlib
import secrets
import uuid
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Callable

from psycopg import Connection, connect
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb

from src.enterprise.auth_rbac import EnterprisePrincipal, VALID_ROLES
from src.ingestion.sec_client import assert_issuer_not_reserved
from src.retrieval.canonical_json import canonical_json_bytes
from src.runtime.weekly_brief import WeeklyBriefStore


SCHEMA_DIR = Path(__file__).resolve().parents[2] / "deploy" / "postgres"


def content_key(value: Any) -> str:
    return hashlib.sha256(canonical_json_bytes(value)).hexdigest()


def _session_key(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


class Conflict(ValueError):
    """The request targets a stale revision or reuses an idempotency key."""


class LostLease(RuntimeError):
    """A stale worker attempted to publish a job result."""


class _BriefEditor(WeeklyBriefStore):
    """Reuse local draft, edit, and approval rules within a database transaction."""

    def __init__(self, brief: dict[str, Any] | None = None):
        super().__init__(Path("."))
        self.data = {"briefs": {brief["brief_id"]: brief} if brief else {}}

    def _load(self) -> dict[str, Any]:
        return self.data

    def _save(self, store: dict[str, Any]) -> None:
        self.data = store


class PilotStore:
    def __init__(self, dsn: str):
        self.dsn = dsn

    def connection(self, *, autocommit: bool = False) -> Connection:
        return connect(self.dsn, autocommit=autocommit, connect_timeout=5, row_factory=dict_row)

    def migrate(self, workspace: str) -> None:
        with self.connection() as db:
            db.execute("SELECT pg_advisory_xact_lock(825487, 1)")
            db.execute("CREATE TABLE IF NOT EXISTS pilot_migrations (version TEXT PRIMARY KEY)")
            applied = {r["version"] for r in db.execute("SELECT version FROM pilot_migrations")}
            for path in sorted(SCHEMA_DIR.glob("[0-9]*.sql")):
                if path.name not in applied:
                    db.execute(path.read_text(encoding="utf-8"))
                    db.execute("INSERT INTO pilot_migrations VALUES (%s)", (path.name,))
            db.execute(
                "INSERT INTO workspaces(workspace_id, name) VALUES (%s, %s) ON CONFLICT DO NOTHING",
                (workspace, workspace),
            )

    def grant_membership(self, workspace: str, issuer: str, subject: str, role: str) -> None:
        if role not in VALID_ROLES or not subject:
            raise ValueError("A valid OIDC subject and workspace role are required.")
        with self.connection() as db:
            db.execute(
                """INSERT INTO workspace_members VALUES (%s, %s, %s, %s)
                   ON CONFLICT (workspace_id, issuer, subject) DO UPDATE SET role = EXCLUDED.role""",
                (workspace, issuer, subject, role),
            )

    def open_session(self, workspace: str, issuer: str, subject: str, email: str, expires_at: datetime) -> str:
        token = secrets.token_urlsafe(32)
        with self.connection() as db:
            db.execute("DELETE FROM pilot_sessions WHERE expires_at <= clock_timestamp()")
            row = db.execute(
                """INSERT INTO pilot_sessions
                   SELECT %s, workspace_id, issuer, subject, %s, %s FROM workspace_members
                   WHERE workspace_id = %s AND issuer = %s AND subject = %s RETURNING token_hash""",
                (_session_key(token), email, expires_at, workspace, issuer, subject),
            ).fetchone()
            if row is None:
                raise PermissionError("The account has no workspace membership.")
        return token

    def principal(self, token: str) -> EnterprisePrincipal | None:
        with self.connection() as db:
            row = db.execute(
                """SELECT s.subject, s.email, s.workspace_id, m.role, s.issuer
                   FROM pilot_sessions s JOIN workspace_members m USING (workspace_id, issuer, subject)
                   WHERE s.token_hash = %s AND s.expires_at > clock_timestamp()""",
                (_session_key(token),),
            ).fetchone()
        return EnterprisePrincipal(**row) if row else None

    def close_session(self, token: str) -> None:
        with self.connection() as db:
            db.execute("DELETE FROM pilot_sessions WHERE token_hash = %s", (_session_key(token),))

    @staticmethod
    def audit(db: Connection, workspace: str, actor: str, role: str, action: str, target: str) -> None:
        db.execute(
            """INSERT INTO audit_log(workspace_id, actor_email, actor_role, action, target_id)
               VALUES (%s, %s, %s, %s, %s)""",
            (workspace, actor, role, action, target),
        )

    def enqueue(self, workspace: str, kind: str, payload: dict[str, Any], key: str) -> dict[str, Any]:
        digest = content_key({"kind": kind, "payload": payload})
        with self.connection() as db:
            db.execute(
                """INSERT INTO jobs (job_id, workspace_id, job_type, idempotency_key, payload_json,
                                     request_sha256, status)
                   VALUES (%s, %s, %s, %s, %s, %s, 'QUEUED')
                   ON CONFLICT (workspace_id, idempotency_key) DO NOTHING""",
                (uuid.uuid4().hex, workspace, kind, key, Jsonb(payload), digest),
            )
            row = db.execute(
                "SELECT * FROM jobs WHERE workspace_id = %s AND idempotency_key = %s", (workspace, key),
            ).fetchone()
            if row["request_sha256"] != digest:
                raise Conflict("This idempotency key belongs to a different request.")
        return row

    def job(self, workspace: str, job_id: str) -> dict[str, Any] | None:
        with self.connection() as db:
            return db.execute(
                """SELECT job_id, job_type, status, attempts, result_json, error_text, trace_json
                   FROM jobs WHERE workspace_id = %s AND job_id = %s""",
                (workspace, job_id),
            ).fetchone()

    def claim(self, workspace: str, worker: str, *, lease_seconds: int = 90) -> dict[str, Any] | None:
        with self.connection() as db:
            db.execute(
                """UPDATE jobs SET status = CASE WHEN attempts >= max_attempts THEN 'FAILED' ELSE 'QUEUED' END,
                       error_text = 'Worker lease expired', worker_id = NULL, lease_token = NULL,
                       lease_expires_at = NULL, updated_at = clock_timestamp()
                   WHERE workspace_id = %s AND status = 'RUNNING' AND lease_expires_at <= clock_timestamp()""",
                (workspace,),
            )
            return db.execute(
                """WITH next_job AS (
                     SELECT job_id FROM jobs WHERE workspace_id = %s AND status = 'QUEUED'
                       AND available_at <= clock_timestamp()
                     ORDER BY available_at, created_at, job_id FOR UPDATE SKIP LOCKED LIMIT 1
                   )
                   UPDATE jobs j SET status = 'RUNNING', worker_id = %s, attempts = j.attempts + 1,
                     lease_token = %s, lease_expires_at = clock_timestamp() + %s * interval '1 second',
                     updated_at = clock_timestamp()
                   FROM next_job WHERE j.job_id = next_job.job_id RETURNING j.*""",
                (workspace, worker, secrets.token_hex(16), lease_seconds),
            ).fetchone()

    def renew(self, job: dict[str, Any], *, lease_seconds: int = 90) -> bool:
        with self.connection() as db:
            cursor = db.execute(
                """UPDATE jobs SET lease_expires_at = clock_timestamp() + %s * interval '1 second'
                   WHERE job_id = %s AND lease_token = %s AND status = 'RUNNING'
                     AND lease_expires_at > clock_timestamp()""",
                (lease_seconds, job["job_id"], job["lease_token"]),
            )
            return cursor.rowcount == 1

    def finish(
        self, job: dict[str, Any], result: dict[str, Any], trace: dict[str, Any],
        effect: Callable[[Connection], None] | None = None,
    ) -> None:
        with self.connection() as db:
            cursor = db.execute(
                """UPDATE jobs SET status = 'COMPLETED', result_json = %s, trace_json = %s,
                       error_text = NULL, lease_token = NULL, lease_expires_at = NULL,
                       updated_at = clock_timestamp()
                   WHERE job_id = %s AND lease_token = %s AND status = 'RUNNING'
                     AND lease_expires_at > clock_timestamp()""",
                (Jsonb(result), Jsonb(trace), job["job_id"], job["lease_token"]),
            )
            if cursor.rowcount != 1:
                raise LostLease(job["job_id"])
            if effect is not None:
                effect(db)

    def fail(self, job: dict[str, Any], reason: str, *, retry: bool) -> bool:
        wait_seconds = 2 ** min(job["attempts"], 6)
        with self.connection() as db:
            cursor = db.execute(
                """UPDATE jobs SET status = CASE WHEN %s AND attempts < max_attempts
                       THEN 'QUEUED' ELSE 'FAILED' END,
                       available_at = clock_timestamp() + %s * interval '1 second',
                       error_text = %s, lease_token = NULL, lease_expires_at = NULL, worker_id = NULL,
                       updated_at = clock_timestamp()
                   WHERE job_id = %s AND lease_token = %s AND status = 'RUNNING'
                     AND lease_expires_at > clock_timestamp()""",
                (retry, wait_seconds, reason, job["job_id"], job["lease_token"]),
            )
            return cursor.rowcount == 1

    def watchlists(self, workspace: str) -> list[dict[str, Any]]:
        with self.connection() as db:
            return [r["payload_json"] for r in db.execute(
                "SELECT payload_json FROM watchlists WHERE workspace_id = %s ORDER BY name, watchlist_id",
                (workspace,),
            )]

    def watchlist(self, workspace: str, watchlist_id: str) -> dict[str, Any]:
        with self.connection() as db:
            row = db.execute(
                "SELECT payload_json FROM watchlists WHERE workspace_id = %s AND watchlist_id = %s",
                (workspace, watchlist_id),
            ).fetchone()
        if row is None:
            raise KeyError("Watchlist not found.")
        return row["payload_json"]

    @staticmethod
    def save_watchlist(db: Connection, workspace: str, row: dict[str, Any]) -> None:
        for cik in row["ciks"]:
            assert_issuer_not_reserved(cik=cik)
        db.execute(
            """INSERT INTO watchlists(watchlist_id, workspace_id, name, ciks, payload_json)
               VALUES (%s, %s, %s, %s, %s) ON CONFLICT (watchlist_id) DO UPDATE SET
               name = EXCLUDED.name, ciks = EXCLUDED.ciks, payload_json = EXCLUDED.payload_json,
               updated_at = clock_timestamp() WHERE watchlists.workspace_id = EXCLUDED.workspace_id""",
            (row["watchlist_id"], workspace, row["name"], Jsonb(row["ciks"]), Jsonb(row)),
        )

    def monitor_state(self, workspace: str, ciks: list[str]) -> dict[str, Any]:
        with self.connection() as db:
            events = db.execute(
                "SELECT accession, payload_json FROM filing_events WHERE cik = ANY(%s)", (ciks,),
            )
            cursors = db.execute(
                "SELECT cik, polled_at FROM pilot_poll_cursors WHERE workspace_id = %s", (workspace,),
            )
            return {
                "events": {r["accession"]: r["payload_json"] for r in events},
                "last_polled_by_cik": {r["cik"]: r["polled_at"].isoformat() for r in cursors},
            }

    @staticmethod
    def save_poll(db: Connection, workspace: str, state: dict[str, Any], new_accessions: set[str]) -> None:
        for cik, polled_at in state["last_polled_by_cik"].items():
            db.execute(
                """INSERT INTO pilot_poll_cursors VALUES (%s, %s, %s)
                   ON CONFLICT (workspace_id, cik) DO UPDATE SET polled_at = GREATEST(
                     pilot_poll_cursors.polled_at, EXCLUDED.polled_at
                   )""",
                (workspace, cik, polled_at),
            )
        for event in state["events"].values():
            assert_issuer_not_reserved(cik=event["cik"])
            public = {k: v for k, v in event.items() if k != "watchlist_ids"}
            db.execute(
                """INSERT INTO filing_events
                   (accession,cik,ticker,form,items,filing_date,report_date,reporting_period_key,event_role,
                    superseded_by_accession,official_url,content_sha256,acceptance_time,first_observed_at,
                    ingestion_completed_at,published_at,payload_json)
                   VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)
                   ON CONFLICT (accession) DO UPDATE SET
                     reporting_period_key=EXCLUDED.reporting_period_key,
                     superseded_by_accession=EXCLUDED.superseded_by_accession,
                     content_sha256=EXCLUDED.content_sha256,
                     acceptance_time=EXCLUDED.acceptance_time,
                     ingestion_completed_at=EXCLUDED.ingestion_completed_at,
                     published_at=EXCLUDED.published_at,
                     payload_json=EXCLUDED.payload_json""",
                (event["accession"], event["cik"], event["ticker"], event["form"], Jsonb(event["items"]),
                 event["filing_date"], event["report_date"] or event["filing_date"],
                 event.get("reporting_period_key") or f"{event['cik']}:accession:{event['accession']}",
                 event["event_role"], event.get("superseded_by_accession"),
                 event["official_url"], event["content_sha256"], event["acceptance_time"],
                 event["first_observed_at"], event["ingestion_completed_at"], event["published_at"], Jsonb(public)),
            )
            if event["accession"] in new_accessions and event["event_role"] in {
                "earnings_release_8k", "authoritative_periodic_filing",
            }:
                PilotStore._notification(db, workspace, "new_earnings_filing", event["accession"], public)

    @staticmethod
    def _notification(
        db: Connection, workspace: str, kind: str, identity: str, details: dict[str, Any],
    ) -> None:
        alert_id = "alert-" + content_key([workspace, kind, identity])[:24]
        reason = (
            "Brief revision approved" if kind == "brief_approved" else f"New {details['form']} available"
        )
        payload = {
            **details, "alert_id": alert_id, "trigger_type": kind, "reason": reason,
            "source_accession": details.get("accession"),
        }
        db.execute(
            """INSERT INTO alerts (alert_id,workspace_id,trigger_type,cik,source_accession,content_sha256,
                                    reason,payload_json)
               VALUES (%s,%s,%s,%s,%s,%s,%s,%s) ON CONFLICT (alert_id) DO NOTHING""",
            (alert_id, workspace, kind, details.get("cik"), details.get("accession"),
             details.get("content_sha256"), reason, Jsonb(payload)),
        )

    def alerts(self, workspace: str) -> list[dict[str, Any]]:
        with self.connection() as db:
            return [r["payload_json"] for r in db.execute(
                """SELECT payload_json FROM alerts WHERE workspace_id = %s AND visible
                   ORDER BY created_at DESC, alert_id LIMIT 100""",
                (workspace,),
            )]

    def grid_version(self, ciks: list[str], cutoff: str) -> str:
        with self.connection() as db:
            rows = db.execute(
                """SELECT accession, content_sha256 FROM filing_events
                   WHERE cik = ANY(%s) AND filing_date <= %s ORDER BY accession""",
                (ciks, cutoff),
            ).fetchall()
        return content_key(rows)

    def grid(self, workspace: str, request_key: str, version: str) -> dict[str, Any] | None:
        with self.connection() as db:
            row = db.execute(
                """SELECT result FROM pilot_grid_snapshots WHERE workspace_id = %s
                   AND request_key = %s AND source_version = %s""",
                (workspace, request_key, version),
            ).fetchone()
        return row["result"] if row else None

    @staticmethod
    def save_grid(db: Connection, workspace: str, key: str, version: str, result: dict[str, Any]) -> None:
        db.execute(
            """INSERT INTO pilot_grid_snapshots VALUES (%s,%s,%s,%s)
               ON CONFLICT (workspace_id,request_key,source_version) DO NOTHING""",
            (workspace, key, version, Jsonb(result)),
        )

    @staticmethod
    def prepare_brief(**kwargs: Any) -> dict[str, Any]:
        return _BriefEditor().create_draft(**kwargs)

    @staticmethod
    def _save_revision(db: Connection, brief_id: str, rev: dict[str, Any]) -> None:
        db.execute(
            """INSERT INTO brief_revisions (revision_id,brief_id,revision_number,status,edited_by,edited_at,
                        sentences_json,recheck_json,evidence_fingerprint,approved_by,approved_at)
               VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)
               ON CONFLICT (revision_id) DO UPDATE SET
                   status=EXCLUDED.status, approved_by=EXCLUDED.approved_by, approved_at=EXCLUDED.approved_at""",
            (rev["revision_id"], brief_id, rev["revision_number"], rev["status"], rev["edited_by"],
             rev["edited_at"], Jsonb(rev["sentences"]), Jsonb(rev["recheck"]), rev["evidence_fingerprint"],
             rev["approved_by"], rev["approved_at"]),
        )

    @staticmethod
    def save_brief(db: Connection, brief: dict[str, Any]) -> None:
        bid = brief["brief_id"]
        payload = {k: v for k, v in brief.items() if k != "revisions"}
        db.execute(
            """INSERT INTO briefs (brief_id,workspace_id,title,knowledge_as_of,pinned_grid_fingerprint,
                                    payload_json,created_at,updated_at)
               VALUES (%s,%s,%s,%s,%s,%s,%s,%s)""",
            (bid, brief["workspace_id"], brief["title"], brief["knowledge_as_of"], brief["pinned_grid_fingerprint"],
             Jsonb(payload), brief["created_at"], brief["updated_at"]),
        )
        PilotStore._save_revision(db, bid, brief["revisions"][0])

    @staticmethod
    def _load_brief(db: Connection, workspace: str, brief_id: str, *, for_update: bool = False) -> dict[str, Any]:
        lock = " FOR UPDATE" if for_update else ""
        row = db.execute(
            "SELECT payload_json, approved_revision_id FROM briefs WHERE workspace_id=%s AND brief_id=%s" + lock,
            (workspace, brief_id),
        ).fetchone()
        if row is None:
            raise KeyError("Brief not found.")
        revisions = []
        for r in db.execute(
            """SELECT revision_id, revision_number, status, edited_by, edited_at, sentences_json AS sentences,
                      recheck_json AS recheck, evidence_fingerprint, approved_by, approved_at
               FROM brief_revisions WHERE brief_id=%s ORDER BY revision_number""", (brief_id,),
        ):
            for key in ("edited_at", "approved_at"):
                if r[key] is not None:
                    r[key] = r[key].isoformat()
            revisions.append(r)
        return {**row["payload_json"], "approved_revision_id": row["approved_revision_id"], "revisions": revisions}

    def brief_ids(self, workspace: str, *, approved_only: bool) -> list[dict[str, Any]]:
        with self.connection() as db:
            return db.execute(
                """SELECT brief_id, title, approved_revision_id FROM briefs WHERE workspace_id=%s
                   AND (NOT %s OR approved_revision_id IS NOT NULL) ORDER BY created_at DESC LIMIT 100""",
                (workspace, approved_only),
            ).fetchall()

    def brief(self, workspace: str, brief_id: str, *, viewer_only: bool) -> dict[str, Any]:
        with self.connection() as db:
            brief = self._load_brief(db, workspace, brief_id)
        return _BriefEditor(brief).get_brief(brief_id, viewer_only=viewer_only)

    def edit_brief(
        self, principal: EnterprisePrincipal, brief_id: str, base_revision: str, sentences: list[dict[str, Any]],
    ) -> dict[str, Any]:
        workspace = principal.workspace_id
        with self.connection() as db:
            brief = self._load_brief(db, workspace, brief_id, for_update=True)
            if brief["revisions"][-1]["revision_id"] != base_revision:
                raise Conflict("This draft has changed. Reload it before editing.")
            editor = _BriefEditor(brief)
            rev = editor.edit_draft(brief_id, sentences=sentences, editor=principal.email)
            self._save_revision(db, brief_id, rev)
            db.execute("UPDATE briefs SET updated_at=clock_timestamp() WHERE brief_id=%s", (brief_id,))
            self.audit(db, workspace, principal.email, principal.role, "brief.edit", rev["revision_id"])
        return rev

    def approve_brief(
        self, principal: EnterprisePrincipal, brief_id: str, revision_id: str, evidence_fingerprint: str,
    ) -> dict[str, Any]:
        workspace = principal.workspace_id
        with self.connection() as db:
            brief = self._load_brief(db, workspace, brief_id, for_update=True)
            rev = next((r for r in brief["revisions"] if r["revision_id"] == revision_id), None)
            if rev is None or rev["evidence_fingerprint"] != evidence_fingerprint:
                raise Conflict("The selected revision or evidence fingerprint has changed.")
            if brief["approved_revision_id"] == revision_id:
                return rev
            if brief["revisions"][-1]["revision_id"] != revision_id:
                raise Conflict("The selected revision is superseded. Review the current draft.")
            editor = _BriefEditor(brief)
            rev = editor.approve_revision(brief_id, revision_id, reviewer=principal.email)
            self._save_revision(db, brief_id, rev)
            db.execute(
                "UPDATE briefs SET approved_revision_id=%s, updated_at=clock_timestamp() WHERE brief_id=%s",
                (revision_id, brief_id),
            )
            self._notification(db, workspace, "brief_approved", revision_id, {
                "brief_id": brief_id, "revision_id": revision_id, "title": brief["title"],
                "published_at": datetime.now(UTC).isoformat(),
            })
            self.audit(db, workspace, principal.email, principal.role, "brief.approve", revision_id)
        return rev
