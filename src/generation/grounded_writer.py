"""Write from the same approved evidence and citation order used for release."""

from __future__ import annotations

import re
import time
from collections.abc import Callable, Mapping
from dataclasses import dataclass, replace
from decimal import Decimal, ROUND_HALF_UP
from threading import Lock
from typing import Any

from pydantic import BaseModel, ConfigDict, Field

from configs.end_to_end import GENERATOR_MAX_INPUT_TOKENS, GENERATOR_MAX_OUTPUT_TOKENS, GENERATOR_MODEL_ID
from src.decision.credit_facilities import CREDIT_FACILITY_METRICS, evaluate_credit_facility_question
from src.decision.filing_disclosures import (
    AMENDMENT_SCOPE_METRIC, BUSINESS_DISCLOSURE_METRICS, amendment_scope_sentence, business_disclosure_sentence,
    filing_amendment_scopes, filing_industry_relations, filing_segment_disclosures, segment_kind_matches, segment_signature,
)
from src.decision.shareholder_votes import SHAREHOLDER_VOTE_METRIC, match_shareholder_proposal
from src.decision.financial_formulas import COMPOUND_FORMULA_OPERATIONS, formula_statement
from src.decision.models import EvidenceCoverage, EvidenceFact, QuestionRequirements
from src.decision.narrative_drivers import NARRATIVE_DRIVER_METRICS, extract_driver_sentence
from src.generation.answer_generator import (
    AnswerGenerationResult, AnswerGenerator, GroqAnswerGenerator, build_generation_messages, estimate_max_cost_usd,
    estimate_prompt_tokens, estimate_prompt_tokens_with_margin,
)
from src.ingestion.chunker import count_tokens
from src.ingestion.company_facts import RevisionKind, RevisionPolicy
from src.ledger.models import DerivedCalculation, EvidenceRecord
from src.verification.response_policy import INSUFFICIENT_EVIDENCE_ANSWER


_SOURCE_LABEL = re.compile(r"[A-Za-z0-9_.-]{1,100}")
_SCALE_EXPONENTS = {"unit": 0, "thousand": 3, "million": 6, "billion": 9}


def _format_scaled_value(value: Decimal, source_scale: str, requested_scale: str) -> str | None:
    if (not value.is_finite() or source_scale not in _SCALE_EXPONENTS
            or requested_scale not in _SCALE_EXPONENTS):
        return None
    scaled = value.scaleb(_SCALE_EXPONENTS[source_scale] - _SCALE_EXPONENTS[requested_scale])
    rendered = format(scaled, ",f")
    return rendered.rstrip("0").rstrip(".") if "." in rendered else rendered


def _normalized_verbatim_output(text: str) -> str:
    value = text.strip()
    value = re.sub(r"^[\"'“‘]+", "", value)
    value = re.sub(r"[\"'”’]+(?=\s*\[Source\s+\d+\]\s*$)", "", value, flags=re.I)
    return " ".join(value.split()).casefold()


@dataclass(frozen=True)
class ApprovedSource:
    chunk: Mapping[str, Any]
    records: tuple[EvidenceRecord, ...]
    facts: tuple[EvidenceFact, ...]


@dataclass(frozen=True)
class GroundedReportInput:
    requirements: QuestionRequirements
    coverage: EvidenceCoverage | None
    sources: tuple[ApprovedSource, ...]
    calculations: tuple[DerivedCalculation, ...]
    revision_policy: RevisionPolicy | None = None
    deterministic_lookup: bool = False

    @property
    def verification_chunks(self) -> list[dict[str, Any]]:
        return [{**source.chunk, "approved_facts": source.facts} for source in self.sources]

    @property
    def source_numbers(self) -> dict[str, int]:
        return {source.chunk["chunk_id"]: number for number, source in enumerate(self.sources, start=1)}

    @property
    def arithmetic(self) -> set[tuple[str, str, str]]:
        return {
            (operation.operation, entity.canonical_name, metric.metric_id)
            for operation in self.requirements.operations
            if operation.operation in {"growth", "difference", "ratio", "average", "cagr"}
            for entity in self.requirements.entities
            for metric in self.requirements.metrics
            if metric.quantitative and operation.metric_id in (None, metric.metric_id)
        }

    @property
    def sufficient(self) -> bool:
        approved = {source.chunk["chunk_id"] for source in self.sources}
        return bool(self.coverage and self.coverage.sufficient and approved and all(
            any(fact.evidence_id in approved for fact in finding.facts) for finding in self.coverage.findings
        ))

    def provider_chunks(self) -> list[dict[str, Any]]:
        """Serialize approved assertions without copying arbitrary filing text."""
        result = []
        for source in self.sources:
            record = source.records[0]
            locator = record.document_id if _SOURCE_LABEL.fullmatch(record.document_id) else "filing"
            lines = []
            if record.xbrl_provenance:
                lines.append(f"Accession: {record.xbrl_provenance.accession}")
            for fact in source.facts:
                if fact.value:
                    if fact.metric_id in NARRATIVE_DRIVER_METRICS:
                        lines.append(f"Exact filing sentence: {fact.value}")
                    else:
                        lines.append(fact_sentence(self.requirements, fact).rstrip("."))
                elif fact.metric_id == "industry" and fact.value_kind == "topic":
                    lines.extend(_topic_sentences(self.requirements, fact, source).values())
            result.append({"doc_name": locator, "page_number": source.chunk.get("page_number"),
                           "text": "\n".join(lines),
                           **({"generation_mode": "verbatim_narrative"}
                              if any(fact.metric_id in NARRATIVE_DRIVER_METRICS for fact in source.facts) else {})})
        return result

    def provider_driver_answer_is_verbatim(self, answer: str) -> bool:
        expected = {
            f"{fact.value} [Source {self.source_numbers[source.chunk['chunk_id']]}]"
            for source in self.sources for fact in source.facts
            if fact.metric_id in NARRATIVE_DRIVER_METRICS and fact.value
        }
        if not expected:
            return True
        normalized = _normalized_verbatim_output(answer)
        return any(_normalized_verbatim_output(candidate) == normalized for candidate in expected)


def _topic_sentences(
    requirements: QuestionRequirements, fact: EvidenceFact, source: ApprovedSource,
) -> dict[object, str]:
    entity = next(item for item in requirements.entities if item.entity_id == fact.entity_id)
    text = source.chunk.get("text", "")
    if not isinstance(text, str):
        return {}
    company = entity.canonical_name.rstrip('.')
    if fact.metric_id == "customer_concentration":
        from src.decision.filing_bounds import filing_customer_bounds

        return {bound.signature: bound.sentence(company)
                for bound in filing_customer_bounds(text, (entity.canonical_name, entity.matched_alias))
                if bound.period == fact.period and bound.relation == fact.relation and bound.basis == fact.basis}
    if fact.metric_id == "industry":
        return {
            (industry, positive): f"{company} {'operates in' if positive else 'does not operate in'} the {industry} industry."
            for industry, positive in sorted(filing_industry_relations(text, (entity.canonical_name,)))
        }
    if fact.metric_id == AMENDMENT_SCOPE_METRIC:
        return {scope: amendment_scope_sentence(company, scope) for scope in sorted(filing_amendment_scopes(text))}
    if fact.metric_id in NARRATIVE_DRIVER_METRICS:
        sentence = extract_driver_sentence(text, fact.metric_id)
        return {sentence: sentence} if sentence and sentence == fact.value else {}
    if fact.metric_id in CREDIT_FACILITY_METRICS:
        cf_ans = evaluate_credit_facility_question(question=requirements.question, company=company, text=text)
        return {cf_ans.canonical_sentence: cf_ans.canonical_sentence} if cf_ans is not None else {}
    if fact.metric_id == SHAREHOLDER_VOTE_METRIC:
        prop = match_shareholder_proposal(question=requirements.question, company=company, text=text)
        if prop is not None:
            sent = prop.canonical_sentence(company)
            return {sent: sent}
        return {}
    if fact.metric_id not in BUSINESS_DISCLOSURE_METRICS:
        return {}
    result: dict[object, str] = {}
    for kind, names in sorted(filing_segment_disclosures(text, (entity.canonical_name, entity.matched_alias))):
        if not segment_kind_matches(requirements.question, kind, len(names)):
            continue
        issuer = entity.entity_id if kind.startswith("business:") else company
        result[segment_signature(names)] = business_disclosure_sentence(issuer, kind, names)
    return result


def fact_sentence(requirements: QuestionRequirements, fact: EvidenceFact, revision: RevisionKind | None = None) -> str:
    entity = next((item.canonical_name for item in requirements.entities if item.entity_id == fact.entity_id),
                  fact.entity_id).rstrip(".")
    if requirements.has_filing_instants:
        entity = fact.entity_id
    metric = next((item.display_name for item in requirements.metrics if item.metric_id == fact.metric_id),
                  fact.metric_id.replace("_", " "))
    period = f" for {fact.period}" if fact.period else ""
    if requirements.has_filing_instants and fact.period_identity and fact.period_identity.end:
        period = f" as of {fact.period_identity.end} ({fact.period})"
    value = fact.value
    display_decimal: Decimal | None = None
    if fact.numeric_value is not None and fact.value_kind in (None, "amount"):
        try:
            display_decimal = Decimal(fact.numeric_value)
            if (
                requirements.sign_convention == "positive_magnitude"
                and fact.metric_id in {"dividends", "capital_expenditures"}
                and display_decimal < 0
            ):
                display_decimal = abs(display_decimal)
                if requirements.requested_scale is None and fact.currency is not None:
                    rendered = format(display_decimal, ",f")
                    if "." in rendered:
                        rendered = rendered.rstrip("0").rstrip(".")
                    value = f"{fact.currency} {rendered}"
        except (ArithmeticError, ValueError):
            display_decimal = None
    if (
        requirements.requested_scale is not None
        and display_decimal is not None
        and fact.currency is not None
        and fact.value_kind in (None, "amount")
        and requirements.requested_currency in (None, fact.currency)
    ):
        try:
            scaled_value = _format_scaled_value(
                display_decimal, fact.scale or "", requirements.requested_scale,
            )
        except (ArithmeticError, ValueError):
            scaled_value = None
        if scaled_value is not None:
            value = f"{fact.currency} {scaled_value} {requirements.requested_scale}"
    basis = {
        RevisionKind.ORIGINAL: " in the original filing",
        RevisionKind.REFILED: " in a later filing with the same value",
        RevisionKind.AMENDMENT: " in the amended filing",
        RevisionKind.COMPARATIVE_REVISION: " as revised in a later comparative filing",
    }.get(revision, "")
    return f"{entity} reported {metric} of {value}{period}{basis}."


def calculation_sentence(calculation: DerivedCalculation, citations: list[int], revision: RevisionPolicy | None,
                         requirements: QuestionRequirements | None = None) -> str:
    company = (calculation.company or "The company").rstrip(".")
    value = format(calculation.result, "f")
    if "." in value:
        value = value.rstrip("0").rstrip(".")
    markers = " ".join(f"[Source {number}]" for number in citations)
    if calculation.operation == "percentage" and requirements is not None:
        from src.decision.percentages import percentage_statement

        metrics = {metric.metric_id: metric.display_name for metric in requirements.metrics}
        sentence = percentage_statement(
            company, metrics[calculation.metric_id],
            metrics[calculation.denominator_metric_id], calculation.result, calculation.fiscal_period or "",
        )
        return f"{sentence} {markers}"
    if calculation.operation in COMPOUND_FORMULA_OPERATIONS:
        metrics = {metric.metric_id: metric.display_name for metric in requirements.metrics} if requirements else {}
        sentence = formula_statement(
            operation=calculation.operation,
            company=company,
            result=calculation.result,
            period=calculation.fiscal_period or "",
            currency=calculation.currency,
            requested_scale=requirements.requested_scale if requirements is not None else None,
            decimal_places=requirements.requested_decimal_places if requirements is not None else None,
            numerator_name=metrics.get(calculation.metric_id) if calculation.operation == "mean_annual_ratio" else None,
            denominator_name=metrics.get(calculation.denominator_metric_id or "") if calculation.operation == "mean_annual_ratio" else None,
        )
        return f"{sentence} {markers}"
    basis = ""
    if revision is not None:
        basis = " using the revised filing values" if revision == RevisionPolicy.LATEST else " using the original filing values"
    metrics_map = {m.metric_id: m.display_name for m in requirements.metrics} if requirements is not None else {}
    metric = metrics_map.get(calculation.metric_id, calculation.metric_id.replace("_", " "))
    if calculation.operation == "growth":
        if getattr(requirements, "requested_decimal_places", None) is not None:
            precision = requirements.requested_decimal_places
            value = format(calculation.result.quantize(Decimal(1).scaleb(-precision), rounding=ROUND_HALF_UP), "f")
        direction = ""
        change_note = ""
        question = requirements.question if requirements else ""
        # Preserve recognized user terminology alias alongside canonical metric name (WP5 E.3)
        metric_display = metric
        if question:
            for alias_pat, alias_label in (
                (r"\bppne\b", "PPNE / PP&E"),
                (r"\bpp&e\b", "PP&E"),
                (r"\bcapex\b", "CapEx"),
                (r"\bcogs\b", "COGS"),
                (r"\bsg&a\b", "SG&A"),
            ):
                if re.search(alias_pat, question, re.I) and alias_label.casefold() not in metric_display.casefold():
                    metric_display = f"{metric_display} ({alias_label})"
                    break
        verbs = re.findall(r"\b(grow|increase|rise|decline|decrease|fall)\b", question, re.I)
        if (re.match(r"^\s*did\b", question, re.I) and len(verbs) == 1
                and not re.search(r"\b(?:not|more|less|above|below|than|at least|by|and did)\b|%", question, re.I)
                and len(calculation.normalized_inputs) == 2):
            earlier, later = map(Decimal, calculation.normalized_inputs)
            downward = verbs[0].casefold() in {"decline", "decrease", "fall"}
            direction = "Yes, " if (later < earlier if downward else later > earlier) else "No, "
            if later > earlier:
                change_note = " (positive year-over-year change)"
            elif later < earlier:
                change_note = " (negative year-over-year change)"
            else:
                change_note = " (no year-over-year change)"
        return (f"{direction}{company} {metric_display} growth was {value}%{change_note} "
                f"from {calculation.fiscal_period}{basis}. {markers}")
    unit = calculation.currency or calculation.unit or "units"
    if requirements and requirements.requested_scale and calculation.currency and calculation.unit != "%":
        scaled_value = _format_scaled_value(Decimal(value), "unit", requirements.requested_scale)
        if scaled_value is not None:
            unit = f"{calculation.currency} {scaled_value} {requirements.requested_scale}"
            value = ""
    amount = unit if not value else f"{unit} {value}"
    return f"The absolute {metric} difference for {company} was {amount} across {calculation.fiscal_period}{basis}. {markers}"


def no_answer() -> AnswerGenerationResult:
    return AnswerGenerationResult(answer=INSUFFICIENT_EVIDENCE_ANSWER, model_id="filingscope-no-answer",
                                  prompt_tokens=0, completion_tokens=0, latency_ms=0.0)


def _writer_fact_statement_rank(
    question: str,
    metric_id: str,
    source: ApprovedSource,
) -> tuple[int, int]:
    """Prefer the requested or natural primary financial statement over secondary copies (e.g. Net income on Income Statement vs Cash Flow Statement)."""
    q_low = (question or "").casefold()
    rec_title = " ".join(str(getattr(r, "table_title", None) or "") for r in source.records if getattr(r, "table_title", None))
    chunk = source.chunk
    title = " ".join(
        part for part in (
            rec_title,
            str(chunk.get("table_title") or ""),
            str(chunk.get("section") or ""),
            str(chunk.get("text") or "")[:240],
        )
        if part
    ).casefold()
    is_cf = "cash flow" in title
    is_ci = "comprehensive income" in title or "comprehensive loss" in title
    is_bs = "balance sheet" in title or "financial position" in title
    is_is = (
        ("statements of operations" in title or "statement of operations" in title
         or "statements of income" in title or "statement of income" in title
         or "statements of earnings" in title or "statement of earnings" in title)
        and not is_cf
        and not is_ci
    )
    wants_is = bool(re.search(r"\b(?:income\s+statement|statement\s+of\s+(?:operations|income|earnings))\b", q_low))
    wants_cf = bool(re.search(r"\bcash\s+flow\s+statement|statement\s+of\s+cash\s+flows\b", q_low))
    wants_bs = bool(re.search(r"\bbalance\s+sheet\b", q_low))
    income_metrics = {
        "net_income", "net_income_attributable", "revenue", "gross_profit", "operating_income",
        "cost_of_revenue", "ebit", "ebitda", "income_tax_expense", "interest_expense", "sga", "rd",
    }
    if wants_is or (metric_id in income_metrics and not wants_cf and not wants_bs):
        stmt_rank = 0 if is_is else (1 if is_ci else (3 if is_cf else 2))
    elif wants_cf:
        stmt_rank = 0 if is_cf else 2
    elif wants_bs:
        stmt_rank = 0 if is_bs else 2
    else:
        stmt_rank = 1
    page = int(getattr(source.records[0], "page", None) or chunk.get("page") or 9999) if source.records else int(chunk.get("page") or 9999)
    return (stmt_rank, page)


class DeterministicWriter:
    def write(self, report: GroundedReportInput) -> AnswerGenerationResult:
        started = time.perf_counter()
        if not report.sufficient:
            return no_answer()
        if any(operation.operation == "percentage" for operation in report.requirements.operations) and not any(
            calculation.operation == "percentage" for calculation in report.calculations
        ):
            return no_answer()
        for operation in report.requirements.operations:
            if operation.operation in COMPOUND_FORMULA_OPERATIONS and not any(
                calculation.operation == operation.operation for calculation in report.calculations
            ):
                return no_answer()
        arithmetic = report.arithmetic
        if arithmetic:
            calculated = {(item.operation, item.company, item.metric_id) for item in report.calculations}
            if not arithmetic.issubset(calculated):
                return no_answer()
        if report.calculations:
            answer = " ".join(statement for _, statement in self.calculation_entries(report))
        else:
            sources = {source.chunk["chunk_id"]: source for source in report.sources}
            numbers = report.source_numbers
            sentences = []
            for finding in report.coverage.findings:
                topics: dict[object, tuple[str, int]] = {}
                req_metric = getattr(finding, "metric_id", None) or (
                    finding.requirement_id.split(":")[1] if ":" in finding.requirement_id else ""
                )
                ordered_facts = list(finding.facts)
                if len(ordered_facts) > 1:
                    ordered_facts = sorted(
                        ordered_facts,
                        key=lambda f: _writer_fact_statement_rank(
                            report.requirements.question,
                            req_metric,
                            sources[f.evidence_id],
                        ) if f.evidence_id in sources else (9, 9999),
                    )
                for fact in ordered_facts:
                    if fact.evidence_id not in sources:
                        continue
                    source = sources[fact.evidence_id]
                    if fact.value_kind == "topic":
                        for key, statement in _topic_sentences(report.requirements, fact, source).items():
                            number = numbers[fact.evidence_id]
                            if key not in topics or number < topics[key][1]:
                                topics[key] = statement, number
                        continue
                    if not fact.value:
                        continue
                    provenance = source.records[0].xbrl_provenance if report.revision_policy is not None else None
                    revision = provenance.revision_kind if provenance else None
                    sentences.append(f"{fact_sentence(report.requirements, fact, revision)} [Source {numbers[fact.evidence_id]}]")
                    break
                if len(topics) == 1:
                    statement, number = next(iter(topics.values()))
                    sentences.append(f"{statement} [Source {number}]")
            answer = " ".join(sentences)
        if not answer:
            return no_answer()
        return AnswerGenerationResult(answer=answer, model_id="filingscope-deterministic-report-writer",
                                      prompt_tokens=0, completion_tokens=0, latency_ms=(time.perf_counter() - started) * 1000)

    @staticmethod
    def calculation_entries(report: GroundedReportInput) -> list[tuple[DerivedCalculation, str]]:
        evidence_numbers = {record.evidence_id: index for index, source in enumerate(report.sources, start=1)
                            for record in source.records}
        evidence_records = {
            record.evidence_id: record for source in report.sources for record in source.records
        }
        metric_names = {metric.metric_id: metric.display_name for metric in report.requirements.metrics}
        entries = []
        for calculation in report.calculations:
            if not all(item in evidence_numbers for item in calculation.input_evidence_ids):
                continue
            citations = sorted({evidence_numbers[item] for item in calculation.input_evidence_ids})
            operands = []
            displayed = set()
            # Prefer the original requirement-linked observation over an incidental
            # comparative value from another filing for the same period.
            ordered_ids = sorted(calculation.input_evidence_ids,
                                 key=lambda eid: not evidence_records[eid].requirement_ids)
            for evidence_id in ordered_ids:
                record = evidence_records[evidence_id]
                period = record.period_identity.label if record.period_identity else record.fiscal_period
                metric = metric_names.get(record.metric_id or calculation.metric_id, calculation.metric_id.replace("_", " "))
                if record.raw_value:
                    raw_value = record.raw_value.strip().replace("$", "").replace("€", "").replace("£", "").strip()
                    if raw_value.startswith("(") and raw_value.endswith(")"):
                        raw_value = f"-{raw_value[1:-1].strip()}"
                    currency = record.currency or calculation.currency
                    scale = {
                        "thousands": "thousand", "millions": "million", "billions": "billion",
                    }.get(record.original_scale or "")
                    value = " ".join(item for item in (currency, raw_value, scale) if item)
                else:
                    input_index = calculation.input_evidence_ids.index(evidence_id)
                    value = calculation.normalized_inputs[input_index]
                    if record.currency:
                        value = f"{record.currency} {value}"
                # Comparative columns may reproduce the same operand across annual filings.
                # Preserve every calculation input in the Ledger and cite the first identical display once.
                display_key = (metric, period, value, record.company)
                if period and value and display_key not in displayed:
                    displayed.add(display_key)
                    citation = evidence_numbers[evidence_id]
                    operands.append(
                        f"{(calculation.company or 'The company').rstrip('.')} reported {metric} of {value} for {period}. "
                        f"[Source {citation}]"
                    )
            result = calculation_sentence(calculation, citations, report.revision_policy, report.requirements)
            entries.append((calculation, "\n".join((*operands, result))))
        return entries


class ProviderLimits(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, frozen=True)

    max_calls: int = Field(ge=1)
    max_input_tokens: int = Field(ge=1)
    max_output_tokens: int = Field(ge=1)
    max_cost_usd: Decimal = Field(gt=0, allow_inf_nan=False)
    max_evidence_tokens: int = Field(default=4096, ge=1, le=100_000)


@dataclass(frozen=True)
class ProviderUsage:
    attempted_calls: int = 0
    responses: int = 0
    reserved_input_tokens: int = 0
    reserved_output_tokens: int = 0
    cost_upper_bound_usd: Decimal = Decimal(0)
    observed_input_tokens: int = 0
    observed_output_tokens: int = 0
    reported_cost_usd: Decimal = Decimal(0)
    missing_usage_responses: int = 0
    budget_breached: bool = False


class OptionalProviderWriter:
    """Reuse a P5 provider adapter with a process-wide modeled spending cap."""

    def __init__(self, generator: AnswerGenerator, limits: ProviderLimits | None = None):
        if isinstance(generator, GroqAnswerGenerator) and (limits is None or generator.model_id != GENERATOR_MODEL_ID):
            raise ValueError("The hosted writer requires explicit limits and a model with a configured tariff")
        self.generator = generator
        self.limits = limits
        self.usage = ProviderUsage()
        self.lock = Lock()

    def write(self, report: GroundedReportInput, *, max_context_tokens: int,
              can_attempt: Callable[[], bool], start_attempt: Callable[[int], None]) -> AnswerGenerationResult | None:
        if (not report.sufficient or report.arithmetic or report.calculations or report.revision_policy
                or report.deterministic_lookup or any(
                    metric.metric_id in {"business_segments", AMENDMENT_SCOPE_METRIC}
                    for metric in report.requirements.metrics
                )):
            return None
        chunks = report.provider_chunks()
        if not any(chunk["text"] for chunk in chunks):
            return None
        evidence_tokens = sum(count_tokens(chunk["text"]) for chunk in chunks)
        if self.limits and evidence_tokens > self.limits.max_evidence_tokens:
            return None
        question = report.requirements.question
        prompt_tokens = estimate_prompt_tokens(build_generation_messages(question, chunks))
        if prompt_tokens > min(max_context_tokens, GENERATOR_MAX_INPUT_TOKENS) or not can_attempt():
            return None
        generated = self._budgeted_call(prompt_tokens, lambda: self.generator.generate(question, chunks), start_attempt)
        if generated is None or not report.provider_driver_answer_is_verbatim(generated.answer):
            return None
        return generated

    def assist(self, messages: list[dict[str, str]]) -> AnswerGenerationResult | None:
        """Charge workspace help to the same provider budget without treating it as evidence."""
        generator = self.generator
        if not isinstance(generator, GroqAnswerGenerator) or self.limits is None:
            return None
        # The hosted chat template adds framing even for a very short prompt.
        # Reserve this before applying the shared margin and budget checks.
        framing_tokens = 64 + 8 * len(messages)
        tokens = estimate_prompt_tokens(messages) + framing_tokens
        if tokens > GENERATOR_MAX_INPUT_TOKENS:
            return None
        return self._budgeted_call(tokens, lambda: generator.generate_messages(messages))

    def _budgeted_call(
        self, prompt_tokens: int, generate: Callable[[], AnswerGenerationResult],
        start_attempt: Callable[[int], None] | None = None,
    ) -> AnswerGenerationResult | None:
        reserved_input = estimate_prompt_tokens_with_margin(prompt_tokens)
        reserved_output = getattr(self.generator, "max_output_tokens", GENERATOR_MAX_OUTPUT_TOKENS)
        cost = estimate_max_cost_usd(prompt_tokens=prompt_tokens, max_output_tokens=reserved_output)
        with self.lock:
            used = self.usage
            if self.limits and (
                used.budget_breached or used.attempted_calls >= self.limits.max_calls
                or used.reserved_input_tokens + reserved_input > self.limits.max_input_tokens
                or used.reserved_output_tokens + reserved_output > self.limits.max_output_tokens
                or used.cost_upper_bound_usd + cost > self.limits.max_cost_usd
            ):
                return None
            self.usage = replace(used, attempted_calls=used.attempted_calls + 1,
                                 reserved_input_tokens=used.reserved_input_tokens + reserved_input,
                                 reserved_output_tokens=used.reserved_output_tokens + reserved_output,
                                 cost_upper_bound_usd=used.cost_upper_bound_usd + cost)
        if start_attempt:
            start_attempt(prompt_tokens)
        try:
            generated = generate()
        except Exception:
            return None
        if not isinstance(generated, AnswerGenerationResult):
            return None
        reported_cost = generated.estimated_cost_usd
        cost_valid = reported_cost is not None and reported_cost.is_finite() and reported_cost >= 0
        breached = bool(self.limits and (
            (generated.prompt_tokens or 0) > reserved_input
            or (generated.completion_tokens or 0) > reserved_output
            or (cost_valid and reported_cost > cost)
        ))
        with self.lock:
            used = self.usage
            self.usage = replace(
                used, responses=used.responses + 1,
                observed_input_tokens=used.observed_input_tokens + (generated.prompt_tokens or 0),
                observed_output_tokens=used.observed_output_tokens + (generated.completion_tokens or 0),
                reported_cost_usd=used.reported_cost_usd + (reported_cost if cost_valid else Decimal(0)),
                missing_usage_responses=used.missing_usage_responses + int(
                    generated.prompt_tokens is None or generated.completion_tokens is None or not cost_valid),
                budget_breached=used.budget_breached or breached,
            )
        if not generated.answer.strip() or breached:
            return None
        return generated
