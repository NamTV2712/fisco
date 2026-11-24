"""M4.2 tests: full-precision single-stage rounding, inventory turnover, split-line headers, FY20/FY21, and strict EBITDA basis."""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from typing import Any

from src.agent.complexity_router import ComplexityRouter
from src.agent.specialist_graph import SpecialistResearchGraph
from src.decision.requirement_extractor import EvidenceRequirementExtractor
from src.decision.statement_columns import parse_statement_columns
from src.ingestion.period_identity import period_mentions
from src.research.corpus_map import CorpusMap
from src.verification.atomic_claim_verifier import AtomicClaimVerifier


class _StubRetriever:
    supports_concurrent_retrieval = False

    def __init__(self, chunks: list[dict[str, Any]], pages: dict[tuple[str, int], str]):
        self._chunks = chunks
        self._pages = pages
        self.statement_document_ids = frozenset(c["doc_name"] for c in chunks)
        self.trusted_statement_documents = self.statement_document_ids

    def retrieve(self, query: str, top_k: int = 8, filters: dict[str, Any] | None = None, **kwargs: Any):
        doc_filter = (filters or {}).get("doc_name")
        docs = set(doc_filter) if isinstance(doc_filter, (list, set, tuple)) else ({doc_filter} if doc_filter else None)
        return [c for c in self._chunks if docs is None or c["doc_name"] in docs][:top_k]

    def retrieve_statement_candidates(self, document_ids: tuple[str, ...], *, query: str, metric_id: str | None = None):
        return [c for c in self._chunks if c["doc_name"] in set(document_ids)]

    def get_source_page(self, document_id: str, page_number: int) -> str | None:
        return self._pages.get((document_id, page_number))


def _chunk(doc: str, company: str, ticker: str, year: str, page: int, text: str) -> dict[str, Any]:
    return {
        "chunk_id": f"{doc}-p{page}",
        "document_id": doc,
        "doc_name": doc,
        "company": company,
        "ticker": ticker,
        "doc_type": "10-K",
        "reporting_periods": [year],
        "page_number": page,
        "section": "financial_statements",
        "source_url": f"https://www.sec.gov/Archives/edgar/data/1/{doc}.pdf",
        "text": text,
    }


def _graph(chunks: list[dict[str, Any]], pages: dict[tuple[str, int], str]) -> SpecialistResearchGraph:
    router = ComplexityRouter(CorpusMap.from_chunks(chunks))
    return SpecialistResearchGraph(router=router, retriever=_StubRetriever(chunks, pages))


def test_single_stage_rounding_respects_requested_decimal_places_en_and_vi():
    ext = EvidenceRequirementExtractor()
    assert ext.extract("What is the 3-year average? Round to one decimal place.").requested_decimal_places == 1
    assert ext.extract("Tính tỷ lệ trung bình, làm tròn đến 1 chữ số thập phân.").requested_decimal_places == 1
    assert ext.extract("Round your answer to two decimal places.").requested_decimal_places == 2

    # MGM 3-year CapEx/Revenue = 7.87% -> rounded once to 1 decimal place = 7.9%
    inc = """MGM Resorts International
Consolidated Statements of Operations
(In millions)
Years Ended December 31,
2020 2019 2018
Net revenues $ 5,162 $ 12,899 $ 11,763
"""
    cf = """MGM Resorts International
Consolidated Statements of Cash Flows
(In millions)
Years Ended December 31,
2020 2019 2018
Capital expenditures $ (271) $ (739) $ (1,488)
"""
    chunks = [
        _chunk("MGM_2020_10K", "MGM Resorts International", "MGM", "2020", 1, inc),
        _chunk("MGM_2020_10K", "MGM Resorts International", "MGM", "2020", 2, cf),
    ]
    pages = {("MGM_2020_10K", 1): inc, ("MGM_2020_10K", 2): cf}
    res = _graph(chunks, pages).run(
        "What is the FY2018 - FY2020 3 year average of capex as a % of revenue for MGM Resorts? "
        "Answer in units of percents and round to one decimal place."
    )
    assert res.status == "VERIFIED"
    assert "7.9%" in res.answer
    assert "7.87%" not in res.answer


def test_inventory_turnover_nike_and_second_issuer_plus_controls():
    # Issuer 1: Nike FY2021 (24576 / mean(7367, 6854) = 3.456297 -> 3.46)
    nike_inc = """NIKE, INC.
CONSOLIDATED STATEMENTS OF INCOME
YEAR ENDED MAY 31,
(In millions)
2021 2020 2019
Revenues $ 44,538 $ 37,403 $ 39,117
Cost of sales 24,576 21,162 21,643
"""
    nike_bs = """NIKE, INC.
CONSOLIDATED BALANCE SHEETS
MAY 31,
(In millions)
2021 2020
ASSETS
Current assets:
Cash and equivalents $ 9,889 $ 8,348
Inventories 6,854 7,367
Total current assets 26,291 20,556
Total assets 37,740 31,342
"""
    chunks = [
        _chunk("NIKE_2021_10K", "Nike", "NKE", "2021", 58, nike_inc),
        _chunk("NIKE_2021_10K", "Nike", "NKE", "2021", 60, nike_bs),
    ]
    pages = {("NIKE_2021_10K", 58): nike_inc, ("NIKE_2021_10K", 60): nike_bs}
    res = _graph(chunks, pages).run(
        "What is the FY2021 inventory turnover ratio for Nike? "
        "Inventory turnover ratio is defined as: (FY2021 COGS) / (average inventory between FY2020 and FY2021). "
        "Round your answer to two decimal places."
    )
    assert res.status == "VERIFIED"
    assert "3.46" in res.answer

    # Issuer 2: Acme Retail FY2024 (1000 / mean(200, 300) = 4.00)
    acme_inc = """ACME RETAIL CORP
Consolidated Statements of Income
Years Ended December 31,
(In millions)
2024 2023
Revenues $ 2,000 $ 1,800
Cost of goods sold 1,000 900
"""
    acme_bs = """ACME RETAIL CORP
Consolidated Balance Sheets
December 31,
(In millions)
2024 2023
Current assets
Cash and cash equivalents $ 400 $ 350
Inventories 300 200
Total current assets 700 550
Total assets 1,500 1,300
"""
    chunks2 = [
        _chunk("ACME_2024_10K", "Acme Retail Corp", "ACMR", "2024", 1, acme_inc),
        _chunk("ACME_2024_10K", "Acme Retail Corp", "ACMR", "2024", 2, acme_bs),
    ]
    pages2 = {("ACME_2024_10K", 1): acme_inc, ("ACME_2024_10K", 2): acme_bs}
    res2 = _graph(chunks2, pages2).run("What was Acme Retail Corp's FY2024 inventory turnover ratio?")
    assert res2.status == "VERIFIED"
    assert "4.00" in res2.answer

    # Control 1: zero average inventory MUST withhold!
    zero_bs = acme_bs.replace("Inventories 300 200", "Inventories 0 0")
    res_zero = _graph(
        [_chunk("ACME_2024_10K", "Acme Retail Corp", "ACMR", "2024", 1, acme_inc),
         _chunk("ACME_2024_10K", "Acme Retail Corp", "ACMR", "2024", 2, zero_bs)],
        {("ACME_2024_10K", 1): acme_inc, ("ACME_2024_10K", 2): zero_bs},
    ).run("What was Acme Retail Corp's FY2024 inventory turnover ratio?")
    assert res_zero.status != "VERIFIED"

    # Control 2: missing opening inventory (wrong period) MUST withhold!
    res_wrong = _graph(chunks2, pages2).run("What was Acme Retail Corp's FY2023 inventory turnover ratio?")
    assert res_wrong.status != "VERIFIED"


def test_split_line_balance_sheet_headers_mgm_and_second_issuer():
    mgm_split = """MGM
RESORTS
INTERNATIONAL
AND
SUBSIDIARIES
CONSOLIDATED
BALANCE
SHEETS
(In thousands, except share data)
December
31,
2018
2017
ASSETS
Current
assets
Cash and cash equivalents $ 1,526,762 $ 1,499,995
Total current assets 2,526,778 2,376,355
LIABILITIES
AND
STOCKHOLDERS'
EQUITY
Current
liabilities
Accounts payable 303,000 264,000
Total current liabilities 2,948,882 3,138,297
"""
    parsed = parse_statement_columns(
        mgm_split, form="10-K", fiscal_year=2018, exact_balance_sheet=True,
    )
    assert parsed.recognized is True
    ap_2018 = [v for v in parsed.values if v.metric_id == "accounts_payable" and v.period == "FY2018"]
    assert len(ap_2018) == 1
    assert ap_2018[0].base_amount == Decimal("303000000")

    # Second issuer with split title and split years
    second_split = """BETA
HOLDINGS
INC.
CONSOLIDATED
BALANCE
SHEETS
(In millions)
December 31,
2023
2022
Current assets
Cash and cash equivalents $ 120 $ 100
Total current assets 500 450
Total assets 1,200 1,100
LIABILITIES
AND
STOCKHOLDERS'
EQUITY
Current liabilities
Accounts payable 88 74
Total current liabilities 200 180
"""
    parsed2 = parse_statement_columns(
        second_split, form="10-K", fiscal_year=2023, exact_balance_sheet=True,
    )
    ap_2023 = [v for v in parsed2.values if v.metric_id == "accounts_payable" and v.period == "FY2023"]
    assert len(ap_2023) == 1
    assert ap_2023[0].base_amount == Decimal("88000000")

    # Non-registrant Exhibit 99.3 unconsolidated affiliate statement must be excluded as nonregistrant_scope!
    exhibit_99 = """Exhibit
99.3
CITYCENTER HOLDINGS, LLC
CONSOLIDATED
BALANCE
SHEETS
(In thousands)
December 31,
2018
2017
LIABILITIES
Accounts payable 25,758 19,000
"""
    ex_parsed = parse_statement_columns(exhibit_99, form="10-K", fiscal_year=2018, exact_balance_sheet=True)
    assert ex_parsed.values == ()
    assert any(r.reason == "nonregistrant_scope" for r in ex_parsed.ambiguous_rows)


def test_abbreviated_fy20_fy21_resolution_and_century_guard():
    mentions = period_mentions("Did Pfizer grow its PPNE between FY20 and FY21?")
    assert [m.label for m in mentions] == ["FY2020", "FY2021"]
    # Bare 2-digit numbers must NOT be treated as fiscal years; ambiguous century FY85 must not guess.
    assert period_mentions("Revenue grew 20 percent over 21 stores.") == ()
    assert period_mentions("Compare FY85 and FY86.") == ()


def test_strict_ebitda_basis_rejects_bare_and_adjusted_ebitda_without_reconciliation():
    ext = EvidenceRequirementExtractor()
    # Adjusted non-GAAP EBITDA -> UNSUPPORTED (never silently route to unadjusted_ebitda!)
    adj = ext.extract("What was Amcor's Adjusted Non GAAP EBITDA for FY2023?")
    assert adj.supported is False
    assert "issuer_reported_or_adjusted_ebitda_requires_reconciliation" in adj.unsupported_reasons

    # Bare issuer-reported EBITDA without user-defined prescription -> UNSUPPORTED
    bare = ext.extract("What was PepsiCo's FY2022 EBITDA?")
    assert bare.supported is False
    assert "issuer_reported_or_adjusted_ebitda_requires_reconciliation" in bare.unsupported_reasons

    # User-defined unadjusted EBITDA -> SUPPORTED
    user_def = ext.extract(
        "What is the FY2022 unadjusted EBITDA for Apple? Define unadjusted EBITDA as operating income + D&A from cash flow statement."
    )
    assert user_def.supported is True
    assert user_def.operations[0].operation == "unadjusted_ebitda"
