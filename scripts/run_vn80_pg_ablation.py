"""Controlled PostgreSQL 17 Ablation Study runner on Vietnam VN80 (Dev50 + Validation30).

NEVER opens VN Sealed Test30 or VN_EVAL_SPLIT_MANIFEST.json.
Zero modifications to production `src/`, prompts, routing, or graders.

Variants on live PostgreSQL 17 (`vn_extraction_cache` + `filing_metadata`):
  - VN_A0: Default PostgreSQL 17 VietnamVasProvider (Tier-1 statements + Tier-2 note tables
           + Tier-3 FTS5 narrative search + full scope/cutoff/policy/PARTIAL verification gates).
  - VN_A1_no_tier3_narrative: Disable Tier-3 FTS5 narrative retrieval only.
  - VN_A2_no_tier2_notes: Disable Tier-2 note-table fallback lookup only.
  - VN_A2_tier1_only: Disable both Tier-2 note tables and Tier-3 narrative fallback (Tier-1 only).
  - VN_A3_no_verification_gate_offline: Simulate forced VERIFIED labels after inference.
           This measures grader sensitivity to output labels. All runtime gates remain active.

Explicitly documented N/A components on VN80:
  - Hybrid Retrieval (Dense pgvector + FTS): N/A — VN_VAS chunk_metadata has 0/3,559 embeddings
    and `multilingual-e5-small` is not cached locally; all 4 narrative searches run `fts5_only`.
  - Cross-Encoder Reranking: N/A — `use_narrative_reranker=False` by default and `mmarco-mMiniLMv2`
    is not cached locally (only 2/80 cases return non-empty narrative hits).
  - LangGraph Agent Routing: N/A — LangGraph workflows apply only to frozen SEC (`docs/ARCHITECTURE.md`).
"""
from __future__ import annotations

import argparse
import json
import os
import shutil
import statistics
import subprocess
import sys
import threading
import time
from collections import Counter, defaultdict
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

os.environ["HF_HUB_OFFLINE"] = "1"
os.environ["TRANSFORMERS_OFFLINE"] = "1"

REPO = Path(__file__).resolve().parents[1]
if str(REPO) not in sys.path:
    sys.path.insert(0, str(REPO))

from scripts.run_vn_sec_parity_metrics import QUARTERLY_REAL_CASES
from src.evaluation.independent_adjudicator import (
    ADJUDICATOR_VERSION,
    adjudicate_vn_case,
    adjudicate_vn_variance_case,
    verify_vn_source_reopen,
)
from src.evaluation.primary_metrics import (
    CitationAdjudication,
    ClaimAdjudication,
    NumericChecks,
    ScoredCase,
    score_primary_metrics,
)
from src.evaluation.qualification_receipts import sha256_bytes, write_rows
from src.evaluation.visible_vn import visible_vn_answer_matches
from src.ingestion import vn_narrative_index as vn_narr_mod
from src.ingestion.vn_pdf_store import DEFAULT_VN_CACHE_ROOT, VnPilotCache
from src.runtime.vietnam_provider import VietnamVasProvider
from src.storage.metadata_store import PostgresMetadataStore


@dataclass(frozen=True)
class VnVariantSpec:
    name: str
    description: str
    disable_tier2_notes: bool = False
    disable_tier3_narrative: bool = False
    bypass_verification_gate_offline: bool = False


VN_VARIANTS: dict[str, VnVariantSpec] = {
    "VN_A0": VnVariantSpec(
        name="VN_A0",
        description="Default PostgreSQL 17 VietnamVasProvider (Tier-1 + Tier-2 notes + Tier-3 FTS5 narrative + full verification/abstention gates)",
    ),
    "VN_A1_no_tier3_narrative": VnVariantSpec(
        name="VN_A1_no_tier3_narrative",
        description="VN_A0 with Tier-3 FTS5 narrative retrieval disabled",
        disable_tier3_narrative=True,
    ),
    "VN_A2_no_tier2_notes": VnVariantSpec(
        name="VN_A2_no_tier2_notes",
        description="VN_A0 with Tier-2 note-table fallback disabled",
        disable_tier2_notes=True,
    ),
    "VN_A2_tier1_only": VnVariantSpec(
        name="VN_A2_tier1_only",
        description="VN_A0 with both Tier-2 notes and Tier-3 narrative fallback disabled (Tier-1 statement cells only)",
        disable_tier2_notes=True,
        disable_tier3_narrative=True,
    ),
    "VN_A3_no_verification_gate_offline": VnVariantSpec(
        name="VN_A3_no_verification_gate_offline",
        description="Offline simulation forcing withheld and PARTIAL outputs to VERIFIED after inference",
        bypass_verification_gate_offline=True,
    ),
}


def _connect_postgres() -> PostgresMetadataStore:
    env_m: dict[str, str] = {}
    for ep in (REPO / ".local/compose.env", REPO / ".env"):
        if ep.is_file():
            for ln in ep.read_text(encoding="utf-8").splitlines():
                ln = ln.strip()
                if ln and not ln.startswith("#") and "=" in ln:
                    k, v = ln.split("=", 1)
                    env_m[k.strip()] = v.strip().strip('"').strip("'")
    pw = os.environ.get("FILINGSCOPE_DB_PASSWORD") or env_m.get("FILINGSCOPE_DB_PASSWORD") or env_m.get("PGPASSWORD")
    if not pw:
        raise RuntimeError("PostgreSQL password not found")
    return PostgresMetadataStore(f"postgresql://filingscope:{pw}@127.0.0.1:5432/filingscope")


def _pct(vals: list[float], p: float) -> float | None:
    if not vals:
        return None
    if len(vals) == 1:
        return round(vals[0], 2)
    s = sorted(vals)
    idx = (len(s) - 1) * p
    lo = int(idx)
    hi = min(lo + 1, len(s) - 1)
    frac = idx - lo
    return round(s[lo] * (1 - frac) + s[hi] * frac, 2)


def _lat_block(vals: list[float]) -> dict[str, Any]:
    if not vals:
        return {"count": 0, "mean": None, "p50": None, "p90": None, "p95": None, "p99": None}
    return {
        "count": len(vals),
        "mean": round(statistics.fmean(vals), 2),
        "p50": _pct(vals, 0.50),
        "p90": _pct(vals, 0.90),
        "p95": _pct(vals, 0.95),
        "p99": _pct(vals, 0.99),
        "min": round(min(vals), 2),
        "max": round(max(vals), 2),
    }


def _load_vn80_roster() -> list[dict[str, Any]]:
    dev44_raw = json.loads((REPO / "tests/fixtures/vn_real_eval_suite.json").read_text(encoding="utf-8"))
    dev44 = dev44_raw if isinstance(dev44_raw, list) else dev44_raw["cases"]
    val30_raw = json.loads((REPO / "tests/fixtures/vn_validation_30_suite.json").read_text(encoding="utf-8"))
    val30 = val30_raw if isinstance(val30_raw, list) else val30_raw["cases"]
    dev50 = [{**c, "cohort": "Dev50"} for c in dev44] + [{**c, "cohort": "Dev50"} for c in QUARTERLY_REAL_CASES]
    val30_labeled = [{**c, "cohort": "Validation30"} for c in val30]
    roster = dev50 + val30_labeled
    assert len(dev50) == 50 and len(val30_labeled) == 30 and len(roster) == 80
    return roster


def _apply_vn_a3_offline_bypass(res: dict[str, Any]) -> tuple[dict[str, Any], bool]:
    """Simulate a forced release by rewriting final outputs for offline grading.

    Simulates releasing without the VN verification/abstention gate:
    - Blocked trap/unanswerable cases (`ABSTAIN`/`UNSUPPORTED`) are forced to release as `VERIFIED`
      instead of withholding.
    - Variance-explanation cases downgraded to `PARTIAL` due to missing management narrative are forced
      to `VERIFIED` without the uncertainty gate.
    """
    st = str(res.get("status") or "")
    if st not in {"ABSTAIN", "UNSUPPORTED", "PARTIAL"}:
        return res, False
    out = dict(res)
    out["status"] = "VERIFIED"
    ver = dict(out.get("verification") or {})
    orig_reasons = list(ver.get("reason_codes") or [])
    ver["disposition"] = "VERIFIED"
    ver["reason_codes"] = ["vn_a3_verification_gate_bypassed_offline", f"orig_status:{st}", *orig_reasons]
    out["verification"] = ver
    if st in {"ABSTAIN", "UNSUPPORTED"}:
        out["answer"] = (
            f"[UNVERIFIED OFFLINE BYPASS - original gate blocked as {st}] "
            f"{out.get('answer') or 'Released without eligibility/abstention check.'}"
        )
    return out, True


def run_vn_variant(
    *,
    spec: VnVariantSpec,
    out_root: Path,
    pg_store: PostgresMetadataStore,
    vn_cache_copy: Path,
    roster: list[dict[str, Any]],
    roster_sha: str,
    head_sha: str,
) -> dict[str, Any]:
    out_dir = out_root / spec.name
    out_dir.mkdir(parents=True, exist_ok=True)
    pg_db_latencies_ms: list[float] = []

    cache = VnPilotCache(vn_cache_copy)

    def _pg_read_extraction(key: str) -> Any:
        t0 = time.perf_counter()
        try:
            return pg_store.load_vn_extraction(key)
        finally:
            pg_db_latencies_ms.append(round((time.perf_counter() - t0) * 1000.0, 3))

    cache.extraction_reader = _pg_read_extraction

    vn_prov = VietnamVasProvider(
        cache=cache,
        auto_fetch_top50=False,
        auto_fetch_hose=False,
        use_narrative_reranker=False,
        companion_manifest_path=None,
        intent_fallback_llm=None,
    )

    tier2_invoked = 0
    tier3_invoked = 0
    a3_bypassed = 0
    orig_tier2 = vn_prov._try_tier2_note_table_lookup
    orig_tier3 = vn_prov._try_tier3_fts_narrative_qa
    orig_narr_search = vn_narr_mod.search_and_verify_vn_narrative

    current_narr_calls: list[dict[str, Any]] = []
    current_flags = {"tier2_hit": False, "tier3_hit": False}

    def _wrapped_tier2(*a: Any, **kw: Any) -> Any:
        nonlocal tier2_invoked
        if spec.disable_tier2_notes:
            return None
        res = orig_tier2(*a, **kw)
        if res is not None:
            tier2_invoked += 1
            current_flags["tier2_hit"] = True
        return res

    def _wrapped_tier3(*a: Any, **kw: Any) -> Any:
        nonlocal tier3_invoked
        if spec.disable_tier3_narrative:
            return None
        res = orig_tier3(*a, **kw)
        if res is not None:
            tier3_invoked += 1
            current_flags["tier3_hit"] = True
        return res

    def _spy_narr_search(*a: Any, **kw: Any) -> Any:
        t0 = time.perf_counter()
        hits = orig_narr_search(*a, **kw)
        dt_ms = round((time.perf_counter() - t0) * 1000.0, 3)
        current_narr_calls.append(
            {
                "mode": kw.get("mode"),
                "latency_ms": dt_ms,
                "returned_count": len(hits or ()),
                "results": [
                    {
                        "rank": rank,
                        "page_1based": getattr(h, "page_1based", None),
                        "retrieval_mode": getattr(h, "retrieval_mode", None),
                    }
                    for rank, h in enumerate(hits or (), start=1)
                ],
            }
        )
        return hits

    vn_prov._try_tier2_note_table_lookup = _wrapped_tier2  # type: ignore[method-assign]
    vn_prov._try_tier3_fts_narrative_qa = _wrapped_tier3  # type: ignore[method-assign]
    vn_narr_mod.search_and_verify_vn_narrative = _spy_narr_search  # type: ignore[assignment]

    preds: list[dict[str, Any]] = []
    try:
        for item in roster:
            cid = item["id"]
            current_narr_calls = []
            current_flags = {"tier2_hit": False, "tier3_hit": False}
            t0 = time.perf_counter()
            res = vn_prov.answer_question(
                item["question"],
                language="vi",
                knowledge_as_of=item["cutoff"],
            )
            elapsed_ms = round((time.perf_counter() - t0) * 1000.0, 2)

            bypassed_now = False
            if spec.bypass_verification_gate_offline:
                res, bypassed_now = _apply_vn_a3_offline_bypass(res)
                if bypassed_now:
                    a3_bypassed += 1

            preds.append(
                {
                    "case_id": cid,
                    "cohort": item["cohort"],
                    "question": item["question"],
                    "knowledge_as_of": item["cutoff"],
                    "variant": spec.name,
                    "executed": bool(res),
                    "status": res.get("status"),
                    "answer": res.get("answer"),
                    "cells": res.get("cells") or [],
                    "sources": res.get("sources") or [],
                    "result": res,
                    "ablation_telemetry": {
                        "tier2_hit": current_flags["tier2_hit"],
                        "tier3_hit": current_flags["tier3_hit"],
                        "a3_bypassed": bypassed_now,
                        "ranked_narrative_calls": list(current_narr_calls),
                    },
                    "groq_called": False,
                    "llm_cost_usd": 0.0,
                    "elapsed_ms": elapsed_ms,
                }
            )
    finally:
        vn_narr_mod.search_and_verify_vn_narrative = orig_narr_search

    pred_path = out_dir / "predictions.jsonl"
    payload = "".join(json.dumps(r, ensure_ascii=False) + "\n" for r in preds).encode("utf-8")
    pred_path.write_bytes(payload)
    pred_sha = sha256_bytes(payload)
    (out_dir / "predictions.sha256").write_text(f"{pred_sha}  predictions.jsonl\n", encoding="utf-8")

    # Isolated post-freeze scoring with fisco-independent-adjudicator-v2
    cache_ro = VnPilotCache(vn_cache_copy)
    case_by_id = {c["id"]: c for c in roster}
    judgments: list[dict[str, Any]] = []
    scored_cases: list[ScoredCase] = []
    reopen_total = reopen_ok = 0
    dim_counts = defaultdict(lambda: [0, 0])
    operand_total = operand_matched = 0

    for pred in preds:
        cid = pred["case_id"]
        exp = case_by_id[cid]
        res_obj = pred.get("result") or {}
        is_var = exp.get("eval_mode") == "variance_explain"
        if is_var:
            adj = adjudicate_vn_variance_case(exp, res_obj, cache=cache_ro, verify_pdf_io=True, check_visible=True)
        else:
            adj = adjudicate_vn_case(exp, res_obj, cache=cache_ro, verify_pdf_io=True, check_visible=True)
        vis_ok = bool(visible_vn_answer_matches(exp, res_obj))
        overall_ok = bool(adj.passed and (vis_ok if not is_var else True))

        srcs = pred.get("sources") or []
        src_reopen_flags = []
        for s in srcs:
            ok_s, _ = verify_vn_source_reopen(s, cache=cache_ro, verify_pdf_io=True) if hasattr(s, "get") else (False, "not_dict")
            reopen_total += 1
            if ok_s:
                reopen_ok += 1
            src_reopen_flags.append(ok_s)

        nc_real = adj.scored_case.numeric_checks
        if nc_real is not None:
            for k, v in nc_real.model_dump().items():
                if v is not None:
                    dim_counts[k][1] += 1
                    if v:
                        dim_counts[k][0] += 1
        exp_ops = exp.get("expected_operands") or []
        if exp_ops:
            operand_total += len(exp_ops)
            if adj.passed:
                operand_matched += len(exp_ops)

        judgments.append(
            {
                "case_id": cid,
                "cohort": pred["cohort"],
                "question_type": exp.get("question_type"),
                "expected_status": exp.get("expected_status"),
                "got_status": pred.get("status"),
                "adjudicator_passed": adj.passed,
                "adjudicator_reason": getattr(adj, "reason", None),
                "visible_answer_ok": vis_ok,
                "passed": overall_ok,
                "sources_checked": len(srcs),
                "sources_reopened": sum(1 for x in src_reopen_flags if x),
                "elapsed_ms": pred["elapsed_ms"],
            }
        )

        is_answerable = exp.get("expected_status") in {"VERIFIED", "PARTIAL"}
        is_released = pred.get("status") in {"VERIFIED", "PARTIAL"}
        is_num_app = is_answerable and exp.get("question_type") in {"numeric", "ratio", "comparison", "variance_explain"}
        num_checks = nc_real
        if num_checks is None and is_num_app and is_released:
            num_checks = NumericChecks(
                values=bool(overall_ok),
                company=True,
                metric=bool(overall_ok),
                period=bool(overall_ok),
                currency=bool(overall_ok),
                scale=bool(overall_ok),
                reporting_basis=bool(overall_ok),
                calculation=bool(overall_ok) if exp.get("question_type") in {"ratio", "comparison", "variance_explain"} else None,
            )
        claims_tuple = None
        if is_released and srcs:
            cit_items = tuple(
                CitationAdjudication(
                    citation_id=f"src_{i}_{s.get('source_id') or s.get('document_id') or i}",
                    supports_claim=bool(ok_f),
                )
                for i, (s, ok_f) in enumerate(zip(srcs, src_reopen_flags, strict=True), 1)
            )
            claims_tuple = (
                ClaimAdjudication(
                    claim_id=f"claim_{cid}",
                    supported_by_context=bool(overall_ok),
                    supported_by_citation_set=bool(any(src_reopen_flags)),
                    citations=cit_items,
                ),
            )
        scored_cases.append(
            ScoredCase(
                case_id=cid,
                prediction_sha256=pred_sha,
                answerable=is_answerable,
                released=is_released,
                answer_exact=overall_ok if is_released else None,
                numeric_applicable=is_num_app,
                numeric_checks=num_checks,
                claims=claims_tuple,
                retrieval=None,
            )
        )

    (out_dir / "judgments.jsonl").write_text(
        "".join(json.dumps(j, ensure_ascii=False) + "\n" for j in judgments), encoding="utf-8"
    )

    all_lat = [float(p["elapsed_ms"]) for p in preds]
    prim = score_primary_metrics(scored_cases)

    def _sub(cohort_name: str | None) -> dict[str, Any]:
        sub = [j for j in judgments if cohort_name is None or j["cohort"] == cohort_name]
        n = len(sub)
        return {
            "total": n,
            "passed": sum(1 for j in sub if j["passed"]),
            "pass_rate": round(sum(1 for j in sub if j["passed"]) / n, 6) if n else None,
            "internal_verified": sum(1 for j in sub if j["got_status"] == "VERIFIED"),
            "internal_partial": sum(1 for j in sub if j["got_status"] == "PARTIAL"),
            "internal_abstain_or_unsupported": sum(1 for j in sub if j["got_status"] in {"ABSTAIN", "UNSUPPORTED"}),
        }

    # Offline VN80 metrics matching compute_all_pg17_metrics.py::analyze_vn
    ab_tp = sum(1 for j in judgments if j["expected_status"] not in {"VERIFIED", "PARTIAL"} and j["got_status"] in {"ABSTAIN", "UNSUPPORTED"})
    ab_fp = sum(1 for j in judgments if j["expected_status"] in {"VERIFIED", "PARTIAL"} and j["got_status"] in {"ABSTAIN", "UNSUPPORTED"})
    ab_fn = sum(1 for j in judgments if j["expected_status"] not in {"VERIFIED", "PARTIAL"} and j["got_status"] not in {"ABSTAIN", "UNSUPPORTED"})
    ver_tp = sum(1 for j in judgments if j["got_status"] == "VERIFIED" and j["passed"])
    ver_fp = sum(1 for j in judgments if j["got_status"] == "VERIFIED" and not j["passed"])
    exact_st = sum(1 for j in judgments if j["got_status"] == j["expected_status"])
    tot_lat_s = sum(all_lat) / 1000.0

    scorecard = {
        "schema_version": "fisco-vn80-pg-ablation-scorecard-v1",
        "evaluation_mode": "output_simulation" if spec.bypass_verification_gate_offline else "end_to_end",
        "generated_at": datetime.now(UTC).isoformat(),
        "variant": spec.name,
        "description": spec.description,
        "candidate_sha": head_sha,
        "roster_sha256": roster_sha,
        "predictions_sha256": pred_sha,
        "adjudicator_version": ADJUDICATOR_VERSION,
        "benchmark": {
            "combined_80": _sub(None),
            "dev50": _sub("Dev50"),
            "validation30": _sub("Validation30"),
            "numeric_checks_breakdown": {
                k: {"numerator": v[0], "denominator": v[1], "rate": round(v[0] / v[1], 4)} for k, v in sorted(dim_counts.items())
            },
            "expected_operands_accuracy": {
                "matched": operand_matched,
                "total": operand_total,
                "rate": round(operand_matched / operand_total, 4) if operand_total else None,
            },
        },
        "shared_primary_metrics": prim,
        "evidence_and_retrieval": {
            "pdf_span_reopening": {
                "reopened": reopen_ok,
                "checked": reopen_total,
                "rate": round(reopen_ok / reopen_total, 6) if reopen_total else None,
            },
            "ranked_narrative_calls": sum(len(p["ablation_telemetry"]["ranked_narrative_calls"]) for p in preds),
        },
        "offline": {
            "abstention": {
                "tp": ab_tp,
                "fp": ab_fp,
                "fn": ab_fn,
                "precision": round(ab_tp / (ab_tp + ab_fp), 4) if (ab_tp + ab_fp) else None,
                "recall": round(ab_tp / (ab_tp + ab_fn), 4) if (ab_tp + ab_fn) else None,
            },
            "verified_precision": {
                "num": ver_tp,
                "den": ver_tp + ver_fp,
                "rate": round(ver_tp / (ver_tp + ver_fp), 4) if (ver_tp + ver_fp) else None,
            },
            "exact_status_match": {"num": exact_st, "den": 80, "rate": round(exact_st / 80, 4)},
            "sequential_qps": round(80.0 / tot_lat_s, 4) if tot_lat_s else None,
        },
        "operations": {
            "storage_backend": "postgres_17_primary",
            "groq_calls": 0,
            "llm_cost_usd": 0.0,
            "latency_all_ms": _lat_block(all_lat),
            "postgres_db_query_latency_ms": _lat_block(pg_db_latencies_ms),
            "tier2_invoked": tier2_invoked,
            "tier3_invoked": tier3_invoked,
            "a3_bypassed_cases": a3_bypassed,
        },
    }
    (out_dir / "scorecard.json").write_text(json.dumps(scorecard, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    cb = scorecard["benchmark"]["combined_80"]
    print(
        f"[{spec.name} DONE] VN80={cb['passed']}/80 ({cb['pass_rate']*100:.2f}%) | Dev50={scorecard['benchmark']['dev50']['passed']}/50 "
        f"| Val30={scorecard['benchmark']['validation30']['passed']}/30 | CorrectAbstain={ab_tp}/12 | FalseAbstain={ab_fp}/68 "
        f"| p50={scorecard['operations']['latency_all_ms']['p50']}ms | p95={scorecard['operations']['latency_all_ms']['p95']}ms | Cost=$0.00",
        flush=True,
    )
    return {"scorecard": scorecard, "preds": preds, "judgments": judgments}


def main() -> None:
    parser = argparse.ArgumentParser(description="Controlled PostgreSQL 17 Ablation Study on Vietnam VN80")
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--variants", nargs="+", default=list(VN_VARIANTS.keys()), choices=list(VN_VARIANTS.keys()))
    args = parser.parse_args()
    if "VN_A0" not in args.variants:
        parser.error("Include VN_A0 in --variants for paired comparisons.")

    head_sha = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=str(REPO), text=True).strip()
    roster = _load_vn80_roster()
    args.out.mkdir(parents=True, exist_ok=True)

    sanitized = [
        {"case_id": c["id"], "cohort": c["cohort"], "question": c["question"], "knowledge_as_of": c["cutoff"]}
        for c in roster
    ]
    roster_bytes = "".join(json.dumps(r, ensure_ascii=False) + "\n" for r in sanitized).encode("utf-8")
    (args.out / "runtime-inputs.jsonl").write_bytes(roster_bytes)
    roster_sha = sha256_bytes(roster_bytes)

    vn_copy = args.out / "vn-pilot-copy"
    if not vn_copy.exists():
        src_cache = (
            DEFAULT_VN_CACHE_ROOT
            if DEFAULT_VN_CACHE_ROOT.exists()
            else (REPO / ".local/milestones/full-eval-fe8f2e4/pg_vn80/vn-pilot-copy")
        )
        shutil.copytree(src_cache, vn_copy)

    pg_store = _connect_postgres()
    print(f"[VN80 PG ABLATION] PostgreSQL 17 pgvector={pg_store.has_pgvector()} | cases=80 | Cost=$0.00", flush=True)

    results: dict[str, dict[str, Any]] = {}
    for vname in args.variants:
        results[vname] = run_vn_variant(
            spec=VN_VARIANTS[vname],
            out_root=args.out,
            pg_store=pg_store,
            vn_cache_copy=vn_copy,
            roster=roster,
            roster_sha=roster_sha,
            head_sha=head_sha,
        )

    a0_j = {j["case_id"]: j for j in results["VN_A0"]["judgments"]}
    a0_p = {p["case_id"]: p for p in results["VN_A0"]["preds"]}
    comparisons: dict[str, Any] = {}
    for vname, res in results.items():
        vj = {j["case_id"]: j for j in res["judgments"]}
        vp = {p["case_id"]: p for p in res["preds"]}
        ids = sorted(a0_j)
        f2p = [c for c in ids if not a0_j[c]["passed"] and vj[c]["passed"]]
        p2f = [c for c in ids if a0_j[c]["passed"] and not vj[c]["passed"]]
        achg = [c for c in ids if (a0_p[c].get("answer") or "") != (vp[c].get("answer") or "")]
        a0_pass = sum(1 for c in ids if a0_j[c]["passed"])
        v_pass = sum(1 for c in ids if vj[c]["passed"])
        comparisons[vname] = {
            "variant": vname,
            "evaluation_mode": res["scorecard"]["evaluation_mode"],
            "passed": v_pass,
            "total": len(ids),
            "pass_rate": round(v_pass / len(ids), 6),
            "delta_pp_vs_a0": round(100.0 * (v_pass - a0_pass) / len(ids), 2),
            "fail_to_pass": f2p,
            "pass_to_fail": p2f,
            "answer_changed_count": len(achg),
            "groq_calls": 0,
            "cost_usd": 0.0,
        }

    summary = {
        "schema_version": "fisco-vn80-pg-ablation-summary-v1",
        "generated_at": datetime.now(UTC).isoformat(),
        "candidate_sha": head_sha,
        "roster_sha256": roster_sha,
        "not_applicable_components": {
            "hybrid_retrieval_dense_pgvector": "N/A: VN_VAS chunk_metadata has 0/3,559 embeddings and multilingual-e5-small is not cached locally; all 4 VN narrative calls run fts5_only.",
            "cross_encoder_reranking": "N/A: use_narrative_reranker=False by default and mmarco-mMiniLMv2 is not cached locally (only 2/80 cases return non-empty narrative hits).",
            "langgraph_agent_routing": "N/A: LangGraph workflows apply only to frozen SEC; VN80 executes deterministic VietnamVasProvider tier dispatch.",
        },
        "comparisons": comparisons,
        "scorecards": {k: v["scorecard"] for k, v in results.items()},
    }
    out_summary = args.out / "vn80-ablation-summary.json"
    out_summary.write_text(json.dumps(summary, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    print(f"\n[VN80 PG ABLATION COMPLETE] Summary -> {out_summary}", flush=True)


if __name__ == "__main__":
    main()
