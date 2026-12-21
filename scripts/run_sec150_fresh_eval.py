"""Fresh full FinanceBench SEC 150 evaluation runner on any clean pinned Git HEAD."""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import shutil
import statistics
import subprocess
import sys
import time
from collections import Counter
from datetime import UTC, datetime
from decimal import Decimal
from pathlib import Path
from typing import Any

os.environ["HF_HUB_OFFLINE"] = "1"
os.environ["TRANSFORMERS_OFFLINE"] = "1"

REPO = Path(__file__).resolve().parents[1]
if str(REPO) not in sys.path:
    sys.path.insert(0, str(REPO))

from scripts import financebench_dev_pack as pack
from scripts.financebench_105 import DEV, VAL, VALIDATION
from scripts.qualify_product import _dev_graph
from scripts.run_financebench_market_evaluation import (
    DEFAULT_QV_CACHE,
    _open_budget,
    _score_frozen_predictions,
    _write_frozen_jsonl,
)
from scripts.verify_financial_readiness import integrity_errors
from src.decision.financial_question_plan import compile_financial_question_plan
from src.decision.financial_task_contract import evaluate_task_completion
from src.evaluation.citation_lineage import (
    aggregate_citation_integrity,
    classify_and_annotate_citations,
)
from src.evaluation.filing_adjudication import verify_frozen_scorers
from src.evaluation.financebench_dataset import build_company_splits
from src.evaluation.qualification_receipts import sha256_bytes, write_rows
from src.local_research import public_result
from src.runtime.application import answer_question

HOLD = "financebench_holdout45"
HOLD_CORPUS = REPO / ".local/milestones/fisco-market-readiness/financebench/holdout45/corpus"
DEFAULT_BUDGET_DB = REPO / ".local/milestones/financebench-quality-v2/shared-provider.sqlite"
FROZEN_V2_SHA256 = "cccb8971d459a4c510a01fa691ea57e58939fa87381c8c00ebd5fa112ea0d38f"
FROZEN_M6_SHA256 = "dd429c0f1d77c1091a6ff9886fc6a3a199dd43a5542583dc4d9c7590aee6ef52"


class _SpyRetriever:
    """Non-invasive wrapper around a graph retriever to record actual ranked retrieval results."""

    def __init__(self, inner: Any) -> None:
        self._inner = inner
        self.calls: list[dict[str, Any]] = []

    def reset_trace(self) -> None:
        self.calls = []

    def retrieve(self, query: str, *args: Any, **kwargs: Any) -> Any:
        hits = self._inner.retrieve(query, *args, **kwargs)
        recorded = []
        for rank, item in enumerate(hits or (), start=1):
            if isinstance(item, dict):
                recorded.append(
                    {
                        "rank": rank,
                        "chunk_id": item.get("chunk_id"),
                        "document_id": item.get("document_id") or item.get("doc_name"),
                        "page_number": item.get("page_number"),
                        "score": item.get("score"),
                        "text": str(item.get("text") or "")[:2000],
                    }
                )
        self.calls.append(
            {
                "query": query,
                "top_k": kwargs.get("top_k"),
                "returned_count": len(recorded),
                "results": recorded,
            }
        )
        return hits

    def __getattr__(self, name: str) -> Any:
        return getattr(self._inner, name)


def _pct(vals: list[float], p: float) -> float | None:
    if len(vals) < 2:
        return None
    s = sorted(vals)
    idx = (len(s) - 1) * p
    lo = int(idx)
    hi = min(lo + 1, len(s) - 1)
    frac = idx - lo
    return round(s[lo] * (1 - frac) + s[hi] * frac, 2)


def _eval_retrieval_gold(
    ranked_calls: list[dict[str, Any]],
    gold_evidence: list[dict[str, Any]],
    k_values: tuple[int, ...] = (5, 10, 20),
) -> dict[str, Any] | None:
    """Compute any_gold@k and all_gold@k strictly from ranked retrieval calls (never citations)."""
    if not ranked_calls:
        return None
    gold_pages = {
        (ev.get("doc_name"), int(ev["evidence_page_num"]) + 1)
        for ev in (gold_evidence or ())
        if ev.get("doc_name") and ev.get("evidence_page_num") is not None
    }
    if not gold_pages:
        return None
    # Deduplicate ranked hits preserving best (earliest) rank across retrieval calls
    seen: set[tuple[str, int]] = set()
    ordered_pages: list[tuple[str, int]] = []
    for call in ranked_calls:
        for r in call.get("results") or ():
            doc = r.get("document_id")
            pg = r.get("page_number")
            if isinstance(doc, str) and isinstance(pg, int) and (doc, pg) not in seen:
                seen.add((doc, pg))
                ordered_pages.append((doc, pg))
    out: dict[str, Any] = {"gold_page_count": len(gold_pages), "retrieved_unique_pages": len(ordered_pages)}
    for k in k_values:
        topk = set(ordered_pages[:k])
        out[f"any_gold@{k}"] = bool(gold_pages & topk)
        out[f"all_gold@{k}"] = gold_pages.issubset(topk)
    return out


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--budget-db", type=Path, default=DEFAULT_BUDGET_DB)
    parser.add_argument("--approved-cap-usd", type=float, default=5.0)
    args = parser.parse_args()

    head_sha = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=str(REPO), text=True).strip()
    dirty = [ln for ln in subprocess.check_output(["git", "status", "--porcelain"], cwd=str(REPO), text=True).splitlines() if ln.strip()]
    assert not dirty, f"Working tree not clean: {dirty}"

    scorers = verify_frozen_scorers()
    assert scorers["v2_grader_sha256"] == FROZEN_V2_SHA256
    assert scorers["m6_grader_sha256"] == FROZEN_M6_SHA256

    raw_all = [
        json.loads(ln)
        for ln in pack.FINANCEBENCH_SOURCE_PATH.read_text(encoding="utf-8").splitlines()
        if ln.strip()
    ]
    assert len(raw_all) == 150, f"Expected 150 cases, got {len(raw_all)}"
    split_by_co = build_company_splits(raw_all)
    suite_of_split = {"development": DEV, "validation": VAL, "held_out": HOLD}
    issuers_by_suite = {
        DEV: {r["company"] for r in raw_all if split_by_co[r["company"]] == "development"},
        VAL: {r["company"] for r in raw_all if split_by_co[r["company"]] == "validation"},
        HOLD: {r["company"] for r in raw_all if split_by_co[r["company"]] == "held_out"},
    }
    suite_packs = {DEV: pack.DEV_PACK, VAL: VALIDATION, HOLD: HOLD_CORPUS}

    # Build strictly sanitized runtime roster (NO reference answers, NO gold pages)
    sanitized_roster = [
        {
            "case_id": r["financebench_id"],
            "suite": suite_of_split[split_by_co[r["company"]]],
            "question": r["question"],
            "issuer": r["company"],
        }
        for r in raw_all
    ]
    out_dir: Path = args.out
    out_dir.mkdir(parents=True, exist_ok=True)
    if DEFAULT_QV_CACHE.is_file() and not (out_dir / "dev-query-vectors.sqlite").is_file():
        shutil.copyfile(DEFAULT_QV_CACHE, out_dir / "dev-query-vectors.sqlite")

    roster_sha = _write_frozen_jsonl(out_dir / "runtime-inputs.jsonl", sanitized_roster)
    policy = "financial-refinement-medium"
    manifest = {
        "schema_version": "fisco-sec150-fresh-eval-v1",
        "started_at": datetime.now(UTC).isoformat(),
        "candidate_sha": head_sha,
        "working_tree_clean": True,
        "provider_policy": policy,
        "roster_count": len(sanitized_roster),
        "cohort_counts": dict(Counter(r["suite"] for r in sanitized_roster)),
        "roster_sha256": roster_sha,
        "grounded_v2_sha256": FROZEN_V2_SHA256,
        "frozen_m6_sha256": FROZEN_M6_SHA256,
        "approved_cap_usd": args.approved_cap_usd,
    }
    (out_dir / "candidate-manifest.json").write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")

    pred_path = out_dir / "predictions.jsonl"
    sha_path = out_dir / "predictions.sha256"
    if pred_path.is_file() and sha_path.is_file():
        rows = [json.loads(ln) for ln in pred_path.read_text(encoding="utf-8").splitlines() if ln.strip()]
        pred_sha = sha_path.read_text(encoding="utf-8").strip().split()[0]
        assert sha256_bytes(pred_path.read_bytes()) == pred_sha and len(rows) == 150
    else:
        budget = _open_budget(args.budget_db, policy=policy, cap_usd=Decimal(str(args.approved_cap_usd)))
        graphs: dict[str, Any] = {}
        spies: dict[str, _SpyRetriever] = {}
        pages_map: dict[str, Any] = {}
        rows = []
        ns = f"fb150-fresh-{head_sha[:8]}"

        for idx, item in enumerate(sanitized_roster, 1):
            cid = item["case_id"]
            suite = item["suite"]
            question = item["question"]
            issuer = item["issuer"]
            ckpt_fp = sha256_bytes(json.dumps([head_sha, policy, roster_sha, suite, cid, question, issuer], sort_keys=True).encode("utf-8"))
            ckpt = out_dir / "completed" / suite / f"{cid}.jsonl"
            if ckpt.is_file():
                row = json.loads(ckpt.read_text(encoding="utf-8"))
                if row.get("checkpoint_fingerprint") != ckpt_fp:
                    raise ValueError(f"Checkpoint mismatch for {cid}")
                rows.append(row)
                continue

            if suite not in graphs:
                g, pages = _dev_graph(out_dir, issuers_by_suite[suite], pack=suite_packs[suite])
                spy = _SpyRetriever(g.retriever)
                g.retriever = spy
                graphs[suite] = g
                spies[suite] = spy
                pages_map[suite] = pages

            g = graphs[suite]
            spy = spies[suite]
            pages = pages_map[suite]
            spy.reset_trace()
            g.enable_offline_recovery = True
            g.enable_llm_fallback = True
            g.enable_financial_refinement = True
            g.force_financial_refinement = False
            g._last_refinement_diag = None

            call = budget.callable("generator", f"{ns}/{suite}/{cid}", reasoning_effort="medium")
            call_stats = {"calls": 0, "fresh_calls": 0, "cache_hits": 0, "prompt_tokens": 0, "completion_tokens": 0, "cost_usd": 0.0}
            model_inputs: list[dict[str, Any]] = []
            llm_errors: list[str] = []

            def _propose(system: str, user: str) -> str:
                model_inputs.append({"call_index": len(model_inputs) + 1, "model_id": call.model_id, "system_prompt": system, "user_prompt": user})
                before_micros = int(budget.report().get("charged_micros") or 0)
                try:
                    resp = call(system, user)
                    after_micros = int(budget.report().get("charged_micros") or 0)
                    usage = call.last_usage or {}
                    call_stats["calls"] += 1
                    call_stats["prompt_tokens"] += int(usage.get("prompt_tokens") or 0)
                    call_stats["completion_tokens"] += int(usage.get("completion_tokens") or 0)
                    if usage.get("cache_hit"):
                        call_stats["cache_hits"] += 1
                    else:
                        call_stats["fresh_calls"] += 1
                    delta_usd = max(0, after_micros - before_micros) / 1_000_000.0
                    call_stats["cost_usd"] += delta_usd if delta_usd > 0 else float(usage.get("cost_usd") or 0.0)
                    _propose.last_usage = usage
                    return resp
                except Exception as exc:
                    llm_errors.append(f"{type(exc).__name__}: {exc}")
                    raise

            _propose.model_id = call.model_id
            _propose.last_usage = {}
            g.llm_proposer = _propose

            t0 = time.perf_counter()
            runtime_err: str | None = None
            execution = None
            try:
                execution = answer_question(g, question, issuer_context=issuer, request_id=f"sec150-{suite}-{cid}")
            except Exception as exc:
                runtime_err = f"{type(exc).__name__}: {exc}"
            elapsed_ms = round((time.perf_counter() - t0) * 1000, 2)

            if execution is not None:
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
                meas = "UNMEASURED" if missing_inf else "EXECUTED"
                rec_passes = execution.recovery_passes
            else:
                plan = compile_financial_question_plan(question, issuer_context=issuer)
                tc_audit = None
                unavail = [runtime_err] if runtime_err else []
                meas = "ERROR"
                rec_passes = 0
                row = {
                    "answer": "",
                    "status": "ERROR",
                    "sources": [],
                    "calculations": [],
                    "verification": {"disposition": "ERROR", "claims": [], "reason_codes": [runtime_err or "runtime_error"]},
                    "citation_coordinate_integrity": {
                        "checked": 0, "reopened": 0, "raw_span_reopened": 0, "normalized_valid": 0,
                        "valid_calculation_dependencies": 0, "authorized_question_constants": 0,
                        "missing_source_ids": [], "unresolved_reference_count": 0,
                        "reopening_rate": None, "reopening_status": "NOT_APPLICABLE",
                        "semantic_citation_support": None, "failures": [], "lineage": [],
                    },
                }
            row.update(
                id=cid,
                suite=suite,
                question=question,
                issuer=issuer,
                candidate_sha=head_sha,
                provider_policy=policy,
                compiled_operation=plan.operation,
                compiled_periods=list(plan.periods),
                task_complete=bool(tc_audit.complete) if tc_audit is not None else False,
                task_missing_outputs=list(tc_audit.missing_outputs) if tc_audit is not None else [],
                ranked_retrieval_calls=list(spy.calls),
                model_input_contexts=model_inputs,
                llm_errors=llm_errors,
                runtime_error=runtime_err,
                recovery_passes=rec_passes,
                measurement=meas,
                inference_unavailable=unavail,
                llm_calls=call_stats["calls"],
                llm_fresh_calls=call_stats["fresh_calls"],
                llm_cache_hits=call_stats["cache_hits"],
                input_tokens=call_stats["prompt_tokens"],
                output_tokens=call_stats["completion_tokens"],
                llm_cost_usd=round(call_stats["cost_usd"], 6),
                refinement_diag=getattr(g, "_last_refinement_diag", None),
                checkpoint_fingerprint=ckpt_fp,
                elapsed_ms=elapsed_ms,
            )
            row["integrity_errors"] = integrity_errors(row)
            ckpt.parent.mkdir(parents=True, exist_ok=True)
            write_rows(ckpt, (row,))
            rows.append(row)
            if idx % 15 == 0 or idx == len(sanitized_roster):
                print(f"[SEC150] {idx:03d}/150 | last={cid} ({suite}) status={row['status']} llm={call_stats['calls']} ({elapsed_ms}ms)", flush=True)

        pred_sha = _write_frozen_jsonl(pred_path, rows)

    # Post-freeze isolated scoring
    labels = {r["financebench_id"]: r for r in raw_all}
    judgments, score_summary = _score_frozen_predictions(rows=rows, pred_sha=pred_sha, labels=labels, suite_packs=suite_packs)
    _write_frozen_jsonl(out_dir / "judgments.jsonl", judgments)

    # Compute retrieval gold@k strictly from ranked_retrieval_calls
    ret_evals = []
    for r in rows:
        ev_res = _eval_retrieval_gold(r.get("ranked_retrieval_calls") or [], labels[r["id"]].get("evidence") or [])
        if ev_res is not None:
            ret_evals.append({"id": r["id"], "suite": r["suite"], **ev_res})

    # Latency & operations metrics
    all_lat = [float(r["elapsed_ms"]) for r in rows]
    local_lat = [float(r["elapsed_ms"]) for r in rows if int(r.get("llm_calls") or 0) == 0]
    groq_lat = [float(r["elapsed_ms"]) for r in rows if int(r.get("llm_calls") or 0) > 0]

    def _cohort_block(sub_j: list[dict[str, Any]], sub_r: list[dict[str, Any]]) -> dict[str, Any]:
        n = len(sub_j)
        v2_p = sum(1 for j in sub_j if j["passed"])
        m6_ok = {"grounded_correct", "exact_match", "rounding_equivalent", "grounded_exact", "grounded_rounding_or_format_equivalent"}
        m6_p = sum(1 for j in sub_j if j["strict"] in m6_ok)
        ver_p = sum(1 for j in sub_j if j["status"] == "VERIFIED")
        return {
            "total": n,
            "executed": sum(1 for j in sub_j if j["measurement"] == "EXECUTED"),
            "grounded_v2_passed": v2_p,
            "grounded_v2_rate": round(v2_p / n, 6) if n else None,
            "m6_strict_passed": m6_p,
            "m6_strict_rate": round(m6_p / n, 6) if n else None,
            "internal_verified": ver_p,
            "internal_verified_rate": round(ver_p / n, 6) if n else None,
            "task_complete": sum(1 for r in sub_r if r.get("task_complete") is True),
            "groq_called_cases": sum(1 for r in sub_r if int(r.get("llm_calls") or 0) > 0),
            "llm_calls_total": sum(int(r.get("llm_calls") or 0) for r in sub_r),
            "input_tokens_total": sum(int(r.get("input_tokens") or 0) for r in sub_r),
            "output_tokens_total": sum(int(r.get("output_tokens") or 0) for r in sub_r),
            "llm_cost_usd_total": round(sum(float(r.get("llm_cost_usd") or 0.0) for r in sub_r), 6),
        }

    dev_val_j = [j for j in judgments if j["suite"] in {DEV, VAL}]
    dev_val_r = [r for r in rows if r["suite"] in {DEV, VAL}]
    hold_j = [j for j in judgments if j["suite"] == HOLD]
    hold_r = [r for r in rows if r["suite"] == HOLD]

    cit_agg = aggregate_citation_integrity(rows)
    scorecard = {
        "schema_version": "fisco-sec150-scorecard-v1",
        "generated_at": datetime.now(UTC).isoformat(),
        "candidate_sha": head_sha,
        "predictions_sha256": pred_sha,
        "evaluation_classification": "post_tuning_fresh_full_150",
        "immutable_original_holdout45_first_exposure": {"passed": 13, "total": 45, "rate": round(13 / 45, 6)},
        "benchmark": {
            "combined_150": _cohort_block(judgments, rows),
            "dev_plus_val_105": _cohort_block(dev_val_j, dev_val_r),
            "dev60": _cohort_block([j for j in judgments if j["suite"] == DEV], [r for r in rows if r["suite"] == DEV]),
            "val45": _cohort_block([j for j in judgments if j["suite"] == VAL], [r for r in rows if r["suite"] == VAL]),
            "former_holdout_45": _cohort_block(hold_j, hold_r),
            "verdicts": dict(Counter(j["verdict"] for j in judgments)),
        },
        "evidence_and_retrieval": {
            "citation_integrity": cit_agg,
            "ranked_retrieval_measured_cases": len(ret_evals),
            "ranked_retrieval_total_cases": len(rows),
            "any_gold@5": {"numerator": sum(1 for x in ret_evals if x["any_gold@5"]), "denominator": len(ret_evals)} if ret_evals else "UNMEASURED",
            "all_gold@5": {"numerator": sum(1 for x in ret_evals if x["all_gold@5"]), "denominator": len(ret_evals)} if ret_evals else "UNMEASURED",
            "any_gold@10": {"numerator": sum(1 for x in ret_evals if x["any_gold@10"]), "denominator": len(ret_evals)} if ret_evals else "UNMEASURED",
            "all_gold@10": {"numerator": sum(1 for x in ret_evals if x["all_gold@10"]), "denominator": len(ret_evals)} if ret_evals else "UNMEASURED",
            "any_gold@20": {"numerator": sum(1 for x in ret_evals if x["any_gold@20"]), "denominator": len(ret_evals)} if ret_evals else "UNMEASURED",
            "all_gold@20": {"numerator": sum(1 for x in ret_evals if x["all_gold@20"]), "denominator": len(ret_evals)} if ret_evals else "UNMEASURED",
            "unmeasured_direct_path_cases": len(rows) - len(ret_evals),
        },
        "operations": {
            "execution_coverage": {"numerator": sum(1 for r in rows if r["measurement"] == "EXECUTED"), "denominator": 150},
            "llm_error_cases": sum(1 for r in rows if r.get("llm_errors")),
            "integrity_error_cases": sum(1 for r in rows if r.get("integrity_errors")),
            "latency_all_ms": {"count": len(all_lat), "p50": _pct(all_lat, 0.50), "p95": _pct(all_lat, 0.95)},
            "latency_local_only_ms": {"count": len(local_lat), "p50": _pct(local_lat, 0.50), "p95": _pct(local_lat, 0.95)},
            "latency_groq_assisted_ms": {
                "count": len(groq_lat),
                "p50": _pct(groq_lat, 0.50),
                "p95": _pct(groq_lat, 0.95),
                "individual_ms": [round(x, 2) for x in groq_lat] if len(groq_lat) < 20 else None,
            },
        },
    }
    (out_dir / "scorecard.json").write_text(json.dumps(scorecard, indent=2) + "\n", encoding="utf-8")
    print(
        f"\n[SEC150 SCORED] V2={scorecard['benchmark']['combined_150']['grounded_v2_passed']}/150 "
        f"| Dev+Val={scorecard['benchmark']['dev_plus_val_105']['grounded_v2_passed']}/105 "
        f"| FormerHoldout={scorecard['benchmark']['former_holdout_45']['grounded_v2_passed']}/45 "
        f"| M6={scorecard['benchmark']['combined_150']['m6_strict_passed']}/150 "
        f"| VERIFIED={scorecard['benchmark']['combined_150']['internal_verified']}/150 "
        f"| GroqCalls={scorecard['benchmark']['combined_150']['groq_called_cases']}"
    )


if __name__ == "__main__":
    main()
