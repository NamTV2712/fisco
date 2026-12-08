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
from dataclasses import dataclass
from decimal import Decimal, DecimalException, InvalidOperation, ROUND_HALF_UP
from typing import Any, Literal, Sequence

from src.ledger.evidence_ledger import EvidenceLedger
from src.ledger.models import (
    CalculationInputTerm,
    DerivedCalculation,
    EvidenceRecord,
    EvidenceSourceType,
    GeneratedClaim,
)
from src.research.filing_scope import FilingScope
from src.verification.conclusion_verifier import (
    PostRenderAuditResult,
    PostRenderClaimInput,
    resolve_public_status,
    verify_rendered_conclusion,
)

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
_YEAR_RE = re.compile(r"(?:(?i:FY)\s*)?(?<![0-9])(20[0-3]\d)(?![0-9])")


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
    proxy_allowed = bool(re.search(r"\bproxy\b|\busing\s+(?:total\s+)?operating\s+expenses\b|\bopex\s+proxy\b", low))
    is_negative_premise = bool(
        re.search(r"\b(?:confirm\s+that|verify\s+that|did\s+.+\s+have\s+zero|had\s+no\s+debt|without\s+any|never\s+incurred)\b", low)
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
        if v == v.to_integral_value() and Decimal(2000) <= abs(v) <= Decimal(2035):
            continue
        out.append(v)
    return out


def _iter_in_scope_pages(retriever: Any, scope: FilingScope) -> list[tuple[str, int, str, str | None]]:
    """Iterate strictly over pages allowed by FilingScope (respecting issuer, pinned_document, cutoff/generation)."""
    allowed_docs = (scope.pinned_document,) if scope.pinned_document else scope.documents
    get_page = getattr(retriever, "get_source_page", None)
    get_sha = getattr(retriever, "get_document_sha256", None)
    seen: set[tuple[str, int]] = set()
    pages: list[tuple[str, int, str, str | None]] = []

    for ch in getattr(retriever, "chunks", ()):
        if not scope.contains(ch):
            continue
        doc_id = str(ch.get("document_id") or ch.get("doc_name") or "")
        if allowed_docs and doc_id not in allowed_docs:
            continue
        pg0 = ch.get("page_number")
        if pg0 is None:
            pg0 = ch.get("page_0based")
        if not isinstance(pg0, int):
            continue
        key = (doc_id, pg0)
        if key in seen:
            continue
        seen.add(key)
        body = (get_page(doc_id, pg0) if callable(get_page) else None) or str(ch.get("text") or "")
        if not body.strip():
            continue
        sha = get_sha(doc_id) if callable(get_sha) else None
        pages.append((doc_id, pg0, body, sha))
    pages.sort(key=lambda x: (x[0], x[1]))
    return pages


def _find_table_value_on_pages(
    pages: Sequence[tuple[str, int, str, str | None]],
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
    for doc_id, pg0, body, sha in pages:
        if table_context_pattern is not None and not table_context_pattern.search(body):
            continue
        is_statement_page = bool(
            re.search(
                r"\b(?:consolidated\s+(?:statements?\s+of|balance\s+sheets?)|non[- ]?gaap|reconciliation|proved\s+reserves|production\s+volumes|average\s+realized\s+prices)\b",
                body[:1200],
                re.I,
            )
        )
        lines = body.splitlines()
        active_years: list[str] = []
        offset = 0
        for ln in lines:
            ln_len = len(ln) + 1
            stripped = ln.strip()
            if _TOC_LINE_RE.search(stripped):
                offset += ln_len
                continue
            yrs = list(dict.fromkeys(_YEAR_RE.findall(stripped)))
            if len(yrs) >= 2 and not row_pattern.search(stripped):
                active_years = yrs
            m_row = row_pattern.search(stripped)
            if m_row and (exclude_row_pattern is None or not exclude_row_pattern.search(stripped)):
                # Only extract numeric cells AFTER the row label match (prevents grabbing earlier prose numbers!)
                tail = stripped[m_row.start() :]
                nums = _extract_row_numbers(tail, allow_percent=(unit == "%"))
                if nums:
                    val: Decimal | None = None
                    chosen_year = target_year or (active_years[0] if active_years else "")
                    col_aligned = False
                    if target_year and active_years and target_year in active_years and len(nums) >= len(active_years):
                        val = nums[active_years.index(target_year)]
                        col_aligned = True
                    elif target_year:
                        ln_yrs = _YEAR_RE.findall(stripped)
                        if target_year in ln_yrs:
                            val = nums[0]
                            col_aligned = True
                        elif not active_years and not ln_yrs:
                            val = nums[0]
                    else:
                        if active_years and len(nums) >= len(active_years):
                            col_aligned = True
                        val = nums[0]

                    if val is not None:
                        s0 = offset
                        e0 = min(len(body), offset + len(ln))
                        if s0 < e0:
                            # Score genuine financial table rows far above incidental narrative prose mentions
                            score = 0
                            if m_row.start() <= 12:
                                score += 40  # Label sits at start of table row
                            elif m_row.start() <= 35:
                                score += 15
                            if col_aligned:
                                score += 35
                            if len(active_years) >= 2:
                                score += 20
                            if is_statement_page:
                                score += 25
                            if "|" in stripped or re.search(r"\s{2,}", stripped):
                                score += 15
                            if len(stripped) > 140 and not active_years:
                                score -= 35  # Long narrative sentence penalty
                            fp = f"FY{chosen_year}" if chosen_year else "FY2024"
                            cand = RecoveredOperand(
                                label=label,
                                value=val,
                                unit=unit,
                                document_id=doc_id,
                                document_hash=sha,
                                page_0based=pg0,
                                page_span=(s0, e0),
                                verbatim_quote=stripped,
                                full_page_text=body,
                                fiscal_period=fp,
                                scope=scope_label,
                            )
                            if best is None or score > best[0]:
                                best = (score, cand)
            offset += ln_len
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
) -> OfflineRecoveryResult:
    """Commit every recovered operand + calculation into a fresh EvidenceLedger and run Commit 2 post-render verifier."""
    ledger = EvidenceLedger(request_id)
    ev_ids: list[str] = []
    input_terms: list[CalculationInputTerm] = []
    norm_inputs: list[str] = []
    op_eids: list[str] = []

    post_claims: list[PostRenderClaimInput] = []

    for idx, op in enumerate(operands):
        rec = EvidenceRecord.from_source(
            request_id=request_id,
            source_type=EvidenceSourceType.TEXT_EVIDENCE,
            document_id=op.document_id,
            page=op.page_0based + 1,
            pdf_sha256=op.document_hash,
            page_text_span=op.page_span,
            company=issuer,
            fiscal_period=op.fiscal_period,
            raw_value=op.verbatim_quote,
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

    for c_val in formula_constants:
        c_dec = Decimal(c_val)
        input_terms.append(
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
    if formula is not None and calc_result is not None and op_eids:
        fp = operands[0].fiscal_period if operands else "UNSPECIFIED"
        calc = DerivedCalculation.create(
            request_id=request_id,
            operation=operation,
            formula=formula,
            input_evidence_ids=tuple(op_eids),
            normalized_inputs=tuple(norm_inputs),
            result=calc_result,
            metric_id=f"recovered_{family}",
            company=issuer,
            fiscal_period=fp,
            unit=calc_unit,
            rounding_policy="exact_decimal",
            validation_status="VALID",
            input_terms=tuple(input_terms),
            formula_constants=tuple(formula_constants),
            discovered_by=("offline_single_pass_recovery",),
        )
        ledger.add_calculation(calc)
        calcs.append(calc)
        post_claims.append(
            PostRenderClaimInput(
                statement=summary_sentence,
                verbatim_quote=operands[0].verbatim_quote,
                full_page_text=operands[0].full_page_text,
                document_id=operands[0].document_id,
                page_1based=operands[0].page_0based + 1,
                fiscal_period=fp,
                formula=formula,
                calc_result=calc_result,
                scope_label=operands[0].scope,
                operands=tuple(norm_inputs),
            )
        )

    # Run Commit 2 post-render verifier on the recovered conclusion!
    drop_reasons = (missing_reason,) if missing_reason else ()
    audit = verify_rendered_conclusion(
        question=question,
        claims=post_claims,
        summary=summary_sentence,
        prior_drop_reasons=drop_reasons,
    )
    surviving_count = len(post_claims) - len(audit.rejected_claim_indices)
    status, reason_codes = resolve_public_status(
        supported_claim_count=surviving_count,
        drop_reasons=drop_reasons,
        post_render_audit=audit,
        verified_reason=f"verified:offline_recovery:{family}",
    )

    # Render sentence 1 = requested conclusion, followed by operand sources
    rendered_lines: list[str] = []
    src_refs = " ".join(f"[Source {i}]" for i in range(1, len(ev_ids) + 1))
    if audit.safe_summary and not audit.rejected_claim_indices:
        rendered_lines.append(f"{audit.safe_summary} {src_refs}".strip())
    for i, c in enumerate(post_claims):
        if i in audit.rejected_claim_indices:
            continue
        if i < len(ev_ids):
            rendered_lines.append(f"{c.statement} [Source {i + 1}]")
        elif not rendered_lines:
            rendered_lines.append(f"{c.statement} {src_refs}".strip())
    if status == "PARTIAL" and (missing_reason or audit.missing_requirements):
        notes = list(audit.missing_requirements)
        if missing_reason and missing_reason not in " ".join(notes):
            notes.append(missing_reason)
        rendered_lines.append("Missing / unverified: " + "; ".join(notes))

    if ev_ids:
        gen_claim = GeneratedClaim.create(
            request_id=request_id,
            claim_text=rendered_lines[0] if rendered_lines else summary_sentence,
            claim_type="calculation" if calcs else "qualitative",
            cited_evidence_ids=tuple(ev_ids),
            supporting_evidence_ids=tuple(ev_ids),
            calculation_id=calcs[0].calculation_id if calcs else None,
        )
        ledger.add_claim(gen_claim)

    return OfflineRecoveryResult(
        recovered=(status == "VERIFIED") or (status == "PARTIAL" and bool(rendered_lines)),
        recovery_passes_used=passes_used,
        family=family,
        status=status,
        answer="\n".join(rendered_lines),
        plan=plan,
        calculations=tuple(calcs),
        evidence_ids=tuple(ev_ids),
        reason_codes=reason_codes,
        post_render_audit=audit,
        qualitative_refutation_mode=qualitative_refutation_mode,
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
    pages = _iter_in_scope_pages(retriever, scope)

    # ------------------------------------------------------------------
    # Family 4: Multi-Period Series (YoY stepwise vs CAGR vs Cumulative)
    # ------------------------------------------------------------------
    if plan.output_kind == "period_series" and len(plan.required_years) >= 2:
        # Identify target metric row pattern from question
        if re.search(r"\b(?:o&g|oil.*gas|ngl)\s+sales\b", q_low):
            row_pat = re.compile(r"\b(?:oil,?\s+gas\s+and\s+ngl\s+sales|oil\s+and\s+gas\s+sales)\b", re.I)
            metric_lbl = "Oil, gas and NGL sales"
        elif re.search(r"\boperating\s+margin\b", q_low):
            row_pat = re.compile(r"\boperating\s+margin\b", re.I)
            metric_lbl = "Operating margin"
        elif re.search(r"\b(?:revenue|sales)\b", q_low):
            row_pat = re.compile(r"\b(?:total\s+(?:operating\s+)?revenues?|revenues?)\b", re.I)
            metric_lbl = "Revenue"
        else:
            row_pat = re.compile(r"\b(?:operating\s+income|net\s+income|ebitda|sales|revenue)\b", re.I)
            metric_lbl = "Metric"

        by_year: dict[str, RecoveredOperand] = {}
        for op in initial_operands:
            yrs = _YEAR_RE.findall(op.fiscal_period)
            if yrs:
                by_year[yrs[0]] = op

        passes_used = 0
        missing_years = [y for y in plan.required_years if y not in by_year]
        if missing_years:
            passes_used = 1
            for yr in missing_years:
                found = _find_table_value_on_pages(
                    pages,
                    row_pattern=row_pat,
                    target_year=yr,
                    unit="USD million",
                    label=f"{metric_lbl}_{yr}",
                    scope_label="consolidated",
                )
                if found is not None:
                    by_year[yr] = found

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
            step_strs: list[str] = []
            formulas: list[str] = []
            last_pct = Decimal("0")
            for a_op, b_op in zip(ordered_ops, ordered_ops[1:]):
                if a_op.value == 0:
                    continue
                pct = ((b_op.value - a_op.value) / abs(a_op.value) * Decimal("100")).quantize(
                    Decimal("0.01"), rounding=ROUND_HALF_UP
                )
                last_pct = pct
                sign_s = "+" if pct > 0 else ""
                step_strs.append(f"{sign_s}{pct}% from {a_op.fiscal_period} to {b_op.fiscal_period}")
                formulas.append(f"({b_op.value} - {a_op.value}) / {a_op.value} * 100")
            summary = f"{issuer_name} {metric_lbl} YoY changes were: " + ", then ".join(step_strs) + "."
            return _record_recovery_to_ledger(
                request_id=request_id,
                issuer=issuer_name,
                question=question,
                operands=ordered_ops,
                formula="; ".join(formulas),
                calc_result=last_pct,
                calc_unit="%",
                operation="yoy_stepwise",
                formula_constants=("100",),
                summary_sentence=summary,
                claim_statements=[f"{metric_lbl} in {op.fiscal_period} was {op.value}." for op in ordered_ops],
                family="F4_period_yoy_stepwise",
                plan=plan,
                passes_used=passes_used,
            )

        v0, v1 = ordered_ops[0].value, ordered_ops[-1].value
        y0, y1 = int(plan.required_years[0]), int(plan.required_years[-1])
        n_yrs = max(1, y1 - y0)
        if plan.period_mode == "cagr" and v0 > 0 and v1 > 0:
            ratio_f = float(v1 / v0)
            cagr_pct = (Decimal(str(ratio_f ** (1.0 / n_yrs) - 1.0)) * Decimal("100")).quantize(
                Decimal("0.01"), rounding=ROUND_HALF_UP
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

        if v0 != 0:
            cum_pct = ((v1 - v0) / abs(v0) * Decimal("100")).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
            summary = f"{issuer_name} {metric_lbl} cumulative change from FY{y0} to FY{y1} is {cum_pct}%."
            return _record_recovery_to_ledger(
                request_id=request_id,
                issuer=issuer_name,
                question=question,
                operands=(ordered_ops[0], ordered_ops[-1]),
                formula=f"({v1} - {v0}) / {v0} * 100",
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

    # ------------------------------------------------------------------
    # Family 2: Realized Price vs Total Revenue & Geographic Scope (Total vs U.S.)
    # ------------------------------------------------------------------
    if plan.is_realized_price_query and not plan.is_total_revenue_query:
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
            row_pattern=re.compile(r"\b(?:total\s+(?:consolidated\s+)?(?:production|volumes?)|total\s+mmboe|total\s+crude\s+oil\s+equivalents?)\b", re.I),
            exclude_row_pattern=re.compile(r"\bunited\s+states\b|\btrinidad\b|\binternational\b", re.I),
            target_year=plan.required_years[0] if plan.required_years else None,
            unit="MMBoe",
            label="total_production_mmboe",
            scope_label="consolidated",
        )
        if comm_sales is not None and tot_vol is not None and tot_vol.value > 0:
            price = (comm_sales.value / tot_vol.value).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
            summary = f"{issuer_name} average realized price received was ${price}/boe (${comm_sales.value} million commodity sales / {tot_vol.value} MMBoe)."
            return _record_recovery_to_ledger(
                request_id=request_id,
                issuer=issuer_name,
                question=question,
                operands=(comm_sales, tot_vol),
                formula=f"{comm_sales.value} / {tot_vol.value}",
                calc_result=price,
                calc_unit="$/boe",
                operation="realized_price_from_commodity_sales",
                formula_constants=(),
                summary_sentence=summary,
                claim_statements=[
                    f"Commodity sales were ${comm_sales.value} million ({comm_sales.fiscal_period}).",
                    f"Total consolidated production was {tot_vol.value} MMBoe ({tot_vol.fiscal_period}).",
                ],
                family="F2_realized_price_computed",
                plan=plan,
                passes_used=1,
            )
        if comm_components and tot_vol is not None and tot_vol.value > 0:
            total_comm = sum((c.value for c in comm_components), Decimal("0"))
            # Detect if tot_vol is daily MBoe/d (e.g. > 500 and page mentions MBoe/d or MBoed) -> annualize by 366/1000 (2024 leap) or 365/1000
            vol_mmboe = tot_vol.value
            vol_formula = f"{tot_vol.value}"
            consts: list[str] = []
            if re.search(r"\b(?:mboe/d|mboed|thousands?\s+of\s+barrels\s+of\s+oil\s+equivalent\s+per\s+day)\b", tot_vol.full_page_text, re.I) and tot_vol.value > Decimal("500"):
                days = Decimal("366") if "2024" in tot_vol.fiscal_period else Decimal("365")
                vol_mmboe = (tot_vol.value * days / Decimal("1000")).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
                vol_formula = f"({tot_vol.value} * {days} / 1000)"
                consts = [str(days), "1000"]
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
                        f"Total consolidated production ({tot_vol.fiscal_period}) was {vol_mmboe} MMBoe.",
                    ],
                    family="F2_realized_price_computed",
                    plan=plan,
                    passes_used=1,
                )

    if plan.is_total_revenue_query:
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
    if re.search(r"\b(?:production|volumes?|reserves?|production[- ]to[- ]1p)\b", q_low):
        if plan.scope_mode == "subregion" and plan.requested_subregion == "united_states":
            row_pat = re.compile(r"\b(?:united\s+states|u\.?s\.?)\b", re.I)
            excl_pat = re.compile(r"\btotal\b|\bconsolidated\b", re.I)
            sc_lbl = "geographic_subregion:united_states"
        else:
            row_pat = re.compile(r"(?:^|\|)\s*(?:total(?:\s+company|\s+consolidated|\s+production|\s+volumes)?|consolidated\s+total)\b", re.I)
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
                row_pattern=re.compile(r"\b(?:total\s+(?:net\s+)?proved\s+reserves|net\s+proved\s+reserves|proved\s+reserves)\b", re.I),
                exclude_row_pattern=re.compile(r"\b(?:undeveloped|probable|possible|standardized\s+measure)\b", re.I),
                target_year=plan.required_years[0] if plan.required_years else None,
                unit="MMBoe",
                label="proved_reserves_1p",
                scope_label="consolidated",
                table_context_pattern=re.compile(r"\b(?:mmboe|proved\s+reserves)\b", re.I),
            )
            if re.search(r"\b(?:1p|proved\s+reserves|rli|reserve\s+life)\b", q_low)
            else None
        )
        # Domain-general physical consistency guard: annual production cannot exceed remaining total proved reserves!
        if vol_op is not None and reserves_op is not None and reserves_op.value > 0 and reserves_op.value >= vol_op.value:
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
    if plan.is_interest_coverage_query:
        num_pat = (
            re.compile(r"\bebitdax\b", re.I)
            if plan.is_ebitdax_query
            else re.compile(r"\b(?:operating\s+income|ebit)\b", re.I)
        )
        num_lbl = "EBITDAX" if plan.is_ebitdax_query else "Operating income (EBIT)"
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
            exclude_row_pattern=re.compile(r"\bnet\s+financing\b|\bfinancing\s+costs?,?\s*net\b|\binterest\s+income\b|\bcapitalized\s+interest\b", re.I),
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
            denom_op = net_fin
            basis_note = "using net financing costs (only interest basis disclosed in filing)"

        if num_op is not None and denom_op is not None and abs(denom_op.value) > 0:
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
                    f"{denom_op.label.replace('_', ' ')} ({denom_op.fiscal_period}) was ${abs(denom_op.value)} million.",
                ],
                family="F3_interest_coverage",
                plan=plan,
                passes_used=1,
            )

    if plan.is_ccc_query:
        inv_op = _find_table_value_on_pages(pages, row_pattern=re.compile(r"\binventor(?:y|ies)\b", re.I), label="inventories")
        ar_op = _find_table_value_on_pages(pages, row_pattern=re.compile(r"\baccounts?\s+receivable\b", re.I), label="accounts_receivable")
        ap_op = _find_table_value_on_pages(pages, row_pattern=re.compile(r"\baccounts?\s+payable\b", re.I), label="accounts_payable")
        rev_op = _find_table_value_on_pages(pages, row_pattern=re.compile(r"\btotal\s+(?:operating\s+)?revenues?\b|\brevenues?\b", re.I), label="revenue")
        cogs_op = _find_table_value_on_pages(
            pages,
            row_pattern=re.compile(r"\b(?:cost\s+of\s+goods\s+sold|cost\s+of\s+sales|cost\s+of\s+revenues?)\b", re.I),
            exclude_row_pattern=re.compile(r"\btotal\s+operating\s+expenses?\b", re.I),
            label="cogs",
        )
        opex_op = _find_table_value_on_pages(pages, row_pattern=re.compile(r"\btotal\s+operating\s+expenses?\b", re.I), label="total_operating_expenses")

        present_ops = [x for x in (inv_op, ar_op, ap_op, rev_op, cogs_op) if x is not None]
        if inv_op and ar_op and ap_op and rev_op and rev_op.value > 0:
            if cogs_op is not None and cogs_op.value > 0:
                dio = (inv_op.value / cogs_op.value) * Decimal("365")
                dso = (ar_op.value / rev_op.value) * Decimal("365")
                dpo = (ap_op.value / cogs_op.value) * Decimal("365")
                ccc = (dio + dso - dpo).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
                summary = f"{issuer_name} Cash Conversion Cycle (CCC) is {ccc} days (DIO {dio:.2f}d + DSO {dso:.2f}d - DPO {dpo:.2f}d)."
                return _record_recovery_to_ledger(
                    request_id=request_id,
                    issuer=issuer_name,
                    question=question,
                    operands=(inv_op, ar_op, ap_op, rev_op, cogs_op),
                    formula=f"({inv_op.value}/{cogs_op.value}*365) + ({ar_op.value}/{rev_op.value}*365) - ({ap_op.value}/{cogs_op.value}*365)",
                    calc_result=ccc,
                    calc_unit="days",
                    operation="cash_conversion_cycle",
                    formula_constants=("365",),
                    summary_sentence=summary,
                    claim_statements=[
                        f"Inventories were ${inv_op.value}M.",
                        f"Accounts receivable were ${ar_op.value}M.",
                        f"Accounts payable were ${ap_op.value}M.",
                        f"Revenue was ${rev_op.value}M.",
                        f"Cost of goods sold (COGS) was ${cogs_op.value}M.",
                    ],
                    family="F3_ccc_exact",
                    plan=plan,
                    passes_used=1,
                )
            if opex_op is not None and opex_op.value > 0:
                if plan.proxy_allowed:
                    dio = (inv_op.value / opex_op.value) * Decimal("365")
                    dso = (ar_op.value / rev_op.value) * Decimal("365")
                    dpo = (ap_op.value / opex_op.value) * Decimal("365")
                    ccc = (dio + dso - dpo).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
                    summary = f"{issuer_name} Cash Conversion Cycle (CCC, explicitly using Total Operating Expenses proxy as requested) is {ccc} days."
                    return _record_recovery_to_ledger(
                        request_id=request_id,
                        issuer=issuer_name,
                        question=question,
                        operands=(inv_op, ar_op, ap_op, rev_op, opex_op),
                        formula=f"({inv_op.value}/{opex_op.value}*365) + ({ar_op.value}/{rev_op.value}*365) - ({ap_op.value}/{opex_op.value}*365)",
                        calc_result=ccc,
                        calc_unit="days",
                        operation="cash_conversion_cycle_proxy",
                        formula_constants=("365",),
                        summary_sentence=summary,
                        claim_statements=[
                            f"Inventories were ${inv_op.value}M.",
                            f"Accounts receivable were ${ar_op.value}M.",
                            f"Accounts payable were ${ap_op.value}M.",
                            f"Revenue was ${rev_op.value}M.",
                            f"Total operating expenses (requested COGS proxy) were ${opex_op.value}M.",
                        ],
                        family="F3_ccc_explicit_proxy",
                        plan=plan,
                        passes_used=1,
                    )
                # Filing lacks COGS and user did NOT allow an OpEx proxy -> honest PARTIAL!
                return _record_recovery_to_ledger(
                    request_id=request_id,
                    issuer=issuer_name,
                    question=question,
                    operands=(inv_op, ar_op, ap_op, rev_op),
                    formula=None,
                    calc_result=None,
                    calc_unit="days",
                    operation="cash_conversion_cycle",
                    formula_constants=(),
                    summary_sentence=f"Filing discloses inventories (${inv_op.value}M), receivables (${ar_op.value}M), payables (${ap_op.value}M), and revenue (${rev_op.value}M), but does not report COGS separately.",
                    claim_statements=[
                        f"Inventories were ${inv_op.value}M.",
                        f"Accounts receivable were ${ar_op.value}M.",
                        f"Accounts payable were ${ap_op.value}M.",
                        f"Revenue was ${rev_op.value}M.",
                    ],
                    family="F3_ccc_missing_cogs_partial",
                    plan=plan,
                    passes_used=1,
                    missing_reason="missing_cogs_line_item_proxy_not_requested",
                )
        elif present_ops:
            return _record_recovery_to_ledger(
                request_id=request_id,
                issuer=issuer_name,
                question=question,
                operands=present_ops,
                formula=None,
                calc_result=None,
                calc_unit="days",
                operation="cash_conversion_cycle",
                formula_constants=(),
                summary_sentence="Incomplete balance sheet / income statement components for CCC.",
                claim_statements=[f"{o.label} = ${o.value}M." for o in present_ops],
                family="F3_ccc_incomplete",
                plan=plan,
                passes_used=1,
                missing_reason="missing_ccc_components",
            )

    # ------------------------------------------------------------------
    # Family 1: Missing Derived Result (Ratio / Cost-per-BOE) vs Absolute Amount
    # ------------------------------------------------------------------
    if plan.output_kind == "per_unit_ratio":
        # Check if operands are already available in initial_operands (0 extra passes!) or need 1 pass
        num_op = next((o for o in initial_operands if re.search(r"capex|cost|expense|spend|tax", o.label, re.I)), None)
        den_op = next((o for o in initial_operands if re.search(r"prod|boe|vol|output", o.label, re.I)), None)
        passes_used = 0
        if num_op is None or den_op is None:
            passes_used = 1
            if num_op is None:
                num_op = _find_table_value_on_pages(
                    pages,
                    row_pattern=re.compile(r"\b(?:capital\s+expenditures?|capex|additions\s+to\s+property|lease\s+and\s+well|operating\s+costs?)\b", re.I),
                    target_year=plan.required_years[0] if plan.required_years else None,
                    unit="USD million",
                    label="cost_or_capex",
                )
            if den_op is None:
                den_op = _find_table_value_on_pages(
                    pages,
                    row_pattern=re.compile(r"\b(?:total\s+(?:consolidated\s+)?(?:annual\s+)?production|total\s+volumes?|production\s+for\s+20\d\d)\b", re.I),
                    exclude_row_pattern=re.compile(r"\bunited\s+states\b|\btrinidad\b", re.I),
                    target_year=plan.required_years[0] if plan.required_years else None,
                    unit="MMBoe",
                    label="total_production_mmboe",
                )
        if num_op is not None and den_op is not None and den_op.value > 0:
            quot = (num_op.value / den_op.value).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
            summary = f"{issuer_name} cost/CapEx per BOE is ${quot}/boe (${num_op.value} million / {den_op.value} MMBoe)."
            return _record_recovery_to_ledger(
                request_id=request_id,
                issuer=issuer_name,
                question=question,
                operands=(num_op, den_op),
                formula=f"{num_op.value} / {den_op.value}",
                calc_result=quot,
                calc_unit="$/boe",
                operation="per_unit_ratio",
                formula_constants=(),
                summary_sentence=summary,
                claim_statements=[
                    f"{num_op.label} ({num_op.fiscal_period}) was ${num_op.value} million.",
                    f"{den_op.label} ({den_op.fiscal_period}) was {den_op.value} MMBoe.",
                ],
                family="F1_derived_per_unit_ratio",
                plan=plan,
                passes_used=passes_used,
            )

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
    if plan.is_negative_premise_query:
        debt_op = _find_table_value_on_pages(
            pages,
            row_pattern=re.compile(r"\b(?:total\s+debt|long[- ]term\s+debt)\b", re.I),
            unit="USD million",
            label="reported_debt",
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

    # 5b. Causal / explanatory qualitative query: bind directly to verbatim causal sentence; withdraw if causal clause absent!
    asks_why = bool(re.search(r"\b(?:why|driver|drivers|cause|causes|reason|reasons|contribution|tác\s+nhân|nguyên\s+nhân)\b", q_low))
    if asks_why:
        causal_re = re.compile(
            r"[^.\n]*\b(?:primarily\s+due\s+to|due\s+to|driven\s+by|attributable\s+to|because\s+of|reflecting|resulting\s+from)\b[^.\n]*\.",
            re.I,
        )
        for doc_id, pg0, body, sha in pages:
            m = causal_re.search(body)
            if m:
                sent = m.group(0).strip()
                op = RecoveredOperand(
                    label="disclosed_causal_driver",
                    value=Decimal("0"),
                    unit="text",
                    document_id=doc_id,
                    document_hash=sha,
                    page_0based=pg0,
                    page_span=(m.start(), m.end()),
                    verbatim_quote=sent,
                    full_page_text=body,
                    fiscal_period=f"FY{plan.required_years[0]}" if plan.required_years else "FY2024",
                    scope="consolidated",
                )
                return _record_recovery_to_ledger(
                    request_id=request_id,
                    issuer=issuer_name,
                    question=question,
                    operands=(op,),
                    formula=None,
                    calc_result=None,
                    calc_unit="text",
                    operation="qualitative_causal_binding",
                    formula_constants=(),
                    summary_sentence=sent,
                    claim_statements=[sent],
                    family="F5_qualitative_causal_grounded",
                    plan=plan,
                    passes_used=1,
                )
        # No causal clause exists in any in-scope source page -> withdraw explanation!
        # If factual metric movement exists, return PARTIAL without causal claim; else ABSTAIN.
        fact_re = re.compile(r"[^.\n]*\b(?:margin|operating\s+income|revenue)\b[^.\n]*\b(?:declined|decreased|fell|rose|increased)\b[^.\n]*\.", re.I)
        for doc_id, pg0, body, sha in pages:
            m = fact_re.search(body)
            if m:
                sent = m.group(0).strip()
                op = RecoveredOperand(
                    label="disclosed_metric_movement",
                    value=Decimal("0"),
                    unit="text",
                    document_id=doc_id,
                    document_hash=sha,
                    page_0based=pg0,
                    page_span=(m.start(), m.end()),
                    verbatim_quote=sent,
                    full_page_text=body,
                    fiscal_period=f"FY{plan.required_years[0]}" if plan.required_years else "FY2024",
                    scope="consolidated",
                )
                return _record_recovery_to_ledger(
                    request_id=request_id,
                    issuer=issuer_name,
                    question=question,
                    operands=(op,),
                    formula=None,
                    calc_result=None,
                    calc_unit="text",
                    operation="qualitative_causal_withdrawn",
                    formula_constants=(),
                    summary_sentence=sent,
                    claim_statements=[sent],
                    family="F5_qualitative_causal_missing",
                    plan=plan,
                    passes_used=1,
                    missing_reason="missing_causal_explanation_in_filing",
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
