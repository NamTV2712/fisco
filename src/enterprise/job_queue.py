"""M9 Durable job queue (idempotent, retryable, crash-recoverable), single cross-process EDGAR acquisition owner, and OpenTelemetry-aligned trace records."""

from __future__ import annotations

import hashlib
import json
import os
import sqlite3
import threading
import time
import uuid
from dataclasses import asdict, dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any, Callable


@dataclass(frozen=True)
class ExecutionTrace:
    """Unified OpenTelemetry-aligned trace spanning SEC acquisition, queue wait, retrieval, verification, and export."""

    trace_id: str
    job_id: str
    workspace_id: str
    sec_requests: int
    queue_wait_ms: int
    retrieval_ms: int
    reranker_pairs: int
    model_tokens: int
    verification_outcome: str
    export_completed: bool
    started_at: str
    completed_at: str

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


class SingleAcquisitionOwner:
    """Cross-process single EDGAR acquisition owner enforcing the 2 req/s SEC fair-access budget and accession deduplication."""

    MIN_INTERVAL_SECONDS = 0.50

    def __init__(self, lock_dir: Path, *, min_interval_seconds: float = MIN_INTERVAL_SECONDS):
        self.lock_dir = Path(lock_dir)
        self.lock_dir.mkdir(parents=True, exist_ok=True)
        self.state_path = self.lock_dir / "edgar_rate_state.json"
        self.lock_path = self.lock_dir / "edgar_owner.lock"
        self.min_interval_seconds = min_interval_seconds
        self._thread_lock = threading.Lock()
        self._seen_accessions: set[str] = set()
        self.request_count = 0

    def _acquire_file_lock(self, timeout_s: float = 15.0) -> int:
        deadline = time.monotonic() + timeout_s
        while True:
            try:
                return os.open(str(self.lock_path), os.O_CREAT | os.O_EXCL | os.O_RDWR)
            except FileExistsError:
                if time.monotonic() >= deadline:
                    # Break stale lock older than timeout
                    try:
                        self.lock_path.unlink(missing_ok=True)
                    except OSError:
                        pass
                time.sleep(0.01)

    def _release_file_lock(self, fd: int) -> None:
        try:
            os.close(fd)
        finally:
            try:
                self.lock_path.unlink(missing_ok=True)
            except OSError:
                pass

    def acquire_url(
        self,
        *,
        accession_key: str,
        fetch_fn: Callable[[], bytes],
    ) -> tuple[bytes | None, bool]:
        """Execute one EDGAR fetch through the single cross-process rate-limited owner.

        Returns (bytes_or_none, was_deduplicated).
        """
        with self._thread_lock:
            if accession_key in self._seen_accessions:
                return None, True
            fd = self._acquire_file_lock()
            try:
                now = time.time()
                last_ts = 0.0
                if self.state_path.is_file():
                    try:
                        last_ts = float(json.loads(self.state_path.read_text(encoding="utf-8")).get("last_ts", 0.0))
                    except (OSError, ValueError):
                        last_ts = 0.0
                elapsed = now - last_ts
                if elapsed < self.min_interval_seconds:
                    time.sleep(self.min_interval_seconds - elapsed)
                payload = fetch_fn()
                self.request_count += 1
                self._seen_accessions.add(accession_key)
                self.state_path.write_text(json.dumps({"last_ts": time.time()}), encoding="utf-8")
                return payload, False
            finally:
                self._release_file_lock(fd)


class DurableJobQueue:
    """Durable SQLite WAL job queue mirroring the PostgreSQL FOR UPDATE SKIP LOCKED schema."""

    def __init__(self, db_path: Path):
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._init_db()

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(str(self.db_path), timeout=30.0)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute("PRAGMA foreign_keys=ON")
        return conn

    def _init_db(self) -> None:
        with self._connect() as conn:
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS jobs (
                    job_id TEXT PRIMARY KEY,
                    workspace_id TEXT NOT NULL,
                    job_type TEXT NOT NULL,
                    idempotency_key TEXT NOT NULL,
                    payload_json TEXT NOT NULL,
                    status TEXT NOT NULL,
                    attempts INTEGER NOT NULL DEFAULT 0,
                    max_attempts INTEGER NOT NULL DEFAULT 3,
                    worker_id TEXT,
                    lease_expires_at TEXT,
                    result_json TEXT,
                    error_text TEXT,
                    trace_json TEXT,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL,
                    UNIQUE(workspace_id, idempotency_key)
                )
                """
            )
            conn.commit()

    def enqueue(
        self,
        *,
        workspace_id: str,
        job_type: str,
        payload: dict[str, Any],
        idempotency_key: str,
        max_attempts: int = 3,
        now: datetime | None = None,
    ) -> tuple[dict[str, Any], bool]:
        """Enqueue a job idempotently; duplicate (workspace_id, idempotency_key) returns the existing job."""
        ts = (now or datetime.now(UTC)).isoformat()
        with self._connect() as conn:
            existing = conn.execute(
                "SELECT * FROM jobs WHERE workspace_id = ? AND idempotency_key = ?",
                (workspace_id, idempotency_key),
            ).fetchone()
            if existing is not None:
                return self._row_to_dict(existing), False
            jid = f"job-{hashlib.sha256(f'{workspace_id}:{idempotency_key}:{uuid.uuid4().hex}'.encode('utf-8')).hexdigest()[:16]}"
            conn.execute(
                """
                INSERT INTO jobs (
                    job_id, workspace_id, job_type, idempotency_key, payload_json,
                    status, attempts, max_attempts, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, 'QUEUED', 0, ?, ?, ?)
                """,
                (jid, workspace_id, job_type, idempotency_key, json.dumps(payload, sort_keys=True), max_attempts, ts, ts),
            )
            conn.commit()
            row = conn.execute("SELECT * FROM jobs WHERE job_id = ?", (jid,)).fetchone()
            assert row is not None
            return self._row_to_dict(row), True

    def claim_next(
        self,
        worker_id: str,
        *,
        lease_seconds: int = 120,
        now: datetime | None = None,
    ) -> dict[str, Any] | None:
        """Atomically claim the oldest QUEUED job with a bounded lease."""
        curr = now or datetime.now(UTC)
        ts = curr.isoformat()
        lease_until = (curr + timedelta(seconds=lease_seconds)).isoformat()
        with self._connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            row = conn.execute(
                "SELECT * FROM jobs WHERE status = 'QUEUED' ORDER BY created_at ASC, job_id ASC LIMIT 1"
            ).fetchone()
            if row is None:
                conn.rollback()
                return None
            conn.execute(
                """
                UPDATE jobs
                SET status = 'RUNNING', attempts = attempts + 1, worker_id = ?,
                    lease_expires_at = ?, updated_at = ?
                WHERE job_id = ? AND status = 'QUEUED'
                """,
                (worker_id, lease_until, ts, row["job_id"]),
            )
            conn.commit()
            updated = conn.execute("SELECT * FROM jobs WHERE job_id = ?", (row["job_id"],)).fetchone()
            assert updated is not None
            return self._row_to_dict(updated)

    def reclaim_interrupted_jobs(self, *, now: datetime | None = None) -> list[str]:
        """Requeue RUNNING jobs whose worker crashed / lease expired (if attempts < max_attempts), else mark FAILED."""
        curr = now or datetime.now(UTC)
        ts = curr.isoformat()
        reclaimed: list[str] = []
        with self._connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            stale = conn.execute(
                "SELECT * FROM jobs WHERE status = 'RUNNING' AND lease_expires_at IS NOT NULL AND lease_expires_at <= ?",
                (ts,),
            ).fetchall()
            for row in stale:
                jid = str(row["job_id"])
                if int(row["attempts"]) < int(row["max_attempts"]):
                    conn.execute(
                        """
                        UPDATE jobs
                        SET status = 'QUEUED', worker_id = NULL, lease_expires_at = NULL,
                            error_text = 'worker_interrupted_reclaimed', updated_at = ?
                        WHERE job_id = ?
                        """,
                        (ts, jid),
                    )
                    reclaimed.append(jid)
                else:
                    conn.execute(
                        """
                        UPDATE jobs
                        SET status = 'FAILED', worker_id = NULL, lease_expires_at = NULL,
                            error_text = 'max_attempts_exceeded_after_interruption', updated_at = ?
                        WHERE job_id = ?
                        """,
                        (ts, jid),
                    )
            conn.commit()
        return reclaimed

    def complete_job(
        self,
        job_id: str,
        *,
        result: dict[str, Any],
        trace: ExecutionTrace,
        now: datetime | None = None,
    ) -> dict[str, Any]:
        ts = (now or datetime.now(UTC)).isoformat()
        with self._connect() as conn:
            conn.execute(
                """
                UPDATE jobs
                SET status = 'COMPLETED', result_json = ?, trace_json = ?,
                    lease_expires_at = NULL, error_text = NULL, updated_at = ?
                WHERE job_id = ?
                """,
                (json.dumps(result, sort_keys=True), json.dumps(trace.to_dict(), sort_keys=True), ts, job_id),
            )
            conn.commit()
            row = conn.execute("SELECT * FROM jobs WHERE job_id = ?", (job_id,)).fetchone()
            assert row is not None
            return self._row_to_dict(row)

    def fail_job(
        self,
        job_id: str,
        *,
        error: str,
        retryable: bool = True,
        now: datetime | None = None,
    ) -> dict[str, Any]:
        ts = (now or datetime.now(UTC)).isoformat()
        with self._connect() as conn:
            row = conn.execute("SELECT * FROM jobs WHERE job_id = ?", (job_id,)).fetchone()
            assert row is not None
            next_status = "QUEUED" if (retryable and int(row["attempts"]) < int(row["max_attempts"])) else "FAILED"
            conn.execute(
                """
                UPDATE jobs
                SET status = ?, worker_id = NULL, lease_expires_at = NULL, error_text = ?, updated_at = ?
                WHERE job_id = ?
                """,
                (next_status, error, ts, job_id),
            )
            conn.commit()
            updated = conn.execute("SELECT * FROM jobs WHERE job_id = ?", (job_id,)).fetchone()
            assert updated is not None
            return self._row_to_dict(updated)

    def get_job(self, job_id: str) -> dict[str, Any] | None:
        with self._connect() as conn:
            row = conn.execute("SELECT * FROM jobs WHERE job_id = ?", (job_id,)).fetchone()
            return self._row_to_dict(row) if row is not None else None

    @staticmethod
    def _row_to_dict(row: sqlite3.Row) -> dict[str, Any]:
        return {
            "job_id": row["job_id"],
            "workspace_id": row["workspace_id"],
            "job_type": row["job_type"],
            "idempotency_key": row["idempotency_key"],
            "payload": json.loads(row["payload_json"]),
            "status": row["status"],
            "attempts": int(row["attempts"]),
            "max_attempts": int(row["max_attempts"]),
            "worker_id": row["worker_id"],
            "lease_expires_at": row["lease_expires_at"],
            "result": json.loads(row["result_json"]) if row["result_json"] else None,
            "error": row["error_text"],
            "trace": json.loads(row["trace_json"]) if row["trace_json"] else None,
            "created_at": row["created_at"],
            "updated_at": row["updated_at"],
        }
