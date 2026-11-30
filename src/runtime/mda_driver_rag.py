"""M8.3/M8.4 & M12.2 Scoped MD&A Driver RAG with real pinned Nomic embeddings, SQLite FTS5/BM25,
and bounded MiniLM cross-encoder reranking (<=4 candidates).

- Preserves the legacy M8 `ScopedMdaPassage`, `analyze_margin_change_with_mda`, and
  `compare_margin_rag_arms` interfaces for backward compatibility.
- Adds M12.2 `retrieve_margin_evidence(...)` operating over structure-preserving
  `FilingEvidenceUnit` objects across 4 explicit, auditable retrieval arms:
    1. `lexical`            — Pure SQLite FTS5/BM25 lexical baseline (explicitly records no neural models).
    2. `nomic_bm25`         — Real pinned `nomic-ai/nomic-embed-text-v1.5` dense similarity + SQLite FTS5/BM25 fusion.
    3. `hybrid_minilm`      — `nomic_bm25` + bounded `cross-encoder/ms-marco-MiniLM-L-6-v2` reranker (`<=4` pairs).
    4. `reviewer_selected`  — Explicit oracle/reviewer-chosen evidence units for headroom measurement.
- Records full trace metadata (`embedding_model_id`, `embedding_revision`, `reranker_model_id`,
  `reranker_revision`, `actual_model_ran`, `candidate_ids`, `stage_scores`, `reranker_pairs`,
  `selected_evidence_ids`, `latency_ms`). Never disguises a lexical fallback as Nomic or MiniLM.
"""

from __future__ import annotations

import hashlib
import json
import logging
import math
import os
import re
import sqlite3
import threading
import time
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from decimal import Decimal, ROUND_HALF_UP
from pathlib import Path
from typing import Any, Protocol

from src.ingestion.sec_html_live import HtmlEvidenceBlock
from src.ingestion.sec_mda_indexer import FilingEvidenceUnit
from src.retrieval.model_revisions import (
    MINILM_MODEL_NAME,
    MINILM_MODEL_REVISION,
    NOMIC_CODE_REVISION,
    NOMIC_MODEL_NAME,
    NOMIC_MODEL_REVISION,
)

logger = logging.getLogger(__name__)

_MDA_SECTION_RE = re.compile(
    r"\b(?:item\s+(?:2|7)\b|management['’]?s\s+discussion\s+and\s+analysis|md&a|results\s+of\s+operations)\b",
    re.I,
)
_CAUSAL_DRIVER_RE = re.compile(
    r"\b(?:driven\s+by|primarily\s+(?:due\s+to|driven\s+by|reflecting|resulting\s+from|attributable\s+to)|"
    r"due\s+to|reflecting|offset\s+by|partially\s+offset|favorable\s+(?:product\s+)?mix|unfavorable\s+mix|"
    r"lower\s+component\s+costs|higher\s+volume|pricing\s+actions|productivity\s+savings|"
    r"restructuring\s+charges|operating\s+leverage|increased\s+r&d|cost\s+reductions?|basis\s+points|"
    r"percentage\s+points|product\s+gross\s+margin|services\s+gross\s+margin|productivity)\b",
    re.I,
)
_MARGIN_ANCHOR_RE = {
    "operating_margin": re.compile(r"\b(?:operating\s+margin|operating\s+income|income\s+from\s+operations|operating\s+expenses?)\b", re.I),
    "gross_margin": re.compile(r"\b(?:gross\s+margin|gross\s+profit|cost\s+of\s+(?:sales|revenue|goods\s+sold))\b", re.I),
}
_TOKEN_RE = re.compile(r"[a-z0-9]+")

# Process-wide lazy singletons for real pinned Nomic & MiniLM models (avoiding reload overhead across requests)
_MODEL_LOCK = threading.Lock()
_NOMIC_SINGLETON: Any | None = None
_MINILM_SINGLETON: Any | None = None
_DOC_EMBED_CACHE: dict[tuple[str, str, str, str, str], list[float]] = {}
MDA_PARSER_VERSION = "sec-mda-indexer-v1"


class MdaEmbeddingCacheBackend(Protocol):
    """Persistent embedding cache contract (PostgreSQL or disk) keyed by filing, unit, hash, parser, and model."""

    def get_mda_embedding(
        self,
        *,
        filing_id: str,
        unit_id: str,
        content_sha256: str,
        parser_version: str,
        model_revision: str,
    ) -> list[float] | None: ...

    def put_mda_embedding(
        self,
        *,
        filing_id: str,
        unit_id: str,
        content_sha256: str,
        parser_version: str,
        model_revision: str,
        embedding: list[float],
    ) -> None: ...


class DiskMdaEmbeddingCache:
    """Content-addressed disk cache for MD&A unit embeddings (survives restarts without PostgreSQL)."""

    def __init__(self, cache_dir: Path) -> None:
        self.cache_dir = Path(cache_dir)

    def _entry_path(
        self,
        *,
        filing_id: str,
        unit_id: str,
        content_sha256: str,
        parser_version: str,
        model_revision: str,
    ) -> Path:
        key_str = f"{filing_id}|{unit_id}|{content_sha256}|{parser_version}|{model_revision}"
        digest = hashlib.sha256(key_str.encode("utf-8")).hexdigest()
        return self.cache_dir / f"{digest}.json"

    def get_mda_embedding(
        self,
        *,
        filing_id: str,
        unit_id: str,
        content_sha256: str,
        parser_version: str,
        model_revision: str,
    ) -> list[float] | None:
        path = self._entry_path(
            filing_id=filing_id,
            unit_id=unit_id,
            content_sha256=content_sha256,
            parser_version=parser_version,
            model_revision=model_revision,
        )
        if not path.is_file():
            return None
        try:
            payload = json.loads(path.read_text(encoding="utf-8"))
            vec = payload.get("embedding")
            return [float(x) for x in vec] if isinstance(vec, list) and vec else None
        except (OSError, ValueError, TypeError):
            return None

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
        self.cache_dir.mkdir(parents=True, exist_ok=True)
        path = self._entry_path(
            filing_id=filing_id,
            unit_id=unit_id,
            content_sha256=content_sha256,
            parser_version=parser_version,
            model_revision=model_revision,
        )
        tmp = path.with_suffix(".tmp")
        tmp.write_text(
            json.dumps(
                {
                    "filing_id": filing_id,
                    "unit_id": unit_id,
                    "content_sha256": content_sha256,
                    "parser_version": parser_version,
                    "model_revision": model_revision,
                    "embedding": [float(x) for x in embedding],
                }
            ),
            encoding="utf-8",
        )
        tmp.replace(path)


def _default_disk_embedding_cache() -> DiskMdaEmbeddingCache | None:
    env_dir = os.environ.get("FILINGSCOPE_MDA_EMBED_CACHE_DIR")
    if env_dir:
        return DiskMdaEmbeddingCache(Path(env_dir))
    return None


def _get_real_nomic_embedder() -> Any:
    global _NOMIC_SINGLETON
    with _MODEL_LOCK:
        if _NOMIC_SINGLETON is None:
            from src.retrieval.embedder import Embedder

            _NOMIC_SINGLETON = Embedder(
                model_name=NOMIC_MODEL_NAME,
                revision=NOMIC_MODEL_REVISION,
                code_revision=NOMIC_CODE_REVISION,
            )
        return _NOMIC_SINGLETON


def _get_real_minilm_reranker() -> Any:
    global _MINILM_SINGLETON
    with _MODEL_LOCK:
        if _MINILM_SINGLETON is None:
            from sentence_transformers import CrossEncoder
            from src.retrieval.embedder import resolve_torch_device

            _MINILM_SINGLETON = CrossEncoder(
                MINILM_MODEL_NAME,
                revision=MINILM_MODEL_REVISION,
                device=resolve_torch_device(),
            )
        return _MINILM_SINGLETON


def _cosine_vectors(a: Sequence[float], b: Sequence[float]) -> float:
    dot = 0.0
    na = 0.0
    nb = 0.0
    for x, y in zip(a, b, strict=False):
        dot += x * y
        na += x * x
        nb += y * y
    if na <= 0.0 or nb <= 0.0:
        return 0.0
    return dot / (math.sqrt(na) * math.sqrt(nb))


def _fts5_bm25_units(units: Sequence[FilingEvidenceUnit], query: str) -> dict[str, float]:
    """Run in-memory SQLite FTS5 BM25 strictly over the scoped candidate units."""
    terms = sorted({t for t in _TOKEN_RE.findall(query.casefold()) if len(t) >= 2})
    if not terms or not units:
        return {}
    conn = sqlite3.connect(":memory:")
    try:
        conn.execute("CREATE VIRTUAL TABLE mda_units_fts USING fts5(unit_id UNINDEXED, section_path, text)")
        conn.executemany(
            "INSERT INTO mda_units_fts (unit_id, section_path, text) VALUES (?, ?, ?)",
            [(u.unit_id, u.section_path, u.text[:4000]) for u in units],
        )
        fts_query = " OR ".join(f'"{t}"' for t in terms)
        rows = conn.execute(
            "SELECT unit_id, bm25(mda_units_fts) AS score FROM mda_units_fts WHERE mda_units_fts MATCH ? ORDER BY score ASC",
            (fts_query,),
        ).fetchall()
        return {str(uid): -float(score) for uid, score in rows}
    finally:
        conn.close()


def _scope_priority_bonus(
    unit: FilingEvidenceUnit,
    *,
    metric_id: str,
    segment_scope: str,
    period_scope: str,
) -> float:
    """Small structural prior reflecting filing section, period scope, and table/bullet completeness."""
    bonus = 0.0
    if unit.is_mda:
        bonus += 0.25
    if unit.is_risk_factor:
        bonus -= 0.40
    if period_scope != "unspecified":
        if unit.period_scope == period_scope:
            bonus += 0.20
        elif unit.period_scope != "unspecified" and unit.period_scope != period_scope:
            bonus -= 0.25
    txt_low = unit.text.casefold()
    if metric_id == "gross_margin" and "gross margin" in txt_low:
        bonus += 0.15
    elif metric_id == "operating_margin" and "operating margin" in txt_low:
        bonus += 0.15
    if segment_scope == "product" and "product gross margin" in txt_low:
        bonus += 0.20
    elif segment_scope == "services" and "services gross margin" in txt_low:
        bonus += 0.20
    if unit.unit_type == "table_group" and any(k in txt_low for k in ("gross margin", "operating margin", "productivity", "pricing", "mix")):
        bonus += 0.12
    if unit.unit_type == "narrative_group" and ("basis points" in txt_low or "percentage points" in txt_low):
        bonus += 0.12
    return bonus


def _unit_looks_complete_bridge(unit: FilingEvidenceUnit, metric_id: str, segment_scope: str) -> bool:
    """Quick pre-verifier completeness check to decide whether bounded MiniLM reranking is needed."""
    if not unit.is_mda or unit.is_risk_factor:
        return False
    txt_low = unit.text.casefold()
    if metric_id == "gross_margin" and "gross margin" not in txt_low:
        return False
    if metric_id == "operating_margin" and "operating margin" not in txt_low:
        return False
    if segment_scope == "product" and "product" not in txt_low:
        return False
    if segment_scope == "services" and "services" not in txt_low:
        return False
    if unit.unit_type == "table_group" and len(unit.rows) >= 5:
        return True
    if unit.unit_type == "narrative_group" and len(unit.bullets) >= 2 and "basis points" in txt_low:
        return True
    return False


def retrieve_margin_evidence(
    units: Sequence[FilingEvidenceUnit],
    *,
    query: str,
    metric_id: str = "gross_margin",
    segment_scope: str = "consolidated",
    period_scope: str = "three_months",
    policy: str = "hybrid_minilm",
    context_budget: int = 5,
    rerank_cap: int = 4,
    reviewer_selected_ids: Sequence[str] | None = None,
    embedder: Any | None = None,
    reranker_fn: Callable[[list[tuple[str, str]]], list[float]] | None = None,
    allow_neural_models: bool = True,
    force_rerank: bool = False,
    embedding_cache: MdaEmbeddingCacheBackend | None = None,
) -> dict[str, Any]:
    """Retrieve scoped MD&A evidence units for a margin-change question with full honest trace.

    Supported arms (`policy`):
      - `lexical`: SQLite FTS5/BM25 only (explicitly runs zero neural models).
      - `nomic_bm25`: Pinned Nomic embeddings (`nomic-embed-text-v1.5`) + SQLite FTS5/BM25 RRF fusion.
      - `hybrid_minilm`: `nomic_bm25` + bounded MiniLM cross-encoder (`<= rerank_cap`, default 4).
      - `reviewer_selected`: Explicit reviewer-chosen unit IDs (for controlled headroom studies).
    """
    started = time.perf_counter()
    if policy not in {"lexical", "nomic_bm25", "hybrid_minilm", "reviewer_selected"}:
        raise ValueError(f"Unsupported margin retrieval policy: {policy}")

    # Scope pool: prefer MD&A non-risk units when available; fall back to full filing if none tagged MD&A.
    mda_units = [u for u in units if u.is_mda and not u.is_risk_factor]
    pool = mda_units if mda_units else list(units)
    # Pre-filter huge filings with FTS5 + structural priority to a bounded candidate pool (<= 40) before dense embedding
    bm25_all = _fts5_bm25_units(pool, query)
    max_bm25 = max(bm25_all.values()) if bm25_all else 1.0
    max_bm25 = max_bm25 if max_bm25 > 0 else 1.0

    lexical_ranked = sorted(
        pool,
        key=lambda u: (
            (bm25_all.get(u.unit_id, 0.0) / max_bm25)
            + _scope_priority_bonus(u, metric_id=metric_id, segment_scope=segment_scope, period_scope=period_scope),
            -u.order_index,
        ),
        reverse=True,
    )

    trace: dict[str, Any] = {
        "policy": policy,
        "embedding_model_id": None,
        "embedding_revision": None,
        "embedding_code_revision": None,
        "reranker_model_id": None,
        "reranker_revision": None,
        "actual_model_ran": "lexical_fts5_bm25",
        "fallback_used": False,
        "fallback_reason": None,
        "pool_size": len(pool),
        "dense_candidates_embedded": 0,
        "fts_invoked": True,
        "reranker_triggered": False,
        "reranker_pairs": 0,
        "candidate_ids": [],
        "stage_scores": {},
        "selected_evidence_ids": [],
        "latency_ms": 0,
    }

    if policy == "reviewer_selected":
        wanted = set(reviewer_selected_ids or [])
        by_id = {u.unit_id: u for u in units}
        selected = [by_id[uid] for uid in (reviewer_selected_ids or []) if uid in by_id][:context_budget]
        if not selected and wanted:
            selected = [u for u in units if u.unit_id in wanted][:context_budget]
        trace["actual_model_ran"] = "reviewer_selected_oracle"
        trace["fts_invoked"] = False
        trace["candidate_ids"] = [u.unit_id for u in selected]
        trace["selected_evidence_ids"] = [u.unit_id for u in selected]
        trace["latency_ms"] = int((time.perf_counter() - started) * 1000)
        return {"selected_units": selected, "trace": trace}

    if policy == "lexical":
        selected = lexical_ranked[:context_budget]
        trace["candidate_ids"] = [u.unit_id for u in lexical_ranked[: max(context_budget, 8)]]
        trace["stage_scores"] = {
            u.unit_id: {
                "bm25": round(bm25_all.get(u.unit_id, 0.0), 4),
                "bm25_norm": round(bm25_all.get(u.unit_id, 0.0) / max_bm25, 4),
                "scope_bonus": round(_scope_priority_bonus(u, metric_id=metric_id, segment_scope=segment_scope, period_scope=period_scope), 4),
            }
            for u in lexical_ranked[: max(context_budget, 8)]
        }
        trace["selected_evidence_ids"] = [u.unit_id for u in selected]
        trace["latency_ms"] = int((time.perf_counter() - started) * 1000)
        return {"selected_units": selected, "trace": trace}

    # --- Neural Stage: Pinned Nomic Embeddings + SQLite FTS5/BM25 RRF Fusion ---
    dense_pool = lexical_ranked[:32]
    dense_scores: dict[str, float] = {}
    nomic_ran = False
    if allow_neural_models or embedder is not None:
        try:
            emb = embedder if embedder is not None else _get_real_nomic_embedder()
            q_vec = emb.embed_query(query)
            model_rev = str(getattr(emb, "model_revision", NOMIC_MODEL_REVISION) or NOMIC_MODEL_REVISION)
            persistent_cache = embedding_cache if embedding_cache is not None else (
                _default_disk_embedding_cache() if embedder is None else None
            )
            use_mem_cache = embedder is None or embedding_cache is not None
            cache_hits = 0
            cache_misses = 0
            resolved_vecs: dict[str, list[float]] = {}
            to_embed: list[FilingEvidenceUnit] = []
            for u in dense_pool:
                ckey = (u.accession, u.unit_id, u.content_sha256, MDA_PARSER_VERSION, model_rev)
                cached_vec: list[float] | None = None
                if use_mem_cache and ckey in _DOC_EMBED_CACHE:
                    cached_vec = _DOC_EMBED_CACHE[ckey]
                elif persistent_cache is not None:
                    cached_vec = persistent_cache.get_mda_embedding(
                        filing_id=u.accession,
                        unit_id=u.unit_id,
                        content_sha256=u.content_sha256,
                        parser_version=MDA_PARSER_VERSION,
                        model_revision=model_rev,
                    )
                    if cached_vec is not None and use_mem_cache:
                        _DOC_EMBED_CACHE[ckey] = cached_vec
                if cached_vec is not None:
                    cache_hits += 1
                    resolved_vecs[u.unit_id] = cached_vec
                else:
                    cache_misses += 1
                    to_embed.append(u)
            if to_embed:
                doc_texts = [f"{u.section_path}\n{u.text[:1600]}" for u in to_embed]
                vecs = emb.embed_documents(doc_texts, show_progress_bar=False)
                for u, vec in zip(to_embed, vecs, strict=True):
                    vec_list = [float(x) for x in vec]
                    resolved_vecs[u.unit_id] = vec_list
                    ckey = (u.accession, u.unit_id, u.content_sha256, MDA_PARSER_VERSION, model_rev)
                    if use_mem_cache:
                        _DOC_EMBED_CACHE[ckey] = vec_list
                    if persistent_cache is not None:
                        persistent_cache.put_mda_embedding(
                            filing_id=u.accession,
                            unit_id=u.unit_id,
                            content_sha256=u.content_sha256,
                            parser_version=MDA_PARSER_VERSION,
                            model_revision=model_rev,
                            embedding=vec_list,
                        )
            for u in dense_pool:
                dense_scores[u.unit_id] = _cosine_vectors(q_vec, resolved_vecs[u.unit_id])
            nomic_ran = True
            trace["embedding_model_id"] = getattr(emb, "model_name", NOMIC_MODEL_NAME)
            trace["embedding_revision"] = model_rev
            trace["embedding_code_revision"] = getattr(emb, "code_revision", NOMIC_CODE_REVISION)
            trace["dense_candidates_embedded"] = len(to_embed)
            trace["embedding_cache_hits"] = cache_hits
            trace["embedding_cache_misses"] = cache_misses
            trace["actual_model_ran"] = "nomic_embed_v1.5+fts5_bm25"
        except Exception as exc:
            logger.warning("Nomic embedder unavailable; falling back honestly to lexical FTS5/BM25: %s", exc)
            trace["fallback_used"] = True
            trace["fallback_reason"] = f"nomic_unavailable:{type(exc).__name__}"
            trace["actual_model_ran"] = "lexical_fts5_bm25_fallback"
    else:
        trace["fallback_used"] = True
        trace["fallback_reason"] = "neural_models_disabled"
        trace["actual_model_ran"] = "lexical_fts5_bm25_fallback"

    # Reciprocal Rank Fusion (k=60) + structural scope bonus
    bm25_order = {u.unit_id: idx + 1 for idx, u in enumerate(lexical_ranked)}
    dense_order = (
        {
            uid: idx + 1
            for idx, (uid, _) in enumerate(sorted(dense_scores.items(), key=lambda kv: kv[1], reverse=True))
        }
        if nomic_ran
        else {}
    )
    fused_scores: dict[str, float] = {}
    for u in dense_pool:
        rrf_bm25 = 1.0 / (60.0 + bm25_order.get(u.unit_id, 1000))
        rrf_dense = (1.0 / (60.0 + dense_order.get(u.unit_id, 1000))) if nomic_ran else 0.0
        cos_part = 0.25 * max(0.0, dense_scores.get(u.unit_id, 0.0)) if nomic_ran else 0.0
        bonus = 0.08 * _scope_priority_bonus(u, metric_id=metric_id, segment_scope=segment_scope, period_scope=period_scope)
        fused_scores[u.unit_id] = rrf_bm25 + (1.25 * rrf_dense) + cos_part + bonus

    fused_ranked = sorted(dense_pool, key=lambda u: (fused_scores.get(u.unit_id, 0.0), -u.order_index), reverse=True)
    selected = fused_ranked[:context_budget]

    # --- Bounded MiniLM Cross-Encoder Reranker (<= 4 candidates) ---
    ce_scores: dict[str, float] = {}
    if policy == "hybrid_minilm" and fused_ranked:
        top_complete = _unit_looks_complete_bridge(fused_ranked[0], metric_id, segment_scope)
        need_rerank = force_rerank or (not top_complete)
        if need_rerank:
            candidates = fused_ranked[: min(rerank_cap, 4)]
            pairs = [(query, f"{u.section_path}\n{u.text[:1400]}") for u in candidates]
            try:
                if reranker_fn is not None:
                    scores = [float(s) for s in reranker_fn(pairs)]
                    trace["reranker_model_id"] = "injected_cross_encoder"
                    trace["reranker_revision"] = "custom"
                elif allow_neural_models:
                    ce = _get_real_minilm_reranker()
                    raw_scores = ce.predict(pairs)
                    scores = [float(s) for s in raw_scores]
                    trace["reranker_model_id"] = MINILM_MODEL_NAME
                    trace["reranker_revision"] = MINILM_MODEL_REVISION
                else:
                    scores = []
                if scores:
                    trace["reranker_triggered"] = True
                    trace["reranker_pairs"] = len(candidates)
                    trace["actual_model_ran"] = (
                        f"{trace['actual_model_ran']}+minilm_reranker"
                        if nomic_ran
                        else "lexical_fts5_bm25+minilm_reranker"
                    )
                    for u, sc in zip(candidates, scores, strict=True):
                        ce_scores[u.unit_id] = sc
                    reranked = sorted(
                        candidates,
                        key=lambda u: (
                            ce_scores[u.unit_id]
                            + 2.0 * _scope_priority_bonus(u, metric_id=metric_id, segment_scope=segment_scope, period_scope=period_scope),
                            -u.order_index,
                        ),
                        reverse=True,
                    )
                    selected = (reranked + [u for u in fused_ranked if u not in reranked])[:context_budget]
            except Exception as exc:
                logger.warning("MiniLM cross-encoder unavailable; retaining fused ranking honestly: %s", exc)
                trace["fallback_used"] = True
                trace["fallback_reason"] = f"minilm_unavailable:{type(exc).__name__}"

    trace["candidate_ids"] = [u.unit_id for u in fused_ranked[: max(context_budget, 8)]]
    trace["stage_scores"] = {
        u.unit_id: {
            "bm25": round(bm25_all.get(u.unit_id, 0.0), 4),
            "nomic_cosine": round(dense_scores[u.unit_id], 4) if u.unit_id in dense_scores else None,
            "fused": round(fused_scores.get(u.unit_id, 0.0), 6),
            "minilm_logit": round(ce_scores[u.unit_id], 4) if u.unit_id in ce_scores else None,
        }
        for u in fused_ranked[: max(context_budget, 8)]
    }
    trace["selected_evidence_ids"] = [u.unit_id for u in selected]
    trace["latency_ms"] = int((time.perf_counter() - started) * 1000)
    return {"selected_units": selected, "trace": trace}


# ==============================================================================
# Backward-compatible M8 helpers (retained so existing M8 tests remain untouched)
# ==============================================================================


@dataclass(frozen=True)
class ScopedMdaPassage:
    passage_id: str
    issuer: str
    accession: str
    form: str
    period: str
    section: str
    text: str
    official_url: str
    content_sha256: str
    is_mda_section: bool


def extract_scoped_mda_passages(
    blocks: list[HtmlEvidenceBlock] | tuple[HtmlEvidenceBlock, ...],
    *,
    issuer: str,
    period: str,
) -> list[ScopedMdaPassage]:
    """Filter official HTML blocks strictly to narrative passages tagged with MD&A section provenance."""
    out: list[ScopedMdaPassage] = []
    for blk in blocks:
        if blk.locator_type != "html_block" or len(blk.text) < 40:
            continue
        is_mda = bool(_MDA_SECTION_RE.search(blk.section_heading))
        out.append(
            ScopedMdaPassage(
                passage_id=blk.block_id,
                issuer=issuer,
                accession=blk.accession,
                form=blk.form,
                period=period,
                section=blk.section_heading,
                text=blk.text,
                official_url=blk.official_url,
                content_sha256=blk.content_sha256,
                is_mda_section=is_mda,
            )
        )
    return out


def _cosine_bow(query_tokens: list[str], doc_tokens: list[str]) -> float:
    if not query_tokens or not doc_tokens:
        return 0.0
    q_counts: dict[str, int] = {}
    for t in query_tokens:
        q_counts[t] = q_counts.get(t, 0) + 1
    d_counts: dict[str, int] = {}
    for t in doc_tokens:
        d_counts[t] = d_counts.get(t, 0) + 1
    dot = sum(q_counts[t] * d_counts.get(t, 0) for t in q_counts)
    if dot == 0:
        return 0.0
    q_norm = math.sqrt(sum(v * v for v in q_counts.values()))
    d_norm = math.sqrt(sum(v * v for v in d_counts.values()))
    return dot / (q_norm * d_norm)


def _fts5_bm25_scores(passages: list[ScopedMdaPassage], query: str) -> dict[str, float]:
    """Run in-memory SQLite FTS5 BM25 strictly over the scoped candidate passages."""
    terms = sorted({t for t in _TOKEN_RE.findall(query.casefold()) if len(t) >= 3})
    if not terms or not passages:
        return {}
    conn = sqlite3.connect(":memory:")
    try:
        conn.execute("CREATE VIRTUAL TABLE mda_fts USING fts5(passage_id UNINDEXED, section, text)")
        conn.executemany(
            "INSERT INTO mda_fts (passage_id, section, text) VALUES (?, ?, ?)",
            [(p.passage_id, p.section, p.text) for p in passages],
        )
        fts_query = " OR ".join(f'"{t}"' for t in terms)
        rows = conn.execute(
            "SELECT passage_id, bm25(mda_fts) AS score FROM mda_fts WHERE mda_fts MATCH ? ORDER BY score ASC",
            (fts_query,),
        ).fetchall()
        return {str(pid): -float(score) for pid, score in rows}
    finally:
        conn.close()


def _passage_has_attributable_driver(passage: ScopedMdaPassage, metric_id: str) -> bool:
    if not passage.is_mda_section:
        return False
    anchor = _MARGIN_ANCHOR_RE.get(metric_id, _MARGIN_ANCHOR_RE["operating_margin"])
    return bool(anchor.search(passage.text) and _CAUSAL_DRIVER_RE.search(passage.text))


def _bounded_driver_rerank_score(
    passage: ScopedMdaPassage,
    *,
    metric_id: str,
    query: str,
    reranker_fn: Callable[[str, str], float] | None = None,
) -> float:
    if reranker_fn is not None:
        return float(reranker_fn(query, passage.text))
    score = 0.0
    if passage.is_mda_section:
        score += 1.0
    if _MARGIN_ANCHOR_RE.get(metric_id, _MARGIN_ANCHOR_RE["operating_margin"]).search(passage.text):
        score += 2.0
    if _CAUSAL_DRIVER_RE.search(passage.text):
        score += 3.0
    return score


def analyze_margin_change_with_mda(
    *,
    issuer: str,
    metric_id: str,
    prior_period: str,
    current_period: str,
    prior_margin: Decimal,
    current_margin: Decimal,
    passages: list[ScopedMdaPassage],
    policy: str = "hybrid_statement_rerank",
    context_budget: int = 3,
    rerank_cap: int = 4,
    reviewer_selected_ids: list[str] | None = None,
    reranker_fn: Callable[[str, str], float] | None = None,
) -> dict[str, Any]:
    """Compute exact Decimal margin change (pp) and retrieve attributable MD&A driver passages under a chosen policy."""
    started = time.perf_counter()
    delta_pp = ((current_margin - prior_margin) * Decimal("100")).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
    prior_pct = (prior_margin * Decimal("100")).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
    curr_pct = (current_margin * Decimal("100")).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
    sign = "+" if delta_pp > 0 else ""
    metric_label = "operating margin" if metric_id == "operating_margin" else "gross margin"
    arithmetic_sentence = (
        f"{issuer}'s {metric_label} changed by {sign}{delta_pp} pp, from {prior_pct}% in {prior_period} "
        f"to {curr_pct}% in {current_period}."
    )

    query = f"{issuer} {metric_label} {current_period} {prior_period} driven by primarily due to mix costs"
    q_tokens = _TOKEN_RE.findall(query.casefold())

    scoped = [p for p in passages if p.issuer == issuer and p.period in {current_period, prior_period}]
    mda_scoped = [p for p in scoped if p.is_mda_section]
    pool = mda_scoped if mda_scoped else scoped

    reranker_pairs = 0
    fts_invoked = False

    if policy == "reviewer_selected":
        wanted = set(reviewer_selected_ids or [])
        selected = [p for p in pool if p.passage_id in wanted][:context_budget]
    else:
        dense_scores = {
            p.passage_id: _cosine_bow(q_tokens, _TOKEN_RE.findall(f"{p.section} {p.text}".casefold()))
            + (0.25 if p.is_mda_section else 0.0)
            for p in pool
        }
        ranked = sorted(pool, key=lambda p: (dense_scores.get(p.passage_id, 0.0), p.passage_id), reverse=True)

        if policy in {"hybrid_statement", "hybrid_statement_rerank"}:
            fts_invoked = True
            bm25 = _fts5_bm25_scores(pool, query)
            max_bm25 = max(bm25.values()) if bm25 else 1.0
            max_bm25 = max_bm25 if max_bm25 > 0 else 1.0
            fused = {
                p.passage_id: 0.55 * dense_scores.get(p.passage_id, 0.0)
                + 0.45 * (bm25.get(p.passage_id, 0.0) / max_bm25)
                for p in pool
            }
            ranked = sorted(pool, key=lambda p: (fused.get(p.passage_id, 0.0), p.passage_id), reverse=True)

        selected = ranked[:context_budget]

        if policy == "hybrid_statement_rerank" and ranked:
            top_has_driver = _passage_has_attributable_driver(ranked[0], metric_id)
            if not top_has_driver:
                candidates = ranked[:rerank_cap]
                reranker_pairs = len(candidates)
                reranked = sorted(
                    candidates,
                    key=lambda p: (
                        _bounded_driver_rerank_score(p, metric_id=metric_id, query=query, reranker_fn=reranker_fn),
                        p.passage_id,
                    ),
                    reverse=True,
                )
                selected = (reranked + [p for p in ranked if p not in reranked])[:context_budget]

    verified_drivers = [p for p in selected if _passage_has_attributable_driver(p, metric_id)]
    if verified_drivers:
        top = verified_drivers[0]
        driver_verified = True
        driver_status = "driver_verified_in_mda"
        explanation = (
            f"{arithmetic_sentence} Management attributes the change in {top.section} "
            f"(Form {top.form}, accession {top.accession}): \"{top.text[:320]}\""
        )
    else:
        driver_verified = False
        driver_status = "driver_not_verified_in_filing"
        explanation = (
            f"{arithmetic_sentence} No attributable management explanation for the {metric_label} driver "
            f"could be verified from the scoped MD&A filing passages."
        )

    return {
        "policy": policy,
        "issuer": issuer,
        "metric_id": metric_id,
        "prior_period": prior_period,
        "current_period": current_period,
        "prior_margin_pct": str(prior_pct),
        "current_margin_pct": str(curr_pct),
        "delta_pp": f"{sign}{delta_pp} pp",
        "arithmetic_verified": True,
        "driver_verified": driver_verified,
        "driver_status": driver_status,
        "summary": explanation,
        "selected_passages": [
            {
                "passage_id": p.passage_id,
                "accession": p.accession,
                "form": p.form,
                "period": p.period,
                "section": p.section,
                "quoted_span": p.text[:320],
                "official_url": p.official_url,
                "content_sha256": p.content_sha256,
                "attributable_driver": _passage_has_attributable_driver(p, metric_id),
            }
            for p in selected
        ],
        "telemetry": {
            "fts_invoked": fts_invoked,
            "reranker_pairs": reranker_pairs,
            "context_budget": context_budget,
            "wall_time_ms": int((time.perf_counter() - started) * 1000),
        },
    }


def compare_margin_rag_arms(
    *,
    issuer: str,
    metric_id: str,
    prior_period: str,
    current_period: str,
    prior_margin: Decimal,
    current_margin: Decimal,
    passages: list[ScopedMdaPassage],
    reviewer_selected_ids: list[str],
    context_budget: int = 3,
    rerank_cap: int = 4,
    reranker_fn: Callable[[str, str], float] | None = None,
) -> dict[str, Any]:
    """Run the 4-arm Research Lab comparison (statement, hybrid, hybrid+bounded rerank, reviewer_selected) on identical inputs."""
    arms: dict[str, dict[str, Any]] = {}
    for arm in ("statement", "hybrid_statement", "hybrid_statement_rerank", "reviewer_selected"):
        arms[arm] = analyze_margin_change_with_mda(
            issuer=issuer,
            metric_id=metric_id,
            prior_period=prior_period,
            current_period=current_period,
            prior_margin=prior_margin,
            current_margin=current_margin,
            passages=passages,
            policy=arm,
            context_budget=context_budget,
            rerank_cap=rerank_cap,
            reviewer_selected_ids=reviewer_selected_ids if arm == "reviewer_selected" else None,
            reranker_fn=reranker_fn,
        )
    reviewer_ok = arms["reviewer_selected"]["driver_verified"]
    stmt_ok = arms["statement"]["driver_verified"]
    hybrid_rr_ok = arms["hybrid_statement_rerank"]["driver_verified"]
    return {
        "schema": "filingscope-mda-rag-comparison-v1",
        "issuer": issuer,
        "metric_id": metric_id,
        "context_budget": context_budget,
        "arms": arms,
        "retrieval_headroom_remaining": bool(reviewer_ok and not stmt_ok),
        "closed_by_hybrid_rerank": bool(reviewer_ok and not stmt_ok and hybrid_rr_ok),
    }
