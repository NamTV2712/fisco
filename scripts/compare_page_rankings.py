"""Compare two frozen FinanceBench page rankings with paired cluster intervals."""

from __future__ import annotations

import argparse
import json
from collections import defaultdict
from pathlib import Path

import numpy as np

from src.retrieval.canonical_json import canonical_json_bytes, sha256_file


def _read(path: Path) -> dict:
    return json.loads(path.read_bytes())


def _case_metrics(labels: dict, ranking: dict) -> dict[str, dict[str, float]]:
    result = {}
    for case_id, label in labels.items():
        gold = {(row["doc_name"], row["evidence_page_num"]) for row in label["evidence"]}
        if not gold:
            raise ValueError(f"Case {case_id} has no annotated evidence pages")
        observed = {
            (str(row[0]), int(row[1])) for row in ranking["cases"][case_id]["pages"]
        }
        hits = gold.intersection(observed)
        result[case_id] = {
            "recall_at_10": len(hits) / len(gold),
            "all_evidence_at_10": float(gold == hits),
        }
    return result


def _cluster_bootstrap_ci(
    differences: dict[str, float], company_by_case: dict[str, str], *, samples: int, seed: int,
) -> tuple[float, float]:
    cases_by_company: dict[str, list[str]] = defaultdict(list)
    for case_id, company in company_by_case.items():
        cases_by_company[company].append(case_id)
    companies = sorted(cases_by_company)
    if not companies:
        raise ValueError("The requested split has no company clusters")
    generator = np.random.default_rng(seed)
    means = np.empty(samples, dtype=np.float64)
    for index in range(samples):
        selected = generator.choice(companies, size=len(companies), replace=True)
        values = [differences[case] for company in selected for case in cases_by_company[company]]
        means[index] = float(np.mean(values))
    lower, upper = np.quantile(means, (0.025, 0.975))
    return float(lower), float(upper)


def compare(
    bundle: Path,
    baseline_path: Path,
    candidate_path: Path,
    output: Path,
    *,
    baseline_name: str = "baseline",
    candidate_name: str = "candidate",
    bootstrap_samples: int = 10_000,
    seed: int = 20_261_122,
) -> dict:
    bundle = bundle.resolve()
    freeze = _read(bundle / "freeze.json")
    inputs_path = bundle / "runtime/inputs.json"
    labels_path = bundle / "scoring/labels.json"
    inputs_hash = sha256_file(inputs_path)
    if inputs_hash != freeze["inputs"] or sha256_file(labels_path) != freeze["labels"]:
        raise ValueError("FinanceBench inputs or labels differ from the frozen bundle")
    labels = _read(labels_path)
    paths = {baseline_name: baseline_path, candidate_name: candidate_path}
    if len(paths) != 2 or any(not name.strip() for name in paths):
        raise ValueError("Baseline and candidate names must be distinct and non-empty")
    rankings = {name: _read(path) for name, path in paths.items()}
    expected_ids = set(labels)
    for name, ranking in rankings.items():
        if ranking.get("inputs") != inputs_hash or set(ranking.get("cases", {})) != expected_ids:
            raise ValueError(f"{name} ranking does not match the frozen question cohort")

    per_arm = {name: _case_metrics(labels, ranking) for name, ranking in rankings.items()}
    splits = {
        "overall": list(labels),
        **{
            split: [case for case, label in labels.items() if label["split"] == split]
            for split in ("development", "validation", "held_out")
        },
    }
    baseline_name, candidate_name = tuple(paths)
    metrics = {}
    bootstrap_index = 0
    for split, case_ids in splits.items():
        if not case_ids:
            continue
        company_by_case = {case: labels[case]["company"] for case in case_ids}
        differences_by_metric = {}
        for metric in ("recall_at_10", "all_evidence_at_10"):
            differences = {
                case: per_arm[candidate_name][case][metric] - per_arm[baseline_name][case][metric]
                for case in case_ids
            }
            interval = _cluster_bootstrap_ci(
                differences, company_by_case, samples=bootstrap_samples,
                seed=seed + bootstrap_index,
            )
            bootstrap_index += 1
            differences_by_metric[metric] = {
                "mean": float(np.mean(list(differences.values()))),
                "ci95_cluster_bootstrap": list(interval),
            }
        metrics[split] = {
            "n": len(case_ids),
            "company_clusters": len(set(company_by_case.values())),
            "arms": {
                name: {
                    metric: float(np.mean([per_arm[name][case][metric] for case in case_ids]))
                    for metric in ("recall_at_10", "all_evidence_at_10")
                }
                for name in paths
            },
            "paired_differences_candidate_minus_baseline": differences_by_metric,
        }

    result = {
        "schema": "filingscope-financebench-page-ranking-comparison-v1",
        "freeze_sha256": sha256_file(bundle / "freeze.json"),
        "inputs_sha256": inputs_hash,
        "labels_sha256": sha256_file(labels_path),
        "rankings": {
            name: {"path": str(path), "sha256": sha256_file(path)} for name, path in paths.items()
        },
        "metric_definitions": {
            "recall_at_10": "relevant physical PDF pages retrieved in top 10 / judged relevant pages",
            "all_evidence_at_10": "1 when every judged relevant page appears in top 10, otherwise 0",
            "bootstrap": "paired query differences; sample company clusters with replacement",
        },
        "bootstrap_samples": bootstrap_samples,
        "bootstrap_seed": seed,
        "metrics": metrics,
    }
    if output.exists():
        raise ValueError("Comparison output already exists; choose a fresh path")
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_bytes(canonical_json_bytes(result) + b"\n")
    return result


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--bundle", type=Path, required=True)
    parser.add_argument("--baseline", type=Path, required=True)
    parser.add_argument("--candidate", type=Path, required=True)
    parser.add_argument("--baseline-name", default="baseline")
    parser.add_argument("--candidate-name", default="candidate")
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--bootstrap-samples", type=int, default=10_000)
    parser.add_argument("--seed", type=int, default=20_261_122)
    args = parser.parse_args()
    if args.bootstrap_samples < 100:
        parser.error("--bootstrap-samples must be at least 100")
    result = compare(
        args.bundle, args.baseline, args.candidate, args.output,
        baseline_name=args.baseline_name, candidate_name=args.candidate_name,
        bootstrap_samples=args.bootstrap_samples, seed=args.seed,
    )
    print(json.dumps(result["metrics"], indent=2, sort_keys=True))


if __name__ == "__main__":
    main()
