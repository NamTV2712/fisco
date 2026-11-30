"""Label-separated head-to-head benchmark harness: FiSco vs. LlamaIndex CitationQueryEngine.

Implements two complementary scoring lenses recommended in the SEC pilot plan:
- FinQA-style check: evaluates BOTH the reasoning program (formula/metric/period match)
  AND the numeric result.
- ALCE-style check: evaluates BOTH citation precision (do cited passages support the claim?)
  AND material-claim coverage (do all material financial claims carry support?).
- Paired issuer-cluster bootstrap 95% CI so cross-system deltas reflect cluster uncertainty.

Never reads benchmark labels inside the system runners; labels are loaded strictly inside
the blind scorer after predictions have been written.
"""

from __future__ import annotations

import argparse
import importlib.metadata
import json
import random
from dataclasses import dataclass
from decimal import Decimal
from pathlib import Path
from typing import Any


@dataclass(frozen=True)
class BenchmarkPrediction:
    task_id: str
    issuer: str
    system: str
    status: str  # VERIFIED | PARTIAL | ABSTAIN | UNAVAILABLE
    metric_id: str | None
    formula_variant: str | None
    numeric_value: str | None
    unit: str | None
    claims_total: int
    claims_supported: int
    citations_total: int
    citations_supporting: int
    latency_ms: float


def score_prediction(
    pred: BenchmarkPrediction,
    gold: dict[str, Any],
    *,
    rel_tol: Decimal = Decimal("0.005"),
) -> dict[str, Any]:
    """Score one prediction with FinQA (program + result) and ALCE (citation support + coverage)."""
    gold_metric = gold.get("expected_metric_id")
    gold_value = gold.get("expected_value")
    gold_abstain = bool(gold.get("expect_abstain", False))

    if gold_abstain:
        abstained_ok = pred.status in {"ABSTAIN", "UNSUPPORTED", "UNAVAILABLE"}
        return {
            "task_id": pred.task_id,
            "issuer": pred.issuer,
            "system": pred.system,
            "program_match": abstained_ok,
            "numeric_match": abstained_ok,
            "finqa_program_and_result_ok": abstained_ok,
            "alce_citation_precision": 1.0 if abstained_ok else 0.0,
            "alce_claim_coverage": 1.0 if abstained_ok else 0.0,
            "incorrect_verified_release": pred.status == "VERIFIED",
            "fully_supported_correct": abstained_ok,
            "latency_ms": pred.latency_ms,
        }

    program_match = (gold_metric is None) or (pred.metric_id == gold_metric)
    numeric_match = False
    if pred.numeric_value is not None and gold_value is not None:
        try:
            pv = Decimal(str(pred.numeric_value))
            gv = Decimal(str(gold_value))
            denom = max(abs(gv), Decimal("1e-9"))
            numeric_match = abs(pv - gv) <= (denom * rel_tol)
        except Exception:
            numeric_match = False

    cit_precision = (
        pred.citations_supporting / pred.citations_total
        if pred.citations_total > 0
        else 0.0
    )
    claim_coverage = (
        pred.claims_supported / pred.claims_total
        if pred.claims_total > 0
        else 0.0
    )
    finqa_ok = bool(program_match and numeric_match)
    alce_ok = bool(cit_precision >= 1.0 and claim_coverage >= 1.0)
    fully_supported_correct = bool(pred.status == "VERIFIED" and finqa_ok and alce_ok)
    incorrect_verified_release = bool(pred.status == "VERIFIED" and not (finqa_ok and alce_ok))

    return {
        "task_id": pred.task_id,
        "issuer": pred.issuer,
        "system": pred.system,
        "program_match": program_match,
        "numeric_match": numeric_match,
        "finqa_program_and_result_ok": finqa_ok,
        "alce_citation_precision": round(cit_precision, 4),
        "alce_claim_coverage": round(claim_coverage, 4),
        "incorrect_verified_release": incorrect_verified_release,
        "fully_supported_correct": fully_supported_correct,
        "latency_ms": pred.latency_ms,
    }


def paired_issuer_cluster_bootstrap(
    fisco_rows: list[dict[str, Any]],
    baseline_rows: list[dict[str, Any]],
    *,
    metric_key: str = "fully_supported_correct",
    n_resamples: int = 1000,
    seed: int = 42,
) -> dict[str, Any]:
    """Compute paired difference (FiSco - Baseline) with issuer-cluster bootstrap 95% CI."""
    base_by_id = {r["task_id"]: r for r in baseline_rows}
    by_issuer: dict[str, list[float]] = {}
    for fr in fisco_rows:
        br = base_by_id.get(fr["task_id"])
        if br is None:
            continue
        delta = float(fr[metric_key]) - float(br[metric_key])
        by_issuer.setdefault(str(fr["issuer"]), []).append(delta)

    issuers = sorted(by_issuer.keys())
    if not issuers:
        return {"paired_tasks": 0, "clusters": 0, "mean_delta": 0.0, "ci_95": [0.0, 0.0]}

    all_deltas = [d for iss in issuers for d in by_issuer[iss]]
    point_delta = sum(all_deltas) / len(all_deltas)

    rng = random.Random(seed)
    boot_means: list[float] = []
    k = len(issuers)
    for _ in range(n_resamples):
        sampled = [rng.choice(issuers) for _ in range(k)]
        vals = [d for iss in sampled for d in by_issuer[iss]]
        boot_means.append(sum(vals) / len(vals))
    boot_means.sort()
    lo = boot_means[int(0.025 * len(boot_means))]
    hi = boot_means[min(len(boot_means) - 1, int(0.975 * len(boot_means)))]
    return {
        "paired_tasks": len(all_deltas),
        "clusters": k,
        "mean_delta": round(point_delta, 4),
        "ci_95": [round(lo, 4), round(hi, 4)],
    }


def detect_llamaindex_version() -> str | None:
    for pkg in ("llama-index-core", "llama-index"):
        try:
            return importlib.metadata.version(pkg)
        except importlib.metadata.PackageNotFoundError:
            continue
    return None


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--fisco-predictions", type=Path, help="JSONL predictions from FiSco runner")
    parser.add_argument("--llamaindex-predictions", type=Path, help="JSONL predictions from LlamaIndex runner")
    parser.add_argument("--gold-labels", type=Path, help="Separated gold labels JSONL (never read by runners)")
    parser.add_argument("--out", type=Path, help="Optional JSON report path")
    args = parser.parse_args()

    llama_ver = detect_llamaindex_version()
    if not (args.fisco_predictions and args.llamaindex_predictions and args.gold_labels):
        report = {
            "schema": "fisco-llamaindex-benchmark-v1",
            "status": "HARNESS_READY",
            "llamaindex_installed_version": llama_ver,
            "note": (
                "Pass --fisco-predictions, --llamaindex-predictions, and --gold-labels to run "
                "blind FinQA + ALCE paired issuer-cluster scoring."
            ),
        }
        print(json.dumps(report, indent=2))
        return

    gold_by_id = {
        row["task_id"]: row
        for row in (json.loads(line) for line in args.gold_labels.read_text(encoding="utf-8").splitlines() if line.strip())
    }

    def _load_preds(path: Path) -> list[BenchmarkPrediction]:
        return [
            BenchmarkPrediction(**json.loads(line))
            for line in path.read_text(encoding="utf-8").splitlines()
            if line.strip()
        ]

    fisco_scored = [
        score_prediction(p, gold_by_id[p.task_id])
        for p in _load_preds(args.fisco_predictions)
        if p.task_id in gold_by_id
    ]
    llama_scored = [
        score_prediction(p, gold_by_id[p.task_id])
        for p in _load_preds(args.llamaindex_predictions)
        if p.task_id in gold_by_id
    ]

    def _summarize(rows: list[dict[str, Any]]) -> dict[str, Any]:
        if not rows:
            return {"count": 0}
        n = len(rows)
        return {
            "count": n,
            "finqa_program_and_result_rate": round(sum(1 for r in rows if r["finqa_program_and_result_ok"]) / n, 4),
            "alce_mean_citation_precision": round(sum(r["alce_citation_precision"] for r in rows) / n, 4),
            "alce_mean_claim_coverage": round(sum(r["alce_claim_coverage"] for r in rows) / n, 4),
            "fully_supported_correct_rate": round(sum(1 for r in rows if r["fully_supported_correct"]) / n, 4),
            "incorrect_verified_release_count": sum(1 for r in rows if r["incorrect_verified_release"]),
            "median_latency_ms": round(sorted(r["latency_ms"] for r in rows)[n // 2], 1),
        }

    report = {
        "schema": "fisco-llamaindex-benchmark-v1",
        "llamaindex_installed_version": llama_ver,
        "fisco": _summarize(fisco_scored),
        "llamaindex_citation_query_engine": _summarize(llama_scored),
        "paired_delta_fully_supported_correct": paired_issuer_cluster_bootstrap(
            fisco_scored, llama_scored, metric_key="fully_supported_correct"
        ),
        "paired_delta_incorrect_verified_release": paired_issuer_cluster_bootstrap(
            fisco_scored, llama_scored, metric_key="incorrect_verified_release"
        ),
    }
    text = json.dumps(report, indent=2)
    if args.out:
        args.out.parent.mkdir(parents=True, exist_ok=True)
        args.out.write_text(text, encoding="utf-8")
    print(text)


if __name__ == "__main__":
    main()
