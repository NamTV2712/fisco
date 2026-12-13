"""Prioritize retrieved pages that contain the requested financial statement slots."""

from __future__ import annotations

import re
from collections.abc import Mapping
from datetime import date
from functools import lru_cache
from typing import Any

from src.decision.filing_tables import parse_revenue_table
from src.decision.requirement_extractor import EvidenceRequirementExtractor
from src.decision.statement_columns import parse_statement_columns, statement_report_date
from src.research.filing_inventory import FilingDocumentInventory
from src.retrieval.pdf_page_cache import FrozenPdfPages


STATEMENT_CANDIDATE_POOL = 100
StatementSlots = frozenset[tuple[str, str | None]]


class FinancialStatementRanker:
    def __init__(
        self, pages: FrozenPdfPages, extractor: EvidenceRequirementExtractor,
        *, trusted_statement_documents: frozenset[str] = frozenset(),
        inventory: FilingDocumentInventory | None = None,
    ):
        self.pages = pages
        self.extractor = extractor
        self.trusted_statement_documents = trusted_statement_documents
        self.inventory = inventory if inventory is not None else FilingDocumentInventory.build(pages)
        self.statement_pages = {(doc, page) for doc, items in pages.statements.items() for page, _ in items}
        self._slots = lru_cache(maxsize=256)(self._read_slots)

    def requirements(self, query: str) -> StatementSlots:
        return frozenset((slot.metric_id, slot.period) for slot in self.extractor.extract(query).evidence
                         if slot.quantitative)

    def _resolved_doc_period(
        self, document: str, chunk: Mapping[str, Any],
    ) -> tuple[str | None, int | None, int | None, date | None]:
        rec = self.inventory.get(document) if self.inventory is not None else None
        report_end = statement_report_date(chunk) or (rec.reporting_end_date if rec is not None else None)
        form = chunk.get("doc_type")
        if not isinstance(form, str) or not form:
            form = rec.filing_form if rec is not None else None
        periods = chunk.get("reporting_periods")
        year: int | None = None
        if isinstance(periods, (list, tuple)) and len(periods) == 1 and re.fullmatch(r"(?:19|20)\d{2}", str(periods[0])):
            year = int(periods[0])
        if rec is not None and rec.fiscal_year_label is not None:
            year = rec.fiscal_year_label if year is None or abs(rec.fiscal_year_label - year) <= 1 else year
        quarter = rec.fiscal_quarter if rec is not None else None
        return form, year, quarter, report_end

    def _read_slots(
        self, document: str, page: int, form: str, year: int, report_end: date | None,
        quarter: int | None = None,
    ) -> frozenset[tuple[str, str, bool]]:
        if (text := self.pages.get(document, page)) is None:
            return frozenset()
        if quarter is None:
            q_match = re.search(r"(?:19|20)\d{2}Q([1-4])(?:_|$)", document, re.I)
            quarter = int(q_match[1]) if q_match else None
        statement = parse_statement_columns(
            text, form=form, fiscal_year=year, quarter=quarter,
            confirmed_period_end=report_end, exact_balance_sheet=document in self.trusted_statement_documents,
        )
        if not statement.recognized:
            statement = parse_revenue_table(
                text, form=form, fiscal_year=year, declaration=self.pages.monetary_declaration(document),
            )
        return frozenset(
            (cell.metric_id, cell.period, bool(cell.table_title and "cash flow" in cell.table_title.casefold()))
            for cell in statement.values
            if not cell.restated
        )

    def matched_slots(self, chunk: Mapping[str, Any], wanted: StatementSlots) -> frozenset[tuple[str, str | None]]:
        if not wanted:
            return frozenset()
        document, page = chunk.get("doc_name"), chunk.get("page_number")
        if not isinstance(document, str) or chunk.get("document_id") != document or type(page) is not int:
            return frozenset()
        form, year, quarter, report_end = self._resolved_doc_period(document, chunk)
        if not form or year is None:
            return frozenset()
        observed = self._slots(document, page, form, year, report_end, quarter)
        return frozenset(
            (metric, period)
            for metric, period in wanted
            if any(metric == candidate and (period is None or period == observed_period)
                   for candidate, observed_period, _ in observed)
        )

    def priority(self, chunk: Mapping[str, Any], wanted: StatementSlots) -> int:
        if not wanted:
            return 0
        document, page = chunk.get("doc_name"), chunk.get("page_number")
        if not isinstance(document, str) or chunk.get("document_id") != document or type(page) is not int:
            return 0
        form, year, quarter, report_end = self._resolved_doc_period(document, chunk)
        if not form or year is None:
            return 0
        observed = self._slots(document, page, form, year, report_end, quarter)
        score = 0
        for metric, period in wanted:
            matches = [
                is_cf for candidate, observed_period, is_cf in observed
                if metric == candidate and (period is None or period == observed_period)
            ]
            if matches:
                score += 2 if (metric == "depreciation_and_amortization" and any(matches)) else 1
        return score
