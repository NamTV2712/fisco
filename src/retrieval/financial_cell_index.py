"""Reusable financial cell index built from verified filing statements and notes (WP3).

Every extracted financial cell retains complete physical-page provenance, header
evidence, currency/scale, period identity, and reversible text offsets so the
ranker, deterministic calculation engine (WP4), and evidence-packet builder (WP5)
operate on one consistent representation.
"""

from __future__ import annotations

import hashlib
import re
from collections.abc import Sequence
from decimal import Decimal
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from src.decision.statement_columns import StatementValue, parse_statement_columns
from src.ingestion.period_identity import PeriodKind
from src.research.filing_inventory import FilingDocumentInventory
from src.retrieval.pdf_page_cache import FrozenPdfPages

CELL_INDEX_VERSION = "fisco-cell-index-v1"

StatementFamily = Literal[
    "income_statement",
    "balance_sheet",
    "cash_flow_statement",
    "note_table",
    "segment_table",
]

_METRIC_EQUIVALENTS: dict[str, tuple[str, ...]] = {
    "cash_from_operations": ("operating_cash_flow",),
    "operating_cash_flow": ("operating_cash_flow",),
    "cogs": ("cost_of_revenue",),
    "cost_of_revenue": ("cost_of_revenue",),
    "inventories": ("net_inventory",),
    "net_inventory": ("net_inventory",),
    "cash": ("cash_and_equivalents",),
    "cash_and_equivalents": ("cash_and_equivalents",),
    "marketable_securities": ("short_term_investments",),
    "short_term_investments": ("short_term_investments",),
    "accounts_receivable": ("current_net_accounts_receivable",),
    "current_net_accounts_receivable": ("current_net_accounts_receivable",),
    "cash_dividends_paid": ("dividends",),
    "dividends": ("dividends",),
    "depreciation": ("depreciation_and_amortization",),
    "depreciation_and_amortization": ("depreciation_and_amortization",),
    "capex": ("capital_expenditures",),
    "capital_expenditures": ("capital_expenditures",),
    "equity": ("stockholders_equity",),
    "stockholders_equity": ("stockholders_equity",),
    "net_income": ("net_income", "net_income_attributable"),
    "net_income_attributable": ("net_income_attributable", "net_income"),
}


class FinancialCell(BaseModel):
    """One verified financial table cell with complete source and header provenance."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    cell_id: str = Field(min_length=1)
    document_id: str = Field(min_length=1)
    pdf_sha256: str | None = None
    page_0based: int = Field(ge=0)
    page_1based: int = Field(ge=1)
    table_title: str = Field(min_length=1)
    statement_family: StatementFamily
    row_label: str = Field(min_length=1)
    canonical_metric: str = Field(min_length=1)
    printed_value: str = Field(min_length=1)
    decimal_value: Decimal
    currency: str = Field(min_length=1)
    scale: str = Field(min_length=1)
    base_amount: Decimal
    fiscal_period: str = Field(min_length=1)
    period_end: str | None = None
    period_kind: str = "duration"
    dimension: str | None = None
    dimension_kind: str | None = None
    consolidation_basis: str = "consolidated"
    header_evidence: str = Field(min_length=1)
    row_index: int = Field(ge=0)
    column_index: int = Field(ge=0)
    raw_span: tuple[int, int] | None = None
    normalized_span: tuple[int, int] | None = None
    raw_row_text: str = Field(min_length=1)
    extraction_method: str = "statement_columns_v2"
    extraction_version: str = CELL_INDEX_VERSION


class RejectedCell(BaseModel):
    """Structured rejection reason for an ambiguous table row/cell."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    document_id: str
    page_0based: int
    metric_id: str | None = None
    row_index: int
    reason: str


def _classify_statement_family(title: str | None, kind: PeriodKind | None) -> StatementFamily:
    low = (title or "").casefold()
    if "cash flow" in low:
        return "cash_flow_statement"
    if "balance sheet" in low or "financial position" in low or kind == PeriodKind.INSTANT:
        return "balance_sheet"
    return "income_statement"


from src.verification.citation_resolver import (
    canonical_fold,
    map_normalized_span_to_raw,
    map_raw_span_to_normalized,
)


def locate_row_spans(
    raw_page_text: str,
    row_text: str,
    printed_value: str,
) -> tuple[tuple[int, int] | None, tuple[int, int] | None]:
    """Locate mutually consistent raw and canonical whitespace-normalized spans for a parsed row/cell."""
    norm_page = canonical_fold(raw_page_text)
    norm_row = canonical_fold(row_text)
    norm_val = canonical_fold(printed_value)

    raw_span: tuple[int, int] | None = None
    norm_span: tuple[int, int] | None = None
    if row_text and row_text in raw_page_text:
        idx = raw_page_text.find(row_text)
        raw_span = (idx, idx + len(row_text))
        norm_span = map_raw_span_to_normalized(raw_page_text, raw_span)
    if norm_span is None and norm_row and norm_row in norm_page:
        idx = norm_page.find(norm_row)
        norm_span = (idx, idx + len(norm_row))
        mapped_raw = map_normalized_span_to_raw(raw_page_text, norm_span)
        if mapped_raw is not None:
            raw_span = mapped_raw
    if raw_span is None and printed_value and printed_value in raw_page_text:
        idx = raw_page_text.find(printed_value)
        raw_span = (idx, idx + len(printed_value))
        norm_span = map_raw_span_to_normalized(raw_page_text, raw_span)
    if norm_span is None and norm_val and norm_val in norm_page:
        idx = norm_page.find(norm_val)
        norm_span = (idx, idx + len(norm_val))
        if raw_span is None:
            raw_span = map_normalized_span_to_raw(raw_page_text, norm_span)
    return raw_span, norm_span


def reconstruct_pdfium_rows(pdf_path: Path, page_0based: int, expected_sha256: str) -> str | None:
    """Reconstruct visual rows from PDFium character/word coordinates when flattened text loses column ownership."""
    from src.ingestion.pdf_layout_tables import reconstruct_clean_page_text

    clean = reconstruct_clean_page_text(pdf_path, page_0based, expected_sha256=expected_sha256)
    if clean:
        return clean
    if not pdf_path.is_file():
        return None
    try:
        with pdf_path.open("rb") as stream:
            actual = "sha256:" + hashlib.file_digest(stream, "sha256").hexdigest()
        if actual != expected_sha256:
            return None
        import pypdfium2 as pdfium

        with pdfium.PdfDocument(str(pdf_path)) as pdf:
            if page_0based < 0 or page_0based >= len(pdf):
                return None
            textpage = pdf[page_0based].get_textpage()
            text = textpage.get_text_bounded() or ""
            return text if text.strip() else None
    except (ImportError, OSError, RuntimeError, ValueError):
        return None


def _cell_from_statement_value(
    val: StatementValue,
    *,
    document_id: str,
    pdf_sha256: str | None,
    page_0based: int,
    raw_page_text: str,
    extraction_method: str,
) -> FinancialCell:
    kind = val.period_identity.kind if val.period_identity is not None else PeriodKind.DURATION
    fam = _classify_statement_family(val.table_title, kind)
    printed = val.raw_cell or str(val.amount)
    raw_span, norm_span = locate_row_spans(raw_page_text, val.row, printed)
    row_idx = val.row_index if val.row_index is not None else 0
    col_idx = val.column_index if val.column_index is not None else 0
    row_label = val.row_label or re.split(r"\s{2,}|\s+(?=[$€£(]?\s*[-−]?\d)", val.row, maxsplit=1)[0].strip() or val.metric_id
    sig = f"{document_id}|{page_0based}|{fam}|{val.metric_id}|{val.period}|{row_idx}|{col_idx}"
    cell_id = "cell-" + hashlib.sha256(sig.encode("utf-8")).hexdigest()[:12]
    return FinancialCell(
        cell_id=cell_id,
        document_id=document_id,
        pdf_sha256=pdf_sha256,
        page_0based=page_0based,
        page_1based=page_0based + 1,
        table_title=val.table_title or fam,
        statement_family=fam,
        row_label=row_label,
        canonical_metric=val.metric_id,
        printed_value=printed,
        decimal_value=val.amount,
        currency=val.currency,
        scale=val.scale,
        base_amount=val.base_amount,
        fiscal_period=val.period,
        period_end=val.period_identity.end.isoformat() if val.period_identity and val.period_identity.end else None,
        period_kind=kind.value,
        dimension=None,
        consolidation_basis="consolidated",
        header_evidence=val.header,
        row_index=row_idx,
        column_index=col_idx,
        raw_span=raw_span,
        normalized_span=norm_span,
        raw_row_text=val.row,
        extraction_method=extraction_method,
    )


class FinancialCellIndex:
    """Lazily populated, cached index of verified financial statement cells per authorized document."""

    def __init__(
        self,
        pages: FrozenPdfPages,
        inventory: FilingDocumentInventory | None = None,
        *,
        trusted_documents: frozenset[str] | None = None,
    ):
        self.pages = pages
        self.inventory = inventory if inventory is not None else FilingDocumentInventory.build(pages)
        self.trusted_documents = (
            trusted_documents
            if trusted_documents is not None
            else frozenset(doc for doc, rec in self.inventory.records.items() if rec.pdf_sha256 and not rec.conflicts)
        )
        self._cells_cache: dict[str, tuple[FinancialCell, ...]] = {}
        self._rejected_cache: dict[str, tuple[RejectedCell, ...]] = {}
        self._layout_text_cache: dict[tuple[str, int], str | None] = {}

    def get_layout_page_text(self, document_id: str, page_0based: int) -> str | None:
        """Return coordinate-reconstructed PDFium page text (cached) when original PDF is available."""
        key = (document_id, page_0based)
        if key in self._layout_text_cache:
            return self._layout_text_cache[key]
        rec = self.inventory.get(document_id)
        if self.pages.pdf_directory is not None and rec is not None and rec.pdf_sha256:
            rebuilt = reconstruct_pdfium_rows(self.pages.pdf_directory / f"{document_id}.pdf", page_0based, rec.pdf_sha256)
            self._layout_text_cache[key] = rebuilt
            return rebuilt
        self._layout_text_cache[key] = None
        return None

    def _index_document(self, document_id: str) -> None:
        if document_id in self._cells_cache:
            return
        rec = self.inventory.get(document_id)
        if rec is None or rec.filing_form not in {"10-K", "10-Q", "20-F", "40-F"} or rec.fiscal_year_label is None:
            self._cells_cache[document_id] = ()
            self._rejected_cache[document_id] = ()
            return
        cells: list[FinancialCell] = []
        rejected: list[RejectedCell] = []
        exact_bs = document_id in self.trusted_documents
        for pg, _kind in self.pages.statements.get(document_id, ()):
            raw_text = self.pages.get(document_id, pg) or ""
            if not raw_text.strip():
                continue
            method = "statement_columns_v2"
            parsed = parse_statement_columns(
                raw_text,
                form=rec.filing_form,
                fiscal_year=rec.fiscal_year_label,
                quarter=rec.fiscal_quarter,
                confirmed_period_end=rec.reporting_end_date,
                exact_balance_sheet=exact_bs,
            )
            # Trigger targeted secondary native PDFium reconstruction when a recognized statement
            # either extracts zero values OR is partially parsed (missing core metrics or has ambiguous rows).
            extracted_metrics = {v.metric_id for v in parsed.values}
            core_missing = (
                (_kind == PeriodKind.DURATION and not {"revenue", "cost_of_revenue", "net_income"}.issubset(extracted_metrics))
                or (_kind == PeriodKind.INSTANT and not {"total_assets", "current_net_accounts_receivable", "net_property_plant_equipment"}.issubset(extracted_metrics))
            )
            merged_values: list[tuple[StatementValue, str, str]] = [
                (v, raw_text, method) for v in parsed.values if not v.restated
            ]
            if (
                parsed.recognized
                and (not parsed.values or core_missing or parsed.ambiguous_rows)
                and self.pages.pdf_directory is not None
                and rec.pdf_sha256
            ):
                pdf_text = self.get_layout_page_text(document_id, pg)
                if pdf_text and pdf_text != raw_text:
                    retry = parse_statement_columns(
                        pdf_text,
                        form=rec.filing_form,
                        fiscal_year=rec.fiscal_year_label,
                        quarter=rec.fiscal_quarter,
                        confirmed_period_end=rec.reporting_end_date,
                        exact_balance_sheet=exact_bs,
                    )
                    if retry.values:
                        existing_keys = {(v.metric_id, v.period): v.base_amount for v, _, _ in merged_values}
                        for rv in retry.values:
                            if rv.restated:
                                continue
                            rk = (rv.metric_id, rv.period)
                            if rk not in existing_keys:
                                merged_values.append((rv, pdf_text, "pdfium_statement_columns_v2"))
                                existing_keys[rk] = rv.base_amount
                            elif existing_keys[rk] != rv.base_amount:
                                rejected.append(
                                    RejectedCell(
                                        document_id=document_id,
                                        page_0based=pg,
                                        metric_id=rv.metric_id,
                                        row_index=rv.row_index or 0,
                                        reason="secondary_extraction_value_conflict",
                                    )
                                )
            for val, src_text, src_method in merged_values:
                cells.append(
                    _cell_from_statement_value(
                        val,
                        document_id=document_id,
                        pdf_sha256=rec.pdf_sha256,
                        page_0based=pg,
                        raw_page_text=src_text,
                        extraction_method=src_method,
                    )
                )
            for amb in parsed.ambiguous_rows:
                rejected.append(
                    RejectedCell(
                        document_id=document_id,
                        page_0based=pg,
                        metric_id=amb.metric_id,
                        row_index=amb.row_index,
                        reason=amb.reason,
                    )
                )
        self._cells_cache[document_id] = tuple(cells)
        self._rejected_cache[document_id] = tuple(rejected)

    def cells_for_document(self, document_id: str) -> tuple[FinancialCell, ...]:
        self._index_document(document_id)
        return self._cells_cache[document_id]

    def rejected_for_document(self, document_id: str) -> tuple[RejectedCell, ...]:
        self._index_document(document_id)
        return self._rejected_cache[document_id]

    def lookup(
        self,
        metric_id: str,
        *,
        period: str | None = None,
        documents: Sequence[str] | None = None,
        statement_family: StatementFamily | None = None,
        prefer_attributable: bool = False,
    ) -> tuple[FinancialCell, ...]:
        """Lookup verified financial cells matching canonical metric, period, document scope, and statement family."""
        target_docs = tuple(documents) if documents is not None else tuple(sorted(self.inventory.records))
        if metric_id == "net_income" and prefer_attributable:
            candidates_order = ("net_income_attributable", "net_income")
        else:
            candidates_order = _METRIC_EQUIVALENTS.get(metric_id, (metric_id,))

        matched: list[tuple[int, int, FinancialCell]] = []
        for doc_rank, doc_id in enumerate(target_docs):
            for cell in self.cells_for_document(doc_id):
                if cell.canonical_metric not in candidates_order:
                    continue
                if period is not None and cell.fiscal_period != period:
                    continue
                if statement_family is not None and cell.statement_family != statement_family:
                    continue
                metric_rank = candidates_order.index(cell.canonical_metric)
                matched.append((metric_rank, doc_rank, cell))
        _natural_income_metrics = {
            "net_income", "net_income_attributable", "revenue", "cost_of_revenue", "gross_profit",
            "operating_income", "pretax_income", "income_tax_expense", "interest_expense", "sga", "rd",
        }
        matched.sort(
            key=lambda item: (
                item[0],
                item[1],
                (
                    0 if item[2].statement_family == "income_statement" else (2 if item[2].statement_family == "cash_flow_statement" else 1)
                )
                if statement_family is None and metric_id in _natural_income_metrics
                else 0,
                0 if "consolidated" in item[2].table_title.casefold() else 1,
                -item[2].page_0based,
                item[2].row_index,
            )
        )
        return tuple(item[2] for item in matched)
