"""M2.1 regression tests for working_capital and mean_annual_ratio financial tasks."""

from __future__ import annotations

from decimal import Decimal

from src.agent.complexity_router import ComplexityRouter
from src.agent.specialist_graph import SpecialistResearchGraph
from src.decision.company_catalog import CompanyCatalog
from src.decision.requirement_extractor import EvidenceRequirementExtractor
from src.research.corpus_map import CorpusMap
from src.verification.models import (
    CalculationOperand,
    CalculationOperation,
    CalculationRequest,
)
from src.verification.numerical_verifier import NumericalOperationVerifier


_AWK_BS_ASSETS = """
Consolidated Balance Sheets
(In millions)
As of December 31,
2022 2021
Current assets:
Cash and cash equivalents $ 85 $ 116
Total current assets 1,250 1,554
Total assets $ 27,787 $ 26,075
""".strip()

_AWK_BS_LIAB = """
Consolidated Balance Sheets
(In millions)
As of December 31,
2022 2021
CAPITALIZATION AND LIABILITIES
Current liabilities:
Total current liabilities $ 2,811 $ 2,410
Total capitalization and liabilities $ 27,787 $ 26,075
""".strip()

_NIKE_IS = """
Consolidated Statements of Income
(In millions, except per share data)
Year Ended May 31,
2018 2017 2016
Revenues $ 36,397 $ 34,350 $ 32,376
Cost of sales 20,441 19,038 17,405
Net income $ 1,933 $ 4,240 $ 3,760
""".strip()

_MGM_IS = """
Consolidated Statements of Operations
(In thousands, except per share data)
Years Ended December 31,
2020 2019 2018
Revenues $ 5,162,082 $ 12,899,672 $ 11,763,096
Operating income (loss) (642,434) 3,940,215 1,469,486
Net income (loss) $ (1,319,907) $ 2,214,380 $ 583,894
""".strip()

_MGM_CF = """
Consolidated Statements of Cash Flows
(In thousands)
Years Ended December 31,
2020 2019 2018
Net income (loss) $ (1,319,907) $ 2,214,380 $ 583,894
Capital expenditures, net of construction payable (270,579) (739,021) (557,491)
""".strip()


class _StubRetriever:
    def __init__(self, chunks: list[dict], pages: dict[tuple[str, int], str]):
        self._chunks = chunks
        self._pages = pages
        self.trusted_statement_documents = frozenset(doc for doc, _ in pages)
        self.statement_document_ids = self.trusted_statement_documents

    def retrieve(self, query: str, top_k: int = 10, **filters):
        doc_ids = set(filters.get("document_ids") or ())
        return [c for c in self._chunks if not doc_ids or c["document_id"] in doc_ids][:top_k]

    def retrieve_statement_candidates(self, document_ids, kind, *, top_k: int):
        doc_ids = set(document_ids)
        return [c for c in self._chunks if c["document_id"] in doc_ids][:top_k]

    def get_source_page(self, document: str, page: int) -> str | None:
        return self._pages.get((document, page))


def _chunk(chunk_id: str, doc_name: str, company: str, ticker: str, year: int, page: int, text: str) -> dict:
    return {
        "chunk_id": chunk_id,
        "document_id": doc_name,
        "doc_name": doc_name,
        "company": company,
        "ticker": ticker,
        "doc_type": "10-K",
        "filing_type": "10-K",
        "reporting_periods": [str(year)],
        "page_number": page,
        "source_url": f"https://www.sec.gov/Archives/edgar/data/1/{doc_name}.pdf",
        "text": text,
    }


def _graph(chunks: list[dict], pages: dict[tuple[str, int], str]) -> SpecialistResearchGraph:
    return SpecialistResearchGraph(
        router=ComplexityRouter(CorpusMap.from_chunks(chunks)),
        retriever=_StubRetriever(chunks, pages),
    )


def test_working_capital_two_page_balance_sheet_verifies_negative_result():
    doc = "AMERICANWATERWORKS_2022_10K"
    chunks = [
        _chunk("awk-p80", doc, "American Water Works", "AWK", 2022, 80, _AWK_BS_ASSETS),
        _chunk("awk-p81", doc, "American Water Works", "AWK", 2022, 81, _AWK_BS_LIAB),
    ]
    graph = _graph(chunks, {(doc, 80): _AWK_BS_ASSETS, (doc, 81): _AWK_BS_LIAB})
    question = "Does American Water Works have positive working capital based on FY2022 data?"
    res = graph.run(question)
    assert res.status == "VERIFIED", res.answer
    assert "USD -1,561,000,000 (negative)" in res.answer
    assert len(res.calculations) == 1
    assert res.calculations[0].operation == "working_capital"
    assert res.calculations[0].result == Decimal("-1561000000.00")


def test_working_capital_without_explicit_fiscal_period_stays_unsupported():
    extractor = EvidenceRequirementExtractor(CompanyCatalog())
    req = extractor.extract("Does Apple have positive working capital?")
    assert not req.supported
    assert "working_capital_requires_one_entity_and_period" in req.unsupported_reasons


def test_mean_annual_ratio_nike_three_year_cogs_to_revenue():
    doc = "NIKE_2018_10K"
    chunks = [_chunk("nke-p45", doc, "Nike", "NKE", 2018, 45, _NIKE_IS)]
    graph = _graph(chunks, {(doc, 45): _NIKE_IS})
    question = (
        "Basing your judgment by information plainly provided in the statement of income, "
        "what is Nike's three year average of cost of goods sold as a % of revenue from FY2016 to FY2018?"
    )
    res = graph.run(question)
    assert res.status == "VERIFIED", res.answer
    assert "55.11%" in res.answer
    assert len(res.calculations) == 1
    assert res.calculations[0].operation == "mean_annual_ratio"
    assert res.calculations[0].result == Decimal("55.11")


def test_mean_annual_ratio_mgm_three_year_capex_to_revenue():
    doc = "MGMRESORTS_2020_10K"
    chunks = [
        _chunk("mgm-p64", doc, "MGM Resorts", "MGM", 2020, 64, _MGM_IS),
        _chunk("mgm-p66", doc, "MGM Resorts", "MGM", 2020, 66, _MGM_CF),
    ]
    graph = _graph(chunks, {(doc, 64): _MGM_IS, (doc, 66): _MGM_CF})
    question = (
        "What is the FY2018 - FY2020 3 year average of capex as a % of revenue for MGM Resorts? "
        "Please utilize information provided primarily within the statement of cash flows and the statement of income."
    )
    res = graph.run(question)
    assert res.status == "VERIFIED", res.answer
    # FY2018: 557491/11763096=4.7393%, FY2019: 739021/12899672=5.7290%, FY2020: 270579/5162082=5.2417% -> mean 5.24%
    assert "5.24%" in res.answer
    assert res.calculations[0].operation == "mean_annual_ratio"


def test_mean_annual_ratio_withholds_when_one_year_missing_or_range_mismatches():
    extractor = EvidenceRequirementExtractor(CompanyCatalog())
    bad_range = extractor.extract("What is Apple's 3 year average of capex as a % of revenue from FY2018 to FY2019?")
    assert not bad_range.supported
    assert "mean_annual_ratio_period_scope_unresolved" in bad_range.unsupported_reasons

    # Missing FY2016 column causes abstention rather than averaging 2 years silently.
    two_year_is = _NIKE_IS.replace("2018 2017 2016", "2018 2017").replace(" $ 32,376", "").replace(" 17,405", "").replace(" $ 3,760", "")
    doc = "NIKE_2018_10K"
    chunks = [_chunk("nke-p45", doc, "Nike", "NKE", 2018, 45, two_year_is)]
    graph = _graph(chunks, {(doc, 45): two_year_is})
    res = graph.run("What is Nike's three year average of cost of goods sold as a % of revenue from FY2016 to FY2018?")
    assert res.status == "ABSTAIN"


def test_geographic_revenue_comparison_stays_withheld_and_verifier_catches_tampered_mean_ratio():
    extractor = EvidenceRequirementExtractor(CompanyCatalog())
    geo_rev = extractor.extract("Which geographic region had the highest revenue for Apple in FY2022?")
    assert not geo_rev.supported
    assert "geographic_revenue_scope_not_supported" in geo_rev.unsupported_reasons

    # Qualitative operating-geography question is NOT blocked by geographic_revenue_scope_not_supported.
    geo_qual = extractor.extract("What are the geographies that Apple primarily operates in as of FY2022?")
    assert "geographic_revenue_scope_not_supported" not in geo_qual.unsupported_reasons

    verifier = NumericalOperationVerifier()
    bad = verifier.verify(CalculationRequest(
        operation=CalculationOperation.MEAN_ANNUAL_RATIO,
        operands=(
            CalculationOperand(value=Decimal("100"), currency="USD", scale="million"),
            CalculationOperand(value=Decimal("1000"), currency="USD", scale="million"),
            CalculationOperand(value=Decimal("200"), currency="USD", scale="million"),
            CalculationOperand(value=Decimal("1000"), currency="USD", scale="million"),
        ),
        reported_value=Decimal("16.00"),
        reported_kind="percent",
    ))
    assert not bad.passed and bad.status == "mismatch"
