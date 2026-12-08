"""M28/M36: Scope-, permission-, cutoff-, and generation-aware persistent SQLite LLM cache.

Eliminates redundant API spend across iterative evaluation & regression runs while
guaranteeing that cached responses NEVER cross workspace, RBAC role, corpus generation,
knowledge_as_of cutoff, pinned document, or policy-version boundaries.
"""

from __future__ import annotations

import hashlib
import sqlite3
import threading
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Callable, Sequence

from src.runtime.neuro_symbolic import LLMCompletionFn


DEFAULT_LLM_CACHE_DB = Path(".local/llm_cache/groq_cache.sqlite")


@dataclass(frozen=True)
class CacheScopeContext:
    """Hard isolation key for LLM cache entries (M36)."""

    workspace_id: str = "default"
    principal_role: str = "anonymous"
    corpus_generation: str = "unspecified"
    knowledge_as_of: str = "unbounded"
    pinned_document: str = ""
    policy_version: str = "v1"
    allowed_documents_sha256: str = ""

    @classmethod
    def from_allowed_documents(
        cls,
        *,
        workspace_id: str = "default",
        principal_role: str = "anonymous",
        corpus_generation: str = "unspecified",
        knowledge_as_of: str = "unbounded",
        pinned_document: str = "",
        policy_version: str = "v1",
        allowed_documents: Sequence[str] | None = None,
    ) -> CacheScopeContext:
        doc_hash = ""
        if allowed_documents is not None:
            joined = "\0".join(sorted(set(str(d) for d in allowed_documents)))
            doc_hash = hashlib.sha256(joined.encode("utf-8")).hexdigest()
        return cls(
            workspace_id=workspace_id,
            principal_role=principal_role,
            corpus_generation=corpus_generation,
            knowledge_as_of=knowledge_as_of,
            pinned_document=pinned_document,
            policy_version=policy_version,
            allowed_documents_sha256=doc_hash,
        )

    def canonical_prefix(self) -> str:
        return (
            f"ws={self.workspace_id}\0role={self.principal_role}\0gen={self.corpus_generation}\0"
            f"cutoff={self.knowledge_as_of}\0pin={self.pinned_document}\0pol={self.policy_version}\0"
            f"docs={self.allowed_documents_sha256}"
        )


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
    def make_key(
        model_id: str,
        system_prompt: str,
        user_prompt: str,
        *,
        scope_context: CacheScopeContext | None = None,
    ) -> str:
        if scope_context is None:
            raw = f"{model_id}\0{system_prompt}\0{user_prompt}".encode("utf-8")
        else:
            raw = f"{scope_context.canonical_prefix()}\0{model_id}\0{system_prompt}\0{user_prompt}".encode("utf-8")
        return hashlib.sha256(raw).hexdigest()

    def get(
        self,
        model_id: str,
        system_prompt: str,
        user_prompt: str,
        *,
        scope_context: CacheScopeContext | None = None,
    ) -> str | None:
        key = self.make_key(model_id, system_prompt, user_prompt, scope_context=scope_context)
        with self._lock:
            row = self._conn.execute(
                "SELECT response_text FROM llm_cache WHERE cache_key = ?", (key,)
            ).fetchone()
            if row is not None:
                self.hits += 1
                return str(row[0])
            self.misses += 1
            return None

    def put(
        self,
        model_id: str,
        system_prompt: str,
        user_prompt: str,
        response_text: str,
        *,
        scope_context: CacheScopeContext | None = None,
    ) -> None:
        if not response_text or not response_text.strip():
            return
        key = self.make_key(model_id, system_prompt, user_prompt, scope_context=scope_context)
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
    scope_context: CacheScopeContext | None = None,
    scope_provider: Callable[[], CacheScopeContext | None] | None = None,
    authorize_fn: Callable[[], bool] | None = None,
) -> LLMCompletionFn:
    """Wrap an LLMCompletionFn with permission-checked, scope-isolated SQLite response caching."""
    store = cache or SqliteLLMCache(cache_path)
    model_id = str(getattr(llm, "model_id", "unknown_model"))

    def _cached(system_prompt: str, user_prompt: str) -> str:
        # M36 security contract: ALWAYS check authorization BEFORE attempting a cache hit.
        if authorize_fn is not None and not authorize_fn():
            raise PermissionError("LLM cache and invocation denied by authorization policy")
        active_scope = scope_provider() if scope_provider is not None else scope_context
        hit = store.get(model_id, system_prompt, user_prompt, scope_context=active_scope)
        if hit is not None:
            _cached.last_usage = {"prompt_tokens": 0, "completion_tokens": 0, "cache_hit": True}  # type: ignore[attr-defined]
            return hit
        resp = llm(system_prompt, user_prompt)
        _cached.last_usage = getattr(llm, "last_usage", None)  # type: ignore[attr-defined]
        if resp and resp.strip():
            store.put(model_id, system_prompt, user_prompt, resp, scope_context=active_scope)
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
