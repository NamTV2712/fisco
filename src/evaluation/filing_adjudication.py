"""Independent, blinded filing-level adjudication protocol (WP0).

Separates independent financial correctness adjudication from frozen legacy
scorers (Grounded V2 and M6) and strictly isolates reviewer packages from
benchmark reference labels, cohort membership, historical verdicts, and
candidate identity.
"""

from __future__ import annotations

import hashlib
import json
import random
import re
from collections import Counter
from collections.abc import Iterable, Mapping
from pathlib import Path
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

from src.evaluation.filing_dev import grader_fingerprint
from src.evaluation.qualification_receipts import (
    QualificationQuestion,
    load_frozen_predictions,
    sha256_bytes,
    write_once,
    write_rows,
)

ADJUDICATION_PROTOCOL_VERSION = "fisco-filing-adjudication-v1.0"
FROZEN_V2_GRADER_SHA256 = "cccb8971d459a4c510a01fa691ea57e58939fa87381c8c00ebd5fa112ea0d38f"
FROZEN_M6_GRADER_SHA256 = "dd429c0f1d77c1091a6ff9886fc6a3a199dd43a5542583dc4d9c7590aee6ef52"

RUBRIC_CRITERIA: tuple[str, ...] = (
    "answer_relevance",
    "entity",
    "period",
    "financial_definition",
    "numerical_accuracy",
    "completeness",
    "citation_support",
    "interpretation",
    "reporting_integrity",
)

FORBIDDEN_REVIEW_KEYS = frozenset({
    "financebench_id",
    "original_id",
    "case_id",
    "suite",
    "cohort",
    "split",
    "gold",
    "gold_answer",
    "reference_answer",
    "reference",
    "expected_answer",
    "evidence_page_num",
    "gold_pages",
    "gold_locators",
    "reference_evidence",
    "verdict",
    "strict",
    "v2_pass",
    "passed",
    "judgments",
    "git_sha",
    "candidate_sha",
    "baseline",
    "baseline_verdict",
    "historical_verdict",
})

_FORBIDDEN_VALUE_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("benchmark_id_leak", re.compile(r"\bfinancebench_id_\d+\b", re.I)),
    ("cohort_membership_leak", re.compile(r"\bfinancebench_(?:dev60|validation45|heldout45)\b", re.I)),
    ("legacy_verdict_leak", re.compile(
        r"\b(?:grounded_exact|grounded_rounding_or_format_equivalent|grounded_qualitative_verified"
        r"|grounded_correct|review_alternate_page|gold_label_defect_disclosed)\b",
    )),
)

CriterionStatus = Literal["PASS", "FAIL", "NOT_APPLICABLE"]
PrimaryVerdict = Literal["PASS", "FAIL", "DISPUTED", "AMBIGUOUS", "CONTRADICTORY", "INSUFFICIENTLY_SUPPORTED"]
SecondaryVerdict = Literal["PASS", "FAIL", "UNRESOLVED"]
ReviewerKind = Literal["ai_independent_primary", "ai_independent_secondary", "human"]


def v2_grader_fingerprint(repo_root: Path | None = None) -> str:
    """Return LF-normalized SHA-256 of the frozen Grounded Grader V2 module."""
    root = repo_root or Path(__file__).resolve().parents[2]
    raw = (root / "src/evaluation/grounded_grader_v2.py").read_bytes().replace(b"\r\n", b"\n")
    return hashlib.sha256(raw).hexdigest()


def verify_frozen_scorers(repo_root: Path | None = None) -> dict[str, str]:
    """Verify both frozen legacy scorers remain unmodified."""
    v2_fp = v2_grader_fingerprint(repo_root)
    if v2_fp != FROZEN_V2_GRADER_SHA256:
        raise ValueError(f"Frozen Grounded Grader V2 modified: {v2_fp} != {FROZEN_V2_GRADER_SHA256}")
    m6_fp = grader_fingerprint()
    if m6_fp != FROZEN_M6_GRADER_SHA256:
        raise ValueError(f"Frozen M6 grader modified: {m6_fp} != {FROZEN_M6_GRADER_SHA256}")
    return {
        "v2_grader_sha256": v2_fp,
        "m6_grader_sha256": m6_fp,
        "adjudication_protocol": ADJUDICATION_PROTOCOL_VERSION,
    }


def question_digest(issuer: str, question: str) -> str:
    payload = json.dumps({"issuer": issuer, "question": question}, sort_keys=True, ensure_ascii=False).encode("utf-8")
    return sha256_bytes(payload)


class RubricAssessment(BaseModel):
    """All nine mandatory financial adjudication criteria."""

    model_config = ConfigDict(frozen=True, strict=True, extra="forbid")

    answer_relevance: CriterionStatus
    entity: CriterionStatus
    period: CriterionStatus
    financial_definition: CriterionStatus
    numerical_accuracy: CriterionStatus
    completeness: CriterionStatus
    citation_support: CriterionStatus
    interpretation: CriterionStatus
    reporting_integrity: CriterionStatus

    def all_applicable_passed(self) -> bool:
        values = [getattr(self, name) for name in RUBRIC_CRITERIA]
        if not any(v == "PASS" for v in values):
            return False
        return all(v in {"PASS", "NOT_APPLICABLE"} for v in values)

    def failed_criteria(self) -> tuple[str, ...]:
        return tuple(name for name in RUBRIC_CRITERIA if getattr(self, name) == "FAIL")


class FilingCitation(BaseModel):
    """Independent filing-level citation established by the adjudicator."""

    model_config = ConfigDict(frozen=True, strict=True, extra="forbid")

    document: str = Field(min_length=1)
    page_1based: int = Field(ge=1)
    quote_or_cell: str = Field(min_length=1)
    pdf_sha256: str | None = None


class ReviewPackageItem(BaseModel):
    """Blinded input item provided to an independent filing reviewer."""

    model_config = ConfigDict(frozen=True, strict=True, extra="forbid")

    review_id: str = Field(pattern=r"^REV-[0-9a-f]{12}$")
    protocol_version: str = Field(min_length=1)
    prediction_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    question_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    issuer: str = Field(min_length=1)
    question: str = Field(min_length=1)
    measurement: Literal["EXECUTED", "UNMEASURED"]
    status: str = Field(min_length=1)
    answer: str
    sources: list[dict[str, Any]] = Field(default_factory=list)
    calculations: list[dict[str, Any]] = Field(default_factory=list)
    claims: list[dict[str, Any]] = Field(default_factory=list)
    authorized_documents: list[dict[str, str]] = Field(default_factory=list)


class ReviewKeyMapping(BaseModel):
    """Withheld mapping linking opaque review_id back to cohort and item ID."""

    model_config = ConfigDict(frozen=True, strict=True, extra="forbid")

    review_id: str = Field(pattern=r"^REV-[0-9a-f]{12}$")
    suite: str = Field(min_length=1)
    id: str = Field(min_length=1)
    issuer: str = Field(min_length=1)
    question_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    prediction_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")


class AdjudicationJudgment(BaseModel):
    """Primary or secondary blinded filing-level judgment."""

    model_config = ConfigDict(frozen=True, strict=True, extra="forbid")

    review_id: str = Field(pattern=r"^REV-[0-9a-f]{12}$")
    prediction_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    question_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    reviewer_id: str = Field(min_length=1)
    reviewer_kind: ReviewerKind
    protocol_version: str = Field(min_length=1)
    independent_filing_answer: str = Field(min_length=1)
    filing_citations: list[FilingCitation] = Field(default_factory=list)
    source_fingerprints: dict[str, str] = Field(default_factory=dict)
    rubric: RubricAssessment
    verdict: PrimaryVerdict | SecondaryVerdict
    passed: bool
    needs_secondary_review: bool = False
    dispute_reason: str | None = None
    rationale: str = Field(min_length=1)
    equivalent_location_accepted: bool = False
    non_applicable_explained: bool = False
    assumptions_disclosed: bool = False

    @model_validator(mode="after")
    def _enforce_rubric_consistency(self) -> AdjudicationJudgment:
        if self.passed:
            if self.verdict != "PASS":
                raise ValueError("passed=True requires verdict='PASS'")
            if not self.rubric.all_applicable_passed():
                raise ValueError(f"passed=True invalid with failed criteria: {self.rubric.failed_criteria()}")
            if not self.filing_citations:
                raise ValueError("passed=True requires at least one filing_citation established by the reviewer")
            if self.needs_secondary_review:
                raise ValueError("passed=True cannot simultaneously require unresolved secondary review")
        elif self.verdict == "PASS":
            raise ValueError("verdict='PASS' requires passed=True")
        return self


class BenchmarkDiscrepancy(BaseModel):
    """Separate record for a filing-proven disagreement with a benchmark reference.

    Documenting a reference discrepancy never automatically awards the prediction a point.
    """

    model_config = ConfigDict(frozen=True, strict=True, extra="forbid")

    review_id: str = Field(pattern=r"^REV-[0-9a-f]{12}$")
    prediction_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    filing_evidence_summary: str = Field(min_length=1)
    filing_citations: list[FilingCitation] = Field(min_length=1)
    reference_discrepancy_notes: str = Field(min_length=1)
    auto_awarded_point: Literal[False] = False


def _scan_forbidden_payload(value: Any, path: str = "$") -> list[str]:
    violations: list[str] = []
    if isinstance(value, Mapping):
        for key, item in value.items():
            key_str = str(key)
            if key_str.casefold() in FORBIDDEN_REVIEW_KEYS:
                violations.append(f"forbidden_key:{path}.{key_str}")
            violations.extend(_scan_forbidden_payload(item, f"{path}.{key_str}"))
    elif isinstance(value, (list, tuple)):
        for idx, item in enumerate(value):
            violations.extend(_scan_forbidden_payload(item, f"{path}[{idx}]"))
    elif isinstance(value, str):
        for label, pattern in _FORBIDDEN_VALUE_PATTERNS:
            if pattern.search(value):
                violations.append(f"{label}:{path}")
    return violations


def validate_review_package(items: Iterable[Mapping[str, Any] | ReviewPackageItem]) -> list[ReviewPackageItem]:
    """Validate blinded review package items, failing on any label/metadata leakage."""
    validated: list[ReviewPackageItem] = []
    seen_ids: set[str] = set()
    for index, raw in enumerate(items):
        payload = raw.model_dump() if isinstance(raw, ReviewPackageItem) else dict(raw)
        violations = _scan_forbidden_payload(payload, path=f"$[{index}]")
        if violations:
            raise ValueError(f"Review package leakage detected: {', '.join(violations[:5])}")
        item = raw if isinstance(raw, ReviewPackageItem) else ReviewPackageItem.model_validate(payload)
        if item.review_id in seen_ids:
            raise ValueError(f"Duplicate review_id in package: {item.review_id}")
        if item.protocol_version != ADJUDICATION_PROTOCOL_VERSION:
            raise ValueError(f"Unexpected protocol_version: {item.protocol_version}")
        expected_qhash = question_digest(item.issuer, item.question)
        if item.question_sha256 != expected_qhash:
            raise ValueError(f"question_sha256 mismatch for {item.review_id}")
        seen_ids.add(item.review_id)
        validated.append(item)
    if not validated:
        raise ValueError("Review package cannot be empty")
    return validated


def _sanitize_sources(sources: Any) -> list[dict[str, Any]]:
    allowed_fields = (
        "id",
        "document",
        "page",
        "value",
        "quote",
        "page_text_span",
        "table_cell_id",
        "table_row",
        "table_column",
        "pdf_sha256",
        "pdf_extraction",
        "span_reopened",
    )
    cleaned: list[dict[str, Any]] = []
    for src in sources or ():
        if not isinstance(src, Mapping):
            continue
        cleaned.append({k: src[k] for k in allowed_fields if k in src})
    return cleaned


def _sanitize_claims(claims: Any) -> list[dict[str, Any]]:
    allowed_fields = ("id", "type", "status", "statement", "source_ids", "calculation_id", "period", "metric")
    cleaned: list[dict[str, Any]] = []
    for claim in claims or ():
        if not isinstance(claim, Mapping):
            continue
        cleaned.append({k: claim[k] for k in allowed_fields if k in claim})
    return cleaned


def _opaque_review_id(prediction_sha256: str, suite: str, item_id: str, index: int) -> str:
    raw = f"{ADJUDICATION_PROTOCOL_VERSION}|{prediction_sha256}|{suite}|{item_id}|{index}".encode("utf-8")
    return "REV-" + hashlib.sha256(raw).hexdigest()[:12]


def export_review_package(
    predictions_path: Path,
    roster: tuple[QualificationQuestion, ...],
    *,
    authorized_docs_by_issuer: Mapping[str, list[dict[str, str]]] | None = None,
    output_dir: Path | None = None,
) -> tuple[list[ReviewPackageItem], list[ReviewKeyMapping]]:
    """Export a blinded, deterministically shuffled review package from frozen predictions."""
    pred_sha, rows = load_frozen_predictions(predictions_path, roster)
    paired: list[tuple[ReviewPackageItem, ReviewKeyMapping]] = []
    docs_map = authorized_docs_by_issuer or {}
    for idx, row in enumerate(rows):
        issuer = str(row.get("issuer") or roster[idx].issuer)
        question = str(row["question"])
        q_sha = question_digest(issuer, question)
        rev_id = _opaque_review_id(pred_sha, str(row["suite"]), str(row["id"]), idx)
        verification = row.get("verification") or {}
        claims = _sanitize_claims(verification.get("claims") or row.get("claims") or [])
        calculations = [dict(c) for c in (row.get("calculations") or []) if isinstance(c, Mapping)]
        measurement = "UNMEASURED" if row.get("measurement") == "UNMEASURED" else "EXECUTED"
        review_item = ReviewPackageItem(
            review_id=rev_id,
            protocol_version=ADJUDICATION_PROTOCOL_VERSION,
            prediction_sha256=pred_sha,
            question_sha256=q_sha,
            issuer=issuer,
            question=question,
            measurement=measurement,
            status=str(row.get("status") or "ABSTAIN"),
            answer=str(row.get("answer") or ""),
            sources=_sanitize_sources(row.get("sources")),
            calculations=calculations,
            claims=claims,
            authorized_documents=list(docs_map.get(issuer, ())),
        )
        key_mapping = ReviewKeyMapping(
            review_id=rev_id,
            suite=str(row["suite"]),
            id=str(row["id"]),
            issuer=issuer,
            question_sha256=q_sha,
            prediction_sha256=pred_sha,
        )
        paired.append((review_item, key_mapping))

    # Deterministic shuffle seeded purely by prediction hash + protocol version
    seed_int = int(hashlib.sha256(f"{ADJUDICATION_PROTOCOL_VERSION}:{pred_sha}".encode("utf-8")).hexdigest()[:16], 16)
    rng = random.Random(seed_int)
    rng.shuffle(paired)

    review_items = validate_review_package([p[0] for p in paired])
    key_mappings = [p[1] for p in paired]

    if output_dir is not None:
        output_dir.mkdir(parents=True, exist_ok=True)
        write_rows(output_dir / "review-package.jsonl", [item.model_dump() for item in review_items])
        write_once(
            output_dir / "review-key-map.json",
            json.dumps(
                {
                    "protocol_version": ADJUDICATION_PROTOCOL_VERSION,
                    "prediction_sha256": pred_sha,
                    "items": [m.model_dump() for m in key_mappings],
                },
                indent=2,
                sort_keys=True,
            ).encode("utf-8"),
        )
    return review_items, key_mappings


def select_dispute_cases(primary_judgments: Iterable[AdjudicationJudgment]) -> list[str]:
    """Return review IDs requiring independent secondary adjudication."""
    dispute_verdicts = {"DISPUTED", "AMBIGUOUS", "CONTRADICTORY", "INSUFFICIENTLY_SUPPORTED"}
    return [
        j.review_id
        for j in primary_judgments
        if j.needs_secondary_review or j.verdict in dispute_verdicts
    ]


def _validate_judgment_set(
    judgments: Iterable[AdjudicationJudgment],
    *,
    expected_items: Mapping[str, ReviewPackageItem],
    prediction_sha256: str,
    require_complete: bool,
    allowed_kinds: set[str],
) -> dict[str, AdjudicationJudgment]:
    indexed: dict[str, AdjudicationJudgment] = {}
    for judgment in judgments:
        if judgment.review_id in indexed:
            raise ValueError(f"Duplicate adjudication for review_id={judgment.review_id}")
        if judgment.review_id not in expected_items:
            raise ValueError(f"Unknown review_id in adjudication: {judgment.review_id}")
        item = expected_items[judgment.review_id]
        if judgment.prediction_sha256 != prediction_sha256:
            raise ValueError(f"Stale or mismatched prediction_sha256 for {judgment.review_id}")
        if judgment.question_sha256 != item.question_sha256:
            raise ValueError(f"Mismatched question_sha256 for {judgment.review_id}")
        if judgment.protocol_version != ADJUDICATION_PROTOCOL_VERSION:
            raise ValueError(f"Mismatched protocol_version for {judgment.review_id}")
        if judgment.reviewer_kind not in allowed_kinds:
            raise ValueError(f"Invalid reviewer_kind={judgment.reviewer_kind} for {judgment.review_id}")
        indexed[judgment.review_id] = judgment
    if require_complete:
        missing = sorted(set(expected_items) - set(indexed))
        if missing:
            raise ValueError(f"Missing adjudications for {len(missing)} items: {missing[:5]}")
    return indexed


def reconcile_adjudications(
    review_items: Iterable[ReviewPackageItem],
    key_mappings: Iterable[ReviewKeyMapping],
    primary_judgments: Iterable[AdjudicationJudgment],
    *,
    secondary_judgments: Iterable[AdjudicationJudgment] = (),
    discrepancies: Iterable[BenchmarkDiscrepancy] = (),
) -> dict[str, Any]:
    """Validate and score blinded primary + secondary adjudications.

    Enforces:
    - Exact binding to prediction_sha256, question_sha256, and protocol_version.
    - No missing, duplicate, unknown, or stale judgments.
    - Infrastructure failures (UNMEASURED), incomplete answers, unsupported
      abstentions, and unresolved disputes all score 0.
    - All questions remain in the denominator.
    - Both primary and secondary judgments are preserved.
    """
    validated_items = validate_review_package(review_items)
    pred_shas = {item.prediction_sha256 for item in validated_items}
    if len(pred_shas) != 1:
        raise ValueError("Review package mixes multiple prediction hashes")
    prediction_sha256 = next(iter(pred_shas))
    items_by_id = {item.review_id: item for item in validated_items}
    keys_by_id = {m.review_id: m for m in key_mappings}
    if set(keys_by_id) != set(items_by_id):
        raise ValueError("Review key mapping does not match review package IDs")

    primary_map = _validate_judgment_set(
        primary_judgments,
        expected_items=items_by_id,
        prediction_sha256=prediction_sha256,
        require_complete=True,
        allowed_kinds={"ai_independent_primary", "human"},
    )
    secondary_map = _validate_judgment_set(
        secondary_judgments,
        expected_items=items_by_id,
        prediction_sha256=prediction_sha256,
        require_complete=False,
        allowed_kinds={"ai_independent_secondary", "human"},
    )

    dispute_ids = set(select_dispute_cases(primary_map.values()))
    if set(secondary_map) - dispute_ids:
        raise ValueError("Unexpected secondary review outside dispute set")
    if any(review.reviewer_id == primary_map[key].reviewer_id for key, review in secondary_map.items()):
        raise ValueError("Secondary reviewer must be independent")
    discrepancy_map = {d.review_id: d.model_dump() for d in discrepancies}
    for rev_id, disc in discrepancy_map.items():
        if rev_id not in items_by_id or disc["prediction_sha256"] != prediction_sha256:
            raise ValueError(f"Invalid benchmark discrepancy binding for {rev_id}")

    records: list[dict[str, Any]] = []
    suite_totals: dict[str, Counter[str]] = {}
    overall = Counter()

    for rev_id, item in items_by_id.items():
        key = keys_by_id[rev_id]
        primary = primary_map[rev_id]
        secondary = secondary_map.get(rev_id)

        if item.measurement == "UNMEASURED":
            final_passed = False
            final_verdict = "UNMEASURED_ZERO"
            resolution_source = "measurement_gate"
        elif rev_id in dispute_ids:
            if secondary is None:
                final_passed = False
                final_verdict = "UNRESOLVED_DISPUTE"
                resolution_source = "unresolved_dispute_zero"
            elif secondary.verdict == "PASS" and secondary.passed:
                final_passed = True
                final_verdict = "PASS"
                resolution_source = "secondary_review"
            elif secondary.verdict == "UNRESOLVED":
                final_passed = False
                final_verdict = "UNRESOLVED_DISPUTE"
                resolution_source = "secondary_unresolved_zero"
            else:
                final_passed = False
                final_verdict = "FAIL"
                resolution_source = "secondary_review"
        else:
            if secondary is not None:
                final_passed = bool(secondary.passed and secondary.verdict == "PASS")
                final_verdict = "PASS" if final_passed else ("UNRESOLVED_DISPUTE" if secondary.verdict == "UNRESOLVED" else "FAIL")
                resolution_source = "secondary_review"
            else:
                final_passed = bool(primary.passed and primary.verdict == "PASS")
                final_verdict = "PASS" if final_passed else "FAIL"
                resolution_source = "primary_review"

        # Unsupported abstentions and non-released answers cannot pass unless explicitly non-applicable with full support
        if item.status in {"ABSTAIN", "UNSUPPORTED"} and not (
            (secondary or primary).non_applicable_explained and final_passed
        ):
            final_passed = False
            final_verdict = "FAIL_ABSTAIN_OR_UNSUPPORTED"

        suite_counter = suite_totals.setdefault(key.suite, Counter())
        suite_counter["total"] += 1
        suite_counter["passed"] += int(final_passed)
        suite_counter[f"verdict:{final_verdict}"] += 1
        if item.status == "VERIFIED" and not final_passed:
            suite_counter["verified_but_incorrect"] += 1
            overall["verified_but_incorrect"] += 1
        if item.status == "PARTIAL" and final_passed:
            suite_counter["partial_but_complete"] += 1
            overall["partial_but_complete"] += 1
        overall["total"] += 1
        overall["passed"] += int(final_passed)
        overall[f"verdict:{final_verdict}"] += 1

        records.append({
            "review_id": rev_id,
            "suite": key.suite,
            "id": key.id,
            "issuer": key.issuer,
            "prediction_sha256": prediction_sha256,
            "question_sha256": item.question_sha256,
            "status": item.status,
            "measurement": item.measurement,
            "final_verdict": final_verdict,
            "passed": final_passed,
            "resolution_source": resolution_source,
            "primary_judgment": primary.model_dump(),
            "secondary_judgment": secondary.model_dump() if secondary is not None else None,
            "benchmark_discrepancy": discrepancy_map.get(rev_id),
        })

    by_suite = {}
    for suite, counts in sorted(suite_totals.items()):
        total = counts["total"]
        by_suite[suite] = {
            "total": total,
            "independently_correct": counts["passed"],
            "independent_accuracy": round(counts["passed"] / total, 6) if total else 0.0,
            "verified_but_incorrect": counts["verified_but_incorrect"],
            "partial_but_complete": counts["partial_but_complete"],
        }

    combined_total = overall["total"]
    return {
        "protocol_version": ADJUDICATION_PROTOCOL_VERSION,
        "prediction_sha256": prediction_sha256,
        "combined": {
            "total": combined_total,
            "independently_correct": overall["passed"],
            "independent_accuracy": round(overall["passed"] / combined_total, 6) if combined_total else 0.0,
            "verified_but_incorrect": overall["verified_but_incorrect"],
            "partial_but_complete": overall["partial_but_complete"],
            "disputed_count": len(dispute_ids),
            "secondary_reviewed_count": len(secondary_map),
            "benchmark_discrepancy_count": len(discrepancy_map),
        },
        "by_suite": by_suite,
        "records": records,
    }
