"""Benchmark-only, text-free timing receipts for frozen retriever calls.

The recorder is attached explicitly by evaluation tools. Retrieval ordering,
evidence policy and generation never read it; it only receives measurements
and candidate identities after each call has produced its result.
"""

from __future__ import annotations

import hashlib
import threading
from typing import Any

TIMING_SCHEMA = "filingscope-retrieval-timing-v1"
WARMUP_QUERY = "annual financial statements"
STAGE_KEYS = (
    "embedding_lock_wait_ms",
    "query_embedding_ms",
    "dense_search_ms",
    "query_analysis_ms",
    "statement_rank_ms",
    "disclosure_scan_ms",
    "sparse_scope_ms",
    "sparse_search_ms",
    "fusion_ms",
    "cross_encoder_lock_wait_ms",
    "cross_encoder_ms",
)


def query_fingerprint(query: str) -> str:
    return hashlib.sha256(query.encode("utf-8")).hexdigest()[:32]


class RetrievalTimingRecorder:
    """Thread-safe collector drained once per benchmark request."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._calls: list[dict[str, Any]] = []
        self._sequence = 0

    def record(self, call: dict[str, Any]) -> None:
        with self._lock:
            self._sequence += 1
            self._calls.append({**call, "sequence": self._sequence})

    def drain(self) -> list[dict[str, Any]]:
        with self._lock:
            calls, self._calls = self._calls, []
            self._sequence = 0
        return sorted(calls, key=lambda call: call["sequence"])


def candidate_identities(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return [
        {"chunk_id": row.get("chunk_id"), "document_id": row.get("document_id"), "page_number": row.get("page_number")}
        for row in rows
    ]


def rounded_stages(timing: dict[str, float]) -> dict[str, float]:
    return {key: round(timing[key], 3) for key in STAGE_KEYS if key in timing}
