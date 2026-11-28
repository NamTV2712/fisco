"""Predict frozen M14 tasks or score separately supplied reviewer judgments."""

from __future__ import annotations

import argparse
import json
import math
import random
from collections import Counter, defaultdict
from pathlib import Path

from src.evaluation.m10_harness import build_exposure_register
from src.ingestion.company_facts import normalize_cik
from src.ingestion.sec_client import assert_issuer_not_reserved
from src.ingestion.sec_corpus import SourceCache
from src.retrieval.canonical_json import canonical_json_bytes, sha256_file
from src.runtime.live_sec import LiveSecService


TASKS = {"period_specific": 36, "cross_company": 36, "disclosure_change": 24, "withholding": 24}
POLICIES = ("lexical", "nomic_bm25", "hybrid_minilm", "reviewer_selected")


def _read(path: Path) -> dict:
    return json.loads(path.read_bytes())


def _save(path: Path, payload: dict) -> None:
    SourceCache._atomic_write(path, canonical_json_bytes(payload))


def predict(args: argparse.Namespace) -> dict:
    suite = _read(args.suite)
    if suite.get("schema") != "filingscope-m14-task-suite-v1":
        raise ValueError("Expected an M14 task-suite freeze.")
    tasks = suite["tasks"]
    bilingual = suite["bilingual_intents"]
    if Counter(task["category"] for task in tasks) != TASKS or len(bilingual) != 20:
        raise ValueError("The frozen workload must contain the declared 120 tasks and 20 bilingual intents.")
    if len({r["id"] for r in [*tasks, *bilingual]}) != 140:
        raise ValueError("Task and bilingual intent IDs must be unique.")
    eval_ciks = {normalize_cik(cik) for row in [*tasks, *bilingual] for cik in row["issuer_ciks"]}
    for cik in eval_ciks:
        assert_issuer_not_reserved(cik=cik)
    if not suite["development_ciks"] or len(eval_ciks) < 12:
        raise ValueError("Declare development exposure and at least 12 evaluation issuers.")
    exposure = build_exposure_register(
        benchmark_id=suite["benchmark_id"], dev_issuers=suite["development_ciks"], eval_issuers=sorted(eval_ciks),
    )
    if not exposure["clean_separation"]:
        raise ValueError("The evaluation contains an exposed or reserved issuer.")
    if args.oracle:
        oracle = _read(args.oracle)
        if oracle.get("suite_sha256") != sha256_file(args.suite):
            raise ValueError("Reviewer-selected evidence belongs to a different task freeze.")
        oracle = oracle["evidence_ids"]
    else:
        oracle = {}
    service = LiveSecService(root=args.cache, client=None)
    outputs = []
    for row in tasks:
        variants = POLICIES if row["category"] == "disclosure_change" else ("live_sec",)
        arms = {}
        for variant in variants:
            if variant == "reviewer_selected" and row["id"] not in oracle:
                arms[variant] = {"status": "NOT_EVALUATED", "reason": "reviewer evidence unavailable"}
                continue
            try:
                if variant == "live_sec":
                    answer = service.answer_live_question(row["question"], knowledge_as_of=row["knowledge_as_of"])
                else:
                    answer = service.explain_margin_change(
                        **row["margin_request"], knowledge_as_of=row["knowledge_as_of"], policy=variant,
                        reviewer_selected_ids=oracle.get(row["id"]) if variant == "reviewer_selected" else None,
                    )
            except Exception as exc:
                answer = {"status": "ERROR", "reason": type(exc).__name__}
            arms[variant] = answer
        cluster = normalize_cik(row["cluster_cik"])
        if cluster not in {normalize_cik(cik) for cik in row["issuer_ciks"]}:
            raise ValueError("The preregistered cluster must be an issuer in the task.")
        outputs.append({"id": row["id"], "category": row["category"], "cluster": cluster, "arms": arms})
    pairs = []
    for row in bilingual:
        runs = []
        for lang in ("en", "vi"):
            try:
                runs.append(service.answer_live_question(row[lang], language=lang, knowledge_as_of=row["knowledge_as_of"]))
            except Exception as exc:
                runs.append({"status": "ERROR", "reason": type(exc).__name__})

        def typed(result: dict) -> dict:
            return {
                "status": result["status"],
                "cells": [
                    [c.get(k) for k in ("cik", "metric_id", "fiscal_period", "value", "unit", "source_ids", "status")]
                    for c in result.get("cells", [])
                ],
                "evidence": [
                    [s.get(k) for k in ("id", "accession", "content_sha256", "locator_type")]
                    for s in result.get("sources", [])
                ],
                "disposition_reasons": (result.get("verification") or {}).get("reason_codes"),
            }

        en, vi = map(typed, runs)
        pairs.append({"id": row["id"], "en": en, "vi": vi, "agree": en == vi and en["status"] != "ERROR"})
    return {
        "schema": "filingscope-m14-predictions-v1", "suite_sha256": sha256_file(args.suite),
        "oracle_sha256": sha256_file(args.oracle) if args.oracle else None, "exposure": exposure,
        "tasks": outputs, "bilingual_intents": pairs,
        "bilingual_agreement": {"numerator": sum(p["agree"] for p in pairs), "denominator": 20},
    }


def _interval(numerator: list[float], denominator: list[float]) -> list[float] | None:
    """Approximate weighted Wilson interval using Kish effective sample size."""
    weights = [w for w in denominator if w]
    if not weights:
        return None
    p = sum(numerator) / sum(denominator)
    n = sum(weights) ** 2 / sum(w * w for w in weights)
    z = 1.959963984540054
    correction = 1 + z * z / n
    center = (p + z * z / (2 * n)) / correction
    half = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / correction
    return [max(0.0, center - half), min(1.0, center + half)]


def score_audit(args: argparse.Namespace) -> dict:
    sample = _read(args.sample)
    judgments = _read(args.judgments)
    if judgments.get("sample_sha256") != sha256_file(args.sample) or not judgments.get("reviewer"):
        raise ValueError("Require a reviewer judgment file pinned to the sampled cells.")
    expected = {
        (str(row.get("cik") or row.get("ticker")), row["fiscal_period"], row["metric_id"]): row
        for row in sample["sampled_cells"]
    }
    verdicts = {
        (str(row["issuer"]), row["fiscal_period"], row["metric_id"]): row
        for row in judgments["cells"]
    }
    if len(expected) != 300 or len(verdicts) != len(judgments["cells"]) or expected.keys() != verdicts.keys():
        raise ValueError("The reviewer must adjudicate each of the 300 unique sampled cells.")
    domains = {"correct_released": ([], []), "coverage_answerable": ([], [])}
    for key, prediction in expected.items():
        record = verdicts[key]
        if not all(isinstance(record.get(k), bool) for k in ("answerable", "correct", "citation_supported")):
            raise ValueError("Each sampled cell requires typed answerability, correctness and citation judgments.")
        weight = float(prediction["sampling_weight"])
        released = prediction["status"] == "verified"
        correct = released and record["answerable"] and record["correct"] and record["citation_supported"]
        for metric, member in (("correct_released", released), ("coverage_answerable", record["answerable"])):
            numerator, denominator = domains[metric]
            numerator.append(weight if correct else 0.0)
            denominator.append(weight if member else 0.0)
    metrics = {}
    for name, (num, den) in domains.items():
        value = sum(num) / sum(den) if sum(den) else None
        metrics[name] = {
            "weighted_numerator": sum(num), "weighted_denominator": sum(den), "rate": value,
            "approximate_ci95": _interval(num, den), "sampled_domain_count": sum(w > 0 for w in den),
        }
    passed = all(
        metrics[name]["rate"] is not None and metrics[name]["rate"] >= threshold
        for name, threshold in (("correct_released", .99), ("coverage_answerable", .90))
    )
    return {
        "schema": "filingscope-m14-reviewed-audit-v1", "judgments_sha256": sha256_file(args.judgments),
        "sample_sha256": sha256_file(args.sample), "metrics": metrics, "gate_passed": passed,
    }


def score_tasks(args: argparse.Namespace) -> dict:
    predictions = _read(args.predictions)
    judgments = _read(args.judgments)
    if judgments.get("predictions_sha256") != sha256_file(args.predictions) or not judgments.get("reviewer"):
        raise ValueError("Require a reviewer judgment file pinned to these predictions.")
    rows = {row["id"]: row for row in judgments["tasks"]}
    if set(rows) != {row["id"] for row in predictions["tasks"]} or len(rows) != len(judgments["tasks"]):
        raise ValueError("Review every frozen task exactly once.")
    result: dict[str, Counter] = defaultdict(Counter)
    pairs: dict[str, dict[str, list[int]]] = defaultdict(lambda: defaultdict(list))
    isolated_ms: dict[str, list[float]] = defaultdict(list)
    model_traces: dict[str, Counter] = defaultdict(Counter)
    for prediction in predictions["tasks"]:
        verdict = rows[prediction["id"]]["arms"]
        active = {k: v for k, v in prediction["arms"].items() if v["status"] != "NOT_EVALUATED"}
        if verdict.keys() != active.keys():
            raise ValueError("Review every evaluated arm.")
        for policy, assessment in verdict.items():
            fields = ("grounded", "incorrect_release", "required_evidence_complete")
            if not all(isinstance(assessment.get(field), bool) for field in fields):
                raise ValueError("Review all required judgment fields.")
            if assessment["grounded"] and (assessment["incorrect_release"] or active[policy]["status"] == "ERROR"):
                raise ValueError("The judgment contradicts the run disposition.")
            for group in (policy, f"{policy}:{prediction['category']}"):
                result[group]["n"] += 1
                for field in fields:
                    result[group][field] += assessment[field]
                result[group]["error"] += active[policy]["status"] == "ERROR"
            trace = active[policy].get("retrieval_trace") or {}
            if isinstance(trace.get("latency_ms"), (int, float)):
                isolated_ms[policy].append(trace["latency_ms"])
                model_traces[policy][trace.get("actual_model_ran") or "missing"] += 1
                model_traces[policy]["fallback_count"] += bool(trace.get("fallback_used"))
            if policy != "lexical" and "lexical" in verdict:
                pairs[policy][prediction["cluster"]].append(int(assessment["grounded"]) - int(verdict["lexical"]["grounded"]))
    rng = random.Random(20261125)
    intervals = {}
    for policy, clusters in sorted(pairs.items()):
        rows_by_cluster = list(clusters.values())
        boosts = []
        for _ in range(10000):
            draws = rng.choices(rows_by_cluster, k=len(rows_by_cluster))
            boosts.append(sum(sum(v) for v in draws) / sum(len(v) for v in draws))
        boosts.sort()
        delta = sum(sum(v) for v in rows_by_cluster)
        timings = sorted(isolated_ms[policy])
        baseline = sorted(isolated_ms["lexical"])
        matched = len(timings) == len(baseline) == sum(len(v) for v in rows_by_cluster)
        ratio = None
        if matched and baseline[math.ceil(.95 * len(baseline)) - 1] > 0:
            rank = math.ceil(.95 * len(baseline)) - 1
            ratio = timings[rank] / baseline[rank]
        improved_issuers = sum(sum(v) > 0 for v in rows_by_cluster)
        intervals[policy] = {
            "issuers": len(clusters), "n": sum(len(v) for v in rows_by_cluster),
            "ci95_paired_rate_delta": [boosts[249], boosts[9749]],
            "grounded_delta": delta, "issuers_with_net_gain": improved_issuers,
            "isolated_p95_ratio": ratio, "actual_model_traces": model_traces[policy],
            "additional_retrieval_ms_per_net_grounded_answer": (
                (sum(timings) - sum(baseline)) / delta if matched and delta > 0 else None
            ),
            "promotion_gate_passed": (
                policy != "reviewer_selected" and delta >= 2 and improved_issuers >= 2 and ratio is not None
                and ratio <= 1.25 and result[policy]["incorrect_release"] == 0 and result[policy]["error"] == 0
                and model_traces[policy]["fallback_count"] == 0
            ),
        }
    return {
        "schema": "filingscope-m14-reviewed-task-score-v1", "predictions_sha256": sha256_file(args.predictions),
        "judgments_sha256": sha256_file(args.judgments), "scores": result, "replay_vs_lexical": intervals,
        "bilingual_agreement": predictions["bilingual_agreement"],
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    modes = parser.add_subparsers(dest="mode", required=True)
    for name, func, required in (
        ("predict", predict, ("suite", "cache")),
        ("score-audit", score_audit, ("sample", "judgments")),
        ("score-tasks", score_tasks, ("predictions", "judgments")),
    ):
        command = modes.add_parser(name)
        for option in (*required, "output"):
            command.add_argument("--" + option, type=Path, required=True)
        if name == "predict":
            command.add_argument("--oracle", type=Path)
        command.set_defaults(func=func)
    args = parser.parse_args()
    result = args.func(args)
    _save(args.output, result)
    print(sha256_file(args.output))
    if result.get("gate_passed") is False:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
