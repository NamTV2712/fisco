from decimal import Decimal

from src.decision.models import EvidenceFact, QuestionRequirements
from src.decision.requirement_extractor import EvidenceRequirementExtractor
from src.generation.grounded_writer import calculation_sentence, fact_sentence
from src.ledger.models import DerivedCalculation


def _requirements(question: str) -> QuestionRequirements:
    extractor = EvidenceRequirementExtractor.from_document_rows(
        [{"ticker": "NFLX", "company": "Netflix"}]
    )
    requirements = extractor.extract(question)
    assert requirements.supported
    return requirements


def _fact(requirements: QuestionRequirements, *, scale: str, value: str) -> EvidenceFact:
    metric = requirements.metrics[0]
    entity = requirements.entities[0]
    return EvidenceFact(
        evidence_id="evidence-1",
        entity_id=entity.entity_id,
        metric_id=metric.metric_id,
        period="FY2017",
        value=value,
        numeric_value=value.replace(",", "").replace("USD ", ""),
        currency="USD",
        scale=scale,
        original_scale="thousands",
        document_id="NETFLIX_2017_10K",
    )


def test_financial_fact_is_rendered_in_the_explicitly_requested_scale() -> None:
    requirements = _requirements(
        "What were Netflix's current liabilities for FY2017 in USD millions?"
    )
    fact = _fact(requirements, scale="unit", value="USD 5,466,312,000")

    assert fact_sentence(requirements, fact) == (
        "Netflix reported current liabilities of USD 5,466.312 million for FY2017."
    )


def test_financial_fact_scale_conversion_handles_source_thousands() -> None:
    requirements = _requirements(
        "What were Netflix's current liabilities for FY2017 in USD millions?"
    )
    fact = _fact(requirements, scale="thousand", value="USD 5,466,312")

    assert fact_sentence(requirements, fact) == (
        "Netflix reported current liabilities of USD 5,466.312 million for FY2017."
    )


def test_financial_fact_keeps_base_units_when_question_does_not_request_a_scale() -> None:
    requirements = _requirements(
        "What were Netflix's current liabilities for FY2017?"
    )
    fact = _fact(requirements, scale="unit", value="USD 5,466,312,000")

    assert requirements.requested_scale is None
    assert "requested_scale" not in requirements.model_dump()
    assert fact_sentence(requirements, fact) == (
        "Netflix reported current liabilities of USD 5,466,312,000 for FY2017."
    )


def test_calculation_result_is_rendered_in_the_requested_scale() -> None:
    requirements = QuestionRequirements(
        question="What was the difference in USD millions?",
        requested_currency="USD",
        requested_scale="million",
    )
    calculation = DerivedCalculation.create(
        request_id="request-1",
        operation="difference",
        formula="absolute(later - earlier)",
        input_evidence_ids=("evidence-1", "evidence-2"),
        normalized_inputs=("10000000000", "15466312000"),
        result=Decimal("5466312000"),
        metric_id="current_liabilities",
        company="Netflix",
        fiscal_period="FY2016 to FY2017",
        unit="USD",
        currency="USD",
        rounding_policy="exact Decimal arithmetic",
    )

    assert calculation_sentence(calculation, [1, 2], None, requirements) == (
        "The absolute current liabilities difference for Netflix was USD 5,466.312 million "
        "across FY2016 to FY2017. [Source 1] [Source 2]"
    )
