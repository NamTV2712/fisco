"""Deterministic, fail-closed execution of M2 capability-routed SEC statement operations."""

from __future__ import annotations

import re
from dataclasses import dataclass, replace
from decimal import Decimal, DecimalException, ROUND_HALF_UP, localcontext
from typing import Any, Literal, Mapping, Sequence

from src.decision.capability_registry import (
    CAPABILITY_REGISTRY,
    DIMENSIONAL_NOTE_OPERATIONS,
    FINANCIAL_NOTE_OPERATIONS,
    M14_CAPABILITY_OPERATIONS,
    CapabilityMatch,
    TraceStopCategory,
)
from src.decision.filing_tables import filing_identity_matches
from src.decision.models import CoverageStatus, DecisionAction, DecisionResult, EvidenceCoverage, EvidenceFinding
from src.decision.statement_columns import (
    _GUARANTOR_SCOPE,
    _TABLE_SCALE,
    _statement_cells,
    _statement_heading,
    _statement_lines,
    issuer_names_statement,
    item8_statement_date,
    parse_statement_columns,
    statement_child_rows,
)
from src.generation.answer_generator import AnswerGenerationResult
from src.ingestion.financial_note_tables import FinancialNoteTable, NoteRow
from src.ingestion.period_identity import PeriodKind
from src.ledger.models import DerivedCalculation, EvidenceRecord, EvidenceSourceType, GeneratedClaim
from src.research.filing_scope import FilingScope
from src.verification.models import (
    CitationStatus,
    ClaimAssessment,
    ClaimStatus,
    ResponseDisposition,
    VerificationResult,
)
from src.verification.response_policy import INSUFFICIENT_EVIDENCE_ANSWER


_NUM_TOKEN_RE = re.compile(r"(?:\$\s*)?(?:\(\s*[\d,]+(?:\.\d+)?\s*\)|[−-]?[\d,]+(?:\.\d+)?|[–—-])(?:\s*%)?")
_YEAR_TOKEN_RE = re.compile(r"\b((?:19|20)\d{2})\b")
_DATE_YEAR_RE = re.compile(
    r"\b(?:January|February|March|April|May|June|July|August|September|October|November|December)\.?\s+"
    r"\d{1,2},?\s+((?:19|20)\d{2})\b",
    re.I,
)
_SCALE_EXP = {"unit": 0, "units": 0, "thousand": 3, "thousands": 3, "million": 6, "millions": 6, "billion": 9, "billions": 9}
_SCALE_DISPLAY = {"unit": "", "units": "", "thousand": "thousand", "thousands": "thousand", "million": "million", "millions": "million", "billion": "billion", "billions": "billion"}

_DEBT_ROW_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("short_term_debt", re.compile(r"^(?:short[- ]?term\s+(?:debt|borrowings)(?:\s+and\s+current\s+portion\s+of\s+long[- ]?term\s+debt)?|notes\s+payable)$", re.I)),
    ("current_portion_of_long_term_debt", re.compile(r"^(?:current\s+(?:portion|maturities)\s+of\s+long[- ]?term\s+debt|long[- ]?term\s+debt\s+due\s+within\s+one\s+year)$", re.I)),
    ("long_term_debt", re.compile(r"^long[- ]?term\s+(?:debt|borrowings)(?:,\s*(?:less|net\s+of)\s+current\s+(?:portion|maturities))?$", re.I)),
)


@dataclass(frozen=True)
class _CellRef:
    document_id: str
    page: int  # 0-based
    chunk: dict[str, Any]
    row_index: int
    column_index: int
    period: str
    row_label: str
    full_row: str
    raw_cell: str
    amount: Decimal
    unit: str  # "USD" | "%"
    scale: str  # "millions" | "thousands" | "billions" | "units"
    table_title: str
    column_header: str | None = None
    stable_cell_id: str | None = None
    pdf_sha256: str | None = None
    page_text_span: tuple[int, int] | None = None


@dataclass(frozen=True)
class _NotePassage:
    document: str
    page: int
    text: str
    span: tuple[int, int]
    chunk: dict[str, Any]
    pdf_sha256: str | None


def _parse_cell_decimal(raw: str) -> Decimal | None:
    cleaned = raw.strip().replace("$", "").replace("€", "").replace("£", "").replace("%", "").replace(",", "").replace(" ", "")
    cleaned = cleaned.replace("−", "-")
    if cleaned in {"", "-", "–", "—"}:
        return None
    neg = cleaned.startswith("(") and cleaned.endswith(")")
    if neg:
        cleaned = cleaned[1:-1].strip()
    try:
        val = Decimal(cleaned)
    except DecimalException:
        return None
    return -abs(val) if neg else val


def _extract_scale_and_currency(header_lines: Sequence[str], body_lines: Sequence[str]) -> tuple[str, str] | None:
    top = " ".join(header_lines)
    scales = {m.casefold() for m in _TABLE_SCALE.findall(top)}
    if len(scales) != 1:
        return None
    scale = next(iter(scales))
    context = top + " " + " ".join(body_lines[:15])
    if "$" in context or "USD" in context.upper() or "DOLLARS" in context.upper():
        return scale, "USD"
    return None


def _split_label_and_cells(line: str, expected_cols: int) -> tuple[str, list[str]] | None:
    """Split a table line into (label, trailing_cells) matching expected_cols."""
    # Find rightmost run of numeric/dash tokens at end of line.
    tokens = list(_NUM_TOKEN_RE.finditer(line))
    if len(tokens) < expected_cols:
        return None
    selected = tokens[-expected_cols:]
    # Ensure nothing non-whitespace follows the last token (except optional footnote).
    tail = line[selected[-1].end():].strip()
    if tail and not re.fullmatch(r"(?:\([a-z]\)|\[[\da-z]+\])", tail, re.I):
        return None
    # Ensure tokens are separated only by whitespace (and optional currency mark).
    for left, right in zip(selected, selected[1:]):
        between = line[left.end():right.start()].strip()
        if between not in {"", "$", "€", "£"}:
            return None
    label = line[:selected[0].start()].strip(" :-–—•")
    if not label:
        return None
    return label, [m.group().strip() for m in selected]


def _locate_physical_chunk(
    chunks: Sequence[dict[str, Any]],
    full_row: str,
    raw_cell: str,
) -> dict[str, Any] | None:
    """Find the exact physical chunk on the page containing the verbatim row."""
    if not chunks:
        return None
    row_pat = r"\s+".join(re.escape(tok) for tok in full_row.casefold().split())
    for ch in chunks:
        norm = statement_child_rows(ch.get("text", ""))
        if re.search(rf"^{row_pat}$", norm, re.M):
            return ch
    token = re.search(r"[\d,]+(?:\.\d+)?", raw_cell)
    if token:
        for ch in chunks:
            if token.group(0) in ch.get("text", ""):
                return ch
    return None


def _page_belongs_to_issuer(
    retriever: Any,
    document: str,
    page: int,
    text: str,
    aliases: tuple[str, ...],
    chunk: dict[str, Any],
) -> bool:
    if _GUARANTOR_SCOPE.search(" ".join(list(_statement_lines(text))[:12])):
        return False
    if filing_identity_matches(chunk):
        return True
    if issuer_names_statement(text, aliases):
        return True
    get_page = getattr(retriever, "get_source_page", None)
    if callable(get_page):
        front_pages = [get_page(document, i) or "" for i in range(6)]
        cover = next((p for p in front_pages if p.strip()), "")
        if cover and item8_statement_date(cover, text, aliases) is not None:
            return True
        front_text = " ".join(" ".join(list(_statement_lines(p))[:60]) for p in front_pages if p).casefold()
        if any(a.casefold() in front_text for a in aliases if len(a) >= 2):
            if "form 10-k" in front_text or "form 10-q" in front_text:
                return True
    return False


def _candidate_pages(
    retriever: Any,
    scope: FilingScope,
    query: str,
    *,
    kind: PeriodKind | None = None,
    prefer_form: str | None = None,
) -> list[tuple[str, int, dict[str, Any]]]:
    """Retrieve scoped candidate pages via the real retriever and rank matching forms first."""
    docs = scope.documents
    if prefer_form == "10-Q":
        q_docs = tuple(d for d in docs if re.search(r"Q[1-4]|10Q", d, re.I))
        docs = q_docs or docs
    elif prefer_form == "10-K":
        k_docs = tuple(d for d in docs if re.search(r"10K", d, re.I))
        docs = k_docs or docs
    hits: list[dict[str, Any]] = []
    if hasattr(retriever, "retrieve"):
        hits.extend(retriever.retrieve(query, top_k=10, document_ids=docs))
    if kind is not None and hasattr(retriever, "retrieve_statement_candidates"):
        hits.extend(retriever.retrieve_statement_candidates(docs, kind, top_k=10))
    seen: set[tuple[str, int]] = set()
    ordered: list[tuple[str, int, dict[str, Any]]] = []
    for ch in hits:
        doc = ch.get("document_id") or ch.get("doc_name")
        pg = ch.get("page_number")
        if not isinstance(doc, str) or type(pg) is not int or (doc, pg) in seen:
            continue
        if not scope.contains(ch):
            continue
        seen.add((doc, pg))
        ordered.append((doc, pg, ch))
    return ordered


def _parse_balance_sheet_headers(lines: list[str], title_idx: int) -> tuple[int, list[str], str, str] | None:
    """Return (body_start, column_periods, scale, currency) for a 10-K or 10-Q balance sheet."""
    header_end = None
    col_periods: list[str] = []
    for idx in range(title_idx + 1, min(len(lines), title_idx + 14)):
        line = lines[idx]
        # Full date headers like "June 30, 2023 December 31, 2022" or "December 31, 2022 December 31, 2021"
        date_matches = list(_DATE_YEAR_RE.finditer(line))
        if len(date_matches) >= 2:
            col_periods = []
            for dm in date_matches:
                text_m = dm.group(0).casefold()
                yr = dm.group(1)
                if any(m in text_m for m in ("march", "mar")):
                    col_periods.append(f"Q1 FY{yr}")
                elif any(m in text_m for m in ("june", "jun")):
                    col_periods.append(f"Q2 FY{yr}" if len({m.group(0).split()[0].casefold() for m in date_matches}) > 1 else f"FY{yr}")
                elif any(m in text_m for m in ("september", "sep")):
                    col_periods.append(f"Q3 FY{yr}" if len({m.group(0).split()[0].casefold() for m in date_matches}) > 1 else f"FY{yr}")
                else:
                    col_periods.append(f"FY{yr}")
            header_end = idx + 1
            break
        # Simple year column header like "As of June 30, 2023 2022" or "December 31 (Millions) 2022 2021"
        yrs = _YEAR_TOKEN_RE.findall(line)
        if len(yrs) in (2, 3) and all(1990 <= int(y) <= 2040 for y in yrs):
            col_periods = [f"FY{y}" for y in yrs]
            header_end = idx + 1
            break
    if header_end is None or not col_periods:
        return None
    meta = _extract_scale_and_currency(lines[title_idx + 1:header_end + 1], lines[header_end:])
    if meta is None:
        return None
    scale, currency = meta
    return header_end, col_periods, scale, currency


def _execute_debt_movement(
    match: CapabilityMatch,
    retriever: Any,
    scope: FilingScope,
    aliases: tuple[str, ...],
    company_name: str,
) -> dict[str, Any]:
    earlier, later = match.periods[0], match.periods[1]
    query = f"{company_name} consolidated balance sheet short-term debt current portion of long-term debt long-term debt {earlier} {later}"
    pages = _candidate_pages(retriever, scope, query, kind=PeriodKind.INSTANT, prefer_form="10-K")
    if not pages:
        return {"status": "ABSTAIN", "stop_category": TraceStopCategory.ELIGIBLE_FILING_MISSING, "reason": "eligible_filing_missing:no_balance_sheet"}

    get_page = getattr(retriever, "get_source_page", None)
    get_chunks = getattr(retriever, "get_page_chunks", None)
    if not callable(get_page):
        return {"status": "ABSTAIN", "stop_category": TraceStopCategory.OPERAND_MISSING, "reason": "operand_missing:no_page_reader"}

    for doc, pg, rep_chunk in pages:
        text = get_page(doc, pg)
        if not text or not _page_belongs_to_issuer(retriever, doc, pg, text, aliases, rep_chunk):
            continue
        lines = list(_statement_lines(text))
        heading = _statement_heading(lines)
        if heading is None or heading[1] != PeriodKind.INSTANT:
            continue
        hdr = _parse_balance_sheet_headers(lines, heading[0])
        if hdr is None:
            continue
        body_start, col_periods, scale, currency = hdr
        if earlier not in col_periods or later not in col_periods:
            continue
        c_early = col_periods.index(earlier)
        c_late = col_periods.index(later)
        body = lines[body_start:]
        # Require a complete liabilities section (must see Total liabilities).
        liab_start = next((i for i, l in enumerate(body) if re.match(r"^(?:capitalization and )?liabilities\b", l, re.I)), None)
        liab_end = next((i for i, l in enumerate(body) if re.match(r"^total liabilities\b", l, re.I)), None)
        if liab_start is None or liab_end is None or liab_end <= liab_start:
            continue
        page_chunks = get_chunks(doc, pg) if callable(get_chunks) else [rep_chunk]
        debt_early: list[_CellRef] = []
        debt_late: list[_CellRef] = []
        for rel_idx in range(liab_start + 1, liab_end):
            row = body[rel_idx]
            parsed = _split_label_and_cells(row, len(col_periods))
            if parsed is None:
                continue
            label, cells = parsed
            clean_label = re.sub(r"\s*\([^)]*\)\s*", " ", label).strip(" ,:-–—")
            clean_label = " ".join(clean_label.split())
            if any(pat.fullmatch(clean_label) for _, pat in _DEBT_ROW_PATTERNS):
                v_early = _parse_cell_decimal(cells[c_early])
                v_late = _parse_cell_decimal(cells[c_late])
                if v_early is None and v_late is None:
                    continue
                ch_e = _locate_physical_chunk(page_chunks, row, cells[c_early])
                ch_l = _locate_physical_chunk(page_chunks, row, cells[c_late])
                if ch_e is None or ch_l is None:
                    continue
                if v_early is not None:
                    debt_early.append(_CellRef(doc, pg, ch_e, body_start + rel_idx, c_early, earlier, label, row, cells[c_early], v_early, currency, scale, heading[2]))
                if v_late is not None:
                    debt_late.append(_CellRef(doc, pg, ch_l, body_start + rel_idx, c_late, later, label, row, cells[c_late], v_late, currency, scale, heading[2]))
        if not debt_early or not debt_late:
            continue
        tot_early = sum((c.amount for c in debt_early), start=Decimal(0))
        tot_late = sum((c.amount for c in debt_late), start=Decimal(0))
        delta = tot_late - tot_early
        if tot_early <= 0:
            return {"status": "ABSTAIN", "stop_category": TraceStopCategory.OPERAND_MISSING, "reason": "operand_missing:zero_prior_debt"}
        with localcontext() as ctx:
            ctx.prec = 28
            pct = (delta / tot_early * Decimal(100)).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
        increased = delta > 0
        answer_yes = (increased and match.direction_query == "increase") or ((not increased) and delta < 0 and match.direction_query == "decrease")
        prefix = "Yes." if answer_yes else "No."
        verb = "increased" if delta > 0 else "decreased" if delta < 0 else "held unchanged"
        scale_word = _SCALE_DISPLAY[scale]
        unit_suffix = f" {scale_word}" if scale_word else ""
        # Order all sources deterministically: earlier cells then later cells
        all_cells = [*debt_early, *debt_late]
        lines_out: list[str] = []
        for idx, cell in enumerate(all_cells, 1):
            lines_out.append(f"{company_name} reported {cell.row_label.lower()} of {currency} {cell.amount:,f}{unit_suffix} for {cell.period}. [Source {idx}]")
        all_refs = " ".join(f"[Source {i}]" for i in range(1, len(all_cells) + 1))
        abs_delta = abs(delta)
        summary = (
            f"{prefix} {company_name} {verb} total balance-sheet debt by {currency} {abs_delta:,f}{unit_suffix} "
            f"({pct:+.2f}%), from {currency} {tot_early:,f}{unit_suffix} in {earlier} to {currency} {tot_late:,f}{unit_suffix} in {later}. {all_refs}"
        )
        lines_out.append(summary)
        return {
            "status": "VERIFIED",
            "operation": "debt_movement",
            "formula": CAPABILITY_REGISTRY["debt_movement"].formula_variant,
            "result_value": delta,
            "result_unit": f"{currency} {scale_word}".strip(),
            "fiscal_period": f"{earlier} to {later}",
            "cells": all_cells,
            "answer": "\n".join(lines_out),
            "fact_line_count": len(all_cells),
        }
    return {"status": "ABSTAIN", "stop_category": TraceStopCategory.OPERAND_MISSING, "reason": "operand_missing:debt_lines_not_found"}


def _extract_quick_ratio_components(
    doc: str,
    pg: int,
    lines: list[str],
    heading: tuple[int, PeriodKind, str],
    body_start: int,
    col_periods: list[str],
    target_period: str,
    scale: str,
    currency: str,
    page_chunks: Sequence[dict[str, Any]],
) -> tuple[_CellRef, list[_CellRef], _CellRef] | None:
    """Extract (current_assets, inventory_cells, current_liabilities) for one period on a balance sheet."""
    if target_period not in col_periods:
        return None
    col = col_periods.index(target_period)
    body = lines[body_start:]
    ca_cell: _CellRef | None = None
    cl_cell: _CellRef | None = None
    inv_cells: list[_CellRef] = []
    in_inv_block = False
    in_assets = True

    for rel_idx, row in enumerate(body):
        low = row.casefold()
        if re.match(r"^(?:capitalization and )?liabilities\b", low):
            in_assets = False
            in_inv_block = False
            continue
        if re.match(r"^total current assets\b", low) and in_assets:
            in_inv_block = False
            parsed = _split_label_and_cells(row, len(col_periods))
            if parsed:
                val = _parse_cell_decimal(parsed[1][col])
                ch = _locate_physical_chunk(page_chunks, row, parsed[1][col])
                if val is not None and ch is not None:
                    ca_cell = _CellRef(doc, pg, ch, body_start + rel_idx, col, target_period, parsed[0], row, parsed[1][col], val, currency, scale, heading[2])
            continue
        if re.match(r"^total current liabilities\b", low) and not in_assets:
            parsed = _split_label_and_cells(row, len(col_periods))
            if parsed:
                val = _parse_cell_decimal(parsed[1][col])
                ch = _locate_physical_chunk(page_chunks, row, parsed[1][col])
                if val is not None and ch is not None:
                    cl_cell = _CellRef(doc, pg, ch, body_start + rel_idx, col, target_period, parsed[0], row, parsed[1][col], val, currency, scale, heading[2])
            continue
        if in_assets:
            if re.fullmatch(r"inventories(?:,\s*net)?[:]?", low):
                in_inv_block = True
                continue
            if re.match(r"^total inventories\b", low):
                parsed = _split_label_and_cells(row, len(col_periods))
                if parsed:
                    val = _parse_cell_decimal(parsed[1][col])
                    ch = _locate_physical_chunk(page_chunks, row, parsed[1][col])
                    if val is not None and ch is not None:
                        inv_cells = [_CellRef(doc, pg, ch, body_start + rel_idx, col, target_period, parsed[0], row, parsed[1][col], val, currency, scale, heading[2])]
                in_inv_block = False
                continue
            if re.match(r"^inventories(?:,\s*net)?\s+", low) and not in_inv_block:
                parsed = _split_label_and_cells(row, len(col_periods))
                if parsed:
                    val = _parse_cell_decimal(parsed[1][col])
                    ch = _locate_physical_chunk(page_chunks, row, parsed[1][col])
                    if val is not None and ch is not None:
                        inv_cells = [_CellRef(doc, pg, ch, body_start + rel_idx, col, target_period, parsed[0], row, parsed[1][col], val, currency, scale, heading[2])]
                continue
            if in_inv_block:
                if re.match(r"^(?:raw materials|work in process|finished goods|merchandise)\b", low):
                    parsed = _split_label_and_cells(row, len(col_periods))
                    if parsed:
                        val = _parse_cell_decimal(parsed[1][col])
                        ch = _locate_physical_chunk(page_chunks, row, parsed[1][col])
                        if val is not None and ch is not None:
                            inv_cells.append(_CellRef(doc, pg, ch, body_start + rel_idx, col, target_period, parsed[0], row, parsed[1][col], val, currency, scale, heading[2]))
                else:
                    in_inv_block = False
    if ca_cell is None or cl_cell is None or not inv_cells:
        return None
    return ca_cell, inv_cells, cl_cell


def _execute_quick_ratio(
    match: CapabilityMatch,
    retriever: Any,
    scope: FilingScope,
    aliases: tuple[str, ...],
    company_name: str,
) -> dict[str, Any]:
    prefer_form = "10-Q" if match.quarter is not None else "10-K"
    query = f"{company_name} consolidated balance sheet total current assets inventories total current liabilities {' '.join(match.periods)}"
    pages = _candidate_pages(retriever, scope, query, kind=PeriodKind.INSTANT, prefer_form=prefer_form)
    if not pages:
        return {"status": "ABSTAIN", "stop_category": TraceStopCategory.ELIGIBLE_FILING_MISSING, "reason": "eligible_filing_missing:no_balance_sheet"}

    get_page = getattr(retriever, "get_source_page", None)
    get_chunks = getattr(retriever, "get_page_chunks", None)
    if not callable(get_page):
        return {"status": "ABSTAIN", "stop_category": TraceStopCategory.OPERAND_MISSING, "reason": "operand_missing:no_page_reader"}

    for doc, pg, rep_chunk in pages:
        text = get_page(doc, pg)
        if not text or not _page_belongs_to_issuer(retriever, doc, pg, text, aliases, rep_chunk):
            continue
        lines = list(_statement_lines(text))
        heading = _statement_heading(lines)
        if heading is None or heading[1] != PeriodKind.INSTANT:
            continue
        hdr = _parse_balance_sheet_headers(lines, heading[0])
        if hdr is None:
            continue
        body_start, col_periods, scale, currency = hdr
        page_chunks = get_chunks(doc, pg) if callable(get_chunks) else [rep_chunk]

        if match.operation_id == "quick_ratio":
            target = match.periods[0]
            comp = _extract_quick_ratio_components(doc, pg, lines, heading, body_start, col_periods, target, scale, currency, page_chunks)
            if comp is None:
                continue
            ca, invs, cl = comp
            if cl.amount <= 0:
                return {"status": "ABSTAIN", "stop_category": TraceStopCategory.OPERAND_MISSING, "reason": "operand_missing:zero_denominator"}
            inv_sum = sum((c.amount for c in invs), start=Decimal(0))
            with localcontext() as ctx:
                ctx.prec = 28
                qr = ((ca.amount - inv_sum) / cl.amount).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
            scale_word = _SCALE_DISPLAY[scale]
            unit_suffix = f" {scale_word}" if scale_word else ""
            all_cells = [ca, *invs, cl]
            out_lines = [
                f"{company_name} reported {c.row_label.lower()} of {currency} {c.amount:,f}{unit_suffix} for {target}. [Source {i}]"
                for i, c in enumerate(all_cells, 1)
            ]
            refs = " ".join(f"[Source {i}]" for i in range(1, len(all_cells) + 1))
            out_lines.append(
                f"{company_name}'s quick ratio (formula: (current assets - inventories) / current liabilities) was {qr:.2f} for {target}. {refs}"
            )
            return {
                "status": "VERIFIED",
                "operation": "quick_ratio",
                "formula": CAPABILITY_REGISTRY["quick_ratio"].formula_variant,
                "result_value": qr,
                "result_unit": "ratio",
                "fiscal_period": target,
                "cells": all_cells,
                "answer": "\n".join(out_lines),
                "fact_line_count": len(all_cells),
            }

        # Two-period quick_ratio_change
        earlier, later = match.periods[0], match.periods[1]
        comp_e = _extract_quick_ratio_components(doc, pg, lines, heading, body_start, col_periods, earlier, scale, currency, page_chunks)
        comp_l = _extract_quick_ratio_components(doc, pg, lines, heading, body_start, col_periods, later, scale, currency, page_chunks)
        if comp_e is None or comp_l is None:
            continue
        ca_e, invs_e, cl_e = comp_e
        ca_l, invs_l, cl_l = comp_l
        if cl_e.amount <= 0 or cl_l.amount <= 0:
            return {"status": "ABSTAIN", "stop_category": TraceStopCategory.OPERAND_MISSING, "reason": "operand_missing:zero_denominator"}
        inv_e = sum((c.amount for c in invs_e), start=Decimal(0))
        inv_l = sum((c.amount for c in invs_l), start=Decimal(0))
        with localcontext() as ctx:
            ctx.prec = 28
            qr_e_raw = (ca_e.amount - inv_e) / cl_e.amount
            qr_l_raw = (ca_l.amount - inv_l) / cl_l.amount
            if qr_e_raw == 0:
                return {"status": "ABSTAIN", "stop_category": TraceStopCategory.OPERAND_MISSING, "reason": "operand_missing:zero_prior_quick_ratio"}
            qr_e = qr_e_raw.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
            qr_l = qr_l_raw.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
            delta_qr = (qr_l_raw - qr_e_raw).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
            pct_chg = ((qr_l_raw - qr_e_raw) / qr_e_raw * Decimal(100)).quantize(Decimal("0.1"), rounding=ROUND_HALF_UP)
        verb = "improved" if qr_l_raw > qr_e_raw else "declined" if qr_l_raw < qr_e_raw else "remained unchanged"
        scale_word = _SCALE_DISPLAY[scale]
        unit_suffix = f" {scale_word}" if scale_word else ""
        all_cells = [ca_e, *invs_e, cl_e, ca_l, *invs_l, cl_l]
        out_lines = [
            f"{company_name} reported {c.row_label.lower()} of {currency} {c.amount:,f}{unit_suffix} for {c.period}. [Source {i}]"
            for i, c in enumerate(all_cells, 1)
        ]
        refs = " ".join(f"[Source {i}]" for i in range(1, len(all_cells) + 1))
        out_lines.append(
            f"{company_name}'s quick ratio ((current assets - inventories) / current liabilities) {verb} by {abs(pct_chg):.1f}% "
            f"({delta_qr:+.2f}, from {qr_e:.2f} in {earlier} to {qr_l:.2f} in {later}). {refs}"
        )
        return {
            "status": "VERIFIED",
            "operation": "quick_ratio_change",
            "formula": CAPABILITY_REGISTRY["quick_ratio_change"].formula_variant,
            "result_value": pct_chg,
            "result_unit": "%",
            "fiscal_period": f"{earlier} to {later}",
            "cells": all_cells,
            "answer": "\n".join(out_lines),
            "fact_line_count": len(all_cells),
        }
    return {"status": "ABSTAIN", "stop_category": TraceStopCategory.OPERAND_MISSING, "reason": "operand_missing:quick_ratio_operands_not_found"}


def _execute_effective_tax_rate_change(
    match: CapabilityMatch,
    retriever: Any,
    scope: FilingScope,
    aliases: tuple[str, ...],
    company_name: str,
) -> dict[str, Any]:
    earlier, later = match.periods[0], match.periods[1]
    query = f"{company_name} summary of financial performance effective tax rate {later[2:]} {earlier[2:]}"
    pages = _candidate_pages(retriever, scope, query, prefer_form="10-K")
    if not pages:
        return {"status": "ABSTAIN", "stop_category": TraceStopCategory.ELIGIBLE_FILING_MISSING, "reason": "eligible_filing_missing:no_tax_page"}

    get_page = getattr(retriever, "get_source_page", None)
    get_chunks = getattr(retriever, "get_page_chunks", None)
    if not callable(get_page):
        return {"status": "ABSTAIN", "stop_category": TraceStopCategory.OPERAND_MISSING, "reason": "operand_missing:no_page_reader"}

    for doc, pg, rep_chunk in pages:
        text = get_page(doc, pg)
        if not text or not _page_belongs_to_issuer(retriever, doc, pg, text, aliases, rep_chunk):
            continue
        lines = list(_statement_lines(text))
        # Find a column header with fiscal years (e.g. "2022 2021 2020").
        year_hdr_idx = None
        col_years: list[str] = []
        for idx, line in enumerate(lines[:25]):
            yrs = _YEAR_TOKEN_RE.findall(line)
            # Take the first contiguous descending/ascending run of 2-3 distinct fiscal years.
            uniq: list[str] = []
            for y in yrs:
                if y not in uniq:
                    uniq.append(y)
            if len(uniq) >= 2 and earlier[2:] in uniq and later[2:] in uniq:
                # Filter out "2022 vs. 2021" suffix years by keeping only the base year columns at the start.
                base = []
                for y in yrs:
                    if y in base:
                        break
                    base.append(y)
                if len(base) >= 2 and earlier[2:] in base and later[2:] in base:
                    year_hdr_idx = idx
                    col_years = [f"FY{y}" for y in base]
                    break
        if year_hdr_idx is None:
            continue
        c_early = col_years.index(earlier)
        c_late = col_years.index(later)
        page_chunks = get_chunks(doc, pg) if callable(get_chunks) else [rep_chunk]
        for row_idx, row in enumerate(lines[year_hdr_idx + 1:], start=year_hdr_idx + 1):
            if not re.match(r"^effective\s+(?:income\s+)?tax\s+rate\b", row, re.I):
                continue
            pct_tokens = re.findall(r"(\d+(?:\.\d+)?\s*%)", row)
            if len(pct_tokens) < len(col_years):
                continue
            raw_e = pct_tokens[c_early]
            raw_l = pct_tokens[c_late]
            val_e = _parse_cell_decimal(raw_e)
            val_l = _parse_cell_decimal(raw_l)
            if val_e is None or val_l is None:
                continue
            ch_e = _locate_physical_chunk(page_chunks, row, raw_e)
            ch_l = _locate_physical_chunk(page_chunks, row, raw_l)
            if ch_e is None or ch_l is None:
                continue
            delta_pp = (val_l - val_e).quantize(Decimal("0.1"), rounding=ROUND_HALF_UP)
            delta_bps = int((val_l - val_e) * Decimal(100))
            cell_e = _CellRef(doc, pg, ch_e, row_idx, c_early, earlier, "Effective tax rate", row, raw_e, val_e, "%", "units", "Summary of Financial Performance")
            cell_l = _CellRef(doc, pg, ch_l, row_idx, c_late, later, "Effective tax rate", row, raw_l, val_l, "%", "units", "Summary of Financial Performance")
            verb = "increased" if delta_pp > 0 else "decreased" if delta_pp < 0 else "remained unchanged"
            answer = "\n".join([
                f"{company_name} reported an effective tax rate of {val_e:.1f}% for {earlier}. [Source 1]",
                f"{company_name} reported an effective tax rate of {val_l:.1f}% for {later}. [Source 2]",
                f"{company_name}'s effective tax rate {verb} from {val_e:.1f}% in {earlier} to {val_l:.1f}% in {later} ({delta_pp:+.1f} percentage points, {delta_bps:+d} bps). [Source 1] [Source 2]",
            ])
            return {
                "status": "VERIFIED",
                "operation": "effective_tax_rate_change",
                "formula": CAPABILITY_REGISTRY["effective_tax_rate_change"].formula_variant,
                "result_value": delta_pp,
                "result_unit": "pp",
                "fiscal_period": f"{earlier} to {later}",
                "cells": [cell_e, cell_l],
                "answer": answer,
                "fact_line_count": 2,
            }
    return {"status": "ABSTAIN", "stop_category": TraceStopCategory.OPERAND_MISSING, "reason": "operand_missing:effective_tax_rate_not_found"}


def _execute_cash_flow_ranking(
    match: CapabilityMatch,
    retriever: Any,
    scope: FilingScope,
    aliases: tuple[str, ...],
    company_name: str,
) -> dict[str, Any]:
    target = match.periods[0]
    fy = int(target[2:])
    query = f"{company_name} consolidated statements of cash flows operating investing financing activities {target}"
    pages = _candidate_pages(retriever, scope, query, kind=PeriodKind.DURATION, prefer_form="10-K")
    if not pages:
        return {"status": "ABSTAIN", "stop_category": TraceStopCategory.ELIGIBLE_FILING_MISSING, "reason": "eligible_filing_missing:no_cash_flow_statement"}

    get_page = getattr(retriever, "get_source_page", None)
    get_chunks = getattr(retriever, "get_page_chunks", None)
    if not callable(get_page):
        return {"status": "ABSTAIN", "stop_category": TraceStopCategory.OPERAND_MISSING, "reason": "operand_missing:no_page_reader"}

    for doc, pg, rep_chunk in pages:
        text = get_page(doc, pg)
        if not text or not _page_belongs_to_issuer(retriever, doc, pg, text, aliases, rep_chunk):
            continue
        parsed = parse_statement_columns(text, form="10-K", fiscal_year=fy)
        if not parsed.recognized:
            continue
        by_cat: dict[str, Any] = {}
        for sv in parsed.values:
            if sv.period == target and sv.metric_id in {"operating_cash_flow", "investing_cash_flow", "financing_cash_flow"}:
                by_cat[sv.metric_id] = sv
        if len(by_cat) < 3:
            continue
        page_chunks = get_chunks(doc, pg) if callable(get_chunks) else [rep_chunk]
        cat_names = {
            "operating_cash_flow": "operating activities",
            "investing_cash_flow": "investing activities",
            "financing_cash_flow": "financing activities",
        }
        cells: list[tuple[str, _CellRef]] = []
        for mid in ("operating_cash_flow", "investing_cash_flow", "financing_cash_flow"):
            sv = by_cat[mid]
            ch = _locate_physical_chunk(page_chunks, sv.row, sv.raw_cell or str(sv.amount))
            if ch is None:
                return {"status": "ABSTAIN", "stop_category": TraceStopCategory.OPERAND_MISSING, "reason": "operand_missing:incomplete_comparison_set"}
            cells.append((
                cat_names[mid],
                _CellRef(doc, pg, ch, sv.row_index or 0, sv.column_index or 0, target, cat_names[mid], sv.row, sv.raw_cell or str(sv.amount), sv.amount, sv.currency, sv.scale, sv.table_title or "Consolidated Statements of Cash Flows"),
            ))
        ranked = sorted(cells, key=lambda item: item[1].amount, reverse=(match.direction_query != "least"))
        if ranked[0][1].amount == ranked[1][1].amount:
            return {"status": "ABSTAIN", "stop_category": TraceStopCategory.EVIDENCE_CONFLICTING, "reason": "evidence_conflicting:tied_ranking"}
        winner_name, winner_cell = ranked[0]
        scale_word = _SCALE_DISPLAY[winner_cell.scale]
        unit_suffix = f" {scale_word}" if scale_word else ""
        ordered_cells = [c for _, c in cells]
        out_lines = [
            f"{company_name} reported cash flow from {name} of {c.unit} {c.amount:,f}{unit_suffix} for {target}. [Source {i}]"
            for i, (name, c) in enumerate(cells, 1)
        ]
        superlative = "brought in the most (or lost the least)" if match.direction_query != "least" else "brought in the least"
        out_lines.append(
            f"Among operating, investing, and financing activities, {winner_name} {superlative} cash flow for {company_name} in {target} ({winner_cell.unit} {winner_cell.amount:,f}{unit_suffix}). [Source 1] [Source 2] [Source 3]"
        )
        return {
            "status": "VERIFIED",
            "operation": "cash_flow_category_ranking",
            "formula": CAPABILITY_REGISTRY["cash_flow_category_ranking"].formula_variant,
            "result_value": winner_cell.amount,
            "result_unit": f"{winner_cell.unit} {scale_word}".strip(),
            "fiscal_period": target,
            "cells": ordered_cells,
            "answer": "\n".join(out_lines),
            "fact_line_count": len(ordered_cells),
        }
    return {"status": "ABSTAIN", "stop_category": TraceStopCategory.OPERAND_MISSING, "reason": "operand_missing:incomplete_comparison_set"}


def _execute_balance_sheet_ranking(
    match: CapabilityMatch,
    retriever: Any,
    scope: FilingScope,
    aliases: tuple[str, ...],
    company_name: str,
) -> dict[str, Any]:
    target = match.periods[0]
    section = match.section or "liabilities"
    query = f"{company_name} consolidated balance sheet {section} total {section} {target}"
    pages = _candidate_pages(retriever, scope, query, kind=PeriodKind.INSTANT, prefer_form="10-K")
    if not pages:
        return {"status": "ABSTAIN", "stop_category": TraceStopCategory.ELIGIBLE_FILING_MISSING, "reason": "eligible_filing_missing:no_balance_sheet"}

    get_page = getattr(retriever, "get_source_page", None)
    get_chunks = getattr(retriever, "get_page_chunks", None)
    if not callable(get_page):
        return {"status": "ABSTAIN", "stop_category": TraceStopCategory.OPERAND_MISSING, "reason": "operand_missing:no_page_reader"}

    for doc, pg, rep_chunk in pages:
        text = get_page(doc, pg)
        if not text or not _page_belongs_to_issuer(retriever, doc, pg, text, aliases, rep_chunk):
            continue
        lines = list(_statement_lines(text))
        heading = _statement_heading(lines)
        if heading is None or heading[1] != PeriodKind.INSTANT:
            continue
        hdr = _parse_balance_sheet_headers(lines, heading[0])
        if hdr is None:
            continue
        body_start, col_periods, scale, currency = hdr
        if target not in col_periods:
            continue
        col = col_periods.index(target)
        body = lines[body_start:]
        if section == "liabilities":
            sec_start = next((i for i, l in enumerate(body) if re.fullmatch(r"liabilities:?", l, re.I)), None)
            if sec_start is None:
                sec_start = next((i for i, l in enumerate(body) if re.match(r"^(?:capitalization and )?liabilities\b", l, re.I)), None)
            sec_end = next((i for i, l in enumerate(body) if re.match(r"^total liabilities\b", l, re.I)), None)
        else:
            sec_start = next((i for i, l in enumerate(body) if re.fullmatch(r"assets:?", l, re.I)), None)
            sec_end = next((i for i, l in enumerate(body) if re.match(r"^total assets\b", l, re.I)), None)
        if sec_start is None or sec_end is None or sec_end <= sec_start:
            continue
        tot_parsed = _split_label_and_cells(body[sec_end], len(col_periods))
        if tot_parsed is None:
            continue
        sec_total = _parse_cell_decimal(tot_parsed[1][col])
        if sec_total is None or sec_total <= 0:
            continue
        page_chunks = get_chunks(doc, pg) if callable(get_chunks) else [rep_chunk]
        tot_chunk = _locate_physical_chunk(page_chunks, body[sec_end], tot_parsed[1][col])
        if tot_chunk is None:
            continue

        items: list[_CellRef] = []
        for rel_idx in range(sec_start + 1, sec_end):
            row = body[rel_idx]
            parsed = _split_label_and_cells(row, len(col_periods))
            if parsed is None:
                continue
            label, cells = parsed
            if re.match(r"^total\s+", label, re.I):
                continue
            val = _parse_cell_decimal(cells[col])
            if val is None:
                continue
            ch = _locate_physical_chunk(page_chunks, row, cells[col])
            if ch is None:
                continue
            # Clean parenthetical note suffixes from line-item name (e.g. "Long-term debt (includes ...)")
            clean_name = re.sub(r"\s*\([^)]*\)\s*", " ", label).strip(" ,:-–—")
            clean_name = " ".join(clean_name.split())
            items.append(_CellRef(doc, pg, ch, body_start + rel_idx, col, target, clean_name, row, cells[col], val, currency, scale, heading[2]))

        if len(items) < 2:
            continue
        # Strict completeness check: parsed line items must reconcile to Total liabilities / Total assets!
        item_sum = sum((c.amount for c in items), start=Decimal(0))
        if abs(item_sum - sec_total) > Decimal(1):
            return {"status": "ABSTAIN", "stop_category": TraceStopCategory.OPERAND_MISSING, "reason": "operand_missing:incomplete_comparison_set"}
        ranked = sorted(items, key=lambda c: c.amount, reverse=(match.direction_query != "smallest"))
        if ranked[0].amount == ranked[1].amount:
            return {"status": "ABSTAIN", "stop_category": TraceStopCategory.EVIDENCE_CONFLICTING, "reason": "evidence_conflicting:tied_ranking"}
        winner = ranked[0]
        total_ref = _CellRef(doc, pg, tot_chunk, body_start + sec_end, col, target, tot_parsed[0], body[sec_end], tot_parsed[1][col], sec_total, currency, scale, heading[2])
        return {
            "status": "VERIFIED",
            "operation": "balance_sheet_category_ranking",
            "formula": CAPABILITY_REGISTRY["balance_sheet_category_ranking"].formula_variant,
            "result_value": winner.amount,
            "result_unit": f"{currency} {_SCALE_DISPLAY[scale]}".strip(),
            "fiscal_period": target,
            "cells": [winner, total_ref],
            "answer": f"{winner.row_label} [Source 1]",
            "fact_line_count": 0,
        }
    return {"status": "ABSTAIN", "stop_category": TraceStopCategory.OPERAND_MISSING, "reason": "operand_missing:incomplete_comparison_set"}


def _note_cell(
    retriever: Any, scope: FilingScope, table: FinancialNoteTable, row: NoteRow, column: int,
    period: str, label: str | None = None,
) -> _CellRef | None:
    cell = row.cells[column]
    if cell.value is None:
        return None
    chunks = [ch for ch in retriever.get_page_chunks(table.document, row.page) if scope.contains(ch)]
    body = " ".join((retriever.get_source_page(table.document, row.page) or "").split())
    printed = " ".join(row.printed.split())
    index = body.find(printed) if printed else -1
    if not chunks or index < 0:
        return None
    anchored = next((ch for ch in chunks if printed in " ".join(ch["text"].split())), None)
    chunk = anchored or {**chunks[0], "chunk_id": None}
    sha = getattr(retriever, "get_document_sha256", lambda _: None)(table.document)
    source = table.cell_record(row, column, pdf_sha256=sha)
    return _CellRef(table.document, row.page, chunk, row.index, column, period,
                    label or row.label, row.printed, cell.raw, cell.value, table.currency, table.scale,
                    table.title, source["column_header"], source["cell_id"], sha, (index, index + len(printed)))


def _note_composition(
    match: CapabilityMatch, retriever: Any, scope: FilingScope, table: FinancialNoteTable,
) -> tuple[list[_CellRef | None], _CellRef | None] | None:
    period = match.periods[0]
    if table.family == "short_term_investments":
        current = max(col.end for col in table.columns if col.end is not None)
        column = next(index for index, col in enumerate(table.columns) if col.end == current)
        items = [_note_cell(retriever, scope, table, row, column, period) for row in table.rows[:-1]]
        return items, _note_cell(retriever, scope, table, table.rows[-1], column, period)
    if table.family == "restructuring_liability":
        row = table.rows[0]
        items = [_note_cell(retriever, scope, table, row, i, period, col.measure)
                 for i, col in enumerate(table.columns[:-1])]
        return items, _note_cell(retriever, scope, table, row, len(table.columns) - 1, period, "Total restructuring liability")
    return None


def _execute_financial_note(
    match: CapabilityMatch, retriever: Any, scope: FilingScope, company_name: str,
) -> dict[str, Any]:
    period = match.periods[0]
    suffix = rf"[_-]?Q{match.quarter}_(?:10-?Q)" if match.quarter else r"_(?:10-?K)"
    pattern = re.compile(rf"(?:^|_)(?:FY)?{match.fiscal_year}{suffix}(?=[_ .-]|$)", re.I)
    documents = tuple(doc for doc in scope.documents if pattern.search(doc))
    if not documents:
        return {"status": "ABSTAIN", "stop_category": TraceStopCategory.ELIGIBLE_FILING_MISSING,
                "reason": "eligible_filing_missing:requested_note_period"}
    query = f"{company_name} {(match.section or '').replace('_', ' ')} {period} total"
    narrowed = replace(scope, documents=documents)
    hits = _candidate_pages(retriever, narrowed, query)
    candidates = list(dict.fromkeys(
        [(doc, page) for doc, page, _ in hits]
        + [(doc, page) for doc in documents for page in retriever.get_note_pages(doc)],
    ))
    tables = [table for doc, page in candidates[:32] for table in retriever.get_note_tables(doc, page)
              if table.family == match.section]
    if tables and match.section == "restructuring_liability":
        # One rollforward prints both the opening and closing balance. The end is the latest
        # instant in the requested filing, independent of the year printed for non-calendar issuers.
        close = max(col.end for tab in tables for col in tab.columns if col.end is not None)
        tables = [tab for tab in tables if tab.columns[0].end == close]
    proposals = []
    for table in tables:
        composition = _note_composition(match, retriever, narrowed, table)
        if composition is None:
            continue
        members, total = composition
        cells = [cell for cell in members if cell is not None]
        if total is None or total.amount <= 0 or len(cells) < 2 or len(cells) != len(members):
            continue
        if sum((cell.amount for cell in cells), Decimal(0)) != total.amount:
            continue
        ranked = sorted(cells, key=lambda item: item.amount, reverse=True)
        requested_member = match.direction_query
        if requested_member:
            winner = next((cell for cell in cells if cell.row_label.casefold().startswith(requested_member)), None)
        else:
            winner = ranked[0] if ranked[0].amount != ranked[1].amount else None
        if winner is None:
            continue
        pct = (winner.amount / total.amount) * Decimal(100)
        proof = [winner, total, *(cell for cell in cells if cell is not winner)]
        refs = " ".join(f"[Source {i}]" for i in range(1, len(proof) + 1))
        displayed = pct.quantize(Decimal("0.1"), rounding=ROUND_HALF_UP)
        if table.family == "short_term_investments":
            statement = f"For {company_name} in {period}, {winner.row_label} was the largest short-term investment category, at {displayed}% of the disclosed total."
        else:
            statement = f"For {company_name} as of {period}, {winner.row_label} made up {displayed}% of the closing restructuring liability."
            if not requested_member:
                statement += " It was the largest component."
        proposals.append({
            "status": "VERIFIED", "operation": match.operation_id, "formula": match.formula_variant,
            "result_value": pct, "result_unit": "%", "fiscal_period": period,
            "cells": proof, "answer": f"{statement} {refs}", "fact_line_count": 0,
        })
    if len(proposals) == 1:
        return proposals[0]
    stop = TraceStopCategory.EVIDENCE_CONFLICTING if proposals else TraceStopCategory.OPERAND_MISSING
    return {"status": "ABSTAIN", "stop_category": stop, "reason": f"{stop.value}:complete_note_table_required"}


def run_capability_operation(
    match: CapabilityMatch,
    *,
    question: str = "",
    context: Any,
    scope: FilingScope,
    aliases: tuple[str, ...],
    company_name: str,
) -> tuple[str, VerificationResult]:
    """Execute one M2/M14 capability operation and record verified claims/calculations in the request ledger."""
    if not scope.documents:
        proposal: dict[str, Any] = {
            "status": "ABSTAIN",
            "stop_category": TraceStopCategory.ELIGIBLE_FILING_MISSING,
            "reason": "eligible_filing_missing:no_scoped_documents",
        }
    elif match.operation_id == "debt_movement":
        proposal = _execute_debt_movement(match, context.retriever, scope, aliases, company_name)
    elif match.operation_id in {"quick_ratio", "quick_ratio_change"}:
        proposal = _execute_quick_ratio(match, context.retriever, scope, aliases, company_name)
    elif match.operation_id == "effective_tax_rate_change":
        proposal = _execute_effective_tax_rate_change(match, context.retriever, scope, aliases, company_name)
    elif match.operation_id == "cash_flow_category_ranking":
        proposal = _execute_cash_flow_ranking(match, context.retriever, scope, aliases, company_name)
    elif match.operation_id == "balance_sheet_category_ranking":
        proposal = _execute_balance_sheet_ranking(match, context.retriever, scope, aliases, company_name)
    elif match.operation_id in M14_CAPABILITY_OPERATIONS:
        from src.runtime.sec_m14_operations import execute_m14_operation

        proposal = execute_m14_operation(
            match,
            question=question or getattr(context.requirements, "question", ""),
            retriever=context.retriever,
            scope=scope,
            aliases=aliases,
            company_name=company_name,
        )
    elif match.operation_id in DIMENSIONAL_NOTE_OPERATIONS:
        from src.runtime.sec_dimensional_notes import execute_dimensional_note

        proposal = execute_dimensional_note(match, context.retriever, scope, company_name)
    elif match.operation_id in FINANCIAL_NOTE_OPERATIONS:
        proposal = _execute_financial_note(match, context.retriever, scope, company_name)
    else:
        proposal = {
            "status": "ABSTAIN",
            "stop_category": TraceStopCategory.OPERATION_UNSUPPORTED,
            "reason": f"operation_unsupported:{match.operation_id}",
        }

    context.register_plan()
    has_evidence = bool(proposal.get("cells") or proposal.get("passages"))
    valid = proposal.get("status") in {"VERIFIED", "PARTIAL"} and has_evidence
    incomplete_assessment = valid and (
        match.direction_query == "liquidity_assessment" or proposal.get("status") == "PARTIAL"
    )
    status = ResponseDisposition.ABSTAIN
    if valid:
        status = ResponseDisposition.PARTIAL if incomplete_assessment else ResponseDisposition.VERIFIED
    answer = proposal["answer"] if valid else INSUFFICIENT_EVIDENCE_ANSWER
    if valid and match.direction_query == "liquidity_assessment":
        answer += "\nThe cited evidence supports the quick ratio. An assessment of overall liquidity remains open."

    citation_ids: list[str] = []
    claims: list[ClaimAssessment] = []
    if valid:
        cells: list[_CellRef] = list(proposal.get("cells") or ())
        for cell in cells:
            ch = cell.chunk
            rec = EvidenceRecord.from_source(
                request_id=context.request_id,
                source_type=EvidenceSourceType.TABLE_EVIDENCE,
                document_id=cell.document_id,
                chunk_id=ch["chunk_id"],
                page=cell.page + 1,
                pdf_sha256=cell.pdf_sha256,
                page_text_span=cell.page_text_span,
                form_type=ch.get("doc_type"),
                section=ch.get("section"),
                filing_date=ch.get("filing_date"),
                company=ch.get("company") or company_name,
                source_url=ch.get("source_url"),
                table_row=cell.row_index,
                table_column=cell.column_index,
                unit=cell.unit,
                original_scale=cell.scale,
                table_title=cell.table_title,
                table_column_header=cell.column_header,
                table_cell_id=cell.stable_cell_id,
                row_label=cell.row_label,
                raw_value=cell.raw_cell,
                normalized_value=format(cell.amount, "f"),
                fiscal_period=cell.period,
                metric=cell.row_label,
                discovered_by=(f"capability_{match.operation_id}",),
            )
            citation_ids.append(context.ledger.add_evidence(rec).evidence_id)

        input_ids = tuple(citation_ids)
        for passage in proposal.get("passages", ()):
            citation = EvidenceRecord.from_source(
                request_id=context.request_id, source_type=EvidenceSourceType.TEXT_EVIDENCE,
                document_id=passage.document, chunk_id=passage.chunk["chunk_id"],
                page=passage.page + 1, page_text_span=passage.span, pdf_sha256=passage.pdf_sha256,
                company=passage.chunk.get("company") or company_name, source_url=passage.chunk.get("source_url"),
                raw_value=passage.text, metric=match.operation_id,
                discovered_by=(f"capability_{match.operation_id}",),
            )
            citation_ids.append(context.ledger.add_evidence(citation).evidence_id)

        calc = None
        calc_input_ids = tuple(dict.fromkeys(input_ids or tuple(citation_ids)))
        if len(calc_input_ids) >= 2 and proposal.get("result_value") is not None:
            if cells and len(cells) == len(calc_input_ids):
                calc_norm_inputs = tuple(format(c.amount, "f") for c in cells)
            else:
                raw_calc_inputs = tuple(proposal.get("calc_inputs") or ())
                if len(raw_calc_inputs) == len(calc_input_ids):
                    calc_norm_inputs = raw_calc_inputs
                else:
                    calc_norm_inputs = (format(proposal["result_value"], "f"),) * len(calc_input_ids)
            calc = DerivedCalculation.create(
                request_id=context.request_id,
                operation=proposal["operation"],
                formula=proposal["formula"],
                input_evidence_ids=calc_input_ids,
                normalized_inputs=calc_norm_inputs,
                result=proposal["result_value"],
                metric_id=proposal["operation"],
                company=scope.entity or company_name,
                fiscal_period=proposal["fiscal_period"],
                unit=proposal["result_unit"],
                rounding_policy="decimal_half_up_single_stage",
                validation_status="VALID",
            )
            context.ledger.add_calculation(calc)
            context.calculations.append(calc)

        fact_line_count = int(proposal.get("fact_line_count", 0))
        for line_idx, line in enumerate(answer.splitlines()):
            refs = tuple(dict.fromkeys(int(n) for n in re.findall(r"\[Source (\d+)\]", line)))
            if not refs:
                continue
            linked_ids = tuple(citation_ids[n - 1] for n in refs if 1 <= n <= len(citation_ids))
            is_fact = line_idx < fact_line_count
            ctype: Literal["financial_fact", "calculation"] = "financial_fact" if is_fact or calc is None else "calculation"
            rec_claim = GeneratedClaim.create(
                request_id=context.request_id,
                claim_text=line,
                claim_type=ctype,
                cited_evidence_ids=linked_ids,
                supporting_evidence_ids=linked_ids,
                calculation_id=None if (is_fact or calc is None) else calc.calculation_id,
            )
            context.ledger.add_claim(rec_claim)
            claims.append(
                ClaimAssessment(
                    claim_id=rec_claim.claim_id,
                    statement=line,
                    claim_type=ctype,
                    status=ClaimStatus.SUPPORTED,
                    citation_status=CitationStatus.VALID,
                    citations=refs,
                    evidence_ids=linked_ids,
                    supporting_evidence_ids=linked_ids,
                )
            )
        reason = (
            proposal.get("reason")
            or ("operand_missing:liquidity_assessment_basis" if match.direction_query == "liquidity_assessment" else f"verified:{match.operation_id}")
        )
    else:
        stop_cat = proposal.get("stop_category", TraceStopCategory.OPERAND_MISSING)
        reason = proposal.get("reason") or f"{stop_cat.value}:{match.operation_id}"

    verification = VerificationResult(
        disposition=status,
        claims=tuple(claims),
        reason_codes=(reason,),
        valid_citation_count=len(citation_ids),
        invalid_citation_count=0,
        supported_claim_count=len(claims),
        partial_claim_count=0,
        unsupported_claim_count=0,
        contradicted_claim_count=0,
        unverifiable_claim_count=0,
    )
    context.ledger.add_verification(verification, verifier_id="capability-operation-verifier", verifier_version="1")
    context.margin_citations = tuple(citation_ids)
    context.coverage = EvidenceCoverage(
        requirements=context.requirements,
        findings=tuple(
            EvidenceFinding(
                requirement_id=f"{scope.entity}:{match.operation_id}:{p}",
                entity_id=scope.entity or company_name,
                metric_id=match.operation_id,
                period=p,
                status=CoverageStatus.FOUND if valid else CoverageStatus.MISSING,
                evidence_ids=tuple(c.chunk["chunk_id"] for c in proposal.get("cells", ())) if valid else (),
            )
            for p in (match.periods or ("FY",))
        ),
        sufficient=valid,
    )
    context.decision = DecisionResult(
        action=DecisionAction.ANSWER if valid else DecisionAction.ABSTAIN,
        reason_code=reason,
        rationale=reason,
        coverage=context.coverage,
    )
    context.generation = AnswerGenerationResult(
        answer=answer,
        model_id=f"capability-{match.operation_id}",
        prompt_version="m2-capability-v1",
        latency_ms=0.0,
    )
    return answer, verification
