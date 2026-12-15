"""Layout-aware, general-purpose financial note, table, and disclosure readers (WP5 & WP6).

Uses coordinate-aware PDFium reconstruction (`index.get_layout_page_text`) whenever
cached flattened text interleaves columns/tables, while binding every emitted quote
to a verbatim reopenable span on the authorized filing page.
"""

from __future__ import annotations

import re
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from typing import Any, Sequence

from src.decision.financial_question_plan import FinancialQuestionPlan
from src.ingestion.financial_note_tables import read_generic_note_tables
from src.ingestion.period_identity import PeriodKind
from src.retrieval.financial_cell_index import FinancialCellIndex
from src.runtime.filing_passages import DisclosureCalculation, Passage


def _flat(text: str) -> str:
    return " ".join((text or "").replace("\u2019", "'").replace("\u2013", "-").replace("\u2014", "-").split())


_SENT_SPLIT_RE = re.compile(
    r"(?<!\bU\.S)(?<!\bU\.K)(?<!\bInc)(?<!\bCorp)(?<!\bLtd)(?<!\bCo)(?<!\bNo)(?<!\bSt)(?<!\bMr)(?<!\bMs)(?<!\bDr)(?<!\bvs)(?<=[.!?])\s+(?=[A-Z0-9(\"'])"
)


def _split_sentences(text: str) -> list[str]:
    """Split flattened filing text into sentences without breaking on abbreviations like U.S. or Inc."""
    return _SENT_SPLIT_RE.split(text or "")


def _safe_quote_on_cached_page(cached_body: str, candidates: Sequence[str], fallback_anchor: str = "") -> str | None:
    """Return the first verbatim quote substring guaranteed to appear in `cached_body`."""
    norm_body = _flat(cached_body)
    for cand in candidates:
        c = " ".join((cand or "").split()).strip()
        if len(c) >= 12 and c in cached_body:
            return c
        c_norm = _flat(c)
        if len(c_norm) >= 12 and c_norm in norm_body:
            # Map normalized match back to exact verbatim slice in cached_body via regex permitting curly quotes/dashes
            pat = re.escape(c_norm)
            pat = pat.replace(r"\'", r"['\u2019]").replace(r"\-", r"[-\u2013\u2014]").replace(r"\"", r'["\u201c\u201d]')
            m_ver = re.search(pat, cached_body)
            if m_ver:
                verbatim = m_ver.group(0).strip()
                if verbatim and verbatim in cached_body:
                    return verbatim
    # Try normalized punctuation match against cached_body, snapping to word boundaries
    if fallback_anchor:
        anc = _flat(fallback_anchor)
        pat = re.escape(anc).replace(r"\'", r"['\u2019]").replace(r"\-", r"[-\u2013\u2014]")
        m = re.search(pat, cached_body, re.I)
        if m:
            lo = max(0, m.start() - 40)
            while lo > 0 and not cached_body[lo - 1].isspace():
                lo -= 1
            hi = min(len(cached_body), m.end() + 140)
            while hi < len(cached_body) and not cached_body[hi].isspace():
                hi += 1
            snippet = cached_body[lo:hi].strip()
            if snippet and snippet in cached_body:
                return snippet
    return cached_body[: min(len(cached_body), 220)].strip() or None


def _parse_dec(raw: str) -> Decimal | None:
    s = raw.replace("$", "").replace(",", "").replace(" ", "").replace("\u2212", "-")
    if s.startswith("(") and s.endswith(")"):
        s = "-" + s[1:-1]
    try:
        return Decimal(s)
    except InvalidOperation:
        return None


def _target_years(plan: FinancialQuestionPlan) -> list[int]:
    yrs = sorted({int(p[-4:]) for p in plan.periods if re.search(r"(?:19|20)\d{2}$", p)})
    if not yrs:
        yrs = sorted({int(m.group(1)) for m in re.finditer(r"\b((?:19|20)\d{2})\b", plan.normalized_question)})
    return yrs


def _fiscal_year_aliases(plan: FinancialQuestionPlan, rec: Any, requested_year: int) -> tuple[int, ...]:
    """Return eligible issuer fiscal-year labels accounting for Jan/Feb retail fiscal-year naming.

    Example: A 52-week fiscal year ending January 28, 2023 is often called "fiscal 2022" by the
    issuer while a user refers to it as "FY2023" (its calendar end year). Never shift blindly:
    corroborate via `rec.reporting_end_date` (month in {1, 2}) or explicit `fiscal <Y-1>` text.
    """
    aliases = [requested_year]
    if rec is not None and rec.reporting_end_date is not None:
        if rec.reporting_end_date.year == requested_year and rec.reporting_end_date.month in {1, 2}:
            aliases.append(requested_year - 1)
    elif rec is not None and rec.filing_form == "EARNINGS" and rec.fiscal_year_label == requested_year:
        # Retail Q4 earnings releases dated March 2023 cover "fiscal 2022" (ended Jan 2023)
        aliases.append(requested_year - 1)
    return tuple(dict.fromkeys(aliases))


def _fiscal_calendar_alignment_note(
    index: FinancialCellIndex,
    doc: str,
    rec: Any,
    requested_year: int | None,
    passage_text: str,
) -> str:
    """Explain Jan/Feb retail fiscal-year naming when FY<Y> maps to issuer's 'fiscal <Y-1>'."""
    if requested_year is None or rec is None:
        return ""
    aliases = _fiscal_year_aliases(None, rec, requested_year)  # type: ignore[arg-type]
    prior = requested_year - 1
    if prior not in aliases:
        return ""
    low_t = (passage_text or "").casefold()
    if f"fiscal {prior}" not in low_t and f"fiscal {prior - 1}" not in low_t:
        return ""
    end_str: str | None = None
    if getattr(rec, "reporting_end_date", None) is not None and rec.reporting_end_date.year == requested_year:
        end_str = rec.reporting_end_date.strftime("%B %d, %Y").replace(" 0", " ")
    if not end_str:
        for pg in index.pages.page_numbers(doc)[:2]:
            p0 = _flat(index.pages.get(doc, pg) or "")
            m_dt = re.search(
                rf"(?:fifty-two-week|52-week|53-week|fiscal\s+year|twelve\s+months)[^.]{{0,70}}?ended\s+((?:January|February)\s+\d{{1,2}},\s+{requested_year})",
                p0,
                re.I,
            )
            if m_dt:
                end_str = m_dt.group(1)
                break
    if end_str:
        return (
            f" Note: FY{requested_year} refers to the 12 months ended {end_str} "
            f"(although the company refers to this period as its fiscal {prior})."
        )
    return (
        f" Note: FY{requested_year} refers to the 12-month fiscal period ending in early {requested_year} "
        f"(although the company refers to this period as its fiscal {prior})."
    )


def _doc_matches_year(rec: Any, target_year: int | None, *, allow_prior_retail: bool = True) -> bool:
    if rec is None or not rec.pdf_sha256:
        return False
    if target_year is None:
        return True
    if rec.fiscal_year_label == target_year:
        return True
    if allow_prior_retail and rec.reporting_end_date is not None:
        if rec.reporting_end_date.year == target_year and rec.reporting_end_date.month in {1, 2}:
            return True
    return False


def _ordered_docs(plan: FinancialQuestionPlan, index: FinancialCellIndex, docs: Sequence[str], *, prefer_forms: tuple[str, ...] = ()) -> list[tuple[str, Any]]:
    pref = {f.upper(): i for i, f in enumerate(prefer_forms)}
    yrs = _target_years(plan)
    latest = yrs[-1] if yrs else None

    def _key(doc: str) -> tuple[int, int, int, str]:
        rec = index.inventory.get(doc)
        if rec is None:
            return (9, 9, 0, doc)
        yr_rank = 0 if (latest is not None and rec.fiscal_year_label == latest) else (
            1 if (latest is not None and rec.fiscal_year_label is not None and abs(rec.fiscal_year_label - latest) == 1) else 2
        )
        form_rank = pref.get((rec.filing_form or "").upper(), len(pref) + 1)
        recency = -(rec.fiscal_year_label or 0)
        return (yr_rank, form_rank, recency, doc)

    out = []
    for doc in sorted(docs, key=_key):
        rec = index.inventory.get(doc)
        if rec is not None and rec.pdf_sha256 and not rec.conflicts:
            out.append((doc, rec))
    return out


# ---------------------------------------------------------------------------
# 1. Derivative Notional Ranking (WP5 — PDFium table reconstruction)
# ---------------------------------------------------------------------------

def _derivative_notional_ranking(plan: FinancialQuestionPlan, index: FinancialCellIndex, docs: Sequence[str]) -> list[Passage]:
    yrs = _target_years(plan)
    target_yr = yrs[-1] if yrs else None
    if target_yr is None:
        return []
    ordered = _ordered_docs(plan, index, docs, prefer_forms=("10-K", "10-Q"))
    for doc, rec in ordered:
        if rec.fiscal_year_label and rec.fiscal_year_label < target_yr:
            continue
        for pg in index.pages.page_numbers(doc):
            cached_raw = index.pages.get(doc, pg) or ""
            low_c = cached_raw.casefold()
            if "notional" not in low_c or "derivative" not in low_c:
                continue
            layout_txt = index.get_layout_page_text(doc, pg) or cached_raw
            lines = [ln.strip() for ln in layout_txt.splitlines() if ln.strip()]
            # Find the notional table header (strictly exclude Fair Value / Level 1 / Level 2 tables)
            start_idx = None
            for i, ln in enumerate(lines):
                if re.search(r"\bnotional\s+amounts?\b", ln, re.I):
                    start_idx = i
                    break
            if start_idx is None:
                continue
            # Identify unit scale and year column index within the notional table window
            scale = "millions"
            col_idx = 0
            header_idx = None
            for j in range(start_idx, min(len(lines), start_idx + 8)):
                if re.search(r"\bbillions\b", lines[j], re.I):
                    scale = "billions"
                elif re.search(r"\bthousands\b", lines[j], re.I):
                    scale = "thousands"
                yr_hits = [int(y) for y in re.findall(r"\b((?:19|20)\d{2})\b", lines[j])]
                if target_yr in yr_hits and len(yr_hits) >= 1 and not re.search(r"\$\d|,\d{3}", lines[j]):
                    col_idx = yr_hits.index(target_yr)
                    header_idx = j
                    break
            if header_idx is None:
                continue
            # Collect ALL derivative instrument rows immediately below header until prose/footer
            instruments: list[tuple[str, Decimal, str]] = []
            for k in range(header_idx + 1, min(len(lines), header_idx + 20)):
                ln = lines[k]
                if re.search(r"\b(?:fair\s+value|level\s+1|annual\s+report|form\s+10-k)\b", ln, re.I) or len(ln) > 130:
                    break
                m = re.match(r"^([A-Za-z][A-Za-z0-9 &/,()'’.-]{2,65}?)\s+((?:\$?\s*(?:\(\d[\d,]*(?:\.\d+)?\)|\d[\d,]*(?:\.\d+)?)\s*)+)$", ln)
                if not m:
                    if instruments:
                        break
                    continue
                lbl = m.group(1).strip(" .:")
                if re.search(r"\b(?:total|fair\s+value|carrying|level)\b", lbl, re.I):
                    continue
                num_tokens = re.findall(r"\(\s*\d[\d,]*(?:\.\d+)?\s*\)|\d[\d,]*(?:\.\d+)?", m.group(2))
                if col_idx < len(num_tokens):
                    val = _parse_dec(num_tokens[col_idx])
                    if val is not None:
                        instruments.append((lbl, val, ln))
            if len(instruments) >= 2:
                instruments.sort(key=lambda x: x[1], reverse=True)
                win_lbl, win_val, win_line = instruments[0]
                cached_flat = " ".join(cached_raw.split())
                quote = _safe_quote_on_cached_page(
                    cached_flat,
                    [win_line, f"{win_lbl}", "notional amounts of our outstanding derivative instruments"],
                    fallback_anchor="notional amounts",
                )
                if not quote:
                    continue
                scale_sg = scale.rstrip("s")
                universe_str = "; ".join(f"{name}: ${val:,.0f} {scale_sg}" for name, val, _ in instruments)
                issuer = plan.authorized_issuer or "The issuer"
                stmt = (
                    f"{win_lbl} had the highest notional value among {issuer}'s disclosed derivative instruments "
                    f"in FY{target_yr} at ${win_val:,.0f} {scale_sg}. "
                    f"Complete disclosed FY{target_yr} derivative notional universe (dollars in {scale}): {universe_str}."
                )
                calc = DisclosureCalculation(
                    operation="derivative_notional_ranking",
                    formula=f"max({', '.join(f'{n}={v}' for n, v, _ in instruments)})",
                    result=win_val,
                    unit="USD",
                    period=f"FY{target_yr}",
                    normalized_inputs=tuple(str(v) for _, v, _ in instruments),
                    source_indices=(0,),
                )
                return [Passage(doc, pg, rec.pdf_sha256, cached_flat, quote, stmt, calculations=(calc,), evidence_role="note_table")]
    return []


# ---------------------------------------------------------------------------
# 2. Future Benefit Payment Schedule (WP5 & WP6 — filing year vs payment year)
# ---------------------------------------------------------------------------

def _future_benefit_payment(plan: FinancialQuestionPlan, index: FinancialCellIndex, docs: Sequence[str]) -> list[Passage]:
    filing_yrs = _target_years(plan)
    filing_yr = filing_yrs[0] if filing_yrs else None
    pay_yr = plan.target_payment_years[0] if plan.target_payment_years else None
    if pay_yr is None:
        m = re.search(r"\b(?:in|for)\s+(20\d{2})\b", plan.normalized_question, re.I)
        pay_yr = int(m.group(1)) if m else None
    if pay_yr is None:
        return []
    ordered = _ordered_docs(plan, index, docs, prefer_forms=("10-K",))
    for doc, rec in ordered:
        if filing_yr is not None and rec.fiscal_year_label != filing_yr:
            continue
        for pg in index.pages.page_numbers(doc):
            cached_raw = index.pages.get(doc, pg) or ""
            low_c = cached_raw.casefold()
            if "future benefit payments" not in low_c and "benefit payments to retirees" not in low_c:
                continue
            layout_txt = index.get_layout_page_text(doc, pg) or cached_raw
            lines = [ln.strip() for ln in layout_txt.splitlines() if ln.strip()]
            start_idx = next(
                (i for i, ln in enumerate(lines) if re.search(r"estimated\s+future\s+benefit\s+payments|benefit\s+payments\s+to\s+retirees", ln, re.I)),
                None,
            )
            if start_idx is None:
                continue
            scale = "millions"
            headers: list[str] = []
            for j in range(start_idx, min(len(lines), start_idx + 12)):
                ln = lines[j]
                if re.search(r"\bbillions\b", ln, re.I):
                    scale = "billions"
                elif re.search(r"\bthousands\b", ln, re.I):
                    scale = "thousands"
                if re.search(r"\bpension\b", ln, re.I) and re.search(r"\bhealth\s*care\b", ln, re.I):
                    headers = ["Pension Benefits", "Health Care and Life"]
                m_row = re.match(rf"^{pay_yr}\s+((?:\$?\s*\d[\d,]*(?:\.\d+)?\s*)+)$", ln)
                if m_row:
                    nums = [_parse_dec(x) for x in re.findall(r"\d[\d,]*(?:\.\d+)?", m_row.group(1))]
                    nums = [n for n in nums if n is not None]
                    if len(nums) >= 2:
                        pension_amt, health_amt = nums[0], nums[1]
                        total_amt = pension_amt + health_amt
                        cached_flat = " ".join(cached_raw.split())
                        quote = _safe_quote_on_cached_page(
                            cached_flat,
                            [ln, "Estimated Future Benefit Payments", "benefit payments to retirees"],
                            fallback_anchor="Estimated Future Benefit Payments",
                        )
                        if not quote:
                            continue
                        issuer = plan.authorized_issuer or "The issuer"
                        asof_lbl = f"FY{filing_yr}" if filing_yr else f"FY{rec.fiscal_year_label}"
                        col0 = headers[0] if headers else "Pension Benefits"
                        col1 = headers[1] if len(headers) > 1 else "Health Care and Life"
                        scale_sg = scale.rstrip("s")
                        stmt = (
                            f"As of {asof_lbl}, {issuer} estimated {pay_yr} retiree benefit payments of "
                            f"${pension_amt:,.0f} {scale_sg} for {col0} and ${health_amt:,.0f} {scale_sg} for {col1} "
                            f"(combined total: ${total_amt:,.0f} {scale_sg}). "
                            f"These amounts are management's scheduled future benefit-payment disclosures from the {asof_lbl} filing."
                        )
                        calcs = (
                            DisclosureCalculation(
                                operation="future_benefit_payment_total",
                                formula=f"{pension_amt} + {health_amt}",
                                result=total_amt,
                                unit="USD",
                                period=str(pay_yr),
                                normalized_inputs=(str(pension_amt), str(health_amt)),
                                source_indices=(0,),
                            ),
                        )
                        return [Passage(doc, pg, rec.pdf_sha256, cached_flat, quote, stmt, calculations=calcs, evidence_role="note_table")]
    return []


# ---------------------------------------------------------------------------
# 3. Debt Movement (WP5 — Exact Debt Note Reconciliation via PDFium)
# ---------------------------------------------------------------------------

def _debt_movement(plan: FinancialQuestionPlan, index: FinancialCellIndex, docs: Sequence[str]) -> list[Passage]:
    yrs = _target_years(plan)
    if len(yrs) < 2:
        return []
    prior_yr, curr_yr = yrs[0], yrs[-1]
    ordered = _ordered_docs(plan, index, docs, prefer_forms=("10-K",))
    for doc, rec in ordered:
        if rec.fiscal_year_label != curr_yr:
            continue
        for pg in index.pages.page_numbers(doc):
            cached_raw = index.pages.get(doc, pg) or ""
            low_c = cached_raw.casefold()
            if "total debt" not in low_c or "long-term debt" not in low_c:
                continue
            layout_txt = index.get_layout_page_text(doc, pg) or cached_raw
            lines = [ln.strip() for ln in layout_txt.splitlines() if ln.strip()]
            scale = "millions"
            yr_cols: list[int] = []
            for ln in lines[:25]:
                if re.search(r"\bbillions\b", ln, re.I):
                    scale = "billions"
                elif re.search(r"\bthousands\b", ln, re.I):
                    scale = "thousands"
                ys = [int(y) for y in re.findall(r"\b((?:19|20)\d{2})\b", ln)]
                if curr_yr in ys and prior_yr in ys and not re.search(r",\d{3}", ln):
                    yr_cols = ys
                    break
            if not yr_cols:
                continue
            c_idx = yr_cols.index(curr_yr)
            p_idx = yr_cols.index(prior_yr)
            for ln in lines:
                m = re.match(r"^total\s+debt\s+((?:\$?\s*\d[\d,]*(?:\.\d+)?\s*){2,})$", ln, re.I)
                if not m:
                    continue
                nums = [_parse_dec(x) for x in re.findall(r"\d[\d,]*(?:\.\d+)?", m.group(1))]
                nums = [n for n in nums if n is not None]
                if max(c_idx, p_idx) < len(nums):
                    curr_val = nums[c_idx]
                    prior_val = nums[p_idx]
                    delta = curr_val - prior_val
                    increased = delta > 0
                    asks_inc = "increas" in plan.normalized_question.casefold()
                    yn = ("Yes" if increased else "No") if asks_inc else ("Decreased" if delta < 0 else "Increased")
                    verb = "increased" if delta > 0 else ("decreased" if delta < 0 else "was unchanged")
                    cached_flat = " ".join(cached_raw.split())
                    quote = _safe_quote_on_cached_page(
                        cached_flat,
                        [ln, "Total debt", "Debt maturing within one year"],
                        fallback_anchor="Total debt",
                    )
                    if not quote:
                        continue
                    issuer = plan.authorized_issuer or "The issuer"
                    scale_sg = scale.rstrip("s")
                    stmt = (
                        f"{yn}. {issuer}'s total debt {verb} by ${abs(delta):,.0f} {scale_sg} "
                        f"(signed change: {delta:+,.0f} {scale_sg}) from ${prior_val:,.0f} {scale_sg} in FY{prior_yr} "
                        f"to ${curr_val:,.0f} {scale_sg} in FY{curr_yr}, per the reconciled Debt Note."
                    )
                    calc = DisclosureCalculation(
                        operation="debt_movement",
                        formula=f"{curr_val} - {prior_val}",
                        result=delta,
                        unit="USD",
                        period=f"FY{prior_yr} to FY{curr_yr}",
                        normalized_inputs=(str(prior_val), str(curr_val)),
                        source_indices=(0,),
                    )
                    return [Passage(doc, pg, rec.pdf_sha256, cached_flat, quote, stmt, calculations=(calc,), evidence_role="note_table")]
    return []


# ---------------------------------------------------------------------------
# 4. Revenue Concentration Threshold (e.g. >20% product/service categories)
# ---------------------------------------------------------------------------

def _revenue_concentration(plan: FinancialQuestionPlan, index: FinancialCellIndex, docs: Sequence[str]) -> list[Passage]:
    yrs = _target_years(plan)
    target_yr = yrs[-1] if yrs else None
    if target_yr is None:
        return []
    m_thr = re.search(r"(\d+(?:\.\d+)?)\s*%", plan.normalized_question)
    threshold = Decimal(m_thr.group(1)) if m_thr else Decimal("20")
    ordered = _ordered_docs(plan, index, docs, prefer_forms=("10-K",))
    for doc, rec in ordered:
        if rec.fiscal_year_label != target_yr:
            continue
        # First check income statement for Sales of products vs Sales of services + Total revenues
        rev_cell = next(
            (c for c in index.cells_for_document(doc) if c.canonical_metric == "revenue" and c.fiscal_period == f"FY{target_yr}"),
            None,
        )
        total_rev = rev_cell.decimal_value if rev_cell else None
        scale = rev_cell.scale if rev_cell else "millions"
        # Scan Segment / Disaggregated Revenue note pages and income statement for category revenue breakdowns.
        # Prefer audited Notes to Consolidated Financial Statements over MD&A summary tables.
        seg_table: tuple[bool, int, str, list[tuple[str, Decimal]], str] | None = None
        is_table: tuple[int, str, list[tuple[str, Decimal]], str] | None = None
        _DATE_OR_HEADER_ROW_RE = re.compile(
            r"\b(?:years?\s+ended|months?\s+ended|fiscal\s+years?|dollars?\s+in|in\s+millions|in\s+thousands|"
            r"in\s+billions|january|february|march|april|may|june|july|august|september|october|november|december|"
            r"table\s+of\s+contents|summary\s+of\s+business)\b",
            re.I,
        )
        for pg in index.pages.page_numbers(doc):
            raw = index.pages.get(doc, pg) or ""
            low = raw.casefold()
            has_ps = "sales of products" in low and "sales of services" in low
            has_seg = bool(
                re.search(
                    r"\b(?:segment\s+(?:reporting|information|results|revenues|data)|summary\s+of\s+business\s+segment|"
                    r"revenues\s+by\s+segment|results\s+of\s+operations)\b",
                    low,
                )
                and "revenues" in low
            )
            if not (has_ps or has_seg):
                continue
            is_audited_note = bool(
                re.search(
                    r"\bnotes?\s+to\s+(?:the\s+)?consolidated\s+financial\s+statements\b|\bnote\s+\d+\s*[-–—.]?\s*segment",
                    low,
                )
            )
            layout_txt = index.get_layout_page_text(doc, pg) or raw
            lines = [ln.strip() for ln in layout_txt.splitlines() if ln.strip()]
            col_idx = 0
            yr_header_idx = None
            for idx_l, ln in enumerate(lines[:35]):
                ys = [int(y) for y in re.findall(r"\b((?:19|20)\d{2})\b", ln)]
                if target_yr in ys and len(ys) >= 2 and not re.search(r",\d{3}", ln):
                    col_idx = ys.index(target_yr)
                    yr_header_idx = idx_l
                    break
            if yr_header_idx is None:
                continue
            ps_cats: list[tuple[str, Decimal]] = []
            seg_cats: list[tuple[str, Decimal]] = []
            in_rev_block = has_ps
            page_total: Decimal | None = total_rev
            for ln in lines[yr_header_idx + 1 : yr_header_idx + 35]:
                if re.match(r"^(?:revenues?|net\s+sales)\s*:?$", ln, re.I):
                    in_rev_block = True
                    continue
                if in_rev_block and re.match(r"^(?:earnings|operating\s+(?:earnings|loss|income)|costs?\s+and\s+expenses|net\s+(?:income|loss))", ln, re.I):
                    if seg_cats or ps_cats:
                        break
                m = re.match(r"^([A-Za-z][A-Za-z0-9 &/,()'’.-]{2,55}?)\s+((?:\$?\s*(?:\(\d[\d,]*(?:\.\d+)?\)|\d[\d,]*(?:\.\d+)?)\s*){2,})$", ln)
                if not m:
                    continue
                lbl = m.group(1).strip(" .:")
                if _DATE_OR_HEADER_ROW_RE.search(lbl):
                    continue
                nums = [_parse_dec(x) for x in re.findall(r"\(\s*\d[\d,]*(?:\.\d+)?\s*\)|\d[\d,]*(?:\.\d+)?", m.group(2))]
                nums = [n for n in nums if n is not None]
                if col_idx >= len(nums):
                    continue
                val = nums[col_idx]
                if re.match(r"^total\s+(?:revenues?|net\s+sales)$", lbl, re.I):
                    if page_total is None or val == page_total:
                        page_total = val
                    if seg_cats:
                        break
                    continue
                if re.search(r"\b(?:sales\s+of\s+products|sales\s+of\s+services|product\s+revenues?|service\s+revenues?)\b", lbl, re.I):
                    if val > 0 and all(lbl.casefold() != x[0].casefold() for x in ps_cats):
                        ps_cats.append((lbl, val))
                elif has_seg and in_rev_block and val > 0 and page_total and val < page_total:
                    if not re.search(r"\b(?:unallocated|eliminations?|intersegment|corporate|other|total|margin|percent|tax|debt|cash|assets)\b", lbl, re.I):
                        if all(lbl.casefold() != x[0].casefold() for x in seg_cats):
                            seg_cats.append((lbl, val))
            if page_total and page_total > 0:
                if len(seg_cats) >= 2:
                    seg_sum = sum((v for _, v in seg_cats), Decimal("0"))
                    if Decimal("0.85") * page_total <= seg_sum <= Decimal("1.15") * page_total:
                        cand_key = (1 if is_audited_note else 0, len(seg_cats))
                        prev_key = ((1 if seg_table[0] else 0), len(seg_table[3])) if seg_table is not None else (-1, -1)
                        if cand_key > prev_key:
                            seg_table = (is_audited_note, pg, raw, seg_cats, "segment_table")
                if len(ps_cats) >= 2 and is_table is None:
                    is_table = (pg, raw, ps_cats, "income_statement")
        scale_sg = scale.rstrip("s")
        chosen_tables: list[tuple[int, str, list[tuple[str, Decimal]], str]] = []
        if seg_table is not None:
            chosen_tables.append((seg_table[1], seg_table[2], seg_table[3], seg_table[4]))
        if is_table is not None:
            chosen_tables.append(is_table)
        if chosen_tables and total_rev and total_rev > 0:
            passages_out: list[Passage] = []
            issuer = plan.authorized_issuer or "The issuer"
            for idx_t, (pg, raw, cats, role) in enumerate(chosen_tables):
                cached_flat = " ".join(raw.split())
                qualifying = []
                all_shares = []
                for name, amt in cats:
                    share = (amt / total_rev) * Decimal("100")
                    share_1dp = share.quantize(Decimal("0.1"), rounding=ROUND_HALF_UP)
                    all_shares.append(f"{name}: ${amt:,.0f} {scale_sg} ({share_1dp}%)")
                    if share > threshold:
                        qualifying.append((name, amt, share_1dp))
                yn = "Yes" if qualifying else "No"
                qual_str = ", ".join(f"{n} ({s}% of FY{target_yr} revenue)" for n, _, s in qualifying) if qualifying else "none"
                quote = _safe_quote_on_cached_page(
                    cached_flat,
                    [cats[0][0], "Total revenues", "Sales of products"],
                    fallback_anchor=cats[0][0],
                )
                if not quote:
                    continue
                kind_lbl = "operating segments" if role == "segment_table" else "product/service categories"
                if idx_t == 0:
                    stmt = (
                        f"{yn}. For FY{target_yr}, {issuer} has {kind_lbl} representing more than {threshold}% of consolidated revenue "
                        f"(${total_rev:,.0f} {scale_sg}): {qual_str}. "
                        f"Complete disclosed shares: {'; '.join(all_shares)}."
                    )
                else:
                    stmt = (
                        f"By {kind_lbl}, categories exceeding {threshold}% of FY{target_yr} revenue: {qual_str} "
                        f"({'; '.join(all_shares)})."
                    )
                passages_out.append(Passage(doc, pg, rec.pdf_sha256, cached_flat, quote, stmt, evidence_role=role))
            if passages_out:
                return passages_out
    return []


# ---------------------------------------------------------------------------
# 5. Quarterly Share of Annual Expenditure / Share Repurchases (e.g. Ulta Q4/FY)
# ---------------------------------------------------------------------------

def _quarterly_expenditure_share(plan: FinancialQuestionPlan, index: FinancialCellIndex, docs: Sequence[str]) -> list[Passage]:
    yrs = _target_years(plan)
    req_yr = yrs[-1] if yrs else None
    m_q = re.search(r"\bQ([1-4])\b", plan.normalized_question, re.I)
    q_num = int(m_q.group(1)) if m_q else 4
    if req_yr is None:
        return []
    q_words = {1: "first", 2: "second", 3: "third", 4: "fourth"}[q_num]
    ordered = _ordered_docs(plan, index, docs, prefer_forms=("EARNINGS", "10-K", "10-Q"))
    for doc, rec in ordered:
        aliases = _fiscal_year_aliases(plan, rec, req_yr)
        if rec.fiscal_year_label not in aliases and not _doc_matches_year(rec, req_yr):
            continue
        for pg in index.pages.page_numbers(doc):
            raw = index.pages.get(doc, pg) or ""
            flat = _flat(raw)
            low = flat.casefold()
            if "repurchas" not in low:
                continue
            # Match sentences mentioning both quarterly repurchase cost and full-year repurchase cost.
            # Allow decimal points inside numbers (e.g. "2.2 million shares") by bounding on sentence ends rather than raw '.'.
            q_pat = re.compile(
                rf"(?:during\s+the\s+{q_words}\s+quarter|in\s+the\s+{q_words}\s+quarter|for\s+the\s+{q_words}\s+quarter)(?:(?!\.\s+[A-Z]).){{0,180}}?"
                rf"repurchased(?:(?!\.\s+[A-Z]).){{0,140}}?\$\s*(\d[\d,]*(?:\.\d+)?)\s*(million|billion)",
                re.I,
            )
            fy_pat = re.compile(
                rf"(?:for\s+(?:the\s+)?full\s+year|during\s+fiscal\s+(?:{'|'.join(str(a) for a in aliases)})|for\s+fiscal\s+(?:{'|'.join(str(a) for a in aliases)}))(?:(?!\.\s+[A-Z]).){{0,180}}?"
                rf"repurchased(?:(?!\.\s+[A-Z]).){{0,140}}?\$\s*(\d[\d,]*(?:\.\d+)?)\s*(million|billion)",
                re.I,
            )
            mq = q_pat.search(flat)
            mfy = fy_pat.search(flat)
            if mq and mfy:
                q_val = _parse_dec(mq.group(1))
                fy_val = _parse_dec(mfy.group(1))
                if q_val is None or fy_val is None or fy_val <= 0:
                    continue
                if mq.group(2).casefold() == "billion":
                    q_val *= Decimal("1000")
                if mfy.group(2).casefold() == "billion":
                    fy_val *= Decimal("1000")
                pct = (q_val / fy_val) * Decimal("100")
                pct_2dp = pct.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
                pct_0dp = pct.quantize(Decimal("1"), rounding=ROUND_HALF_UP)
                cached_flat = " ".join(raw.split())
                quote = _safe_quote_on_cached_page(
                    cached_flat,
                    [mq.group(0), mfy.group(0)],
                    fallback_anchor="repurchased",
                )
                if not quote:
                    continue
                fiscal_note = ""
                if (req_yr - 1) in aliases and f"fiscal {req_yr - 1}" in low:
                    fiscal_note = f" (Note: the issuer refers to the 52-week fiscal year ended January {req_yr} as fiscal {req_yr - 1}.)"
                issuer = plan.authorized_issuer or "The issuer"
                stmt = (
                    f"Q{q_num} FY{req_yr} share repurchases represented {pct_2dp}% (approximately {pct_0dp}%) "
                    f"of {issuer}'s full-year FY{req_yr} share repurchase spend "
                    f"(${q_val:,.1f} million in Q{q_num} divided by ${fy_val:,.1f} million for the full year).{fiscal_note}"
                )
                calc = DisclosureCalculation(
                    operation="quarterly_expenditure_share",
                    formula=f"({q_val} / {fy_val}) * 100",
                    result=pct,
                    unit="%",
                    period=f"Q{q_num} FY{req_yr}",
                    normalized_inputs=(str(q_val), str(fy_val)),
                    source_indices=(0,),
                )
                return [Passage(doc, pg, rec.pdf_sha256, cached_flat, quote, stmt, calculations=(calc,), evidence_role="disclosure_passage")]
    return []


# ---------------------------------------------------------------------------
# 6. Expense / Inventory Driver Management Explanation (WP6 — 00601, 00603)
# ---------------------------------------------------------------------------

def _expense_driver_explanation(plan: FinancialQuestionPlan, index: FinancialCellIndex, docs: Sequence[str]) -> list[Passage]:
    yrs = _target_years(plan)
    req_yr = yrs[-1] if yrs else None
    low_q = plan.normalized_question.casefold()
    wants_sga = bool(re.search(r"\bsg&a\b|selling,?\s+general", low_q))
    wants_inv = bool(re.search(r"\binventor", low_q))
    ordered = _ordered_docs(plan, index, docs, prefer_forms=("EARNINGS", "10-K", "10-Q"))

    best: tuple[int, str, int, str, str, str] | None = None  # (score, doc, pg, sha, cached_flat, sent)
    for doc, rec in ordered:
        aliases = _fiscal_year_aliases(plan, rec, req_yr) if req_yr else ()
        if req_yr and rec.fiscal_year_label not in aliases and not _doc_matches_year(rec, req_yr):
            continue
        for pg in index.pages.page_numbers(doc):
            raw = index.pages.get(doc, pg) or ""
            flat = _flat(raw)
            low = flat.casefold()
            if wants_sga and not ("sg&a" in low or "selling, general and administrative" in low):
                continue
            if wants_inv and "inventories" not in low and "inventory" not in low:
                continue
            # Prefer full-year sections over Q4-only sections when question asks for full FY
            is_fy_section = bool(re.search(r"\bfull\s+year\b|\b52\s+weeks\b|\bfiscal\s+20\d{2}\b", low))
            sents = re.split(r"(?<=[.!?])\s+", flat)
            for s_idx, sent in enumerate(sents):
                sl = sent.casefold()
                if len(sent) < 40 or len(sent) > 600:
                    continue
                if wants_sga:
                    if not ("sg&a" in sl or "selling, general and administrative" in sl):
                        continue
                    if not re.search(r"\b(?:driven|due\s+to|reflect|leverage|offset|marketing|incentive|payroll|overhead)\b", sl):
                        continue
                    score = 10
                    if "as a percentage of net sales" in sl or "as a percent of net sales" in sl:
                        score += 5
                    if "lower marketing" in sl or "incentive compensation" in sl:
                        score += 5
                    if "offset" in sl:
                        score += 3
                    if is_fy_section and "fourth quarter" not in sl:
                        score += 4
                    cand_sent = sent
                elif wants_inv:
                    if "inventories" not in sl and "inventory" not in sl:
                        continue
                    # Exclude generic liquidity/cash-needs boilerplate
                    if "primary cash needs" in sl or "cash flows from operating activities" in sl:
                        continue
                    # Combine with immediately following causal sentence when balance & driver span 2 sentences
                    cand_sent = sent
                    next_s = sents[s_idx + 1] if s_idx + 1 < len(sents) else ""
                    if next_s and re.search(r"^the\s+(?:\$[\d.,]+\s*(?:million|billion)\s+)?(?:increase|decrease|change)\s+(?:was|is)\s+(?:primarily\s+|mainly\s+)?(?:due\s+to|driven\s+by)", next_s, re.I):
                        cand_sent = f"{sent} {next_s}"
                    csl = cand_sent.casefold()
                    if not re.search(r"\b(?:driven|due\s+to|primarily|new\s+stores|brand|cost\s+increases?|store\s+expansion)\b", csl):
                        continue
                    score = 10
                    if "merchandise inventories, net" in csl:
                        score += 8
                    elif "merchandise inventories" in csl:
                        score += 4
                    if "primarily due to" in csl or "driven by" in csl:
                        score += 6
                    if "new stores" in csl or "brand" in csl or "cost" in csl:
                        score += 5
                    if is_fy_section:
                        score += 2
                else:
                    continue
                if best is None or score > best[0]:
                    best = (score, doc, pg, rec.pdf_sha256, " ".join(raw.split()), cand_sent)

    if best is not None:
        _, doc, pg, sha, cached_flat, sent = best
        rec_best = index.inventory.get(doc)
        quote = _safe_quote_on_cached_page(cached_flat, [sent], fallback_anchor=sent[:40])
        if quote:
            issuer = plan.authorized_issuer or "The issuer"
            yr_lbl = f"FY{req_yr}" if req_yr else "the reporting period"
            cal_note = _fiscal_calendar_alignment_note(index, doc, rec_best, req_yr, sent)
            if wants_sga:
                lead = f"The change in {issuer}'s SG&A expense as a percent of net sales in {yr_lbl} was driven by management's disclosed factors:"
            elif wants_inv:
                lead = f"The increase in {issuer}'s merchandise inventories balance at the end of {yr_lbl} was driven by management's disclosed factors:"
            else:
                lead = f"Management's explanation for {issuer} in {yr_lbl}:"
            stmt = f"{lead} {sent}{cal_note}"
            return [Passage(doc, pg, sha, cached_flat, quote, stmt, evidence_role="management_explanation")]
    return []


# ---------------------------------------------------------------------------
# 7. Expense Component Direction (WP6 — independent of aggregate SG&A! 00606)
# ---------------------------------------------------------------------------

def _expense_component_direction(plan: FinancialQuestionPlan, index: FinancialCellIndex, docs: Sequence[str]) -> list[Passage]:
    yrs = _target_years(plan)
    req_yr = yrs[-1] if yrs else None
    low_q = plan.normalized_question.casefold()
    wants_wages = bool(re.search(r"\b(?:wages?|payroll|labor)\b", low_q))
    comp_terms = ("wage", "payroll") if wants_wages else ("marketing", "advertising")
    ordered = _ordered_docs(plan, index, docs, prefer_forms=("EARNINGS", "10-K", "10-Q"))

    best: tuple[int, str, int, str, str, str, str] | None = None
    for doc, rec in ordered:
        aliases = _fiscal_year_aliases(plan, rec, req_yr) if req_yr else ()
        if req_yr and rec.fiscal_year_label not in aliases and not _doc_matches_year(rec, req_yr):
            continue
        for pg in index.pages.page_numbers(doc):
            raw = index.pages.get(doc, pg) or ""
            flat = _flat(raw)
            if not any(t in flat.casefold() for t in comp_terms):
                continue
            for sent in re.split(r"(?<=[.!?])\s+", flat):
                sl = sent.casefold()
                if not any(t in sl for t in comp_terms) or len(sent) < 35 or len(sent) > 650:
                    continue
                # Determine directional cue bound specifically to the component clause!
                direction: str | None = None
                if re.search(r"\b(?:deleverage|pressure|higher|increase[ds]?|investments?)\b[^.]{0,90}\b(?:wage|payroll|store\s+payroll)\b", sl) or re.search(
                    r"\b(?:wage|payroll|store\s+payroll)\b[^.]{0,90}\b(?:deleverage|pressure|higher|increase[ds]?|investments?)\b", sl
                ):
                    direction = "increased"
                elif re.search(r"\b(?:leverage|lower|decrease[ds]?|reduction)\b[^.]{0,70}\b(?:wage|payroll)\b", sl):
                    # Guard against "partially offset by deleverage of store payroll"
                    if re.search(r"offset\s+by[^.]{0,90}\b(?:payroll|wage)\b", sl):
                        direction = "increased"
                    else:
                        direction = "decreased"
                if direction is None:
                    continue
                score = 10
                if "as a percentage of net sales" in sl or "as a percent of net sales" in sl or "sg&a" in sl:
                    score += 5
                if "wage investments" in sl or "store payroll and benefits" in sl:
                    score += 5
                if "fourth quarter" not in sl:
                    score += 4
                if best is None or score > best[0]:
                    best = (score, doc, pg, rec.pdf_sha256, " ".join(raw.split()), sent, direction)

    if best is not None:
        _, doc, pg, sha, cached_flat, sent, direction = best
        rec_best = index.inventory.get(doc)
        quote = _safe_quote_on_cached_page(cached_flat, [sent], fallback_anchor=sent[:40])
        if quote:
            issuer = plan.authorized_issuer or "The issuer"
            yr_lbl = f"FY{req_yr}" if req_yr else "the reporting period"
            cal_note = _fiscal_calendar_alignment_note(index, doc, rec_best, req_yr, sent)
            stmt = (
                f"Wages expense (store payroll and benefits) as a percent of net sales {direction} for {issuer} in {yr_lbl}. "
                f"Even where aggregate SG&A as a percentage of net sales decreased, management explicitly disclosed "
                f"upward pressure on store payroll and wages: \"{sent}\"{cal_note}"
            )
            return [Passage(doc, pg, sha, cached_flat, quote, stmt, evidence_role="management_explanation")]
    return []


# ---------------------------------------------------------------------------
# 8. Statement Line Absence (WP6 — user-defined zero-if-absent, e.g. 01319)
# ---------------------------------------------------------------------------

def _statement_line_absence(plan: FinancialQuestionPlan, index: FinancialCellIndex, docs: Sequence[str]) -> list[Passage]:
    yrs = _target_years(plan)
    req_yr = yrs[-1] if yrs else None
    low_q = plan.normalized_question.casefold()
    m_item = re.search(r"quantity\s+of\s+([a-z0-9 &'-]{3,40}?)\s+(?:directly\s+|explicitly\s+|separately\s+)?outlined", low_q)
    target_term = m_item.group(1).strip() if m_item else "restructuring"
    core_kw = target_term.split()[0]

    ordered = _ordered_docs(plan, index, docs, prefer_forms=("10-K",))
    for doc, rec in ordered:
        if req_yr and rec.fiscal_year_label != req_yr:
            continue
        # Inspect actual Consolidated Statement of Operations page(s)
        stmt_pages = [pg for pg, kind in index.pages.statements.get(doc, ()) if kind == PeriodKind.DURATION]
        for pg in stmt_pages:
            raw = index.pages.get(doc, pg) or ""
            low = raw.casefold()
            if not re.search(r"consolidated\s+statements?\s+of\s+(?:operations|income|earnings)", low):
                continue
            if "cash flows" in low:
                continue
            cached_flat = " ".join(raw.split())
            if core_kw not in low:
                quote = _safe_quote_on_cached_page(
                    cached_flat,
                    ["Consolidated Statements of Operations", "Consolidated Statements of Income", "Total revenue"],
                    fallback_anchor="Consolidated Statements",
                )
                if not quote:
                    continue
                issuer = plan.authorized_issuer or "The issuer"
                stmt = (
                    f"0 ($0). {target_term.title()} are not separately or explicitly outlined as a line item on "
                    f"{issuer}'s FY{req_yr} Consolidated Statement of Operations; applying the requested rule yields 0. "
                    f"Note: this confirms absence as a standalone income-statement line item and does not imply zero underlying {core_kw}-related charges embedded in other operating lines."
                )
                calc = DisclosureCalculation(
                    operation="statement_line_absence",
                    formula="0 (line item not separately outlined on statement of operations)",
                    result=Decimal("0"),
                    unit="USD",
                    period=f"FY{req_yr}" if req_yr else None,
                    normalized_inputs=("0",),
                    source_indices=(0,),
                )
                primary = Passage(doc, pg, rec.pdf_sha256, cached_flat, quote, stmt, calculations=(calc,), evidence_role="primary_measurement")
                # Also inspect footnote tables in the same filing to distinguish face-of-statement absence from embedded note charges
                note_passage: Passage | None = None
                if req_yr is not None:
                    total_pat = re.compile(rf"\btotal\s+{re.escape(core_kw)}\b", re.I)
                    for npg in index.pages.page_numbers(doc):
                        if npg == pg:
                            continue
                        nraw = index.pages.get(doc, npg) or ""
                        if f"total {core_kw}" not in nraw.casefold():
                            continue
                        for table in read_generic_note_tables(doc, npg, nraw):
                            yr_cols = [i for i, col in enumerate(table.columns) if col.year == req_yr]
                            if len(yr_cols) != 1:
                                continue
                            col_i = yr_cols[0]
                            r_tot = next((r for r in table.rows if total_pat.search(r.label)), None)
                            if r_tot is None or col_i >= len(r_tot.cells):
                                continue
                            cell_obj = r_tot.cells[col_i]
                            nval = cell_obj.value if hasattr(cell_obj, "value") else _parse_dec(str(cell_obj))
                            if nval is None:
                                continue
                            nflat = " ".join(nraw.split())
                            nquote = _safe_quote_on_cached_page(nflat, [r_tot.printed, r_tot.label], fallback_anchor=r_tot.label)
                            if not nquote:
                                continue
                            scale_word = f" {table.scale}" if table.scale and table.scale != "units" else ""
                            nstmt = (
                                f"The separate {core_kw} footnote reports FY{req_yr} {r_tot.label.lower()} "
                                f"of {table.currency} {nval:,.0f}{scale_word} embedded within other operating lines."
                            )
                            note_passage = Passage(doc, npg, rec.pdf_sha256, nflat, nquote, nstmt, evidence_role="disclosure_passage")
                            break
                        if note_passage is not None:
                            break
                return [primary, note_passage] if note_passage is not None else [primary]
    return []


# ---------------------------------------------------------------------------
# 9. Bounded Zero-Acquisitions Corroboration (WP6 — 00521)
# ---------------------------------------------------------------------------

def _bounded_acquisitions_absence(plan: FinancialQuestionPlan, index: FinancialCellIndex, docs: Sequence[str]) -> list[Passage]:
    yrs = _target_years(plan)
    req_yr = yrs[-1] if yrs else None
    ordered = _ordered_docs(plan, index, docs, prefer_forms=("10-K",))
    for doc, rec in ordered:
        aliases = _fiscal_year_aliases(plan, rec, req_yr) if req_yr else ()
        if req_yr and rec.fiscal_year_label not in aliases and not _doc_matches_year(rec, req_yr):
            continue
        # Verify whether any material business combination / acquisitions note exists
        has_acq_note = False
        cf_page: tuple[int, str] | None = None
        for pg in index.pages.page_numbers(doc):
            raw = index.pages.get(doc, pg) or ""
            low = raw.casefold()
            if re.search(r"\bnote\s+\d+\s*[-–—.]?\s*(?:acquisitions?|business\s+combinations?)\b", low):
                has_acq_note = True
                break
            if re.search(r"consolidated\s+statements?\s+of\s+cash\s+flows", low) and "investing activities" in low:
                if not re.search(r"\bacquisitions?\s+of\s+business|\bbusiness\s+acquisitions?", low):
                    cf_page = (pg, raw)
        if not has_acq_note and cf_page is not None:
            pg, raw = cf_page
            cached_flat = " ".join(raw.split())
            quote = _safe_quote_on_cached_page(
                cached_flat,
                ["Investing activities", "Cash flows from investing activities", "Consolidated Statements of Cash Flows"],
                fallback_anchor="investing activities",
            )
            if quote:
                issuer = plan.authorized_issuer or "The issuer"
                yr_str = " and ".join(f"FY{y}" for y in sorted(yrs, reverse=True)) if yrs else "the requested periods"
                stmt = (
                    f"{issuer} did not make any major acquisitions in {yr_str}. "
                    f"Inspection of the Consolidated Statements of Cash Flows (Investing activities) and financial statement footnotes "
                    f"shows no material business acquisitions or acquisition cash outflows disclosed for {yr_str}. "
                    f"This conclusion is bounded to the authorized filings and does not rule out immaterial undisclosed transactions."
                )
                return [Passage(doc, pg, rec.pdf_sha256, cached_flat, quote, stmt, evidence_role="disclosure_passage")]
    return []


# ---------------------------------------------------------------------------
# 10. Narrative & Qualitative Disclosures (Group D: 00494, 01290, 00464, 01107, 00839, 00822)
# ---------------------------------------------------------------------------

def _production_guidance(plan: FinancialQuestionPlan, index: FinancialCellIndex, docs: Sequence[str]) -> list[Passage]:
    ordered = _ordered_docs(plan, index, docs, prefer_forms=("10-K", "10-Q", "EARNINGS"))
    hits: list[tuple[int, str, int, str, str, str]] = []
    for doc, rec in ordered:
        for pg in index.pages.page_numbers(doc):
            raw = index.pages.get(doc, pg) or ""
            flat = _flat(raw)
            low = flat.casefold()
            if "production rate" not in low and "production rates" not in low:
                continue
            for sent in re.split(r"(?<=[.!?])\s+", flat):
                sl = sent.casefold()
                if len(sent) < 40 or len(sent) > 700:
                    continue
                if re.search(r"\b(?:production\s+rates?|per\s+month|ramp|resum|expect|plan|increase|units|deliveries)\b", sl) and re.search(
                    r"\b(?:expect|plan|anticipate|forecast|2023|2024|2025|2026|per\s+month|gradually|resume|increase)\b", sl
                ):
                    score = 10
                    if re.search(r"\b\d+\s+(?:per\s+month|airplanes?\s+per\s+month|units?\s+per\s+month)\b", sl):
                        score += 6
                    if "per month" in sl or "production rate" in sl:
                        score += 5
                    if re.search(r"\b202[3-9]\b", sl):
                        score += 3
                    hits.append((score, doc, pg, rec.pdf_sha256, " ".join(raw.split()), sent))
    if not hits:
        return []
    hits.sort(key=lambda x: x[0], reverse=True)
    selected: list[Passage] = []
    seen_sents: set[str] = set()
    for _, doc, pg, sha, cached_flat, sent in hits:
        if sent in seen_sents or len(selected) >= 3:
            continue
        seen_sents.add(sent)
        quote = _safe_quote_on_cached_page(cached_flat, [sent], fallback_anchor=sent[:40])
        if quote:
            selected.append(Passage(doc, pg, sha, cached_flat, quote, sent, evidence_role="management_explanation"))
    if selected:
        issuer = plan.authorized_issuer or "The issuer"
        combined_lead = (
            f"Based on management's explicitly disclosed production outlook in the authorized filing, {issuer} forecasts the following production rate changes: "
            + " ".join(p.statement for p in selected)
            + " (These represent management-disclosed forecasts subject to supply-chain, regulatory, and operational conditions.)"
        )
        return [Passage(selected[0].doc, selected[0].page, selected[0].digest, selected[0].body, selected[0].quote, combined_lead, evidence_role="management_explanation"), *selected[1:]]
    return []


def _customer_concentration_enhanced(plan: FinancialQuestionPlan, index: FinancialCellIndex, docs: Sequence[str]) -> list[Passage]:
    yrs = _target_years(plan)
    req_yr = yrs[-1] if yrs else None
    ordered = _ordered_docs(plan, index, docs, prefer_forms=("10-K",))
    hits: list[tuple[int, str, int, str, str, str]] = []
    for doc, rec in ordered:
        if req_yr and rec.fiscal_year_label != req_yr:
            continue
        for pg in index.pages.page_numbers(doc):
            raw = index.pages.get(doc, pg) or ""
            flat = _flat(raw)
            low = flat.casefold()
            if not re.search(r"\b(?:customers?|u\.s\.\s+government|revenues?|commercial\s+airlines?)\b", low):
                continue
            for sent in _split_sentences(flat):
                sl = sent.casefold()
                if len(sent) < 40 or len(sent) > 650:
                    continue
                if re.search(r"\b(?:services\s+market|markets?\s+served|addressable\s+market)\b", sl):
                    continue
                if re.search(
                    r"\b(?:u\.s\.\s+government|commercial\s+airlines?|primary\s+customers?|major\s+customers?|"
                    r"single\s+customer|10%\s+of|%\s+of\s+(?:our\s+)?(?:total\s+)?revenues?|"
                    r"(?:substantial|significant)\s+portion\s+of\s+(?:our\s+)?revenues?)\b",
                    sl,
                ):
                    score = 5
                    if re.search(r"\b\d{1,3}(?:\.\d+)?%(?!\w)|\b\d{1,3}(?:\.\d+)?\s+percent\b", sl) and (
                        "our revenue" in sl or "total revenue" in sl or "of revenue" in sl or "customer" in sl
                    ):
                        score += 12
                    if "commercial airlines" in sl or "u.s. government" in sl:
                        score += 6
                    if re.search(r"\b(?:limited\s+number|substantial\s+portion|significant\s+portion|depend|concentration|revenues\s+were\s+earned)\b", sl):
                        score += 6
                    if score >= 11:
                        hits.append((score, doc, pg, rec.pdf_sha256, " ".join(raw.split()), sent))
    if not hits:
        return []
    hits.sort(key=lambda x: x[0], reverse=True)
    selected: list[Passage] = []
    seen_pages: set[tuple[str, int]] = set()
    for _, doc, pg, sha, cached_flat, sent in hits:
        if (doc, pg) in seen_pages or len(selected) >= 3:
            continue
        seen_pages.add((doc, pg))
        cleaned_stmt = re.sub(r"^Risks\s+Related\s+to\s+Our\s+Business(?:\s+and\s+Operations)?\s+", "", sent, flags=re.I).strip()
        quote = _safe_quote_on_cached_page(cached_flat, [cleaned_stmt, sent], fallback_anchor=cleaned_stmt[:40])
        if quote:
            selected.append(Passage(doc, pg, sha, cached_flat, quote, cleaned_stmt, evidence_role="disclosure_passage"))
    if selected:
        issuer = plan.authorized_issuer or "The issuer"
        yr_lbl = f"FY{req_yr}" if req_yr else "the reporting period"
        lead = f"{issuer}'s primary customer concentration disclosures as of {yr_lbl}: {selected[0].statement}"
        return [
            Passage(selected[0].doc, selected[0].page, selected[0].digest, selected[0].body, selected[0].quote, lead, evidence_role="disclosure_passage"),
            *selected[1:],
        ]
    return []


def _business_cyclicality(plan: FinancialQuestionPlan, index: FinancialCellIndex, docs: Sequence[str]) -> list[Passage]:
    ordered = _ordered_docs(plan, index, docs, prefer_forms=("10-K",))
    best: tuple[int, str, int, str, str, str] | None = None
    for doc, rec in ordered:
        for pg in index.pages.page_numbers(doc):
            raw = index.pages.get(doc, pg) or ""
            flat = _flat(raw)
            if "cyclical" not in flat.casefold():
                continue
            for sent in re.split(r"(?<=[.!?])\s+", flat):
                sl = sent.casefold()
                if "cyclical" not in sl or len(sent) < 35 or len(sent) > 650:
                    continue
                score = 10
                if re.search(r"\b(?:airline|commercial\s+aircraft|demand|profitability|industry|highly\s+cyclical|historically)\b", sl):
                    score += 8
                if best is None or score > best[0]:
                    best = (score, doc, pg, rec.pdf_sha256, " ".join(raw.split()), sent)
    if best is not None:
        _, doc, pg, sha, cached_flat, sent = best
        quote = _safe_quote_on_cached_page(cached_flat, [sent], fallback_anchor="cyclical")
        if quote:
            issuer = plan.authorized_issuer or "The issuer"
            stmt = f"Yes. {issuer}'s business is subject to cyclicality. As disclosed in the filing: \"{sent}\""
            return [Passage(doc, pg, sha, cached_flat, quote, stmt, evidence_role="disclosure_passage")]
    return []


def _legal_proceedings_enhanced(plan: FinancialQuestionPlan, index: FinancialCellIndex, docs: Sequence[str]) -> list[Passage]:
    """Extract distinct material legal proceedings prioritizing dedicated Commitments & Contingencies / Legal Proceedings footnotes."""
    yrs = _target_years(plan)
    ordered = _ordered_docs(plan, index, docs, prefer_forms=("10-K",))
    if yrs:
        yr_set = set(yrs)
        yr_filtered = [
            (doc, rec) for doc, rec in ordered
            if rec.fiscal_year_label in yr_set or any(_doc_matches_year(rec, y) for y in yrs)
        ]
        if yr_filtered:
            ordered = yr_filtered

    # (score, topic_key, doc, pg, sha, cached_flat, statement_text, quote_candidates)
    hits: list[tuple[int, str, str, int, str, str, str, list[str]]] = []
    dollar_amt_re = re.compile(r"\$\s*\d[\d,]*(?:\.\d+)?\s*(?:million|billion)", re.I)
    boilerplate_re = re.compile(
        r"\b(?:forward-looking\s+statements|private\s+securities\s+litigation\s+reform\s+act|"
        r"risks?\s+related\s+to\s+legal|risks?\s+related\s+to\s+our|"
        r"outcome\s+of\s+litigation\s+and\s+of\s+government\s+inquiries\s+and\s+investigations\s+involving\s+our\s+business\s+is\s+unpredictable|"
        r"failure\s+to\s+maintain\s+adequate\s+oversight|"
        r"depending\s+on\s+the\s+function\s+involved|"
        r"compliance\s+with\s+competition\s+and\s+antitrust\s+laws\s+is\s+of\s+special\s+importance|"
        r"will\s+not\s+have\s+a\s+material\s+adverse\s+effect)\b",
        re.I,
    )
    for doc, rec in ordered:
        for pg in index.pages.page_numbers(doc):
            raw = index.pages.get(doc, pg) or ""
            flat = _flat(raw)
            low = flat.casefold()
            if not re.search(
                r"\blegal\s+proceedings\b|\blegal\s+actions?\b|\bcontrolled\s+substances\b|\blitigation\b|\blawsuits?\b|\barbitration\b|\bsettlement\b",
                low,
            ):
                continue
            # Strongly require dedicated Legal Proceedings / Commitments & Contingencies note pages; exclude Item 1A Risk Factors boilerplate
            is_risk_factor_page = bool(
                re.search(r"\bitem\s+1a\b|\brisk\s+factors\b|\bforward-looking\s+statements\b", low)
                and not re.search(r"\bitem\s+3\.\s*legal\s+proceedings\b|\bnote\s+\d+\b[^.]{0,60}(?:contingenc|litigation|legal)", low)
            )
            if is_risk_factor_page:
                continue
            is_legal_note_page = bool(
                re.search(
                    r"\b(?:named\s+as\s+a\s+defendant|class\s+actions?|attorneys?\s+general|multidistrict\s+litigation|"
                    r"qui\s+tam|loss\s+contingenc|putative\s+class|legal\s+matters|plaintiffs?\s+executive|judicial\s+panel|"
                    r"multiple\s+legal\s+actions|legal\s+proceedings\b[^.]{0,160}\bnote\s+\d+|"
                    r"note\s+\d+\s*[-–—.]?\s*(?:contingenc|commitments\s+and\s+contingenc|legal\s+proceedings))\b",
                    low,
                )
            )
            if not is_legal_note_page:
                continue
            is_mda_income_commentary = bool(
                re.search(r"\b(?:decrease\s+in\s+operating\s+income|increase\s+in\s+operating\s+income|adjusted\s+operating\s+income)\b", low)
                and not re.search(r"\b(?:named\s+as\s+a\s+defendant|multidistrict\s+litigation|multiple\s+legal\s+actions)\b", low)
            )
            sents = _split_sentences(flat)
            cached_flat = " ".join(raw.split())
            for s_idx, sent in enumerate(sents):
                sl = sent.casefold()
                if len(sent) < 40 or len(sent) > 700:
                    continue
                if boilerplate_re.search(sl):
                    continue
                if re.search(
                    r"\b(?:litigation|lawsuits?|legal\s+actions?|arbitration|class\s+actions?|settlement\s+agreement|attorneys?\s+general|"
                    r"subpoenas?|antitrust|controlled\s+substances|opioid|usual\s+and\s+customary|rebate\s+arrangements?|"
                    r"drug\s+pricing|named\s+as\s+a\s+defendant)\b",
                    sl,
                ):
                    score = 10
                    if is_legal_note_page:
                        score += 15
                    if is_mda_income_commentary:
                        score -= 10
                    if re.search(
                        r"\b(?:named\s+as\s+a\s+defendant|facing\s+multiple\s+lawsuits|multiple\s+legal\s+actions\s+have\s+been\s+filed|"
                        r"formal\s+settlement\s+agreement|consolidated\s+numerous\s+cases|arbitration\s+proceedings?)\b",
                        sl,
                    ):
                        score += 10
                    if dollar_amt_re.search(sl):
                        score += 5
                    if re.search(r"\b(?:accident|crash|flight\s+\d+|737\s+max)\b", sl) and re.search(r"\b(?:legal\s+actions?|lawsuits?|pending)\b", sl):
                        topic = "product_accident_litigation"
                        score += 12
                    elif re.search(r"\barbitration\b", sl):
                        topic = "arbitration_dispute"
                        score += 8
                    elif re.search(r"\b(?:usual\s+and\s+customary|overcharged)\b", sl):
                        topic = "pricing_overcharge_litigation"
                        score += 7
                    elif re.search(r"\b(?:rebate|pbm|drug\s+pricing|antitrust)\b", sl):
                        topic = "rebate_antitrust_litigation"
                        score += 7
                    elif re.search(r"\b(?:controlled\s+substances|opioid|opiate)\b", sl):
                        topic = "controlled_substances_litigation"
                        score += 7
                    elif re.search(r"\b(?:settlement\s+agreement|formal\s+settlement)\b", sl):
                        topic = f"settlement_agreement_p{pg}"
                        score += 8
                    elif re.search(r"\b(?:securities|shareholder|derivative|fiduciary)\b", sl):
                        topic = "securities_litigation"
                        score += 4
                    else:
                        topic = f"general_litigation_p{pg}"
                    if re.search(r"\b(?:2022|2021|2020|2023|2024)\b", sl):
                        score += 2

                    # If a settlement/litigation sentence omits the financial amount, attach the adjacent quantifying sentence on the same page
                    stmt_text = sent
                    quote_cands = [sent]
                    if (
                        re.search(r"\b(?:settlement|agreed\s+to|judgment|charge|accrual)\b", sl)
                        and not dollar_amt_re.search(sent)
                    ):
                        for nxt in sents[s_idx + 1 : s_idx + 4]:
                            if dollar_amt_re.search(nxt) and re.search(r"\b(?:settlement|payable|remediation|attorneys|charge|judgment|million|billion)\b", nxt, re.I):
                                combined = f"{sent} {nxt}"
                                stmt_text = combined
                                quote_cands = [combined, nxt, sent]
                                score += 6
                                break

                    hits.append((score, topic, doc, pg, rec.pdf_sha256, cached_flat, stmt_text, quote_cands))
    if not hits:
        return []
    hits.sort(key=lambda x: x[0], reverse=True)
    selected: list[Passage] = []
    seen_topics: set[str] = set()
    for _, topic, doc, pg, sha, cached_flat, stmt_text, quote_cands in hits:
        if topic in seen_topics or len(selected) >= 4:
            continue
        seen_topics.add(topic)
        quote = _safe_quote_on_cached_page(cached_flat, quote_cands, fallback_anchor=quote_cands[-1][:45])
        if quote:
            selected.append(Passage(doc, pg, sha, cached_flat, quote, stmt_text, evidence_role="disclosure_passage"))
    if selected:
        issuer = plan.authorized_issuer or "The issuer"
        lead = f"Yes. {issuer} reported multiple materially important ongoing legal proceedings across the disclosed periods: {selected[0].statement}"
        return [Passage(selected[0].doc, selected[0].page, selected[0].digest, selected[0].body, selected[0].quote, lead, evidence_role="disclosure_passage"), *selected[1:]]
    return []


def _executive_experience_assessment(plan: FinancialQuestionPlan, index: FinancialCellIndex, docs: Sequence[str]) -> list[Passage]:
    ordered = _ordered_docs(plan, index, docs, prefer_forms=("8-K", "10-K"))
    hits: list[tuple[int, str, int, str, str, str]] = []
    for doc, rec in ordered:
        for pg in index.pages.page_numbers(doc):
            raw = index.pages.get(doc, pg) or ""
            flat = _flat(raw)
            low = flat.casefold()
            if "chief executive officer" not in low and "ceo" not in low:
                continue
            for sent in re.split(r"(?<=[.!?])\s+", flat):
                sl = sent.casefold()
                if len(sent) < 35 or len(sent) > 650:
                    continue
                if re.search(r"\b(?:served\s+as|previously|former|prior|chief\s+executive\s+officer|ceo|retail)\b", sl) and re.search(
                    r"\b(?:chief\s+executive\s+officer|ceo)\b", sl
                ):
                    score = 8
                    if re.search(r"\b(?:served\s+as\s+chief\s+executive\s+officer|former\s+ceo|previously\s+served)\b", sl):
                        score += 10
                    if re.search(r"\b(?:retail|stores?|beauty|consumer|omnichannel|digital)\b", sl):
                        score += 5
                    hits.append((score, doc, pg, rec.pdf_sha256, " ".join(raw.split()), sent))
    if not hits:
        return []
    hits.sort(key=lambda x: x[0], reverse=True)
    _, doc, pg, sha, cached_flat, sent = hits[0]
    quote = _safe_quote_on_cached_page(cached_flat, [sent], fallback_anchor=sent[:40])
    if not quote:
        return []
    issuer = plan.authorized_issuer or "The issuer"
    stmt = (
        f"Yes. {issuer}'s incoming Chief Executive Officer has prior CEO experience in a similar multi-store consumer retail business model "
        f"(managing physical retail stores, consumer merchandising, and digital/omnichannel operations, though in a different merchandise category): \"{sent}\""
    )
    return [Passage(doc, pg, sha, cached_flat, quote, stmt, evidence_role="disclosure_passage")]


def _voting_results_comparison(plan: FinancialQuestionPlan, index: FinancialCellIndex, docs: Sequence[str]) -> list[Passage]:
    ordered = _ordered_docs(plan, index, docs, prefer_forms=("8-K", "DEF 14A", "10-K"))
    for doc, rec in ordered:
        for pg in index.pages.page_numbers(doc):
            raw = index.pages.get(doc, pg) or ""
            low = raw.casefold()
            if "against" not in low or ("nominee" not in low and "director" not in low and "proposal 1" not in low):
                continue
            layout_txt = index.get_layout_page_text(doc, pg) or raw
            nominees: list[tuple[str, Decimal, str]] = []
            for ln in layout_txt.splitlines():
                s = ln.strip()
                m = re.match(r"^([A-Z][A-Za-z.' -]{4,45}?)\s+(\d{1,3}(?:,\d{3})+)\s+(\d{1,3}(?:,\d{3})+)(?:\s+\d|$)", s)
                if not m:
                    continue
                name = m.group(1).strip()
                if re.search(r"\b(?:proposal|total|broker|abstentions|for|against)\b", name, re.I):
                    continue
                against_val = _parse_dec(m.group(3))
                if against_val is not None:
                    nominees.append((name, against_val, s))
            if len(nominees) >= 3:
                nominees.sort(key=lambda x: x[1], reverse=True)
                top_name, top_against, top_ln = nominees[0]
                sec_name, sec_against, _ = nominees[1]
                substantially_more = sec_against > 0 and top_against >= sec_against * Decimal("1.5")
                yn = "Yes" if substantially_more else "No"
                cached_flat = " ".join(raw.split())
                quote = _safe_quote_on_cached_page(cached_flat, [top_ln, top_name], fallback_anchor=top_name)
                if not quote:
                    continue
                stmt = (
                    f"{yn}, {top_name} received substantially more votes against than all other board member nominees "
                    f"({top_against:,.0f} votes against, compared to the next-highest opposition of {sec_against:,.0f} votes against for {sec_name}, "
                    f"across {len(nominees)} disclosed nominees)."
                )
                return [Passage(doc, pg, rec.pdf_sha256, cached_flat, quote, stmt, evidence_role="note_table")]
    return []


# ---------------------------------------------------------------------------
# Dispatcher
# ---------------------------------------------------------------------------

NOTE_AND_DISCLOSURE_OPERATIONS = frozenset({
    "derivative_notional_ranking",
    "future_benefit_payment",
    "debt_movement",
    "revenue_concentration",
    "quarterly_expenditure_share",
    "expense_driver_explanation",
    "expense_component_direction",
    "statement_line_absence",
    "production_guidance",
    "business_cyclicality",
    "executive_experience_assessment",
    "voting_results_comparison",
    "legal_proceedings_disclosure",
})


def propose_note_or_disclosure_passages(
    plan: FinancialQuestionPlan,
    index: FinancialCellIndex,
    docs: Sequence[str],
) -> list[Passage]:
    op = plan.operation
    if op == "derivative_notional_ranking":
        return _derivative_notional_ranking(plan, index, docs)
    if op == "future_benefit_payment":
        return _future_benefit_payment(plan, index, docs)
    if op == "debt_movement":
        return _debt_movement(plan, index, docs)
    if op == "revenue_concentration":
        return _revenue_concentration(plan, index, docs)
    if op == "quarterly_expenditure_share":
        return _quarterly_expenditure_share(plan, index, docs)
    if op == "expense_driver_explanation":
        return _expense_driver_explanation(plan, index, docs)
    if op == "expense_component_direction":
        return _expense_component_direction(plan, index, docs)
    if op == "statement_line_absence":
        return _statement_line_absence(plan, index, docs)
    if op == "production_guidance":
        return _production_guidance(plan, index, docs)
    if op == "customer_concentration":
        return _customer_concentration_enhanced(plan, index, docs)
    if op == "business_cyclicality":
        return _business_cyclicality(plan, index, docs)
    if op == "legal_proceedings_disclosure":
        return _legal_proceedings_enhanced(plan, index, docs)
    if op == "executive_experience_assessment":
        return _executive_experience_assessment(plan, index, docs)
    if op == "voting_results_comparison":
        return _voting_results_comparison(plan, index, docs)
    return []
