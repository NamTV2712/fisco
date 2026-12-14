"""Recompute preflight eligibility outside the prediction worker, without reference labels."""

from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
from decimal import Decimal
from pathlib import Path

from src.evaluation.filing_adjudication import (
    AdjudicationJudgment,
    export_review_package,
    reconcile_adjudications,
    verify_frozen_scorers,
)
from src.evaluation.qualification_receipts import load_frozen_predictions, sha256_bytes


def sha256_file(path):
    return sha256_bytes(path.read_bytes())


ROOT = Path(__file__).resolve().parents[1]
BASE = (
    ROOT
    / ".local/milestones/financebench-final-quality/893bc8a16eeb5896e2646a5d87ce276d23927671/final-report"
)
LOCKS = {
    "predictions.jsonl": "0c6ef6470b903e6700c35892d89032b0de7abfb14612a7f972fe7b43757632c2",
    "independent-review.jsonl": "4746785050ad91c70c35c3535b9ea18d3418511e6dd9342fb916ef7edd97ae9c",
    "dispute-review.jsonl": "bae02dc43b06901e2025068e0afe40c9905b86ef7afe6d7fdbbd3fc1e3fbed83",
    "questions.jsonl": "00f1b6a641002a1930da8c68228aa7f734aae0eadf02c45eb626cffe325f9b4b",
}


def integrity_errors(row):
    if row["measurement"] != "EXECUTED":
        return ["unmeasured"]
    errors = []
    if row.get("status") == "PARTIAL" and (row["verification"] or {}).get("reason_codes"):
        errors.append("incomplete_answer")
    if not row["answer"].strip() or "missing / unverified:" in row["answer"].lower():
        errors.append("empty_or_diagnostic")
    sources = {s["id"]: s for s in row["sources"]}
    claims = (row["verification"] or {}).get("claims", [])
    if not claims or len(sources) != len(row["sources"]):
        errors.append("missing_claims_or_duplicate_sources")
    calculations = {}
    linked = set()
    for calc in row["calculations"]:
        if calc["id"] in calculations:
            errors.append("invalid_dag")
        calculations[calc["id"]] = set(calc.get("depends_on_calculation_ids", []))
        calc_inputs = [t["source_id"] for t in calc.get("inputs", []) if t.get("source_id")]
        linked.update(calc_inputs)
        # Gate 6: Derived-claim provenance requires formula, unit, and input evidence/dependencies
        if (
            ("formula" in calc and not (calc.get("formula") or "").strip())
            or ("unit" in calc and not (calc.get("unit") or "").strip())
            or (not calc_inputs and not calc.get("depends_on_calculation_ids"))
        ):
            errors.append("incomplete_calculation_provenance")
        # Gate 2: Segment/category/cash-flow rankings must compare at least 2 distinct candidates
        op_name = str(calc.get("operation") or "")
        if any(tag in op_name for tag in ("ranking", "business_line_", "domestic_category_")):
            if len(set(calc_inputs)) < 2 and "reconcil" not in op_name:
                errors.append("incomplete_ranking_universe")
    from graphlib import TopologicalSorter, CycleError

    try:
        if set(TopologicalSorter(calculations).static_order()) != set(calculations):
            errors.append("missing_dag_input")
    except CycleError:
        errors.append("cyclic_dag")
    # Gate 5: Presentation integrity — reject truncated unbalanced note fragments in rendered answers
    if re.search(r"\((?:see\s+)?notes?\s+\(", row["answer"], re.I) or re.search(
        r"\b(?:inventories|liabilities|assets|revenue|income)\s+\((?:see\s+)?notes?\s*(?:\(|$)",
        row["answer"],
        re.I,
    ):
        errors.append("malformed_row_label")
    # Gate 7 (WP8 H.5): Detect unlinked causal/management explanations citing only table cells (01902-style)
    for claim in claims:
        if claim.get("calculation_id") and claim["calculation_id"] not in calculations:
            errors.append("missing_calculation")
        if claim["status"] != "SUPPORTED" or not claim.get("source_ids"):
            errors.append("unsupported_claim")
        stmt = str(claim.get("statement") or "")
        if re.search(r"\b(?:was driven primarily by|driven primarily by|primarily due to)\b", stmt, re.I):
            claim_srcs = [sources.get(sid, {}) for sid in claim.get("source_ids", ())]
            has_text_source = any(
                str(s.get("source_type") or "").lower() != "table_evidence"
                and not s.get("table_cell_id")
                for s in claim_srcs
            )
            if claim_srcs and not has_text_source:
                errors.append("unlinked_management_explanation")
        linked.update(claim["source_ids"])
    # Gate 8 (WP8 H.5): Reject internal debugging text or contradictory temporal claims
    ans_low = row["answer"].casefold()
    if any(tok in ans_low for tok in ("traceback (most recent", "candidate_id=", "debug_trace")):
        errors.append("internal_debug_text_leaked")
    if (
        re.search(r"\bcompleted\b.{0,80}\b(?:19|20)\d{2}\b", ans_low)
        and re.search(r"\bis currently spinning off\b", ans_low)
    ):
        errors.append("contradictory_temporal_statement")
    # Gate 1: Require BOTH physical reopening AND valid serialized normalized offsets
    coord_report = row.get("citation_coordinate_integrity") or {}
    if coord_report.get("failures"):
        errors.append("normalized_span_invalid")
    for sid in linked:
        s = sources.get(sid, {})
        if (
            s.get("span_reopened") is not True
            or not s.get("resolved_pdf_sha256")
            or not s.get("resolved_raw_span")
            or s.get("pdf_sha256")
            and s["pdf_sha256"] != s["resolved_pdf_sha256"]
        ):
            errors.append("citation_not_reopened")
        if s.get("page_text_span") is not None and s.get("normalized_span_valid") is False:
            errors.append("normalized_span_invalid")
    return sorted(set(errors))


def _review(directory, items):
    package, keys = export_review_package(directory / "predictions.jsonl", items)

    def judgments(name):
        return [
            AdjudicationJudgment.model_validate_json(line)
            for line in (directory / name).read_bytes().splitlines()
        ]

    primary = judgments("independent-review.jsonl")
    secondary = judgments("dispute-review.jsonl")
    result = reconcile_adjudications(
        package, keys, primary, secondary_judgments=secondary
    )
    if result["combined"]["disputed_count"] != len(secondary) or any(
        j.verdict == "UNRESOLVED" for j in secondary
    ):
        raise ValueError("Unresolved disputes")
    if any(j.passed and not j.filing_citations for j in primary + secondary):
        raise ValueError("Missing independent filing citations")
    return {r["id"] for r in result["records"] if r["passed"]}


def quality_gate(protected, passed, errors):
    eligible = passed - set(errors)
    return (
        len(protected) == 75
        and protected <= eligible
        and len(eligible) >= 100
        and len(eligible - protected) >= 25
    )


def prepare_preflight(offline, items, rows, digest, manifest):
    """Deterministic projected cohort for review only. Never included in a final run."""
    from src.evaluation.qualification_receipts import freeze_predictions

    gaps = tuple(
        q
        for q, row in zip(items, rows, strict=True)
        if row["measurement"] == "UNMEASURED" and row.get("prepared_context")
    )
    if not gaps:
        return offline, rows
    pilot = (
        ROOT
        / ".local/milestones/financebench-quality-v2/pilot"
        / digest
        / manifest["prompt"][:16]
        / "auto"
    )
    if not (pilot / "predictions.sha256").exists():
        return offline, rows
    binding = json.loads((pilot / "candidate-manifest.json").read_bytes())
    if (
        binding["offline_sha256"] != digest
        or binding["effort"] != "auto"
        or binding["prompt"] != manifest["prompt"]
        or binding["git_sha"] != manifest["git_sha"]
        or not binding["clean_candidate"]
        or binding["mode"] != "gap_pilot"
        or binding["questions_sha256"] != sha256_file(pilot / "questions.jsonl")
    ):
        raise ValueError("Invalid or stale gap pilot")
    _, pilot_rows = load_frozen_predictions(pilot / "predictions.jsonl", gaps)
    replacements = {r["id"]: r for r in pilot_rows}
    projected = [replacements.get(r["id"], r) for r in rows]
    review = offline / "projected-preflight"
    freeze_predictions(review / "predictions.jsonl", projected, items)
    return review, projected


def diagnose(directory, sha):
    from scripts.financebench_105 import roster

    verify_frozen_scorers()
    if any(sha256_file(BASE / k) != v for k, v in LOCKS.items()):
        raise ValueError("Prior evidence changed")
    items = roster()
    protected = _review(BASE, items)
    manifest = json.loads((directory / "candidate-manifest.json").read_bytes())
    digest, rows = load_frozen_predictions(directory / "predictions.jsonl", items)
    summary = json.loads((directory / "summary.json").read_bytes())
    if (
        manifest["mode"] != "offline"
        or summary["mode"] != "offline"
        or summary["prediction_sha256"] != digest
        or manifest["questions_sha256"] != sha256_file(directory / "questions.jsonl")
        or manifest["questions_sha256"] != LOCKS["questions.jsonl"]
        or manifest["retrieval_policy"]
        != "statement + scoped page hybrid/" + os.getenv("FISCO_READER_POLICY", "R0")
        or manifest["corpus"]
        != json.loads((BASE / "candidate-manifest.json").read_bytes())["corpus"]
    ):
        raise ValueError("Preflight provenance mismatch")
    directory, rows = prepare_preflight(directory, items, rows, digest, manifest)
    errors = {r["id"]: e for r in rows if (e := integrity_errors(r))}
    reviewed = (directory / "independent-review.jsonl").exists() and (
        directory / "dispute-review.jsonl"
    ).exists()
    passed = _review(directory, items) if reviewed else set()
    bound = (
        manifest["git_sha"] == summary["git_sha"] == sha
        and manifest.get("clean_candidate") is True
    )
    return dict(
        candidate=sha,
        bound=bound,
        review_directory=str(directory),
        prediction_sha256=sha256_file(directory / "predictions.jsonl"),
        errors=errors,
        protected_at_risk=sorted(protected & set(errors)),
        reviewed=reviewed,
        independent_passes=len(passed) if reviewed else None,
        protected_losses=sorted(protected - passed) if reviewed else None,
        ready=bound and reviewed and quality_gate(protected, passed, errors),
    )


def authorize(args, sha):
    if (
        not args.readiness_manifest
        or not args.budget_db
        or not Decimal(0) < args.approved_cap_usd <= Decimal(5)
    ):
        raise ValueError(
            "Require readiness manifest, shared ledger and cumulative authorization up to USD 5"
        )
    path = args.readiness_manifest.resolve()
    data = json.loads(path.read_bytes())
    if (
        data["candidate"] != sha
        or data["rates_sha256"] != sha256_file(args.approved_rates)
        or Path(data["budget_db"]).resolve() != args.budget_db.resolve()
        or Path(data["output"]).resolve() != args.out
        or args.budget_db.resolve()
        != (
            ROOT / ".local/milestones/financebench-quality-v2/shared-provider.sqlite"
        ).resolve()
        or not args.budget_db.is_file()
        or Decimal(data["cap_usd"]) != args.approved_cap_usd
    ):
        raise ValueError("Authorization binding mismatch")
    preflight = path.parent
    report = diagnose(preflight, sha)
    review = Path(report["review_directory"])
    for name in (
        "predictions.jsonl",
        "candidate-manifest.json",
        "independent-review.jsonl",
        "dispute-review.jsonl",
    ):
        if data["hashes"][name] != sha256_file(
            (preflight if name == "candidate-manifest.json" else review) / name
        ):
            raise ValueError("Preflight receipt changed")
    if review != preflight:
        pilot = (
            ROOT
            / ".local/milestones/financebench-quality-v2/pilot"
            / sha256_file(preflight / "predictions.jsonl")
        )
        prefix = json.loads((preflight / "candidate-manifest.json").read_bytes())[
            "prompt"
        ][:16]
        if (
            json.loads((pilot / prefix / "auto/candidate-manifest.json").read_bytes())[
                "rates"
            ]
            != data["rates_sha256"]
        ):
            raise ValueError("Pilot and final rates differ")
    if not report["ready"]:
        raise ValueError("Financial readiness gate failed")
    from scripts.qualify_product import _budget

    budget = _budget(args).report()
    if (
        budget["pending_micros"]
        or budget["charged_micros"] >= args.approved_cap_usd * 1_000_000
    ):
        raise ValueError("Ledger has pending requests or exhausted cap")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", type=Path)
    args = parser.parse_args()
    sha = subprocess.check_output(
        ["git", "rev-parse", "HEAD"], cwd=ROOT, text=True
    ).strip()
    result = diagnose(args.directory, sha)
    print(json.dumps(result, indent=2))
    if not result["ready"]:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
