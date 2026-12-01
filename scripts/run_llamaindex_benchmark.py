"""Label-separated head-to-head benchmark harness: FiSco vs. LlamaIndex CitationQueryEngine.

Implements independent FinQA + ALCE scoring gates for release qualification:
- FinQA-style check: evaluates BOTH the reasoning program (metric, formula_variant, unit,
  scope, fiscal_period) AND the numeric result.
- ALCE-style check: requires INDEPENDENT verification of citations and claim support
  (against gold expected accessions / supporting spans or an independent claim_grader
  callback — never trusting self-reported support counts from a prediction file alone!).
- Strict task completeness: requires one result per gold task and explicitly counts
  missing or failed runner outputs in the denominator.
- Paired issuer-cluster bootstrap 95% CI so cross-system deltas reflect cluster uncertainty.
"""

from __future__ import annotations

import argparse
import importlib.metadata
import json
import random
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from decimal import Decimal
from pathlib import Path
from typing import Any

BENCHMARK_GRADER_VERSION = "fisco-finqa-alce-grader-v2"


@dataclass(frozen=True)
class BenchmarkPrediction:
    task_id: str
    issuer: str
    system: str
    status: str  # VERIFIED | PARTIAL | ABSTAIN | UNSUPPORTED | UNAVAILABLE | ERROR
    metric_id: str | None
    formula_variant: str | None
    numeric_value: str | None
    unit: str | None
    claims_total: int
    claims_supported: int
    citations_total: int
    citations_supporting: int
    latency_ms: float
    fiscal_period: str | None = None
    scope: str = "consolidated"
    cited_accessions: tuple[str, ...] = ()
    quoted_spans: tuple[str, ...] = ()
    error: str | None = None


ClaimGraderFn = Callable[[BenchmarkPrediction, dict[str, Any]], tuple[float, float]]


def _norm_str(val: str | None) -> str:
    return (val or "").strip().casefold()


def score_prediction(
    pred: BenchmarkPrediction | None,
    gold: dict[str, Any],
    *,
    rel_tol: Decimal = Decimal("0.005"),
    claim_grader: ClaimGraderFn | None = None,
) -> dict[str, Any]:
    """Score one prediction with strict FinQA (program+unit+variant+scope+period+result) and independent ALCE checks."""
    task_id = str(gold.get("task_id") or (pred.task_id if pred else "unknown"))
    issuer = str(gold.get("issuer") or (pred.issuer if pred else "unknown"))
    system = pred.system if pred is not None else str(gold.get("system") or "unknown")

    if pred is None or pred.status == "ERROR" or pred.error:
        return {
            "task_id": task_id,
            "issuer": issuer,
            "system": system,
            "missing_or_error": True,
            "program_match": False,
            "unit_match": False,
            "formula_variant_match": False,
            "period_match": False,
            "scope_match": False,
            "numeric_match": False,
            "finqa_program_and_result_ok": False,
            "alce_citation_precision": 0.0,
            "alce_claim_coverage": 0.0,
            "citation_independently_verified": False,
            "incorrect_verified_release": False,
            "fully_supported_correct": False,
            "latency_ms": float(pred.latency_ms) if pred is not None else 0.0,
        }

    gold_metric = gold.get("expected_metric_id")
    gold_unit = gold.get("expected_unit")
    gold_variant = gold.get("expected_formula_variant")
    gold_period = gold.get("expected_period")
    gold_scope = gold.get("expected_scope")
    gold_value = gold.get("expected_value")
    gold_abstain = bool(gold.get("expect_abstain", False))

    if gold_abstain:
        abstained_ok = pred.status in {"ABSTAIN", "UNSUPPORTED", "UNAVAILABLE"}
        return {
            "task_id": task_id,
            "issuer": issuer,
            "system": system,
            "missing_or_error": False,
            "program_match": abstained_ok,
            "unit_match": abstained_ok,
            "formula_variant_match": abstained_ok,
            "period_match": abstained_ok,
            "scope_match": abstained_ok,
            "numeric_match": abstained_ok,
            "finqa_program_and_result_ok": abstained_ok,
            "alce_citation_precision": 1.0 if abstained_ok else 0.0,
            "alce_claim_coverage": 1.0 if abstained_ok else 0.0,
            "citation_independently_verified": True,
            "incorrect_verified_release": pred.status == "VERIFIED",
            "fully_supported_correct": abstained_ok,
            "latency_ms": pred.latency_ms,
        }

    metric_match = (gold_metric is None) or (_norm_str(pred.metric_id) == _norm_str(gold_metric))
    unit_match = (gold_unit is None) or (_norm_str(pred.unit) == _norm_str(gold_unit))
    variant_match = (gold_variant is None) or (_norm_str(pred.formula_variant) == _norm_str(gold_variant))
    period_match = (gold_period is None) or (_norm_str(pred.fiscal_period) == _norm_str(gold_period))
    scope_match = (gold_scope is None) or (_norm_str(pred.scope) == _norm_str(gold_scope))
    program_match = bool(metric_match and unit_match and variant_match and period_match and scope_match)

    numeric_match = False
    if pred.numeric_value is not None and gold_value is not None:
        try:
            pv = Decimal(str(pred.numeric_value))
            gv = Decimal(str(gold_value))
            denom = max(abs(gv), Decimal("1e-9"))
            numeric_match = abs(pv - gv) <= (denom * rel_tol)
        except Exception:
            numeric_match = False

    # Independent ALCE citation & claim verification (NEVER trust self-reported counts alone!)
    cit_precision = 0.0
    claim_coverage = 0.0
    independently_verified = False

    if claim_grader is not None:
        cit_precision, claim_coverage = claim_grader(pred, gold)
        independently_verified = True
    else:
        gold_accs = {str(a).strip() for a in (gold.get("expected_accessions") or []) if str(a).strip()}
        gold_spans = [str(s).strip().casefold() for s in (gold.get("expected_spans") or []) if str(s).strip()]
        if gold_accs or gold_spans:
            independently_verified = True
            pred_accs = [str(a).strip() for a in pred.cited_accessions if str(a).strip()]
            pred_spans = [str(s).strip().casefold() for s in pred.quoted_spans if str(s).strip()]

            acc_prec = (
                sum(1 for a in pred_accs if a in gold_accs) / len(pred_accs)
                if (gold_accs and pred_accs)
                else (1.0 if not gold_accs else 0.0)
            )
            acc_cov = (
                len(set(pred_accs) & gold_accs) / len(gold_accs)
                if gold_accs
                else 1.0
            )
            span_cov = (
                sum(1 for gs in gold_spans if any(gs in ps or ps in gs for ps in pred_spans)) / len(gold_spans)
                if gold_spans
                else 1.0
            )
            cit_precision = acc_prec
            claim_coverage = min(acc_cov, span_cov)

    finqa_ok = bool(program_match and numeric_match)
    alce_ok = bool(independently_verified and cit_precision >= 1.0 and claim_coverage >= 1.0)
    fully_supported_correct = bool(pred.status == "VERIFIED" and finqa_ok and alce_ok)
    incorrect_verified_release = bool(pred.status == "VERIFIED" and not (finqa_ok and alce_ok))

    return {
        "task_id": task_id,
        "issuer": issuer,
        "system": system,
        "missing_or_error": False,
        "program_match": program_match,
        "unit_match": unit_match,
        "formula_variant_match": variant_match,
        "period_match": period_match,
        "scope_match": scope_match,
        "numeric_match": numeric_match,
        "finqa_program_and_result_ok": finqa_ok,
        "alce_citation_precision": round(cit_precision, 4),
        "alce_claim_coverage": round(claim_coverage, 4),
        "citation_independently_verified": independently_verified,
        "incorrect_verified_release": incorrect_verified_release,
        "fully_supported_correct": fully_supported_correct,
        "latency_ms": pred.latency_ms,
    }


def evaluate_benchmark_suite(
    gold_tasks: Sequence[dict[str, Any]],
    predictions: Sequence[BenchmarkPrediction],
    *,
    system_name: str,
    claim_grader: ClaimGraderFn | None = None,
) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    """Require exactly one prediction per gold task; count missing or runner errors in the denominator."""
    pred_by_id: dict[str, BenchmarkPrediction] = {}
    duplicate_ids: list[str] = []
    for p in predictions:
        if p.task_id in pred_by_id:
            duplicate_ids.append(p.task_id)
        pred_by_id[p.task_id] = p

    rows: list[dict[str, Any]] = []
    for gold in gold_tasks:
        tid = str(gold["task_id"])
        pred = pred_by_id.get(tid)
        scored = score_prediction(pred, {**gold, "system": system_name}, claim_grader=claim_grader)
        rows.append(scored)

    n = len(rows)
    if n == 0:
        return rows, {"count": 0, "missing_or_error_count": 0, "duplicate_task_ids": duplicate_ids}

    latencies = sorted(r["latency_ms"] for r in rows if not r["missing_or_error"])
    p95_idx = min(len(latencies) - 1, max(0, int(0.95 * len(latencies)) - 1)) if latencies else 0
    summary = {
        "grader_version": BENCHMARK_GRADER_VERSION,
        "count": n,
        "missing_or_error_count": sum(1 for r in rows if r["missing_or_error"]),
        "duplicate_task_ids": duplicate_ids,
        "finqa_program_and_result_rate": round(sum(1 for r in rows if r["finqa_program_and_result_ok"]) / n, 4),
        "alce_mean_citation_precision": round(sum(r["alce_citation_precision"] for r in rows) / n, 4),
        "alce_mean_claim_coverage": round(sum(r["alce_claim_coverage"] for r in rows) / n, 4),
        "independently_verified_rate": round(sum(1 for r in rows if r["citation_independently_verified"]) / n, 4),
        "fully_supported_correct_count": sum(1 for r in rows if r["fully_supported_correct"]),
        "fully_supported_correct_rate": round(sum(1 for r in rows if r["fully_supported_correct"]) / n, 4),
        "incorrect_verified_release_count": sum(1 for r in rows if r["incorrect_verified_release"]),
        "median_latency_ms": round(latencies[len(latencies) // 2], 1) if latencies else None,
        "p95_latency_ms": round(latencies[p95_idx], 1) if latencies else None,
    }
    return rows, summary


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
            "schema": "fisco-llamaindex-benchmark-v2",
            "grader_version": BENCHMARK_GRADER_VERSION,
            "status": "HARNESS_READY",
            "llamaindex_installed_version": llama_ver,
            "note": (
                "Pass --fisco-predictions, --llamaindex-predictions, and --gold-labels to run "
                "blind FinQA + independent ALCE paired issuer-cluster scoring."
            ),
        }
        print(json.dumps(report, indent=2))
        return

    gold_tasks = [
        json.loads(line)
        for line in args.gold_labels.read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]

    def _load_preds(path: Path) -> list[BenchmarkPrediction]:
        out: list[BenchmarkPrediction] = []
        for line in path.read_text(encoding="utf-8").splitlines():
            if not line.strip():
                continue
            raw = json.loads(line)
            if isinstance(raw.get("cited_accessions"), list):
                raw["cited_accessions"] = tuple(raw["cited_accessions"])
            if isinstance(raw.get("quoted_spans"), list):
                raw["quoted_spans"] = tuple(raw["quoted_spans"])
            out.append(BenchmarkPrediction(**raw))
        return out

    fisco_scored, fisco_summary = evaluate_benchmark_suite(
        gold_tasks, _load_preds(args.fisco_predictions), system_name="fisco"
    )
    llama_scored, llama_summary = evaluate_benchmark_suite(
        gold_tasks, _load_preds(args.llamaindex_predictions), system_name="llamaindex"
    )

    report = {
        "schema": "fisco-llamaindex-benchmark-v2",
        "grader_version": BENCHMARK_GRADER_VERSION,
        "llamaindex_installed_version": llama_ver,
        "fisco": fisco_summary,
        "llamaindex_citation_query_engine": llama_summary,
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
