"""M1.3 regression tests for compound financial formulas, exclusions, and sign conventions."""

from __future__ import annotations

from decimal import Decimal

import pytest

from src.agent.complexity_router import ComplexityRouter
from src.agent.specialist_graph import SpecialistResearchGraph
from src.decision.company_catalog import CompanyCatalog
from src.decision.evidence_coverage import EvidenceCoverageAnalyzer
from src.decision.requirement_extractor import EvidenceRequirementExtractor
from src.decision.statement_columns import parse_statement_columns
from src.research.corpus_map import CorpusMap
from src.verification.atomic_claim_verifier import AtomicClaimVerifier
from src.verification.models import (
    CalculationOperand,
    CalculationOperation,
    CalculationRequest,
    ResponseDisposition,
)
from src.verification.numerical_verifier import NumericalOperationVerifier
from src.verification.response_policy import verify_and_release


_AWK_IS = """
Consolidated Statements of Operations
(In millions, except per share data)
For the Years Ended December 31,
2021 2020 2019
Operating revenues $ 3,930 $ 3,777 $ 3,610
Depreciation and amortization 636 604 582
Operating income 1,196 1,248 1,180
Net income $ 1,263 $ 709 $ 621
""".strip()

_AWK_CF = """
Consolidated Statements of Cash Flows
(In millions)
For the Years Ended December 31,
2021 2020 2019
Net income $ 1,263 $ 709 $ 621
Depreciation and amortization 636 604 582
Capital expenditures (1,764) (1,822) (1,654)
Dividends paid (430) (389) (356)
""".strip()

_NETFLIX_IS = """
Consolidated Statements of Operations
(in thousands, except per share data)
Year Ended December 31,
2015 2014 2013
Revenues $ 6,779,511 $ 5,504,656 $ 4,374,562
Cost of revenues 4,591,476 3,752,760 3,117,203
Operating income 305,826 402,648 228,347
Net income $ 122,641 $ 266,799 $ 112,403
""".strip()

_NETFLIX_CF = """
Consolidated Statements of Cash Flows
(in thousands)
Year Ended December 31,
2015 2014 2013
Net income $ 122,641 $ 266,799 $ 112,403
Amortization of streaming content assets 3,405,382 2,656,279 2,121,981
Amortization of DVD content assets 79,380 71,491 71,325
Depreciation and amortization of property, equipment and intangibles 62,283 54,028 48,374
Purchases of property and equipment (91,248) (69,726) (54,143)
""".strip()

_PEPSI_IS = """
Consolidated Statement of Income
(in millions except per share amounts)
Fiscal years ended
2022 2021 2020
Net Revenue $ 86,392 $ 79,474 $ 70,372
Cost of sales 40,576 37,075 31,797
Operating Profit 11,512 11,162 10,080
Net Income $ 8,978 $ 7,679 $ 7,175
""".strip()

_PEPSI_CF = """
Consolidated Statement of Cash Flows
(in millions)
Fiscal years ended
2022 2021 2020
Net income $ 8,978 $ 7,679 $ 7,175
Depreciation and amortization 2,763 2,710 2,548
Operating lease right-of-use asset amortization 517 505 478
Capital spending (5,207) (4,625) (4,240)
""".strip()

_3M_CF = """
Consolidated Statement of Cash Flows
(Millions)
Years ended December 31
2018 2017 2016
Net cash provided by operating activities $ 6,439 $ 6,240 $ 6,662
Purchases of property, plant and equipment (PP&E) (1,577) (1,373) (1,420)
Dividends paid to shareholders (3,193) (2,803) (2,678)
""".strip()

_AMCOR_BS = """
Consolidated Balance Sheets
(in millions)
As of June 30,
2020 2019
Current assets:
Cash and cash equivalents $ 742.6 $ 601.6
Trade receivables, net 1,615.9 1,864.3
Total current assets 4,534.7 4,850.0
Total assets $ 16,442.1 $ 17,165.3
Total current liabilities 3,973.6 4,400.0
Total liabilities 11,755.0 11,512.0
Total liabilities and shareholders' equity $ 16,442.1 $ 17,165.3
""".strip()

_MSFT_IS = """
INCOME STATEMENTS
(In millions, except per share amounts)
Year Ended June 30,
2016 2015 2014
Total revenue $ 85,320 $ 93,580 $ 86,833
Total cost of revenue 32,780 33,038 27,078
Operating income 20,182 18,161 27,759
Net income $ 16,798 $ 12,193 $ 22,074
""".strip()


class _StubStatementRetriever:
    def __init__(self, chunks: list[dict], pages: dict[tuple[str, int], str]):
        self._chunks = chunks
        self._pages = pages
        self.trusted_statement_documents = frozenset(doc for doc, _ in pages)
        self.statement_document_ids = self.trusted_statement_documents

    def retrieve(self, query: str, top_k: int = 10, **filters):
        doc_ids = set(filters.get("document_ids") or ())
        selected = [c for c in self._chunks if not doc_ids or c["document_id"] in doc_ids]
        return selected[:top_k]

    def retrieve_statement_candidates(self, document_ids, kind, *, top_k: int):
        doc_ids = set(document_ids)
        return [c for c in self._chunks if c["document_id"] in doc_ids][:top_k]

    def get_source_page(self, document: str, page: int) -> str | None:
        return self._pages.get((document, page))

    def get_page_chunks(self, document: str, page: int) -> list[dict]:
        return [c for c in self._chunks if c["document_id"] == document and c["page_number"] == page]

    def get_document_sha256(self, document: str) -> str:
        return "sha256:" + "a" * 64


def _chunk(
    *,
    chunk_id: str,
    doc_name: str,
    company: str,
    ticker: str,
    year: int,
    page: int,
    text: str,
) -> dict:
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


def _graph_for(chunks: list[dict], pages: dict[tuple[str, int], str]) -> SpecialistResearchGraph:
    retriever = _StubStatementRetriever(chunks, pages)
    router = ComplexityRouter(CorpusMap.from_chunks(chunks))
    return SpecialistResearchGraph(router=router, retriever=retriever)


def test_unadjusted_ebitda_end_to_end_verifies_sum_from_is_and_cf():
    doc = "AMERICANWATERWORKS_2021_10K"
    chunks = [
        _chunk(chunk_id="awk-is", doc_name=doc, company="American Water Works", ticker="AWK", year=2021, page=85, text=_AWK_IS),
        _chunk(chunk_id="awk-cf", doc_name=doc, company="American Water Works", ticker="AWK", year=2021, page=87, text=_AWK_CF),
    ]
    graph = _graph_for(chunks, {(doc, 85): _AWK_IS, (doc, 87): _AWK_CF})
    question = (
        "Basing your judgments off of the cash flow statement and the income statement, "
        "what is American Water Works's FY2021 unadjusted operating income + depreciation "
        "and amortization from the cash flow statement (unadjusted EBITDA) in USD millions?"
    )
    result = graph.run(question)
    assert result.status == "VERIFIED", result.answer
    assert "USD 1,832 million" in result.answer
    assert len(result.calculations) == 1
    assert result.calculations[0].operation == "unadjusted_ebitda"
    assert result.calculations[0].result == Decimal("1832000000.00")


def test_ebitda_margin_netflix_ignores_content_amortization():
    doc = "NETFLIX_2015_10K"
    chunks = [
        _chunk(chunk_id="nflx-is", doc_name=doc, company="Netflix", ticker="NFLX", year=2015, page=39, text=_NETFLIX_IS),
        _chunk(chunk_id="nflx-cf", doc_name=doc, company="Netflix", ticker="NFLX", year=2015, page=41, text=_NETFLIX_CF),
    ]
    graph = _graph_for(chunks, {(doc, 39): _NETFLIX_IS, (doc, 41): _NETFLIX_CF})
    question = (
        "What is the FY2015 unadjusted EBITDA % margin for Netflix? "
        "Calculate unadjusted EBITDA using unadjusted operating income and D&A (from cash flow statement)."
    )
    result = graph.run(question)
    assert result.status == "VERIFIED", result.answer
    assert "5.43%" in result.answer
    assert result.calculations[0].operation == "ebitda_margin"
    assert result.calculations[0].result == Decimal("5.43")


def test_ebitda_margin_and_less_capex_pepsico():
    doc = "PEPSICO_2022_10K"
    chunks = [
        _chunk(chunk_id="pep-is", doc_name=doc, company="PepsiCo", ticker="PEP", year=2022, page=61, text=_PEPSI_IS),
        _chunk(chunk_id="pep-cf", doc_name=doc, company="PepsiCo", ticker="PEP", year=2022, page=63, text=_PEPSI_CF),
    ]
    graph = _graph_for(chunks, {(doc, 61): _PEPSI_IS, (doc, 63): _PEPSI_CF})

    margin_q = (
        "What is the FY2022 unadjusted EBITDA % margin for PepsiCo? "
        "Calculate unadjusted EBITDA using unadjusted operating income and D&A (from cash flow statement)."
    )
    margin_res = graph.run(margin_q)
    assert margin_res.status == "VERIFIED", margin_res.answer
    assert "16.52%" in margin_res.answer

    less_capex_q = (
        "What is the FY2022 unadjusted EBITDA less capex for PepsiCo? "
        "Define unadjusted EBITDA as unadjusted operating income + depreciation and amortization "
        "[from cash flow statement]. Answer in USD millions."
    )
    less_capex_res = graph.run(less_capex_q)
    assert less_capex_res.status == "VERIFIED", less_capex_res.answer
    assert "USD 9,068 million" in less_capex_res.answer
    assert less_capex_res.calculations[0].result == Decimal("9068000000.00")


def test_dividends_and_capex_positive_payout_magnitude_preserves_signed_ledger():
    awk_doc = "AMERICANWATERWORKS_2021_10K"
    awk_chunks = [
        _chunk(chunk_id="awk-cf", doc_name=awk_doc, company="American Water Works", ticker="AWK", year=2021, page=87, text=_AWK_CF),
    ]
    awk_graph = _graph_for(awk_chunks, {(awk_doc, 87): _AWK_CF})
    div_q = (
        "How much (in USD billions) did American Water Works pay out in cash dividends for FY2020? "
        "Compute or extract the answer by primarily using the details outlined in the statement of cash flows."
    )
    div_res = awk_graph.run(div_q)
    assert div_res.status == "VERIFIED", div_res.answer
    assert "USD 0.389 billion" in div_res.answer
    assert "-0.389" not in div_res.answer
    # Signed outflow remains intact in ledger facts.
    div_facts = [fact for fact in div_res.ledger_snapshot.financial_facts if fact.metric_id == "dividends"]
    assert div_facts and Decimal(div_facts[0].normalized_value) == Decimal("-389000000")

    mmm_doc = "3M_2018_10K"
    mmm_chunks = [_chunk(chunk_id="mmm-cf", doc_name=mmm_doc, company="3M", ticker="MMM", year=2018, page=59, text=_3M_CF)]
    mmm_graph = _graph_for(mmm_chunks, {(mmm_doc, 59): _3M_CF})
    mmm_res = mmm_graph.run(
        "What is the FY2018 capital expenditure amount (in USD millions) for 3M? "
        "Give a response to the question by relying on the details shown in the cash flow statement."
    )
    assert mmm_res.status == "VERIFIED", mmm_res.answer
    assert "USD 1,577 million" in mmm_res.answer

    pep_doc = "PEPSICO_2022_10K"
    pep_chunks = [_chunk(chunk_id="pep-cf", doc_name=pep_doc, company="PepsiCo", ticker="PEP", year=2022, page=63, text=_PEPSI_CF)]
    pep_graph = _graph_for(pep_chunks, {(pep_doc, 63): _PEPSI_CF})
    pep_res = pep_graph.run(
        "What is the FY2021 capital expenditure amount (in USD billions) for PepsiCo? "
        "Respond to the question by using the statement of cash flows."
    )
    assert pep_res.status == "VERIFIED", pep_res.answer
    assert "USD 4.625 billion" in pep_res.answer


def test_amcor_trade_receivables_and_microsoft_cogs_state_verb():
    amcor_doc = "AMCOR_2020_10K"
    amcor_chunks = [_chunk(chunk_id="amcr-bs", doc_name=amcor_doc, company="Amcor", ticker="AMCR", year=2020, page=49, text=_AMCOR_BS)]
    amcor_graph = _graph_for(amcor_chunks, {(amcor_doc, 49): _AMCOR_BS})
    amcor_res = amcor_graph.run(
        "What is Amcor's year end FY2020 net AR (in USD millions)? "
        "Use only the details shown within the balance sheet."
    )
    assert amcor_res.status == "VERIFIED", amcor_res.answer
    assert "USD 1,615.9 million" in amcor_res.answer

    msft_doc = "MICROSOFT_2016_10K"
    msft_chunks = [_chunk(chunk_id="msft-is", doc_name=msft_doc, company="Microsoft", ticker="MSFT", year=2016, page=51, text=_MSFT_IS)]
    msft_graph = _graph_for(msft_chunks, {(msft_doc, 51): _MSFT_IS})
    msft_res = msft_graph.run(
        "What is the FY2016 COGS for Microsoft? Please state answer in USD millions. "
        "Provide a response to the question by primarily using the statement of income."
    )
    assert msft_res.status == "VERIFIED", msft_res.answer
    assert "USD 32,780 million" in msft_res.answer


def test_missing_da_or_missing_cf_source_withholds_never_releases_operating_income_alone():
    doc = "AMERICANWATERWORKS_2021_10K"
    # Income statement ONLY (contains D&A on IS, but NO cash flow statement).
    is_only_chunks = [
        _chunk(chunk_id="awk-is", doc_name=doc, company="American Water Works", ticker="AWK", year=2021, page=85, text=_AWK_IS),
    ]
    graph = _graph_for(is_only_chunks, {(doc, 85): _AWK_IS})
    question = (
        "What is American Water Works's FY2021 unadjusted operating income + depreciation "
        "and amortization from the cash flow statement (unadjusted EBITDA) in USD millions?"
    )
    res = graph.run(question)
    assert res.status == "ABSTAIN"
    assert "1,196" not in res.answer
    assert res.coverage is not None
    da_finding = next(f for f in res.coverage.findings if f.metric_id == "depreciation_and_amortization")
    assert da_finding.missing_reason == "cash_flow_statement_source_missing"


def test_missing_revenue_denominator_and_wrong_period_withhold():
    pepsi_no_rev = _PEPSI_IS.replace("Net Revenue $ 86,392 $ 79,474 $ 70,372\n", "")
    doc = "PEPSICO_2022_10K"
    chunks = [
        _chunk(chunk_id="pep-is", doc_name=doc, company="PepsiCo", ticker="PEP", year=2022, page=61, text=pepsi_no_rev),
        _chunk(chunk_id="pep-cf", doc_name=doc, company="PepsiCo", ticker="PEP", year=2022, page=63, text=_PEPSI_CF),
    ]
    graph = _graph_for(chunks, {(doc, 61): pepsi_no_rev, (doc, 63): _PEPSI_CF})
    res = graph.run(
        "What is the FY2022 unadjusted EBITDA % margin for PepsiCo? "
        "Calculate unadjusted EBITDA using unadjusted operating income and D&A (from cash flow statement)."
    )
    assert res.status == "ABSTAIN"
    assert "11,512" not in res.answer


def test_duplicate_conflicting_da_rows_withhold():
    conflicting_cf = _PEPSI_CF + "\nDepreciation and amortization 3,100 3,000 2,900"
    parsed = parse_statement_columns(conflicting_cf, form="10-K", fiscal_year=2022)
    assert parsed.recognized
    assert not any(v.metric_id == "depreciation_and_amortization" for v in parsed.values)
    assert any(row.metric_id == "depreciation_and_amortization" for row in parsed.ambiguous_rows)


def test_requested_exclusions_amcor_withheld_never_releases_gaap_revenue():
    doc = "AMCOR_2023_10K"
    amcor_is = """
    Consolidated Statements of Income
    (in millions)
    Years ended June 30,
    2023 2022 2021
    Net sales $ 14,694 $ 14,544 $ 12,861
    Operating income 1,500 1,400 1,200
    """.strip()
    chunks = [_chunk(chunk_id="amcr-is", doc_name=doc, company="Amcor", ticker="AMCR", year=2023, page=50, text=amcor_is)]
    extractor = EvidenceRequirementExtractor.from_document_rows(chunks)
    graph = _graph_for(chunks, {(doc, 50): amcor_is})

    # Case 1 (Out-of-capability exclusion): undocumented custom rebates -> extractor & graph BOTH UNSUPPORTED, never GAAP 14,694
    q_unsupported = (
        "How much was the Real change in Sales for AMCOR in FY 2023 vs FY 2022, "
        "if we exclude undocumented customer rebates and custom marketing spend?"
    )
    req_unsup = extractor.extract(q_unsupported)
    assert req_unsup.requested_exclusions
    assert not req_unsup.supported
    assert "requested_exclusions_not_supported" in req_unsup.unsupported_reasons
    res_unsup = graph.run(q_unsupported)
    assert res_unsup.status == "UNSUPPORTED"
    assert "14,694" not in res_unsup.answer

    # Case 2 (Supported exclusion capability, missing reconciliation bridge table):
    # extractor & graph agree it is a supported M14 bridge operation -> ABSTAIN (never releases GAAP 14,694)
    q_bridge = (
        "How much was the Real change in Sales for AMCOR in FY 2023 vs FY 2022, "
        "if we exclude the impact of FX movement, passthrough costs and one-off items?"
    )
    req_bridge = extractor.extract(q_bridge)
    assert req_bridge.requested_exclusions
    assert req_bridge.supported
    res_missing = graph.run(q_bridge)
    assert res_missing.status == "ABSTAIN"
    assert "14,694" not in res_missing.answer

    # Case 3 (Supported exclusion capability WITH complete reconciliation bridge table): VERIFIED with Decimal result & citations
    bridge_doc = "AMCOR_2023Q4_EARNINGS"
    amcor_bridge = """\
Components of Fiscal 2023 Net Sales growth
                                        Three Months Ended June 30                  Twelve Months Ended June 30
 ($ million)                        Flexibles   Rigid Packaging   Total         Flexibles   Rigid Packaging   Total
 Net sales fiscal year 2023             2,777               897   3,673            11,154             3,540  14,694
 Net sales fiscal year 2022             2,967               942   3,909            11,151             3,393  14,544
 Reported Growth %                        (6)               (5)     (6)                 —                 4       1
 FX %                                       1               (1)       —               (4)               (1)     (3)
 Constant Currency Growth %               (7)               (4)     (6)                 4                 5       4
 Raw Material Pass Through %                1                 —       1                 5                 8       5
 Items affecting comparability %          (3)                 —     (2)               (2)                 —     (1)
 Comparable Constant Currency             (5)               (4)     (5)                 1               (3)       —
 Growth %
"""
    bridge_chunks = [
        *chunks,
        _chunk(chunk_id="amcr-bridge", doc_name=bridge_doc, company="Amcor", ticker="AMCR", year=2023, page=9, text=amcor_bridge),
    ]
    graph_full = _graph_for(bridge_chunks, {(doc, 50): amcor_is, (bridge_doc, 9): amcor_bridge})
    res_full = graph_full.run(q_bridge)
    assert res_full.status == "VERIFIED"
    assert "0%" in res_full.answer
    assert "14,694" not in res_full.answer


def test_adjusted_ebitda_is_not_treated_as_unadjusted_ebitda():
    extractor = EvidenceRequirementExtractor(CompanyCatalog())
    req = extractor.extract("What was Apple's FY2022 adjusted EBITDA in USD millions?")
    assert not any(op.operation == "unadjusted_ebitda" for op in req.operations)


def test_tampered_ebitda_arithmetic_rejected_by_verifier():
    verifier = NumericalOperationVerifier()
    bad_ebitda = verifier.verify(CalculationRequest(
        operation=CalculationOperation.UNADJUSTED_EBITDA,
        operands=(
            CalculationOperand(value=Decimal("1196000000"), currency="USD", scale="unit"),
            CalculationOperand(value=Decimal("636000000"), currency="USD", scale="unit"),
        ),
        reported_value=Decimal("1833"),
        reported_currency="USD",
        reported_scale="million",
        reported_kind="amount",
    ))
    assert not bad_ebitda.passed
    assert bad_ebitda.status == "mismatch"

    bad_margin = verifier.verify(CalculationRequest(
        operation=CalculationOperation.EBITDA_MARGIN,
        operands=(
            CalculationOperand(value=Decimal("305826000"), currency="USD", scale="unit"),
            CalculationOperand(value=Decimal("62283000"), currency="USD", scale="unit"),
            CalculationOperand(value=Decimal("6779511000"), currency="USD", scale="unit"),
        ),
        reported_value=Decimal("5.50"),
        reported_kind="percent",
    ))
    assert not bad_margin.passed
    assert bad_margin.status == "mismatch"
