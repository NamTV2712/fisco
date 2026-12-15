"""Failure-only FinanceBench 150 recovery harness (WP0 / WP11).

Executes ONLY the frozen 37-question non-passing roster against a pinned Git
candidate while strictly protecting all 113 historical passing predictions,
preserving the full cohort document universe, freezing predictions prior to
scoring, and verifying unchanged frozen Grounded V2 and M6 graders.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import shutil
import subprocess
import time
from collections import Counter
from datetime import UTC, datetime
from decimal import Decimal
from pathlib import Path
from typing import Any

from scripts import financebench_dev_pack as pack
from scripts.financebench_105 import DEV, VAL, VALIDATION
from scripts.qualify_product import _dev_graph
from scripts.run_financebench_market_evaluation import (
    DEFAULT_QV_CACHE,
    _open_budget,
    _score_frozen_predictions,
    _write_frozen_jsonl,
)

MARKET_ROOT = Path(".local/milestones/fisco-market-readiness")
FROZEN_V2_SHA256 = "cccb8971d459a4c510a01fa691ea57e58939fa87381c8c00ebd5fa112ea0d38f"
FROZEN_M6_SHA256 = "dd429c0f1d77c1091a6ff9886fc6a3a199dd43a5542583dc4d9c7590aee6ef52"
from scripts.score_dev60_v2 import FrozenPdfPages
from scripts.verify_financial_readiness import integrity_errors
from src.decision.financial_formula_compiler import FORMULA_COMPILER_VERSION
from src.decision.financial_question_plan import compile_financial_question_plan
from src.decision.financial_task_contract import TASK_CONTRACT_VERSION, evaluate_task_completion
from src.evaluation.citation_lineage import (
    aggregate_citation_integrity,
    classify_and_annotate_citations,
)
from src.evaluation.filing_adjudication import verify_frozen_scorers
from src.evaluation.financebench_dataset import build_company_splits
from src.evaluation.qualification_budget import SharedProviderBudget
from src.evaluation.qualification_receipts import sha256_bytes, write_rows
from src.local_research import public_result
from src.runtime.application import answer_question
from src.runtime.evidence_gated_llm_reader import _SYSTEM_PROMPT
from src.runtime.financial_operation_engine import OPERATION_ENGINE_VERSION
from src.runtime.groq_structured_prompts import (
    FORBIDDEN_REFINEMENT_KEYS,
    REFINEMENT_PROMPT_VERSION,
    all_refinement_prompt_hashes,
    refinement_prompt_sha256,
)

os.environ.setdefault("HF_HUB_OFFLINE", "1")
os.environ.setdefault("TRANSFORMERS_OFFLINE", "1")

HOLD = "financebench_holdout45"
SUPPORTED_SUITES = frozenset({DEV, VAL, HOLD})
DEFAULT_PROTECTED_PATH = Path(".local/milestones/financebench-final-150/baseline/protected113.jsonl")
HOLD_CORPUS_ROOT = MARKET_ROOT / "financebench/holdout45/corpus"


def _git_head_sha() -> str:
    return subprocess.check_output(["git", "rev-parse", "HEAD"], text=True).strip()


def _git_status_porcelain() -> list[str]:
    out = subprocess.check_output(["git", "status", "--porcelain"], text=True)
    return [ln for ln in out.splitlines() if ln.strip()]


def validate_failure_only_roster(
    roster_rows: list[dict[str, Any]],
    protected_ids: set[str],
) -> None:
    """Reject any roster violating Section 5.4 failure-only and benchmark-blindness rules."""
    if not roster_rows:
        raise ValueError("Failure-only roster cannot be empty")
    seen_ids: set[str] = set()
    for row in roster_rows:
        cid = str(row.get("case_id") or row.get("id") or "").strip()
        if not cid:
            raise ValueError("Roster entry missing case_id")
        if cid in seen_ids:
            raise ValueError(f"Duplicate case_id in roster: {cid}")
        seen_ids.add(cid)
        if cid in protected_ids:
            raise ValueError(f"Roster illegally includes protected successful case: {cid}")
        suite = str(row.get("suite") or "").strip()
        if suite not in SUPPORTED_SUITES:
            raise ValueError(f"Unsupported suite membership for {cid}: {suite!r}")
        forbidden = FORBIDDEN_REFINEMENT_KEYS & {k.casefold() for k in row if k not in {"case_id"}}
        if forbidden:
            raise ValueError(f"Sanitized runtime roster contains forbidden label keys for {cid}: {sorted(forbidden)}")


def _full_cohort_issuers() -> dict[str, set[str]]:
    """Return the FULL original company universe per cohort (never narrowed to failure issuers!)."""
    raw_all = [
        json.loads(ln)
        for ln in pack.FINANCEBENCH_SOURCE_PATH.read_text(encoding="utf-8").splitlines()
        if ln.strip()
    ]
    split_by_co = build_company_splits(raw_all)
    return {
        DEV: {r["company"] for r in raw_all if split_by_co[r["company"]] == "development"},
        VAL: {r["company"] for r in raw_all if split_by_co[r["company"]] == "validation"},
        HOLD: {r["company"] for r in raw_all if split_by_co[r["company"]] == "held_out"},
    }


def _load_labels_for_scoring(case_ids: set[str]) -> dict[str, dict[str, Any]]:
    """Load FinanceBench reference labels ONLY in the isolated post-freeze scoring stage."""
    labels: dict[str, dict[str, Any]] = {}
    for ln in pack.FINANCEBENCH_SOURCE_PATH.read_text(encoding="utf-8").splitlines():
        if not ln.strip():
            continue
        rec = json.loads(ln)
        fid = rec["financebench_id"]
        if fid in case_ids:
            labels[fid] = rec
    missing = case_ids - set(labels)
    if missing:
        raise ValueError(f"Missing FinanceBench labels for scoring: {sorted(missing)}")
    return labels


def run_replay37(
    *,
    stage: str,
    candidate_sha: str,
    roster_path: Path,
    protected_path: Path,
    provider_policy: str,
    budget_db: Path,
    approved_cap_usd: float,
    out_dir: Path,
    force_refinement: bool = False,
    allow_dirty: bool = False,
) -> dict[str, Any]:
    """Execute the failure-only replay, freeze predictions, then score with frozen graders."""
    # 1. Verify frozen grader hashes BEFORE doing any work
    scorer_hashes = verify_frozen_scorers()
    v2_sha = scorer_hashes["v2_grader_sha256"]
    m6_sha = scorer_hashes["m6_grader_sha256"]
    if v2_sha != FROZEN_V2_SHA256:
        raise RuntimeError(f"Grounded V2 grader fingerprint drift: {v2_sha} != {FROZEN_V2_SHA256}")
    if m6_sha != FROZEN_M6_SHA256:
        raise RuntimeError(f"Frozen M6 grader fingerprint drift: {m6_sha} != {FROZEN_M6_SHA256}")

    actual_head = _git_head_sha()
    if actual_head != candidate_sha:
        raise ValueError(f"Candidate SHA mismatch: --candidate-sha={candidate_sha} vs HEAD={actual_head}")
    dirty = _git_status_porcelain()
    if dirty and not allow_dirty:
        raise ValueError(f"Refusing official replay37 on dirty working tree ({len(dirty)} entries): {dirty[:5]}")

    if provider_policy not in {"offline", "financial-refinement-medium"}:
        raise ValueError(f"Unsupported provider policy: {provider_policy}")

    # 2. Load and validate protected113 and sanitized failure-only roster
    protected_rows = [
        json.loads(ln)
        for ln in protected_path.read_text(encoding="utf-8").splitlines()
        if ln.strip()
    ]
    protected_ids = {str(r.get("case_id") or r.get("id")) for r in protected_rows}
    roster_bytes = roster_path.read_bytes()
    roster_sha = sha256_bytes(roster_bytes)
    roster_rows = [json.loads(ln) for ln in roster_bytes.decode("utf-8").splitlines() if ln.strip()]
    validate_failure_only_roster(roster_rows, protected_ids)

    out_dir.mkdir(parents=True, exist_ok=True)
    if DEFAULT_QV_CACHE.is_file() and not (out_dir / "dev-query-vectors.sqlite").is_file():
        shutil.copyfile(DEFAULT_QV_CACHE, out_dir / "dev-query-vectors.sqlite")

    # Export sanitized runtime inputs copy
    sanitized_inputs = [
        {
            "case_id": r["case_id"],
            "suite": r["suite"],
            "question": r["question"],
            "issuer": r["issuer"],
            "pinned_document": r.get("pinned_document"),
            "authorized_runtime_context": r.get("authorized_runtime_context") or {"source_mode": "sec_filings"},
        }
        for r in roster_rows
    ]
    _write_frozen_jsonl(out_dir / "runtime-inputs.jsonl", sanitized_inputs)

    suite_packs = {DEV: pack.DEV_PACK, VAL: VALIDATION, HOLD: HOLD_CORPUS_ROOT}
    full_issuers = _full_cohort_issuers()
    prompt_hashes = all_refinement_prompt_hashes()
    prompt_fp = sha256_bytes(
        (
            _SYSTEM_PROMPT
            + "|"
            + REFINEMENT_PROMPT_VERSION
            + "|"
            + json.dumps(prompt_hashes, sort_keys=True)
            + "|"
            + OPERATION_ENGINE_VERSION
            + "|"
            + FORMULA_COMPILER_VERSION
            + "|"
            + TASK_CONTRACT_VERSION
        ).encode("utf-8")
    )

    manifest = {
        "schema_version": "financebench-recovery-150-manifest-v1",
        "created_at": datetime.now(UTC).isoformat(),
        "stage": stage,
        "candidate_sha": candidate_sha,
        "working_tree_clean": len(dirty) == 0,
        "provider_policy": provider_policy,
        "force_refinement": force_refinement,
        "roster_path": str(roster_path),
        "roster_sha256": roster_sha,
        "roster_count": len(roster_rows),
        "protected_roster_path": str(protected_path),
        "protected_roster_sha256": sha256_bytes(protected_path.read_bytes()),
        "protected_count": len(protected_ids),
        "approved_cap_usd": approved_cap_usd,
        "fingerprints": {
            "grounded_v2": v2_sha,
            "frozen_m6": m6_sha,
            "refinement_prompt": refinement_prompt_sha256(),
            "specialist_prompts": prompt_hashes,
            "combined_engine_prompt_fp": prompt_fp,
            "operation_engine_version": OPERATION_ENGINE_VERSION,
            "formula_compiler_version": FORMULA_COMPILER_VERSION,
            "task_contract_version": TASK_CONTRACT_VERSION,
        },
        "cohort_full_issuer_counts": {k: len(v) for k, v in full_issuers.items()},
    }
    (out_dir / "candidate-manifest.json").write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")

    # 3. Prediction Stage (strictly benchmark-blind; NO reference labels loaded!)
    pred_path = out_dir / "predictions.jsonl"
    sha_path = out_dir / "predictions.sha256"
    usage_rows: list[dict[str, Any]] = []
    arb_rows: list[dict[str, Any]] = []

    if pred_path.is_file() and sha_path.is_file():
        rows = [json.loads(ln) for ln in pred_path.read_text(encoding="utf-8").splitlines() if ln.strip()]
        existing_sha = sha_path.read_text(encoding="utf-8").strip().split()[0]
        actual_sha = sha256_bytes(pred_path.read_bytes())
        if actual_sha != existing_sha or len(rows) != len(roster_rows):
            raise ValueError(f"Frozen predictions verification failed in {out_dir}")
        pred_sha = existing_sha
    else:
        budget = _open_budget(
            budget_db,
            policy="offline-deterministic" if provider_policy == "offline" else provider_policy,
            cap_usd=Decimal(str(approved_cap_usd)),
        )
        graphs: dict[str, Any] = {}
        pages_map: dict[str, FrozenPdfPages] = {}
        rows = []
        task_namespace = f"fb150-{stage}-{candidate_sha[:8]}"

        for idx, item in enumerate(sanitized_inputs, 1):
            cid = item["case_id"]
            suite = item["suite"]
            question = item["question"]
            issuer = item["issuer"]
            pinned_doc = item.get("pinned_document")

            ckpt_fp = sha256_bytes(
                json.dumps(
                    [candidate_sha, provider_policy, force_refinement, roster_sha, suite, cid, question, issuer, prompt_fp],
                    sort_keys=True,
                ).encode("utf-8")
            )
            ckpt = out_dir / "completed" / suite / f"{cid}.jsonl"
            if ckpt.is_file():
                row = json.loads(ckpt.read_text(encoding="utf-8"))
                if row.get("checkpoint_fingerprint") != ckpt_fp:
                    raise ValueError(f"Candidate/checkpoint mismatch for {cid}: refusing to mix candidates")
                rows.append(row)
                continue

            if suite not in graphs:
                # Preserve COMPLETE original cohort issuer universe (Section 5.3)
                g, pages = _dev_graph(out_dir, full_issuers[suite], pack=suite_packs[suite])
                graphs[suite] = g
                pages_map[suite] = pages

            g = graphs[suite]
            pages = pages_map[suite]
            g.enable_offline_recovery = True
            use_groq = provider_policy == "financial-refinement-medium"
            g.enable_llm_fallback = use_groq
            g.enable_financial_refinement = use_groq
            g.force_financial_refinement = bool(use_groq and force_refinement)
            g._last_refinement_diag = None

            call = None
            call_stats = {
                "calls": 0,
                "prompt_tokens": 0,
                "completion_tokens": 0,
                "cache_hits": 0,
                "fresh_calls": 0,
                "cost_usd": 0.0,
            }
            if use_groq:
                call = budget.callable(
                    "generator",
                    f"{task_namespace}/{suite}/{cid}",
                    reasoning_effort="medium",
                )

                def _propose(system: str, user: str) -> str:
                    resp = call(system, user)
                    usage = call.last_usage or {}
                    call_stats["calls"] += 1
                    call_stats["prompt_tokens"] += int(usage.get("prompt_tokens") or 0)
                    call_stats["completion_tokens"] += int(usage.get("completion_tokens") or 0)
                    if usage.get("cache_hit"):
                        call_stats["cache_hits"] += 1
                    else:
                        call_stats["fresh_calls"] += 1
                    call_stats["cost_usd"] += float(usage.get("cost_usd") or 0.0)
                    _propose.last_usage = usage
                    return resp

                _propose.model_id = call.model_id
                _propose.last_usage = {}
                g.llm_proposer = _propose
            else:
                g.llm_proposer = None

            t0 = time.perf_counter()
            execution = answer_question(
                g,
                question,
                pinned_document=pinned_doc,
                issuer_context=issuer,
                request_id=f"fb150-{stage}-{suite}-{cid}",
            )
            elapsed_ms = round((time.perf_counter() - t0) * 1000, 2)
            row = public_result(execution)
            classify_and_annotate_citations(row, execution, pages)

            plan = compile_financial_question_plan(question, issuer_context=issuer)
            tc_audit = (
                evaluate_task_completion(
                    plan.task_contract,
                    answer=str(row.get("answer") or ""),
                    status=str(row.get("status") or ""),
                    has_terminal_calculation=bool(execution.ledger_snapshot.calculations),
                    evidence_count=len(row.get("sources") or []),
                )
                if plan.task_contract is not None
                else None
            )

            unavail = list(call.unavailable) if call is not None else []
            missing_inf = bool(unavail) and row["status"] != "VERIFIED"
            ref_diag = getattr(g, "_last_refinement_diag", None)
            row.update(
                id=cid,
                suite=suite,
                question=question,
                issuer=issuer,
                execution_class=f"failure_only_{stage}",
                candidate_sha=candidate_sha,
                provider_policy=provider_policy,
                compiled_operation=plan.operation,
                compiled_periods=list(plan.periods),
                task_complete=bool(tc_audit.complete) if tc_audit is not None else None,
                task_missing_outputs=list(tc_audit.missing_outputs) if tc_audit is not None else [],
                recovery_passes=execution.recovery_passes,
                measurement="UNMEASURED" if missing_inf else "EXECUTED",
                inference_unavailable=unavail,
                llm_calls=call_stats["calls"],
                llm_fresh_calls=call_stats["fresh_calls"],
                llm_cache_hits=call_stats["cache_hits"],
                input_tokens=call_stats["prompt_tokens"],
                output_tokens=call_stats["completion_tokens"],
                llm_cost_usd=round(call_stats["cost_usd"], 6),
                refinement_diag=ref_diag,
                checkpoint_fingerprint=ckpt_fp,
                elapsed_ms=elapsed_ms,
            )
            row["integrity_errors"] = integrity_errors(row)
            ckpt.parent.mkdir(parents=True, exist_ok=True)
            write_rows(ckpt, (row,))
            rows.append(row)

            usage_rows.append(
                {
                    "id": cid,
                    "suite": suite,
                    "issuer": issuer,
                    "operation": plan.operation,
                    "llm_calls": call_stats["calls"],
                    "fresh_calls": call_stats["fresh_calls"],
                    "cache_hits": call_stats["cache_hits"],
                    "prompt_tokens": call_stats["prompt_tokens"],
                    "completion_tokens": call_stats["completion_tokens"],
                    "cost_usd": round(call_stats["cost_usd"], 6),
                    "strategy": (ref_diag or {}).get("strategy"),
                    "decision": (ref_diag or {}).get("decision"),
                    "adopted": (ref_diag or {}).get("adopted", False),
                }
            )
            arb_rows.append(
                {
                    "id": cid,
                    "suite": suite,
                    "issuer": issuer,
                    "operation": plan.operation,
                    "final_status": row["status"],
                    "executed_reader": (row.get("execution_trace") or {}).get("executed_reader"),
                    "refinement_invoked": bool(ref_diag and ref_diag.get("invoked")),
                    "strategy": (ref_diag or {}).get("strategy"),
                    "decision": (ref_diag or {}).get("decision"),
                    "winner": (ref_diag or {}).get("winner", "deterministic"),
                    "adopted": bool(ref_diag and ref_diag.get("adopted")),
                    "risk_signals": (ref_diag or {}).get("risk_signals", []),
                }
            )
            print(
                f"  [{stage}] {idx:02d}/{len(sanitized_inputs)} {cid} ({issuer[:14]:14s}) "
                f"op={plan.operation[:24]:24s} status={row['status']:8s} llm={call_stats['calls']} ({elapsed_ms}ms)",
                flush=True,
            )

        pred_sha = _write_frozen_jsonl(pred_path, rows)
        _write_frozen_jsonl(out_dir / "provider-usage.jsonl", usage_rows)
        _write_frozen_jsonl(out_dir / "candidate-arbitration.jsonl", arb_rows)

    # 4. Isolated Post-Freeze Scoring Stage (unchanged Grounded V2 + Frozen M6, NO LLM judge)
    case_ids = {r["id"] for r in rows}
    labels = _load_labels_for_scoring(case_ids)
    active_packs = {s: suite_packs[s] for s in {r["suite"] for r in rows}}
    judgments, score_summary = _score_frozen_predictions(
        rows=rows,
        pred_sha=pred_sha,
        labels=labels,
        suite_packs=active_packs,
    )
    _write_frozen_jsonl(out_dir / "judgments.jsonl", judgments)

    citation_summary = aggregate_citation_integrity(rows)
    summary = {
        "schema_version": "financebench-recovery-150-summary-v1",
        "generated_at": datetime.now(UTC).isoformat(),
        "stage": stage,
        "candidate_sha": candidate_sha,
        "provider_policy": provider_policy,
        "predictions_sha256": pred_sha,
        "grounded_v2_fingerprint": v2_sha,
        "frozen_m6_fingerprint": m6_sha,
        "replay37_scores": score_summary,
        "citation_integrity": citation_summary,
        "cumulative_150_projection": {
            "protected_113_passed": len(protected_ids),
            "replay37_passed": score_summary["combined"]["grounded_v2_passed"],
            "cumulative_passed": len(protected_ids) + score_summary["combined"]["grounded_v2_passed"],
            "denominator": len(protected_ids) + len(rows),
            "cumulative_rate": round(
                (len(protected_ids) + score_summary["combined"]["grounded_v2_passed"])
                / (len(protected_ids) + len(rows)),
                6,
            ),
            "single_version_full_evaluation": False,
            "protocol_note": "Cross-version failure-only recovery score preserving 113 prior passing predictions and replaying 37 non-passes.",
        },
        "verdict_counts": dict(Counter(j["verdict"] for j in judgments)),
    }
    (out_dir / "summary.json").write_text(json.dumps(summary, indent=2) + "\n", encoding="utf-8")
    return summary


def main() -> None:
    parser = argparse.ArgumentParser(description="FiSco FinanceBench 150 failure-only recovery runner")
    parser.add_argument("--stage", default="replay37", choices=["replay37", "diagnostic"])
    parser.add_argument("--candidate-sha", required=True)
    parser.add_argument("--roster", type=Path, required=True)
    parser.add_argument("--protected-roster", type=Path, default=DEFAULT_PROTECTED_PATH)
    parser.add_argument("--provider-policy", default="financial-refinement-medium", choices=["offline", "financial-refinement-medium"])
    parser.add_argument("--budget-db", type=Path, required=True)
    parser.add_argument("--approved-cap-usd", type=float, default=5.0)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--force-refinement", action="store_true")
    parser.add_argument("--allow-dirty", action="store_true")
    args = parser.parse_args()

    summary = run_replay37(
        stage=args.stage,
        candidate_sha=args.candidate_sha,
        roster_path=args.roster,
        protected_path=args.protected_roster,
        provider_policy=args.provider_policy,
        budget_db=args.budget_db,
        approved_cap_usd=args.approved_cap_usd,
        out_dir=args.out,
        force_refinement=args.force_refinement,
        allow_dirty=args.allow_dirty,
    )
    comb = summary["replay37_scores"]["combined"]
    cum = summary["cumulative_150_projection"]
    print(
        f"\n[{args.stage} COMPLETE] Replay37 V2={comb['grounded_v2_passed']}/{comb['total']} "
        f"| M6={comb['m6_strict_passed']}/{comb['total']} "
        f"| Cumulative 150={cum['cumulative_passed']}/{cum['denominator']} ({cum['cumulative_rate']*100:.2f}%)"
    )


if __name__ == "__main__":
    main()
