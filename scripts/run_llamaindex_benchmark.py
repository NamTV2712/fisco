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
import re
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from decimal import Decimal
from pathlib import Path
from typing import Any

BENCHMARK_GRADER_VERSION = "fisco-finqa-alce-grader-v3"

_WORD_RE = re.compile(r"[a-z0-9]+", re.I)
_SPAN_STOPWORDS = frozenset({
    "the", "a", "an", "and", "or", "of", "to", "in", "on", "at", "for", "from", "by", "with",
    "as", "is", "are", "was", "were", "be", "been", "being", "that", "this", "these", "those",
    "it", "its", "their", "our", "we", "they", "which", "who", "what", "when", "where", "than",
})
_MIN_SPAN_CHARS = 20
_MIN_SPAN_CONTENT_TOKENS = 4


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
    evidence_locators: tuple[dict[str, Any], ...] = ()
    definition_basis: str | None = None
    error: str | None = None


ClaimGraderFn = Callable[[BenchmarkPrediction, dict[str, Any]], tuple[float, float]]


def _norm_str(val: str | None) -> str:
    return (val or "").strip().casefold()


def _norm_ws(val: str | None) -> str:
    return re.sub(r"\s+", " ", (val or "")).strip().casefold()


def _norm_issuer(val: str | None) -> str:
    cleaned = re.sub(r"[^a-z0-9]", "", (val or "").casefold())
    if cleaned.isdigit():
        return cleaned.lstrip("0") or "0"
    return cleaned


def _content_tokens(text: str) -> set[str]:
    return {t for t in _WORD_RE.findall(_norm_ws(text)) if len(t) >= 2 and t not in _SPAN_STOPWORDS}


def filing_display_tolerance(
    unit: str | None,
    *,
    display_precision: str | None = None,
    gold_value: Decimal | None = None,
) -> Decimal:
    """Derive absolute rounding tolerance from the filing's displayed unit and precision."""
    prec = _norm_str(display_precision)
    u = _norm_str(unit)
    if prec == "exact":
        return Decimal("0")
    if prec in {"billions", "usd_billions"}:
        return Decimal("50000000")  # half of 0.1B
    if prec in {"millions", "usd_millions"}:
        return Decimal("500000")  # half of $1M displayed unit
    if prec in {"thousands", "usd_thousands"}:
        return Decimal("500")  # half of $1K displayed unit
    if prec in {"cents", "eps", "per_share", "usd_per_share"} or u in {"usd_per_share", "eps", "per_share"}:
        return Decimal("0.005")  # half of $0.01 per share
    if prec in {"percent_2dp", "pct_2dp"} or u == "percent":
        return Decimal("0.0005")  # 0.05 percentage points in decimal ratio form
    if prec in {"ratio_2dp", "multiple_2dp"} or u == "ratio":
        return Decimal("0.005")  # 0.005x on 2-decimal ratios
    if prec in {"pp_2dp"} or u == "pp":
        return Decimal("0.05")
    if gold_value is not None:
        return max(Decimal("500000"), abs(gold_value) * Decimal("0.0005"))
    return Decimal("0.005")


def _span_supports_gold(
    pred_span: str,
    gold_span: str,
    *,
    claim_anchors: Sequence[str] = (),
) -> bool:
    """Verify a predicted quote substantively supports the gold claim (rejecting stopwords & wrong-claim quotes)."""
    p_norm = _norm_ws(pred_span)
    g_norm = _norm_ws(gold_span)
    if len(p_norm) < _MIN_SPAN_CHARS:
        return False
    p_tokens = _content_tokens(p_norm)
    if len(p_tokens) < _MIN_SPAN_CONTENT_TOKENS:
        return False
    for anchor in claim_anchors:
        a_norm = _norm_ws(anchor)
        if a_norm and a_norm not in p_norm:
            return False
    if g_norm in p_norm:
        return True
    g_tokens = _content_tokens(g_norm)
    if not g_tokens:
        return False
    recall = len(p_tokens & g_tokens) / len(g_tokens)
    precision = len(p_tokens & g_tokens) / len(p_tokens)
    return recall >= 0.75 and precision >= 0.35


def verify_reopenable_evidence(
    sources: Sequence[dict[str, Any]],
) -> tuple[bool, list[str]]:
    """Verify every accepted figure or claim has at least one source that reopens at its supporting row or passage."""
    if not sources:
        return False, ["no_sources_attached"]
    missing: list[str] = []
    reopenable = 0
    for idx, src in enumerate(sources, 1):
        acc = str(src.get("accession") or "").strip()
        url = str(src.get("url") or src.get("official_url") or "").strip()
        has_row_or_passage = bool(
            src.get("quoted_span")
            or src.get("row_label")
            or src.get("table_row") is not None
            or src.get("xbrl_concept")
            or src.get("locator")
        )
        if acc and url and has_row_or_passage:
            reopenable += 1
        else:
            missing.append(f"source_{idx}_incomplete_locator")
    return reopenable > 0 and not missing, missing


def score_prediction(
    pred: BenchmarkPrediction | None,
    gold: dict[str, Any],
    *,
    rel_tol: Decimal | None = None,
    claim_grader: ClaimGraderFn | None = None,
) -> dict[str, Any]:
    """Score one prediction with strict issuer, FinQA, filing-precision rounding, and claim-level ALCE checks."""
    task_id = str(gold.get("task_id") or (pred.task_id if pred else "unknown"))
    issuer = str(gold.get("issuer") or (pred.issuer if pred else "unknown"))
    system = pred.system if pred is not None else str(gold.get("system") or "unknown")

    if pred is None or pred.status == "ERROR" or pred.error:
        return {
            "task_id": task_id,
            "issuer": issuer,
            "system": system,
            "missing_or_error": True,
            "issuer_match": False,
            "program_match": False,
            "unit_match": False,
            "formula_variant_match": False,
            "definition_basis_match": False,
            "period_match": False,
            "scope_match": False,
            "numeric_match": False,
            "finqa_program_and_result_ok": False,
            "alce_citation_precision": 0.0,
            "alce_claim_coverage": 0.0,
            "citation_independently_verified": False,
            "locator_reopenable": False,
            "incorrect_verified_release": False,
            "fully_supported_correct": False,
            "latency_ms": float(pred.latency_ms) if pred is not None else 0.0,
        }

    gold_metric = gold.get("expected_metric_id")
    gold_unit = gold.get("expected_unit")
    gold_variant = gold.get("expected_formula_variant")
    gold_def_basis = gold.get("expected_definition_basis")
    gold_period = gold.get("expected_period")
    gold_scope = gold.get("expected_scope")
    gold_value = gold.get("expected_value")
    gold_precision = gold.get("display_precision")
    gold_abstain = bool(gold.get("expect_abstain", False))

    if gold_abstain:
        abstained_ok = pred.status in {"ABSTAIN", "UNSUPPORTED", "UNAVAILABLE"}
        return {
            "task_id": task_id,
            "issuer": issuer,
            "system": system,
            "missing_or_error": False,
            "issuer_match": True,
            "program_match": abstained_ok,
            "unit_match": abstained_ok,
            "formula_variant_match": abstained_ok,
            "definition_basis_match": abstained_ok,
            "period_match": abstained_ok,
            "scope_match": abstained_ok,
            "numeric_match": abstained_ok,
            "finqa_program_and_result_ok": abstained_ok,
            "alce_citation_precision": 1.0 if abstained_ok else 0.0,
            "alce_claim_coverage": 1.0 if abstained_ok else 0.0,
            "citation_independently_verified": True,
            "locator_reopenable": True,
            "incorrect_verified_release": pred.status == "VERIFIED",
            "fully_supported_correct": abstained_ok,
            "latency_ms": pred.latency_ms,
        }

    accepted_issuers = {
        _norm_issuer(v)
        for v in (gold.get("issuer"), gold.get("expected_cik"), *(gold.get("issuer_aliases") or ()))
        if v
    }
    issuer_match = (not accepted_issuers) or (_norm_issuer(pred.issuer) in accepted_issuers)
    metric_match = (gold_metric is None) or (_norm_str(pred.metric_id) == _norm_str(gold_metric))
    unit_match = (gold_unit is None) or (_norm_str(pred.unit) == _norm_str(gold_unit))
    variant_match = (gold_variant is None) or (_norm_str(pred.formula_variant) == _norm_str(gold_variant))
    def_basis_match = (gold_def_basis is None) or (_norm_str(pred.definition_basis) == _norm_str(gold_def_basis))
    period_match = (gold_period is None) or (_norm_str(pred.fiscal_period) == _norm_str(gold_period))
    scope_match = (gold_scope is None) or (_norm_str(pred.scope) == _norm_str(gold_scope))
    program_match = bool(
        issuer_match and metric_match and unit_match and variant_match
        and def_basis_match and period_match and scope_match
    )

    numeric_match = False
    if gold_value is None:
        numeric_match = True
    elif pred.numeric_value is not None:
        try:
            pv = Decimal(str(pred.numeric_value))
            gv = Decimal(str(gold_value))
            if rel_tol is not None:
                denom = max(abs(gv), Decimal("1e-9"))
                numeric_match = abs(pv - gv) <= (denom * rel_tol)
            else:
                abs_tol = filing_display_tolerance(
                    gold_unit or pred.unit,
                    display_precision=gold_precision,
                    gold_value=gv,
                )
                numeric_match = abs(pv - gv) <= abs_tol
        except Exception:
            numeric_match = False

    # Independent ALCE citation & substantive claim-level verification (NEVER trust self-reported counts or stopwords!)
    cit_precision = 0.0
    claim_coverage = 0.0
    independently_verified = False

    if claim_grader is not None:
        cit_precision, claim_coverage = claim_grader(pred, gold)
        independently_verified = True
    else:
        gold_accs = {str(a).strip() for a in (gold.get("expected_accessions") or []) if str(a).strip()}
        gold_spans = [str(s).strip() for s in (gold.get("expected_spans") or []) if str(s).strip()]
        claim_anchors = tuple(str(a).strip() for a in (gold.get("expected_claim_anchors") or []) if str(a).strip())
        if gold_accs or gold_spans:
            independently_verified = True
            pred_accs = [str(a).strip() for a in pred.cited_accessions if str(a).strip()]
            pred_spans = [str(s).strip() for s in pred.quoted_spans if str(s).strip()]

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
            if gold_spans:
                matched_spans = sum(
                    1 for gs in gold_spans
                    if any(_span_supports_gold(ps, gs, claim_anchors=claim_anchors) for ps in pred_spans)
                )
                span_cov = matched_spans / len(gold_spans)
                span_prec = (
                    sum(
                        1 for ps in pred_spans
                        if any(_span_supports_gold(ps, gs, claim_anchors=claim_anchors) for gs in gold_spans)
                    ) / len(pred_spans)
                    if pred_spans
                    else 0.0
                )
            else:
                span_cov = 1.0
                span_prec = 1.0
            cit_precision = min(acc_prec, span_prec)
            claim_coverage = min(acc_cov, span_cov)

    require_locator = bool(gold.get("require_reopenable_locator", False))
    locator_ok = True
    if require_locator or pred.evidence_locators:
        locator_ok, _ = verify_reopenable_evidence(pred.evidence_locators)

    finqa_ok = bool(program_match and numeric_match)
    alce_ok = bool(independently_verified and cit_precision >= 1.0 and claim_coverage >= 1.0 and locator_ok)
    fully_supported_correct = bool(pred.status == "VERIFIED" and finqa_ok and alce_ok)
    incorrect_verified_release = bool(pred.status == "VERIFIED" and not (finqa_ok and alce_ok))

    return {
        "task_id": task_id,
        "issuer": issuer,
        "system": system,
        "missing_or_error": False,
        "issuer_match": issuer_match,
        "program_match": program_match,
        "unit_match": unit_match,
        "formula_variant_match": variant_match,
        "definition_basis_match": def_basis_match,
        "period_match": period_match,
        "scope_match": scope_match,
        "numeric_match": numeric_match,
        "finqa_program_and_result_ok": finqa_ok,
        "alce_citation_precision": round(cit_precision, 4),
        "alce_claim_coverage": round(claim_coverage, 4),
        "citation_independently_verified": independently_verified,
        "locator_reopenable": locator_ok,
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
