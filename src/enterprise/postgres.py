"""PostgreSQL persistence for the self-hosted workspace and its worker."""

from __future__ import annotations

import hashlib
import secrets
import uuid
from contextlib import nullcontext
from datetime import UTC, datetime
from pathlib import Path
from typing import TYPE_CHECKING, Any, Callable

if TYPE_CHECKING:
    from psycopg import Connection
else:
    Connection = Any

try:
    from psycopg import connect
    from psycopg.rows import dict_row
    from psycopg.types.json import Jsonb
except ModuleNotFoundError:  # Optional `enterprise` extra not installed in base offline CI.
    connect = None  # type: ignore[assignment]
    dict_row = None  # type: ignore[assignment]
    Jsonb = None  # type: ignore[assignment]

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
        if connect is None:
            raise ModuleNotFoundError("psycopg is required for PilotStore; install with `uv sync --extra enterprise`.")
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
            inserted = db.execute(
                """INSERT INTO jobs (job_id, workspace_id, job_type, idempotency_key, payload_json,
                                     request_sha256, status)
                   VALUES (%s, %s, %s, %s, %s, %s, 'QUEUED')
                   ON CONFLICT (workspace_id, idempotency_key) DO NOTHING""",
                (uuid.uuid4().hex, workspace, kind, key, Jsonb(payload), digest),
            )
            # Validate new choices only. Replaying a completed selection must
            # still return its original job even after the ambiguity is gone.
            if inserted.rowcount and kind == "comparison_select_issuer":
                from src.runtime.comparison_service import selected_comparison_issuers

                previous = db.execute(
                    """SELECT issuer_statuses_json FROM comparison_revisions
                       WHERE workspace_id=%s AND comparison_id=%s ORDER BY revision_number DESC LIMIT 1""",
                    (workspace, payload["comparison_id"]),
                ).fetchone()
                if not previous:
                    raise KeyError("Unknown comparison")
                selected_comparison_issuers(previous["issuer_statuses_json"], payload["query"], payload["selected_cik"])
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
            if effect is not None:
                owned = db.execute(
                    """SELECT 1 FROM jobs WHERE job_id = %s AND lease_token = %s
                       AND status = 'RUNNING' AND lease_expires_at > clock_timestamp() FOR UPDATE""",
                    (job["job_id"], job["lease_token"]),
                ).fetchone()
                if not owned:
                    raise LostLease(job["job_id"])
                # Persist effects and generated revision IDs before serializing
                # the result. A lease expiring during the write rolls back both.
                effect(db)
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

    # --- Unified PostgreSQL Evidence Ledgers, FTS/Vector Chunks, MD&A Embedding Cache, Scenarios & Forecasts ---

    def save_evidence_ledger(
        self,
        workspace: str,
        *,
        request_id: str,
        evidence_fingerprint: str,
        knowledge_as_of: str,
        snapshot: dict[str, Any],
        rendered_digest: str | None = None,
        market: str = "US_SEC",
        provider: str = "sec_edgar",
    ) -> str:
        with self.connection() as db:
            return self.insert_evidence_ledger(
                db, workspace, request_id=request_id, market=market, provider=provider,
                evidence_fingerprint=evidence_fingerprint, rendered_digest=rendered_digest,
                knowledge_as_of=knowledge_as_of, snapshot=snapshot,
            )

    @staticmethod
    def insert_evidence_ledger(db, workspace, *, request_id, market, provider, evidence_fingerprint,
                               rendered_digest, knowledge_as_of, snapshot) -> str:
        ledger_id = f"ledger-{uuid.uuid4().hex[:16]}"
        db.execute(
            """INSERT INTO evidence_ledgers
               (ledger_id, workspace_id, request_id, market, provider, evidence_fingerprint,
                rendered_digest, knowledge_as_of, snapshot_json)
               VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)""",
            (ledger_id, workspace, request_id, market, provider, evidence_fingerprint,
             rendered_digest, knowledge_as_of, Jsonb(snapshot)),
        )
        return ledger_id

    def research_snapshot(self, workspace: str, request_id: str) -> dict[str, Any] | None:
        with self.connection() as db:
            row = db.execute(
                """SELECT snapshot_json, rendered_digest FROM evidence_ledgers
                   WHERE workspace_id=%s AND request_id=%s""", (workspace, request_id),
            ).fetchone()
        if not row:
            return None
        if content_key(row["snapshot_json"]) != row["rendered_digest"]:
            raise Conflict("Research snapshot integrity check failed.")
        return row["snapshot_json"]

    def get_evidence_ledger(self, workspace: str, evidence_fingerprint: str) -> dict[str, Any] | None:
        with self.connection() as db:
            row = db.execute(
                """SELECT ledger_id, request_id, market, provider, evidence_fingerprint,
                          rendered_digest, knowledge_as_of, snapshot_json, created_at
                   FROM evidence_ledgers
                   WHERE workspace_id=%s AND evidence_fingerprint=%s
                   ORDER BY created_at DESC LIMIT 1""",
                (workspace, evidence_fingerprint),
            ).fetchone()
        if row is None:
            return None
        row["created_at"] = row["created_at"].isoformat() if row.get("created_at") else None
        return row

    def get_mda_embedding(
        self,
        *,
        filing_id: str,
        unit_id: str,
        content_sha256: str,
        parser_version: str,
        model_revision: str,
    ) -> list[float] | None:
        with self.connection() as db:
            row = db.execute(
                """SELECT embedding_json FROM mda_embedding_cache
                   WHERE filing_id=%s AND unit_id=%s AND content_sha256=%s
                     AND parser_version=%s AND model_revision=%s""",
                (filing_id, unit_id, content_sha256, parser_version, model_revision),
            ).fetchone()
        return list(row["embedding_json"]) if row and row.get("embedding_json") else None

    def put_mda_embedding(
        self,
        *,
        filing_id: str,
        unit_id: str,
        content_sha256: str,
        parser_version: str,
        model_revision: str,
        embedding: list[float],
    ) -> None:
        with self.connection() as db:
            db.execute(
                """INSERT INTO mda_embedding_cache
                   (filing_id, unit_id, content_sha256, parser_version, model_revision, embedding_json)
                   VALUES (%s, %s, %s, %s, %s, %s)
                   ON CONFLICT (filing_id, unit_id, content_sha256, parser_version, model_revision)
                   DO UPDATE SET embedding_json = EXCLUDED.embedding_json""",
                (filing_id, unit_id, content_sha256, parser_version, model_revision, Jsonb(list(embedding))),
            )

    def search_filing_chunks_fts(
        self,
        *,
        market: str,
        issuer_id: str,
        query: str,
        workspace: str,
        generation: str,
        filing_id: str | None = None,
        limit: int = 20,
    ) -> list[dict[str, Any]]:
        with self.connection() as db:
            return db.execute(
                """SELECT chunk_id, market, provider, issuer_id, filing_id, content_sha256,
                          section_path, page_number, chunk_text,
                          ts_rank_cd(search_tsv, plainto_tsquery('simple', %s)) AS fts_rank
                   FROM filing_chunks
                   WHERE market=%s AND issuer_id=%s
                     AND EXISTS (
                         SELECT 1 FROM filing_chunk_grants g
                         WHERE g.workspace_id=%s AND g.generation=%s
                           AND g.chunk_id=filing_chunks.chunk_id
                           AND g.content_sha256=filing_chunks.content_sha256
                     )
                     AND (%s::text IS NULL OR filing_id=%s)
                     AND search_tsv @@ plainto_tsquery('simple', %s)
                   ORDER BY fts_rank DESC, chunk_id LIMIT %s""",
                (query, market, issuer_id, workspace, generation, filing_id, filing_id, query, limit),
            ).fetchall()

    def save_scenario_run(
        self,
        principal: EnterprisePrincipal,
        scenario: dict[str, Any],
    ) -> dict[str, Any]:
        scenario_id = f"scen-{uuid.uuid4().hex[:12]}"
        with self.connection() as db:
            db.execute(
                """INSERT INTO scenario_runs
                   (scenario_id, workspace_id, market, issuer, base_period, scenario_fingerprint, payload_json, created_by)
                   VALUES (%s, %s, %s, %s, %s, %s, %s, %s)""",
                (
                    scenario_id,
                    principal.workspace_id,
                    str(scenario.get("market") or "US_SEC"),
                    str(scenario.get("issuer") or ""),
                    str(scenario.get("base_period") or ""),
                    str(scenario.get("scenario_fingerprint") or ""),
                    Jsonb(scenario),
                    principal.email,
                ),
            )
            self.audit(db, principal.workspace_id, principal.email, principal.role, "scenario.create", scenario_id)
        return {"scenario_id": scenario_id, **scenario}

    def list_scenario_runs(self, workspace: str, *, limit: int = 50) -> list[dict[str, Any]]:
        with self.connection() as db:
            rows = db.execute(
                """SELECT scenario_id, market, issuer, base_period, scenario_fingerprint,
                          payload_json, created_by, created_at
                   FROM scenario_runs WHERE workspace_id=%s ORDER BY created_at DESC LIMIT %s""",
                (workspace, limit),
            ).fetchall()
        out = []
        for r in rows:
            out.append({
                "scenario_id": r["scenario_id"],
                "created_by": r["created_by"],
                "created_at": r["created_at"].isoformat() if r.get("created_at") else None,
                **(r["payload_json"] or {}),
            })
        return out

    def save_forecast_run(self, workspace: str, forecast: dict[str, Any]) -> str:
        forecast_id = f"fc-{uuid.uuid4().hex[:12]}"
        with self.connection() as db:
            db.execute(
                """INSERT INTO forecast_runs
                   (forecast_id, workspace_id, market, issuer, target_quarter, publication_cutoff,
                    model_version, forecast_fingerprint, payload_json)
                   VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)""",
                (
                    forecast_id,
                    workspace,
                    str(forecast.get("market") or "US_SEC"),
                    str(forecast.get("issuer") or ""),
                    str(forecast.get("target_quarter") or ""),
                    str(forecast.get("publication_cutoff") or ""),
                    str(forecast.get("model_version") or ""),
                    str(forecast.get("forecast_fingerprint") or ""),
                    Jsonb(forecast),
                ),
            )
        return forecast_id

    def save_comparison_revision(
        self,
        principal: EnterprisePrincipal,
        *,
        comparison_id: str,
        title: str | None,
        knowledge_as_of: str,
        requested_issuers: list[str],
        kpis: list[str],
        status: str,
        evidence_fingerprint: str,
        issuer_statuses: list[dict[str, Any]],
        result_payload: dict[str, Any],
        chart_spec: dict[str, Any],
        market: str = "US_SEC",
        connection: Connection | None = None,
    ) -> dict[str, Any]:
        """Atomically persist the comparison revision AND immutable evidence ledger in one PostgreSQL transaction."""
        workspace = principal.workspace_id
        ledger_id = f"ledger-{uuid.uuid4().hex[:16]}"
        revision_id = f"rev-{uuid.uuid4().hex[:12]}"
        resolved_count = sum(item.get("status") in {"verified", "partial"} for item in issuer_statuses)
        with (self.connection() if connection is None else nullcontext(connection)) as db:
            db.execute(
                """INSERT INTO comparisons
                   (comparison_id, workspace_id, market, title, knowledge_as_of,
                    requested_issuers_json, kpis_json, latest_revision_id, created_by)
                   VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)
                   ON CONFLICT (comparison_id) DO UPDATE
                   SET requested_issuers_json = EXCLUDED.requested_issuers_json,
                       latest_revision_id = EXCLUDED.latest_revision_id,
                       updated_at = clock_timestamp()""",
                (
                    comparison_id,
                    workspace,
                    market,
                    (title or "").strip() or " vs ".join(requested_issuers)[:160] or "Comparison",
                    knowledge_as_of,
                    Jsonb(requested_issuers),
                    Jsonb(kpis),
                    revision_id,
                    principal.email,
                ),
            )
            row = db.execute(
                "SELECT COALESCE(MAX(revision_number), 0) AS n FROM comparison_revisions WHERE comparison_id=%s",
                (comparison_id,),
            ).fetchone()
            rev_num = int((row or {}).get("n") or 0) + 1
            db.execute(
                """INSERT INTO evidence_ledgers
                   (ledger_id, workspace_id, request_id, market, provider, evidence_fingerprint,
                    rendered_digest, knowledge_as_of, snapshot_json)
                   VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)""",
                (
                    ledger_id,
                    workspace,
                    f"{comparison_id}:{revision_id}",
                    market,
                    "sec_edgar",
                    evidence_fingerprint,
                    None,
                    knowledge_as_of,
                    Jsonb({"sources": result_payload.get("sources") or [], "cells": result_payload.get("cells") or []}),
                ),
            )
            db.execute(
                """INSERT INTO comparison_revisions
                   (revision_id, comparison_id, workspace_id, revision_number, status, knowledge_as_of,
                    evidence_fingerprint, ledger_id, resolved_count, total_requested,
                    issuer_statuses_json, result_json, chart_spec_json, created_by)
                   VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)""",
                (
                    revision_id,
                    comparison_id,
                    workspace,
                    rev_num,
                    status,
                    knowledge_as_of,
                    evidence_fingerprint,
                    ledger_id,
                    resolved_count,
                    len(requested_issuers),
                    Jsonb(issuer_statuses),
                    Jsonb(result_payload),
                    Jsonb(chart_spec),
                    principal.email,
                ),
            )
            self.audit(db, workspace, principal.email, principal.role, "comparison.revision", revision_id)
        return {
            "comparison_id": comparison_id,
            "revision_id": revision_id,
            "revision_number": rev_num,
            "ledger_id": ledger_id,
            "status": status,
            "knowledge_as_of": knowledge_as_of,
            "evidence_fingerprint": evidence_fingerprint,
            "resolved_count": resolved_count,
            "total_requested": len(requested_issuers),
            "issuer_statuses": issuer_statuses,
            "result": result_payload,
            "chart_spec": chart_spec,
        }

    def get_comparison_revision(
        self,
        workspace: str,
        comparison_id: str,
        revision_id: str | None = None,
    ) -> dict[str, Any]:
        with self.connection() as db:
            if revision_id:
                row = db.execute(
                    """SELECT * FROM comparison_revisions
                       WHERE workspace_id=%s AND comparison_id=%s AND revision_id=%s""",
                    (workspace, comparison_id, revision_id),
                ).fetchone()
            else:
                row = db.execute(
                    """SELECT * FROM comparison_revisions
                       WHERE workspace_id=%s AND comparison_id=%s
                       ORDER BY revision_number DESC LIMIT 1""",
                    (workspace, comparison_id),
                ).fetchone()
        if row is None:
            raise KeyError(f"Comparison revision not found: {comparison_id}")
        return {
            "comparison_id": row["comparison_id"],
            "revision_id": row["revision_id"],
            "revision_number": row["revision_number"],
            "ledger_id": row["ledger_id"],
            "status": row["status"],
            "knowledge_as_of": row["knowledge_as_of"],
            "evidence_fingerprint": row["evidence_fingerprint"],
            "resolved_count": row["resolved_count"],
            "total_requested": row["total_requested"],
            "issuer_statuses": row["issuer_statuses_json"],
            "result": row["result_json"],
            "chart_spec": row["chart_spec_json"],
            "created_by": row["created_by"],
            "created_at": row["created_at"].isoformat() if row.get("created_at") else None,
        }


def export_legacy_state_for_postgres(
    *,
    sqlite_path: Path | None = None,
    source_cache_dir: Path | None = None,
) -> dict[str, Any]:
    """Export legacy SQLite tables and content-addressed source SHA-256 receipts for PostgreSQL 17 migration."""
    import json
    import sqlite3

    tables: dict[str, list[dict[str, Any]]] = {}
    if sqlite_path is not None and sqlite_path.is_file():
        conn = sqlite3.connect(str(sqlite_path))
        conn.row_factory = sqlite3.Row
        try:
            names = [
                r["name"]
                for r in conn.execute(
                    "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'"
                ).fetchall()
            ]
            for name in sorted(names):
                rows = [dict(r) for r in conn.execute(f'SELECT * FROM "{name}"').fetchall()]
                tables[name] = rows
        finally:
            conn.close()

    source_hashes: dict[str, str] = {}
    if source_cache_dir is not None and (source_cache_dir / "urls").is_dir():
        for rec_file in sorted((source_cache_dir / "urls").glob("*.json")):
            try:
                rec = json.loads(rec_file.read_bytes())
                if rec.get("url") and rec.get("sha256"):
                    source_hashes[str(rec["url"])] = str(rec["sha256"])
            except Exception:
                continue

    return {
        "schema": "fisco-legacy-migration-bundle-v1",
        "exported_at": datetime.now(UTC).isoformat(),
        "table_counts": {k: len(v) for k, v in tables.items()},
        "tables": tables,
        "source_hash_count": len(source_hashes),
        "source_hashes": source_hashes,
    }


def verify_postgres_migration_parity(
    *,
    legacy_bundle: dict[str, Any],
    migrated_counts: dict[str, int],
    migrated_source_hashes: dict[str, str],
    approved_revision_digests_before: dict[str, str],
    approved_revision_digests_after: dict[str, str],
    search_top_k_before: dict[str, list[str]],
    search_top_k_after: dict[str, list[str]],
) -> dict[str, Any]:
    """Verify row counts, source SHA-256 hashes, approved revisions, and search recall before retiring SQLite/Qdrant."""
    count_mismatches = {
        tbl: {"before": cnt, "after": migrated_counts.get(tbl, 0)}
        for tbl, cnt in (legacy_bundle.get("table_counts") or {}).items()
        if migrated_counts.get(tbl, 0) < cnt
    }
    hash_mismatches = [
        url
        for url, sha in (legacy_bundle.get("source_hashes") or {}).items()
        if migrated_source_hashes.get(url) != sha
    ]
    approval_mismatches = [
        bid
        for bid, dig in approved_revision_digests_before.items()
        if approved_revision_digests_after.get(bid) != dig
    ]
    overlap_scores: list[float] = []
    for qid, before_ids in search_top_k_before.items():
        after_ids = search_top_k_after.get(qid) or []
        if before_ids:
            overlap_scores.append(len(set(before_ids) & set(after_ids)) / len(set(before_ids)))
    mean_search_overlap = round(sum(overlap_scores) / len(overlap_scores), 4) if overlap_scores else 1.0

    passed = (
        not count_mismatches
        and not hash_mismatches
        and not approval_mismatches
        and mean_search_overlap >= 0.95
    )
    return {
        "schema": "fisco-postgres-migration-parity-v1",
        "ready_to_retire_sqlite_and_qdrant": passed,
        "count_mismatches": count_mismatches,
        "source_hash_mismatches": hash_mismatches,
        "approved_revision_mismatches": approval_mismatches,
        "mean_top_k_search_overlap": mean_search_overlap,
    }
