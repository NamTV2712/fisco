"""V2-only FinanceBench market evaluation harness for Exposed105, one-time Holdout45, and failure diagnostics.

Implements WP9, WP10, and WP11 of the FiSco Final Accuracy Improvement and Market Readiness Plan:
- Preserves prediction freezing, corpus integrity, shared Groq budget accounting, runtime isolation,
  and expanded answer integrity checks without weakening `scripts/qualify_product.py`'s blind-review rules.
- Enforces the campaign-wide write-once Holdout45 opening state machine
  (SEALED -> AUTHORIZED -> OPENED -> PREDICTING -> PREDICTIONS_FROZEN -> SCORED -> DIAGNOSTICS_ONLY).
- Never modifies frozen Grounded V2 or M6 graders, never injects reference metadata into inference,
  and never merges post-score diagnostic recoveries into immutable first-run scores.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import shutil
import subprocess
import sys
import time
from collections import Counter
from dataclasses import asdict
from dataclasses import dataclass
from datetime import UTC, datetime
from decimal import Decimal
from pathlib import Path
from typing import Any

REPO = Path(__file__).resolve().parents[1]
if str(REPO) not in sys.path:
    sys.path.insert(0, str(REPO))

from configs.financebench import (
    FINANCEBENCH_EXPECTED_CASES,
    FINANCEBENCH_LICENSE,
    P1_EMBEDDING_REVISION,
    P1_INDEX_ID,
    P1_PAGE_CACHE,
    P1_RUN,
    SPLIT_SEED,
    SPLIT_TARGETS,
)
from scripts import financebench_dev_pack as pack
from scripts.financebench_105 import DEV, OPENED as VAL45_OPENED, VAL, VALIDATION, labels_for as exposed_labels_for, roster as exposed_roster
from scripts.qualify_product import _dev_graph, _offline_environment
from scripts.score_dev60_v2 import ComplexityRouter, FrozenPdfPages, GRADER_V2_VERSION, judge_grounded_v2, linked_locations
from scripts.verify_financial_readiness import integrity_errors
from src.evaluation.filing_adjudication import FROZEN_V2_GRADER_SHA256, verify_frozen_scorers
from src.evaluation.qualification_budget import ModelBudget, SharedProviderBudget, groq_transport
from src.evaluation.qualification_receipts import QualificationQuestion, sha256_bytes, write_rows
from src.local_research import public_result
from src.runtime.application import answer_question
from src.runtime.evidence_gated_llm_reader import _SYSTEM_PROMPT
from src.runtime.groq_structured_prompts import REFINEMENT_PROMPT_VERSION, refinement_prompt_sha256
from src.verification.citation_resolver import CitationResolver

CAMPAIGN_ROOT = REPO / ".local/milestones/fisco-market-readiness"
HOLDOUT_STATE_PATH = CAMPAIGN_ROOT / "financebench/holdout45/state.json"
DEFAULT_BUDGET_DB = REPO / ".local/milestones/financebench-quality-v2/shared-provider.sqlite"
DEFAULT_QV_CACHE = REPO / ".local/milestones/financebench-quality-v2/diagnostics/frozen-3f7027e/dev-query-vectors.sqlite"


def _load_env_key() -> None:
    env_file = REPO / ".env"
    if env_file.is_file() and not os.environ.get("GROQ_API_KEY"):
        for ln in env_file.read_text(encoding="utf-8").splitlines():
            ln = ln.strip()
            if not ln or ln.startswith("#") or "=" not in ln:
                continue
            k, v = ln.split("=", 1)
            os.environ.setdefault(k.strip(), v.strip().strip('"').strip("'"))


@dataclass(frozen=True)
class HoldoutQuestion:
    """Strictly sanitized runtime question for Holdout45 (no labels/gold pages/pinned docs)."""

    id: str
    suite: str
    question: str
    issuer: str
    document: str | None = None

    @property
    def pinned_document(self) -> str | None:
        return self.document

    def model_dump(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "suite": self.suite,
            "question": self.question,
            "issuer": self.issuer,
            "document": self.document,
        }


def _git(*args: str) -> str:
    return subprocess.check_output(["git", *args], cwd=REPO, text=True).strip()


def _sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def _approved_profiles() -> dict[str, ModelBudget]:
    return {
        "generator": ModelBudget("openai/gpt-oss-120b", Decimal("0.33"), Decimal("0.71"), max_output_tokens=3072, max_input_tokens=65536),
        "shadow_judge": ModelBudget("openai/gpt-oss-20b", Decimal("0.10"), Decimal("0.35"), max_output_tokens=1024, max_input_tokens=65536),
        "ragas_official": ModelBudget("openai/gpt-oss-20b", Decimal("0.10"), Decimal("0.35"), max_output_tokens=1024, max_input_tokens=65536),
        "ragas_financial": ModelBudget("openai/gpt-oss-20b", Decimal("0.10"), Decimal("0.35"), max_output_tokens=1024, max_input_tokens=65536),
    }


def _open_budget(budget_db: Path, *, policy: str, cap_usd: Decimal) -> SharedProviderBudget:
    if policy == "offline-deterministic":
        return SharedProviderBudget(
            budget_db,
            mode="offline",
            cap_usd=Decimal("0"),
            profiles=_approved_profiles(),
            transport=None,
        )
    _load_env_key()
    return SharedProviderBudget(
        budget_db,
        mode="hosted",
        cap_usd=cap_usd,
        profiles=_approved_profiles(),
        transport=groq_transport,
        rate_limit_backoff_seconds=1.5,
    )


def _write_frozen_jsonl(path: Path, rows: list[dict[str, Any]]) -> str:
    payload = "".join(json.dumps(r, ensure_ascii=False) + "\n" for r in rows).encode("utf-8")
    path.write_bytes(payload)
    digest = sha256_bytes(payload)
    path.with_suffix(".sha256").write_text(f"{digest}  {path.name}\n", encoding="utf-8")
    return digest


def _annotate_reopening(row: dict[str, Any], execution: Any, pages: FrozenPdfPages) -> None:
    sources = {s["id"]: s for s in row["sources"]}
    ledger_records = {rec.evidence_id: rec for rec in execution.ledger_snapshot.evidence_records}
    linked = {
        sid
        for claim in (row.get("verification") or {}).get("claims", ())
        if claim["status"] == "SUPPORTED"
        for sid in claim.get("source_ids", ())
    }
    linked.update(
        term["source_id"]
        for calc in row.get("calculations", ())
        for term in calc.get("inputs", ())
        if term.get("source_id")
    )
    span_failures: list[dict[str, Any]] = []
    span_checked = span_reopened = span_norm_valid = 0
    for eid in sorted(linked):
        src = sources.get(eid)
        if not src:
            continue
        span_checked += 1
        rec = ledger_records.get(eid)
        pl = dict(src)
        if rec is not None:
            pl.setdefault("page_text_span", rec.page_text_span)
            pl.setdefault("raw_text_span", rec.raw_text_span)
            pl.setdefault("raw_value", rec.raw_value)
            pl.setdefault("pdf_extraction", rec.pdf_extraction)
            pl.setdefault("pdf_sha256", rec.pdf_sha256)
            pl.setdefault("table_cell_id", rec.table_cell_id)
            pl.setdefault("calculation_id", rec.calculation_id)
        res = CitationResolver.resolve(pl, pages)
        src["span_reopened"] = res.reopened
        src["resolved_raw_span"] = res.resolved_span
        src["resolved_normalized_span"] = res.resolved_normalized_span
        src["normalized_span_valid"] = res.normalized_span_valid
        src["resolved_pdf_sha256"] = res.pdf_sha256
        src["span_match_method"] = res.match_method
        if res.reopened:
            span_reopened += 1
        if res.normalized_span_valid is True:
            span_norm_valid += 1
        if not res.reopened or res.normalized_span_valid is False:
            span_failures.append(
                {
                    "source_id": eid,
                    "document": src.get("document"),
                    "page": src.get("page"),
                    "match_method": res.match_method,
                    "normalized_span_valid": res.normalized_span_valid,
                }
            )
    row["citation_coordinate_integrity"] = {
        "checked": span_checked,
        "reopened": span_reopened,
        "normalized_valid": span_norm_valid,
        "failures": span_failures,
    }


def _execute_roster(
    *,
    items: tuple[QualificationQuestion, ...],
    suite_packs: dict[str, Path],
    out: Path,
    candidate_sha: str,
    policy: str,
    budget: SharedProviderBudget,
    task_namespace: str,
    questions_sha: str,
) -> tuple[list[dict[str, Any]], str]:
    """Run all items sequentially with checkpoint resume and freeze predictions.jsonl + .sha256."""
    if DEFAULT_QV_CACHE.is_file() and not (out / "dev-query-vectors.sqlite").is_file():
        shutil.copyfile(DEFAULT_QV_CACHE, out / "dev-query-vectors.sqlite")

    pred_path = out / "predictions.jsonl"
    sha_path = out / "predictions.sha256"
    if pred_path.is_file() and sha_path.is_file():
        existing_rows = [json.loads(ln) for ln in pred_path.read_text(encoding="utf-8").splitlines() if ln.strip()]
        existing_sha = sha_path.read_text(encoding="utf-8").strip().split()[0]
        actual_sha = sha256_bytes(pred_path.read_bytes())
        if actual_sha != existing_sha or len(existing_rows) != len(items):
            raise ValueError(f"Frozen predictions verification failed in {out}")
        return existing_rows, existing_sha

    prompt_fp = sha256_bytes((_SYSTEM_PROMPT + "|" + refinement_prompt_sha256()).encode("utf-8"))
    graphs: dict[str, Any] = {}
    pages_map: dict[str, FrozenPdfPages] = {}
    rows: list[dict[str, Any]] = []

    for idx, item in enumerate(items, 1):
        ckpt_fp = sha256_bytes(
            json.dumps(
                [candidate_sha, policy, questions_sha, item.suite, item.id, item.question, item.issuer, prompt_fp],
                sort_keys=True,
            ).encode("utf-8")
        )
        ckpt = out / "completed" / item.suite / f"{item.id}.jsonl"
        if ckpt.is_file():
            row = json.loads(ckpt.read_text(encoding="utf-8"))
            if row.get("checkpoint_fingerprint") != ckpt_fp:
                raise ValueError(f"Stale checkpoint fingerprint for {item.id}")
            rows.append(row)
            continue

        if item.suite not in graphs:
            issuers = {q.issuer for q in items if q.suite == item.suite}
            g, pages = _dev_graph(out, issuers, pack=suite_packs[item.suite])
            graphs[item.suite] = g
            pages_map[item.suite] = pages

        g = graphs[item.suite]
        pages = pages_map[item.suite]
        g.enable_offline_recovery = True
        use_groq = policy == "financial-refinement-medium"
        g.enable_llm_fallback = use_groq
        g.enable_financial_refinement = use_groq
        g.force_financial_refinement = False

        call = None
        call_stats = {"calls": 0, "prompt_tokens": 0, "completion_tokens": 0}
        if use_groq:
            call = budget.callable(
                "generator",
                f"{task_namespace}/{item.suite}/{item.id}",
                reasoning_effort="medium",
            )

            def _propose(system: str, user: str) -> str:
                resp = call(system, user)
                usage = call.last_usage or {}
                call_stats["calls"] += 1
                call_stats["prompt_tokens"] += int(usage.get("prompt_tokens") or 0)
                call_stats["completion_tokens"] += int(usage.get("completion_tokens") or 0)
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
            item.question,
            pinned_document=item.pinned_document,
            issuer_context=item.issuer,
            request_id=f"mkt-{item.suite}-{item.id}",
        )
        elapsed_ms = round((time.perf_counter() - t0) * 1000, 2)
        row = public_result(execution)
        _annotate_reopening(row, execution, pages)
        unavail = list(call.unavailable) if call is not None else []
        missing_inf = bool(unavail) and row["status"] != "VERIFIED"
        row.update(
            id=item.id,
            suite=item.suite,
            question=item.question,
            issuer=item.issuer,
            execution_class="market_evaluation",
            provider_policy=policy,
            recovery_passes=execution.recovery_passes,
            measurement="UNMEASURED" if missing_inf else "EXECUTED",
            inference_unavailable=unavail,
            llm_calls=call_stats["calls"],
            input_tokens=call_stats["prompt_tokens"],
            output_tokens=call_stats["completion_tokens"],
            checkpoint_fingerprint=ckpt_fp,
            elapsed_ms=elapsed_ms,
        )
        row["integrity_errors"] = integrity_errors(row)
        ckpt.parent.mkdir(parents=True, exist_ok=True)
        write_rows(ckpt, (row,))
        rows.append(row)
        if idx % 15 == 0 or idx == len(items):
            print(f"  [{task_namespace}] {idx}/{len(items)} done | last={item.id} status={row['status']} llm={row['llm_calls']} ({elapsed_ms}ms)", flush=True)

    pred_sha = _write_frozen_jsonl(pred_path, rows)
    return rows, pred_sha


def _score_frozen_predictions(
    *,
    rows: list[dict[str, Any]],
    pred_sha: str,
    labels: dict[str, dict[str, Any]],
    suite_packs: dict[str, Path],
) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    """Score frozen predictions with unchanged Grounded V2 and Frozen M6 (optional LLM judge disabled)."""
    extractor = ComplexityRouter().extractor
    pages_by_suite: dict[str, FrozenPdfPages] = {}
    sources_by_suite: dict[str, dict[str, Any]] = {}
    for suite, root in suite_packs.items():
        issuers = {r["issuer"] for r in rows if r["suite"] == suite}
        pages_by_suite[suite] = FrozenPdfPages.from_run(root / "pages.jsonl", root)
        chunks, _ = pack.development_vectors(issuers, run=root)
        sources_by_suite[suite] = {c["chunk_id"]: c for c in chunks}

    judgments: list[dict[str, Any]] = []
    for row in rows:
        suite = row["suite"]
        lbl = labels[row["id"]]
        claims = (row.get("verification") or {}).get("claims", [])
        case = {**row, "claims": claims, "verification": {"claims": claims}}
        scale = extractor.extract(row["question"]).requested_scale
        v2 = judge_grounded_v2(
            lbl,
            case,
            requested_scale=scale,
            reopenable_locations=linked_locations(case, pages_by_suite[suite]),
        )
        m6 = (
            pack.judge_dev_answer(lbl, row, requested_scale=scale, source_chunks=sources_by_suite[suite])
            if row["measurement"] == "EXECUTED"
            else "UNMEASURED"
        )
        judgments.append(
            {
                "id": row["id"],
                "suite": suite,
                "issuer": row["issuer"],
                "prediction_sha256": pred_sha,
                "measurement": row["measurement"],
                "status": row["status"],
                "llm_calls": row.get("llm_calls", 0),
                "integrity_errors": row.get("integrity_errors", []),
                "strict": m6,
                **v2,
            }
        )

    def _cohort_stats(sub: list[dict[str, Any]]) -> dict[str, Any]:
        return {
            "total": len(sub),
            "executed": sum(1 for j in sub if j["measurement"] == "EXECUTED"),
            "grounded_v2_passed": sum(1 for j in sub if j["passed"]),
            "grounded_v2_rate": round(sum(1 for j in sub if j["passed"]) / len(sub), 6) if sub else 0.0,
            "m6_strict_passed": sum(
                1
                for j in sub
                if j["strict"] in {"grounded_correct", "exact_match", "rounding_equivalent", "grounded_exact", "grounded_rounding_or_format_equivalent"}
            ),
            "internal_verified": sum(1 for j in sub if j["status"] == "VERIFIED"),
            "deterministic_count": sum(1 for j in sub if j.get("llm_calls", 0) == 0),
            "groq_assisted_count": sum(1 for j in sub if j.get("llm_calls", 0) > 0),
            "integrity_error_cases": sum(1 for j in sub if j.get("integrity_errors")),
            "verdicts": dict(Counter(j["verdict"] for j in sub)),
        }

    cohorts = {s: _cohort_stats([j for j in judgments if j["suite"] == s]) for s in suite_packs}
    combined = _cohort_stats(judgments)
    return judgments, {"cohorts": cohorts, "combined": combined}


def _transitions(current_judgments: list[dict[str, Any]], prev_path: Path) -> dict[str, Any]:
    prev_map = {
        json.loads(ln)["id"]: json.loads(ln)
        for ln in prev_path.read_text(encoding="utf-8").splitlines()
        if ln.strip()
    }
    counts: Counter[str] = Counter()
    gained = []
    regressed = []
    persistent = []
    for cur in current_judgments:
        cid = cur["id"]
        pr = prev_map[cid]
        p_pass = bool(pr.get("passed"))
        c_pass = bool(cur.get("passed"))
        if p_pass and c_pass:
            counts["PASS->PASS"] += 1
        elif not p_pass and c_pass:
            counts["FAIL->PASS"] += 1
            gained.append({"id": cid, "issuer": cur["issuer"], "prev_verdict": pr.get("verdict"), "cur_verdict": cur["verdict"]})
        elif p_pass and not c_pass:
            counts["PASS->FAIL"] += 1
            regressed.append({"id": cid, "issuer": cur["issuer"], "prev_verdict": pr.get("verdict"), "cur_verdict": cur["verdict"], "detail": cur.get("detail")})
        else:
            counts["FAIL->FAIL"] += 1
            persistent.append({"id": cid, "issuer": cur["issuer"], "prev_verdict": pr.get("verdict"), "cur_verdict": cur["verdict"], "detail": cur.get("detail")})
        if pr.get("measurement") == "UNMEASURED" and cur.get("measurement") == "EXECUTED":
            counts["UNMEASURED->EXECUTED"] += 1
        elif pr.get("measurement") == "EXECUTED" and cur.get("measurement") == "UNMEASURED":
            counts["EXECUTED->UNMEASURED"] += 1
    prev_total = sum(1 for v in prev_map.values() if v.get("passed"))
    cur_total = sum(1 for c in current_judgments if c.get("passed"))
    assert cur_total == prev_total + len(gained) - len(regressed), "Transition arithmetic mismatch!"
    return {
        "previous_passed": prev_total,
        "current_passed": cur_total,
        "reconciled": True,
        "counts": dict(counts),
        "gained": gained,
        "regressed": regressed,
        "persistent_nonpasses": persistent,
    }


def _run_exposed(args: argparse.Namespace) -> None:
    verify_frozen_scorers()
    assert pack.grader_fingerprint() == pack.M6_GRADER
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    sha = args.candidate_sha or _git("rev-parse", "HEAD")
    clean = not bool(_git("status", "--porcelain", "--untracked-files=all"))

    items = exposed_roster()
    q_sha = write_rows(out / "questions.jsonl", [q.model_dump() for q in items])
    suite_packs = {DEV: pack.DEV_PACK, VAL: VALIDATION}
    budget = _open_budget(Path(args.budget_db), policy=args.provider_policy, cap_usd=Decimal(str(args.approved_cap_usd)))

    manifest = {
        "schema": "fisco-market-eval-exposed-v1",
        "generated_at_utc": datetime.now(UTC).isoformat(),
        "git_sha": sha,
        "clean_candidate": clean,
        "provider_policy": args.provider_policy,
        "reasoning_effort": "medium",
        "v2_grader_sha256": FROZEN_V2_GRADER_SHA256,
        "m6_grader_sha256": pack.M6_GRADER,
        "grader_version": GRADER_V2_VERSION,
        "refinement_prompt_version": REFINEMENT_PROMPT_VERSION,
        "refinement_prompt_sha256": refinement_prompt_sha256(),
        "questions_sha256": q_sha,
        "approved_cap_usd": str(args.approved_cap_usd),
        "budget_before": budget.report(),
    }
    (out / "candidate-manifest.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")

    rows, pred_sha = _execute_roster(
        items=items,
        suite_packs=suite_packs,
        out=out,
        candidate_sha=sha,
        policy=args.provider_policy,
        budget=budget,
        task_namespace=f"mr-exposed105-{sha[:7]}-{args.provider_policy}",
        questions_sha=q_sha,
    )

    labels = exposed_labels_for(items)
    judgments, score_summary = _score_frozen_predictions(
        rows=rows, pred_sha=pred_sha, labels=labels, suite_packs=suite_packs
    )
    write_rows(out / "judgments.jsonl", judgments)

    # Row-level transitions vs 7ec9693, 40e246c, and 3f7027e
    transitions = {}
    for name, jpath in (
        ("official_7ec9693", REPO / ".local/milestones/financebench-quality-v2/7ec9693e5150449cdac3d388d1fbc9b1ca30a357/live105/judgments.jsonl"),
        ("projected_40e246c", REPO / ".local/milestones/financebench-quality-v2/diagnostics/frozen-40e246c/judgments.jsonl"),
        ("offline_3f7027e", REPO / ".local/milestones/financebench-quality-v2/diagnostics/frozen-3f7027e/judgments.jsonl"),
    ):
        if jpath.is_file():
            transitions[name] = _transitions(judgments, jpath)

    summary = {
        "schema": "fisco-market-eval-exposed-summary-v1",
        "git_sha": sha,
        "clean_candidate": clean,
        "provider_policy": args.provider_policy,
        "prediction_sha256": pred_sha,
        "v2_grader_sha256": FROZEN_V2_GRADER_SHA256,
        "m6_grader_sha256": pack.M6_GRADER,
        "budget_after": budget.report(),
        **score_summary,
        "transitions": transitions,
    }
    (out / "summary.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")
    comb = summary["combined"]
    print(
        f"[EXPOSED105] DONE! Grounded V2={comb['grounded_v2_passed']}/105 "
        f"(Dev60={summary['cohorts'][DEV]['grounded_v2_passed']}/60, "
        f"Val45={summary['cohorts'][VAL]['grounded_v2_passed']}/45) | "
        f"M6={comb['m6_strict_passed']}/105 | Groq-assisted={comb['groq_assisted_count']} | "
        f"Integrity errors={comb['integrity_error_cases']}",
        flush=True,
    )


def _transition_holdout_state(state_path: Path, expected_from: set[str] | None, new_state: str, meta: dict[str, Any]) -> dict[str, Any]:
    state_path.parent.mkdir(parents=True, exist_ok=True)
    cur: dict[str, Any] = {}
    if state_path.is_file():
        cur = json.loads(state_path.read_text(encoding="utf-8"))
        cur_state = cur.get("state")
        if expected_from is not None and cur_state not in expected_from:
            raise RuntimeError(f"Holdout45 state machine violation: cannot transition {cur_state} -> {new_state}")
    else:
        cur = {"state": "SEALED", "history": []}
        if expected_from is not None and "SEALED" not in expected_from:
            raise RuntimeError(f"Holdout45 state machine violation: SEALED -> {new_state}")
    cur["state"] = new_state
    cur["updated_at_utc"] = datetime.now(UTC).isoformat()
    cur.setdefault("history", []).append({"state": new_state, "at_utc": cur["updated_at_utc"], **meta})
    state_path.write_text(json.dumps(cur, ensure_ascii=False, indent=2), encoding="utf-8")
    return cur


def _build_holdout45_corpus(holdout_companies: set[str], corpus_dir: Path) -> dict[str, Any]:
    """Build label-free Holdout45 corpus strictly from frozen P1 artifacts without exposing labels to runtime."""
    corpus_dir.mkdir(parents=True, exist_ok=True)
    pdfs_dir = corpus_dir / "pdfs"
    pdfs_dir.mkdir(parents=True, exist_ok=True)

    p1_run_manifest = json.loads((P1_RUN / "run_manifest.json").read_text(encoding="utf-8"))
    # P1 run_manifest maps doc_name -> sha256 or stores document list
    p1_pdf_hashes: dict[str, str] = {}
    if isinstance(p1_run_manifest.get("pdf_sha256"), dict):
        p1_pdf_hashes.update(p1_run_manifest["pdf_sha256"])
    for d in p1_run_manifest.get("documents", []):
        if isinstance(d, dict) and d.get("doc_name") and d.get("pdf_sha256"):
            p1_pdf_hashes[d["doc_name"]] = d["pdf_sha256"]

    emb_out = corpus_dir / "embedded_chunks.jsonl"
    doc_names: set[str] = set()
    chunk_count = 0
    if not emb_out.is_file():
        with (P1_RUN / "embedded_chunks.jsonl").open("r", encoding="utf-8") as src, emb_out.open("w", encoding="utf-8") as dst:
            for line in src:
                if not line.strip():
                    continue
                obj = json.loads(line)
                if obj.get("company") in holdout_companies:
                    dst.write(line)
                    chunk_count += 1
                    dn = obj.get("doc_name") or obj.get("document_id")
                    if dn:
                        doc_names.add(str(dn))
    else:
        with emb_out.open("r", encoding="utf-8") as src:
            for line in src:
                if not line.strip():
                    continue
                obj = json.loads(line)
                chunk_count += 1
                dn = obj.get("doc_name") or obj.get("document_id")
                if dn:
                    doc_names.add(str(dn))

    pages_out = corpus_dir / "pages.jsonl"
    page_count = 0
    if not pages_out.is_file():
        with P1_PAGE_CACHE.open("r", encoding="utf-8") as src, pages_out.open("w", encoding="utf-8") as dst:
            for line in src:
                if not line.strip():
                    continue
                obj = json.loads(line)
                dn = obj.get("doc_name") or obj.get("document_id")
                if dn in doc_names:
                    dst.write(line)
                    page_count += 1
    else:
        with pages_out.open("r", encoding="utf-8") as src:
            for line in src:
                if line.strip():
                    page_count += 1

    # Copy PDFs and verify exact SHA-256
    pdf_sha_map: dict[str, str] = {}
    missing_pdfs: list[str] = []
    src_pdfs_dir = REPO / "data/financebench/pdfs"
    for dn in sorted(doc_names):
        src_pdf = src_pdfs_dir / f"{dn}.pdf"
        dst_pdf = pdfs_dir / f"{dn}.pdf"
        if not src_pdf.is_file():
            missing_pdfs.append(dn)
            continue
        if not dst_pdf.is_file():
            shutil.copy2(src_pdf, dst_pdf)
        actual_sha = "sha256:" + _sha256_file(dst_pdf)
        if dn in p1_pdf_hashes and p1_pdf_hashes[dn] != actual_sha:
            raise ValueError(f"Holdout45 PDF hash mismatch for {dn}: {actual_sha} != {p1_pdf_hashes[dn]}")
        pdf_sha_map[dn] = actual_sha

    from src.retrieval.canonical_json import canonical_sha256

    em_src = json.loads((P1_RUN / "embedding_manifest.json").read_text(encoding="utf-8"))
    im_src = json.loads((P1_RUN / "index_manifest.json").read_text(encoding="utf-8"))
    em_sub = dict(em_src)
    em_sub["embedded_file_sha256"] = "sha256:" + _sha256_file(emb_out)
    em_sub["chunk_count"] = chunk_count
    em_sub["parent_embedded_file_sha256"] = em_src.get("embedded_file_sha256")
    im_sub = dict(im_src)
    im_sub["embedding_manifest_sha256"] = canonical_sha256(em_sub)
    im_sub["point_count"] = chunk_count
    im_sub["parent_point_count"] = im_src.get("point_count")
    (corpus_dir / "embedding_manifest.json").write_text(json.dumps(em_sub, ensure_ascii=False, indent=2), encoding="utf-8")
    (corpus_dir / "index_manifest.json").write_text(json.dumps(im_sub, ensure_ascii=False, indent=2), encoding="utf-8")

    pages_sha = "sha256:" + _sha256_file(pages_out)
    run_manifest = {
        "pdf_sha256": pdf_sha_map,
        "extracted_page_cache_sha256": pages_sha,
        "subset_chunk_count": chunk_count,
        "subset_page_count": page_count,
        "subset_companies": sorted(holdout_companies),
        "p1_index_id": P1_INDEX_ID,
        "p1_embedding_revision": P1_EMBEDDING_REVISION,
        "missing_pdfs": missing_pdfs,
    }
    (corpus_dir / "run_manifest.json").write_text(json.dumps(run_manifest, ensure_ascii=False, indent=2), encoding="utf-8")
    return run_manifest


def _run_holdout45(args: argparse.Namespace) -> None:
    from src.evaluation.financebench_dataset import build_company_splits, validate_case_records

    verify_frozen_scorers()
    assert pack.grader_fingerprint() == pack.M6_GRADER
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    state_path = HOLDOUT_STATE_PATH
    sha = args.candidate_sha or _git("rev-parse", "HEAD")
    clean = not bool(_git("status", "--porcelain", "--untracked-files=all"))
    if not clean:
        raise RuntimeError("Pre-Holdout gate failed: Git working tree is not clean!")

    # Enforce campaign-wide write-once lock: NEVER overwrite an already-scored Holdout45!
    if state_path.is_file():
        existing_state = json.loads(state_path.read_text(encoding="utf-8")).get("state")
        if existing_state in {"SCORED", "DIAGNOSTICS_ONLY"} or (out / "predictions.sha256").is_file():
            raise RuntimeError(
                f"Holdout45 is already locked in state={existing_state}. "
                "First-exposure predictions are immutable and cannot be re-run; use --stage diagnostics."
            )

    budget = _open_budget(Path(args.budget_db), policy=args.provider_policy, cap_usd=Decimal(str(args.approved_cap_usd)))
    pre_budget = budget.report()
    if int(pre_budget.get("pending_micros", 0)) != 0:
        raise RuntimeError(f"Pre-Holdout gate failed: unresolved pending reservations ({pre_budget['pending_micros']})")

    source = pack.FINANCEBENCH_SOURCE_PATH
    source_hash = "sha256:" + sha256_bytes(source.read_bytes())
    expected_src_hash = json.loads((VAL45_OPENED / "manifest.json").read_bytes())["source_hash"]
    if source_hash != expected_src_hash:
        raise ValueError(f"FinanceBench source hash mismatch: {source_hash} != {expected_src_hash}")

    # Step 1: AUTHORIZED -> OPENED with write-once exposure receipt BEFORE reading test questions!
    receipt_path = out / "exposure-receipt.json"
    cur_state = json.loads(state_path.read_text(encoding="utf-8")).get("state") if state_path.is_file() else "SEALED"
    if cur_state in {"OPENED", "PREDICTING"} and receipt_path.is_file() and not (out / "predictions.sha256").is_file():
        # Cleanly resume before predictions were frozen, preserving the immutable first-opening receipt
        pass
    else:
        _transition_holdout_state(state_path, {"SEALED"}, "AUTHORIZED", {"candidate_sha": sha, "policy": args.provider_policy})
        exposure_receipt = {
            "schema": "fisco-holdout45-exposure-receipt-v1",
            "opened_at_utc": datetime.now(UTC).isoformat(),
            "candidate_sha": sha,
            "approved_scope": "financebench_holdout45_one_time_first_exposure",
            "split_seed": SPLIT_SEED,
            "split_targets": SPLIT_TARGETS,
            "source_hash": source_hash,
            "provider_policy": args.provider_policy,
            "runtime_config_sha256": sha256_bytes(
                json.dumps({"sha": sha, "policy": args.provider_policy, "reasoning_effort": "medium"}, sort_keys=True).encode("utf-8")
            ),
            "prompt_sha256": sha256_bytes((_SYSTEM_PROMPT + "|" + refinement_prompt_sha256()).encode("utf-8")),
            "v2_grader_sha256": FROZEN_V2_GRADER_SHA256,
            "m6_grader_sha256": pack.M6_GRADER,
            "budget_ledger_path": str(Path(args.budget_db).resolve()),
            "available_budget_usd": str(Decimal(str(args.approved_cap_usd)) - Decimal(str(pre_budget["hosted_spend_usd"]))),
            "output_directory": str(out.resolve()),
            "exposure_status": "OPENED_FIRST_EXPOSURE",
            "license_notice": FINANCEBENCH_LICENSE,
        }
        if receipt_path.exists():
            raise RuntimeError("exposure-receipt.json already exists; refusing second opening!")
        receipt_path.write_text(json.dumps(exposure_receipt, ensure_ascii=False, indent=2), encoding="utf-8")
        _transition_holdout_state(state_path, {"AUTHORIZED"}, "OPENED", {"exposure_receipt_sha256": _sha256_file(receipt_path)})

    # Step 2: Reconstruct exact 60/45/45 split and validate disjoint issuers
    raw_records = [json.loads(ln) for ln in source.read_text(encoding="utf-8").splitlines() if ln.strip()]
    validate_case_records(raw_records, expected_count=FINANCEBENCH_EXPECTED_CASES)
    split_by_company = build_company_splits(raw_records)

    exp_items = exposed_roster()
    exp_dev_ids = {q.id for q in exp_items if q.suite == DEV}
    exp_val_ids = {q.id for q in exp_items if q.suite == VAL}
    exp_issuers = {q.issuer for q in exp_items}

    dev_recs = [r for r in raw_records if split_by_company[r["company"]] == "development"]
    val_recs = [r for r in raw_records if split_by_company[r["company"]] == "validation"]
    hold_recs = [r for r in raw_records if split_by_company[r["company"]] == "held_out"]

    assert len(dev_recs) == 60 and len(val_recs) == 45 and len(hold_recs) == 45
    assert {r["financebench_id"] for r in dev_recs} == exp_dev_ids
    assert {r["financebench_id"] for r in val_recs} == exp_val_ids
    hold_companies = {r["company"] for r in hold_recs}
    assert not (hold_companies & exp_issuers), f"Issuer overlap with exposed cohorts: {hold_companies & exp_issuers}"

    # Export strictly sanitized 45 runtime inputs (NO gold answers/evidence/pinned docs!)
    hold_items = tuple(
        HoldoutQuestion(
            id=r["financebench_id"],
            suite="financebench_holdout45",
            question=r["question"],
            issuer=r["company"],
            document=None,
        )
        for r in hold_recs
    )
    q_sha = write_rows(out / "runtime-inputs.jsonl", [q.model_dump() for q in hold_items])

    # Build label-free Holdout45 corpus from P1 artifacts
    corpus_dir = out / "corpus"
    corpus_manifest = _build_holdout45_corpus(hold_companies, corpus_dir)
    (out / "corpus-manifest.json").write_text(json.dumps(corpus_manifest, ensure_ascii=False, indent=2), encoding="utf-8")

    cand_manifest = {
        "schema": "fisco-holdout45-candidate-manifest-v1",
        "git_sha": sha,
        "clean_candidate": clean,
        "provider_policy": args.provider_policy,
        "reasoning_effort": "medium",
        "runtime_inputs_sha256": q_sha,
        "v2_grader_sha256": FROZEN_V2_GRADER_SHA256,
        "m6_grader_sha256": pack.M6_GRADER,
        "holdout_companies": sorted(hold_companies),
        "holdout_count": len(hold_items),
    }
    (out / "candidate-manifest.json").write_text(json.dumps(cand_manifest, ensure_ascii=False, indent=2), encoding="utf-8")

    # Step 3: PREDICTING -> PREDICTIONS_FROZEN
    if cur_state != "PREDICTING":
        _transition_holdout_state(state_path, {"OPENED"}, "PREDICTING", {"candidate_sha": sha})
    suite_packs = {"financebench_holdout45": corpus_dir}
    rows, pred_sha = _execute_roster(
        items=hold_items,
        suite_packs=suite_packs,
        out=out,
        candidate_sha=sha,
        policy=args.provider_policy,
        budget=budget,
        task_namespace=f"mr-holdout45-first-{sha[:7]}",
        questions_sha=q_sha,
    )
    _transition_holdout_state(state_path, {"PREDICTING"}, "PREDICTIONS_FROZEN", {"predictions_sha256": pred_sha})

    # Step 4: SCORED -> DIAGNOSTICS_ONLY (score strictly AFTER freezing predictions!)
    labels = {r["financebench_id"]: r for r in hold_recs}
    judgments, score_summary = _score_frozen_predictions(
        rows=rows, pred_sha=pred_sha, labels=labels, suite_packs=suite_packs
    )
    write_rows(out / "judgments.jsonl", judgments)
    failures = [j for j in judgments if not j["passed"]]
    write_rows(out / "failure-matrix.jsonl", failures)

    post_budget = budget.report()
    budget_summary = {"before": pre_budget, "after": post_budget}
    (out / "budget-summary.json").write_text(json.dumps(budget_summary, ensure_ascii=False, indent=2), encoding="utf-8")

    summary = {
        "schema": "fisco-holdout45-first-exposure-summary-v1",
        "git_sha": sha,
        "provider_policy": args.provider_policy,
        "prediction_sha256": pred_sha,
        "v2_grader_sha256": FROZEN_V2_GRADER_SHA256,
        "m6_grader_sha256": pack.M6_GRADER,
        "budget": budget_summary,
        **score_summary,
    }
    (out / "summary.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")

    comb = summary["combined"]
    report_lines = [
        f"# FinanceBench Holdout45 — Immutable First-Exposure Report (`{sha[:7]}`)",
        "",
        f"- **Candidate SHA**: `{sha}` (clean working tree)",
        f"- **Provider Policy**: `{args.provider_policy}` (`openai/gpt-oss-120b`, `reasoning_effort=medium`, `temperature=0`, `max_output_tokens=3072`)",
        f"- **Frozen Predictions SHA-256**: `{pred_sha}`",
        f"- **Holdout45 Issuers ({len(hold_companies)})**: `{', '.join(sorted(hold_companies))}` (strictly disjoint from Dev60 + Val45)",
        f"- **Executed**: `{comb['executed']}/45`",
        f"- **Grounded V2 (First-Run Immutable)**: `{comb['grounded_v2_passed']}/45` (`{comb['grounded_v2_rate']*100:.2f}%`)",
        f"- **Frozen M6 Strict**: `{comb['m6_strict_passed']}/45`",
        f"- **Internal VERIFIED**: `{comb['internal_verified']}/45`",
        f"- **Deterministic / Groq-Assisted**: `{comb['deterministic_count']}` / `{comb['groq_assisted_count']}`",
        f"- **Integrity Error Cases**: `{comb['integrity_error_cases']}/45`",
        f"- **Groq Cumulative Spend After Holdout45**: `${post_budget['hosted_spend_usd']}` / `$5.00`",
        "",
        "## Non-Passing Cases (Preserved for Separate WP11 Failure-Only Diagnostics)",
        "",
        "| Case ID | Issuer | Status | V2 Verdict | M6 | Detail |",
        "|---|---|---|---|---|---|",
    ]
    for f in failures:
        report_lines.append(
            f"| `{f['id']}` | {f['issuer']} | `{f['status']}` | `{f['verdict']}` | `{f['strict']}` | `{str(f.get('detail') or '')[:90]}` |"
        )
    (out / "FIRST_EXPOSURE_REPORT.md").write_text("\n".join(report_lines) + "\n", encoding="utf-8")

    _transition_holdout_state(state_path, {"PREDICTIONS_FROZEN"}, "SCORED", {"grounded_v2_passed": comb["grounded_v2_passed"]})
    _transition_holdout_state(state_path, {"SCORED"}, "DIAGNOSTICS_ONLY", {"locked": True})
    print(
        f"[HOLDOUT45 FIRST-EXPOSURE] DONE! Grounded V2={comb['grounded_v2_passed']}/45 "
        f"| M6={comb['m6_strict_passed']}/45 | Groq-assisted={comb['groq_assisted_count']} "
        f"| Locked in DIAGNOSTICS_ONLY.",
        flush=True,
    )


def _run_diagnostics(args: argparse.Namespace) -> None:
    """WP11: Separate failure-only Groq medium diagnostics on remaining non-passes (never alters first-run scores!)."""
    from src.decision.financial_question_plan import compile_financial_question_plan
    from src.evaluation.financebench_dataset import build_company_splits
    from src.ledger.evidence_ledger import EvidenceLedger
    from src.research.filing_scope import FilingScope, ScopedFilingRetriever
    from src.runtime.evidence_gated_llm_reader import run_evidence_gated_llm_reader, run_evidence_grounded_refinement
    from types import SimpleNamespace

    verify_frozen_scorers()
    assert pack.grader_fingerprint() == pack.M6_GRADER
    src_dir = Path(args.source_run_dir)
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    sha = args.candidate_sha or _git("rev-parse", "HEAD")

    orig_preds = {json.loads(ln)["id"]: json.loads(ln) for ln in (src_dir / "predictions.jsonl").read_text(encoding="utf-8").splitlines() if ln.strip()}
    orig_judg = [json.loads(ln) for ln in (src_dir / "judgments.jsonl").read_text(encoding="utf-8").splitlines() if ln.strip()]
    nonpasses = [j for j in orig_judg if not j["passed"]]

    budget = _open_budget(Path(args.budget_db), policy="financial-refinement-medium", cap_usd=Decimal(str(args.approved_cap_usd)))
    pre_budget = budget.report()

    if DEFAULT_QV_CACHE.is_file() and not (out / "dev-query-vectors.sqlite").is_file():
        shutil.copyfile(DEFAULT_QV_CACHE, out / "dev-query-vectors.sqlite")

    # Determine corpus packs & labels
    suites = sorted({j["suite"] for j in nonpasses})
    suite_packs: dict[str, Path] = {}
    all_raw = [json.loads(ln) for ln in pack.FINANCEBENCH_SOURCE_PATH.read_text(encoding="utf-8").splitlines() if ln.strip()]
    labels_by_id = {r["financebench_id"]: r for r in all_raw}
    split_by_co = build_company_splits(all_raw)
    all_issuers_by_suite: dict[str, set[str]] = {
        DEV: {r["company"] for r in all_raw if split_by_co[r["company"]] == "development"},
        VAL: {r["company"] for r in all_raw if split_by_co[r["company"]] == "validation"},
        "financebench_holdout45": {r["company"] for r in all_raw if split_by_co[r["company"]] == "held_out"},
    }
    for s in suites:
        if s == DEV:
            suite_packs[s] = pack.DEV_PACK
        elif s == VAL:
            suite_packs[s] = VALIDATION
        elif s == "financebench_holdout45":
            suite_packs[s] = src_dir / "corpus"

    graphs: dict[str, Any] = {}
    pages_map: dict[str, FrozenPdfPages] = {}
    sources_map: dict[str, dict[str, Any]] = {}
    for s in suites:
        g, pages = _dev_graph(out, all_issuers_by_suite[s], pack=suite_packs[s])
        graphs[s] = g
        pages_map[s] = pages
        chunks, _ = pack.development_vectors(all_issuers_by_suite[s], run=suite_packs[s])
        sources_map[s] = {c["chunk_id"]: c for c in chunks}

    diag_rows: list[dict[str, Any]] = []
    extractor = ComplexityRouter().extractor

    for idx, j in enumerate(nonpasses, 1):
        cid = j["id"]
        suite = j["suite"]
        orig = orig_preds[cid]
        g = graphs[suite]
        pages = pages_map[suite]

        # Reconstruct fresh blind execution with forced Groq medium candidate (NEVER passing V2 verdict/gold!)
        call = budget.callable(
            "generator",
            f"mr-wp11-diag-{sha[:7]}/{suite}/{cid}",
            reasoning_effort="medium",
        )

        def _propose(system: str, user: str) -> str:
            resp = call(system, user)
            _propose.last_usage = call.last_usage
            return resp

        _propose.model_id = call.model_id
        _propose.last_usage = {}

        t0 = time.perf_counter()
        # Run fresh deterministic pass to get live ledger snapshot, then invoke blind Groq medium refinement/reader
        g.enable_offline_recovery = True
        g.enable_llm_fallback = False
        g.enable_financial_refinement = False
        g.force_financial_refinement = False
        g.llm_proposer = None
        exec_det = answer_question(g, orig["question"], issuer_context=orig["issuer"], request_id=f"diag-det-{cid}")
        scope = FilingScope.resolve(orig["question"], g.router.corpus_map, issuer_context=orig["issuer"])
        scoped_ret = ScopedFilingRetriever(g.retriever, scope) if (scope and scope.documents) else g.retriever
        iso_ledger = EvidenceLedger.from_snapshot(exec_det.ledger_snapshot)
        iso_ctx = SimpleNamespace(
            request_id=iso_ledger.request_id,
            ledger=iso_ledger,
            retriever=scoped_ret,
            requirements=g.router.extractor.extract(orig["question"]),
            budget_tracker=SimpleNamespace(llm_calls=0, input_tokens=0, output_tokens=0, retrieval_calls=0),
            margin_citations=None,
            calculations=[],
            generation=None,
            verification=None,
            coverage=None,
            decision=None,
        )
        q_plan = compile_financial_question_plan(orig["question"], issuer_context=orig["issuer"])
        if orig["status"] == "VERIFIED":
            ans_d, ver_d, diag_meta = run_evidence_grounded_refinement(
                question=orig["question"],
                context=iso_ctx,
                scope=scope,
                plan=q_plan,
                candidate_answer=str(orig.get("answer") or ""),
                candidate_verification=exec_det.verification,
                risk_signals=("post_freeze_blind_diagnostic",),
                llm_proposer=_propose,
                company_name=orig["issuer"],
            )
        else:
            ans_d, ver_d = run_evidence_gated_llm_reader(
                question=orig["question"],
                context=iso_ctx,
                scope=scope,
                llm_proposer=_propose,
                company_name=orig["issuer"],
            )
            diag_meta = {"decision": "READER_FALLBACK", "usage": getattr(_propose, "last_usage", {})}
        elapsed_ms = round((time.perf_counter() - t0) * 1000, 2)

        if diag_meta.get("decision") == "KEEP":
            row_d = dict(orig)
            row_d["diagnostic_decision"] = "KEEP"
        else:
            fake_exec = exec_det.model_copy(
                update={
                    "answer": ans_d,
                    "verification": ver_d,
                    "status": ver_d.disposition.value,
                    "ledger_snapshot": iso_ctx.ledger.snapshot(),
                    "generation": iso_ctx.generation,
                }
            )
            row_d = public_result(fake_exec)
            _annotate_reopening(row_d, fake_exec, pages)
            row_d.update(
                id=cid, suite=suite, question=orig["question"], issuer=orig["issuer"],
                measurement="EXECUTED", diagnostic_decision=diag_meta.get("decision"),
            )
        row_d["diagnostic_elapsed_ms"] = elapsed_ms
        row_d["diagnostic_meta"] = diag_meta
        diag_rows.append(row_d)
        print(f"  [WP11 Diag] {idx}/{len(nonpasses)} {cid} ({orig['issuer']}) | dec={diag_meta.get('decision')} status={row_d.get('status')} ({elapsed_ms}ms)", flush=True)

    diag_sha = _write_frozen_jsonl(out / "diagnostic-predictions.jsonl", diag_rows)
    diag_judgments: list[dict[str, Any]] = []
    for row_d, orig_j in zip(diag_rows, nonpasses, strict=True):
        lbl = labels_by_id[row_d["id"]]
        suite = row_d["suite"]
        claims = (row_d.get("verification") or {}).get("claims", [])
        case = {**row_d, "claims": claims, "verification": {"claims": claims}}
        scale = extractor.extract(row_d["question"]).requested_scale
        v2 = judge_grounded_v2(
            lbl,
            case,
            requested_scale=scale,
            reopenable_locations=linked_locations(case, pages_map[suite]),
        )
        m6 = pack.judge_dev_answer(lbl, row_d, requested_scale=scale, source_chunks=sources_map[suite])
        diag_judgments.append(
            {
                "id": row_d["id"],
                "suite": suite,
                "issuer": row_d["issuer"],
                "original_v2_verdict": orig_j["verdict"],
                "original_v2_passed": orig_j["passed"],
                "diagnostic_decision": row_d.get("diagnostic_decision"),
                "diagnostic_status": row_d.get("status"),
                "diagnostic_v2_passed": v2["passed"],
                "diagnostic_v2_verdict": v2["verdict"],
                "diagnostic_v2_detail": v2["detail"],
                "diagnostic_m6": m6,
            }
        )
    write_rows(out / "diagnostic-judgments.jsonl", diag_judgments)
    post_budget = budget.report()
    diag_summary = {
        "schema": "fisco-wp11-failure-diagnostics-summary-v1",
        "source_run_dir": str(src_dir),
        "diagnostic_predictions_sha256": diag_sha,
        "original_nonpasses": len(nonpasses),
        "groq_diagnostic_attempts": len(diag_rows),
        "new_diagnostic_v2_passes": sum(1 for dj in diag_judgments if dj["diagnostic_v2_passed"]),
        "persistent_disagreements": sum(1 for dj in diag_judgments if not dj["diagnostic_v2_passed"]),
        "budget_before": pre_budget,
        "budget_after": post_budget,
        "cases": diag_judgments,
    }
    (out / "diagnostic-summary.json").write_text(json.dumps(diag_summary, ensure_ascii=False, indent=2), encoding="utf-8")
    print(
        f"[WP11 Diag] DONE! Non-passes={len(nonpasses)} | Diagnostic V2 passes={diag_summary['new_diagnostic_v2_passes']} | "
        f"Persistent={diag_summary['persistent_disagreements']} | Spend=${post_budget['hosted_spend_usd']}",
        flush=True,
    )


def main() -> None:
    _offline_environment()
    ap = argparse.ArgumentParser(description="FiSco FinanceBench V2-only market evaluation harness (WP9-WP11)")
    ap.add_argument("--stage", choices=("exposed", "holdout45", "diagnostics"), required=True)
    ap.add_argument("--candidate-sha", default=None)
    ap.add_argument("--provider-policy", choices=("financial-refinement-medium", "offline-deterministic"), default="financial-refinement-medium")
    ap.add_argument("--budget-db", default=str(DEFAULT_BUDGET_DB))
    ap.add_argument("--approved-cap-usd", type=float, default=5.0)
    ap.add_argument("--out", required=True)
    ap.add_argument("--source-run-dir", default=None, help="Required for --stage diagnostics")
    args = ap.parse_args()

    if args.stage == "exposed":
        _run_exposed(args)
    elif args.stage == "holdout45":
        _run_holdout45(args)
    elif args.stage == "diagnostics":
        if not args.source_run_dir:
            raise ValueError("--source-run-dir is required for --stage diagnostics")
        _run_diagnostics(args)


if __name__ == "__main__":
    main()
