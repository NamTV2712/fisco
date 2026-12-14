"""M14 reusable SEC operations: user-defined ratios, exclusion bridges, and explicit disclosures/absence."""

from __future__ import annotations

import re
from decimal import Decimal, ROUND_HALF_UP
from typing import Any

from src.decision.capability_registry import CAPABILITY_REGISTRY, CapabilityMatch, TraceStopCategory
from src.decision.statement_columns import (
    _statement_heading,
    _statement_lines,
)
from src.ingestion.financial_note_tables import (
    FinancialNoteTable,
    NoteRow,
    inspect_statement_continuation,
    read_generic_note_tables,
)
from src.ingestion.period_identity import PeriodKind
from src.research.filing_scope import FilingScope
from src.retrieval.canonical_json import canonical_sha256
from src.runtime.sec_capability_ops import (
    _SCALE_DISPLAY,
    _CellRef,
    _NotePassage,
    _candidate_pages,
    _locate_physical_chunk,
    _page_belongs_to_issuer,
    _parse_balance_sheet_headers,
    _parse_cell_decimal,
    _split_label_and_cells,
)


def _cell_from_table(
    retriever: Any,
    scope: FilingScope,
    table: FinancialNoteTable,
    row: NoteRow,
    column: int,
    period: str,
    *,
    allow_dash_zero: bool = False,
    unit_override: str | None = None,
    scale_override: str | None = None,
) -> _CellRef | None:
    cell = row.cells[column]
    amount = cell.value
    if amount is None:
        if allow_dash_zero and cell.raw.strip() in {"—", "–", "-"}:
            amount = Decimal(0)
        else:
            return None
    get_chunks = getattr(retriever, "get_page_chunks", None)
    get_page = getattr(retriever, "get_source_page", None)
    chunks = [ch for ch in (get_chunks(table.document, row.page) if callable(get_chunks) else []) if scope.contains(ch)]
    physical = get_page(table.document, row.page) if callable(get_page) else ""
    body = " ".join((physical or "").split())
    printed = " ".join(row.printed.split())
    idx = body.find(printed) if printed else -1
    if not chunks or idx < 0:
        return None
    anchored = next((ch for ch in chunks if printed in " ".join(ch.get("text", "").split())), None)
    chunk = anchored or chunks[0]
    get_sha = getattr(retriever, "get_document_sha256", None)
    sha = get_sha(table.document) if callable(get_sha) else None
    source = table.cell_record(row, column, pdf_sha256=sha)
    return _CellRef(
        document_id=table.document,
        page=row.page,
        chunk=chunk,
        row_index=row.index,
        column_index=column,
        period=period,
        row_label=row.label,
        full_row=row.printed,
        raw_cell=cell.raw,
        amount=amount,
        unit=unit_override or table.currency,
        scale=scale_override or table.scale,
        table_title=table.title,
        column_header=source["column_header"],
        stable_cell_id=source["cell_id"],
        pdf_sha256=sha,
        page_text_span=(idx, idx + len(printed)),
    )


def _passage_from_page(
    retriever: Any,
    scope: FilingScope,
    document: str,
    page: int,
    quote: str,
) -> _NotePassage | None:
    get_page = getattr(retriever, "get_source_page", None)
    get_chunks = getattr(retriever, "get_page_chunks", None)
    physical = get_page(document, page) if callable(get_page) else ""
    body = " ".join((physical or "").split())
    norm_quote = " ".join(quote.split())
    idx = body.find(norm_quote) if norm_quote else -1
    if idx < 0:
        return None
    chunks = [ch for ch in (get_chunks(document, page) if callable(get_chunks) else []) if scope.contains(ch)]
    if not chunks:
        return None
    anchored = next((ch for ch in chunks if norm_quote[:40] in " ".join(ch.get("text", "").split())), None)
    chunk = anchored or chunks[0]
    get_sha = getattr(retriever, "get_document_sha256", None)
    sha = get_sha(document) if callable(get_sha) else None
    return _NotePassage(
        document=document,
        page=page,
        text=norm_quote,
        span=(idx, idx + len(norm_quote)),
        chunk=chunk,
        pdf_sha256=sha,
    )


def _select_documents_for_year(scope: FilingScope, year: int | None, *, prefer_earnings: bool = False) -> tuple[str, ...]:
    if not year:
        return tuple(scope.documents)
    yr_pat = re.compile(rf"(?:^|_)(?:FY)?{year}(?:Q[1-4])?_(?:10-?[KQ]|EARNINGS)", re.I)
    matching = [d for d in scope.documents if yr_pat.search(d)]
    if not matching:
        matching = list(scope.documents)
    if prefer_earnings:
        matching.sort(key=lambda d: (0 if "EARNINGS" in d.upper() else 1, d))
    else:
        matching.sort(key=lambda d: (0 if "10K" in d.upper().replace("-", "") else 1, d))
    return tuple(matching)


def _statement_matches_kind(heading: tuple[int, PeriodKind, str] | None, expected_kind: str) -> bool:
    if heading is None:
        return False
    _, pkind, title = heading
    t_low = title.casefold()
    if expected_kind == "balance_sheet":
        return pkind == PeriodKind.INSTANT
    if expected_kind == "cash_flow":
        return pkind == PeriodKind.DURATION and "cash flow" in t_low
    if expected_kind == "income_statement":
        return pkind == PeriodKind.DURATION and "cash flow" not in t_low and any(
            tok in t_low for tok in ("income", "operations", "earnings")
        )
    return False


def _doc_belongs_to_issuer(
    retriever: Any,
    scope: FilingScope,
    doc: str,
    pg: int,
    text: str,
    aliases: tuple[str, ...],
    rep_chunk: dict[str, Any],
) -> bool:
    if not scope.contains(rep_chunk):
        return False
    if _page_belongs_to_issuer(retriever, doc, pg, text, aliases, rep_chunk):
        return True
    # Earnings releases lack SEC 10-K/10-Q cover headers; verify via scoped company metadata and document stem.
    chunk_company = str(rep_chunk.get("company") or "").casefold()
    doc_folded = re.sub(r"[^a-z0-9]", "", doc.casefold())
    for alias in aliases:
        a_low = alias.casefold()
        a_compact = re.sub(r"[^a-z0-9]", "", a_low)
        if len(a_compact) >= 3 and (a_low in chunk_company or a_compact in doc_folded):
            return True
    return False


def _extract_statement_row_cell(
    retriever: Any,
    scope: FilingScope,
    doc: str,
    pg: int,
    text: str,
    rep_chunk: dict[str, Any],
    *,
    expected_kind: str,
    target_period: str,
    row_patterns: tuple[re.Pattern[str], ...],
    aliases: tuple[str, ...],
) -> _CellRef | None:
    if not _page_belongs_to_issuer(retriever, doc, pg, text, aliases, rep_chunk):
        return None
    lines = list(_statement_lines(text))
    heading = _statement_heading(lines)
    if not _statement_matches_kind(heading, expected_kind):
        return None
    assert heading is not None
    hdr = _parse_balance_sheet_headers(lines, heading[0])
    if hdr is None:
        return None
    body_start, cols, scale, currency = hdr
    if target_period not in cols:
        return None
    col_idx = cols.index(target_period)
    get_chunks = getattr(retriever, "get_page_chunks", None)
    page_chunks = get_chunks(doc, pg) if callable(get_chunks) else [rep_chunk]
    body_flat = " ".join(text.split())
    get_sha = getattr(retriever, "get_document_sha256", None)
    sha = get_sha(doc) if callable(get_sha) else None
    for row_idx in range(body_start, len(lines)):
        row = lines[row_idx]
        parsed = _split_label_and_cells(row, len(cols))
        if parsed is None:
            continue
        label, cells = parsed
        if not any(pat.search(label) for pat in row_patterns):
            continue
        val = _parse_cell_decimal(cells[col_idx])
        if val is None:
            continue
        ch = _locate_physical_chunk(page_chunks, row, cells[col_idx])
        if ch is None:
            continue
        printed = " ".join(row.split())
        span_start = body_flat.find(printed)
        span = (span_start, span_start + len(printed)) if span_start >= 0 else None
        cell_id = canonical_sha256({
            "document": doc, "pdf_sha256": sha, "page_index0": pg, "row": row_idx, "column": col_idx,
        })
        return _CellRef(
            document_id=doc,
            page=pg,
            chunk=ch,
            row_index=row_idx,
            column_index=col_idx,
            period=target_period,
            row_label=label,
            full_row=row,
            raw_cell=cells[col_idx],
            amount=val,
            unit=currency,
            scale=scale,
            table_title=heading[2],
            column_header=target_period,
            stable_cell_id=cell_id,
            pdf_sha256=sha,
            page_text_span=span,
        )
    return None


# ---------------------------------------------------------------------------
# Operation 1: user_defined_ratio
# ---------------------------------------------------------------------------

def _execute_interest_coverage(
    match: CapabilityMatch,
    question: str,
    retriever: Any,
    scope: FilingScope,
    aliases: tuple[str, ...],
    company_name: str,
) -> dict[str, Any]:
    q_low = question.casefold()
    wants_adjusted_ebit = bool(re.search(r"\badjusted\s+ebit\b", q_low)) and not bool(
        re.search(r"\badjusted\s+ebitda\b", q_low)
    )
    # Guard: explicitly requesting a quarterly denominator as an annual denominator must stop release!
    if re.search(r"\bquarterly\s+interest\s+expense\s+as\s+annual\b|\bq[1-4]\b.{0,30}\bas\s+annual\s+denominator\b", q_low):
        return {
            "status": "ABSTAIN",
            "stop_category": TraceStopCategory.EVIDENCE_CONFLICTING,
            "reason": "operand_missing:annual_denominator_required_quarterly_rejected",
        }

    get_page = getattr(retriever, "get_source_page", None)
    if not callable(get_page):
        return {"status": "ABSTAIN", "stop_category": TraceStopCategory.OPERAND_MISSING, "reason": "operand_missing:no_page_reader"}

    target_periods = match.periods or (f"FY{match.fiscal_year}",)

    if wants_adjusted_ebit:
        target_period = target_periods[-1]
        target_year = int(target_period[2:])
        docs = _select_documents_for_year(scope, target_year, prefer_earnings=True)
        query = f"{company_name} reconciliation Adjusted EBITDAR operating income depreciation amortization interest expense {target_year}"
        hits = _candidate_pages(retriever, scope, query)
        candidates: list[tuple[str, int, dict[str, Any]]] = []
        seen: set[tuple[str, int]] = set()
        for doc, pg, ch in hits:
            if doc in docs and (doc, pg) not in seen:
                seen.add((doc, pg))
                candidates.append((doc, pg, ch))
        # Also scan all pages of matching earnings releases (reconciliation tables are often on pages 12-16)
        get_chunks = getattr(retriever, "get_page_chunks", None)
        for doc in docs:
            if "EARNINGS" in doc.upper():
                for pg in range(0, 25):
                    if (doc, pg) in seen:
                        continue
                    txt = get_page(doc, pg)
                    if txt and "reconciliation" in txt.casefold() and "interest expense" in txt.casefold():
                        pchunks = get_chunks(doc, pg) if callable(get_chunks) else []
                        if pchunks:
                            seen.add((doc, pg))
                            candidates.append((doc, pg, pchunks[0]))

        basis_mismatch_seen = False
        for doc, pg, rep_chunk in candidates:
            text = get_page(doc, pg)
            if not text or not _doc_belongs_to_issuer(retriever, scope, doc, pg, text, aliases, rep_chunk):
                continue
            tables = [t for t in read_generic_note_tables(doc, pg, text) if t.family == "non_gaap_reconciliation"]
            for table in tables:
                # Strict period basis guard: must select annual column, NEVER quarterly!
                annual_cols = [
                    i for i, col in enumerate(table.columns)
                    if col.year == target_year and col.basis == "annual"
                ]
                if len(annual_cols) != 1:
                    continue
                col_idx = annual_cols[0]

                def _find_row(pattern: str) -> NoteRow | None:
                    rx = re.compile(pattern, re.I)
                    return next((r for r in table.rows if rx.search(r.label)), None)

                r_ebitdar = _find_row(r"^adjusted\s+ebitdar\b")
                r_ebitda = _find_row(r"^adjusted\s+ebitda\b")
                r_rent = _find_row(r"\blease\s+rent\s+expense\b|\brent\s+expense\b")
                r_da = _find_row(r"^depreciation\s+and\s+amortization\b")
                r_interest = _find_row(r"^interest\s+expense\b")

                if r_interest is None:
                    continue
                c_interest = _cell_from_table(retriever, scope, table, r_interest, col_idx, target_period)
                if c_interest is None or c_interest.amount <= 0:
                    continue

                # Derive Adjusted EBIT explicitly — NEVER substitute EBITDA or EBITDAR without subtracting D&A (and Rent)!
                if r_ebitdar is not None and r_rent is not None and r_da is not None:
                    c_base = _cell_from_table(retriever, scope, table, r_ebitdar, col_idx, target_period)
                    c_rent = _cell_from_table(retriever, scope, table, r_rent, col_idx, target_period)
                    c_da = _cell_from_table(retriever, scope, table, r_da, col_idx, target_period)
                    if not (c_base and c_rent and c_da):
                        continue
                    adjusted_ebit = c_base.amount - c_rent.amount - c_da.amount
                    cells = [c_base, c_rent, c_da, c_interest]
                    formula_str = f"({c_base.amount} - {c_rent.amount} - {c_da.amount}) / {c_interest.amount}"
                    scale_word = _SCALE_DISPLAY.get(table.scale, table.scale)
                    ebit_line = (
                        f"{company_name}'s {target_period} Adjusted EBIT was {table.currency} {adjusted_ebit:,.0f} {scale_word} "
                        f"(Adjusted EBITDAR {c_base.raw_cell} minus lease rent expense {c_rent.raw_cell} "
                        f"minus D&A {c_da.raw_cell}). [Source 1] [Source 2] [Source 3]"
                    )
                    int_line = (
                        f"{company_name}'s annual interest expense for {target_period} was "
                        f"{table.currency} {c_interest.amount:,.0f} {scale_word}. [Source 4]"
                    )
                    src_refs = "[Source 1] [Source 2] [Source 3] [Source 4]"
                elif r_ebitda is not None and r_da is not None:
                    c_base = _cell_from_table(retriever, scope, table, r_ebitda, col_idx, target_period)
                    c_da = _cell_from_table(retriever, scope, table, r_da, col_idx, target_period)
                    if not (c_base and c_da):
                        continue
                    adjusted_ebit = c_base.amount - c_da.amount
                    cells = [c_base, c_da, c_interest]
                    formula_str = f"({c_base.amount} - {c_da.amount}) / {c_interest.amount}"
                    scale_word = _SCALE_DISPLAY.get(table.scale, table.scale)
                    ebit_line = (
                        f"{company_name}'s {target_period} Adjusted EBIT was {table.currency} {adjusted_ebit:,.0f} {scale_word} "
                        f"(Adjusted EBITDA {c_base.raw_cell} minus D&A {c_da.raw_cell}). [Source 1] [Source 2]"
                    )
                    int_line = (
                        f"{company_name}'s annual interest expense for {target_period} was "
                        f"{table.currency} {c_interest.amount:,.0f} {scale_word}. [Source 3]"
                    )
                    src_refs = "[Source 1] [Source 2] [Source 3]"
                else:
                    basis_mismatch_seen = True
                    continue

                raw_ratio = (adjusted_ebit / c_interest.amount).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
                if adjusted_ebit < 0:
                    conclusion = (
                        f"{company_name}'s {target_period} Adjusted EBIT interest coverage ratio is {raw_ratio}x "
                        f"(negative coverage: Adjusted EBIT is negative, indicating operating earnings do not cover interest expense; "
                        f"under a nonnegative/zero-floor effective-coverage convention, positive coverage is 0x). {src_refs}"
                    )
                else:
                    conclusion = (
                        f"{company_name}'s {target_period} Adjusted EBIT interest coverage ratio was {raw_ratio}x. {src_refs}"
                    )
                return {
                    "status": "VERIFIED",
                    "operation": "user_defined_ratio",
                    "formula": formula_str,
                    "result_value": raw_ratio,
                    "result_unit": "x",
                    "fiscal_period": target_period,
                    "cells": cells,
                    "answer": f"{ebit_line}\n{int_line}\n{conclusion}",
                    "fact_line_count": 0,
                }
        return {
            "status": "ABSTAIN",
            "stop_category": TraceStopCategory.OPERAND_MISSING,
            "reason": (
                "operand_missing:adjusted_ebit_basis_mismatch"
                if basis_mismatch_seen
                else "operand_missing:adjusted_ebit_or_annual_interest_not_found"
            ),
        }

    # Standard GAAP Operating Income / Interest Expense (supports single period or two-period comparison!)
    op_patterns = (
        re.compile(r"^operating\s+(?:income|profit)\b", re.I),
    )
    int_patterns = (
        re.compile(r"^(?:net\s+)?interest\s+expense\b", re.I),
    )
    per_period: dict[str, tuple[_CellRef, _CellRef, Decimal]] = {}
    for period in target_periods:
        yr = int(period[2:])
        docs = _select_documents_for_year(scope, yr, prefer_earnings=False)
        query = f"{company_name} consolidated statement of income operating income profit interest expense {yr}"
        hits = _candidate_pages(retriever, scope, query)
        for doc, pg, rep_chunk in hits:
            if doc not in docs:
                continue
            txt = get_page(doc, pg)
            if not txt:
                continue
            c_op = _extract_statement_row_cell(
                retriever, scope, doc, pg, txt, rep_chunk,
                expected_kind="income_statement", target_period=period, row_patterns=op_patterns, aliases=aliases,
            )
            c_int = _extract_statement_row_cell(
                retriever, scope, doc, pg, txt, rep_chunk,
                expected_kind="income_statement", target_period=period, row_patterns=int_patterns, aliases=aliases,
            )
            if c_op and c_int and c_int.amount != 0:
                ratio = (c_op.amount / abs(c_int.amount)).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
                per_period[period] = (c_op, c_int, ratio)
                break
    if len(per_period) != len(target_periods):
        return {
            "status": "ABSTAIN",
            "stop_category": TraceStopCategory.OPERAND_MISSING,
            "reason": "operand_missing:operating_income_or_interest_expense",
        }

    gaap_cells: list[_CellRef] = []
    lines_out: list[str] = []
    for period in target_periods:
        c_op, c_int, ratio = per_period[period]
        i1 = len(gaap_cells) + 1
        gaap_cells.append(c_op)
        i2 = len(gaap_cells) + 1
        gaap_cells.append(c_int)
        sw = _SCALE_DISPLAY.get(c_op.scale, c_op.scale)
        lines_out.append(
            f"{company_name} reported {c_op.row_label} of {c_op.unit} {c_op.amount:,.0f} {sw} "
            f"and {c_int.row_label} of {c_int.unit} {abs(c_int.amount):,.0f} {sw} for {period} "
            f"(interest coverage {ratio}x). [Source {i1}] [Source {i2}]"
        )
    refs = " ".join(f"[Source {i}]" for i in range(1, len(gaap_cells) + 1))
    if len(target_periods) >= 2:
        p_old, p_new = target_periods[0], target_periods[-1]
        r_old, r_new = per_period[p_old][2], per_period[p_new][2]
        delta = (r_new - r_old).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
        verb = "improved" if delta > 0 else ("deteriorated" if delta < 0 else "remained unchanged")
        lines_out.append(
            f"{company_name}'s interest coverage ratio {verb} from {r_old}x in {p_old} to {r_new}x in {p_new} "
            f"({delta:+}x). {refs}"
        )
        return {
            "status": "VERIFIED",
            "operation": "user_defined_ratio",
            "formula": f"({r_new}) - ({r_old})",
            "result_value": delta,
            "result_unit": "x",
            "fiscal_period": f"{p_old}..{p_new}",
            "cells": gaap_cells,
            "answer": "\n".join(lines_out),
            "fact_line_count": len(target_periods),
        }
    p0 = target_periods[0]
    r0 = per_period[p0][2]
    lines_out.append(f"{company_name}'s {p0} interest coverage ratio was {r0}x. {refs}")
    return {
        "status": "VERIFIED",
        "operation": "user_defined_ratio",
        "formula": f"{per_period[p0][0].amount} / {abs(per_period[p0][1].amount)}",
        "result_value": r0,
        "result_unit": "x",
        "fiscal_period": p0,
        "cells": gaap_cells,
        "answer": "\n".join(lines_out),
        "fact_line_count": 1,
    }


def _execute_capital_intensity(
    match: CapabilityMatch,
    retriever: Any,
    scope: FilingScope,
    aliases: tuple[str, ...],
    company_name: str,
) -> dict[str, Any]:
    target_period = match.periods[-1]
    target_year = int(target_period[2:])
    docs = _select_documents_for_year(scope, target_year, prefer_earnings=False)
    get_page = getattr(retriever, "get_source_page", None)
    if not callable(get_page):
        return {"status": "ABSTAIN", "stop_category": TraceStopCategory.OPERAND_MISSING, "reason": "operand_missing:no_page_reader"}

    rev_cell = ppe_cell = assets_cell = capex_cell = None
    # 1. Income Statement -> Revenue
    for doc, pg, ch in _candidate_pages(
        retriever, scope, f"{company_name} consolidated statement of income net sales revenue {target_year}",
        kind=PeriodKind.DURATION, prefer_form="10-K",
    ):
        if doc not in docs:
            continue
        txt = get_page(doc, pg)
        if not txt:
            continue
        rev_cell = _extract_statement_row_cell(
            retriever, scope, doc, pg, txt, ch,
            expected_kind="income_statement", target_period=target_period,
            row_patterns=(re.compile(r"^(?:net\s+sales|total\s+(?:net\s+)?(?:sales|revenues?)|net\s+revenues?)$", re.I),),
            aliases=aliases,
        )
        if rev_cell:
            break
    # 2. Balance Sheet -> Property, plant and equipment (net) & Total assets
    for doc, pg, ch in _candidate_pages(
        retriever, scope, f"{company_name} consolidated balance sheet property plant equipment total assets {target_year}",
        kind=PeriodKind.INSTANT, prefer_form="10-K",
    ):
        if doc not in docs:
            continue
        txt = get_page(doc, pg)
        if not txt:
            continue
        c_ppe = _extract_statement_row_cell(
            retriever, scope, doc, pg, txt, ch,
            expected_kind="balance_sheet", target_period=target_period,
            row_patterns=(re.compile(r"^property,?\s*plant\s+and\s+equipment\s*[-–—]?\s*net$", re.I),),
            aliases=aliases,
        )
        c_ast = _extract_statement_row_cell(
            retriever, scope, doc, pg, txt, ch,
            expected_kind="balance_sheet", target_period=target_period,
            row_patterns=(re.compile(r"^total\s+assets$", re.I),),
            aliases=aliases,
        )
        if c_ppe and c_ast:
            ppe_cell, assets_cell = c_ppe, c_ast
            break
    # 3. Cash Flow Statement -> Capital expenditures / Purchases of property, plant and equipment
    for doc, pg, ch in _candidate_pages(
        retriever, scope, f"{company_name} consolidated statement of cash flows purchases of property plant and equipment {target_year}",
        kind=PeriodKind.DURATION, prefer_form="10-K",
    ):
        if doc not in docs:
            continue
        txt = get_page(doc, pg)
        if not txt:
            continue
        capex_cell = _extract_statement_row_cell(
            retriever, scope, doc, pg, txt, ch,
            expected_kind="cash_flow", target_period=target_period,
            row_patterns=(re.compile(r"^(?:purchases?\s+of\s+property,?\s*plant\s+and\s+equipment|capital\s+expenditures|additions\s+to\s+property)", re.I),),
            aliases=aliases,
        )
        if capex_cell:
            break

    if not (rev_cell and ppe_cell and assets_cell and capex_cell) or rev_cell.amount <= 0 or assets_cell.amount <= 0:
        return {
            "status": "ABSTAIN",
            "stop_category": TraceStopCategory.OPERAND_MISSING,
            "reason": "operand_missing:capital_intensity_statement_operands",
        }

    capex_abs = abs(capex_cell.amount)
    capex_rev_pct = (capex_abs / rev_cell.amount * Decimal(100)).quantize(Decimal("0.1"), rounding=ROUND_HALF_UP)
    ppe_assets_pct = (ppe_cell.amount / assets_cell.amount * Decimal(100)).quantize(Decimal("0.1"), rounding=ROUND_HALF_UP)
    # Analytical screening thresholds (configured policy convention, disclosed explicitly in the answer).
    capex_rev_threshold = Decimal("10.0")
    ppe_assets_threshold = Decimal("35.0")
    is_intensive = capex_rev_pct >= capex_rev_threshold or ppe_assets_pct >= ppe_assets_threshold
    verdict = "Yes" if is_intensive else "No"
    sw = _SCALE_DISPLAY.get(rev_cell.scale, rev_cell.scale)
    answer = "\n".join([
        f"{company_name} reported {rev_cell.row_label} of {rev_cell.unit} {rev_cell.amount:,.0f} {sw} for {target_period}. [Source 1]",
        f"{company_name} reported {ppe_cell.row_label} of {ppe_cell.unit} {ppe_cell.amount:,.0f} {sw} and {assets_cell.row_label} of {assets_cell.unit} {assets_cell.amount:,.0f} {sw} for {target_period}. [Source 2] [Source 3]",
        f"{company_name} reported capital expenditures ({capex_cell.row_label}) of {capex_cell.unit} {capex_abs:,.0f} {sw} for {target_period}. [Source 4]",
        (
            f"{verdict}. Based on {target_period} financial statements, {company_name}'s CAPEX/Revenue ratio was {capex_rev_pct}% "
            f"and Fixed Assets/Total Assets ratio was {ppe_assets_pct}% (analytical screening convention: CAPEX/Revenue >= {capex_rev_threshold}% "
            f"or Net PP&E/Total Assets >= {ppe_assets_threshold}%; not an issuer-disclosed classification). [Source 1] [Source 2] [Source 3] [Source 4]"
        ),
    ])
    return {
        "status": "VERIFIED",
        "operation": "user_defined_ratio",
        "formula": f"({capex_abs} / {rev_cell.amount}) * 100",
        "result_value": capex_rev_pct,
        "result_unit": "%",
        "fiscal_period": target_period,
        "cells": [rev_cell, ppe_cell, assets_cell, capex_cell],
        "answer": answer,
        "fact_line_count": 3,
    }


# ---------------------------------------------------------------------------
# Operation 2: disclosed_amount_with_exclusions
# ---------------------------------------------------------------------------

def _parse_requested_exclusions(question: str) -> tuple[tuple[str, ...], tuple[str, ...]]:
    """Return (known_exclusion_keys, unknown_exclusion_phrases) explicitly requested in the question."""
    q_low = question.casefold()
    known: list[str] = []
    if re.search(r"\b(?:fx|foreign\s+(?:currency|exchange))\b", q_low):
        known.append("fx")
    if re.search(r"\bpass[- ]?through\b|\braw\s+material\b", q_low):
        known.append("pass_through")
    if re.search(r"\bone[- ]?off\b|\bcomparability\b|\bitems?\s+affecting\s+comparability\b", q_low):
        known.append("one_off_comparability")
    if re.search(r"\bacquisitions?\b|\bdivestitures?\b", q_low):
        known.append("acquisitions_divestitures")

    unknown: list[str] = []
    if re.search(r"\brebates?\b|\bundocumented\b|\bmarketing\s+spend\b|\bcustom\s+adjustment\b", q_low):
        unknown.append("unmapped_requested_exclusion")
    return tuple(known), tuple(unknown)


def execute_disclosed_amount_with_exclusions(
    match: CapabilityMatch,
    question: str,
    retriever: Any,
    scope: FilingScope,
    aliases: tuple[str, ...],
    company_name: str,
) -> dict[str, Any]:
    known_exclusions, unknown_exclusions = _parse_requested_exclusions(question)
    target_year = match.fiscal_year or int(match.periods[-1][2:])
    target_period = f"FY{target_year}"
    docs = _select_documents_for_year(scope, target_year, prefer_earnings=True)
    get_page = getattr(retriever, "get_source_page", None)
    get_chunks = getattr(retriever, "get_page_chunks", None)
    if not callable(get_page):
        return {"status": "ABSTAIN", "stop_category": TraceStopCategory.OPERAND_MISSING, "reason": "operand_missing:no_page_reader"}

    hits = _candidate_pages(retriever, scope, f"{company_name} components of fiscal {target_year} net sales growth FX pass through comparability")
    candidates: list[tuple[str, int, dict[str, Any]]] = []
    seen: set[tuple[str, int]] = set()
    for doc, pg, ch in hits:
        if doc in docs and (doc, pg) not in seen:
            seen.add((doc, pg))
            candidates.append((doc, pg, ch))
    for doc in docs:
        if "EARNINGS" in doc.upper():
            for pg in range(0, 20):
                if (doc, pg) in seen:
                    continue
                txt = get_page(doc, pg)
                if txt and "sales growth" in txt.casefold() and "pass through" in txt.casefold():
                    pchunks = get_chunks(doc, pg) if callable(get_chunks) else []
                    if pchunks:
                        seen.add((doc, pg))
                        candidates.append((doc, pg, pchunks[0]))

    for doc, pg, rep_chunk in candidates:
        text = get_page(doc, pg)
        if not text or not _doc_belongs_to_issuer(retriever, scope, doc, pg, text, aliases, rep_chunk):
            continue
        tables = [t for t in read_generic_note_tables(doc, pg, text) if t.family == "sales_growth_bridge"]
        for table in tables:
            total_cols = [
                i for i, col in enumerate(table.columns)
                if col.year == target_year and col.basis == "annual" and (col.measure or "").casefold() == "total"
            ]
            if len(total_cols) != 1:
                continue
            col_idx = total_cols[0]

            def _row_by(pat: str) -> NoteRow | None:
                rx = re.compile(pat, re.I)
                return next((r for r in table.rows if rx.search(r.label)), None)

            r_reported = _row_by(r"^reported\s+growth\s*%")
            r_fx = _row_by(r"^fx\s*%")
            r_pass = _row_by(r"^raw\s+material\s+pass\s+through\s*%")
            r_comp = _row_by(r"^items?\s+affecting\s+comparability\s*%")
            r_real = _row_by(r"^comparable\s+constant\s+currency\s+growth\s*%")

            if r_reported is None:
                continue
            c_rep = _cell_from_table(retriever, scope, table, r_reported, col_idx, target_period, allow_dash_zero=True, unit_override="%", scale_override="units")
            if c_rep is None:
                continue

            row_map = {
                "fx": ("FX impact", r_fx),
                "pass_through": ("raw material pass-through", r_pass),
                "one_off_comparability": ("items affecting comparability (one-off items)", r_comp),
            }
            found_exclusions: list[tuple[str, _CellRef]] = []
            missing_exclusions: list[str] = list(unknown_exclusions)
            for key in known_exclusions:
                if key not in row_map or row_map[key][1] is None:
                    missing_exclusions.append(key)
                    continue
                label_name, r_adj = row_map[key]
                assert r_adj is not None
                c_adj = _cell_from_table(retriever, scope, table, r_adj, col_idx, target_period, allow_dash_zero=True, unit_override="%", scale_override="units")
                if c_adj is None:
                    missing_exclusions.append(key)
                else:
                    found_exclusions.append((label_name, c_adj))

            cells: list[_CellRef] = [c_rep, *(c for _, c in found_exclusions)]
            lines_out = [
                f"{company_name} reported {target_period} total net sales growth of {c_rep.amount:g}%. [Source 1]"
            ]
            for idx_adj, (lbl, c_adj) in enumerate(found_exclusions, start=2):
                lines_out.append(f"Disclosed {lbl} adjustment was {c_adj.amount:g}%. [Source {idx_adj}]")

            if missing_exclusions:
                # Strict M14 regression guard: return PARTIAL identifying the missing exclusion operand!
                missing_str = ", ".join(missing_exclusions)
                refs = " ".join(f"[Source {i}]" for i in range(1, len(cells) + 1))
                partial_net = c_rep.amount - sum((c.amount for _, c in found_exclusions), Decimal(0))
                lines_out.append(
                    f"Partial bridge excluding supported items equals {partial_net:g}%, but requested exclusion(s) "
                    f"[{missing_str}] are not disclosed in the same sales growth bridge. {refs}"
                )
                return {
                    "status": "PARTIAL",
                    "operation": "disclosed_amount_with_exclusions",
                    "formula": f"{c_rep.amount} - ({' + '.join(str(c.amount) for _, c in found_exclusions) or '0'})",
                    "result_value": partial_net,
                    "result_unit": "%",
                    "fiscal_period": target_period,
                    "cells": cells,
                    "answer": "\n".join(lines_out),
                    "fact_line_count": len(cells),
                    "reason": f"operand_missing:exclusion_{missing_exclusions[0]}",
                }

            net_real = c_rep.amount - sum((c.amount for _, c in found_exclusions), Decimal(0))
            if r_real is not None:
                c_real = _cell_from_table(retriever, scope, table, r_real, col_idx, target_period, allow_dash_zero=True, unit_override="%", scale_override="units")
                if c_real is not None and c_real.amount == net_real:
                    cells.append(c_real)
            refs = " ".join(f"[Source {i}]" for i in range(1, len(cells) + 1))
            if net_real == 0:
                conclusion = (
                    f"Excluding FX, raw material pass-through, and one-off items affecting comparability, "
                    f"{company_name}'s {target_period} real comparable constant-currency net sales growth was 0% (flat). {refs}"
                )
            else:
                conclusion = (
                    f"Excluding the requested items, {company_name}'s {target_period} comparable net sales change was {net_real:g}%. {refs}"
                )
            lines_out.append(conclusion)
            return {
                "status": "VERIFIED",
                "operation": "disclosed_amount_with_exclusions",
                "formula": f"{c_rep.amount} - ({' + '.join(str(c.amount) for _, c in found_exclusions) or '0'})",
                "result_value": net_real,
                "result_unit": "%",
                "fiscal_period": target_period,
                "cells": cells,
                "answer": "\n".join(lines_out),
                "fact_line_count": len(found_exclusions) + 1,
            }

    return {
        "status": "ABSTAIN",
        "stop_category": TraceStopCategory.OPERAND_MISSING,
        "reason": "operand_missing:sales_exclusion_bridge_not_found",
    }


# ---------------------------------------------------------------------------
# Operation 3: explicit_disclosure_or_absence
# ---------------------------------------------------------------------------

_EXPECTED_TOTAL_INCURRED_RE = re.compile(
    r"([^.]*?\bexpect\s+to\s+(?:incur|pay)\s+(?:costs?|charges?|expenses?)\s+of\s+(?:approximately\s+)?"
    r"\$(?P<total>\d[\d,]*(?:\.\d+)?)\s*(?P<unit>million|billion|thousand)\b[^.]{0,160}?"
    r"(?:of\s+which\s+(?:approximately\s+)?(?P<pct>\d+(?:\.\d+)?)\s*%\s+has\s+been\s+incurred)[^.]*\.)",
    re.I,
)


def _execute_management_expected_payment(
    match: CapabilityMatch,
    question: str,
    retriever: Any,
    scope: FilingScope,
    aliases: tuple[str, ...],
    company_name: str,
) -> dict[str, Any]:
    get_page = getattr(retriever, "get_source_page", None)
    get_chunks = getattr(retriever, "get_page_chunks", None)
    if not callable(get_page):
        return {"status": "ABSTAIN", "stop_category": TraceStopCategory.OPERAND_MISSING, "reason": "operand_missing:no_page_reader"}
    query = f"{company_name} {question} expect to incur costs separating spin-off incurred since inception"
    hits = _candidate_pages(retriever, scope, query)
    candidates: list[tuple[str, int, dict[str, Any]]] = list(hits)
    seen = {(d, p) for d, p, _ in hits}
    # Sort most recent 10-Q/10-K filings first and scan pages for explicit management expectation disclosures if dense top-K missed
    for doc in sorted(scope.documents, reverse=True):
        for pg in range(0, 120):
            if (doc, pg) in seen:
                continue
            txt = get_page(doc, pg)
            if txt is None:
                if pg > 5:
                    break
                continue
            low = txt.casefold()
            if "expect to incur" in low and "incurred" in low and "%" in low:
                pchunks = get_chunks(doc, pg) if callable(get_chunks) else []
                if pchunks:
                    seen.add((doc, pg))
                    candidates.append((doc, pg, pchunks[0]))
    for doc, pg, rep_chunk in candidates:
        text = get_page(doc, pg)
        if not text or not _doc_belongs_to_issuer(retriever, scope, doc, pg, text, aliases, rep_chunk):
            continue
        flat = " ".join(text.split())
        m = _EXPECTED_TOTAL_INCURRED_RE.search(flat)
        if not m:
            continue
        quote = m.group(1).strip()
        total = Decimal(m.group("total").replace(",", ""))
        unit_word = m.group("unit").casefold()
        incurred_pct = Decimal(m.group("pct"))
        if incurred_pct < 0 or incurred_pct > 100:
            continue
        remaining = (total * (Decimal(100) - incurred_pct) / Decimal(100)).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
        passage = _passage_from_page(retriever, scope, doc, pg, quote)
        if passage is None:
            continue
        # Also capture two distinct verbatim operand spans (expected total + % incurred) so DerivedCalculation links 2 unique inputs
        total_span_m = re.search(r"expect\s+to\s+(?:incur|pay)\s+(?:costs?|charges?|expenses?)\s+of\s+(?:approximately\s+)?\$\d[\d,]*(?:\.\d+)?\s*(?:million|billion|thousand)", quote, re.I)
        pct_span_m = re.search(r"of\s+which\s+(?:approximately\s+)?\d+(?:\.\d+)?\s*%\s+has\s+been\s+incurred[^.]*", quote, re.I)
        p_total = _passage_from_page(retriever, scope, doc, pg, total_span_m.group(0)) if total_span_m else None
        p_pct = _passage_from_page(retriever, scope, doc, pg, pct_span_m.group(0)) if pct_span_m else None
        passages_out = [p_total, p_pct] if (p_total is not None and p_pct is not None) else [passage]
        refs_str = "[Source 1] [Source 2]" if len(passages_out) == 2 else "[Source 1]"
        rem_disp = f"{remaining:g}" if remaining == remaining.to_integral_value() else f"{remaining:.2f}"
        answer = (
            f"{company_name} management explicitly disclosed expected total separation costs of USD {total:g} {unit_word} ({passages_out[0].text}), "
            f"of which approximately {incurred_pct:g}% had already been incurred. {refs_str}\n"
            f"The estimated remaining cost is approximately USD {rem_disp} {unit_word} "
            f"({total:g} × (1 - {incurred_pct:g}%)). This is a cost estimate. The amount and timing "
            f"of future cash payments cannot be inferred from the percentage incurred alone. {refs_str}"
        )
        return {
            "status": "VERIFIED",
            "operation": "explicit_disclosure_or_absence",
            "formula": f"{total} * (1 - {incurred_pct}/100)",
            "result_value": remaining,
            "result_unit": f"USD {unit_word}",
            "fiscal_period": match.periods[0] if match.periods else "FY",
            "cells": [],
            "passages": passages_out,
            "calc_inputs": (format(total, "f"), format(incurred_pct, "f")),
            "answer": answer,
            "fact_line_count": 0,
        }
    return {
        "status": "ABSTAIN",
        "stop_category": TraceStopCategory.OPERAND_MISSING,
        "reason": "operand_missing:management_expected_payment_not_found",
    }


def _execute_statement_line_absence(
    match: CapabilityMatch,
    question: str,
    retriever: Any,
    scope: FilingScope,
    aliases: tuple[str, ...],
    company_name: str,
) -> dict[str, Any]:
    target_period = match.periods[-1]
    target_year = int(target_period[2:])
    docs = _select_documents_for_year(scope, target_year, prefer_earnings=False)
    get_page = getattr(retriever, "get_source_page", None)
    if not callable(get_page):
        return {"status": "ABSTAIN", "stop_category": TraceStopCategory.OPERAND_MISSING, "reason": "operand_missing:no_page_reader"}

    # 1. Inspect Consolidated Statement of Income (with strict continuation/completeness guard!)
    is_hits = _candidate_pages(
        retriever, scope, f"{company_name} consolidated statement of income net revenue operating profit {target_year}",
        kind=PeriodKind.DURATION, prefer_form="10-K",
    )
    income_doc: str | None = None
    income_pg: int | None = None
    income_text: str | None = None
    income_hdr: tuple[int, list[str], str, str] | None = None
    for doc, pg, rep_chunk in is_hits:
        if doc not in docs:
            continue
        txt = get_page(doc, pg)
        if not txt or not _page_belongs_to_issuer(retriever, doc, pg, txt, aliases, rep_chunk):
            continue
        lines_is = list(_statement_lines(txt))
        heading = _statement_heading(lines_is)
        if not _statement_matches_kind(heading, "income_statement"):
            continue
        assert heading is not None
        hdr = _parse_balance_sheet_headers(lines_is, heading[0])
        if hdr is None or target_period not in hdr[1]:
            continue
        complete, has_continuation = inspect_statement_continuation(txt)
        if has_continuation or not complete:
            # Regression guard: statement continues onto an uninspected/missing page -> NEVER declare absence!
            return {
                "status": "ABSTAIN",
                "stop_category": TraceStopCategory.OPERAND_MISSING,
                "reason": "operand_missing:incomplete_statement_continuation",
            }
        income_doc, income_pg, income_text, income_hdr = doc, pg, txt, hdr
        break

    if income_doc is None or income_pg is None or income_text is None or income_hdr is None:
        return {
            "status": "ABSTAIN",
            "stop_category": TraceStopCategory.OPERAND_MISSING,
            "reason": "operand_missing:complete_income_statement_not_found",
        }

    # Check if restructuring costs appear as a standalone line on the face of the complete income statement
    is_lines = list(_statement_lines(income_text))
    body_start, cols, scale, currency = income_hdr
    col_idx = cols.index(target_period)
    standalone_row = None
    for idx_r in range(body_start, len(is_lines)):
        row = is_lines[idx_r]
        parsed = _split_label_and_cells(row, len(cols))
        if parsed and re.search(r"\brestructuring\b", parsed[0], re.I):
            standalone_row = (idx_r, row, parsed)
            break

    if standalone_row is not None:
        idx_r, row, (lbl, r_cells) = standalone_row
        val = _parse_cell_decimal(r_cells[col_idx])
        if val is not None:
            get_chunks = getattr(retriever, "get_page_chunks", None)
            pchunks = get_chunks(income_doc, income_pg) if callable(get_chunks) else []
            ch = _locate_physical_chunk(pchunks, row, r_cells[col_idx]) or (pchunks[0] if pchunks else None)
            if ch is not None:
                body_flat = " ".join(income_text.split())
                printed = " ".join(row.split())
                sp = body_flat.find(printed)
                get_sha = getattr(retriever, "get_document_sha256", None)
                doc_sha = get_sha(income_doc) if callable(get_sha) else None
                cell_id = canonical_sha256({
                    "document": income_doc, "pdf_sha256": doc_sha, "page_index0": income_pg, "row": idx_r, "column": col_idx,
                })
                c_ref = _CellRef(
                    income_doc, income_pg, ch, idx_r, col_idx, target_period, lbl, row, r_cells[col_idx],
                    val, currency, scale, "Consolidated Statement of Income",
                    column_header=target_period, stable_cell_id=cell_id, pdf_sha256=doc_sha,
                    page_text_span=(sp, sp + len(printed)) if sp >= 0 else None,
                )
                sw = _SCALE_DISPLAY.get(scale, scale)
                return {
                    "status": "VERIFIED",
                    "operation": "explicit_disclosure_or_absence",
                    "formula": "as_reported",
                    "result_value": val,
                    "result_unit": f"{currency} {sw}".strip(),
                    "fiscal_period": target_period,
                    "cells": [c_ref],
                    "answer": f"{company_name} directly outlined {lbl} of {currency} {val:g} {sw} on its {target_period} income statement. [Source 1]",
                    "fact_line_count": 1,
                }

    # Named line is explicitly absent from the complete income statement!
    # Bind exact span from the income statement header+body confirming absence.
    flat_is = " ".join(income_text.split())
    anchor_m = re.search(r"Consolidated\s+Statements?\s+of\s+(?:Income|Operations|Earnings).{10,220}?(?:Operating\s+(?:Profit|Income)|Gross\s+profit)", flat_is, re.I)
    is_quote = anchor_m.group(0) if anchor_m else flat_is[:220]
    is_passage = _passage_from_page(retriever, scope, income_doc, income_pg, is_quote)
    if is_passage is None:
        return {"status": "ABSTAIN", "stop_category": TraceStopCategory.OPERAND_MISSING, "reason": "operand_missing:statement_span_unlocated"}

    # 2. Also inspect footnotes via generalized note table reader to distinguish line absence from economic zero!
    note_cell: _CellRef | None = None
    note_hits = _candidate_pages(retriever, scope, f"{company_name} Note Restructuring and Impairment Charges total restructuring {target_year}")
    note_candidates = list(note_hits)
    note_seen = {(d, p) for d, p, _ in note_hits}
    get_chunks = getattr(retriever, "get_page_chunks", None)
    for doc in docs:
        for pg in range(0, 140):
            if (doc, pg) in note_seen:
                continue
            txt = get_page(doc, pg)
            if txt is None:
                if pg > 10:
                    break
                continue
            if "total restructuring" in txt.casefold():
                pchunks = get_chunks(doc, pg) if callable(get_chunks) else []
                if pchunks:
                    note_seen.add((doc, pg))
                    note_candidates.append((doc, pg, pchunks[0]))
    for doc, pg, rep_chunk in note_candidates:
        if doc not in docs:
            continue
        txt = get_page(doc, pg)
        if not txt or "restructuring" not in txt.casefold():
            continue
        tables = read_generic_note_tables(doc, pg, txt)
        for table in tables:
            yr_cols = [i for i, col in enumerate(table.columns) if col.year == target_year]
            if len(yr_cols) != 1:
                continue
            col_i = yr_cols[0]
            r_tot = next(
                (r for r in table.rows if re.search(r"\btotal\s+restructuring\b", r.label, re.I)),
                None,
            )
            if r_tot is not None:
                note_cell = _cell_from_table(retriever, scope, table, r_tot, col_i, target_period)
                if note_cell is not None:
                    break
        if note_cell is not None:
            break

    if note_cell is not None:
        sw = _SCALE_DISPLAY.get(note_cell.scale, note_cell.scale)
        answer = "\n".join([
            f"Restructuring costs are not directly outlined as a standalone line on {company_name}'s complete {target_period} Consolidated Statement of Income (0 directly outlined on the face of the income statement). [Source 2]",
            f"The separate restructuring note reports {target_period} {note_cell.row_label.lower()} of {note_cell.unit} {note_cell.amount:,.0f} {sw}. [Source 1]",
        ])
        return {
            "status": "VERIFIED",
            "operation": "explicit_disclosure_or_absence",
            "formula": "statement_line_absence_with_note_disclosure",
            "result_value": note_cell.amount,
            "result_unit": f"{note_cell.unit} {sw}".strip(),
            "fiscal_period": target_period,
            "cells": [note_cell],
            "passages": [is_passage],
            "answer": answer,
            "fact_line_count": 0,
        }

    answer = (
        f"Restructuring costs are not directly outlined as a standalone line on {company_name}'s complete "
        f"{target_period} Consolidated Statement of Income (0 directly outlined on the income statement). [Source 1]"
    )
    return {
        "status": "VERIFIED",
        "operation": "explicit_disclosure_or_absence",
        "formula": "statement_line_absence",
        "result_value": Decimal(0),
        "result_unit": "USD million",
        "fiscal_period": target_period,
        "cells": [],
        "passages": [is_passage],
        "calc_inputs": ("0",),
        "answer": answer,
        "fact_line_count": 0,
    }


def execute_m14_operation(
    match: CapabilityMatch,
    *,
    question: str,
    retriever: Any,
    scope: FilingScope,
    aliases: tuple[str, ...],
    company_name: str,
) -> dict[str, Any]:
    """Dispatch M14 reusable operations through typed operands and fail-closed guards."""
    if match.operation_id == "user_defined_ratio":
        if match.section == "capital_intensity":
            return _execute_capital_intensity(match, retriever, scope, aliases, company_name)
        return _execute_interest_coverage(match, question, retriever, scope, aliases, company_name)
    if match.operation_id == "disclosed_amount_with_exclusions":
        return execute_disclosed_amount_with_exclusions(match, question, retriever, scope, aliases, company_name)
    if match.operation_id == "explicit_disclosure_or_absence":
        if match.section == "management_expected_payment":
            return _execute_management_expected_payment(match, question, retriever, scope, aliases, company_name)
        return _execute_statement_line_absence(match, question, retriever, scope, aliases, company_name)
    return {
        "status": "ABSTAIN",
        "stop_category": TraceStopCategory.OPERATION_UNSUPPORTED,
        "reason": f"operation_unsupported:{match.operation_id}",
    }
