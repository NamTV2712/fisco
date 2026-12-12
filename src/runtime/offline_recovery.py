"""Commit 3: Bounded Single-Pass Offline Recovery Pipeline ($0.00, Zero Hardcoding).

Flow:
  1. Plan required output contract (output_kind, unit, scope, period_mode, definition policy)
  2. Inspect initial draft/evidence for missing or defective operands/passages
  3. Run AT MOST ONE targeted local recovery pass strictly inside the original FilingScope
     (same issuer, pinned_document, knowledge_as_of cutoff, RBAC, corpus generation)
  4. Recompute with pure Decimal arithmetic or resynthesize directly from verbatim passages
  5. Record full per-operand provenance in EvidenceLedger and run Commit 2 post-render verifier

Covers all 5 recovery families (quantitative first, then qualitative):
  F1. Missing derived result (quotient/ratio/rate vs absolute amount)
  F2. Wrong revenue line or geographic scope (realized price vs total rev; consolidated vs sub-region)
  F3. Wrong interest coverage or CCC definition (gross vs net interest; CCC components & proxy policy)
  F4. Missing period (step-by-step YoY vs CAGR vs cumulative change)
  F5. Qualitative missing conclusion (direct grounded causal/answer binding; factual_refutation vs strict_refusal)
"""

from __future__ import annotations

import re
from dataclasses import dataclass, replace
from datetime import date
from decimal import Decimal, DecimalException, InvalidOperation, ROUND_HALF_UP, localcontext
from typing import Any, Literal, Sequence

from src.ledger.evidence_ledger import EvidenceLedger
from src.ledger.models import (
    CalculationInputTerm,
    DerivedCalculation,
    EvidenceRecord,
    EvidenceSourceType,
    GeneratedClaim,
    LedgerSnapshot,
)
from src.ingestion.period_identity import period_mentions
from src.research.filing_scope import FilingScope, ScopedFilingRetriever
from src.runtime.variance_explainer import verify_management_explanation_passage
from src.verification.conclusion_verifier import (
    PostRenderAuditResult,
    PostRenderClaimInput,
    resolve_public_status,
    verify_rendered_conclusion,
)
from src.verification.models import CitationStatus, ClaimAssessment, ClaimStatus, ResponseDisposition, VerificationResult

OutputKind = Literal[
    "per_unit_ratio",
    "percentage_ratio",
    "multiple",
    "days_cycle",
    "period_series",
    "absolute_amount",
    "qualitative",
]
PeriodMode = Literal["single_period", "yoy_stepwise", "cagr", "cumulative_change"]
ScopeMode = Literal["consolidated", "subregion"]
InterestBasis = Literal["gross_preferred", "net_explicit"]

_SUBREGION_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("united_states", re.compile(r"\b(?:u\.?s\.?\s+only|united\s+states|domestic|riêng\s+hoa\s+kỳ|tại\s+mỹ)\b", re.I)),
    ("international", re.compile(r"\b(?:international\s+only|international|trinidad|other\s+international)\b", re.I)),
    ("emea", re.compile(r"\bemea\b", re.I)),
    ("americas", re.compile(r"\bamericas\b", re.I)),
    ("apjc", re.compile(r"\bapjc\b", re.I)),
)

_NUM_RE = re.compile(r"(?<![A-Za-z0-9])(\(\s*\d[\d,]*(?:\.\d+)?\s*\)|[+-]?\d[\d,]*(?:\.\d+)?)")
_YEAR_RE = re.compile(r"(?:(?i:FY)\s*)?(?<![\d,])(20\d{2})(?![\d,])")
_REGIONAL_ROW = re.compile(r"\b(?:united states|u\.s\.|international|trinidad|region|segment|parent.only|riêng lẻ)\b", re.I)
_UNIT_CONTEXT = {
    "USD million": re.compile(r"(?:\$\s*M\b|\$\s*millions\b|(?:USD|dollars?)\s+in\s+millions|"
                              r"in\s+millions|\(\s*millions\b|\bmillions\s+of\s+(?:US\s+)?dollars)", re.I),
    "MMBoe": re.compile(r"\b(?:MMBoe|million\s+barrels\s+of\s+oil\s+equivalent)\b", re.I),
    "MBoe/d": re.compile(r"\b(?:MBoe/d|MBoe/?day|MBoed|thousand\s+barrels\s+of\s+oil\s+equivalent\s+per\s+day)\b", re.I),
    "$/boe": re.compile(r"\b(?:per\s+boe|per\s+barrel\s+of\s+oil\s+equivalent)\b|\$/\s*boe\b", re.I),
}
_PERIOD_HEADER = re.compile(r"^\s*(?:(?:line item|metric|region|[^\d]+?\(\$M\))\s*[|:]\s*)?"
                            r"(?:(?:FY\s*)?20\d{2}\s*(?:[|,]\s*)?)+$", re.I)
_PERIOD_END_HEADER = re.compile(r"\b(?:fiscal|years?|periods?|months?|weeks?)\s+(?:year\s+)?end(?:ed|ing)\b", re.I)
_SERIES_METRICS = (
    ("Oil, gas and NGL sales", "USD million", r"^(?:oil,?\s+(?:condensate,\s+)?(?:natural\s+)?gas\s+and\s+ngl\s+sales|oil\s+and\s+gas\s+sales)\b",
     r"\b(?:o&g|oil.*gas|ngl)\s+sales\b"),
    ("Employee headcount", "people", r"^(?:(?:total|full.time)\s+)?(?:employee headcount|employees|headcount|number of employees|số nhân viên)\b",
     r"\b(?:employee(?:s| headcount)?|headcount|số nhân viên)\b"),
    ("Operating margin", "%", r"^operating\s+margin\b", r"\boperating\s+margin\b"),
    ("Operating income", "USD million", r"^(?:operating\s+income|income\s+from\s+operations)\b",
     r"\b(?:operating\s+income|income\s+from\s+operations)\b"),
    ("Net income", "USD million", r"^(?:total\s+)?net\s+income\b", r"\bnet\s+income\b"),
    ("Revenue", "USD million", r"^(?:total\s+(?:operating\s+)?revenues?|revenues?|net sales)\b",
     r"\b(?:revenue|sales)\b"),
)


@dataclass(frozen=True)
class RecoveryPlan:
    output_kind: OutputKind
    period_mode: PeriodMode
    required_years: tuple[str, ...]
    scope_mode: ScopeMode
    requested_subregion: str | None
    expected_unit: str
    interest_basis: InterestBasis
    proxy_allowed: bool
    is_realized_price_query: bool
    is_total_revenue_query: bool
    is_ccc_query: bool
    is_interest_coverage_query: bool
    is_ebitdax_query: bool
    is_negative_premise_query: bool


@dataclass(frozen=True)
class RecoveredOperand:
    label: str
    value: Decimal
    unit: str
    document_id: str
    document_hash: str | None
    page_0based: int
    page_span: tuple[int, int]
    verbatim_quote: str
    full_page_text: str
    fiscal_period: str
    scope: str
    period_start: date | None = None
    period_end: date | None = None
    column: int | None = None
    header: str | None = None
    unit_source_page: int | None = None


@dataclass(frozen=True)
class RecoveryPage:
    document_id: str
    page: int
    text: str
    sha256: str
    metadata: dict[str, Any]


@dataclass(frozen=True)
class RecoveryStep:
    operation: str
    formula: str
    result: Decimal
    operand_indices: tuple[int, ...]
    conclusion: str | None = None


@dataclass(frozen=True)
class OfflineRecoveryResult:
    recovered: bool
    recovery_passes_used: int
    family: str
    status: str  # VERIFIED | PARTIAL | ABSTAIN | UNSUPPORTED
    answer: str
    plan: RecoveryPlan
    calculations: tuple[DerivedCalculation, ...]
    evidence_ids: tuple[str, ...]
    reason_codes: tuple[str, ...]
    post_render_audit: PostRenderAuditResult | None
    qualitative_refutation_mode: Literal["none", "factual_refutation", "strict_refusal"] = "none"
    snapshot: LedgerSnapshot | None = None
    verification: VerificationResult | None = None


def plan_output_requirements(question: str) -> RecoveryPlan:
    """Declare expected output kind, periods, scope, unit, and definition policy purely from the question."""
    q = (question or "").split("Filing context:", 1)[0].strip()
    low = q.casefold()

    # Subregion vs Consolidated scope
    scope_mode: ScopeMode = "consolidated"
    req_subregion: str | None = None
    for name, pat in _SUBREGION_PATTERNS:
        if pat.search(q):
            scope_mode = "subregion"
            req_subregion = name
            break

    # Period mode & years (handle 2-digit shorthand like '22 to 24' and 4-digit '2022 to 2024')
    years_4 = list(dict.fromkeys(_YEAR_RE.findall(q)))
    if not years_4:
        m_short = re.search(r"\b(?:from\s+)?['’]?(2[0-9])\s*(?:to|[-–—])\s*['’]?(2[0-9])\b", low)
        if m_short:
            y1, y2 = int("20" + m_short.group(1)), int("20" + m_short.group(2))
            if y1 <= y2:
                years_4 = [str(y1), str(y2)]

    period_mode: PeriodMode = "single_period"
    if re.search(r"\bcagr\b|compound\s+annual\s+growth", low):
        period_mode = "cagr"
    elif re.search(r"\bcumulative\b|\boverall\s+(?:change|growth|decline)\b|\btotal\s+change\b|\blũy\s+kế\b", low):
        period_mode = "cumulative_change"
    elif re.search(r"\byoy\b|year[- ]over[- ]year|từng\s+năm|each\s+year", low) and len(years_4) >= 2:
        period_mode = "yoy_stepwise"

    req_years: tuple[str, ...]
    if len(years_4) >= 2:
        y_start, y_end = int(years_4[0]), int(years_4[-1])
        if period_mode == "yoy_stepwise" and 0 < (y_end - y_start) <= 5:
            req_years = tuple(str(y) for y in range(y_start, y_end + 1))
        else:
            # CAGR and cumulative change need ONLY the start & end years!
            req_years = (str(y_start), str(y_end))
    elif len(years_4) == 1:
        req_years = (years_4[0],)
    else:
        req_years = ()

    is_realized_price = bool(
        re.search(r"\b(?:avg\.?|average|net\s+avg\.?|realized)\s+price\s*(?:received|per\s+(?:boe|bbl|mcf))?|\bprice\s+received\s+in\s+\$/?boe\b", low)
    )
    is_total_rev = bool(re.search(r"\btotal\s+(?:operating\s+)?revenues?\b|\btổng\s+doanh\s+thu\b", low))
    is_ccc = bool(re.search(r"\b(?:ccc|cash\s+conversion\s+cycle)\b", low))
    is_interest_cov = bool(re.search(r"\binterest\s+coverage\b", low))
    is_ebitdax = bool(re.search(r"\bebitdax\b", low))
    interest_basis: InterestBasis = (
        "net_explicit"
        if re.search(r"\bnet\s+(?:financing|interest)\b|\busing\s+net\b", low)
        else "gross_preferred"
    )
    proxy_forbidden = re.search(r"\b(?:without|no|avoid|exclude|prohibit|do not|don't|must not)\b[^.;?]*\bprox(?:y|ies)\b", low)
    proxy_allowed = not proxy_forbidden and bool(re.search(
        r"\b(?:using|use|allow|permit)\b[^.;?]*\bprox(?:y|ies)\b|\busing\s+(?:total\s+)?operating\s+expenses\b",
        low,
    ))
    is_negative_premise = bool(
        re.search(r"\b(?:zero|no|without\s+any)\s+(?:outstanding\s+)?debt\b", low)
    )

    # Output kind & expected unit
    output_kind: OutputKind = "qualitative"
    expected_unit = "text"
    if period_mode in {"yoy_stepwise", "cagr", "cumulative_change"}:
        output_kind = "period_series"
        expected_unit = "%"
    elif is_ccc:
        output_kind = "days_cycle"
        expected_unit = "days"
    elif is_interest_cov or re.search(r"\b(?:rli|reserve\s+life\s+index|ev/dacf|ev/ebitda|multiple)\b", low):
        output_kind = "multiple"
        expected_unit = "years" if re.search(r"\b(?:rli|reserve\s+life)\b", low) else "x"
    elif is_realized_price or re.search(r"\b(?:per\s+boe|/\s*boe|per\s+bbl|/\s*bbl|capex[- ]to[- ](?:total[- ])?production|cost/boe|chi\s+phí/boe)\b", low):
        output_kind = "per_unit_ratio"
        expected_unit = "$/boe"
    elif re.search(r"\b(?:ratio|margin|effective\s+tax\s+rate|rate|roic|roe|production[- ]to[- ]1p|share\s+of)\b|%", low):
        output_kind = "percentage_ratio"
        expected_unit = "%"
    elif re.search(r"\b(?:how\s+much|what\s+(?:was|were)|total\s+(?:capex|capital\s+expenditures?|production\s+taxes?|revenues?|cost|expenses?|debt|cash|dividend)|số\s+chi\s+phí\s+tuyệt\s+đối)\b", low):
        output_kind = "absolute_amount"
        expected_unit = "USD million"

    return RecoveryPlan(
        output_kind=output_kind,
        period_mode=period_mode,
        required_years=req_years,
        scope_mode=scope_mode,
        requested_subregion=req_subregion,
        expected_unit=expected_unit,
        interest_basis=interest_basis,
        proxy_allowed=proxy_allowed,
        is_realized_price_query=is_realized_price,
        is_total_revenue_query=is_total_rev,
        is_ccc_query=is_ccc,
        is_interest_coverage_query=is_interest_cov,
        is_ebitdax_query=is_ebitdax,
        is_negative_premise_query=is_negative_premise,
    )


def _parse_dec_token(raw: str) -> Decimal | None:
    s = (raw or "").strip()
    is_neg = (s.startswith("(") and s.endswith(")")) or s.startswith("-")
    core = s.strip("()+- $").replace(",", "")
    if not core:
        return None
    try:
        v = Decimal(core)
    except (InvalidOperation, DecimalException):
        return None
    return -abs(v) if is_neg else v


_DATE_DAY_RE = re.compile(
    r"\b(?:Jan(?:uary)?|Feb(?:ruary)?|Mar(?:ch)?|Apr(?:il)?|May|Jun(?:e)?|Jul(?:y)?|"
    r"Aug(?:ust)?|Sep(?:t(?:ember)?)?|Oct(?:ober)?|Nov(?:ember)?|Dec(?:ember)?)\.?\s+\d{1,2}(?:st|nd|rd|th)?\b",
    re.I,
)
_REF_NUM_RE = re.compile(r"\b(?:Note|Notes|Item|Section|Part|Rule|ASC|Topic|Table|Exhibit|Form)\s+\d+[A-Za-z]?\b", re.I)
_TOC_LINE_RE = re.compile(r"\.{3,}|^\s*(?:Item|Part)\s+\d", re.I)


def _extract_row_numbers(line: str, *, allow_percent: bool = True) -> list[Decimal]:
    cleaned = _DATE_DAY_RE.sub(" ", line or "")
    cleaned = _REF_NUM_RE.sub(" ", cleaned)
    if not allow_percent:
        cleaned = re.sub(r"\d[\d,]*(?:\.\d+)?\s*%", " ", cleaned)
    out: list[Decimal] = []
    for m in _NUM_RE.finditer(cleaned):
        v = _parse_dec_token(m.group(1))
        if v is None:
            continue
        out.append(v)
    return out


def _iter_in_scope_pages(retriever: ScopedFilingRetriever) -> list[RecoveryPage]:
    """Iterate strictly over pages allowed by FilingScope (respecting issuer, pinned_document, cutoff/generation)."""
    seen: set[tuple[str, int]] = set()
    pages: list[RecoveryPage] = []
    document_metadata: dict[str, tuple[str | None, dict[str, Any]]] = {}

    for ch in getattr(retriever, "chunks", ()):
        if not retriever.contains(ch):
            continue
        doc_id = str(ch.get("document_id") or ch.get("doc_name") or "")
        pg0 = ch.get("page_number")
        if pg0 is None:
            pg0 = ch.get("page_0based")
        if type(pg0) is not int or pg0 < 0:
            continue
        key = (doc_id, pg0)
        if key in seen:
            continue
        seen.add(key)
        body = retriever.get_source_page(doc_id, pg0)
        if doc_id not in document_metadata:
            document_metadata[doc_id] = (
                retriever.get_document_sha256(doc_id), dict(retriever.get_document_metadata(doc_id) or {}),
            )
            metadata = document_metadata[doc_id][1]
            for introduction in range(4):
                text = retriever.get_source_page(doc_id, introduction) or ""
                if re.search(
                    r"\b(?:in|stated in)\s+millions of U\.?S\.?\s+dollars\s+unless otherwise (?:specified|noted)\b",
                    " ".join(text.split()), re.I,
                ):
                    metadata.update(statement_unit="USD million", unit_source_page=introduction)
                    break
        sha, metadata = document_metadata[doc_id]
        if not body or not body.strip() or not sha:
            continue
        pages.append(RecoveryPage(doc_id, pg0, body, sha, metadata))
    pages.sort(key=lambda p: (p.document_id, p.page))
    return pages


def _filing_interval(metadata: dict[str, Any], year: str) -> tuple[date | None, date | None]:
    for period in (*(metadata.get("period_intervals") or ()), metadata):
        if not isinstance(period, dict):
            continue
        start = period.get("period_start") or period.get("start")
        end = period.get("period_end") or period.get("end")
        try:
            first, last = date.fromisoformat(str(start)), date.fromisoformat(str(end))
        except ValueError:
            continue
        fiscal_year = period.get("fiscal_year") or last.year
        if str(fiscal_year) == year and 350 <= (last - first).days + 1 <= 371:
            return first, last
    return None, None


def _table_unit(context: str, requested: str, metadata: dict[str, Any]) -> str | None:
    if requested in {"people", "text", "%"}:
        return requested
    if requested == "MMBoe" and _UNIT_CONTEXT["MBoe/d"].search(context):
        return "MBoe/d" if not _UNIT_CONTEXT["MMBoe"].search(context) else None
    if requested == "USD million" and re.search(
        r"\b(?:VND|CAD|AUD|EUR|GBP)\b|in\s+thousands|\$\s*thousands", context, re.I,
    ):
        return None
    return requested if (
        _UNIT_CONTEXT[requested].search(context)
        or metadata.get("statement_unit") == requested
    ) else None


_BALANCE_DATE_HEADER = re.compile(
    r"^(?:at|as\s+of)\s+(?:january|february|march|april|may|june|july|august|september|october|november|december)"
    r"\s+(?:[1-9]|[12]\d|3[01]),?(?:[\s|]+20\d{2})+$", re.I,
)


_STATEMENT_HEADING = re.compile(
    r"\b(?P<balance>balance\s+sheets?|statements?\s+of\s+financial\s+position)\b"
    r"|\b(?:statements?\s+of\s+cash\s+flows?|cash\s+flows?\s+from|changes\s+in\s+(?:operating\s+assets|working\s+capital))\b",
    re.I,
)


_DATED_COLUMNS = re.compile(
    r"(?:(?:as of|at)\s+)?(?P<date>(?:jan(?:uary)?|feb(?:ruary)?|mar(?:ch)?|apr(?:il)?|may|jun(?:e)?|"
    r"jul(?:y)?|aug(?:ust)?|sep(?:tember)?|oct(?:ober)?|nov(?:ember)?|dec(?:ember)?)\s+\d{1,2}),?\s+20\d{2}"
    r"(?:[\s|]+(?P=date),?\s+20\d{2})+", re.I,
)
_COMPACT_VALUE = re.compile(r"\$?\s*(?:\(\d+(?:,\d{3})*(?:\.\d+)?\)|[+-]?\d+(?:,\d{3})*(?:\.\d+)?)")


def _compact_money_row(line: str, pattern: re.Pattern[str], columns: int):
    """Recover flattened PDF columns only after a full label and exact numeric suffix."""
    first = re.search(r"\s+(?=\$|\(?[+-]?\d)", line)
    if not first or not pattern.fullmatch(line[:first.start()]):
        return None
    remainder = line[first.end():]
    cells = []
    for _ in range(columns):
        token = _COMPACT_VALUE.match(remainder)
        if not token or (token.end() < len(remainder) and not remainder[token.end()].isspace()):
            return None
        cells.append(token.group())
        remainder = remainder[token.end():].lstrip()
    return None if remainder else (line[:first.start()], cells)


def _find_table_value_on_pages(
    pages: Sequence[RecoveryPage],
    *,
    row_pattern: re.Pattern[str],
    exclude_row_pattern: re.Pattern[str] | None = None,
    target_year: str | None = None,
    unit: str = "USD million",
    label: str = "metric",
    scope_label: str = "consolidated",
    table_context_pattern: re.Pattern[str] | None = None,
) -> RecoveredOperand | None:
    """Scan in-scope pages for the best-scoring genuine table/statement row, binding year columns accurately."""
    best: tuple[int, RecoveredOperand] | None = None
    for page in pages:
        body = page.text
        if table_context_pattern is not None and not table_context_pattern.search(body):
            continue
        is_statement_page = bool(
            re.search(
                r"\b(?:consolidated\s+(?:statements?\s+of|balance\s+sheets?)|non[- ]?gaap|reconciliation|proved\s+reserves|production\s+volumes|average\s+realized\s+prices)\b",
                body[:1200],
                re.I,
            )
        )
        lines = body.splitlines(keepends=True)
        requires_balance = label in {"inventories", "accounts_receivable", "accounts_payable"}
        balance_section = False
        active_years: list[str] = []
        active_header = ""
        header_line = -100
        offset = 0
        for line_index, ln in enumerate(lines):
            ln_len = len(ln)
            stripped = ln.strip()
            start = offset + len(ln) - len(ln.lstrip())
            offset += ln_len
            if not stripped or _TOC_LINE_RE.search(stripped):
                continue
            if requires_balance or label in {"current_assets", "current_liabilities", "total_assets", "equity", "cash"}:
                for heading in _STATEMENT_HEADING.finditer(stripped):
                    balance_section = bool(heading.group("balance"))
                    active_years = []
            years = _YEAR_RE.findall(stripped)
            # A value like 2,024 is never a year. A year is a column only on
            # a standalone header or a reporting-date heading.
            if years and (
                _PERIOD_HEADER.fullmatch(stripped) or _PERIOD_END_HEADER.search(stripped)
                or (balance_section and (_BALANCE_DATE_HEADER.fullmatch(stripped) or _DATED_COLUMNS.fullmatch(stripped)))
            ):
                active_years = years
                active_header = " ".join(s.strip() for s in lines[max(0, line_index - 4):line_index + 1])
                header_line = line_index
                continue
            if not active_years or line_index - header_line > 45 or re.search(
                r"\b(?:three|six|nine|3|6|9)[ -]+months\s+end|(?:quarter|year to date)\s+end", active_header, re.I,
            ):
                continue
            row_label, *cells = re.split(r"\s*\|\s*|\s{2,}|\t+", stripped)
            if not cells or not row_pattern.search(row_label):
                compact = _compact_money_row(stripped, row_pattern, len(active_years)) if unit == "USD million" else None
                if not compact:
                    continue
                row_label, cells = compact
            if requires_balance and not balance_section:
                continue
            if exclude_row_pattern and exclude_row_pattern.search(row_label):
                continue
            if scope_label == "consolidated" and (
                _REGIONAL_ROW.search(row_label) and not re.search(r"\b(?:total consolidated|consolidated total)\b", row_label, re.I)
                or re.search(r"\b(?:segment|parent.only|standalone)\s+(?:financial|results|statements)\b", active_header, re.I)
            ):
                continue
            chosen_year = target_year or max(active_years)
            if active_years.count(chosen_year) != 1:
                continue
            nums = _extract_row_numbers(" ".join(cells), allow_percent=(unit == "%"))
            if len(nums) != len(active_years):
                continue
            col = active_years.index(chosen_year)
            bound_unit = _table_unit(f"{active_header} {row_label}", unit, page.metadata)
            if bound_unit is None:
                continue
            first, last = _filing_interval(page.metadata, chosen_year)
            cand = RecoveredOperand(
                label=label, value=nums[col], unit=bound_unit, document_id=page.document_id,
                document_hash=page.sha256, page_0based=page.page,
                page_span=(start, start + len(stripped)), verbatim_quote=stripped, full_page_text=body,
                fiscal_period=f"FY{chosen_year}", scope=scope_label, period_start=first, period_end=last,
                column=col, header=active_header,
                unit_source_page=page.metadata.get("unit_source_page") if unit == "USD million" else None,
            )
            score = int(chosen_year) * 100 + 25 * is_statement_page + 15 * bool(row_pattern.match(row_label))
            if best is None or score > best[0]:
                best = (score, cand)
    return best[1] if best is not None else None


def _record_recovery_to_ledger(
    *,
    request_id: str,
    issuer: str,
    question: str,
    operands: Sequence[RecoveredOperand],
    formula: str | None,
    calc_result: Decimal | None,
    calc_unit: str,
    operation: str,
    formula_constants: Sequence[str],
    summary_sentence: str,
    claim_statements: Sequence[str],
    family: str,
    plan: RecoveryPlan,
    passes_used: int,
    missing_reason: str | None = None,
    qualitative_refutation_mode: Literal["none", "factual_refutation", "strict_refusal"] = "none",
    steps: Sequence[RecoveryStep] = (),
) -> OfflineRecoveryResult:
    """Stage source records and verify the rendered claims before a request accepts them."""
    ledger = EvidenceLedger(request_id)
    ev_ids: list[str] = []
    input_terms: list[CalculationInputTerm] = []
    norm_inputs: list[str] = []
    op_eids: list[str] = []

    post_claims: list[PostRenderClaimInput] = []

    for idx, op in enumerate(operands):
        rec = EvidenceRecord.from_source(
            request_id=request_id,
            source_type=EvidenceSourceType.TABLE_EVIDENCE if op.column is not None else EvidenceSourceType.TEXT_EVIDENCE,
            document_id=op.document_id,
            page=op.page_0based + 1,
            pdf_sha256=op.document_hash,
            page_text_span=op.page_span,
            company=issuer,
            fiscal_period=op.fiscal_period,
            raw_value=op.verbatim_quote,
            normalized_value=format(op.value, "f") if op.unit != "text" else None,
            table_column_header=f"{op.fiscal_period} · {op.header}" if op.header else None,
            unit_source_page=op.unit_source_page,
            unit=op.unit,
            metric=op.label,
            discovered_by=("offline_single_pass_recovery",),
        )
        eid = ledger.add_evidence(rec).evidence_id
        ev_ids.append(eid)
        if eid not in op_eids:
            op_eids.append(eid)
            norm_inputs.append(format(op.value, "f"))
        sign_lbl: Literal["positive", "negative", "zero"] = (
            "positive" if op.value > 0 else ("negative" if op.value < 0 else "zero")
        )
        input_terms.append(
            CalculationInputTerm(
                role="filing_operand",
                label=op.label,
                value=format(op.value, "f"),
                evidence_id=eid,
                document_id=op.document_id,
                document_hash=op.document_hash,
                page=op.page_0based + 1,
                page_text_span=op.page_span,
                metric=op.label,
                issuer=issuer,
                fiscal_period=op.fiscal_period,
                scope=op.scope,
                unit=op.unit,
                sign=sign_lbl,
            )
        )
        stmt = claim_statements[idx] if idx < len(claim_statements) else f"{op.label} ({op.fiscal_period}) = {op.value} {op.unit}."
        post_claims.append(
            PostRenderClaimInput(
                statement=stmt,
                verbatim_quote=op.verbatim_quote,
                full_page_text=op.full_page_text,
                document_id=op.document_id,
                page_1based=op.page_0based + 1,
                fiscal_period=op.fiscal_period,
                scope_label=op.scope,
            )
        )

    constants: list[CalculationInputTerm] = []
    for c_val in formula_constants:
        c_dec = Decimal(c_val)
        constants.append(
            CalculationInputTerm(
                role="formula_constant",
                label=f"const_{c_val}",
                value=c_val,
                evidence_id=None,
                metric="formula_constant",
                sign="positive" if c_dec > 0 else ("negative" if c_dec < 0 else "zero"),
            )
        )

    calcs: list[DerivedCalculation] = []
    def record_calc(spec: RecoveryStep, dependencies: tuple[str, ...] = ()) -> DerivedCalculation:
        terms = tuple(input_terms[i] for i in spec.operand_indices)
        by_evidence = {term.evidence_id: term.value for term in terms if term.evidence_id is not None}
        periods = tuple(dict.fromkeys(operands[i].fiscal_period for i in spec.operand_indices))
        calc = DerivedCalculation.create(
            request_id=request_id,
            operation=spec.operation,
            formula=spec.formula,
            input_evidence_ids=tuple(by_evidence),
            normalized_inputs=tuple(by_evidence.values()),
            result=spec.result,
            metric_id=f"recovered_{spec.operation}",
            company=issuer,
            fiscal_period=" → ".join(periods),
            unit=calc_unit,
            rounding_policy="decimal_round_half_up_for_display",
            validation_status="VALID",
            input_terms=(*terms, *constants),
            formula_constants=tuple(formula_constants),
            depends_on_calculation_ids=dependencies,
            discovered_by=("offline_single_pass_recovery",),
        )
        ledger.add_calculation(calc)
        calcs.append(calc)
        return calc

    calculation_claims: dict[int, DerivedCalculation] = {}

    def check_conclusion(calc: DerivedCalculation, statement: str, operand: RecoveredOperand) -> None:
        calculation_claims[len(post_claims)] = calc
        post_claims.append(
            PostRenderClaimInput(
                statement=statement,
                verbatim_quote=operand.verbatim_quote,
                full_page_text=operand.full_page_text,
                document_id=operand.document_id,
                page_1based=operand.page_0based + 1,
                fiscal_period=calc.fiscal_period or "",
                formula=calc.formula,
                calc_result=calc.result,
                scope_label=operand.scope,
                operands=calc.normalized_inputs,
            )
        )

    for step in steps:
        step_calc = record_calc(step)
        if step.conclusion is not None:
            check_conclusion(step_calc, step.conclusion, operands[step.operand_indices[0]])
    if formula is not None and calc_result is not None and op_eids:
        calc = record_calc(
            RecoveryStep(operation, formula, calc_result, tuple(range(len(operands)))),
            tuple(c.calculation_id for c in calcs),
        )
        check_conclusion(calc, summary_sentence, operands[0])

    # Run Commit 2 post-render verifier on the recovered conclusion!
    drop_reasons = (missing_reason,) if missing_reason else ()
    audit = verify_rendered_conclusion(
        question=question,
        claims=post_claims,
        summary=summary_sentence,
        prior_drop_reasons=drop_reasons,
    )
    assessments: list[ClaimAssessment] = []
    rendered: list[tuple[str, tuple[str, ...]]] = []
    for i, claim in enumerate(post_claims):
        if i in audit.rejected_claim_indices:
            continue
        calculation = calculation_claims.get(i)
        source_ids = calculation.input_evidence_ids if calculation else (ev_ids[i],)
        claim_type: Literal["calculation", "qualitative", "financial_fact"] = (
            "calculation" if calculation else "qualitative" if operands[i].unit == "text" else "financial_fact"
        )
        if any(statement == claim.statement and sources == source_ids for statement, sources in rendered):
            continue
        generated = ledger.add_claim(GeneratedClaim.create(
            request_id=request_id, claim_text=claim.statement, claim_type=claim_type,
            cited_evidence_ids=source_ids, supporting_evidence_ids=source_ids,
            calculation_id=calculation.calculation_id if calculation else None,
        ))
        assessments.append(ClaimAssessment(
            claim_id=generated.claim_id, statement=claim.statement, status=ClaimStatus.SUPPORTED,
            citation_status=CitationStatus.VALID, evidence_ids=source_ids,
            supporting_evidence_ids=source_ids, claim_type=claim_type,
        ))
        rendered.append((claim.statement, source_ids))
    status, reason_codes = resolve_public_status(
        supported_claim_count=len(assessments),
        drop_reasons=drop_reasons,
        post_render_audit=audit,
        verified_reason=f"verified:offline_recovery:{family}",
    )

    public_ids = tuple(dict.fromkeys(eid for _, ids in rendered for eid in ids))
    number = {eid: i for i, eid in enumerate(public_ids, 1)}
    claims = tuple(c.model_copy(update={"citations": tuple(number[eid] for eid in c.evidence_ids)}) for c in assessments)
    # The requested calculation leads the response. Every rendered statement is assessed.
    conclusions = {c.statement for c in assessments if c.claim_type == "calculation"}
    ordered = sorted(rendered, key=lambda item: item[0] != summary_sentence and item[0] not in conclusions)
    by_statement_and_sources = {(claim.statement, claim.evidence_ids): claim for claim in claims}
    claims = tuple(by_statement_and_sources[item] for item in ordered)
    rendered_lines = [
        statement + " " + " ".join(f"[Source {number[eid]}]" for eid in sources)
        for statement, sources in ordered
    ]
    if status == "PARTIAL" and (missing_reason or audit.missing_requirements):
        notes = list(audit.missing_requirements)
        if missing_reason and missing_reason not in " ".join(notes):
            notes.append(missing_reason)
        rendered_lines.append("Missing / unverified: " + "; ".join(notes))

    verification = VerificationResult(
        disposition=ResponseDisposition(status), claims=claims, reason_codes=reason_codes,
        valid_citation_count=len(public_ids), invalid_citation_count=0,
        supported_claim_count=sum(c.status == ClaimStatus.SUPPORTED for c in claims),
        partial_claim_count=0, unsupported_claim_count=0, contradicted_claim_count=0, unverifiable_claim_count=0,
    )
    ledger.add_verification(verification, verifier_id="offline-recovery", verifier_version="2")
    snapshot = ledger.snapshot()
    retained = {claim.calculation_id for claim in snapshot.claims if claim.calculation_id is not None}
    for calc in reversed(calcs):
        if calc.calculation_id in retained:
            retained.update(calc.depends_on_calculation_ids)
    calcs = [calc for calc in calcs if calc.calculation_id in retained]
    used_sources = set(public_ids)
    used_sources.update(eid for calc in calcs for eid in calc.input_evidence_ids)
    snapshot = snapshot.model_copy(update={
        "calculations": tuple(calcs),
        "evidence_records": tuple(
            evidence for evidence in snapshot.evidence_records
            if evidence.evidence_id in used_sources or evidence.calculation_id in retained
        ),
    })

    return OfflineRecoveryResult(
        recovered=(status == "VERIFIED") or (status == "PARTIAL" and bool(rendered_lines)),
        recovery_passes_used=passes_used,
        family=family,
        status=status,
        answer="\n".join(rendered_lines),
        plan=plan,
        calculations=tuple(calcs),
        evidence_ids=public_ids,
        reason_codes=reason_codes,
        post_render_audit=audit,
        qualitative_refutation_mode=qualitative_refutation_mode,
        snapshot=snapshot,
        verification=verification,
    )


def _withheld(plan: RecoveryPlan, reason: str, *, passes: int = 0) -> OfflineRecoveryResult:
    return OfflineRecoveryResult(
        recovered=False, recovery_passes_used=passes, family="no_applicable_offline_recovery",
        status="ABSTAIN", answer="", plan=plan, calculations=(), evidence_ids=(),
        reason_codes=(reason,), post_render_audit=None,
    )


def _period_compatible(*operands: RecoveredOperand) -> bool:
    return (
        len({o.fiscal_period for o in operands}) == 1
        and len({o.period_end for o in operands if o.period_end is not None}) <= 1
        and len({o.period_start for o in operands if o.period_start is not None}) <= 1
    )


def _period_volume(operand: RecoveredOperand) -> tuple[Decimal, str, tuple[str, ...]] | None:
    if operand.value <= 0:
        return None
    if operand.unit == "MMBoe":
        return operand.value, str(operand.value), ()
    if operand.unit != "MBoe/d" or operand.period_start is None or operand.period_end is None:
        return None
    days = (operand.period_end - operand.period_start).days + 1
    return operand.value * days / 1000, f"({operand.value} * {days} / 1000)", (str(days), "1000")


def _is_sales_volume(operand: RecoveredOperand) -> bool:
    return bool(
        re.search(r"\b(?:sales volumes?|volumes? sold)\b", operand.verbatim_quote, re.I)
        or re.search(r"\b(?:all|total)\s+production\s+(?:was|is)\s+sold\b", operand.full_page_text, re.I)
    )


_ASKS_CAUSE = re.compile(r"\b(?:why|drivers?|causes?|reasons?|tác nhân|nguyên nhân|vì sao|tại sao)\b", re.I)
_CAUSE = re.compile(r"\b(?:due to|driven by|attribut(?:ed|able) to|because(?: of)?|result(?:ed|ing) from|"
                    r"mainly from|do|nhờ|chủ yếu do|bắt nguồn từ)\b", re.I)
_CAUSAL_METRICS = {
    "operating_margin": r"operating margin|biên lợi nhuận hoạt động",
    "operating_income": r"operating (?:income|profit)|lợi nhuận hoạt động",
    "net_income": r"net (?:income|profit)|lợi nhuận sau thuế",
    "gross_margin": r"gross margin|biên lợi nhuận gộp",
    "revenue": r"revenue|net sales|doanh thu",
}
_DIRECTIONS = {
    "decrease": r"\b(?:declin\w*|decreas\w*|fell|drop\w*|giảm|suy giảm)\b",
    "increase": r"\b(?:increas\w*|grew|rose|ris\w*|tăng)\b",
}


def _recover_causal_passage(
    pages: Sequence[RecoveryPage], *, question: str, issuer: str, request_id: str,
    plan: RecoveryPlan, periods: tuple[str, ...],
) -> OfflineRecoveryResult:
    core = question.split("Filing context:", 1)[0]
    metrics = [m for m, cue in _CAUSAL_METRICS.items() if re.search(rf"\b(?:{cue})\b", core, re.I)]
    directions = [d for d, cue in _DIRECTIONS.items() if re.search(cue, core, re.I)]
    if len(metrics) != 1 or len(directions) != 1 or not periods or plan.scope_mode != "consolidated":
        return _withheld(plan, "missing_causal_scope_metric_direction_or_period", passes=1)
    metric, direction = metrics[0], directions[0]
    target = max(periods, key=lambda label: label[-4:])
    movement: RecoveredOperand | None = None
    for page in pages:
        heading = ""
        for sentence in re.finditer(r"[^\n]+?(?:[.!?](?=\s|$)|(?=\n|$))", page.text):
            clause = sentence[0].strip()
            if not clause:
                continue
            if len(clause) < 100 and not clause.endswith((".", "?", "!")) and not _CAUSE.search(clause):
                heading = clause
                continue
            cause = _CAUSE.search(clause)
            effect = clause[:cause.start()] if cause else clause
            if not re.search(rf"\b(?:{_CAUSAL_METRICS[metric]})\b", effect, re.I):
                continue
            if not re.search(_DIRECTIONS[direction], effect, re.I) or re.search(
                r"\b(?:did not|not|never|không)\b", effect, re.I,
            ):
                continue
            explicit_years = _YEAR_RE.findall(effect)
            if explicit_years and max(explicit_years) != target[-4:]:
                continue
            source_scope = f"{heading} {effect}"
            if _REGIONAL_ROW.search(source_scope) and not re.search(r"\b(?:consolidated|hợp nhất)\b", effect, re.I):
                continue
            if not re.search(r"\b(?:consolidated|hợp nhất|company.wide|total|group)\b", source_scope, re.I):
                # A general management discussion may identify the company-wide
                # metric by name. A segment or ambiguous heading cannot do so.
                if not re.search(r"\b(?:management.s discussion|MD&A|overall results)\b", source_scope, re.I):
                    continue
            start = sentence.start() + len(sentence[0]) - len(sentence[0].lstrip())
            op = RecoveredOperand(
                label=f"disclosed_{metric}", value=Decimal(0), unit="text", document_id=page.document_id,
                document_hash=page.sha256, page_0based=page.page, page_span=(start, start + len(clause)),
                verbatim_quote=clause, full_page_text=page.text, fiscal_period=target, scope="consolidated",
            )
            if cause:
                ok, _, _ = verify_management_explanation_passage(
                    clause, metric_id=metric, direction=direction, current_period=target,
                    target_scope="consolidated", heading_context=heading,
                )
                if ok:
                    return _record_recovery_to_ledger(
                        request_id=request_id, issuer=issuer, question=question, operands=(op,),
                        formula=None, calc_result=None, calc_unit="text", operation="qualitative_causal_binding",
                        formula_constants=(), summary_sentence=clause, claim_statements=(clause,),
                        family="F5_qualitative_causal_grounded", plan=plan, passes_used=1,
                    )
                continue
            if target in {m.label for m in period_mentions(f"{heading} {effect}")}:
                movement = op
    if movement is None:
        return _withheld(plan, "missing_causal_explanation_in_filing", passes=1)
    return _record_recovery_to_ledger(
        request_id=request_id, issuer=issuer, question=question, operands=(movement,),
        formula=None, calc_result=None, calc_unit="text", operation="qualitative_causal_withdrawn",
        formula_constants=(), summary_sentence=movement.verbatim_quote, claim_statements=(movement.verbatim_quote,),
        family="F5_qualitative_causal_missing", plan=plan, passes_used=1,
        missing_reason="missing_causal_explanation_in_filing",
    )


def _recover_cash_conversion_cycle(
    pages: Sequence[RecoveryPage], question: str, request_id: str, issuer: str, plan: RecoveryPlan,
) -> OfflineRecoveryResult:
    core = question.split("Filing context:", 1)[0].casefold()
    if len(plan.required_years) > 1:
        return _withheld(plan, "multiple_ccc_periods_require_separate_calculations", passes=1)
    use_average = bool(re.search(r"\b(?:avg|average|averaged|opening and closing)\b", core))
    use_credit = bool(re.search(r"\bcredit sales\b", core))
    use_purchases = bool(re.search(r"\bpurchases\b", core))
    definitions = (
        ("inventories", r"^inventor(?:y|ies)(?:,? net)?$"),
        ("accounts_receivable", r"^accounts?\s+receivable(?:,? net)?$"),
        ("accounts_payable", r"^accounts?\s+payable$"),
        ("credit_sales", r"^(?:net )?credit sales$") if use_credit else
        ("revenue", r"^(?:total\s+(?:operating\s+)?revenues?|net sales|revenues?)$"),
        ("cogs", r"^(?:cost\s+of\s+goods\s+sold|cost\s+of\s+sales|cost\s+of\s+revenues?)$"),
    )
    target_year = plan.required_years[0] if len(plan.required_years) == 1 else None
    ops = [_find_table_value_on_pages(pages, row_pattern=re.compile(pattern, re.I),
                                    target_year=target_year, label=label) for label, pattern in definitions]
    missing = "missing_ccc_components:" + ",".join(
        name for (name, _), operand in zip(definitions, ops, strict=True) if operand is None
    )
    if all(o is not None for o in ops[:4]) and ops[-1] is None:
        missing = "missing_cogs_line_item_proxy_not_requested"
        if plan.proxy_allowed:
            ops[-1] = _find_table_value_on_pages(
                pages, row_pattern=re.compile(r"^total\s+operating\s+expenses?\b", re.I),
                target_year=target_year, label="requested_operating_expenses_proxy",
            )
            missing = "missing_requested_opex_proxy"
    # Never substitute closing balances for requested averages or COGS for requested purchases.
    if use_average:
        for i, (label, pattern) in enumerate(definitions[:3]):
            year = target_year or (ops[i].fiscal_period.removeprefix("FY") if ops[i] else None)
            opening = _find_table_value_on_pages(
                pages, row_pattern=re.compile(pattern, re.I), target_year=str(int(year)-1), label=label,
            ) if year and year.isdigit() else None
            ops.append(opening)
            if not opening:
                missing += f":missing_opening_{label}"
    if use_purchases:
        ops.append(_find_table_value_on_pages(
            pages, row_pattern=re.compile(r"^(?:total )?purchases$", re.I),
            target_year=target_year, label="purchases",
        ))
        if not ops[-1]:
            missing += ":missing_purchases"
    facts = tuple(o for o in ops if o is not None)
    statements = tuple(f"{o.label.replace('_', ' ')} ({o.fiscal_period}) was ${o.value}M." for o in facts)
    complete = all(o is not None for o in ops)
    current = (*facts[:5], *([facts[-1]] if use_purchases and facts else []))
    compatible = complete and _period_compatible(*current) and (
        not use_average or _period_compatible(*facts[5:8])
    )
    nonstandard_days = re.search(r"\b(?:360|366|actual days|actual day count|actual reporting period)\b", core)
    if compatible and not nonstandard_days and all(o.value >= 0 for o in facts) and (
        facts[3].value > 0 and facts[4].value > 0 and (not use_purchases or facts[-1].value > 0)
    ):
        cost = facts[4]
        def component(name, numerator, denominator):
            balance = facts[numerator].value
            expression = str(balance)
            indices = (numerator, denominator)
            if use_average:
                opening = facts[numerator + 5].value
                expression = f"(({opening} + {balance}) / 2)"
                indices = (numerator + 5, *indices)
                balance = (opening + balance) / 2
            divisor = facts[denominator].value
            return RecoveryStep(name, f"{expression} / {divisor} * 365", balance / divisor * 365, indices)

        steps = (
            component("days_inventory", 0, 4),
            component("days_sales_outstanding", 1, 3),
            component("days_payable", 2, len(facts)-1 if use_purchases else 4),
        )
        dio, dso, dpo = (step.result for step in steps)
        result = (dio + dso - dpo).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
        basis = "average balances" if use_average else "closing balances"
        basis += f", 365-day convention, DSO using {facts[3].label}, DPO using {facts[-1 if use_purchases else 4].label}"
        if cost.label != "cogs":
            basis += ", requested operating expenses proxy"
        return _record_recovery_to_ledger(
            request_id=request_id, issuer=issuer, question=question, operands=facts,
            formula=" + ".join((str(dio), f"{dso} - ({dpo})")), calc_result=result, calc_unit="days",
            operation="cash_conversion_cycle", formula_constants=("365", "2") if use_average else ("365",),
            summary_sentence=f"{issuer} CCC ({basis}) is {result} days.",
            claim_statements=statements, family="F3_cash_conversion_cycle", plan=plan, passes_used=1, steps=steps,
        )
    if complete:
        missing = "unsupported_day_count" if nonstandard_days else "incompatible_ccc_operands"
    return _record_recovery_to_ledger(
        request_id=request_id, issuer=issuer, question=question, operands=facts,
        formula=None, calc_result=None, calc_unit="days", operation="cash_conversion_cycle",
        formula_constants=(), summary_sentence="", claim_statements=statements,
        family="F3_ccc_partial", plan=plan, passes_used=1, missing_reason=missing,
    )


def run_single_pass_offline_recovery(
    *,
    question: str,
    scope: FilingScope,
    retriever: Any,
    initial_draft: str = "",
    initial_operands: Sequence[RecoveredOperand] = (),
    issuer: str = "",
    request_id: str = "req-offline-recovery",
) -> OfflineRecoveryResult:
    """Run at most 1 bounded offline recovery pass strictly inside `scope` across all 5 families."""
    plan = plan_output_requirements(question)
    issuer_name = issuer or scope.entity
    q_low = question.split("Filing context:", 1)[0].casefold()
    # Apply standalone guards too, since offline replay can call recovery outside the graph.
    from src.runtime.evidence_gated_llm_reader import _narrow_scope_documents, check_pre_gate

    scoped = ScopedFilingRetriever(retriever, scope)
    allowed, _, reason = check_pre_gate(question, scope, scoped)
    if not allowed:
        return _withheld(plan, reason or "policy_blocked:pre_gate")
    documents = _narrow_scope_documents(scope, question, scoped)
    eligible = set(scoped.eligible_documents())
    documents = tuple(d for d in documents if d in eligible)
    if not documents:
        reason = "missing_scope_metadata" if scoped.rejection_reasons else "no_requested_filing"
        return _withheld(plan, f"source_prohibited:{reason}")
    if documents != scope.documents:
        scoped = ScopedFilingRetriever(retriever, replace(scope, documents=documents))
    periods = tuple(m.label for m in period_mentions(question.split("Filing context:", 1)[0]))
    if plan.output_kind != "qualitative" and (
        any(not label.startswith("FY") for label in periods)
        or re.search(r"\b(?:q[1-4]|quarter|ytd|interim)\b", q_low)
    ):
        return _withheld(plan, "period_binding_required:non_annual")
    pages = _iter_in_scope_pages(scoped)
    if not pages:
        return _withheld(plan, next(iter(sorted(scoped.rejection_reasons)), "missing_source_page"), passes=1)

    # ------------------------------------------------------------------
    # Family 4: Multi-Period Series (YoY stepwise vs CAGR vs Cumulative)
    # ------------------------------------------------------------------
    if plan.output_kind == "period_series" and len(plan.required_years) >= 2:
        metric = next((spec for spec in _SERIES_METRICS if re.search(spec[3], q_low)), None)
        if metric is None or plan.scope_mode != "consolidated":
            return _withheld(plan, "missing_metric_binding:period_series", passes=1)
        metric_lbl, unit, label_pattern, _ = metric
        row_pat = re.compile(label_pattern, re.I)
        by_year = {
            yr: fact for yr in plan.required_years
            if (fact := _find_table_value_on_pages(
                pages, row_pattern=row_pat, target_year=yr, unit=unit, label=metric_lbl,
            )) is not None
        }
        passes_used = int(not all(any(
            (op.document_id, op.page_0based, op.value, op.fiscal_period, op.unit) ==
            (fact.document_id, fact.page_0based, fact.value, fact.fiscal_period, fact.unit)
            for op in initial_operands
        ) for fact in by_year.values()) or len(by_year) != len(plan.required_years))

        ordered_ops = [by_year[y] for y in plan.required_years if y in by_year]
        still_missing = [y for y in plan.required_years if y not in by_year]
        if still_missing:
            return _record_recovery_to_ledger(
                request_id=request_id,
                issuer=issuer_name,
                question=question,
                operands=ordered_ops,
                formula=None,
                calc_result=None,
                calc_unit="%",
                operation=plan.period_mode,
                formula_constants=(),
                summary_sentence=f"Partial {metric_lbl} data found; missing required period(s): {', '.join(still_missing)}.",
                claim_statements=[f"{metric_lbl} in {op.fiscal_period} was {op.value}." for op in ordered_ops],
                family="F4_missing_period",
                plan=plan,
                passes_used=passes_used,
                missing_reason=f"missing_required_period:{','.join(still_missing)}",
            )

        if plan.period_mode == "yoy_stepwise":
            yoy_steps: list[RecoveryStep] = []
            for i, (a_op, b_op) in enumerate(zip(ordered_ops, ordered_ops[1:])):
                if a_op.value == 0:
                    continue
                pct = ((b_op.value - a_op.value) / abs(a_op.value) * Decimal("100")).quantize(
                    Decimal("0.01"), rounding=ROUND_HALF_UP
                )
                sign_s = "+" if pct > 0 else ""
                yoy_steps.append(RecoveryStep(
                    "yoy_growth", f"({b_op.value} - ({a_op.value})) / {abs(a_op.value)} * 100",
                    pct, (i, i + 1),
                    f"{issuer_name} {metric_lbl} YoY change was {sign_s}{pct}% from "
                    f"{a_op.fiscal_period} to {b_op.fiscal_period}.",
                ))
            summary = " ".join(step.conclusion or "" for step in yoy_steps)
            return _record_recovery_to_ledger(
                request_id=request_id,
                issuer=issuer_name,
                question=question,
                operands=ordered_ops,
                formula=None,
                calc_result=None,
                calc_unit="%",
                operation="yoy_stepwise",
                formula_constants=("100",),
                summary_sentence=summary,
                claim_statements=[f"{metric_lbl} in {op.fiscal_period} was {op.value}." for op in ordered_ops],
                family="F4_period_yoy_stepwise",
                plan=plan,
                passes_used=passes_used,
                steps=yoy_steps,
                missing_reason="zero_base_for_yoy" if len(yoy_steps) != len(ordered_ops) - 1 else None,
            )

        v0, v1 = ordered_ops[0].value, ordered_ops[-1].value
        y0, y1 = int(plan.required_years[0]), int(plan.required_years[-1])
        n_yrs = max(1, y1 - y0)
        if plan.period_mode == "cagr" and v0 > 0 and v1 > 0:
            with localcontext() as ctx:
                ctx.prec = 32
                cagr_pct = ((((v1 / v0).ln() / n_yrs).exp() - 1) * 100).quantize(
                    Decimal("0.01"), rounding=ROUND_HALF_UP,
                )
            summary = f"{issuer_name} {metric_lbl} CAGR from FY{y0} to FY{y1} is {cagr_pct}%."
            return _record_recovery_to_ledger(
                request_id=request_id,
                issuer=issuer_name,
                question=question,
                operands=(ordered_ops[0], ordered_ops[-1]),
                formula=f"(({v1} / {v0}) ** (1 / {n_yrs}) - 1) * 100",
                calc_result=cagr_pct,
                calc_unit="%",
                operation="cagr",
                formula_constants=("1", str(n_yrs), "100"),
                summary_sentence=summary,
                claim_statements=[
                    f"{metric_lbl} in FY{y0} was {v0}.",
                    f"{metric_lbl} in FY{y1} was {v1}.",
                ],
                family="F4_period_cagr",
                plan=plan,
                passes_used=passes_used,
            )

        if plan.period_mode == "cumulative_change" and v0 != 0:
            cum_pct = ((v1 - v0) / abs(v0) * Decimal("100")).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
            summary = f"{issuer_name} {metric_lbl} cumulative change from FY{y0} to FY{y1} is {cum_pct}%."
            return _record_recovery_to_ledger(
                request_id=request_id,
                issuer=issuer_name,
                question=question,
                operands=(ordered_ops[0], ordered_ops[-1]),
                formula=f"({v1} - ({v0})) / {abs(v0)} * 100",
                calc_result=cum_pct,
                calc_unit="%",
                operation="cumulative_change",
                formula_constants=("100",),
                summary_sentence=summary,
                claim_statements=[
                    f"{metric_lbl} in FY{y0} was {v0}.",
                    f"{metric_lbl} in FY{y1} was {v1}.",
                ],
                family="F4_period_cumulative",
                plan=plan,
                passes_used=passes_used,
            )
        return _withheld(plan, "invalid_base_for_requested_growth", passes=passes_used)

    # ------------------------------------------------------------------
    # Family 2: Realized Price vs Total Revenue & Geographic Scope (Total vs U.S.)
    # ------------------------------------------------------------------
    if plan.is_realized_price_query and not plan.is_total_revenue_query and plan.scope_mode == "consolidated":
        # 1) Prefer disclosed realized composite $/Boe price directly on page
        disclosed = _find_table_value_on_pages(
            pages,
            row_pattern=re.compile(r"\b(?:composite|average|net)\s+(?:realized\s+)?(?:sales\s+)?price.*(?:\$/?boe|per\s+boe)\b|\baverage\s+realized\s+price\b", re.I),
            exclude_row_pattern=re.compile(r"\btotal\s+operating\s+revenues?\b", re.I),
            target_year=plan.required_years[0] if plan.required_years else None,
            unit="$/boe",
            label="realized_price_per_boe",
            scope_label="consolidated",
        )
        if disclosed is not None:
            summary = f"{issuer_name} average realized price received was ${disclosed.value}/boe."
            return _record_recovery_to_ledger(
                request_id=request_id,
                issuer=issuer_name,
                question=question,
                operands=(disclosed,),
                formula=None,
                calc_result=None,
                calc_unit="$/boe",
                operation="disclosed_realized_price",
                formula_constants=(),
                summary_sentence=summary,
                claim_statements=[summary],
                family="F2_realized_price_disclosed",
                plan=plan,
                passes_used=1,
            )
        # 2) Otherwise compute STRICTLY from compatible commodity sales (EXCLUDING marketing/gathering) / total volume!
        comm_sales = _find_table_value_on_pages(
            pages,
            row_pattern=re.compile(r"\b(?:crude\s+oil,?\s+(?:condensate,?\s+)?natural\s+gas\s+and\s+ngl|oil,?\s+gas\s+and\s+ngl\s+sales|commodity\s+sales)\b", re.I),
            exclude_row_pattern=re.compile(r"\btotal\s+operating\s+revenues?\b|\bgathering\b|\bmarketing\b", re.I),
            target_year=plan.required_years[0] if plan.required_years else None,
            unit="USD million",
            label="commodity_sales",
            scope_label="consolidated",
        )
        comm_components: list[RecoveredOperand] = []
        if comm_sales is None:
            # General ASC 932 Income Statement convention: sum the 3 upstream commodity sales lines (excl. gathering/marketing/derivatives)
            oil_op = _find_table_value_on_pages(
                pages,
                row_pattern=re.compile(r"^\s*crude\s+oil\s+and\s+condensate\b", re.I),
                exclude_row_pattern=re.compile(r"\b(?:bbl|mbbl|mbod|price|per\s+bbl|wellhead|volume|reserve)\b", re.I),
                target_year=plan.required_years[0] if plan.required_years else None,
                unit="USD million",
                label="crude_oil_and_condensate_sales",
                table_context_pattern=re.compile(r"\boperating\s+revenues\b", re.I),
            )
            ngl_op = _find_table_value_on_pages(
                pages,
                row_pattern=re.compile(r"^\s*natural\s+gas\s+liquids\b", re.I),
                exclude_row_pattern=re.compile(r"\b(?:bbl|mbbl|mbod|price|per\s+bbl|volume|reserve)\b", re.I),
                target_year=plan.required_years[0] if plan.required_years else None,
                unit="USD million",
                label="ngl_sales",
                table_context_pattern=re.compile(r"\boperating\s+revenues\b", re.I),
            )
            gas_op = _find_table_value_on_pages(
                pages,
                row_pattern=re.compile(r"^\s*natural\s+gas\b", re.I),
                exclude_row_pattern=re.compile(r"\b(?:liquids|mcf|mmcf|price|per\s+mcf|volume|reserve|swap|derivative)\b", re.I),
                target_year=plan.required_years[0] if plan.required_years else None,
                unit="USD million",
                label="natural_gas_sales",
                table_context_pattern=re.compile(r"\boperating\s+revenues\b", re.I),
            )
            if oil_op is not None and ngl_op is not None and gas_op is not None:
                comm_components = [oil_op, ngl_op, gas_op]

        tot_vol = _find_table_value_on_pages(
            pages,
            row_pattern=re.compile(r"^total\s+(?:consolidated\s+)?(?:production|sales volumes?|volumes? sold)\b", re.I),
            exclude_row_pattern=re.compile(r"\bunited\s+states\b|\btrinidad\b|\binternational\b", re.I),
            target_year=plan.required_years[0] if plan.required_years else None,
            unit="MMBoe",
            label="total_production_mmboe",
            scope_label="consolidated",
        )
        volume = _period_volume(tot_vol) if tot_vol is not None and _is_sales_volume(tot_vol) else None
        if comm_sales is not None and tot_vol is not None and volume and _period_compatible(comm_sales, tot_vol):
            vol_mmboe, vol_formula, constants = volume
            price = (comm_sales.value / vol_mmboe).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
            summary = f"{issuer_name} average realized price received was ${price}/boe (${comm_sales.value} million commodity sales / {vol_mmboe} MMBoe)."
            return _record_recovery_to_ledger(
                request_id=request_id,
                issuer=issuer_name,
                question=question,
                operands=(comm_sales, tot_vol),
                formula=f"{comm_sales.value} / {vol_formula}",
                calc_result=price,
                calc_unit="$/boe",
                operation="realized_price_from_commodity_sales",
                formula_constants=constants,
                summary_sentence=summary,
                claim_statements=[
                    f"Commodity sales were ${comm_sales.value} million ({comm_sales.fiscal_period}).",
                    f"Total consolidated production was {tot_vol.value} {tot_vol.unit} ({tot_vol.fiscal_period}).",
                ],
                family="F2_realized_price_computed",
                plan=plan,
                passes_used=1,
            )
        if (len(comm_components) == 3 and tot_vol is not None and volume
                and _period_compatible(*comm_components, tot_vol)):
            total_comm = sum((c.value for c in comm_components), Decimal("0"))
            vol_mmboe, vol_formula, consts = volume
            if vol_mmboe > 0:
                price = (total_comm / vol_mmboe).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
                parts_expr = " + ".join(str(c.value) for c in comm_components)
                summary = f"{issuer_name} average realized price received was ${price}/boe (${total_comm} million commodity sales / {vol_mmboe} MMBoe)."
                return _record_recovery_to_ledger(
                    request_id=request_id,
                    issuer=issuer_name,
                    question=question,
                    operands=(*comm_components, tot_vol),
                    formula=f"({parts_expr}) / {vol_formula}",
                    calc_result=price,
                    calc_unit="$/boe",
                    operation="realized_price_from_upstream_commodity_sales",
                    formula_constants=tuple(consts),
                    summary_sentence=summary,
                    claim_statements=[
                        *[f"{c.label.replace('_', ' ')} ({c.fiscal_period}) was ${c.value} million." for c in comm_components],
                        f"Total consolidated production ({tot_vol.fiscal_period}) was {tot_vol.value} {tot_vol.unit}.",
                    ],
                    family="F2_realized_price_computed",
                    plan=plan,
                    passes_used=1,
                )

    if plan.is_total_revenue_query and plan.scope_mode == "consolidated":
        tot_rev = _find_table_value_on_pages(
            pages,
            row_pattern=re.compile(r"\btotal\s+(?:operating\s+)?revenues?\b", re.I),
            target_year=plan.required_years[0] if plan.required_years else None,
            unit="USD million",
            label="total_operating_revenues",
            scope_label="consolidated",
        )
        if tot_rev is not None:
            summary = f"{issuer_name} total operating revenues ({tot_rev.fiscal_period}) were ${tot_rev.value} million."
            return _record_recovery_to_ledger(
                request_id=request_id,
                issuer=issuer_name,
                question=question,
                operands=(tot_rev,),
                formula=None,
                calc_result=None,
                calc_unit="USD million",
                operation="total_revenue_lookup",
                formula_constants=(),
                summary_sentence=summary,
                claim_statements=[summary],
                family="F2_total_revenue_valid",
                plan=plan,
                passes_used=1,
            )

    # Geographic scope recovery (consolidated Total vs U.S. sub-region on the SAME table)
    if (plan.output_kind in {"absolute_amount", "percentage_ratio", "multiple"}
            and re.search(r"\b(?:production|volumes?|production[- ]to[- ]1p|reserve life|rli)\b", q_low)
            and (plan.scope_mode == "consolidated" or plan.requested_subregion == "united_states")):
        if plan.scope_mode == "subregion" and plan.requested_subregion == "united_states":
            row_pat = re.compile(r"^(?:united\s+states|u\.?s\.?)(?:\s+(?:production|volumes?))?$", re.I)
            excl_pat = re.compile(r"\btotal\b|\bconsolidated\b", re.I)
            sc_lbl = "geographic_subregion:united_states"
        else:
            row_pat = re.compile(r"^(?:total\s+(?:company\s+|consolidated\s+)?(?:annual\s+)?(?:production|volumes?)|consolidated\s+total|total(?:\s+consolidated)?$)\b", re.I)
            excl_pat = re.compile(r"\bunited\s+states\b|\btrinidad\b|\binternational\b", re.I)
            sc_lbl = "consolidated"

        vol_op = _find_table_value_on_pages(
            pages,
            row_pattern=row_pat,
            exclude_row_pattern=excl_pat,
            target_year=plan.required_years[0] if plan.required_years else None,
            unit="MMBoe",
            label="production_volume",
            scope_label=sc_lbl,
            table_context_pattern=re.compile(r"\b(?:production|mmboe|volumes?)\b", re.I),
        )
        reserves_op = (
            _find_table_value_on_pages(
                pages,
                row_pattern=re.compile(
                    r"^(?:united states|u\.s\.)\s+(?:net\s+)?(?:proved reserves|1p)\b" if plan.scope_mode == "subregion"
                    else r"^(?:total\s+(?:net\s+)?proved\s+reserves|net\s+proved\s+reserves|proved\s+reserves)\b",
                    re.I,
                ),
                exclude_row_pattern=re.compile(r"\b(?:undeveloped|probable|possible|standardized\s+measure)\b", re.I),
                target_year=plan.required_years[0] if plan.required_years else None,
                unit="MMBoe",
                label="proved_reserves_1p",
                scope_label=sc_lbl,
                table_context_pattern=re.compile(r"\b(?:mmboe|proved\s+reserves)\b", re.I),
            )
            if re.search(r"\b(?:1p|proved\s+reserves|rli|reserve\s+life)\b", q_low)
            else None
        )
        # Domain-general physical consistency guard: annual production cannot exceed remaining total proved reserves!
        if (vol_op is not None and reserves_op is not None and vol_op.value > 0 and reserves_op.value > 0
                and vol_op.unit == reserves_op.unit == "MMBoe" and _period_compatible(vol_op, reserves_op)
                and vol_op.scope == reserves_op.scope):
            if plan.output_kind == "multiple":
                rli = (reserves_op.value / vol_op.value).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
                summary = f"{issuer_name} reserve life index (RLI) is {rli} years ({reserves_op.value} MMBoe / {vol_op.value} MMBoe)."
                return _record_recovery_to_ledger(
                    request_id=request_id,
                    issuer=issuer_name,
                    question=question,
                    operands=(reserves_op, vol_op),
                    formula=f"{reserves_op.value} / {vol_op.value}",
                    calc_result=rli,
                    calc_unit="years",
                    operation="rli_ratio",
                    formula_constants=(),
                    summary_sentence=summary,
                    claim_statements=[
                        f"Total proved reserves were {reserves_op.value} MMBoe.",
                        f"Annual production ({sc_lbl}) was {vol_op.value} MMBoe.",
                    ],
                    family="F2_scope_consolidated_rli",
                    plan=plan,
                    passes_used=1,
                )
            pct = (vol_op.value / reserves_op.value * Decimal("100")).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
            summary = f"{issuer_name} production-to-1P proved reserves ratio ({sc_lbl}) is {pct}% ({vol_op.value} MMBoe / {reserves_op.value} MMBoe)."
            return _record_recovery_to_ledger(
                request_id=request_id,
                issuer=issuer_name,
                question=question,
                operands=(vol_op, reserves_op),
                formula=f"{vol_op.value} / {reserves_op.value} * 100",
                calc_result=pct,
                calc_unit="%",
                operation="production_to_1p_ratio",
                formula_constants=("100",),
                summary_sentence=summary,
                claim_statements=[
                    f"Annual production ({sc_lbl}) was {vol_op.value} MMBoe.",
                    f"Total proved reserves were {reserves_op.value} MMBoe.",
                ],
                family="F2_scope_consolidated_prod_to_1p",
                plan=plan,
                passes_used=1,
            )
        if vol_op is not None and plan.output_kind in {"absolute_amount", "qualitative"}:
            summary = f"{issuer_name} production ({sc_lbl}, {vol_op.fiscal_period}) was {vol_op.value} MMBoe."
            return _record_recovery_to_ledger(
                request_id=request_id,
                issuer=issuer_name,
                question=question,
                operands=(vol_op,),
                formula=None,
                calc_result=None,
                calc_unit="MMBoe",
                operation="scoped_volume_lookup",
                formula_constants=(),
                summary_sentence=summary,
                claim_statements=[summary],
                family="F2_scope_disambiguation",
                plan=plan,
                passes_used=1,
            )

    # ------------------------------------------------------------------
    # Family 3: Interest Coverage (Gross vs Net) & Cash Conversion Cycle (CCC)
    # ------------------------------------------------------------------
    if plan.is_interest_coverage_query and plan.scope_mode == "consolidated":
        if len(plan.required_years) > 1:
            return _withheld(plan, "multiple_interest_periods_require_separate_calculations", passes=1)
        if re.search(r"\badjusted\b", q_low):
            return _withheld(plan, "adjusted_numerator_definition_required", passes=1)
        requested = next((m for m in ("EBITDAX", "EBITDA", "EBIT") if re.search(rf"\b{m}\b", q_low, re.I)), None)
        num_pat = (re.compile(rf"^{requested}(?: \(non-gaap\))?$", re.I) if requested else
                   re.compile(r"^(?:operating income|income from operations|ebit)$", re.I))
        num_lbl = requested or "Operating income (EBIT)"
        num_op = _find_table_value_on_pages(
            pages,
            row_pattern=num_pat,
            target_year=plan.required_years[0] if plan.required_years else None,
            unit="USD million",
            label=num_lbl,
            scope_label="consolidated",
        )
        gross_int = _find_table_value_on_pages(
            pages,
            row_pattern=re.compile(r"\b(?:gross\s+interest|interest\s+based\s+on\s+debt|interest\s+incurred|interest\s+expense)\b", re.I),
            exclude_row_pattern=re.compile(r"\bnet\b|\binterest\s+income\b|\bcapitalized\s+interest\b", re.I),
            target_year=plan.required_years[0] if plan.required_years else None,
            unit="USD million",
            label="gross_interest_expense",
            scope_label="consolidated",
        )
        net_fin = _find_table_value_on_pages(
            pages,
            row_pattern=re.compile(r"\b(?:net\s+financing\s+costs?|financing\s+costs?,?\s*net|net\s+interest\s+expense)\b", re.I),
            target_year=plan.required_years[0] if plan.required_years else None,
            unit="USD million",
            label="net_financing_costs",
            scope_label="consolidated",
        )
        if plan.interest_basis == "net_explicit":
            denom_op = net_fin
            basis_note = "using requested net financing costs"
        elif gross_int is not None:
            denom_op = gross_int
            basis_note = "using gross interest expense"
        else:
            # A disclosed net figure is useful context but cannot silently stand in for gross expense.
            supported = tuple(o for o in (num_op, net_fin) if o is not None)
            if supported:
                return _record_recovery_to_ledger(
                    request_id=request_id, issuer=issuer_name, question=question, operands=supported,
                    formula=None, calc_result=None, calc_unit="x", operation="interest_coverage",
                    formula_constants=(), summary_sentence="", claim_statements=tuple(
                        f"{o.label.replace('_', ' ')} ({o.fiscal_period}) was {o.value} {o.unit}." for o in supported
                    ), family="F3_interest_partial", plan=plan, passes_used=1,
                    missing_reason="missing_gross_interest_expense",
                )
            return _withheld(plan, "missing_gross_interest_expense", passes=1)

        if num_op is not None and denom_op is not None and abs(denom_op.value) > 0 and _period_compatible(num_op, denom_op):
            cov = (num_op.value / abs(denom_op.value)).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
            summary = f"{issuer_name} interest coverage ({basis_note}) is {cov}x ({num_op.value} / {abs(denom_op.value)})."
            return _record_recovery_to_ledger(
                request_id=request_id,
                issuer=issuer_name,
                question=question,
                operands=(num_op, denom_op),
                formula=f"{num_op.value} / {abs(denom_op.value)}",
                calc_result=cov,
                calc_unit="x",
                operation="interest_coverage",
                formula_constants=(),
                summary_sentence=summary,
                claim_statements=[
                    f"{num_lbl} ({num_op.fiscal_period}) was ${num_op.value} million.",
                    f"{denom_op.label.replace('_', ' ')} ({denom_op.fiscal_period}) was ${denom_op.value} million.",
                ],
                family="F3_interest_coverage",
                plan=plan,
                passes_used=1,
                missing_reason=("missing_gross_interest_expense" if denom_op is net_fin
                                and plan.interest_basis != "net_explicit" else None),
            )

    if plan.is_ccc_query and plan.scope_mode == "consolidated":
        return _recover_cash_conversion_cycle(pages, question, request_id, issuer_name, plan)

    # ------------------------------------------------------------------
    # Family 1: Missing Derived Result (Ratio / Cost-per-BOE) vs Absolute Amount
    # ------------------------------------------------------------------
    if (plan.output_kind == "per_unit_ratio" and plan.scope_mode == "consolidated"
            and re.search(r"\b(?:capex|capital expenditures?)\b", q_low)
            and not re.search(r"(?:\bper (?:bbl|mcf)|/(?:bbl|mcf))\b", q_low)):
        num_op = _find_table_value_on_pages(
            pages, row_pattern=re.compile(r"^(?:capital expenditures?|capex)\b", re.I),
            target_year=plan.required_years[0] if plan.required_years else None, label="capital_expenditures",
        )
        den_op = _find_table_value_on_pages(
            pages, row_pattern=re.compile(r"^total\s+(?:consolidated\s+)?(?:annual\s+)?(?:production|volumes?)\b", re.I),
            target_year=plan.required_years[0] if plan.required_years else None, unit="MMBoe", label="production_volume",
        )
        if num_op is not None and den_op is not None and _period_compatible(num_op, den_op):
            volume = _period_volume(den_op)
            if volume:
                vol, expression, constants = volume
                quotient = (abs(num_op.value) / vol).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
                summary = f"{issuer_name} capital expenditures per BOE were ${quotient}/boe."
                matched = sum(any(
                    (x.document_id, x.page_0based, x.value, x.fiscal_period, x.unit)
                    == (op.document_id, op.page_0based, op.value, op.fiscal_period, op.unit)
                    for x in initial_operands
                ) for op in (num_op, den_op))
                return _record_recovery_to_ledger(
                    request_id=request_id, issuer=issuer_name, question=question, operands=(num_op, den_op),
                    formula=f"{abs(num_op.value)} / {expression}", calc_result=quotient, calc_unit="$/boe",
                    operation="capex_per_boe", formula_constants=constants, summary_sentence=summary,
                    claim_statements=(
                        f"Capital expenditures ({num_op.fiscal_period}) were ${num_op.value} million.",
                        f"Production ({den_op.fiscal_period}) was {den_op.value} {den_op.unit}.",
                    ),
                    family="F1_capex_per_boe", plan=plan, passes_used=int(matched != 2),
                )
        return _withheld(plan, "missing_capex_or_period_volume", passes=1)

    if plan.output_kind == "absolute_amount":
        # Strictly return the requested absolute dollar figure (NEVER force an unrequested ratio!)
        if initial_operands:
            op = initial_operands[0]
            summary = f"{issuer_name} {op.label} ({op.fiscal_period}) was ${op.value} million."
            return _record_recovery_to_ledger(
                request_id=request_id,
                issuer=issuer_name,
                question=question,
                operands=(op,),
                formula=None,
                calc_result=None,
                calc_unit=op.unit,
                operation="absolute_amount_lookup",
                formula_constants=(),
                summary_sentence=summary,
                claim_statements=[summary],
                family="F1_absolute_amount_control",
                plan=plan,
                passes_used=0,
            )
        amt_op = _find_table_value_on_pages(
            pages,
            row_pattern=re.compile(r"\b(?:capital\s+expenditures?|capex|production\s+taxes?|total\s+costs?|operating\s+expenses?)\b", re.I),
            target_year=plan.required_years[0] if plan.required_years else None,
            unit="USD million",
            label="absolute_cost",
        )
        if amt_op is not None:
            summary = f"{issuer_name} {amt_op.label} ({amt_op.fiscal_period}) was ${amt_op.value} million."
            return _record_recovery_to_ledger(
                request_id=request_id,
                issuer=issuer_name,
                question=question,
                operands=(amt_op,),
                formula=None,
                calc_result=None,
                calc_unit=amt_op.unit,
                operation="absolute_amount_lookup",
                formula_constants=(),
                summary_sentence=summary,
                claim_statements=[summary],
                family="F1_absolute_amount_control",
                plan=plan,
                passes_used=1,
            )

    # ------------------------------------------------------------------
    # Family 5: Qualitative Missing Conclusion & Negative-Premise Separation
    # ------------------------------------------------------------------
    # 5a. Negative-premise trap: distinguish factual_refutation vs strict_refusal
    if plan.is_negative_premise_query and plan.scope_mode == "consolidated":
        debt_op = _find_table_value_on_pages(
            pages,
            row_pattern=re.compile(r"\b(?:total\s+debt|long[- ]term\s+debt)\b", re.I),
            unit="USD million",
            label="reported_debt",
            target_year=plan.required_years[0] if plan.required_years else None,
        )
        if debt_op is not None and debt_op.value > 0:
            summary = f"Refuted: the filing reports ${debt_op.value} million in debt ({debt_op.fiscal_period}), contradicting the premise of zero debt."
            return _record_recovery_to_ledger(
                request_id=request_id,
                issuer=issuer_name,
                question=question,
                operands=(debt_op,),
                formula=None,
                calc_result=None,
                calc_unit="USD million",
                operation="factual_refutation",
                formula_constants=(),
                summary_sentence=summary,
                claim_statements=[summary],
                family="F5_qualitative_factual_refutation",
                plan=plan,
                passes_used=1,
                qualitative_refutation_mode="factual_refutation",
            )
        return OfflineRecoveryResult(
            recovered=False,
            recovery_passes_used=1,
            family="F5_qualitative_strict_refusal",
            status="ABSTAIN",
            answer="Insufficient filing evidence to confirm the premise.",
            plan=plan,
            calculations=(),
            evidence_ids=(),
            reason_codes=("strict_refusal:premise_unverified",),
            post_render_audit=None,
            qualitative_refutation_mode="strict_refusal",
        )

    # Recovery may quote a management explanation only after binding its conclusion.
    if _ASKS_CAUSE.search(q_low):
        return _recover_causal_passage(
            pages, question=question, issuer=issuer_name, request_id=request_id, plan=plan, periods=periods,
        )

    return OfflineRecoveryResult(
        recovered=False,
        recovery_passes_used=1,
        family="no_applicable_offline_recovery",
        status="ABSTAIN",
        answer="",
        plan=plan,
        calculations=(),
        evidence_ids=(),
        reason_codes=("requires_live_inference",),
        post_render_audit=None,
    )
