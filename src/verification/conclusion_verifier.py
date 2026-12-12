"""Shared post-render conclusion verifier & unified disposition contract (Commit 2).

Enforces identical VERIFIED / PARTIAL / ABSTAIN / UNSUPPORTED semantics across
both deterministic and Evidence-Gated Open-QA execution paths, while keeping
analyst approval strictly separate.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from decimal import Decimal, DecimalException, InvalidOperation
from typing import Any, Sequence

from src.verification.models import ResponseDisposition

_YEAR_RE = re.compile(r"(?<![\w,$€£])(?:(?i:FY)\s*)?(20\d{2})(?!\d|[.,]\d|\s*(?i:%|million\b|billion\b))")
_SIGNED_NUM_RE = re.compile(r"(?<![A-Za-z0-9])(\(\s*\d[\d,]*(?:\.\d+)?\s*\)|[+-]\s*\$?\s*\d[\d,]*(?:\.\d+)?|\$?\s*\d[\d,]*(?:\.\d+)?)\s*%?")

_NEGATIVE_CONTEXT_RE = re.compile(
    r"\b(?:negative|loss|net\s+loss|deficit|decline[ds]?|declining|decrease[ds]?|decreasing|"
    r"drop(?:ped|s)?|fell|fall(?:ing)?|contraction|contracted|down|outflow|expense|minus|below\s+zero|"
    r"giảm|âm|lỗ|suy\s+giảm|thâm\s+hụt)\b",
    re.IGNORECASE,
)
_POSITIVE_INCOME_CONTEXT_RE = re.compile(
    r"\b(?:net\s+income|profit|gain|surplus|positive|increase[ds]?|grew|growth|up|inflow|lãi|tăng)\b",
    re.IGNORECASE,
)
_ABSENT_YEAR_DISCLAIMER_RE = re.compile(
    r"\b(?:not\s+(?:reported|disclosed|available|provided|present|found)|no\s+data|missing|absent|unavailable|chưa\s+có|không\s+có)\b",
    re.IGNORECASE,
)

_SUBREGION_QUERY_RE = re.compile(
    r"\b(?:u\.?s\.?\s+only|united\s+states|domestic|international|trinidad|china|oman|australia|"
    r"delaware\s+basin|eagle\s+ford|permian|bakken|powder\s+river|anadarko|emea|americas|apjc|"
    r"riêng\s+hoa\s+kỳ|tại\s+mỹ|khu\s+vực|phân\s+khúc|by\s+region|geographic\s+segment)\b",
    re.IGNORECASE,
)
_SUBREGION_ROW_RE = re.compile(
    r"\b(?:united\s+states|u\.?s\.?\s+(?:crude|natural|ngl|total|production|volumes|operations)|"
    r"trinidad|other\s+international|international\s+operations)\b",
    re.IGNORECASE,
)
_CONSOLIDATED_TOTAL_ROW_RE = re.compile(
    r"(?:^|\n|\||\s)(?:total(?:\s+company|\s+consolidated|\s+production|\s+volumes|\s+eog|\s+revenues)?\s*(?:\||\$|\d)|consolidated\s+total\b)",
    re.IGNORECASE,
)

_REALIZED_PRICE_QUERY_RE = re.compile(
    r"\b(?:avg\.?|average|net\s+avg\.?|realized)\s+price\s*(?:received|per\s+(?:boe|bbl|mcf))?|"
    r"\bprice\s+received\s+in\s+\$/?boe\b",
    re.IGNORECASE,
)
_TOTAL_REV_QUERY_RE = re.compile(
    r"\b(?:total\s+(?:operating\s+)?revenues?|top[- ]?line\s+revenue|doanh\s+thu\s+tổng|tổng\s+doanh\s+thu)\b",
    re.IGNORECASE,
)
_TOTAL_OP_REV_CLAIM_RE = re.compile(
    r"\btotal\s+operating\s+revenues?\b|\btotal\s+revenues?\b",
    re.IGNORECASE,
)

_CCC_QUERY_RE = re.compile(r"\b(?:ccc|cash\s+conversion\s+cycle)\b", re.IGNORECASE)
_PROXY_ALLOWED_QUERY_RE = re.compile(r"\b(?:proxy|using\s+(?:total\s+)?operating\s+expenses|opex\s+proxy)\b", re.IGNORECASE)
_OPEX_AS_COGS_CLAIM_RE = re.compile(
    r"\bcogs\s+proxy\b|\boperating\s+expenses?\s*\(?\s*cogs\s+proxy\b|\boperating\s+expenses?\s+as\s+(?:a\s+)?cogs\b",
    re.IGNORECASE,
)

_INTEREST_COV_QUERY_RE = re.compile(r"\binterest\s+coverage\b", re.IGNORECASE)
_NET_FINANCING_QUERY_RE = re.compile(r"\bnet\s+(?:financing|interest)\b", re.IGNORECASE)
_NET_FINANCING_CLAIM_RE = re.compile(r"\b(?:net\s+financing\s+costs?|financing\s+costs?,?\s*net)\b", re.IGNORECASE)
_GROSS_INTEREST_SOURCE_RE = re.compile(
    r"\b(?:gross\s+interest|interest\s+incurred|interest\s+expense\s+(?:before|excluding)|"
    r"interest\s+on\s+debt|interest\s+expense\s*[\|\s:\$]*\d)",
    re.IGNORECASE,
)

_CAUSAL_SPLIT_RE = re.compile(
    r"\b(?:driven\s+(?:mainly|primarily|largely)?\s*by|because\s+of|because|due\s+to|caused\s+by|"
    r"attributable\s+to|resulting\s+from|stemming\s+from|primarily\s+from|reflecting|"
    r"do\s+tác\s+động\s+của|bởi\s+vì|nguyên\s+nhân\s+do)\b",
    re.IGNORECASE,
)
_CAUSAL_FORWARD_RE = re.compile(
    r"\b(?:led\s+to|contributed\s+to|drove|caused|resulted\s+in|dẫn\s+đến)\b",
    re.IGNORECASE,
)
_SOURCE_EXPLANATORY_CUE_RE = re.compile(
    r"\b(?:due\s+to|driven|attributable|because|result\s+of|resulting|reflecting|primarily|"
    r"mainly|partially\s+offset|contributed|impact(?:ed)?|pressure|higher|lower|increased|decreased|"
    r"rose|fell|declined|grew|gain\s+on|loss\s+on|impairment|inflation|do\s+|vì\s+|nhờ\s+|nguyên\s+nhân)\b",
    re.IGNORECASE,
)

_CAUSAL_STOPWORDS = frozenset(
    {
        "this", "that", "these", "those", "with", "from", "into", "over", "under", "about", "roughly",
        "approximately", "mainly", "primarily", "largely", "mostly", "also", "were", "was", "been",
        "have", "has", "had", "their", "company", "fiscal", "year", "years", "million", "billion",
        "thousand", "percent", "percentage", "points", "total", "change", "changed", "decline",
        "declined", "decrease", "decreased", "increase", "increased", "higher", "lower", "rose",
        "fell", "margin", "income", "revenue", "revenues", "operating", "period", "ended", "december",
        "reported", "based", "compared", "versus", "during", "between", "which", "while", "where",
        "when", "than", "both", "such", "other", "more", "less", "some", "most", "very", "well",
    }
)


@dataclass(frozen=True)
class PostRenderFinding:
    code: str
    severity: str  # "critical" | "warning"
    detail: str
    claim_index: int | None = None


@dataclass(frozen=True)
class PostRenderClaimInput:
    statement: str
    verbatim_quote: str
    full_page_text: str
    document_id: str
    page_1based: int
    fiscal_period: str | None = None
    formula: str | None = None
    calc_result: Decimal | None = None
    scope_label: str | None = None
    operands: tuple[str, ...] = ()


@dataclass(frozen=True)
class PostRenderAuditResult:
    findings: tuple[PostRenderFinding, ...]
    rejected_claim_indices: tuple[int, ...]
    safe_summary: str
    stripped_summary_sentences: tuple[str, ...]
    missing_requirements: tuple[str, ...]

    @property
    def has_critical_defect(self) -> bool:
        return any(f.severity == "critical" for f in self.findings)

    @property
    def reason_codes(self) -> tuple[str, ...]:
        return tuple(dict.fromkeys(f.code for f in self.findings))


def _parse_signed_numbers(text: str) -> list[tuple[Decimal, bool]]:
    """Return list of (signed_decimal, explicitly_negative) tokens found in text."""
    out: list[tuple[Decimal, bool]] = []
    for m in _SIGNED_NUM_RE.finditer(text or ""):
        raw = m.group(1).strip()
        is_paren = raw.startswith("(") and raw.endswith(")")
        is_minus = raw.startswith("-")
        core = raw.strip("()+- $").replace(",", "")
        if not core:
            continue
        try:
            val = Decimal(core)
        except (InvalidOperation, DecimalException):
            continue
        if is_paren or is_minus:
            out.append((-abs(val), True))
        else:
            out.append((abs(val), False))
    return out


def _matches_magnitude(a: Decimal, b: Decimal, *, rel_tol: Decimal = Decimal("0.02"), abs_tol: Decimal = Decimal("0.05")) -> bool:
    if a == 0 and b == 0:
        return True
    for mult in (Decimal("1"), Decimal("100"), Decimal("0.01"), Decimal("1000"), Decimal("0.001")):
        scaled = abs(b) * mult
        if abs(abs(a) - scaled) <= max(abs_tol, scaled * rel_tol):
            return True
    return False


def _check_sign_consistency(claim: PostRenderClaimInput, idx: int) -> list[PostRenderFinding]:
    findings: list[PostRenderFinding] = []
    stmt = claim.statement or ""
    stmt_nums = _parse_signed_numbers(stmt)
    has_neg_words = bool(_NEGATIVE_CONTEXT_RE.search(stmt))
    has_pos_words = bool(_POSITIVE_INCOME_CONTEXT_RE.search(stmt))

    # 1. Calculated result sign check
    if claim.calc_result is not None and claim.calc_result != 0:
        res = claim.calc_result
        matching = [tok for tok in stmt_nums if _matches_magnitude(tok[0], res)]
        if res < 0 and matching:
            any_neg_tok = any(is_neg for _, is_neg in matching)
            if not any_neg_tok and not has_neg_words:
                findings.append(
                    PostRenderFinding(
                        code="post_render_sign_mismatch",
                        severity="critical",
                        detail=f"Calculated result is negative ({res}) but rendered claim states positive magnitude without negative semantics.",
                        claim_index=idx,
                    )
                )
        elif res > 0 and matching:
            # Explicit negative sign on a strictly positive computed result (excluding percentage-change wording)
            all_explicit_neg = all(is_neg for _, is_neg in matching)
            if all_explicit_neg:
                findings.append(
                    PostRenderFinding(
                        code="post_render_sign_mismatch",
                        severity="critical",
                        detail=f"Calculated result is positive ({res}) but rendered claim displays explicit negative sign.",
                        claim_index=idx,
                    )
                )

    # 2. Factual verbatim quote sign check (skip calculated claims where formula handles signs)
    if claim.calc_result is None and claim.verbatim_quote:
        q_nums = _parse_signed_numbers(claim.verbatim_quote)
        q_has_neg_word = bool(_NEGATIVE_CONTEXT_RE.search(claim.verbatim_quote))
        for q_val, q_is_neg in q_nums:
            if q_val == 0:
                continue
            # Skip years 1900-2035
            if q_val == q_val.to_integral_value() and Decimal(1900) <= abs(q_val) <= Decimal(2035):
                continue
            stmt_matches = [tok for tok in stmt_nums if _matches_magnitude(tok[0], q_val, rel_tol=Decimal("0.01"), abs_tol=Decimal("0.02"))]
            if not stmt_matches:
                continue
            if q_is_neg:
                any_stmt_neg = any(is_neg for _, is_neg in stmt_matches)
                # Quote has explicit negative (e.g., $(150) or -$150), statement claims positive income/profit/gain with no negative word!
                if not any_stmt_neg and not has_neg_words and (has_pos_words or "+" in stmt):
                    findings.append(
                        PostRenderFinding(
                            code="post_render_sign_mismatch",
                            severity="critical",
                            detail=f"Source quote has negative value ({q_val}) but claim renders it positively without loss/negative qualifier.",
                            claim_index=idx,
                        )
                    )
                    break
            elif not q_has_neg_word:
                # Quote has strictly positive value with no loss wording, statement flips it to explicit negative!
                all_stmt_neg = all(is_neg for _, is_neg in stmt_matches)
                if all_stmt_neg:
                    findings.append(
                        PostRenderFinding(
                            code="post_render_sign_mismatch",
                            severity="critical",
                            detail=f"Source quote has positive value ({q_val}) but claim renders explicit negative sign.",
                            claim_index=idx,
                        )
                    )
                    break
    return findings


def _extract_table_year_columns(text: str) -> list[str]:
    """Find a table header segment containing 2+ distinct fiscal years in column order (works on newline or collapsed text)."""
    for line in (text or "").splitlines():
        yrs = _YEAR_RE.findall(line)
        uniq = list(dict.fromkeys(yrs))
        if len(uniq) >= 2:
            return uniq
    return []


def _extract_row_numbers_after_years(text: str, header_years: list[str]) -> list[Decimal]:
    """Extract numeric row cells following the last header year (handles both multi-line and whitespace-collapsed tables)."""
    if not text or not header_years:
        return []
    lines = [ln.strip() for ln in text.splitlines() if ln.strip()]
    if len(lines) >= 2:
        for ln in reversed(lines):
            nums = _extract_row_numbers_in_order(ln)
            if nums:
                return nums
    # Whitespace-collapsed single-line table: take substring strictly after the last header year
    last_yr = header_years[-1]
    idx = text.find(last_yr)
    if idx >= 0:
        tail = text[idx + len(last_yr) :]
        return _extract_row_numbers_in_order(tail)
    return []


def _extract_row_numbers_in_order(line: str) -> list[Decimal]:
    out: list[Decimal] = []
    # Strip leading fiscal year if line starts with something non-year; keep numeric cells
    for m in _SIGNED_NUM_RE.finditer(line or ""):
        raw = m.group(1).strip()
        is_neg = (raw.startswith("(") and raw.endswith(")")) or raw.startswith("-")
        core = raw.strip("()+- $").replace(",", "")
        try:
            v = Decimal(core)
        except (InvalidOperation, DecimalException):
            continue
        if v == v.to_integral_value() and Decimal(2000) <= v <= Decimal(2035):
            continue
        out.append(-abs(v) if is_neg else abs(v))
    return out


def _check_period_and_absent_year(claim: PostRenderClaimInput, idx: int) -> list[PostRenderFinding]:
    findings: list[PostRenderFinding] = []
    stmt = claim.statement or ""
    if _ABSENT_YEAR_DISCLAIMER_RE.search(stmt):
        return findings

    claimed_years = list(dict.fromkeys(_YEAR_RE.findall(stmt)))
    if not claimed_years:
        return findings

    source_blob = f"{claim.verbatim_quote}\n{claim.full_page_text}"
    source_years = set(_YEAR_RE.findall(source_blob))

    # 1. Absent year check: claimed year does NOT exist anywhere on the cited source page
    for yr in claimed_years:
        if yr not in source_years:
            findings.append(
                PostRenderFinding(
                    code=f"post_render_absent_year:FY{yr}",
                    severity="critical",
                    detail=f"Claim asserts data for year {yr}, which does not appear in cited source page {claim.document_id}#p{claim.page_1based}.",
                    claim_index=idx,
                )
            )
            return findings

    # 2. Multi-column table period binding check (catches same-number/wrong-column & swapped-column errors)
    header_years = _extract_table_year_columns(claim.verbatim_quote)
    row_vals: list[Decimal] = []
    if header_years:
        row_vals = _extract_row_numbers_after_years(claim.verbatim_quote, header_years)
    elif claim.full_page_text and claim.verbatim_quote:
        pos = claim.full_page_text.casefold().find(claim.verbatim_quote[:50].strip().casefold())
        if pos >= 0:
            prefix_lines = claim.full_page_text[:pos].splitlines()[-12:]
            for ln in reversed(prefix_lines):
                yrs = list(dict.fromkeys(_YEAR_RE.findall(ln)))
                if len(yrs) >= 2:
                    header_years = yrs
                    break
            if header_years:
                row_vals = _extract_row_numbers_in_order(claim.verbatim_quote.splitlines()[-1].strip())

    if header_years and row_vals and len(claimed_years) == 1:
        yr = claimed_years[0]
        if yr in header_years:
            col_idx = header_years.index(yr)
            if len(row_vals) == len(header_years):
                expected_col_val = row_vals[col_idx]
                stmt_non_year_nums = [
                    v for v, _ in _parse_signed_numbers(stmt)
                    if not (v == v.to_integral_value() and Decimal(1900) <= abs(v) <= Decimal(2035))
                ]
                if stmt_non_year_nums and claim.calc_result is None:
                    # Check if claimed value matches a DIFFERENT year's column and NOT the claimed year's column
                    matches_expected = any(_matches_magnitude(sv, expected_col_val, rel_tol=Decimal("0.01"), abs_tol=Decimal("0.02")) for sv in stmt_non_year_nums)
                    if not matches_expected:
                        for other_i, other_val in enumerate(row_vals):
                            if other_i != col_idx and any(_matches_magnitude(sv, other_val, rel_tol=Decimal("0.01"), abs_tol=Decimal("0.02")) for sv in stmt_non_year_nums):
                                findings.append(
                                    PostRenderFinding(
                                        code="post_render_period_mismatch",
                                        severity="critical",
                                        detail=f"Claim attributes value {other_val} to {yr}, but table column {yr} holds {expected_col_val} while {other_val} belongs to {header_years[other_i]}.",
                                        claim_index=idx,
                                    )
                                )
                                return findings
    elif not header_years and len(claimed_years) == 1:
        # Single-year narrative quote check: quote explicitly names ONLY a different year
        quote_years = set(_YEAR_RE.findall(claim.verbatim_quote or ""))
        yr = claimed_years[0]
        if quote_years and yr not in quote_years and claim.calc_result is None:
            findings.append(
                PostRenderFinding(
                    code="post_render_period_mismatch",
                    severity="critical",
                    detail=f"Claim cites year {yr} but verbatim quote explicitly states year(s) {sorted(quote_years)}.",
                    claim_index=idx,
                )
            )
    return findings


def _check_scope_line_and_proxy(
    *,
    question: str,
    claim: PostRenderClaimInput,
    all_source_text: str,
    idx: int,
) -> list[PostRenderFinding]:
    findings: list[PostRenderFinding] = []
    q_core = (question or "").split("Filing context:", 1)[0]
    stmt = claim.statement or ""
    quote = claim.verbatim_quote or ""

    # 1. Geographic / sub-region row used for a consolidated / company-wide question
    if not _SUBREGION_QUERY_RE.search(q_core):
        if (_SUBREGION_ROW_RE.search(quote) or _SUBREGION_ROW_RE.search(stmt)) and not re.search(
            r"\btotal\b|\bconsolidated\b", quote, re.IGNORECASE
        ):
            if _CONSOLIDATED_TOTAL_ROW_RE.search(claim.full_page_text or ""):
                findings.append(
                    PostRenderFinding(
                        code="post_render_scope_mismatch:subregion_for_consolidated_question",
                        severity="critical",
                        detail="Question asks for consolidated/company-wide metric, but cited row is a geographic sub-region while a Total/Consolidated row exists on the same page.",
                        claim_index=idx,
                    )
                )

    # 2. Total Operating Revenues used for realized commodity price ($/boe) when total revenue was NOT requested
    if _REALIZED_PRICE_QUERY_RE.search(q_core) and not _TOTAL_REV_QUERY_RE.search(q_core):
        if _TOTAL_OP_REV_CLAIM_RE.search(stmt) or _TOTAL_OP_REV_CLAIM_RE.search(quote):
            if re.search(r"\b(?:gathering|marketing|midstream|derivative|crude\s+oil\s+and\s+condensate)\b", all_source_text, re.IGNORECASE):
                findings.append(
                    PostRenderFinding(
                        code="post_render_wrong_line_item:total_revenue_for_realized_price",
                        severity="critical",
                        detail="Question asks for average realized price received ($/boe), but claim uses Total Operating Revenues (which includes marketing/gathering/derivatives).",
                        claim_index=idx,
                    )
                )

    # 3. Unrequested Total Operating Expenses as COGS proxy for CCC
    if _CCC_QUERY_RE.search(q_core) and not _PROXY_ALLOWED_QUERY_RE.search(q_core):
        if _OPEX_AS_COGS_CLAIM_RE.search(stmt):
            findings.append(
                PostRenderFinding(
                    code="post_render_unrequested_proxy:opex_as_cogs",
                    severity="critical",
                    detail="Claim uses Total Operating Expenses as an unrequested COGS proxy for Cash Conversion Cycle.",
                    claim_index=idx,
                )
            )

    # 4. Net financing costs used for interest coverage when gross interest expense is disclosed and net was NOT requested
    if _INTEREST_COV_QUERY_RE.search(q_core) and not _NET_FINANCING_QUERY_RE.search(q_core):
        if _NET_FINANCING_CLAIM_RE.search(stmt) or _NET_FINANCING_CLAIM_RE.search(quote):
            if _GROSS_INTEREST_SOURCE_RE.search(all_source_text):
                findings.append(
                    PostRenderFinding(
                        code="post_render_wrong_line_item:net_vs_gross_interest",
                        severity="critical",
                        detail="Question asks for interest coverage without requesting net financing costs, while gross interest expense is disclosed in the filing.",
                        claim_index=idx,
                    )
                )
    return findings


def _check_summary_causal_grounding(
    *,
    summary: str,
    cited_source_text: str,
    cited_years: set[str],
) -> tuple[str, list[str], list[PostRenderFinding]]:
    """Verify every sentence in summary for (a) absent years and (b) grounded causal driver clauses."""
    text = (summary or "").strip()
    if not text:
        return "", [], []

    sentences = [s.strip() for s in re.split(r"(?<=[.!?])\s+(?=[A-Z$0-9(])", text) if s.strip()]
    kept: list[str] = []
    stripped: list[str] = []
    findings: list[PostRenderFinding] = []
    src_low = (cited_source_text or "").casefold()
    src_tokens = set(re.findall(r"[a-z0-9&]{3,}", src_low))

    for sent in sentences:
        # 1. Absent year check in summary sentence
        if not _ABSENT_YEAR_DISCLAIMER_RE.search(sent):
            sent_years = _YEAR_RE.findall(sent)
            absent = [y for y in sent_years if y not in cited_years]
            if absent:
                stripped.append(sent)
                findings.append(
                    PostRenderFinding(
                        code=f"post_render_absent_year:FY{absent[0]}",
                        severity="critical",
                        detail=f"Summary references year {absent[0]} which is absent from all cited sources.",
                        claim_index=None,
                    )
                )
                continue

        # 2. Causal clause grounding check
        m_cause = _CAUSAL_SPLIT_RE.search(sent)
        m_fwd = _CAUSAL_FORWARD_RE.search(sent) if m_cause is None else None
        driver_clause = ""
        if m_cause is not None:
            driver_clause = sent[m_cause.end() :].strip(" .,;:")
        elif m_fwd is not None:
            driver_clause = sent[: m_fwd.start()].strip(" .,;:")

        if driver_clause:
            raw_toks = re.findall(r"[a-z][a-z0-9&-]{3,}", driver_clause.casefold())
            driver_tokens = [t for t in raw_toks if t not in _CAUSAL_STOPWORDS]
            if driver_tokens:
                matched = [
                    t for t in driver_tokens
                    if (t in src_tokens) or (t.rstrip("s") in src_tokens) or (len(t) >= 5 and t[:5] in src_low)
                ]
                overlap_ratio = len(matched) / len(driver_tokens)
                has_explanatory_link = bool(_SOURCE_EXPLANATORY_CUE_RE.search(src_low))
                if overlap_ratio < 0.5 or not has_explanatory_link:
                    stripped.append(sent)
                    findings.append(
                        PostRenderFinding(
                            code="post_render_ungrounded_causal_claim",
                            severity="critical",
                            detail=f"Summary states causal driver '{driver_clause[:80]}' not supported by cited passages (overlap={overlap_ratio:.2f}, link={has_explanatory_link}).",
                            claim_index=None,
                        )
                    )
                    continue

        kept.append(sent)

    return " ".join(kept).strip(), stripped, findings


def _detect_multipart_requirements(question: str) -> list[str]:
    """Identify explicit two-part metric questions (e.g., 'X & Y?', 'X and Y?')."""
    q = (question or "").split("Filing context:", 1)[0].strip().rstrip("?. ")
    # A date range is a single comparison basis, even with trailing instructions.
    q = re.sub(r"\bbetween\s+((?:fy\s*)?\d{2,4})\s+and\s+((?:fy\s*)?\d{2,4})\b",
               r"between \1 to \2", q, flags=re.I)
    # Avoid splitting standard compound names like 'oil & gas', 'oil and gas', 'lease and well', 'research and development', 'selling, general and administrative', 'property, plant and equipment', 'cash and cash equivalents'
    protected = re.sub(
        r"\b(?:oil\s*(?:&|and)\s*gas|o&g|e&p|dd&a|sg&a|r&d|lease\s+and\s+well|cash\s+and\s+cash\s+equivalents|"
        r"property,\s*plant\s+and\s+equipment|selling,\s*general\s+and\s+administrative|gathering\s+and\s+processing|"
        r"exploration\s+and\s+production|crude\s+oil\s+and\s+condensate|marketing\s+and\s+midstream|"
        r"financial\s+flexibility\s+and\s+risk\s+management)\b",
        "__COMPOUND__",
        q,
        flags=re.IGNORECASE,
    )
    parts = [p.strip() for p in re.split(r"\s+(?:&|and)\s+", protected, maxsplit=1, flags=re.IGNORECASE) if p.strip()]
    if len(parts) != 2:
        return []
    # Require each part to contain at least one substantive financial noun (>=4 chars)
    def _substantive(seg: str) -> list[str]:
        return [
            t for t in re.findall(r"[a-z]{4,}", seg.casefold())
            if t not in {"what", "were", "with", "from", "total", "current", "company", "ratio", "change", "does", "have", "that", "this", "compound"}
        ]

    if _substantive(parts[0]) and _substantive(parts[1]):
        return parts
    return []


def verify_rendered_conclusion(
    *,
    question: str,
    claims: Sequence[PostRenderClaimInput],
    summary: str,
    prior_drop_reasons: Sequence[str] = (),
) -> PostRenderAuditResult:
    """Run all post-render sign, period, absent-year, scope, line-item, proxy, causal, and completeness checks."""
    all_findings: list[PostRenderFinding] = []
    rejected_indices: list[int] = []

    all_source_text = "\n".join(
        f"{c.verbatim_quote}\n{c.full_page_text}" for c in claims
    )
    cited_quotes_text = "\n".join(c.verbatim_quote for c in claims)
    cited_years = set(_YEAR_RE.findall(all_source_text))

    for idx, c in enumerate(claims):
        c_findings: list[PostRenderFinding] = []
        c_findings.extend(_check_sign_consistency(c, idx))
        c_findings.extend(_check_period_and_absent_year(c, idx))
        c_findings.extend(
            _check_scope_line_and_proxy(
                question=question,
                claim=c,
                all_source_text=all_source_text,
                idx=idx,
            )
        )
        if c_findings:
            all_findings.extend(c_findings)
            if any(f.severity == "critical" for f in c_findings):
                rejected_indices.append(idx)

    # Summary checks (causal grounding + absent years + sign check against surviving calculated claims)
    safe_summary, stripped_sents, sum_findings = _check_summary_causal_grounding(
        summary=summary,
        cited_source_text=cited_quotes_text or all_source_text,
        cited_years=cited_years,
    )
    all_findings.extend(sum_findings)

    # Check summary sign consistency against any calculated claim
    if safe_summary:
        for idx, c in enumerate(claims):
            if idx in rejected_indices or c.calc_result is None or c.calc_result == 0:
                continue
            sum_claim_proxy = PostRenderClaimInput(
                statement=safe_summary,
                verbatim_quote=c.verbatim_quote,
                full_page_text=c.full_page_text,
                document_id=c.document_id,
                page_1based=c.page_1based,
                calc_result=c.calc_result,
            )
            s_sign_findings = _check_sign_consistency(sum_claim_proxy, idx)
            if s_sign_findings:
                all_findings.extend(
                    PostRenderFinding(
                        code=f.code,
                        severity=f.severity,
                        detail=f"Summary sign defect: {f.detail}",
                        claim_index=None,
                    )
                    for f in s_sign_findings
                )
                safe_summary = ""
                break

    # Multi-part completeness check over surviving grounded claims
    surviving_text = " ".join(
        c.statement for i, c in enumerate(claims) if i not in rejected_indices
    ).casefold()
    missing_reqs: list[str] = []
    if prior_drop_reasons:
        missing_reqs.append(f"dropped_claims_or_operands:{','.join(dict.fromkeys(prior_drop_reasons))}")

    multipart = _detect_multipart_requirements(question)
    if multipart and surviving_text:
        for part in multipart:
            part_toks = [
                t for t in re.findall(r"[a-z]{4,}", part.casefold())
                if t not in {"what", "were", "with", "from", "total", "current", "company", "compound", "fiscal", "year"}
            ]
            if part_toks and not any(
                (t in surviving_text) or (t.rstrip("s") in surviving_text)
                for t in part_toks
            ):
                missing_reqs.append(f"missing_requested_part:{part[:60]}")
                all_findings.append(
                    PostRenderFinding(
                        code="post_render_incomplete_multipart",
                        severity="critical",
                        detail=f"Multi-part question requested '{part}' which is absent from grounded claims.",
                        claim_index=None,
                    )
                )

    return PostRenderAuditResult(
        findings=tuple(all_findings),
        rejected_claim_indices=tuple(sorted(set(rejected_indices))),
        safe_summary=safe_summary,
        stripped_summary_sentences=tuple(stripped_sents),
        missing_requirements=tuple(dict.fromkeys(missing_reqs)),
    )


def resolve_unified_disposition(
    *,
    supported_claim_count: int,
    drop_reasons: Sequence[str] = (),
    post_render_audit: PostRenderAuditResult | None = None,
    unsupported_reason: str | None = None,
    verified_reason: str = "verified:evidence_gated_llm_reader",
) -> tuple[ResponseDisposition, tuple[str, ...]]:
    """Single verifier disposition contract shared by deterministic and Open-QA routes.

    - ABSTAIN: zero useful grounded claims remain (or unsupported_reason routed at graph level to UNSUPPORTED)
    - PARTIAL: some grounded claims remain, but a material requirement/operand/check failed
    - VERIFIED: all material requirements satisfied with zero post-render defects
    (Analyst approval is strictly a separate memo-level state.)
    """
    if unsupported_reason:
        return ResponseDisposition.ABSTAIN, (f"unsupported:{unsupported_reason}",)

    reasons: list[str] = []
    if drop_reasons:
        reasons.append(f"evidence_gated_partial_dropped:{','.join(dict.fromkeys(drop_reasons))}")
    if post_render_audit is not None:
        reasons.extend(post_render_audit.reason_codes)

    if supported_claim_count <= 0:
        abstain_reasons = tuple(dict.fromkeys(reasons)) or ("abstain:no_grounded_conclusion",)
        return ResponseDisposition.ABSTAIN, abstain_reasons

    if reasons or (post_render_audit is not None and post_render_audit.missing_requirements):
        return ResponseDisposition.PARTIAL, tuple(dict.fromkeys(reasons or ["partial:missing_material_requirement"]))

    return ResponseDisposition.VERIFIED, (verified_reason,)


def resolve_public_status(
    *,
    supported_claim_count: int,
    drop_reasons: Sequence[str] = (),
    post_render_audit: PostRenderAuditResult | None = None,
    unsupported_reason: str | None = None,
    verified_reason: str = "verified:evidence_gated_llm_reader",
) -> tuple[str, tuple[str, ...]]:
    """Unified 4-state public status contract: VERIFIED | PARTIAL | ABSTAIN | UNSUPPORTED."""
    if unsupported_reason:
        return "UNSUPPORTED", (unsupported_reason,)
    disp, reasons = resolve_unified_disposition(
        supported_claim_count=supported_claim_count,
        drop_reasons=drop_reasons,
        post_render_audit=post_render_audit,
        verified_reason=verified_reason,
    )
    return disp.value, reasons
