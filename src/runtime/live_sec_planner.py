"""Typed bilingual query planner and stable evidence fingerprinting for Live SEC (M6)."""

from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass
from datetime import date
from typing import Any

from src.ingestion.company_facts import (
    ORIGINAL_REPORTING_EN_VI_RE,
    REVISED_REPORTING_EN_VI_RE,
    RevisionPolicy,
    normalize_currency,
    requested_currencies,
)
from src.retrieval.canonical_json import canonical_json_bytes


# Canonical metric catalog supporting M6 + M7 8-KPI peer grid (EN + VI paraphrases).
# Ordered longest/most-specific first so compound metrics never double-match bare sub-phrases.
METRIC_SPECS: tuple[tuple[str, str, str, re.Pattern[str]], ...] = (
    (
        "yoy_revenue_growth",
        "year-over-year revenue growth",
        "tăng trưởng doanh thu theo năm",
        re.compile(
            r"\b(?:yoy|year[- ]over[- ]year)\s+(?:revenue|net\s+sales|sales)\s+growth\b|"
            r"\b(?:revenue|sales)\s+(?:yoy|year[- ]over[- ]year)\s+growth\b|"
            r"\btăng\s+trưởng\s+doanh\s+thu(?:\s+(?:so\s+với\s+cùng\s+kỳ|theo\s+năm|yoy))?\b",
            re.I,
        ),
    ),
    (
        "operating_margin",
        "operating margin",
        "biên lợi nhuận hoạt động",
        re.compile(
            r"\boperating\s+(?:income\s+)?margin\b|"
            r"\bbiên\s+lợi\s+nhuận\s+hoạt\s+động\b",
            re.I,
        ),
    ),
    (
        "gross_margin",
        "gross margin",
        "biên lợi nhuận gộp",
        re.compile(
            r"\bgross\s+(?:profit\s+)?margin\b|"
            r"\bbiên\s+lợi\s+nhuận\s+gộp\b",
            re.I,
        ),
    ),
    (
        "operating_cash_flow",
        "operating cash flow",
        "dòng tiền hoạt động",
        re.compile(
            r"\b(?:operating\s+cash\s+flow|cash\s+flow\s+from\s+operations|cash\s+provided\s+by\s+operating\s+activities)\b|"
            r"\bdòng\s+tiền\s+(?:từ\s+hoạt\s+động\s+kinh\s+doanh|hoạt\s+động)\b",
            re.I,
        ),
    ),
    (
        "cost_of_revenue",
        "cost of revenue",
        "giá vốn hàng bán",
        re.compile(
            r"\b(?:cost\s+of\s+(?:revenue|goods\s+sold|sales)|cogs)\b|"
            r"\bgiá\s+vốn(?:\s+hàng\s+bán)?\b",
            re.I,
        ),
    ),
    (
        "operating_income",
        "operating income",
        "lợi nhuận hoạt động",
        re.compile(
            r"\b(?:operating\s+income|income\s+from\s+operations|operating\s+profit)\b|"
            r"\blợi\s+nhuận\s+hoạt\s+động\b",
            re.I,
        ),
    ),
    (
        "total_assets",
        "total assets",
        "tổng tài sản",
        re.compile(r"\b(?:total\s+assets|tổng\s+tài\s+sản)\b", re.I),
    ),
    (
        "total_liabilities",
        "total liabilities",
        "tổng nợ phải trả",
        re.compile(r"\b(?:total\s+liabilities|tổng\s+nợ\s+phải\s+trả)\b", re.I),
    ),
    (
        "cash_and_equivalents",
        "cash and cash equivalents",
        "tiền và tương đương tiền",
        re.compile(r"\b(?:cash\s+and\s+(?:cash\s+)?equivalents|tiền\s+và\s+tương\s+đương\s+tiền)\b", re.I),
    ),
    (
        "current_assets",
        "current assets",
        "tài sản ngắn hạn",
        re.compile(r"\b(?:current\s+assets|tài\s+sản\s+ngắn\s+hạn)\b", re.I),
    ),
    (
        "current_liabilities",
        "current liabilities",
        "nợ ngắn hạn",
        re.compile(r"\b(?:current\s+liabilities|nợ\s+ngắn\s+hạn)\b", re.I),
    ),
    (
        "stockholders_equity",
        "stockholders' equity",
        "vốn chủ sở hữu",
        re.compile(r"\b(?:stockholders['’]?\s+equity|shareholders['’]?\s+equity|vốn\s+chủ\s+sở\s+hữu)\b", re.I),
    ),
    (
        "net_income",
        "net income",
        "lợi nhuận ròng",
        re.compile(r"\b(?:net\s+income|net\s+earnings|lợi\s+nhuận\s+(?:ròng|thuần))\b", re.I),
    ),
    (
        "quick_ratio",
        "quick ratio",
        "hệ số thanh toán nhanh",
        re.compile(r"\b(?:quick\s+ratio|acid[- ]test\s+ratio)\b|(?<!\w)hệ\s+số\s+thanh\s+toán\s+nhanh(?!\w)", re.I),
    ),
    (
        "free_cash_flow",
        "free cash flow",
        "dòng tiền tự do",
        re.compile(r"\b(?:free\s+cash\s+flow|fcf)\b|(?<!\w)dòng\s+tiền\s+tự\s+do(?!\w)", re.I),
    ),
    (
        "capital_expenditures",
        "capital expenditures",
        "chi phí vốn",
        re.compile(r"\b(?:capital\s+expenditures?|capex|chi\s+phí\s+vốn)\b", re.I),
    ),
    (
        "revenue",
        "revenue",
        "doanh thu",
        re.compile(r"\b(?:total\s+revenues?|net\s+sales|revenues?|doanh\s+thu)\b", re.I),
    ),
)

METRIC_LABELS: dict[str, tuple[str, str]] = {
    mid: (en, vi) for mid, en, vi, _ in METRIC_SPECS
}

DERIVED_METRICS = frozenset({"gross_margin", "operating_margin", "yoy_revenue_growth", "free_cash_flow", "quick_ratio"})

_COMPARE_RE = re.compile(
    r"\b(?:compare|comparison|versus|vs\.?|between|so\s+sánh|đối\s+chiếu)\b",
    re.I,
)
_LATEST_EN_RE = re.compile(r"\b(?:latest|most\s+recent|current|newest)\b", re.I)
_LATEST_VI_RE = re.compile(r"\b(?:mới\s+nhất|gần\s+nhất|hiện\s+tại)\b", re.I)
_AS_ORIGINALLY_RE = ORIGINAL_REPORTING_EN_VI_RE
_REVISED_LATEST_RE = REVISED_REPORTING_EN_VI_RE
_CREDIT_FACILITY_RE = re.compile(
    r"\b(?:credit\s+facilit(?:y|ies)|credit\s+agreement|revolving\s+credit|hạn\s+mức\s+tín\s+dụng)\b",
    re.I,
)

# Explicit period patterns (EN + VI)
_QUARTER_FY_EN_RE = re.compile(
    r"\bQ([1-4])\s*(YTD\s+)?(?:FY\s*|fiscal\s+(?:year\s+)?)?((?:19|20)\d{2})\b",
    re.I,
)
_FY_QUARTER_EN_RE = re.compile(
    r"\b(?:FY\s*|fiscal\s+(?:year\s+)?)((?:19|20)\d{2})\s+Q([1-4])(\s+YTD)?\b",
    re.I,
)
_QUARTER_VI_RE = re.compile(
    r"\bquý\s*([1-4])\s*(?:(lũy\s+kế|ytd)\s+)?(?:năm\s+tài\s+chính\s+|fy\s*|năm\s+)?((?:19|20)\d{2})\b",
    re.I,
)
_FY_EN_RE = re.compile(
    r"\b(?:FY\s*|fiscal\s+year\s+)((?:19|20)\d{2})\b",
    re.I,
)
_FY_VI_RE = re.compile(
    r"\bnăm\s+tài\s+chính\s+((?:19|20)\d{2})\b",
    re.I,
)

# Common issuer aliases that map unambiguously to SEC tickers
_KNOWN_ISSUER_ALIASES: tuple[tuple[re.Pattern[str], str], ...] = (
    (re.compile(r"\bcisco(?:\s+systems(?:,\s*inc\.?)?)?\b|\bCSCO\b", re.I), "CSCO"),
    (re.compile(r"\bpepsico(?:,\s*inc\.?)?\b|\bPEP\b", re.I), "PEP"),
    (re.compile(r"\bprocter\s*(?:&|and)\s*gamble\b|\bP&G\b", re.I), "PG"),
    (re.compile(r"\bperformance\s+food\s+group\b|\bPFGC\b", re.I), "PFGC"),
    (re.compile(r"\bapple(?:\s+inc\.?)?\b|\bAAPL\b", re.I), "AAPL"),
    (re.compile(r"\bmicrosoft(?:\s+corp(?:oration)?)?\b|\bMSFT\b", re.I), "MSFT"),
)

_NON_ISSUER_WORDS = frozenset({
    "what", "how", "when", "where", "which", "who", "did", "does", "were", "was", "is", "are",
    "compare", "comparison", "between", "versus", "vs", "and", "or", "for", "of", "in", "on", "to", "from",
    "the", "its", "their", "sec", "edgar", "form", "item", "fy", "q1", "q2", "q3", "q4", "ytd",
    "usd", "eur", "gbp", "jpy", "cad", "aud", "chf", "cny", "inr",
    "revenue", "revenues", "sales", "operating", "margin", "income", "gross", "profit", "cost",
    "assets", "total", "cash", "flow", "latest", "reported", "fiscal", "year", "quarter",
    "may", "june", "july", "april", "march", "january", "february", "august", "september",
    "october", "november", "december",
    "so", "sánh", "doanh", "thu", "lợi", "nhuận", "biên", "hoạt", "động", "quý", "năm", "tài", "chính", "của", "và",
})

_NON_ISSUER_TOKEN_RE = re.compile(
    r"\b(?:revenue|revenues|operating|margin|gross|assets|liabilities|equity|income|cash|flow|"
    r"cost|sales|growth|latest|reported|fiscal|quarter|year|compare|versus|vs|for|in|on|during|"
    r"doanh|thu|lợi|nhuận|biên|quý|năm|tài|chính|trong)\b",
    re.I,
)


@dataclass(frozen=True)
class LiveSecPeriodSpec:
    mode: str  # "explicit" | "latest" | "unspecified"
    fiscal_period: str | None = None  # e.g. "Q2 FY2025", "Q2 YTD FY2025", "FY2025"
    quarter: str | None = None
    year: int | None = None
    year_to_date: bool = False

    def to_dict(self) -> dict[str, Any]:
        return {
            "mode": self.mode,
            "fiscal_period": self.fiscal_period,
            "quarter": self.quarter,
            "year": self.year,
            "year_to_date": self.year_to_date,
        }


@dataclass(frozen=True)
class LiveSecCellPlan:
    cell_id: str
    issuer_query: str
    cik: str | None
    ticker: str | None
    company: str | None
    metric_id: str
    metric_label_en: str
    metric_label_vi: str
    period: LiveSecPeriodSpec
    requested_currency: str | None
    revision_policy: str  # "AS_REPORTED" | "LATEST"
    entity_status: str = "resolved"  # "resolved" | "missing" | "ambiguous" | "reserved"
    entity_reason: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "cell_id": self.cell_id,
            "issuer_query": self.issuer_query,
            "cik": self.cik,
            "ticker": self.ticker,
            "company": self.company,
            "metric_id": self.metric_id,
            "period": self.period.to_dict(),
            "requested_currency": self.requested_currency,
            "revision_policy": self.revision_policy,
            "entity_status": self.entity_status,
            "entity_reason": self.entity_reason,
        }


@dataclass(frozen=True)
class LiveSecPlan:
    operation: str  # "lookup" | "compare" | "disclosure_credit_facility" | "unsupported"
    entities: tuple[str, ...]
    metrics: tuple[str, ...]
    periods: tuple[LiveSecPeriodSpec, ...]
    requested_currency: str | None
    reporting_basis: str  # "as_originally_reported" | "latest_known_by_cutoff"
    knowledge_as_of: str
    required_cells: tuple[LiveSecCellPlan, ...]
    unresolved_entities: tuple[str, ...] = ()

    def to_canonical_dict(self) -> dict[str, Any]:
        """Language-independent canonical plan dictionary (EN and VI paraphrases produce identical output)."""
        return {
            "schema": "filingscope-live-sec-plan-v1",
            "operation": self.operation,
            "entities": list(self.entities),
            "metrics": list(self.metrics),
            "periods": [p.to_dict() for p in self.periods],
            "requested_currency": self.requested_currency,
            "reporting_basis": self.reporting_basis,
            "knowledge_as_of": self.knowledge_as_of,
            "required_cells": [c.to_dict() for c in self.required_cells],
            "unresolved_entities": list(self.unresolved_entities),
        }

    def plan_sha256(self) -> str:
        return f"sha256:{hashlib.sha256(canonical_json_bytes(self.to_canonical_dict())).hexdigest()}"


def extract_metrics_from_question(question: str) -> tuple[str, ...]:
    """Extract all requested canonical metric IDs without substring double-matching."""
    masked = question
    found: list[str] = []
    for metric_id, _en, _vi, pat in METRIC_SPECS:
        matches = list(pat.finditer(masked))
        if not matches:
            continue
        found.append(metric_id)
        # Replace matched spans with spaces so compound phrases (e.g. "operating margin",
        # "cost of revenue", "yoy revenue growth") do not spuriously trigger sub-metrics.
        chars = list(masked)
        for m in matches:
            for idx in range(m.start(), m.end()):
                chars[idx] = " "
        masked = "".join(chars)
    return tuple(sorted(dict.fromkeys(found)))


def extract_periods_from_question(question: str) -> tuple[LiveSecPeriodSpec, ...]:
    """Extract explicit fiscal periods in EN/VI, or return latest/unspecified spec."""
    found: list[LiveSecPeriodSpec] = []
    seen: set[str] = set()
    masked = question

    def _add(quarter: str | None, year: int, ytd: bool) -> None:
        label = f"{quarter} {'YTD ' if ytd else ''}FY{year}" if quarter else f"FY{year}"
        if label not in seen:
            seen.add(label)
            found.append(
                LiveSecPeriodSpec(
                    mode="explicit",
                    fiscal_period=label,
                    quarter=quarter,
                    year=year,
                    year_to_date=ytd,
                )
            )

    for m in _QUARTER_FY_EN_RE.finditer(masked):
        _add(f"Q{m.group(1)}", int(m.group(3)), bool(m.group(2)))
    masked = _QUARTER_FY_EN_RE.sub(" ", masked)

    for m in _FY_QUARTER_EN_RE.finditer(masked):
        _add(f"Q{m.group(2)}", int(m.group(1)), bool(m.group(3)))
    masked = _FY_QUARTER_EN_RE.sub(" ", masked)

    for m in _QUARTER_VI_RE.finditer(masked):
        _add(f"Q{m.group(1)}", int(m.group(3)), bool(m.group(2)))
    masked = _QUARTER_VI_RE.sub(" ", masked)

    for m in _FY_EN_RE.finditer(masked):
        _add(None, int(m.group(1)), False)
    masked = _FY_EN_RE.sub(" ", masked)

    for m in _FY_VI_RE.finditer(masked):
        _add(None, int(m.group(1)), False)

    if found:
        # Canonical order by (year, quarter, ytd) so EN/VI paraphrases produce identical plans.
        found.sort(key=lambda p: (p.year or 0, p.quarter or "FY", p.year_to_date))
        return tuple(found)

    if _LATEST_EN_RE.search(question) or _LATEST_VI_RE.search(question):
        return (LiveSecPeriodSpec(mode="latest"),)

    return (LiveSecPeriodSpec(mode="unspecified"),)


def extract_requested_currency(question: str) -> str | None:
    """Detect explicit requested reporting currency (e.g. EUR, GBP, USD) in EN/VI."""
    codes = set(requested_currencies(question))
    if re.search(r"\b(?:bằng|theo|đơn\s+vị)\s*(?:eur|euro)\b|\bin\s+euros?\b", question, re.I):
        codes.add("EUR")
    if re.search(r"\b(?:bằng|theo|đơn\s+vị)\s*(?:gbp|bảng\s+anh)\b|\bin\s+pounds?\b", question, re.I):
        codes.add("GBP")
    if re.search(r"\b(?:bằng|theo|đơn\s+vị)\s*(?:jpy|yên)\b|\bin\s+yen\b", question, re.I):
        codes.add("JPY")
    if re.search(r"\b(?:bằng|theo|đơn\s+vị)\s*(?:usd|đô\s+la)\b|\bin\s+(?:us\s+)?dollars?\b", question, re.I):
        codes.add("USD")
    if not codes:
        return None
    if len(codes) == 1:
        return next(iter(codes))
    # Prefer non-USD explicit currency if user asks to report in a foreign currency.
    non_usd = sorted(c for c in codes if c != "USD")
    return non_usd[0] if non_usd else "USD"


def extract_entity_candidates(question: str) -> tuple[str, ...]:
    """Extract ALL candidate issuer mentions in a question (supports multi-issuer comparisons & missing peers)."""
    candidates: list[str] = []
    matched_spans: list[tuple[int, int]] = []

    def _overlaps(start: int, end: int) -> bool:
        return any(not (end <= s or start >= e) for s, e in matched_spans)

    # 1. Explicit CIKs
    for m in re.finditer(r"\bCIK\s*0*(\d{1,10})\b", question, re.I):
        candidates.append(m.group(1).zfill(10))
        matched_spans.append((m.start(), m.end()))

    # 2. Parenthesized tickers e.g. (CSCO), (PEP)
    for m in re.finditer(r"\(([A-Z]{1,5})\)", question):
        tok = m.group(1)
        if tok.casefold() not in _NON_ISSUER_WORDS and normalize_currency(tok) is None:
            candidates.append(tok)
            matched_spans.append((m.start(), m.end()))

    # 3. Known common issuer aliases (extract ALL matches, never stopping at first!)
    for pat, ticker in _KNOWN_ISSUER_ALIASES:
        for m in pat.finditer(question):
            if not _overlaps(m.start(), m.end()):
                candidates.append(ticker)
                matched_spans.append((m.start(), m.end()))

    # 4. Comparison pairs: "Compare X and Y", "X vs Y", "So sánh ... của X và Y"
    comp_patterns = (
        re.compile(
            r"\b(?i:compare|between|so\s+sánh(?:\s+[^?.:,;]{1,80}?\s+của)?)\s+"
            r"(?P<a>[A-Z][A-Za-z0-9&.-]*(?:\s+[A-Z][A-Za-z0-9&.-]*){0,2})\s+"
            r"(?i:and|vs\.?|versus|và|với)\s+"
            r"(?P<b>[A-Z][A-Za-z0-9&.-]*(?:\s+[A-Z][A-Za-z0-9&.-]*){0,2})\b"
        ),
        re.compile(
            r"\b(?P<a>[A-Z][A-Za-z0-9&.-]*(?:\s+[A-Z][A-Za-z0-9&.-]*){0,2})\s+"
            r"(?i:vs\.?|versus)\s+"
            r"(?P<b>[A-Z][A-Za-z0-9&.-]*(?:\s+[A-Z][A-Za-z0-9&.-]*){0,2})\b"
        ),
    )
    for cpat in comp_patterns:
        for m in cpat.finditer(question):
            for grp in ("a", "b"):
                start, end = m.span(grp)
                if _overlaps(start, end):
                    continue
                raw = _trim_entity_phrase(m.group(grp))
                if raw:
                    candidates.append(raw)
                    matched_spans.append((start, end))

    # 5. Possessive entities e.g. "Apple's", "Delta's", "MissingPeer's"
    for m in re.finditer(r"\b([A-Z][A-Za-z0-9&.-]*(?:\s+[A-Z][A-Za-z0-9&.-]*){0,3})(?:'s|’s)\b", question):
        if _overlaps(m.start(1), m.end(1)):
            continue
        raw = _trim_entity_phrase(m.group(1))
        if raw:
            candidates.append(raw)
            matched_spans.append((m.start(1), m.end(1)))

    # 6. Prepositional entities: "for <Company>", "of <Company>", "của <Company>", "did <Company>"
    for m in re.finditer(
        r"\b(?:for|of|did|does|của)\s+([A-Z][A-Za-z0-9&.-]*(?:\s+[A-Z][A-Za-z0-9&.-]*){0,3})\b",
        question,
    ):
        if _overlaps(m.start(1), m.end(1)):
            continue
        raw = _trim_entity_phrase(m.group(1))
        if raw:
            candidates.append(raw)
            matched_spans.append((m.start(1), m.end(1)))

    # Deduplicate preserving order
    deduped: list[str] = []
    seen_cf: set[str] = set()
    for c in candidates:
        key = c.casefold()
        if key not in seen_cf:
            seen_cf.add(key)
            deduped.append(c)
    return tuple(deduped)


def _trim_entity_phrase(raw: str) -> str | None:
    cleaned = raw.strip(" ,.;:?()[]'\"’")
    if not cleaned:
        return None
    # Strip trailing metric/period words accidentally captured after company name.
    tokens = cleaned.split()
    kept: list[str] = []
    for tok in tokens:
        low = tok.casefold().strip(".,;:")
        if low in _NON_ISSUER_WORDS or _NON_ISSUER_TOKEN_RE.fullmatch(low):
            break
        if re.fullmatch(r"(?:FY|Q[1-4])?\d{2,4}", tok, re.I):
            break
        kept.append(tok)
    if not kept:
        return None
    out = " ".join(kept)
    if out.casefold() in _NON_ISSUER_WORDS or normalize_currency(out) is not None:
        return None
    return out


def detect_reporting_basis(question: str) -> tuple[str, RevisionPolicy]:
    if _AS_ORIGINALLY_RE.search(question) and not _REVISED_LATEST_RE.search(question):
        return "as_originally_reported", RevisionPolicy.AS_REPORTED
    return "latest_known_by_cutoff", RevisionPolicy.LATEST


def is_comparison_question(question: str, entity_count: int) -> bool:
    return entity_count > 1 or bool(_COMPARE_RE.search(question))


def is_credit_facility_question(question: str) -> bool:
    return bool(_CREDIT_FACILITY_RE.search(question))


def strip_volatile_source_fields(source: dict[str, Any]) -> dict[str, Any]:
    """Return an evidence-only copy of a source dict with volatile telemetry fields removed."""
    return {k: v for k, v in source.items() if k not in {"checked_at"}}


def compute_rendered_digest(
    *,
    rendered_text: str,
    evidence_fingerprint: str,
    metadata: dict[str, Any] | None = None,
) -> str:
    """Compute a separate SHA-256 digest over rendered prose/briefs bound to an evidence fingerprint."""
    payload = {
        "schema": "filingscope-rendered-digest-v1",
        "evidence_fingerprint": evidence_fingerprint,
        "rendered_text": rendered_text,
        "metadata": metadata or {},
    }
    return f"sha256:{hashlib.sha256(canonical_json_bytes(payload)).hexdigest()}"


def compute_evidence_fingerprint(
    *,
    status: str,
    plan: dict[str, Any] | None,
    answer: str = "",
    cells: list[dict[str, Any]],
    sources: list[dict[str, Any]],
    knowledge_as_of: str,
    policy: str,
    revision_policy: str | None = None,
) -> str:
    """Compute a language-independent SHA-256 fingerprint strictly over normalized facts, plan, and citations.

    Excludes wall_time_ms, cache telemetry, and localized rendered prose (`answer`) so equivalent
    English and Vietnamese queries over the same normalized evidence yield identical fingerprints.
    Use `compute_rendered_digest(...)` when binding approvals to a specific rendered brief.
    """
    _ = answer  # Accepted for signature backward compatibility; deliberately excluded from evidence hash.
    source_hashes = sorted(
        {
            str(s.get("content_sha256"))
            for s in sources
            if isinstance(s.get("content_sha256"), str) and s.get("content_sha256")
        }
    )
    payload = {
        "schema": "filingscope-evidence-fingerprint-v2",
        "status": status,
        "policy": policy,
        "revision_policy": revision_policy,
        "knowledge_as_of": knowledge_as_of,
        "plan": plan,
        "cells": cells,
        "sources": [strip_volatile_source_fields(s) for s in sources],
        "source_hashes": source_hashes,
    }
    return f"sha256:{hashlib.sha256(canonical_json_bytes(payload)).hexdigest()}"
