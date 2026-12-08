"""M28: Persistent SQLite LLM response cache keyed by (model_id, prompt_sha256).

Eliminates redundant API spend across iterative evaluation & regression runs:
exact repeat calls return in <1 ms at $0.00 cost while preserving deterministic
reproducibility.
"""

from __future__ import annotations

import hashlib
import sqlite3
import threading
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from src.runtime.neuro_symbolic import LLMCompletionFn


DEFAULT_LLM_CACHE_DB = Path(".local/llm_cache/groq_cache.sqlite")


class SqliteLLMCache:
    """Thread-safe SQLite disk cache for deterministic (temperature=0) LLM JSON calls."""

    def __init__(self, path: Path = DEFAULT_LLM_CACHE_DB) -> None:
        self.path = path
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.Lock()
        self.hits = 0
        self.misses = 0
        self._conn = sqlite3.connect(str(self.path), check_same_thread=False)
        with self._conn:
            self._conn.execute(
                """
                CREATE TABLE IF NOT EXISTS llm_cache (
                    cache_key TEXT PRIMARY KEY,
                    model_id TEXT NOT NULL,
                    response_text TEXT NOT NULL,
                    created_at_utc TEXT NOT NULL
                )
                """
            )

    @staticmethod
    def make_key(model_id: str, system_prompt: str, user_prompt: str) -> str:
        raw = f"{model_id}\0{system_prompt}\0{user_prompt}".encode("utf-8")
        return hashlib.sha256(raw).hexdigest()

    def get(self, model_id: str, system_prompt: str, user_prompt: str) -> str | None:
        key = self.make_key(model_id, system_prompt, user_prompt)
        with self._lock:
            row = self._conn.execute(
                "SELECT response_text FROM llm_cache WHERE cache_key = ?", (key,)
            ).fetchone()
            if row is not None:
                self.hits += 1
                return str(row[0])
            self.misses += 1
            return None

    def put(self, model_id: str, system_prompt: str, user_prompt: str, response_text: str) -> None:
        if not response_text or not response_text.strip():
            return
        key = self.make_key(model_id, system_prompt, user_prompt)
        with self._lock, self._conn:
            self._conn.execute(
                "INSERT OR REPLACE INTO llm_cache(cache_key, model_id, response_text, created_at_utc) VALUES (?, ?, ?, ?)",
                (key, model_id, response_text, datetime.now(UTC).isoformat()),
            )

    def close(self) -> None:
        with self._lock:
            self._conn.close()


def wrap_with_disk_cache(
    llm: LLMCompletionFn,
    *,
    cache: SqliteLLMCache | None = None,
    cache_path: Path = DEFAULT_LLM_CACHE_DB,
) -> LLMCompletionFn:
    """Wrap an LLMCompletionFn with transparent SQLite response caching."""
    store = cache or SqliteLLMCache(cache_path)
    model_id = str(getattr(llm, "model_id", "unknown_model"))

    def _cached(system_prompt: str, user_prompt: str) -> str:
        hit = store.get(model_id, system_prompt, user_prompt)
        if hit is not None:
            _cached.last_usage = {"prompt_tokens": 0, "completion_tokens": 0, "cache_hit": True}  # type: ignore[attr-defined]
            return hit
        resp = llm(system_prompt, user_prompt)
        _cached.last_usage = getattr(llm, "last_usage", None)  # type: ignore[attr-defined]
        if resp and resp.strip():
            store.put(model_id, system_prompt, user_prompt, resp)
        return resp

    _cached.model_id = model_id  # type: ignore[attr-defined]
    _cached.provider = getattr(llm, "provider", "cached")  # type: ignore[attr-defined]
    _cached.disk_cache = store  # type: ignore[attr-defined]
    _cached.last_usage = None  # type: ignore[attr-defined]
    return _cached


def get_cache_stats(llm: Any) -> dict[str, int]:
    store = getattr(llm, "disk_cache", None)
    if store is None:
        return {"cache_hits": 0, "cache_misses": 0}
    return {"cache_hits": int(store.hits), "cache_misses": int(store.misses)}
