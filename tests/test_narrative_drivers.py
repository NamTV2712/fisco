from __future__ import annotations

from decimal import Decimal
from types import SimpleNamespace
from typing import Any

from src.agent.complexity_router import ComplexityRouter
from src.agent.specialist_graph import SpecialistResearchGraph
from src.decision.evidence_coverage import EvidenceCoverageAnalyzer
from src.decision.models import CoverageStatus
from src.decision.narrative_drivers import (
    CAPITAL_EXPENDITURE_DRIVERS,
    REVENUE_CHANGE_DRIVERS,
    REVENUE_GROWTH_DRIVERS,
    extract_driver_sentence,
    narrative_driver_retrieval_query,
    requested_narrative_driver_metric,
)
from src.decision.policy import EvidenceDecisionLayer
from src.decision.requirement_extractor import EvidenceRequirementExtractor
from src.generation.answer_generator import AnswerGenerationResult
from src.generation.grounded_writer import (
    ApprovedSource,
    DeterministicWriter,
    GroundedReportInput,
    OptionalProviderWriter,
    ProviderLimits,
)
from src.research.corpus_map import CorpusMap
from src.research.planner import CorpusAwarePlanner
from src.verification.atomic_claim_verifier import AtomicClaimVerifier
from src.verification.models import ClaimStatus, ResponseDisposition


REVENUE_SENTENCE = (
    "This growth was driven primarily by a domestic same store sales increase of 3.3% "
    "and net sales of $534.3 million from new domestic and international stores."
)
CAPEX_SENTENCE = (
    "The increase in capital expenditures from fiscal 2025 to fiscal 2026 was primarily "
    "driven by our growth initiatives, including investments in new stores and hub and "
    "mega hub store expansions."
)
CPB_CAPEX_ACTUAL_SENTENCE = (
    "Capital expenditures in 2026 included network optimization for our Meals & Beverages business, "
    "information technology projects and wastewater initiatives."
)
CPB_CAPEX_PLANNED_SENTENCE = (
    "Major capital projects based on planned spend in 2027 include sustaining our infrastructure, "
    "including wastewater initiatives, and network optimization projects."
)
CPB_MEALS_SALES_DECLINE_SENTENCE = (
    "Excluding the impacts from the additional week and the divestiture of the noosa yoghurt business, "
    "sales decreased primarily due to declines in U.S. soup, V8 beverages, Canada, Pace Mexican sauces "
    "and Prego pasta sauces, partially offset by gains in Rao's."
)


class FakeRetriever:
    def __init__(self, chunks: list[dict[str, Any]]):
        self.chunks = chunks

    def retrieve(self, query: str, top_k: int = 5, **filters: Any) -> list[dict[str, Any]]:
        return self.chunks[:top_k]


def _chunk(text: str = REVENUE_SENTENCE, *, chunk_id: str = "azo-mdna-driver") -> dict[str, Any]:
    return {
        "chunk_id": chunk_id,
        "ticker": "AZO",
        "company": "AutoZone, Inc.",
        "doc_name": "AZO_2026_10-K.pdf",
        "document_id": "AZO_2026_10-K.pdf",
        "doc_type": "10-K",
        "filing_type": "10-K",
        "filing_date": "2026-10-20",
        "reporting_periods": ["FY2026"],
        "page_number": 145,
        "source_url": "https://www.sec.gov/Archives/edgar/data/866787/20260829/azo-20260829.pdf",
        "section": "management_discussion",
        "text": text,
        "score": 0.9,
    }


def test_driver_request_is_a_single_period_qualitative_requirement():
    extractor = EvidenceRequirementExtractor.from_document_rows([{"ticker": "AZO", "company": "AutoZone, Inc."}])
    question = "According to AutoZone's FY2026 MD&A, what were the drivers of its 7.4% net sales increase?"
    requirements = extractor.extract(question)

    assert requested_narrative_driver_metric(question) == REVENUE_GROWTH_DRIVERS
    assert tuple(metric.metric_id for metric in requirements.metrics) == ("revenue_growth_drivers",)
    assert requirements.periods == ("FY2026",)
    assert requirements.operations[0].operation == "explain"
    assert requirements.supported
    assert len(requirements.evidence) == 1
    assert requirements.evidence[0].quantitative is False


def test_capex_driver_question_does_not_become_a_two_year_numeric_growth_request():
    question = "What drove AutoZone's capital expenditure increase from FY2025 to FY2026?"
    requirements = EvidenceRequirementExtractor.from_document_rows([{"ticker": "AZO", "company": "AutoZone, Inc."}]).extract(question)

    assert requested_narrative_driver_metric(question) == CAPITAL_EXPENDITURE_DRIVERS
    assert requirements.periods == ("FY2026",)
    assert requirements.fiscal_year_pair is None
    assert tuple(operation.operation for operation in requirements.operations) == ("explain",)
    assert len(requirements.evidence) == 1
    assert requirements.supported
    translated = EvidenceRequirementExtractor.from_document_rows(
        [{"ticker": "AZO", "company": "AutoZone, Inc."}],
    ).extract("What reason does AutoZone give for capital spending increasing from FY2025 to FY2026?")
    assert tuple(metric.metric_id for metric in translated.metrics) == ("capital_expenditure_drivers",)
    assert translated.supported


def test_capex_project_disclosures_resolve_as_period_bound_narrative_requirements():
    extractor = EvidenceRequirementExtractor.from_document_rows(
        [{"ticker": "CPB", "company": "The Campbell's Company"}],
    )
    questions = (
        "What projects were included in The Campbell's Company's capital expenditures in 2026 according to its FY2026 10-K?",
        "What major capital projects did The Campbell's Company list as planned in its FY2026 10-K?",
    )
    for question in questions:
        requirements = extractor.extract(question)
        assert requested_narrative_driver_metric(question) == CAPITAL_EXPENDITURE_DRIVERS
        assert tuple(metric.metric_id for metric in requirements.metrics) == ("capital_expenditure_drivers",)
        assert requirements.periods == ("FY2026",)
        assert requirements.supported

    assert extract_driver_sentence(CPB_CAPEX_ACTUAL_SENTENCE, "capital_expenditure_drivers") == (
        CPB_CAPEX_ACTUAL_SENTENCE
    )
    assert extract_driver_sentence(CPB_CAPEX_PLANNED_SENTENCE, "capital_expenditure_drivers") == (
        CPB_CAPEX_PLANNED_SENTENCE
    )


def test_sales_decline_drivers_resolve_to_a_distinct_period_bound_disclosure():
    question = (
        "According to The Campbell's Company's FY2026 MD&A, what factors drove the Meals & Beverages sales decline?"
    )
    extractor = EvidenceRequirementExtractor.from_document_rows(
        [{"ticker": "CPB", "company": "The Campbell's Company"}],
    )
    requirements = extractor.extract(question)

    assert requested_narrative_driver_metric(question) == REVENUE_CHANGE_DRIVERS
    assert tuple(metric.metric_id for metric in requirements.metrics) == ("revenue_change_drivers",)
    assert requirements.periods == ("FY2026",)
    assert requirements.supported
    assert extract_driver_sentence(CPB_MEALS_SALES_DECLINE_SENTENCE, "revenue_change_drivers") == (
        CPB_MEALS_SALES_DECLINE_SENTENCE
    )


def test_corpus_aware_planner_uses_bounded_driver_query_expansion():
    chunk = _chunk()
    corpus = CorpusMap.from_chunks([chunk])
    planner = CorpusAwarePlanner(corpus)
    revenue = planner.plan(
        "According to AutoZone's FY2026 MD&A, what were the drivers of its 7.4% net sales increase?"
    ).tasks[0]
    capex = planner.plan(
        "What drove AutoZone's capital expenditure increase from FY2025 to FY2026?"
    ).tasks[0]

    assert revenue.query == "drivers of net sales increase: same store sales and new store sales"
    assert capex.query == (
        "What drove the increase in capital expenditures from fiscal 2025 to fiscal 2026? "
        "Primarily growth initiatives, new stores and store expansions"
    )
    assert revenue.target_document_ids
    assert capex.target_document_ids


def test_corpus_aware_planner_queries_period_matched_capex_project_passages():
    chunk = {
        **_chunk(CPB_CAPEX_ACTUAL_SENTENCE, chunk_id="cpb-capex-2026"),
        "ticker": "CPB",
        "company": "The Campbell's Company",
        "document_id": "CPB_FY2026_10K",
        "doc_name": "CPB_FY2026_10K",
        "page_number": 33,
    }
    plan = CorpusAwarePlanner(CorpusMap.from_chunks([chunk])).plan(
        "What projects were included in The Campbell's Company's capital expenditures in 2026 according to its FY2026 10-K?"
    )
    assert plan.tasks[0].query == (
        "What projects were included in capital expenditures in 2026? "
        "Network optimization, information technology, wastewater initiatives and infrastructure"
    )

    planned = narrative_driver_retrieval_query(
        "capital_expenditure_drivers",
        "What major capital projects did The Campbell's Company list as planned in its FY2026 10-K?",
    )
    assert planned == (
        "Major capital projects based on planned spend: sustaining infrastructure, wastewater initiatives "
        "and network optimization projects"
    )


def test_driver_sentence_extractor_returns_only_the_source_sentence():
    text = f"Net sales increased in fiscal 2026. {REVENUE_SENTENCE} Domestic commercial sales also increased."
    assert extract_driver_sentence(text, "revenue_growth_drivers") == REVENUE_SENTENCE
    assert extract_driver_sentence(CAPEX_SENTENCE, "capital_expenditure_drivers") == CAPEX_SENTENCE
    assert extract_driver_sentence("Capital expenditures were $1.2 billion.", "capital_expenditure_drivers") is None


def test_graph_releases_period_bound_verbatim_driver_sentence():
    chunk = _chunk()
    router = ComplexityRouter(CorpusMap.from_chunks([chunk]))
    graph = SpecialistResearchGraph(router=router, retriever=FakeRetriever([chunk]))
    question = "According to AutoZone's FY2026 MD&A, what were the drivers of its 7.4% net sales increase?"
    result = graph.run(question)

    assert result.status == "VERIFIED", result
    assert "period_scoped_narrative_disclosure" in result.route.decision.reason_codes
    assert result.answer == f"{REVENUE_SENTENCE} [Source 1]"
    assert result.coverage is not None and result.coverage.sufficient
    assert result.verification is not None
    assert result.verification.claims[0].claim_type == "qualitative"
    assert result.verification.claims[0].status == ClaimStatus.SUPPORTED


def test_driver_verifier_rejects_paraphrase_and_wrong_page_or_period():
    chunk = _chunk()
    question = "According to AutoZone's FY2026 MD&A, what were the drivers of its 7.4% net sales increase?"
    extractor = EvidenceRequirementExtractor.from_document_rows([{"ticker": "AZO", "company": "AutoZone, Inc."}])
    requirements = extractor.extract(question)
    coverage = EvidenceCoverageAnalyzer(extractor.catalog).analyze(requirements, [chunk])
    assert coverage.findings[0].status == CoverageStatus.FOUND
    approved = {**chunk, "approved_facts": coverage.findings[0].facts}
    verifier = AtomicClaimVerifier(catalog=extractor.catalog)

    exact = verifier.verify(question, f"{REVENUE_SENTENCE} [Source 1]", [approved])
    paraphrase = verifier.verify(
        question,
        f"Growth mainly came from stronger domestic same-store sales and newly opened stores. [Source 1]",
        [approved],
    )
    wrong_page = {**approved, "page_number": 146}
    wrong_period_facts = tuple(fact.model_copy(update={"period": "FY2025"}) for fact in coverage.findings[0].facts)
    wrong_period = {**approved, "approved_facts": wrong_period_facts}

    assert exact.disposition == ResponseDisposition.VERIFIED
    assert paraphrase.disposition != ResponseDisposition.VERIFIED
    assert verifier.verify(question, f"{REVENUE_SENTENCE} [Source 1]", [wrong_page]).disposition != ResponseDisposition.VERIFIED
    assert verifier.verify(question, f"{REVENUE_SENTENCE} [Source 1]", [wrong_period]).disposition != ResponseDisposition.VERIFIED


def test_capex_driver_sentence_is_eligible_evidence_only_with_page_and_period_metadata():
    question = "What drove AutoZone's capital expenditure increase from FY2025 to FY2026?"
    extractor = EvidenceRequirementExtractor.from_document_rows([{"ticker": "AZO", "company": "AutoZone, Inc."}])
    coverage = EvidenceDecisionLayer(extractor=extractor).analyzer.analyze(
        extractor.extract(question), [_chunk(CAPEX_SENTENCE, chunk_id="azo-capex-driver")],
    )
    assert coverage.sufficient
    assert coverage.findings[0].facts[0].metric_id == "capital_expenditure_drivers"
    assert coverage.findings[0].facts[0].value == CAPEX_SENTENCE


def test_capex_project_categories_are_released_as_verbatim_cited_evidence():
    chunk = {
        "chunk_id": "cpb-capex-2026",
        "ticker": "CPB",
        "company": "The Campbell's Company",
        "doc_name": "CPB_FY2026_10K",
        "document_id": "CPB_FY2026_10K",
        "doc_type": "10-K",
        "filing_type": "10-K",
        "filing_date": "2026-09-24",
        "accession_number": "0000016732-26-000026",
        "cik": 16732,
        "reporting_periods": ["FY2026"],
        "page_number": 33,
        "source_url": "https://www.sec.gov/Archives/edgar/data/16732/000001673226000026/cpb-20260802.htm",
        "section": "management_discussion",
        "text": CPB_CAPEX_ACTUAL_SENTENCE,
        "score": 0.9,
    }
    router = ComplexityRouter(CorpusMap.from_chunks([chunk]))
    graph = SpecialistResearchGraph(router=router, retriever=FakeRetriever([chunk]))
    question = "What projects were included in The Campbell's Company's capital expenditures in 2026 according to its FY2026 10-K?"
    result = graph.run(question)

    assert result.status == "VERIFIED", result
    assert "period_scoped_narrative_disclosure" in result.route.decision.reason_codes
    assert result.answer == f"{CPB_CAPEX_ACTUAL_SENTENCE} [Source 1]"
    assert result.coverage is not None and result.coverage.sufficient

    extractor = EvidenceRequirementExtractor.from_document_rows(
        [{"ticker": "CPB", "company": "The Campbell's Company"}],
    )
    no_provenance = {**chunk, "chunk_id": "no-page", "page_number": None}
    missing = EvidenceCoverageAnalyzer(extractor.catalog).analyze(extractor.extract(question), [no_provenance])
    assert not missing.sufficient


def test_planned_capex_projects_are_released_from_their_physical_pdf_page():
    chunk = {
        "chunk_id": "cpb-capex-planned-2027",
        "ticker": "CPB",
        "company": "The Campbell's Company",
        "doc_name": "CPB_FY2026_10K",
        "document_id": "CPB_FY2026_10K",
        "doc_type": "10-K",
        "filing_type": "10-K",
        "filing_date": "2026-09-24",
        "accession_number": "0000016732-26-000026",
        "cik": 16732,
        "reporting_periods": ["FY2026"],
        "page_number": 7,
        "source_url": "https://www.sec.gov/Archives/edgar/data/16732/000001673226000026/cpb-20260802.htm",
        "section": "business",
        "text": CPB_CAPEX_PLANNED_SENTENCE,
        "score": 0.9,
    }
    router = ComplexityRouter(CorpusMap.from_chunks([chunk]))
    graph = SpecialistResearchGraph(router=router, retriever=FakeRetriever([chunk]))
    question = "What major capital projects did The Campbell's Company list as planned in its FY2026 10-K?"
    result = graph.run(question)

    assert result.status == "VERIFIED", result
    assert result.answer == f"{CPB_CAPEX_PLANNED_SENTENCE} [Source 1]"
    assert result.coverage is not None and result.coverage.sufficient


def test_sales_decline_drivers_are_released_as_verbatim_cited_evidence():
    chunk = {
        "chunk_id": "cpb-meals-sales-decline-2026",
        "ticker": "CPB",
        "company": "The Campbell's Company",
        "doc_name": "CPB_FY2026_10K",
        "document_id": "CPB_FY2026_10K",
        "doc_type": "10-K",
        "filing_type": "10-K",
        "filing_date": "2026-09-24",
        "accession_number": "0000016732-26-000026",
        "cik": 16732,
        "reporting_periods": ["FY2026"],
        "page_number": 27,
        "source_url": "https://www.sec.gov/Archives/edgar/data/16732/000001673226000026/cpb-20260802.htm",
        "section": "management_discussion",
        "text": CPB_MEALS_SALES_DECLINE_SENTENCE,
        "score": 0.9,
    }
    router = ComplexityRouter(CorpusMap.from_chunks([chunk]))
    graph = SpecialistResearchGraph(router=router, retriever=FakeRetriever([chunk]))
    question = (
        "According to The Campbell's Company's FY2026 MD&A, what factors drove the Meals & Beverages sales decline?"
    )
    result = graph.run(question)

    assert result.status == "VERIFIED", result
    assert result.answer == f"{CPB_MEALS_SALES_DECLINE_SENTENCE} [Source 1]"
    assert result.coverage is not None and result.coverage.sufficient


def test_provider_paraphrase_falls_back_to_the_deterministic_source_sentence():
    question = "According to AutoZone's FY2026 MD&A, what were the drivers of its 7.4% net sales increase?"
    chunk = _chunk()
    extractor = EvidenceRequirementExtractor.from_document_rows([{"ticker": "AZO", "company": "AutoZone, Inc."}])
    requirements = extractor.extract(question)
    coverage = EvidenceDecisionLayer(extractor=extractor).analyzer.analyze(requirements, [chunk])
    fact = coverage.findings[0].facts[0]
    report = GroundedReportInput(
        requirements=requirements,
        coverage=coverage,
        sources=(ApprovedSource(
            chunk=chunk,
            records=(SimpleNamespace(document_id=chunk["doc_name"], xbrl_provenance=None),),  # type: ignore[arg-type]
            facts=(fact,),
        ),),
        calculations=(),
    )

    class FakeGenerator:
        model_id = "fixture-model"
        max_output_tokens = 64
        timeout_seconds = 1.0

        def __init__(self, answer: str):
            self.answer = answer

        def generate(self, question, evidence_chunks):
            return AnswerGenerationResult(
                answer=self.answer,
                model_id=self.model_id,
                latency_ms=1.0,
                prompt_tokens=10,
                completion_tokens=10,
                estimated_cost_usd=Decimal("0"),
            )

    limits = ProviderLimits(
        max_calls=1,
        max_input_tokens=8000,
        max_output_tokens=64,
        max_cost_usd=Decimal("1"),
        max_evidence_tokens=4096,
    )
    paraphrased = OptionalProviderWriter(
        FakeGenerator("Higher comparable sales and new locations drove the increase. [Source 1]"), limits,
    )
    accepted = OptionalProviderWriter(FakeGenerator(f"{REVENUE_SENTENCE} [Source 1]"), limits)

    assert report.sufficient
    assert report.provider_chunks()[0]["generation_mode"] == "verbatim_narrative"
    assert paraphrased.write(
        report, max_context_tokens=8000, can_attempt=lambda: True, start_attempt=lambda _: None,
    ) is None
    deterministic = DeterministicWriter().write(report)
    assert deterministic.answer == f"{REVENUE_SENTENCE} [Source 1]"
    generated = accepted.write(
        report, max_context_tokens=8000, can_attempt=lambda: True, start_attempt=lambda _: None,
    )
    assert generated is not None and generated.answer == f"{REVENUE_SENTENCE} [Source 1]"
