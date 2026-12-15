"""Citation lineage classification and zero-denominator-safe integrity accounting (WP9).

Separates original filing sources, valid upstream calculation lineage references,
authorized question constants, and unresolved references without ever silently
dropping missing source IDs or reporting 100% reopening on a zero denominator.
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import Any

from src.verification.citation_resolver import CitationResolver


def classify_and_annotate_citations(
    row: dict[str, Any],
    execution: Any,
    pages: Any,
) -> dict[str, Any]:
    """Annotate every emitted and linked source reference with strict lineage classification."""
    sources = {str(s["id"]): s for s in (row.get("sources") or []) if s.get("id")}
    ledger_snap = getattr(execution, "ledger_snapshot", None)
    ledger_records = {
        rec.evidence_id: rec
        for rec in (getattr(ledger_snap, "evidence_records", ()) or ())
    }
    valid_calc_ids = {
        str(c.get("id") or c.get("calculation_id") or "")
        for c in (row.get("calculations") or [])
        if c.get("id") or c.get("calculation_id")
    }
    valid_calc_ids.update(
        str(getattr(c, "calculation_id", "") or "")
        for c in (getattr(ledger_snap, "calculations", ()) or ())
        if getattr(c, "calculation_id", None)
    )
    valid_calc_ids.discard("")

    linked: set[str] = set()
    for claim in (row.get("verification") or {}).get("claims", ()):
        if claim.get("status") == "SUPPORTED":
            for sid in claim.get("source_ids", ()):
                if sid:
                    linked.add(str(sid))
    for calc in row.get("calculations", ()):
        for term in calc.get("inputs", ()):
            sid = term.get("source_id")
            if sid:
                linked.add(str(sid))

    # Also inspect any emitted sources directly if linked set is empty on a verified/partial row
    if not linked and sources:
        linked.update(sources.keys())

    span_failures: list[dict[str, Any]] = []
    missing_source_ids: list[str] = []
    valid_calc_deps: list[str] = []
    auth_constants: list[str] = []
    lineage_records: list[dict[str, Any]] = []

    span_checked = 0
    span_reopened = 0
    raw_span_reopened = 0
    span_norm_valid = 0

    for eid in sorted(linked):
        src = sources.get(eid)
        if src is not None:
            span_checked += 1
            rec = ledger_records.get(eid)
            pl = dict(src)
            if rec is not None:
                pl.setdefault("page_text_span", rec.page_text_span)
                pl.setdefault("raw_text_span", rec.raw_text_span)
                pl.setdefault("raw_value", rec.raw_value)
                pl.setdefault("pdf_extraction", rec.pdf_extraction)
                pl.setdefault("pdf_sha256", rec.pdf_sha256)
                pl.setdefault("table_cell_id", rec.table_cell_id)
                pl.setdefault("calculation_id", rec.calculation_id)
            res = CitationResolver.resolve(pl, pages)
            src["span_reopened"] = res.reopened
            src["resolved_raw_span"] = res.resolved_span
            src["resolved_normalized_span"] = res.resolved_normalized_span
            src["normalized_span_valid"] = res.normalized_span_valid
            src["resolved_pdf_sha256"] = res.pdf_sha256
            src["span_match_method"] = res.match_method
            src["lineage_class"] = "verified_original_filing_source"
            if res.reopened:
                span_reopened += 1
            if res.resolved_span is not None:
                raw_span_reopened += 1
            if res.normalized_span_valid is True:
                span_norm_valid += 1
            lineage_records.append(
                {
                    "reference_id": eid,
                    "lineage_class": "verified_original_filing_source",
                    "reopened": res.reopened,
                    "normalized_span_valid": res.normalized_span_valid,
                }
            )
            if not res.reopened or res.normalized_span_valid is False:
                span_failures.append(
                    {
                        "source_id": eid,
                        "lineage_class": "verified_original_filing_source",
                        "document": src.get("document"),
                        "page": src.get("page"),
                        "match_method": res.match_method,
                        "normalized_span_valid": res.normalized_span_valid,
                    }
                )
        elif eid in valid_calc_ids or eid.startswith(("calc-", "calc_", "node-")):
            valid_calc_deps.append(eid)
            lineage_records.append(
                {
                    "reference_id": eid,
                    "lineage_class": "valid_upstream_calculation",
                    "reopened": True,
                }
            )
        elif eid.startswith(("const:", "question_constant:", "literal:")):
            auth_constants.append(eid)
            lineage_records.append(
                {
                    "reference_id": eid,
                    "lineage_class": "authorized_question_constant",
                    "reopened": True,
                }
            )
        else:
            missing_source_ids.append(eid)
            lineage_records.append(
                {
                    "reference_id": eid,
                    "lineage_class": "unresolved_reference",
                    "reopened": False,
                }
            )
            span_failures.append(
                {
                    "source_id": eid,
                    "lineage_class": "unresolved_reference",
                    "document": None,
                    "page": None,
                    "match_method": "missing_source_id",
                    "normalized_span_valid": False,
                }
            )

    if span_checked > 0:
        reopening_rate: float | None = round(span_reopened / span_checked, 6)
        reopening_status = "MEASURED"
        semantic_support: bool | None = (
            span_reopened == span_checked and not missing_source_ids and not span_failures
        )
    else:
        reopening_rate = None
        reopening_status = "NOT_APPLICABLE" if not missing_source_ids else "UNRESOLVED_REFERENCES_ONLY"
        semantic_support = False if missing_source_ids else None

    integrity = {
        "checked": span_checked,
        "reopened": span_reopened,
        "raw_span_reopened": raw_span_reopened,
        "normalized_valid": span_norm_valid,
        "valid_calculation_dependencies": len(valid_calc_deps),
        "authorized_question_constants": len(auth_constants),
        "missing_source_ids": missing_source_ids,
        "unresolved_reference_count": len(missing_source_ids),
        "reopening_rate": reopening_rate,
        "reopening_status": reopening_status,
        "semantic_citation_support": semantic_support,
        "failures": span_failures,
        "lineage": lineage_records,
    }
    row["citation_coordinate_integrity"] = integrity
    return integrity


def aggregate_citation_integrity(rows: Sequence[dict[str, Any]]) -> dict[str, Any]:
    """Aggregate citation integrity across a cohort with explicit zero-denominator guards."""
    checked = reopened = raw_reopened = norm_valid = calc_deps = constants = unresolved = 0
    cases_with_failures = 0
    cases_with_unresolved = 0
    for row in rows:
        ci = row.get("citation_coordinate_integrity") or {}
        checked += int(ci.get("checked") or 0)
        reopened += int(ci.get("reopened") or 0)
        raw_reopened += int(ci.get("raw_span_reopened") or 0)
        norm_valid += int(ci.get("normalized_valid") or 0)
        calc_deps += int(ci.get("valid_calculation_dependencies") or 0)
        constants += int(ci.get("authorized_question_constants") or 0)
        unres = int(ci.get("unresolved_reference_count") or len(ci.get("missing_source_ids") or ()))
        unresolved += unres
        if unres > 0:
            cases_with_unresolved += 1
        if ci.get("failures"):
            cases_with_failures += 1

    if checked > 0:
        reopening_rate: float | None = round(reopened / checked, 6)
        raw_rate: float | None = round(raw_reopened / checked, 6)
        norm_rate: float | None = round(norm_valid / checked, 6)
        status = "MEASURED"
    else:
        reopening_rate = None
        raw_rate = None
        norm_rate = None
        status = "NOT_APPLICABLE"

    return {
        "row_count": len(rows),
        "checked": checked,
        "reopened": reopened,
        "raw_span_reopened": raw_reopened,
        "normalized_valid": norm_valid,
        "valid_calculation_dependencies": calc_deps,
        "authorized_question_constants": constants,
        "unresolved_reference_count": unresolved,
        "cases_with_unresolved_references": cases_with_unresolved,
        "cases_with_citation_failures": cases_with_failures,
        "reopening_rate": reopening_rate,
        "raw_span_reopening_rate": raw_rate,
        "normalized_span_validity_rate": norm_rate,
        "measurement_status": status,
    }
