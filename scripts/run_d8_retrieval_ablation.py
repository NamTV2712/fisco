"""Run and score label-separated D8 retrieval ablations on FinanceBench splits."""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import os
import random
from pathlib import Path
from statistics import mean
from time import perf_counter
from typing import Any

from configs.financebench import (
    P1_EMBEDDING_CODE_REPOSITORY, P1_EMBEDDING_CODE_REVISION, P1_EMBEDDING_REVISION,
    P1_PAGE_CACHE, P1_RUN,
)
from src.retrieval.canonical_json import canonical_json_bytes, canonical_sha256, sha256_file
from src.retrieval.embedder import MODEL_NAME as EMBEDDING_MODEL_NAME
from src.retrieval.frozen_dense import RETRIEVAL_POLICIES
from src.retrieval.retrieval_timing import STAGE_KEYS, RetrievalTimingRecorder
from src.runtime.financebench_workspace import load_financebench_runtime


def _questions(path: Path) -> list[dict[str, Any]]:
    rows = [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]
    if not rows or any(set(row) - {"case_id", "question", "language", "mode"} for row in rows):
        raise ValueError("Question file is empty or contains fields outside the label-free runtime contract")
    ids = [row.get("case_id") for row in rows]
    if len(ids) != len(set(ids)) or any(not isinstance(row.get("question"), str) for row in rows):
        raise ValueError("Question IDs must be unique and each row must have a question")
    return rows


def _source_fingerprint() -> tuple[str, str | None]:
    import subprocess

    revision = None
    try:
        revision = subprocess.run(
            ["git", "rev-parse", "HEAD"], check=True, capture_output=True, text=True,
        ).stdout.strip()
        listed = subprocess.run(
            ["git", "ls-files", "--cached", "--others", "--exclude-standard", "-z"],
            check=True, capture_output=True,
        ).stdout.split(b"\0")
        paths = [Path(item.decode("utf-8")) for item in listed if item]
    except (OSError, subprocess.CalledProcessError):
        paths = [path for root in (Path("configs"), Path("scripts"), Path("src"), Path("tests"))
                 if root.exists() for path in root.rglob("*") if path.is_file()]
    digest = hashlib.sha256()
    for path in sorted(set(paths), key=lambda item: item.as_posix().casefold()):
        normalized = path.as_posix().casefold()
        if (not path.is_file() or normalized.startswith(("data/", ".local/", ".venv/", ".git/", "docs/"))
                or path.name.casefold() in {".env", ".env.local"}
                or path.suffix.casefold() in {".md", ".pem", ".key", ".pfx"}):
            continue
        digest.update(path.as_posix().encode("utf-8"))
        digest.update(b"\0")
        digest.update(hashlib.sha256(path.read_bytes()).digest())
    return f"sha256:{digest.hexdigest()}", revision


def _append(stream, record: dict[str, Any], digest) -> None:
    payload = canonical_json_bytes(record) + b"\n"
    stream.write(payload)
    stream.flush()
    os.fsync(stream.fileno())
    digest.update(payload)


def predict(args: argparse.Namespace) -> None:
    questions = _questions(args.questions)
    runtime = load_financebench_runtime(
        args.workspace, args.questions, retrieval_policy=args.retrieval_policy,
        p1_run=args.p1_run, statement_pages=args.statement_pages,
        retrieval_sidecar_dir=args.retrieval_sidecar_dir, threads=args.threads,
    )
    retriever = runtime.graph.retriever
    if retriever is None:
        raise RuntimeError("The D8 runtime has no configured retriever")
    retriever.retrieve("annual financial statements", top_k=1)
    recorder: RetrievalTimingRecorder | None = None
    if hasattr(retriever, "timing_recorder"):
        recorder = RetrievalTimingRecorder()
        retriever.timing_recorder = recorder
    source_fingerprint, revision = _source_fingerprint()
    manifest = {
        "type": "manifest",
        "schema": "filingscope-d8-retrieval-ablation-v1",
        "source_revision": revision,
        "source_fingerprint": source_fingerprint,
        "workspace_sha256": runtime.workspace_manifest_sha256,
        "corpus_fingerprint": runtime.corpus_fingerprint,
        "index_id": runtime.index_id,
        "input_sha256": runtime.input_sha256,
        "questions_sha256": sha256_file(args.questions),
        "embedding_model_id": EMBEDDING_MODEL_NAME,
        "embedding_model_revision": P1_EMBEDDING_REVISION,
        "embedding_code_repository": P1_EMBEDDING_CODE_REPOSITORY,
        "embedding_code_revision": P1_EMBEDDING_CODE_REVISION,
        "retrieval_policy": runtime.retrieval_policy,
        "retrieval_manifest_sha256": runtime.retrieval_manifest_sha256,
        "reranker_model_id": runtime.reranker_model_id,
        "reranker_revision": runtime.reranker_revision,
        "candidate_depth_per_task": args.candidate_depth,
        "threads": args.threads,
        "label_access": "none; runtime workspace only",
    }
    if args.output.exists():
        raise FileExistsError(f"Refusing to overwrite retrieval receipt: {args.output}")
    args.output.parent.mkdir(parents=True, exist_ok=True)
    record_digest = hashlib.sha256()
    case_ids: list[str] = []
    try:
        with args.output.open("xb") as stream:
            _append(stream, manifest, hashlib.sha256())
            for row in questions:
                started = perf_counter()
                route = runtime.graph.router.route(
                    row["question"], source_inventory=runtime.graph.source_inventory,
                )
                tasks: list[dict[str, Any]] = []
                plan = route.research_plan
                if route.selected_path.value != "UNSUPPORTED" and plan is not None:
                    for task in plan.tasks:
                        if task.query is None:
                            continue
                        scope = tuple(task.target_document_ids) if retriever.supports_document_scope else ()
                        if recorder is not None:
                            recorder.drain()
                        task_started = perf_counter()
                        found = retriever.retrieve(
                            task.query, top_k=args.candidate_depth,
                            **({"document_ids": scope} if scope else {}),
                        )
                        drained = recorder.drain() if recorder is not None else []
                        timing_meta = drained[-1] if drained else {}
                        tasks.append({
                            "task_id": task.task_id,
                            "metric_id": task.metric_id,
                            "period": task.period,
                            "query": task.query,
                            "source_document_ids": list(scope),
                            "latency_ms": round((perf_counter() - task_started) * 1000, 3),
                            "branch": timing_meta.get("branch"),
                            "dense_pool_size": timing_meta.get("dense_pool_size"),
                            "sparse_hit_count": timing_meta.get("sparse_hit_count"),
                            "rerank_pair_count": timing_meta.get("rerank_pair_count"),
                            "stages_ms": timing_meta.get("stages_ms", {}),
                            "candidates": [
                                {
                                    "chunk_id": item["chunk_id"],
                                    "document_id": item.get("document_id"),
                                    "page_number": item.get("page_number"),
                                    "score": float(item.get("score", 0.0)),
                                    "score_kind": item.get("score_kind"),
                                    "dense_score": item.get("dense_score"),
                                    "sparse_score": item.get("sparse_score"),
                                    "fusion_score": item.get("fusion_score"),
                                    "cross_encoder_score": item.get("cross_encoder_score"),
                                    "retrieval_method": item.get("retrieval_method"),
                                }
                                for item in found
                            ],
                        })
                record = {
                    "type": "case",
                    "case_id": row["case_id"],
                    "question": row["question"],
                    "route": route.selected_path.value,
                    "route_reason_codes": list(route.decision.reason_codes),
                    "planned_retrieval_calls": route.planned_retrieval_calls,
                    "actual_probe_calls": len(tasks),
                    "tasks": tasks,
                    "retrieval_latency_ms": round(sum(float(task["latency_ms"]) for task in tasks), 3),
                    "latency_ms": round((perf_counter() - started) * 1000, 3),
                }
                _append(stream, record, record_digest)
                case_ids.append(row["case_id"])
            complete = {
                "type": "complete",
                "case_count": len(case_ids),
                "case_ids_sha256": canonical_sha256(sorted(case_ids)),
                "case_records_sha256": f"sha256:{record_digest.hexdigest()}",
            }
            _append(stream, complete, hashlib.sha256())
    finally:
        if recorder is not None:
            retriever.timing_recorder = None
    print(json.dumps({"output": str(args.output), "sha256": sha256_file(args.output), "cases": len(case_ids)}))


def _read_receipt(path: Path) -> tuple[dict[str, Any], dict[str, dict[str, Any]]]:
    rows = [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]
    if len(rows) < 2 or rows[0].get("type") != "manifest" or rows[-1].get("type") != "complete":
        raise ValueError("Retrieval receipt is incomplete")
    manifest, complete = rows[0], rows[-1]
    cases = rows[1:-1]
    digest = hashlib.sha256(b"".join(canonical_json_bytes(row) + b"\n" for row in cases))
    ids = [row.get("case_id") for row in cases]
    if (len(cases) != complete.get("case_count") or len(ids) != len(set(ids))
            or canonical_sha256(sorted(ids)) != complete.get("case_ids_sha256")
            or f"sha256:{digest.hexdigest()}" != complete.get("case_records_sha256")):
        raise ValueError("Retrieval receipt checksum or coverage mismatch")
    return manifest, {row["case_id"]: row for row in cases}


def _merged_pages(case: dict[str, Any]) -> list[tuple[str, int]]:
    task_pages: list[list[tuple[str, int]]] = []
    for task in case["tasks"]:
        pages: list[tuple[str, int]] = []
        seen: set[tuple[str, int]] = set()
        for item in task["candidates"]:
            document, page = item.get("document_id"), item.get("page_number")
            if isinstance(document, str) and type(page) is int and (document, page) not in seen:
                seen.add((document, page))
                pages.append((document, page))
        task_pages.append(pages)
    merged: list[tuple[str, int]] = []
    seen_pages: set[tuple[str, int]] = set()
    depth = max((len(pages) for pages in task_pages), default=0)
    for rank in range(depth):
        for pages in task_pages:
            if rank < len(pages) and pages[rank] not in seen_pages:
                seen_pages.add(pages[rank])
                merged.append(pages[rank])
    return merged


def _ndcg(ranked: list[tuple[str, int]], gold: set[tuple[str, int]], k: int) -> float:
    dcg = sum(1 / math.log2(rank + 2) for rank, page in enumerate(ranked[:k]) if page in gold)
    ideal_count = min(k, len(gold))
    ideal = sum(1 / math.log2(rank + 2) for rank in range(ideal_count))
    return dcg / ideal if ideal else 0.0


def _percentile(values: list[float], percentile: float) -> float:
    if not values:
        return 0.0
    ordered = sorted(values)
    index = min(len(ordered) - 1, max(0, math.ceil(percentile * len(ordered)) - 1))
    return ordered[index]


def _stage_latency_summary(tasks: list[dict[str, Any]]) -> dict[str, dict[str, float | int]]:
    summary: dict[str, dict[str, float | int]] = {}
    for key in STAGE_KEYS:
        values = [float(task["stages_ms"][key]) for task in tasks if key in (task.get("stages_ms") or {})]
        if values:
            summary[key] = {
                "count": len(values),
                "p50_ms": round(_percentile(values, 0.50), 3),
                "p95_ms": round(_percentile(values, 0.95), 3),
                "mean_ms": round(mean(values), 3),
            }
    return summary


def score(args: argparse.Namespace) -> None:
    runtime_dir = args.workspace.resolve()
    root = runtime_dir.parent
    freeze = json.loads((root / "freeze.json").read_bytes())
    labels_path = root / "scoring" / "labels.json"
    if sha256_file(labels_path) != freeze["labels"]:
        raise ValueError("FinanceBench label file differs from the frozen scoring receipt")
    manifest, cases = _read_receipt(args.predictions)
    workspace_manifest = json.loads((runtime_dir / "workspace.json").read_bytes())
    if (manifest.get("workspace_sha256") != sha256_file(runtime_dir / "workspace.json")
            or manifest.get("input_sha256") != workspace_manifest.get("inputs_sha256")
            or manifest.get("corpus_fingerprint") != workspace_manifest.get("corpus_fingerprint")
            or manifest.get("index_id") != workspace_manifest.get("index_id")):
        raise ValueError("Retrieval predictions do not match the frozen FinanceBench runtime")
    question_file_hashes = workspace_manifest.get("question_files_sha256", {})
    split = next((name for name, digest in question_file_hashes.items()
                  if digest == manifest.get("questions_sha256")), None)
    if split is None:
        raise ValueError("Retrieval receipt is not bound to one frozen question split")
    all_labels = json.loads(labels_path.read_bytes())
    labels = {case_id: label for case_id, label in all_labels.items() if label.get("split") == split}
    if set(cases) != set(labels):
        raise ValueError("Retrieval predictions must cover the same frozen question split as the labels")

    by_case: dict[str, dict[str, Any]] = {}
    for case_id, case in cases.items():
        gold = {(item["doc_name"], item["evidence_page_num"]) for item in labels[case_id]["evidence"]}
        ranked = _merged_pages(case)
        values = {}
        for k in (5, 10, 50, 100):
            hits = gold.intersection(ranked[:k])
            values[f"recall_at_{k}"] = len(hits) / len(gold)
            values[f"all_evidence_at_{k}"] = int(hits == gold)
        first_hit = next((index + 1 for index, page in enumerate(ranked) if page in gold), None)
        values["mrr"] = 1 / first_hit if first_hit else 0.0
        values["ndcg_at_5"] = _ndcg(ranked, gold, 5)
        values["ndcg_at_10"] = _ndcg(ranked, gold, 10)
        gold_documents = {document for document, _ in gold}
        values["document_hit_at_10"] = int(any(page[0] in gold_documents for page in ranked[:10]))
        values["ranked_page_count"] = len(ranked)
        values["retrieval_latency_ms"] = case["retrieval_latency_ms"]
        values["request_probe_latency_ms"] = case["latency_ms"]
        values["route"] = case["route"]
        values["company"] = labels[case_id]["company"]
        by_case[case_id] = values

    metric_names = [
        "recall_at_5", "recall_at_10", "recall_at_50", "recall_at_100",
        "all_evidence_at_5", "all_evidence_at_10", "all_evidence_at_50", "all_evidence_at_100",
        "mrr", "ndcg_at_5", "ndcg_at_10", "document_hit_at_10",
    ]
    groups: dict[str, list[str]] = {split: list(by_case)}
    groups["overall"] = list(by_case)
    retrieval_called_ids = [
        case_id for case_id in by_case if cases[case_id]["retrieval_latency_ms"] > 0
    ]
    if retrieval_called_ids:
        groups["retrieval_called"] = retrieval_called_ids
    summary = {}
    for group, ids in groups.items():
        group_tasks = [task for case_id in ids for task in cases[case_id]["tasks"]]
        call_latencies = [float(task["latency_ms"]) for task in group_tasks]
        retrieved_cases = [by_case[case_id]["retrieval_latency_ms"] for case_id in ids
                           if by_case[case_id]["retrieval_latency_ms"] > 0]
        request_latencies = [by_case[case_id]["request_probe_latency_ms"] for case_id in ids]
        summary[group] = {
            "n": len(ids),
            "retrieval_question_count": len(retrieved_cases),
            "retrieval_call_count": len(call_latencies),
            "retrieval_call_p50_ms": _percentile(call_latencies, 0.50),
            "retrieval_call_p95_ms": _percentile(call_latencies, 0.95),
            "per_question_retrieval_p50_ms": _percentile(retrieved_cases, 0.50),
            "per_question_retrieval_p95_ms": _percentile(retrieved_cases, 0.95),
            "request_probe_p95_ms": _percentile(request_latencies, 0.95),
            "stage_latency_ms": _stage_latency_summary(group_tasks),
            "unsupported_route_count": sum(by_case[case_id]["route"] == "UNSUPPORTED" for case_id in ids),
            **{name: mean(by_case[case_id][name] for case_id in ids) for name in metric_names},
        }
    result = {
        "schema": "filingscope-d8-retrieval-score-v2",
        "scorer_sha256": sha256_file(Path(__file__)),
        "predictions_sha256": sha256_file(args.predictions),
        "labels_sha256": sha256_file(labels_path),
        "workspace_sha256": manifest["workspace_sha256"],
        "questions_sha256": manifest["questions_sha256"],
        "retrieval_policy": manifest["retrieval_policy"],
        "retrieval_manifest_sha256": manifest.get("retrieval_manifest_sha256"),
        "reranker_model_id": manifest.get("reranker_model_id"),
        "reranker_revision": manifest.get("reranker_revision"),
        "split": split,
        "groups": summary,
        "cases": by_case,
    }
    if args.output.exists():
        raise FileExistsError(f"Refusing to overwrite retrieval score: {args.output}")
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_bytes(canonical_json_bytes(result) + b"\n")
    print(json.dumps({"output": str(args.output), "sha256": sha256_file(args.output), "groups": summary}))


def _comparison_case_ids(
    baseline_cases: dict[str, dict[str, Any]],
    challenger_cases: dict[str, dict[str, Any]],
    population: str,
) -> list[str]:
    baseline_ids = set(baseline_cases)
    challenger_ids = set(challenger_cases)
    if baseline_ids != challenger_ids:
        raise ValueError("Paired retrieval scores do not cover identical cases")
    if population == "all":
        return sorted(baseline_ids)
    if population != "retrieval_called":
        raise ValueError(f"Unknown retrieval comparison population: {population}")
    baseline_retrieved = {
        case_id for case_id in baseline_ids
        if baseline_cases[case_id]["retrieval_latency_ms"] > 0
    }
    challenger_retrieved = {
        case_id for case_id in challenger_ids
        if challenger_cases[case_id]["retrieval_latency_ms"] > 0
    }
    if baseline_retrieved != challenger_retrieved:
        raise ValueError("Paired retrieval policies have different retrieval-called populations")
    if not baseline_retrieved:
        raise ValueError("The retrieval-called comparison population is empty")
    return sorted(baseline_retrieved)


def compare(args: argparse.Namespace) -> None:
    baseline = json.loads(args.baseline.read_bytes())
    challenger = json.loads(args.challenger.read_bytes())
    for key in ("labels_sha256", "workspace_sha256", "questions_sha256", "split"):
        if baseline.get(key) != challenger.get(key):
            raise ValueError(f"Paired retrieval scores differ in {key}")
    if baseline.get("retrieval_policy") == challenger.get("retrieval_policy"):
        raise ValueError("A retrieval ablation requires two different policies")
    population = getattr(args, "population", "all")
    common_ids = _comparison_case_ids(baseline["cases"], challenger["cases"], population)
    clusters = sorted({baseline["cases"][case_id]["company"] for case_id in common_ids})
    deltas = {
        metric: {case_id: challenger["cases"][case_id][metric] - baseline["cases"][case_id][metric]
                 for case_id in common_ids}
        for metric in ("recall_at_10", "all_evidence_at_10", "mrr", "ndcg_at_10")
    }
    randomizer = random.Random(args.seed)
    bootstrap_values: dict[str, list[float]] = {metric: [] for metric in deltas}
    cases_by_company = {
        company: [case_id for case_id in common_ids if baseline["cases"][case_id]["company"] == company]
        for company in clusters
    }
    for _ in range(args.bootstrap_resamples):
        sampled_companies = [randomizer.choice(clusters) for _ in clusters]
        sampled_cases = [case_id for company in sampled_companies for case_id in cases_by_company[company]]
        for metric, delta_by_case in deltas.items():
            bootstrap_values[metric].append(mean(delta_by_case[case_id] for case_id in sampled_cases))
    intervals = {}
    for metric, values in bootstrap_values.items():
        values.sort()
        intervals[metric] = {
            "mean_delta": mean(deltas[metric].values()),
            "issuer_cluster_bootstrap_95pct": [
                values[math.floor(0.025 * (len(values) - 1))],
                values[math.ceil(0.975 * (len(values) - 1))],
            ],
        }
    result = {
        "schema": "filingscope-d8-retrieval-paired-comparison-v2",
        "baseline_policy": baseline["retrieval_policy"],
        "challenger_policy": challenger["retrieval_policy"],
        "population": population,
        "split": baseline["split"],
        "case_count": len(common_ids),
        "full_case_count": len(baseline["cases"]),
        "issuer_cluster_count": len(clusters),
        "bootstrap_resamples": args.bootstrap_resamples,
        "seed": args.seed,
        "metrics": intervals,
    }
    if args.output.exists():
        raise FileExistsError(f"Refusing to overwrite paired comparison: {args.output}")
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_bytes(canonical_json_bytes(result) + b"\n")
    print(json.dumps({"output": str(args.output), **result}, sort_keys=True))


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    run = commands.add_parser("predict", help="Create label-free per-query retrieval receipts")
    run.add_argument("--workspace", type=Path, required=True, help="FinanceBench runtime directory; no scoring files read")
    run.add_argument("--questions", type=Path, required=True)
    run.add_argument("--retrieval-policy", choices=tuple(sorted(RETRIEVAL_POLICIES)), required=True)
    run.add_argument("--retrieval-sidecar-dir", type=Path)
    run.add_argument("--p1-run", type=Path, default=P1_RUN)
    run.add_argument("--statement-pages", type=Path, default=P1_PAGE_CACHE)
    run.add_argument("--candidate-depth", type=int, choices=(10, 50, 100), default=100)
    run.add_argument("--threads", type=int, default=6)
    run.add_argument("--output", type=Path, required=True)
    run.set_defaults(func=predict)
    scoring = commands.add_parser("score", help="Score a completed candidate receipt outside the runtime process")
    scoring.add_argument("--workspace", type=Path, required=True)
    scoring.add_argument("--predictions", type=Path, required=True)
    scoring.add_argument("--output", type=Path, required=True)
    scoring.set_defaults(func=score)
    paired = commands.add_parser("compare", help="Paired issuer-cluster bootstrap for two scored retrieval arms")
    paired.add_argument("--baseline", type=Path, required=True)
    paired.add_argument("--challenger", type=Path, required=True)
    paired.add_argument("--bootstrap-resamples", type=int, default=10_000)
    paired.add_argument("--seed", type=int, default=20261123)
    paired.add_argument(
        "--population", choices=("all", "retrieval_called"), default="all",
        help="Compare all questions (including unrouted zeros) or only questions that invoked retrieval",
    )
    paired.add_argument("--output", type=Path, required=True)
    paired.set_defaults(func=compare)
    args = parser.parse_args()
    if hasattr(args, "candidate_depth") and not 1 <= args.threads <= 16:
        parser.error("--threads must be between 1 and 16")
    if getattr(args, "bootstrap_resamples", 1) < 1:
        parser.error("--bootstrap-resamples must be positive")
    args.func(args)


if __name__ == "__main__":
    main()
