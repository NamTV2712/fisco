"""Cross-check every frozen M14 audit row against a separate SEC fact resolver."""

from __future__ import annotations

import argparse
import json
from collections import Counter, defaultdict
from pathlib import Path
from typing import Any

from scripts.evaluate_m14 import _interval
from src.evaluation.m14_sec_reference import ReferenceUnavailable, SecReference, matches_value
from src.ingestion.sec_corpus import SourceCache
from src.retrieval.canonical_json import canonical_json_bytes, sha256_file


def read(path: Path) -> dict[str, Any]:
    return json.loads(path.read_bytes())


def save(path: Path, data: dict[str, Any]) -> None:
    SourceCache._atomic_write(path, canonical_json_bytes(data))


def supports_citations(
    reference: SecReference, cell: dict[str, Any], sources: dict[str, Any], cutoff: str,
) -> bool:
    linked = [sources.get(str(source_id)) for source_id in cell.get("source_ids") or ()]
    if not linked or any(not source or not reference.supports_source(source, cutoff) for source in linked):
        return False
    accessions = set(cell.get("operand_accessions") or ())
    return not accessions or accessions == {source["accession"] for source in linked}


def audit(replay: Path, cache_dir: Path) -> dict[str, Any]:
    coverage = read(replay / "coverage.json")
    sample_path = replay / "audit-sample.json"
    sample_digest = sha256_file(sample_path)
    if coverage["audit_sample_sha256"] != sample_digest:
        raise ValueError("The audit sample does not match the frozen replay receipt.")
    sample = read(sample_path)
    rows = sample["sampled_cells"]
    if len(rows) != 300 or len({(row["cik"], row["fiscal_period"], row["metric_id"]) for row in rows}) != 300:
        raise ValueError("Expected the complete, unique 300-cell frozen sample.")

    groups = defaultdict(list)
    for row in rows:
        groups[row["ticker"]].append(row)

    cache = SourceCache(cache_dir / "cache", None)
    audited = []
    provenance = {}
    for ticker, group in sorted(groups.items()):
        info = coverage["issuer_artifacts"][ticker]
        grid_path = replay / f"grid-{ticker}.json"
        if info["file"] != grid_path.name or sha256_file(grid_path) != info["sha256"]:
            raise ValueError(f"Grid does not match the frozen receipt for {ticker}.")
        grid = read(grid_path)
        cutoff = grid["knowledge_as_of"]
        if grid["revision_policy"] != "as_originally_reported":
            raise ValueError("This reference independently resolves originally filed quarters.")
        sources = {str(row["id"]): row for row in grid["sources"]}
        reference = SecReference(cache, group[0]["cik"])
        provenance[ticker] = {"cik": reference.cik, **reference.provenance}
        for cell in group:
            released = cell["status"] == "verified"
            verified_citations = supports_citations(reference, cell, sources, cutoff) if released else None
            try:
                expected = reference.quarter(cell["metric_id"], cell["fiscal_period"], cutoff)
                failure = None
            except ReferenceUnavailable as exc:
                expected, failure = None, str(exc)
            concordant = matches_value(expected, cell) if released and expected else None
            audited.append({
                "ticker": ticker, "cik": cell["cik"], "period": cell["fiscal_period"], "metric_id": cell["metric_id"],
                "stratum": cell["stratum"], "sampling_weight": cell["sampling_weight"], "released": released,
                "output": {key: cell.get(key) for key in ("value", "unit", "period_start", "period_end", "reason")},
                "reference": expected.to_dict() if expected else None, "reference_unavailable": failure,
                "value_and_scope_match": concordant, "source_metadata_and_digest_match": verified_citations,
            })

    domains = {
        "value_match_on_released_with_reference": (
            lambda r: r["released"] and r["reference"] is not None, lambda r: r["value_and_scope_match"] is True,
        ),
        "released_value_and_source_confirmed": (
            lambda r: r["released"], lambda r: r["value_and_scope_match"] is True and r["source_metadata_and_digest_match"] is True,
        ),
        "value_and_source_coverage_on_reference_resolvable": (
            lambda r: r["reference"] is not None,
            lambda r: r["value_and_scope_match"] is True and r["source_metadata_and_digest_match"] is True,
        ),
        "source_match_on_released": (lambda r: r["released"], lambda r: r["source_metadata_and_digest_match"] is True),
    }
    metrics = {}
    for name, (in_domain, passes) in domains.items():
        eligible = [row for row in audited if in_domain(row)]
        den = [row["sampling_weight"] for row in eligible]
        num = [row["sampling_weight"] if passes(row) else 0.0 for row in eligible]
        count = sum(passes(row) for row in eligible)
        metrics[name] = {
            "numerator": count, "denominator": len(eligible),
            "weighted_numerator": sum(num), "weighted_denominator": sum(den),
            "weighted_rate": sum(num) / sum(den) if den else None,
            "approximate_ci95": _interval(num, den),
        }

    return {
        "schema": "filingscope-m14-automated-sec-audit-v1", "method": "sec_companyfacts_submissions_primary_filing_digest",
        "sample_sha256": sample_digest, "replay_receipt_sha256": sha256_file(replay / "coverage.json"),
        "reference_resolvable": sum(row["reference"] is not None for row in audited), "sample_size": len(audited),
        "unresolved_references": dict(Counter(row["reference_unavailable"] for row in audited if row["reference_unavailable"])),
        "withheld_with_reference": sum(not row["released"] and row["reference"] is not None for row in audited),
        "numeric_mismatches": sum(row["value_and_scope_match"] is False for row in audited),
        "metrics": metrics, "sources": provenance, "rows": audited,
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--replay", required=True, type=Path)
    parser.add_argument("--cache", required=True, type=Path)
    parser.add_argument("--output", required=True, type=Path)
    args = parser.parse_args()
    result = audit(args.replay, args.cache)
    save(args.output, result)
    print(json.dumps({key: result[key] for key in ("sample_size", "reference_resolvable", "numeric_mismatches", "metrics")}, indent=2))
    print(sha256_file(args.output))


if __name__ == "__main__":
    main()
