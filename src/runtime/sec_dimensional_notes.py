"""Deterministic dimension and reconciliation operations over scoped filing cells."""

from __future__ import annotations

import re
from dataclasses import replace
from decimal import Decimal, ROUND_HALF_UP
from typing import Any

from src.decision.capability_registry import CapabilityMatch, TraceStopCategory
from src.ingestion.financial_note_tables import FinancialNoteTable
from src.ingestion.segment_note_tables import join_note_continuations
from src.research.filing_scope import FilingScope
from src.runtime.dimensional_facts import verify_nongaap_reconciliation
from src.runtime.sec_capability_ops import _CellRef, _NotePassage, _candidate_pages, _note_cell


_OTHER = re.compile(r"\bunallocated\b|^corporate\b|^management and other\b|^stock compensation\b|^unconsolidated affiliates\b", re.I)


def _region(cell: _CellRef) -> bool:
    return bool(cell.row_label and not _OTHER.search(cell.row_label))


def _numbered(count: int) -> str:
    return " ".join(f"[Source {i}]" for i in range(1, count + 1))


def _page_passage(retriever, scope, document, page, quote, body):
    start = body.find(quote)
    chunks = [ch for ch in retriever.get_page_chunks(document, page) if scope.contains(ch)]
    if start < 0 or not chunks:
        return None
    exact = next((ch for ch in chunks if quote in " ".join(ch["text"].split())), None)
    chunk = exact or {**chunks[0], "chunk_id": None}
    sha = getattr(retriever, "get_document_sha256", lambda _: None)(document)
    return _NotePassage(document, page, quote, (start, start + len(quote)), chunk, sha)


def _result(match, cells, value, text, *, unit="%", passages=(), formula=None):
    return {
        "status": "VERIFIED", "operation": match.operation_id, "formula": formula or match.formula_variant,
        "result_value": value, "result_unit": unit, "fiscal_period": match.periods[0], "cells": cells,
        "answer": text + " " + _numbered(len(cells) + len(passages)), "fact_line_count": 0, "passages": passages,
    }


def _column(table: FinancialNoteTable, year: int, basis: str, metric: str) -> int | None:
    indexes = [i for i, col in enumerate(table.columns) if (col.year, col.basis, col.measure) == (year, basis, metric)]
    return indexes[0] if len(indexes) == 1 else None


def _complete_regions(retriever, scope, table, col, period) -> tuple[list[_CellRef], _CellRef] | None:
    rows = table.rows
    if rows[-1].label and not re.fullmatch(r"(?:total(?:\s+.*)?|net revenues?|revenues?)", rows[-1].label, re.I):
        return None
    cells = [_note_cell(retriever, scope, table, row, col, period) for row in rows[:-1]]
    total = _note_cell(retriever, scope, table, rows[-1], col, period, "Reported total")
    members = [cell for cell in cells if cell is not None]
    if len(members) < 2 or len(members) != len(cells) or total is None or total.amount <= 0:
        return None
    # Independently rounded source cells can be off by half a printed place each.
    bound = sum((Decimal("0.5").scaleb(c.amount.as_tuple().exponent) for c in [*members, total]), Decimal(0))
    if abs(sum((c.amount for c in members), Decimal(0)) - total.amount) > bound:
        return None
    return members, total


def _segment_operation(match, retriever, scope, table, company: str = ""):
    year = match.fiscal_year
    basis = "quarter" if match.quarter else "annual"
    col = _column(table, year, basis, "value")
    if col is None:
        return None
    current = _complete_regions(retriever, scope, table, col, match.periods[0])
    if current is None:
        return None
    now, total = current
    regions = [cell for cell in now if _region(cell)]
    if len(regions) < 2:
        return None
    if match.operation_id == "segment_ebitdar_share":
        ranked = sorted(regions, key=lambda cell: cell.amount, reverse=True)
        if ranked[0].amount == ranked[1].amount or ranked[0].amount <= 0:
            return None
        winner = ranked[0]
        percentage = winner.amount / total.amount * Decimal(100)
        prefix = f"For {company} in {match.periods[0]}, " if company else ""
        text = (f"{prefix}{winner.row_label} contributed {percentage.quantize(Decimal('0.1'), rounding=ROUND_HALF_UP)}% "
                "of consolidated adjusted EBITDAR, the largest share among the disclosed regions.")
        return _result(match, [winner, total, *(cell for cell in now if cell != winner)], percentage, text)
    prev_col = _column(table, year - 1, basis, "value")
    if prev_col is None:
        return None
    prior_label = f"Q{match.quarter} FY{year - 1}" if match.quarter else f"FY{year - 1}"
    previous = _complete_regions(retriever, scope, table, prev_col, prior_label)
    if previous is None:
        return None
    earlier, prior_total = previous
    prior = {cell.row_label: cell for cell in earlier}
    if any(cell.row_label not in prior or prior[cell.row_label].amount <= 0 for cell in regions):
        return None
    changes = sorted(
        (((cell.amount - prior[cell.row_label].amount) / prior[cell.row_label].amount * Decimal(100), cell)
         for cell in regions), key=lambda item: item[0],
    )
    change, winner = changes[0]
    if change >= 0 or change == changes[1][0]:
        return None
    proof = [winner, prior[winner.row_label], total, prior_total,
             *(cell for cell in now if cell != winner),
             *(cell for cell in earlier if cell != prior[winner.row_label])]
    if table.family == "geographic_revenue":
        return _result(match, proof, change, winner.row_label)
    display = abs(change).quantize(Decimal("0.1"), rounding=ROUND_HALF_UP)
    passages = _annual_revenue_highlights(retriever, scope, table.document, year, changes)
    prefix = f"For {company} in FY{year}, " if company else ""
    return _result(match, proof, change, f"{prefix}{winner.row_label} had the largest year-over-year revenue decline, {display}%.",
                   passages=passages)


def _annual_revenue_highlights(retriever, scope, document, year, changes):
    """Link issuer highlights when their rounded annual comparisons agree with the table."""
    pending = {cell.row_label: change for change, cell in changes}
    result = []
    started = None
    for page in range(8):
        text = retriever.get_source_page(document, page) or ""
        if started is None:
            heading = re.search(rf"(?im)^\s*(?:full year|annual)\s+{year}\s+(?:financial |operating )?highlights\s*:", text)
            if heading is None:
                continue
            started = page
            segment_text = text[heading.end():]
        elif page <= started + 2:
            segment_text = text
        else:
            break
        body = " ".join(text.split())
        for member, change in tuple(pending.items()):
            snippet = re.search(
                rf"(?im)^\s*{re.escape(member)}\s*\n\s*[•●-]?\s*"
                r"Net revenues?\s+of\s+[^•●;]{10,230}?\b(increase|decrease)\s+of\s+(\d+(?:\.\d+)?)%",
                segment_text,
            )
            if not snippet:
                continue
            reported = Decimal(snippet[2]) * (-1 if snippet[1].casefold() == "decrease" else 1)
            if change.quantize(Decimal(1).scaleb(reported.as_tuple().exponent), rounding=ROUND_HALF_UP) != reported:
                continue
            passage = _page_passage(retriever, scope, document, page, " ".join(snippet[0].split()), body)
            if passage is not None:
                result.append(passage)
                del pending[member]
        if not pending:
            break
    return tuple(result)


def _organic_operation(match, retriever, scope, table, company: str = ""):
    if table.columns[0].year != match.fiscal_year or match.quarter is not None:
        return None
    groups = []
    for row in table.rows[:-1]:
        organic = _note_cell(retriever, scope, table, row, 0, match.periods[0])
        total = _note_cell(retriever, scope, table, row, 4, match.periods[0])
        adjustment_slots = row.cells[1:4]
        if organic is None or total is None or any(
            slot.value is None and slot.raw.replace("%", "").strip() not in {"—", "–", "-"} for slot in adjustment_slots
        ):
            return None
        acquisitions, divestitures, fx = (slot.value or Decimal(0) for slot in adjustment_slots)
        if abs(organic.amount + acquisitions + divestitures + fx - total.amount) > Decimal("0.2"):
            return None
        actual = [_note_cell(retriever, scope, table, row, i, match.periods[0])
                  for i, slot in enumerate(row.cells[1:4], 1) if slot.value is not None]
        if any(value is None for value in actual):
            return None
        groups.append((organic, total.amount - acquisitions - divestitures, [total, *actual]))
    if len(groups) < 2:
        return None
    groups.sort(key=lambda group: group[1])
    winner, change, _ = groups[0]
    if change >= 0 or change == groups[1][1]:
        return None
    proof = [cell for organic, _, actual in groups for cell in [organic, *actual]]
    trend = "declined" if winner.amount < 0 else "increased" if winner.amount > 0 else "was flat"
    amount = f" {abs(winner.amount)}%" if winner.amount else ""
    prefix = f"For {company} in FY{match.fiscal_year}, " if company else ""
    text = (f"{prefix}{winner.row_label}'s issuer-reported organic sales {trend}{amount}. It also had the weakest "
            f"change excluding acquisitions and divestitures, {change}% with currency effects included.")
    return _result(match, proof, change, text, formula="reported total sales change − acquisitions − divestitures")


def _note_definition(retriever, scope, document, page, measure) -> _NotePassage | None:
    pattern = (r"earnings before interest,? tax,? depreciation and amortization\s*\(EBITDA\)"
               if measure == "EBITDA" else r"earnings before interest and tax\s*\(EBIT\)")
    for pg in range(page, max(-1, page - 3), -1):
        body = " ".join((retriever.get_source_page(document, pg) or "").split())
        match = re.search(pattern, body, re.I)
        if match and (passage := _page_passage(retriever, scope, document, pg, match[0], body)):
            return passage
    return None


def _adjusted_measure(match, retriever, scope, table, company: str = ""):
    measure = match.direction_query
    col = _column(table, match.fiscal_year, "quarter" if match.quarter else "annual", measure)
    if col is None:
        return None
    base_idx = next((i for i, row in enumerate(table.rows)
                     if re.match(r"^EBITDA, EBIT, Net income", row.label, re.I)), None)
    if base_idx is None or base_idx >= len(table.rows) - 1:
        return None
    first = table.rows[0]
    if not re.match(r"^net income attributable\b", first.label, re.I):
        return None
    period = match.periods[0]
    adjusted = _note_cell(retriever, scope, table, table.rows[-1], col, period, f"Adjusted {measure}")
    gaap = _note_cell(retriever, scope, table, first, col, period)
    base = _note_cell(retriever, scope, table, table.rows[base_idx], col, period, f"{measure} before adjustments")
    definition = _note_definition(retriever, scope, table.document, first.page, measure)
    if adjusted is None or gaap is None or base is None or definition is None:
        return None

    def block(rows):
        items = []
        for row in rows:
            slot = row.cells[col]
            if slot.raw in {"—", "–", "-"} or (not slot.raw and re.match(r"^(tax effect|amortization of acquired)", row.label, re.I)):
                continue
            cell = _note_cell(retriever, scope, table, row, col, period)
            if cell is None:
                return None
            items.append(cell)
        return items

    before = block(table.rows[1:base_idx])
    adjustments = block(table.rows[base_idx + 1:-1])
    if not before or not adjustments:
        return None
    first_bridge = verify_nongaap_reconciliation(
        issuer_definition=definition.text, gaap_metric_id="net_income_attributable", gaap_value=gaap.amount,
        nongaap_metric_label=base.row_label, nongaap_value=base.amount,
        reconciliation_adjustments=[(c.row_label, c.amount) for c in before],
        tolerance=Decimal("0.5") * (len(before) + 2),
    )
    second_bridge = verify_nongaap_reconciliation(
        issuer_definition=definition.text, gaap_metric_id=f"reported_{measure.lower()}_before_adjustments",
        gaap_value=base.amount, nongaap_metric_label=adjusted.row_label, nongaap_value=adjusted.amount,
        reconciliation_adjustments=[(c.row_label, c.amount) for c in adjustments],
    )
    if not (first_bridge["verified"] and second_bridge["verified"]):
        return None
    unit = f"{table.currency} {table.scale.rstrip('s')}"
    subject = company or "The issuer"
    text = f"{subject} reported adjusted {measure} of {table.currency} {adjusted.amount:,} {table.scale.rstrip('s')} for {period}."
    return _result(match, [adjusted, gaap, *before, base, *adjustments], adjusted.amount, text,
                   unit=unit, passages=(definition,),
                   formula="check reported subtotal against GAAP net income and bridge; subtotal + signed adjustments")


def execute_dimensional_note(match: CapabilityMatch, retriever: Any, scope: FilingScope, company: str) -> dict[str, Any]:
    year = match.fiscal_year
    if match.quarter:
        suffix = rf"[_-]?Q{match.quarter}_(?:10-?Q|EARNINGS)"
    else:
        suffix = r"(?:_(?:10-?K)|[_-]?Q4_EARNINGS)"
    filing_id = re.compile(rf"(?:^|_)(?:FY)?{year}{suffix}(?=[_ .-]|$)", re.I)
    documents = tuple(doc for doc in scope.documents if filing_id.search(doc))
    if not documents:
        return {"status": "ABSTAIN", "stop_category": TraceStopCategory.ELIGIBLE_FILING_MISSING,
                "reason": "eligible_filing_missing:requested_note_period"}
    narrowed = replace(scope, documents=documents)
    descriptor = (match.section or "").replace("_", " ")
    hits = _candidate_pages(retriever, narrowed, f"{company} {descriptor} {match.periods[0]}")
    pages = list(dict.fromkeys(
        [(doc, page) for doc, page, _ in hits]
        + [(doc, page) for doc in documents for page in retriever.get_note_pages(doc)],
    ))
    tables = join_note_continuations([
        table for document, page in pages[:36] for table in retriever.get_note_tables(document, page)
        if table.family == match.section
    ])
    if match.section == "adjusted_measures":
        operation = _adjusted_measure
    elif match.section == "organic_sales":
        operation = _organic_operation
    else:
        operation = _segment_operation
    proposals = [result for table in tables if (result := operation(match, retriever, narrowed, table, company)) is not None]
    if len(proposals) == 1:
        return proposals[0]
    stop = TraceStopCategory.EVIDENCE_CONFLICTING if proposals else TraceStopCategory.OPERAND_MISSING
    return {"status": "ABSTAIN", "stop_category": stop, "reason": f"{stop.value}:comparable_dimensions_and_cells_required"}
