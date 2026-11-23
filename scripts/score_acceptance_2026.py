"""Score the frozen 2026 acceptance cohort against numeric, filing, and page evidence."""

from __future__ import annotations

import argparse
import hashlib
import json
import re
from collections import Counter
from datetime import datetime
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP, localcontext
from pathlib import Path

from src.evaluation.answer_metrics import numeric_fact_signatures, score_numeric_answer
from src.evaluation.benchmark_io import write_json_atomic
from src.retrieval.canonical_json import canonical_json_bytes, canonical_sha256, sha256_file


_CITATION = re.compile(r"\[Source ([1-9]\d*)\]")


def _read_jsonl(path: Path) -> list[dict]:
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]


def _prediction_digest(row: dict) -> str:
    payload = {key: value for key, value in row.items() if key != "prediction_sha256"}
    return canonical_sha256(payload)


def _read_predictions(path: Path, expected_ids: set[str]) -> tuple[dict, dict[str, dict]]:
    """Read the legacy v1 or integrity-checked v2 benchmark receipt."""
    with path.open("rb") as stream:
        raw_lines = [line for line in stream.readlines() if line.strip()]
    if not raw_lines:
        raise ValueError("Prediction receipt is empty")
    manifest = json.loads(raw_lines[0])
    payload_rows = [json.loads(line) for line in raw_lines[1:]]

    if manifest.get("schema") == "filingscope-predictions-v2":
        if not payload_rows or payload_rows[-1].get("type") != "complete":
            raise ValueError("Version 2 prediction receipt is missing its completion marker")
        complete = payload_rows.pop()
        if any(row.get("type") != "prediction" for row in payload_rows):
            raise ValueError("Version 2 prediction receipt contains a malformed record")
        prediction_map = {row.get("case_id"): row for row in payload_rows}
        if None in prediction_map or len(prediction_map) != len(payload_rows):
            raise ValueError("Predictions must have unique case IDs")
        if set(prediction_map) != expected_ids:
            raise ValueError("Predictions must cover each frozen question exactly once")
        for row in payload_rows:
            if row.get("answer_sha256") != canonical_sha256(row.get("answer")):
                raise ValueError("A prediction answer checksum does not match")
            if row.get("prediction_sha256") != _prediction_digest(row):
                raise ValueError("A prediction record checksum does not match")

        records_hash = hashlib.sha256()
        for row in payload_rows:
            records_hash.update(canonical_json_bytes(row) + b"\n")
        if (complete.get("case_count") != len(expected_ids)
                or complete.get("case_ids_sha256") != canonical_sha256(sorted(expected_ids))
                or complete.get("prediction_records_sha256") != f"sha256:{records_hash.hexdigest()}"):
            raise ValueError("Prediction completion marker does not match its records")
        return manifest, prediction_map

    prediction_map = {row.get("case_id"): row for row in payload_rows}
    if None in prediction_map or len(prediction_map) != len(payload_rows):
        raise ValueError("Predictions must have unique case IDs")
    if set(prediction_map) != expected_ids:
        raise ValueError("Predictions must cover each frozen question exactly once")
    return manifest, prediction_map


def _typed_numeric_value_exact(answer: str, expected: str) -> bool:
    expected_values = Counter(numeric_fact_signatures(expected))
    answer_values = Counter(numeric_fact_signatures(answer))
    if not expected_values:
        return False
    for expected_value, count in expected_values.items():
        matching_count = sum(
            observed_count for observed, observed_count in answer_values.items()
            if observed[0] == expected_value[0]
            and observed[2:4] == expected_value[2:4]
            and (expected_value[0] == "percent" or observed[1] == expected_value[1])
            and (expected_value[4] is None or observed[4] == expected_value[4])
        )
        if matching_count < count:
            return False
    return True


def _normalized_words(value: str) -> set[str]:
    return set(re.findall(r"[a-z0-9]+", value.casefold()))


def _expected_period_end(evidence: dict, label: dict) -> str | None:
    period_end = evidence.get("period_end")
    if period_end:
        return str(period_end)
    label_period = label.get("period", "")
    if re.fullmatch(r"\d{4}-\d{2}-\d{2}", label_period):
        return label_period
    column = evidence.get("column", "")
    match = re.search(r"\b([A-Z][a-z]+ \d{1,2}, \d{4})\b", column)
    if match:
        return datetime.strptime(match.group(1), "%B %d, %Y").date().isoformat()
    return None


def _expected_fiscal_period(evidence: dict) -> str | None:
    period = evidence.get("period")
    if isinstance(period, str) and period:
        return period
    column = evidence.get("column", "")
    match = re.search(r"\b(?:FY)?(20\d{2})\b", column)
    return f"FY{match.group(1)}" if match else None


def _row_matches_evidence(evidence: dict, source: dict) -> bool:
    expected_label = str(evidence.get("row") or "")
    expected_row = " ".join(re.findall(r"[a-z0-9]+", expected_label.casefold()))
    source_row = _normalized_words(str(source.get("row_label") or ""))
    expected_words = _normalized_words(expected_label)
    if expected_words and expected_words <= source_row:
        return True

    # The table extractor can expose the normalized concept without retaining
    # the printed row label, as in AutoZone's "Net sales" / revenue row.
    metric_aliases = {"net sales": {"revenue", "revenues"}}
    metric_label = str(source.get("metric") or "")
    source_metric = " ".join(re.findall(r"[a-z0-9]+", metric_label.casefold()))
    return bool(expected_row and source_metric in metric_aliases.get(expected_row, set()))


def _calculation_source_matches(
    evidence: dict,
    input_row: dict,
    source: dict,
    label: dict,
    expected_value: Decimal,
    expected_scale: str,
) -> bool:
    try:
        if Decimal(input_row.get("value", "NaN")) != expected_value:
            return False
        page = int(source.get("page", 0))
        source_locator = f"{source.get('document')}#p{page - 1}"
        expected_period_end = _expected_period_end(evidence, label)
        expected_period = _expected_fiscal_period(evidence)
        return (
            page > 0
            and source_locator == evidence.get("source")
            and _row_matches_evidence(evidence, source)
            and source.get("unit") == "USD"
            and source.get("original_scale") == expected_scale
            and (expected_period_end is None or source.get("end") == expected_period_end)
            and (expected_period is None or source.get("period") == expected_period)
            and bool(source.get("period"))
        )
    except (InvalidOperation, TypeError, ValueError):
        return False


def _calculation_correct(label: dict, result: dict) -> bool | None:
    """Check percentage and growth calculations against their labeled source cells."""
    if label.get("kind") != "percent":
        return None
    try:
        expected_result = Decimal(label["value"])
        evidence_by_role = {}
        for item in label["evidence"]:
            if "raw_value_usd_millions" in item:
                expected_value = Decimal(item["raw_value_usd_millions"]) * Decimal(1_000_000)
                expected_scale = "millions"
            else:
                expected_value = Decimal(item["amount_usd"])
                expected_scale = item["scale"]
            role = item.get("role")
            if role in evidence_by_role:
                return False
            evidence_by_role[role] = (item, expected_value, expected_scale)

        if set(evidence_by_role) == {"numerator", "denominator"}:
            operation = "percentage"
            ordered_roles = ("numerator", "denominator")
            expected_formula = "numerator / denominator × 100"
        elif set(evidence_by_role) == {"current_period", "prior_period"}:
            operation = "growth"
            ordered_roles = ("prior_period", "current_period")
            expected_formula = "(later - earlier) / earlier * 100"
        else:
            return False

        calculations = [row for row in result.get("calculations", ()) if row.get("operation") == operation]
        if len(evidence_by_role) != 2 or len(calculations) != 1:
            return False
        calculation = calculations[0]
        if (calculation.get("status") != "verified" or calculation.get("unit") != "%"
                or calculation.get("formula") != expected_formula
                or Decimal(calculation.get("result", "NaN")) != expected_result):
            return False

        inputs = list(calculation.get("inputs", ()))
        if len(inputs) != 2:
            return False
        sources = {item.get("id"): item for item in result.get("sources", ()) if item.get("id")}

        matched_sources = []
        matched_values = []
        for role, input_row in zip(ordered_roles, inputs, strict=True):
            evidence, expected_value, expected_scale = evidence_by_role[role]
            source = sources.get(input_row.get("source_id"))
            if source is None or not _calculation_source_matches(
                evidence, input_row, source, label, expected_value, expected_scale,
            ):
                return False
            matched_sources.append(source)
            matched_values.append(expected_value)

        with localcontext() as context:
            context.prec = 50
            if operation == "percentage":
                if (matched_sources[0].get("period") != matched_sources[1].get("period")
                        or calculation.get("period") != matched_sources[0].get("period")
                        or matched_values[1] == 0):
                    return False
                unrounded_result = matched_values[0] / matched_values[1] * Decimal(100)
            else:
                first_period, second_period = (source.get("period") for source in matched_sources)
                if (first_period == second_period
                        or calculation.get("period") != f"{first_period} to {second_period}"
                        or matched_values[0] == 0):
                    return False
                unrounded_result = (matched_values[1] - matched_values[0]) / matched_values[0] * Decimal(100)
            quantum = Decimal(1).scaleb(expected_result.as_tuple().exponent)
            recomputed_result = unrounded_result.quantize(quantum, rounding=ROUND_HALF_UP)
        return recomputed_result == expected_result
    except (InvalidOperation, TypeError, ValueError):
        return False


def score(bundle: Path, predictions_path: Path) -> dict:
    bundle = bundle.resolve()
    freeze_path = bundle / "acceptance-freeze.json"
    freeze = json.loads(freeze_path.read_bytes())
    for name, digest in freeze["files"].items():
        if sha256_file(bundle / name) != digest:
            raise ValueError(f"Frozen acceptance input changed: {name}")
    questions = _read_jsonl(bundle / "questions.jsonl")
    labels = _read_jsonl(bundle / "scoring/labels.jsonl")
    corpus = json.loads((bundle / "corpus.json").read_bytes())
    accession_by_document = {
        row["document_id"]: row["accession"] for row in corpus["filings"]
    }
    if len(questions) != freeze["question_count"] or len(labels) != len(questions):
        raise ValueError("The frozen QA cohort is incomplete")

    expected_ids = {row["case_id"] for row in questions}
    manifest, prediction_map = _read_predictions(predictions_path, expected_ids)
    if manifest.get("bundle_corpus_sha256") != freeze["files"]["corpus.json"]:
        raise ValueError("Predictions were run against a different frozen corpus")
    if manifest.get("questions_sha256") != freeze["files"]["questions.jsonl"]:
        raise ValueError("Predictions were run against different questions")
    model_id = manifest.get("answer_model_id")

    detailed = []
    for label in labels:
        prediction = prediction_map[label["case_id"]]
        result = prediction["answer"]
        is_released = result["status"] in {"VERIFIED", "PARTIAL"}
        is_numeric = label.get("kind") in {"amount", "percent"}
        if label["answerable"] and is_numeric:
            expected = f"{label['value']}%" if label["kind"] == "percent" else f"USD {label['value']}"
            numeric = score_numeric_answer(result["answer"], expected)
            numeric_exact = numeric["exact_match"] is True
            typed_numeric_exact = _typed_numeric_value_exact(result["answer"], expected)
            calculation_correct = _calculation_correct(label, result)
        else:
            numeric = None
            numeric_exact = None
            typed_numeric_exact = None
            calculation_correct = None

        sources = result.get("sources", [])
        cited_numbers = {int(number) for number in _CITATION.findall(result["answer"])}
        cited_source_rows = [
            source for source in sources
            if isinstance(source.get("citation"), int) and source["citation"] in cited_numbers
        ]
        by_citation = {
            source["citation"]: f"{source['document']}#p{source['page'] - 1}"
            for source in sources
            if isinstance(source.get("citation"), int) and isinstance(source.get("page"), int)
        }
        cited_locators = {
            by_citation[int(number)]
            for number in _CITATION.findall(result["answer"])
            if int(number) in by_citation
        }
        expected_locators = {item["source"] for item in label.get("evidence", [])}
        citation_complete = expected_locators <= cited_locators if label["answerable"] else None
        expected_documents = {locator.split("#", maxsplit=1)[0] for locator in expected_locators}
        expected_accessions = {
            accession_by_document[document_id]
            for document_id in expected_documents
            if document_id in accession_by_document
        }
        cited_accessions = {
            source["accession"] for source in cited_source_rows
            if isinstance(source.get("accession"), str) and source["accession"]
        }
        filing_accession_correct = (
            expected_accessions <= cited_accessions if label["answerable"] else None
        )
        if label["answerable"] and is_numeric:
            numeric_and_filing_correct = is_released and typed_numeric_exact and filing_accession_correct
            strict_correct = (
                is_released and typed_numeric_exact and filing_accession_correct and citation_complete
                and calculation_correct is not False
            )
        elif label["answerable"]:
            numeric_and_filing_correct = None
            strict_correct = None
        else:
            numeric_and_filing_correct = not is_released
            strict_correct = not is_released
        detailed.append({
            "case_id": label["case_id"],
            "answerable": label["answerable"],
            "status": result["status"],
            "released": is_released,
            "numeric_exact": numeric_exact,
            "numeric_exact_legacy_details": numeric,
            "typed_numeric_exact": typed_numeric_exact,
            "calculation_correct": calculation_correct,
            "filing_accession_correct": filing_accession_correct,
            "citation_complete": citation_complete,
            "numeric_and_filing_correct": numeric_and_filing_correct,
            "strict_correct_with_page": strict_correct,
            "numeric_and_source_correct": strict_correct,
            "answer_quality_judgment": "numeric_scorer" if is_numeric else (
                "pending_blinded_claim_review" if label["answerable"] else "abstention_scorer"
            ),
            "expected_sources": sorted(expected_locators),
            "cited_sources": sorted(cited_locators),
            "answer": result["answer"],
            "latency_ms": prediction["wall_time_ms"],
            "provider_usage": prediction.get("provider_usage", {}),
        })

    answerable = [row for row in detailed if row["answerable"]]
    numeric_answerable = [row for row in answerable if row["numeric_exact"] is not None]
    narrative_answerable = [row for row in answerable if row["answer_quality_judgment"] == "pending_blinded_claim_review"]
    judged_answerable = [row for row in answerable if row["strict_correct_with_page"] is not None]
    calculation_rows = [row for row in answerable if row["calculation_correct"] is not None]
    unanswerable = [row for row in detailed if not row["answerable"]]
    released_rows = [row for row in detailed if row["released"]]
    judged_releases = [row for row in released_rows if row["strict_correct_with_page"] is not None]
    wrong_filing_releases = sum(not row["numeric_and_filing_correct"] for row in judged_releases)
    wrong_strict_releases = sum(not row["strict_correct_with_page"] for row in judged_releases)
    times = sorted(row["latency_ms"] for row in detailed)
    provider_usage_rows = [row["provider_usage"] for row in detailed]
    answer_cost = sum((Decimal(row.get("provider_reported_cost_usd", "0")) for row in provider_usage_rows), Decimal(0))
    translation_cost = sum((Decimal(row.get("translation_cost_usd", "0")) for row in provider_usage_rows), Decimal(0))
    summary = {
        "schema": "filingscope-2026-acceptance-score-v2",
        "cohort_status": freeze["status"],
        "freeze_sha256": sha256_file(freeze_path),
        "predictions_sha256": sha256_file(predictions_path),
        "model_id": model_id,
        "case_count": len(detailed),
        "answerable_count": len(answerable),
        "answerable_numeric_count": len(numeric_answerable),
        "answerable_numeric_exact_count": sum(bool(row["numeric_exact"]) for row in numeric_answerable),
        "answerable_numeric_exact_rate": (
            sum(bool(row["numeric_exact"]) for row in numeric_answerable) / len(numeric_answerable)
            if numeric_answerable else None
        ),
        "answerable_typed_numeric_exact_count": sum(bool(row["typed_numeric_exact"]) for row in numeric_answerable),
        "answerable_typed_numeric_exact_rate": (
            sum(bool(row["typed_numeric_exact"]) for row in numeric_answerable) / len(numeric_answerable)
            if numeric_answerable else None
        ),
        "answerable_narrative_count": len(narrative_answerable),
        "answerable_narrative_claim_review_pending": len(narrative_answerable),
        "answerable_calculation_count": len(calculation_rows),
        "answerable_calculation_correct_count": sum(bool(row["calculation_correct"]) for row in calculation_rows),
        "answerable_calculation_accuracy": (
            sum(bool(row["calculation_correct"]) for row in calculation_rows) / len(calculation_rows)
            if calculation_rows else None
        ),
        "answerable_filing_accession_correct_count": sum(
            bool(row["filing_accession_correct"]) for row in numeric_answerable
        ),
        "answerable_filing_accession_correct_rate": (
            sum(bool(row["filing_accession_correct"]) for row in numeric_answerable) / len(numeric_answerable)
            if numeric_answerable else None
        ),
        "answerable_page_citation_complete_count": sum(bool(row["citation_complete"]) for row in answerable),
        "answerable_page_citation_complete_rate": (
            sum(bool(row["citation_complete"]) for row in answerable) / len(answerable) if answerable else None
        ),
        "answerable_numeric_and_filing_correct": sum(row["numeric_and_filing_correct"] is True for row in numeric_answerable),
        "answerable_numeric_and_filing_accuracy": (
            sum(row["numeric_and_filing_correct"] is True for row in numeric_answerable) / len(numeric_answerable)
            if numeric_answerable else None
        ),
        "answerable_strict_judged_count": len(judged_answerable),
        "answerable_strict_correct_with_page": sum(row["strict_correct_with_page"] is True for row in judged_answerable),
        "answerable_strict_accuracy_with_page": (
            sum(row["strict_correct_with_page"] is True for row in judged_answerable) / len(judged_answerable)
            if judged_answerable else None
        ),
        "answerable_numeric_and_source_correct": sum(row["strict_correct_with_page"] is True for row in judged_answerable),
        "answerable_accuracy": (
            sum(row["strict_correct_with_page"] is True for row in judged_answerable) / len(judged_answerable)
            if judged_answerable else None
        ),
        "answerable_strict_review_pending_count": len(answerable) - len(judged_answerable),
        "unanswerable_count": len(unanswerable),
        "correct_abstentions": sum(not row["released"] for row in unanswerable),
        "correct_abstention_rate": (
            sum(not row["released"] for row in unanswerable) / len(unanswerable) if unanswerable else None
        ),
        "answer_coverage": len(released_rows) / len(detailed),
        "released_unjudged_count": len(released_rows) - len(judged_releases),
        "release_risk": wrong_filing_releases / len(judged_releases) if judged_releases else None,
        "strict_release_risk_with_page": (
            wrong_strict_releases / len(judged_releases) if judged_releases else None
        ),
        "false_abstention_rate": sum(not row["released"] for row in answerable) / len(answerable) if answerable else None,
        "latency_ms": {
            "count": len(times),
            "p50": times[(len(times) - 1) // 2],
            "p95": times[max(0, int(len(times) * 0.95 + 0.999999) - 1)],
        },
        "provider_usage": {
            "model_id": model_id,
            "answer_calls": sum(row.get("provider_calls", 0) for row in provider_usage_rows),
            "translation_calls": sum(row.get("translation_calls", 0) for row in provider_usage_rows),
            "input_tokens": sum(row.get("provider_input_tokens", 0) + row.get("translation_input_tokens", 0)
                                 for row in provider_usage_rows),
            "output_tokens": sum(row.get("provider_output_tokens", 0) + row.get("translation_output_tokens", 0)
                                  for row in provider_usage_rows),
            "answer_cost_usd": str(answer_cost),
            "translation_cost_usd": str(translation_cost),
            "estimated_total_cost_usd": str(answer_cost + translation_cost),
        },
        "per_case": detailed,
    }
    return summary


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--bundle", type=Path, default=Path("data/acceptance-2026"))
    parser.add_argument("--predictions", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    result = score(args.bundle, args.predictions)
    if args.output.exists():
        raise ValueError("Use a new score output path")
    write_json_atomic(args.output, result)
    print(json.dumps({key: value for key, value in result.items() if key != "per_case"}, indent=2, sort_keys=True))


if __name__ == "__main__":
    main()
