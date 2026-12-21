"""Fresh full VN80 evaluation runner on any clean pinned Git HEAD via /api/research + frozen Groq fallback R1..R4."""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import shutil
import sqlite3
import subprocess
import sys
import time
from collections import Counter
from datetime import UTC, datetime
from decimal import Decimal
from http.client import HTTPConnection
from pathlib import Path
from threading import Thread
from typing import Any

os.environ["HF_HUB_OFFLINE"] = "1"
os.environ["TRANSFORMERS_OFFLINE"] = "1"

REPO = Path(__file__).resolve().parents[1]
if str(REPO) not in sys.path:
    sys.path.insert(0, str(REPO))

from scripts.run_local_research import LocalResearchServer
from scripts.run_vn_sec_parity_metrics import QUARTERLY_REAL_CASES
from src.agent.specialist_graph import SpecialistResearchGraph
from src.runtime.live_sec import LiveSecService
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
    RetrievalAdjudication,
    ScoredCase,
    score_primary_metrics,
)
from src.evaluation.qualification_budget import ModelBudget, SharedProviderBudget, groq_transport
from src.evaluation.qualification_receipts import sha256_bytes, write_rows
from src.evaluation.visible_vn import visible_vn_answer_matches
from src.ingestion.vn_pdf_store import DEFAULT_VN_CACHE_ROOT, VnPilotCache
from src.runtime.vietnam_provider import VietnamVasProvider

ROUTING_RULES_PATH = REPO / ".local/milestones/fisco-market-readiness/vn80/official-groq-fallback/routing-rules.json"
SPLIT_MANIFEST_PATH = REPO / "docs/VN_EVAL_SPLIT_MANIFEST.json"


def _load_env_key() -> None:
    env_file = REPO / ".env"
    if env_file.is_file() and not os.environ.get("GROQ_API_KEY"):
        for ln in env_file.read_text(encoding="utf-8").splitlines():
            ln = ln.strip()
            if not ln or ln.startswith("#") or "=" not in ln:
                continue
            k, v = ln.split("=", 1)
            os.environ.setdefault(k.strip(), v.strip().strip('"').strip("'"))


def _pct(vals: list[float], p: float) -> float | None:
    if len(vals) < 2:
        return None
    s = sorted(vals)
    idx = (len(s) - 1) * p
    lo = int(idx)
    hi = min(lo + 1, len(s) - 1)
    frac = idx - lo
    return round(s[lo] * (1 - frac) + s[hi] * frac, 2)


def _check_triggers(question: str, resp: dict[str, Any], http_status: int | None, transport_error: str | None) -> list[str]:
    triggers: list[str] = []
    status = str(resp.get("status") or "")
    ans = str(resp.get("answer") or "").strip()
    if http_status != 200 or transport_error is not None or status == "ERROR" or not ans:
        triggers.append("R1_runtime_or_transport_error")
        return triggers
    # Fail-closed exclusions: NEVER call Groq on ABSTAIN/UNSUPPORTED or honest PARTIAL variance
    if status in {"ABSTAIN", "UNSUPPORTED", "PARTIAL"}:
        return []
    ver = resp.get("verification") or {}
    reasons = [str(r) for r in (ver.get("reason_codes") or [])]
    if any(any(tok in r.lower() for tok in ("error", "mismatch", "fail", "invalid", "unverified")) for r in reasons):
        triggers.append(f"R2_verification_or_calculation_failure_code:{','.join(reasons)}")
    cells = resp.get("cells") or []
    # R3: peer operand order mismatch (e.g. "VCB ... TCB" where cells[0] is TCB and cells[1] is VCB)
    if len(cells) == 2:
        t0 = str(cells[0].get("ticker") or cells[0].get("issuer") or "").upper()
        t1 = str(cells[1].get("ticker") or cells[1].get("issuer") or "").upper()
        if t0 and t1 and t0 != t1:
            q_up = question.upper()
            p0 = q_up.find(t0)
            p1 = q_up.find(t1)
            if p0 >= 0 and p1 >= 0 and p1 < p0:
                triggers.append(f"R3_peer_operand_order_mismatch:{t1}_before_{t0}")
    # R4: verified render consistency failure
    if status == "VERIFIED" and cells:
        lines = [ln.strip() for ln in ans.splitlines() if ln.strip()]
        valid_two_line_formula = (
            len(lines) == 2
            and lines[1].startswith(("Công thức", "Shared formula", "Định nghĩa", "Definition"))
        )
        if len(lines) > 2 and len(cells) == 1 and re.search(r"(?:chênh lệch|khác biệt|difference)", ans, re.I):
            triggers.append("R4_verified_render_consistency_failure:multiline_answer_single_delta_cell")
        elif len(cells) == 1 and lines and re.search(r"[.!?]\s+\w", lines[0].replace("**.", "")) and not valid_two_line_formula:
            triggers.append("R4_verified_render_consistency_failure:stray_sentence_break_in_lead")
        elif re.search(r"Kỳ\s+[^\s]+\s*[\r\n]", ans):
            triggers.append("R4_verified_render_consistency_failure:ocr_period_newline_break")
    return triggers


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--cap-usd", type=float, default=0.50)
    args = parser.parse_args()

    head_sha = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=str(REPO), text=True).strip()
    dirty = [ln for ln in subprocess.check_output(["git", "status", "--porcelain"], cwd=str(REPO), text=True).splitlines() if ln.strip()]
    assert not dirty, f"Working tree not clean: {dirty}"

    manifest_split = json.loads(SPLIT_MANIFEST_PATH.read_text(encoding="utf-8"))
    sealed_issuers = {tk.upper() for grp in manifest_split["splits"]["sealed_test_reserved"]["issuers"].values() for tk in grp}

    dev44_raw = json.loads((REPO / "tests/fixtures/vn_real_eval_suite.json").read_text(encoding="utf-8"))
    dev44 = dev44_raw if isinstance(dev44_raw, list) else dev44_raw["cases"]
    val30_raw = json.loads((REPO / "tests/fixtures/vn_validation_30_suite.json").read_text(encoding="utf-8"))
    val30 = val30_raw if isinstance(val30_raw, list) else val30_raw["cases"]
    dev50 = [{**c, "cohort": "Dev50"} for c in dev44] + [{**c, "cohort": "Dev50"} for c in QUARTERLY_REAL_CASES]
    val30_labeled = [{**c, "cohort": "Validation30"} for c in val30]
    roster = dev50 + val30_labeled
    assert len(dev50) == 50 and len(val30_labeled) == 30 and len(roster) == 80
    for c in roster:
        for tk in str(c.get("issuer") or "").split(","):
            assert tk.strip().upper() not in sealed_issuers, f"Sealed issuer leaked: {tk}"

    out_dir: Path = args.out
    out_dir.mkdir(parents=True, exist_ok=True)
    vn_copy = out_dir / "vn-pilot-copy"
    if not vn_copy.exists():
        shutil.copytree(DEFAULT_VN_CACHE_ROOT, vn_copy)

    routing_rules = json.loads(ROUTING_RULES_PATH.read_text(encoding="utf-8"))
    (out_dir / "routing-rules.json").write_text(json.dumps(routing_rules, indent=2) + "\n", encoding="utf-8")

    sanitized = [
        {
            "case_id": c["id"],
            "cohort": c["cohort"],
            "question": c["question"],
            "source_mode": "vn_filings",
            "language": "vi",
            "knowledge_as_of": c["cutoff"],
        }
        for c in roster
    ]
    roster_bytes = "".join(json.dumps(r, ensure_ascii=False) + "\n" for r in sanitized).encode("utf-8")
    (out_dir / "runtime-inputs.jsonl").write_bytes(roster_bytes)
    roster_sha = sha256_bytes(roster_bytes)

    _load_env_key()
    budget_db = out_dir / "vn80-provider.sqlite"
    budget = SharedProviderBudget(
        budget_db,
        mode="hosted",
        cap_usd=Decimal(str(args.cap_usd)),
        profiles={"generator": ModelBudget("openai/gpt-oss-120b", Decimal("0.33"), Decimal("0.71"), max_output_tokens=3072, max_input_tokens=65536)},
        transport=groq_transport,
        rate_limit_backoff_seconds=1.5,
    )

    pred_path = out_dir / "predictions.jsonl"
    sha_path = out_dir / "predictions.sha256"
    if pred_path.is_file() and sha_path.is_file():
        preds = [json.loads(ln) for ln in pred_path.read_text(encoding="utf-8").splitlines() if ln.strip()]
        pred_sha = sha_path.read_text(encoding="utf-8").strip().split()[0]
        assert sha256_bytes(pred_path.read_bytes()) == pred_sha and len(preds) == 80
    else:
        cache = VnPilotCache(vn_copy)
        vn_prov = VietnamVasProvider(
            cache=cache,
            auto_fetch_top50=False,
            auto_fetch_hose=False,
            use_narrative_reranker=False,
            companion_manifest_path=None,
            intent_fallback_llm=None,
        )
        live_svc = LiveSecService(vn_provider=vn_prov)
        with LocalResearchServer(0, SpecialistResearchGraph(), vn_provider=vn_prov, live_sec_service=live_svc) as server:
            port = server.server_port
            t = Thread(target=server.serve_forever, daemon=True)
            t.start()

            preds = []
            try:
                for idx, item in enumerate(sanitized, 1):
                    cid = item["case_id"]
                    ckpt = out_dir / "completed" / f"{cid}.jsonl"
                    ckpt_fp = sha256_bytes(json.dumps([head_sha, roster_sha, cid, item["knowledge_as_of"]], sort_keys=True).encode("utf-8"))
                    if ckpt.is_file():
                        rec = json.loads(ckpt.read_text(encoding="utf-8"))
                        if rec.get("checkpoint_fingerprint") != ckpt_fp:
                            raise ValueError(f"Checkpoint mismatch for {cid}")
                        preds.append(rec)
                        continue

                    req_body = json.dumps({
                        "question": item["question"],
                        "source_mode": "vn_filings",
                        "language": "vi",
                        "knowledge_as_of": item["knowledge_as_of"],
                    }).encode("utf-8")
                    t0 = time.perf_counter()
                    http_status: int | None = None
                    transport_err: str | None = None
                    final_res: dict[str, Any] = {}
                    try:
                        conn = HTTPConnection("127.0.0.1", port, timeout=120)
                        conn.request("POST", "/api/research", body=req_body, headers={"Content-Type": "application/json", "Origin": server.url})
                        r = conn.getresponse()
                        http_status = r.status
                        raw_nd = r.read().decode("utf-8", errors="replace")
                        conn.close()
                        for ln in raw_nd.splitlines():
                            if ln.strip():
                                ev = json.loads(ln)
                                if ev.get("type") == "result":
                                    final_res = ev.get("result") or {}
                    except Exception as exc:
                        transport_err = f"{type(exc).__name__}: {exc}"

                    triggers = _check_triggers(item["question"], final_res, http_status, transport_err)
                    groq_called = False
                    groq_adopted = False
                    groq_diag: dict[str, Any] = {}
                    model_inputs: list[dict[str, Any]] = []
                    llm_errors: list[str] = []
                    in_tok = out_tok = 0
                    cost_usd = 0.0

                    if triggers:
                        call = budget.callable("generator", f"vn80-fresh-{head_sha[:8]}/{cid}", reasoning_effort="medium")
                        sys_p = (
                            "You are a strict Vietnamese financial filing repair assistant. "
                            "Using ONLY the provided verified cells and filing sources, repair the wording/arithmetic of the answer "
                            "without inventing any numbers or sources. Return JSON: {\"repaired_answer\": \"...\", \"adopted\": true|false}."
                        )
                        usr_p = json.dumps({
                            "question": item["question"],
                            "current_answer": final_res.get("answer"),
                            "status": final_res.get("status"),
                            "cells": final_res.get("cells"),
                            "sources": final_res.get("sources"),
                            "triggers": triggers,
                        }, ensure_ascii=False)
                        model_inputs.append({"call_index": 1, "model_id": call.model_id, "system_prompt": sys_p, "user_prompt": usr_p})
                        groq_called = True
                        before_micros = int(budget.report().get("charged_micros") or 0)
                        try:
                            raw_llm = call(sys_p, usr_p)
                            after_micros = int(budget.report().get("charged_micros") or 0)
                            usage = call.last_usage or {}
                            in_tok = int(usage.get("prompt_tokens") or 0)
                            out_tok = int(usage.get("completion_tokens") or 0)
                            delta_usd = max(0, after_micros - before_micros) / 1_000_000.0
                            cost_usd = delta_usd if delta_usd > 0 else float(usage.get("cost_usd") or 0.0)
                            m_j = re.search(r"\{.*\}", raw_llm or "", re.S)
                            if m_j:
                                parsed = json.loads(m_j.group(0))
                                rep_ans = str(parsed.get("repaired_answer") or "").strip()
                                if parsed.get("adopted") and rep_ans:
                                    final_res["answer"] = rep_ans
                                    groq_adopted = True
                                groq_diag = {"parsed": parsed, "usage": usage}
                        except Exception as exc:
                            llm_errors.append(f"{type(exc).__name__}: {exc}")

                    elapsed_ms = round((time.perf_counter() - t0) * 1000, 2)
                    rec = {
                        "case_id": cid,
                        "cohort": item["cohort"],
                        "question": item["question"],
                        "knowledge_as_of": item["knowledge_as_of"],
                        "http_status": http_status,
                        "transport_error": transport_err,
                        "executed": bool(http_status == 200 and not transport_err and final_res),
                        "status": final_res.get("status"),
                        "answer": final_res.get("answer"),
                        "cells": final_res.get("cells") or [],
                        "sources": final_res.get("sources") or [],
                        "result": final_res,
                        "groq_triggers": triggers,
                        "groq_called": groq_called,
                        "groq_adopted": groq_adopted,
                        "groq_diag": groq_diag,
                        "model_input_contexts": model_inputs,
                        "llm_errors": llm_errors,
                        "input_tokens": in_tok,
                        "output_tokens": out_tok,
                        "llm_cost_usd": round(cost_usd, 6),
                        "elapsed_ms": elapsed_ms,
                        "checkpoint_fingerprint": ckpt_fp,
                    }
                    ckpt.parent.mkdir(parents=True, exist_ok=True)
                    write_rows(ckpt, (rec,))
                    preds.append(rec)
                    if idx % 20 == 0 or idx == len(sanitized):
                        print(f"[VN80] {idx:02d}/80 | last={cid} status={rec['status']} groq={groq_called} ({elapsed_ms}ms)", flush=True)
            finally:
                server.shutdown()

        payload = "".join(json.dumps(r, ensure_ascii=False) + "\n" for r in preds).encode("utf-8")
        pred_path.write_bytes(payload)
        pred_sha = sha256_bytes(payload)
        sha_path.write_text(f"{pred_sha}  predictions.jsonl\n", encoding="utf-8")

    # Isolated post-freeze scoring
    cache_ro = VnPilotCache(vn_copy)
    case_by_id = {c["id"]: c for c in roster}
    judgments: list[dict[str, Any]] = []
    scored_cases: list[ScoredCase] = []
    reopen_total = reopen_ok = 0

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
        vis_reason = "visible_match" if vis_ok else "visible_mismatch"
        overall_ok = bool(adj.passed and (vis_ok if not is_var else True))

        # Source PDF reopening
        srcs = pred.get("sources") or []
        src_reopen_flags = []
        for s in srcs:
            ok_s, _ = verify_vn_source_reopen(s, cache=cache_ro, verify_pdf_io=True) if hasattr(s, "get") else (False, "not_dict")
            reopen_total += 1
            if ok_s:
                reopen_ok += 1
            src_reopen_flags.append(ok_s)

        judgments.append({
            "case_id": cid,
            "cohort": pred["cohort"],
            "question_type": exp.get("question_type"),
            "expected_status": exp.get("expected_status"),
            "got_status": pred.get("status"),
            "adjudicator_passed": adj.passed,
            "adjudicator_reason": getattr(adj, "reason", None),
            "visible_answer_ok": vis_ok,
            "visible_reason": vis_reason,
            "passed": overall_ok,
            "numeric_exact": getattr(adj, "numeric_exact", None),
            "period_ok": getattr(adj, "period_ok", None),
            "unit_ok": getattr(adj, "unit_ok", None),
            "scope_ok": getattr(adj, "scope_ok", None),
            "cutoff_ok": getattr(adj, "cutoff_ok", None),
            "sources_checked": len(srcs),
            "sources_reopened": sum(1 for x in src_reopen_flags if x),
            "groq_called": pred["groq_called"],
            "groq_adopted": pred["groq_adopted"],
            "elapsed_ms": pred["elapsed_ms"],
        })
        is_answerable = exp.get("expected_status") in {"VERIFIED", "PARTIAL"}
        is_released = pred.get("status") in {"VERIFIED", "PARTIAL"}
        is_num_app = is_answerable and exp.get("question_type") in {"numeric", "ratio", "comparison", "variance_explain"}
        num_checks = None
        if is_num_app and is_released:
            num_checks = NumericChecks(
                values=bool(getattr(adj, "numeric_exact", overall_ok)),
                company=True,
                metric=bool(getattr(adj, "metric_ok", overall_ok)),
                period=bool(getattr(adj, "period_ok", overall_ok)),
                currency=bool(getattr(adj, "unit_ok", overall_ok)),
                scale=bool(getattr(adj, "unit_ok", overall_ok)),
                reporting_basis=bool(getattr(adj, "scope_ok", overall_ok)),
                calculation=bool(overall_ok) if exp.get("question_type") in {"ratio", "comparison", "variance_explain"} else None,
            )
        claims_tuple = None
        if is_released and srcs:
            cit_items = tuple(
                CitationAdjudication(citation_id=f"src_{i}_{s.get('source_id') or s.get('document_id') or i}", supports_claim=bool(ok_f))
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

    (out_dir / "judgments.jsonl").write_text("".join(json.dumps(j, ensure_ascii=False) + "\n" for j in judgments), encoding="utf-8")
    all_lat = [float(p["elapsed_ms"]) for p in preds]
    local_lat = [float(p["elapsed_ms"]) for p in preds if not p["groq_called"]]
    groq_lat = [float(p["elapsed_ms"]) for p in preds if p["groq_called"]]

    def _sub_stats(cohort_name: str | None) -> dict[str, Any]:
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

    prim = score_primary_metrics(scored_cases)
    scorecard = {
        "schema_version": "fisco-vn80-fresh-scorecard-v1",
        "generated_at": datetime.now(UTC).isoformat(),
        "candidate_sha": head_sha,
        "predictions_sha256": pred_sha,
        "adjudicator_version": ADJUDICATOR_VERSION,
        "benchmark": {
            "combined_80": _sub_stats(None),
            "dev50": _sub_stats("Dev50"),
            "validation30": _sub_stats("Validation30"),
        },
        "shared_primary_metrics": prim,
        "evidence_and_retrieval": {
            "pdf_span_reopening": {"reopened": reopen_ok, "checked": reopen_total, "rate": round(reopen_ok / reopen_total, 6) if reopen_total else None},
            "any_gold@k": "UNMEASURED (ranked_retrieval_contexts_not_exposed_by_vn_chat_route)",
            "all_gold@k": "UNMEASURED (ranked_retrieval_contexts_not_exposed_by_vn_chat_route)",
        },
        "operations": {
            "execution_coverage": {"numerator": sum(1 for p in preds if p["executed"]), "denominator": 80},
            "transport_or_llm_errors": sum(1 for p in preds if p.get("transport_error") or p.get("llm_errors")),
            "groq_called_cases": sum(1 for p in preds if p["groq_called"]),
            "groq_adopted_cases": sum(1 for p in preds if p["groq_adopted"]),
            "input_tokens_total": sum(int(p.get("input_tokens") or 0) for p in preds),
            "output_tokens_total": sum(int(p.get("output_tokens") or 0) for p in preds),
            "llm_cost_usd_total": round(sum(float(p.get("llm_cost_usd") or 0.0) for p in preds), 6),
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
    (out_dir / "scorecard.json").write_text(json.dumps(scorecard, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    print(
        f"\n[VN80 SCORED] Combined={scorecard['benchmark']['combined_80']['passed']}/80 "
        f"| Dev50={scorecard['benchmark']['dev50']['passed']}/50 "
        f"| Val30={scorecard['benchmark']['validation30']['passed']}/30 "
        f"| GroqCalls={scorecard['operations']['groq_called_cases']} Cost=${scorecard['operations']['llm_cost_usd_total']}"
    )


if __name__ == "__main__":
    main()
