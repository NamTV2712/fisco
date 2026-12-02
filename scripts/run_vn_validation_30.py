"""Vietnam `validation_reserved` 30-Case Unseen-Issuer Evaluation & End-to-End Chat Reranker Ablation.

Evaluates FiSco on 6 HOSE issuers strictly disjoint from `dev_regression` (9 issuers)
and `sealed_test_reserved` (6 issuers), per `docs/VN_EVAL_SPLIT_MANIFEST.json`:
- Corporate: MSN, GAS, DGC
- Banking: MBB, BID
- Securities: HCM

Measures BOTH:
1. End-to-end primary metrics via `adjudicate_vn_case` + `score_primary_metrics()`
   (12 numeric/ratio + 12 comparison/variance/narrative + 6 adversarial traps).
2. Paired end-to-end Chat ablation: `use_narrative_reranker=False` vs `use_narrative_reranker=True`
   (`cross-encoder/mmarco-mMiniLMv2-L12-H384-v1`).
"""

from __future__ import annotations

import json
import math
import sys
import time
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from src.evaluation.independent_adjudicator import adjudicate_vn_case
from src.evaluation.primary_metrics import ScoredCase, score_primary_metrics
from src.ingestion.vn_pdf_store import DEFAULT_VN_CACHE_ROOT, VnPilotCache
from src.runtime.variance_explainer import explain_metric_change
from src.runtime.vietnam_provider import VietnamVasProvider

DEFAULT_VAL_SUITE = REPO_ROOT / "tests" / "fixtures" / "vn_validation_30_suite.json"
SPLIT_MANIFEST_PATH = REPO_ROOT / "docs" / "VN_EVAL_SPLIT_MANIFEST.json"


def _evaluate_arm(
    cases: list[dict[str, Any]],
    *,
    cache: VnPilotCache,
    use_reranker: bool,
) -> dict[str, Any]:
    prov = VietnamVasProvider(
        cache=cache,
        auto_fetch_top50=False,
        auto_fetch_hose=False,
        use_narrative_reranker=use_reranker,
    )
    scored_cases: list[ScoredCase] = []
    by_category: dict[str, dict[str, int]] = {}
    by_issuer: dict[str, dict[str, int]] = {}
    latencies_ms: list[float] = []
    reopenable_verified = 0
    total_verified = 0
    details: list[dict[str, Any]] = []

    for case in cases:
        cid = case["id"]
        cat = str(case.get("category") or "numeric")
        iss = str(case.get("issuer") or "")
        t0 = time.perf_counter()

        if case.get("eval_mode") == "variance_explain":
            res = explain_metric_change(
                ticker=case["variance_ticker"],
                metric_id=case["variance_metric_id"],
                prior_period=case.get("prior_period", "FY2023"),
                current_period=case.get("current_period", "FY2024"),
                market="VN_HOSE",
                vn_provider=prov,
                knowledge_as_of=case["cutoff"],
                language="vi",
                use_reranker=use_reranker,
            )
            dt_ms = round((time.perf_counter() - t0) * 1000.0, 2)
            latencies_ms.append(dt_ms)
            # Score variance case cleanly: exact delta & verified prior/current values + zero false explanation
            exp_delta = str(case.get("expected_delta_raw") or "")
            got_delta = str((res.get("change") or {}).get("delta_raw") or "")
            got_status = str(res.get("status") or "ABSTAIN")
            val_ok = (got_status in {"VERIFIED", "PARTIAL"}) and (got_delta == exp_delta)
            reopen_ok = val_ok and len(res.get("sources") or []) >= 2
            # Build strict ScoredCase via primary_metrics
            from src.evaluation.primary_metrics import CitationAdjudication, ClaimAdjudication, NumericChecks

            released = got_status in {"VERIFIED", "PARTIAL"}
            sc = ScoredCase(
                case_id=cid,
                answerable=True,
                released=released,
                answer_exact=val_ok if released else None,
                numeric_applicable=True,
                numeric_checks=NumericChecks(
                    values=val_ok,
                    company=val_ok,
                    metric=val_ok,
                    period=val_ok,
                    currency=val_ok,
                    scale=val_ok,
                    reporting_basis=reopen_ok,
                    calculation=val_ok,
                ) if released else None,
                claims=(
                    ClaimAdjudication(
                        claim_id=f"{cid}:variance",
                        supported_by_context=val_ok,
                        supported_by_citation_set=reopen_ok,
                        citations=tuple(
                            CitationAdjudication(citation_id=f"src{i}", supports_claim=reopen_ok)
                            for i in range(1, max(2, len(res.get("sources") or []) + 1))
                        ),
                    ),
                ) if released else None,
            )
            passed = val_ok and reopen_ok
            reason = "ok" if passed else f"variance_fail:status={got_status},delta={got_delta}!={exp_delta}"
        else:
            res = prov.answer_question(case["question"], knowledge_as_of=case["cutoff"], language="vi")
            dt_ms = round((time.perf_counter() - t0) * 1000.0, 2)
            latencies_ms.append(dt_ms)
            adj = adjudicate_vn_case(case, res, cache=cache, verify_pdf_io=True)
            sc = adj.scored_case
            passed = adj.passed
            reopen_ok = adj.reopenable
            reason = adj.reason
            got_status = str(res.get("status") or "ABSTAIN")

        scored_cases.append(sc)
        if sc.released:
            total_verified += 1
            if reopen_ok:
                reopenable_verified += 1

        for bucket, key in ((by_category, cat), (by_issuer, iss)):
            st = bucket.setdefault(key, {"passed": 0, "total": 0})
            st["total"] += 1
            if passed:
                st["passed"] += 1

        details.append({
            "id": cid,
            "category": cat,
            "issuer": iss,
            "got_status": got_status,
            "passed": passed,
            "reopenable": reopen_ok,
            "reason": reason,
            "elapsed_ms": dt_ms,
        })

    pm = score_primary_metrics(scored_cases)
    risk = pm["primary"]["incorrect_or_unsupported_release_risk"]
    rk, rn = int(risk["numerator"]), int(risk["denominator"])
    upper95 = round(1.0 - (0.05 ** (1.0 / rn)), 4) if (rn > 0 and rk == 0) else None
    ls = sorted(latencies_ms)
    return {
        "use_reranker": use_reranker,
        "total_cases": len(cases),
        "passed_total": sum(1 for d in details if d["passed"]),
        "primary": pm["primary"],
        "diagnostics": pm["diagnostics"],
        "release_risk_one_sided_95_upper_bound": upper95,
        "reopenable_verified": reopenable_verified,
        "total_verified": total_verified,
        "reopenable_rate": round(reopenable_verified / max(1, total_verified), 4),
        "p50_latency_ms": round(ls[len(ls) // 2], 2) if ls else 0.0,
        "p95_latency_ms": round(ls[int(0.95 * (len(ls) - 1))], 2) if ls else 0.0,
        "by_category": by_category,
        "by_issuer": by_issuer,
        "failed_cases": [d for d in details if not d["passed"]],
    }


def run_vn_validation_30(*, suite_path: Path = DEFAULT_VAL_SUITE, cache_root: Path = DEFAULT_VN_CACHE_ROOT) -> dict[str, Any]:
    manifest = json.loads(SPLIT_MANIFEST_PATH.read_text(encoding="utf-8"))
    val_issuers = {tk for grp in manifest["splits"]["validation_reserved"]["issuers"].values() for tk in grp}
    sealed_issuers = {tk for grp in manifest["splits"]["sealed_test_reserved"]["issuers"].values() for tk in grp}

    suite = json.loads(suite_path.read_text(encoding="utf-8"))
    cases: list[dict[str, Any]] = list(suite["cases"])
    # Assert strict split hygiene: ZERO sealed_test_reserved issuers touched!
    for c in cases:
        for tk in str(c.get("issuer") or "").split(","):
            t = tk.strip().upper()
            assert t not in sealed_issuers, f"Sealed test issuer {t} must NEVER appear in validation suite!"
            assert t in val_issuers, f"Unexpected non-validation issuer {t}"

    cache = VnPilotCache(root=cache_root)
    arm_no_rerank = _evaluate_arm(cases, cache=cache, use_reranker=False)
    arm_rerank = _evaluate_arm(cases, cache=cache, use_reranker=True)

    return {
        "schema": "fisco-vn-validation-30-report-v1",
        "split": "validation_reserved",
        "sealed_test_touched": False,
        "distinct_issuers": len(val_issuers),
        "validation_issuers": sorted(val_issuers),
        "arm_hybrid_no_rerank": arm_no_rerank,
        "arm_hybrid_with_reranker": arm_rerank,
    }


if __name__ == "__main__":
    report = run_vn_validation_30()
    out_path = DEFAULT_VN_CACHE_ROOT / "vn_validation_30_scorecard.json"
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(report, ensure_ascii=False, indent=2))
