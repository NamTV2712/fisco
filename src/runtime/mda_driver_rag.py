"""M8.3 & M8.4 Scoped MD&A Driver RAG ("Why did the margin change?") and 4-arm Research Lab comparison.

- Scopes retrieval strictly by (issuer, filing, period, section = MD&A Item 7 / Item 2).
- Uses SQLite FTS5/BM25 + dense/vector scoring and optional bounded MiniLM reranking when
  competing passages leave a required driver evidence gap.
- Always computes exact Decimal margin arithmetic (in percentage points, pp) first.
- Requires an attributable filing passage for any management explanation; if filings
  establish ONLY the numerical change, publishes the arithmetic and explicitly states
  that a driver could not be verified (`driver_not_verified_in_filing`).
- Supports 4 fixed-budget arms on identical corpus/question/verifier:
  `statement`, `hybrid_statement`, `hybrid_statement_rerank`, and `reviewer_selected`.
"""

from __future__ import annotations

import math
import re
import sqlite3
import time
from dataclasses import dataclass
from decimal import Decimal, ROUND_HALF_UP
from typing import Any, Callable

from src.ingestion.sec_html_live import HtmlEvidenceBlock


_MDA_SECTION_RE = re.compile(
    r"\b(?:item\s+(?:2|7)\b|management['’]?s\s+discussion\s+and\s+analysis|md&a|results\s+of\s+operations)\b",
    re.I,
)
_CAUSAL_DRIVER_RE = re.compile(
    r"\b(?:driven\s+by|primarily\s+(?:due\s+to|driven\s+by|reflecting|resulting\s+from|attributable\s+to)|"
    r"due\s+to|reflecting|offset\s+by|partially\s+offset|favorable\s+(?:product\s+)?mix|unfavorable\s+mix|"
    r"lower\s+component\s+costs|higher\s+volume|pricing\s+actions|productivity\s+savings|"
    r"restructuring\s+charges|operating\s+leverage|increased\s+r&d|cost\s+reductions?)\b",
    re.I,
)
_MARGIN_ANCHOR_RE = {
    "operating_margin": re.compile(r"\b(?:operating\s+margin|operating\s+income|income\s+from\s+operations|operating\s+expenses?)\b", re.I),
    "gross_margin": re.compile(r"\b(?:gross\s+margin|gross\s+profit|cost\s+of\s+(?:sales|revenue|goods\s+sold))\b", re.I),
}
_TOKEN_RE = re.compile(r"[a-z0-9]+")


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
        # FTS5 bm25() is lower-is-better (often negative); invert to positive higher-is-better.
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
    # Deterministic fallback scorer used when no local MiniLM weights are injected in unit tests.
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

    # Scope strictly to passages belonging to this issuer and target periods (current + prior)
    scoped = [p for p in passages if p.issuer == issuer and p.period in {current_period, prior_period}]
    mda_scoped = [p for p in scoped if p.is_mda_section]
    pool = mda_scoped if mda_scoped else scoped

    reranker_pairs = 0
    fts_invoked = False

    if policy == "reviewer_selected":
        wanted = set(reviewer_selected_ids or [])
        selected = [p for p in pool if p.passage_id in wanted][:context_budget]
    else:
        # Stage 1: Section/statement-aware dense-style similarity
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

        # Bounded reranker triggers ONLY if top-1 leaves a driver evidence gap!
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
