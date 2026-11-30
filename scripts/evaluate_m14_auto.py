"""Freeze, run and score public SEC engineering tasks with deterministic references."""

from __future__ import annotations

import argparse
import json
import math
import random
from collections import Counter, defaultdict
from datetime import date, timedelta
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Any

from scripts.audit_m14_auto import read, save, supports_citations
from scripts.evaluate_m14 import TASKS, predict
from src.evaluation.m14_sec_reference import Reference, SecReference, matches_value
from src.ingestion.sec_client import SECEdgarClient, assert_issuer_not_reserved
from src.ingestion.sec_corpus import MAX_METADATA_BYTES, SourceCache
from src.retrieval.canonical_json import canonical_json_bytes, sha256_file


CUTOFF = "2026-03-31"
ISSUERS = {
    "AXON": "0001069183", "CHWY": "0001766502", "DOCU": "0001261333", "ETSY": "0001370637",
    "HUBS": "0001404655", "NET": "0001477333", "PAYC": "0001590955", "PINS": "0001506293",
    "RBLX": "0001315098", "SNAP": "0001564408", "TTD": "0001671933", "TWLO": "0001447669",
}
WORDED_METRICS = {
    "revenue": ("revenue", "doanh thu"),
    "operating_income": ("operating income", "lợi nhuận hoạt động"),
    "operating_margin": ("operating margin", "biên lợi nhuận hoạt động"),
    "total_assets": ("total assets", "tổng tài sản"),
}
WITHHOLD_REASONS = {
    "before_quarter_end": ("ABSTAIN", "original_period_unavailable"),
    "unsupported_metric": ("UNSUPPORTED", "metric_not_recognized"),
}


def freeze_file(path: Path, payload: dict[str, Any]) -> None:
    if path.exists() and path.read_bytes() != canonical_json_bytes(payload):
        raise ValueError(f"The existing freeze differs. Use a new evaluation directory: {path}")
    save(path, payload)


def make_suite(cache_dir: Path, replay_dir: Path, output: Path, acquire: bool) -> dict[str, SecReference]:
    client = None
    if acquire:
        from configs.settings import settings

        if "@" not in settings.sec_user_agent:
            raise ValueError("Set a contact in SEC_USER_AGENT before acquiring filings.")
        client = SECEdgarClient(settings.sec_user_agent)
    source_cache = SourceCache(cache_dir / "cache", client)
    tickers_path, directory_receipt = source_cache.source(SECEdgarClient.TICKER_MAP_URL, MAX_METADATA_BYTES)
    directory = {row["ticker"]: f"{int(row['cik_str']):010d}" for row in read(tickers_path).values()}
    refs = {}
    for ticker, cik in ISSUERS.items():
        assert_issuer_not_reserved(ticker=ticker, cik=cik)
        if directory[ticker] != cik:
            raise ValueError(f"Issuer directory changed for {ticker}.")
        reference = SecReference(source_cache, cik)
        if acquire:
            # Include later comparative disclosures through the evaluation cutoff for the bilingual route.
            for filing in reference.filings.values():
                if "2024-11-01" <= filing.filed <= CUTOFF:
                    reference.document_digest(filing.accession)
        refs[cik] = reference

    sample = read(replay_dir / "audit-sample.json")
    development_ciks = {row["cik"] for row in sample["sampled_cells"]} | {"0000080424"}
    if development_ciks & set(refs):
        raise ValueError("The public task issuers overlap with the replay or P&G demo.")

    tasks, pairs, references = [], [], {}
    seen_filings = set()

    def expected(ciks: list[str], metric: str, period: str) -> list[dict[str, Any]]:
        values = []
        for cik in ciks:
            reference = refs[cik].quarter(metric, period, CUTOFF)
            for op in reference.operands:
                seen_filings.add((cik, op.filing.accession))
            values.append({"cik": cik, "metric_id": metric, "period": period, **reference.to_dict()})
        return values

    def task(category: str, tickers: list[str], question: str, target: dict, cutoff: str = CUTOFF, **extra: Any) -> None:
        task_id = f"m14-auto-{len(tasks) + 1:03d}"
        ciks = [ISSUERS[ticker] for ticker in tickers]
        tasks.append({
            "id": task_id, "category": category, "question": question, "issuer_ciks": ciks,
            "cluster_cik": ciks[0], "knowledge_as_of": cutoff, **extra,
        })
        references[task_id] = {"cutoff": cutoff, **target}

    for index, (ticker, cik) in enumerate(ISSUERS.items()):
        lead = f"CIK {cik}"
        peer = list(ISSUERS)[(index + 1) % len(ISSUERS)]
        peer_cik = ISSUERS[peer]
        second = f"CIK {peer_cik}"
        for period, metric in (("Q2 FY2025", "revenue"), ("Q3 FY2025", "operating_income"), ("Q3 FY2025", "total_assets")):
            label = WORDED_METRICS[metric][0]
            task("period_specific", [ticker], f"What was the {label} of {lead} in {period} as originally reported?",
                 {"kind": "cells", "cells": expected([cik], metric, period)})
        for period, metric in (("Q1 FY2025", "revenue"), ("Q2 FY2025", "operating_margin"), ("Q3 FY2025", "total_assets")):
            label = WORDED_METRICS[metric][0]
            task("cross_company", [ticker, peer], f"Compare the {label} of {lead} and {second} in {period} as originally reported.",
                 {"kind": "cells", "cells": expected([cik, peer_cik], metric, period)})
        for quarter in (2, 3):
            period, prior_period = f"Q{quarter} FY2025", f"Q{quarter} FY2024"
            reference = refs[cik]
            filing = reference.filing(2025, quarter, CUTOFF)
            current = reference.quarter("operating_margin", period, CUTOFF)
            prior = reference.quarter("operating_margin", prior_period, CUTOFF)
            for op in current.operands + prior.operands:
                seen_filings.add((cik, op.filing.accession))
            question = f"Why did consolidated GAAP operating margin change for {lead} in {period}?"
            task("disclosure_change", [ticker], question, {
                "kind": "margin", "cik": cik, "period": period, "prior_period": prior_period,
                "accession": filing.accession, "filing_url": filing.url,
                "start_margin_pct": str(prior.value * 100), "end_margin_pct": str(current.value * 100),
                "delta_bp": str((current.value - prior.value) * 10000),
            }, margin_request={
                "question": question, "issuer": cik, "accession": filing.accession, "period_label": period,
                "metric_id": "operating_margin", "segment_scope": "consolidated", "reporting_basis": "GAAP",
            })
        q3_end = refs[cik].filing(2025, 3, CUTOFF).end
        early = (date.fromisoformat(q3_end) - timedelta(days=1)).isoformat()
        task("withholding", [ticker], f"What were the total assets of {lead} in Q3 FY2025 as originally reported?",
             {"kind": "withhold", "basis": "before_quarter_end", "cik": cik, "period_end": q3_end}, early)
        task("withholding", [ticker], f"What was the number of paying subscribers of {lead} in Q2 FY2025?",
             {"kind": "withhold", "basis": "unsupported_metric", "cik": cik})

        variants = [("Q1 FY2025", "revenue", [cik])]
        if index < 4:
            variants.extend([("Q3 FY2025", "operating_margin", [cik, peer_cik]), ("Q1 FY2025", "total_assets", [cik])])
        for period, metric, ciks in variants:
            pair_id = f"m14-auto-bilingual-{len(pairs) + 1:02d}"
            en, vi = WORDED_METRICS[metric]
            english = f"What was the {en} of {lead} in {period} as originally reported?"
            vietnamese = f"{vi.capitalize()} của {lead} trong {period} theo báo cáo gốc là bao nhiêu?"
            if len(ciks) == 2:
                english = f"Compare the {en} of {lead} and {second} in {period} as originally reported."
                vietnamese = f"So sánh {vi} của {lead} và {second} trong {period} theo báo cáo gốc."
            pairs.append({"id": pair_id, "issuer_ciks": ciks, "knowledge_as_of": CUTOFF, "en": english, "vi": vietnamese})
            references[pair_id] = {"kind": "cells", "cutoff": CUTOFF, "cells": expected(ciks, metric, period)}

    if Counter(row["category"] for row in tasks) != TASKS or len(pairs) != 20:
        raise ValueError("The automatic suite does not match the M14 task allocation.")
    suite_file = output / "task-suite.json"
    freeze_file(suite_file, {
        "schema": "filingscope-m14-task-suite-v1", "benchmark_id": "m14-public-sec-automatic-v2",
        "development_ciks": sorted(development_ciks), "tasks": tasks, "bilingual_intents": pairs,
    })
    documents = {}
    for cik, accession in sorted(seen_filings):
        documents[refs[cik].filings[accession].url] = refs[cik].document_digest(accession)
    freeze_file(output / "task-reference.json", {
        "schema": "filingscope-m14-automated-task-references-v1", "suite_sha256": sha256_file(suite_file),
        "issuer_directory_sha256": directory_receipt["sha256"], "cutoff": CUTOFF,
        "issuer_sources": {cik: ref.provenance for cik, ref in refs.items()}, "filing_sha256": documents,
        "references": references,
    })
    print(f"Frozen {len(tasks)} tasks and {len(pairs)} bilingual pairs, {len(documents)} filed documents", flush=True)
    return refs


def values_match(rows: list[dict[str, Any]], expected: list[dict[str, Any]], *, check_period_dates: bool) -> bool:
    keys = ("cik", "metric_id", "fiscal_period")
    index = {tuple(row.get(key) for key in keys): row for row in rows}
    if len(index) != len(rows) or len(rows) != len(expected):
        return False
    for wanted in expected:
        row = index.get((wanted["cik"], wanted["metric_id"], wanted["period"]))
        if row is None or row["status"] != "verified":
            return False
        if not check_period_dates:
            row = {**row, "period_start": wanted["start"], "period_end": wanted["end"]}
        reference = Reference(Decimal(wanted["value"]), wanted["unit"], wanted["start"], wanted["end"], ())
        if not matches_value(reference, row):
            return False
    return True


def margin_matches(answer: dict[str, Any], wanted: dict[str, Any], documents: dict[str, str]) -> tuple[bool, bool]:
    evidence = answer.get("primary_evidence") or {}
    filing = answer.get("selected_filing") or {}
    scope_correct = (
        answer.get("cik") == wanted["cik"] and answer.get("current_period") == wanted["period"]
        and answer.get("prior_period") == wanted["prior_period"]
        and answer.get("metric_id") == "operating_margin" and answer.get("segment_scope") == "consolidated"
        and answer.get("period_scope") == "three_months" and answer.get("reporting_basis") == "GAAP"
        and filing.get("accession") == wanted["accession"]
    )
    reference_url = wanted["filing_url"]
    evidence_correct = scope_correct and (
        evidence.get("accession") == wanted["accession"] and evidence.get("official_url") == reference_url
        and evidence.get("content_sha256") == documents[reference_url] and bool(evidence.get("unit_id"))
    )
    try:
        start, end, change = (Decimal(str(answer.get(key))) for key in ("start_margin_pct", "end_margin_pct", "net_change_bp"))
        if not all(value.is_finite() for value in (start, end, change)):
            return False, evidence_correct
        # A quoted percentage can be imprecise by half the last displayed digit.
        start_bound, end_bound = (Decimal(10) ** value.as_tuple().exponent / 2 for value in (start, end))
        matches = (
            abs(start - Decimal(wanted["start_margin_pct"])) <= start_bound
            and abs(end - Decimal(wanted["end_margin_pct"])) <= end_bound
            and abs(change - (end - start) * 100) <= Decimal("0.5")
        )
        return scope_correct and matches, evidence_correct
    except InvalidOperation:
        return False, evidence_correct


def grade(predictions: dict[str, Any], gold: dict[str, Any], refs: dict[str, SecReference]) -> dict[str, Any]:
    if predictions["suite_sha256"] != gold["suite_sha256"]:
        raise ValueError("Predictions and reference belong to different freezes.")
    counts = defaultdict(Counter)
    timings: dict[str, list[float]] = defaultdict(list)
    executions: dict[str, Counter] = defaultdict(Counter)
    model_revisions: dict[str, set[str]] = defaultdict(set)
    paired: dict[str, dict[str, list[int]]] = defaultdict(lambda: defaultdict(list))
    rows = []
    for task in predictions["tasks"]:
        wanted = gold["references"][task["id"]]
        outcomes = {}
        for policy, response in task["arms"].items():
            status = response["status"]
            if status == "NOT_EVALUATED":
                continue
            kind = wanted["kind"]
            group = counts[f"{task['category']}:{policy}"]
            group["n"] += 1
            numeric, source = False, False
            if kind == "cells" and status == "VERIFIED":
                cells = response.get("cells") or []
                numeric = values_match(cells, wanted["cells"], check_period_dates=True)
                sources = {str(row["id"]): row for row in response.get("sources") or []}
                original = {
                    (row["cik"], row["metric_id"], row["period"]): {item["accession"] for item in row["operands"]}
                    for row in wanted["cells"]
                }
                source = bool(cells) and all(
                    row["cik"] in refs and supports_citations(refs[row["cik"]], row, sources, wanted["cutoff"])
                    and {sources[str(sid)]["accession"] for sid in row["source_ids"]}
                    == original.get((row["cik"], row["metric_id"], row["fiscal_period"]))
                    for row in cells
                )
            elif kind == "withhold":
                reason = (response.get("verification") or {}).get("reason_codes", ())
                expected_status, expected_reason = WITHHOLD_REASONS[wanted["basis"]]
                numeric = status == expected_status and expected_reason in reason
                source = numeric
            elif kind == "margin" and status in {"VERIFIED", "PARTIAL"}:
                numeric, source = margin_matches(response, wanted, gold["filing_sha256"])
            trace = response.get("retrieval_trace") or {}
            if isinstance(trace.get("latency_ms"), (int, float)):
                timings[policy].append(trace["latency_ms"])
                counter = executions[policy]
                counter[f"path: {trace.get('actual_model_ran') or 'unknown'}"] += 1
                counter["reranker_pairs_total"] += int(trace.get("reranker_pairs") or 0)
                counter["reranker_pairs_max"] = max(counter["reranker_pairs_max"], int(trace.get("reranker_pairs") or 0))
                for key in ("embedding_revision", "embedding_code_revision", "reranker_revision"):
                    if trace.get(key):
                        model_revisions[policy].add(f"{key}: {trace[key]}")
            group[f"status_{status}"] += 1
            group["number_or_expected_withholding_match"] += numeric
            group["number_and_source_match"] += numeric and source
            group["incorrect_verified_release"] += status == "VERIFIED" and not (numeric and source)
            group["fallback"] += bool(trace.get("fallback_used"))
            outcomes[policy] = int(numeric and source)
            rows.append({
                "id": task["id"], "category": task["category"], "policy": policy, "status": status,
                "number_or_expected_withholding_match": numeric, "source_match": source,
                "reasons": (response.get("verification") or {}).get("reason_codes", ()),
                "actual_model_ran": trace.get("actual_model_ran"), "reranker_pairs": trace.get("reranker_pairs"),
            })
        if "lexical" in outcomes:
            for policy in outcomes.keys() - {"lexical"}:
                paired[policy][task["cluster"]].append(outcomes[policy] - outcomes["lexical"])
                baseline = task["arms"]["lexical"].get("retrieval_trace") or {}
                trial = task["arms"][policy].get("retrieval_trace") or {}
                if baseline and trial:
                    executions[policy]["compared_evidence_sets"] += 1
                    executions[policy]["evidence_set_different_from_lexical"] += (
                        set(baseline["selected_evidence_ids"]) != set(trial["selected_evidence_ids"])
                    )
    matched_both = 0
    for pair in predictions["bilingual_intents"]:
        good = []
        for language in ("en", "vi"):
            answer = pair[language]
            cell_keys = ("cik", "metric_id", "fiscal_period", "value", "unit", "source_ids", "status")
            cells = [dict(zip(cell_keys, row, strict=True)) for row in answer["cells"]]
            good.append(answer["status"] == "VERIFIED" and values_match(
                cells, gold["references"][pair["id"]]["cells"], check_period_dates=False,
            ))
        matched_both += all(good)

    rng = random.Random(20261128)
    comparison = {}
    for policy, issuers in sorted(paired.items()):
        groups = list(issuers.values())
        delta = sum(sum(group) for group in groups)
        boot = []
        for _ in range(10000):
            draw = rng.choices(groups, k=len(groups))
            boot.append(sum(sum(group) for group in draw) / sum(len(group) for group in draw))
        boot.sort()
        comparison[policy] = {"n": sum(map(len, groups)), "issuers": len(groups), "delta": delta,
                              "paired_issuer_bootstrap_ci95": [boot[249], boot[9749]]}

    return {
        "schema": "filingscope-m14-automated-task-score-v1", "suite_sha256": predictions["suite_sha256"],
        "scores": counts, "bilingual": {**predictions["bilingual_agreement"], "both_expected_values": matched_both},
        "retrieval_latency_ms": {policy: {"n": len(values), "p95": sorted(values)[math.ceil(.95 * len(values)) - 1]}
                                 for policy, values in timings.items()},
        "retrieval_executions": executions,
        "retrieval_revisions": {policy: sorted(revisions) for policy, revisions in model_revisions.items()},
        "paired_numeric_and_source_vs_lexical": comparison,
        "rows": rows, "driver_faithfulness": "requires_review",
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--cache", required=True, type=Path)
    parser.add_argument("--replay", required=True, type=Path)
    parser.add_argument("--output", required=True, type=Path)
    parser.add_argument("--acquire", action="store_true")
    stages = parser.add_mutually_exclusive_group()
    stages.add_argument("--prepare-only", action="store_true")
    stages.add_argument("--score-only", action="store_true")
    args = parser.parse_args()
    refs = make_suite(args.cache, args.replay, args.output, args.acquire)
    if args.prepare_only:
        return
    suite_path = args.output / "task-suite.json"
    reference_path = args.output / "task-reference.json"
    output_path = args.output / "task-predictions.json"
    if args.score_only:
        predictions = read(output_path)
    else:
        predictions = predict(argparse.Namespace(suite=suite_path, cache=args.cache, oracle=None))
        save(output_path, predictions)
    result = grade(predictions, read(reference_path), refs)
    result["predictions_sha256"] = sha256_file(output_path)
    result["reference_sha256"] = sha256_file(reference_path)
    save(args.output / "task-score.json", result)
    print(json.dumps({key: result[key] for key in ("bilingual", "scores", "retrieval_latency_ms")}, indent=2))


if __name__ == "__main__":
    main()
