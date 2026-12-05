"""M5 Capped Opt-In Hosted-Model Experiment (Groq `openai/gpt-oss-120b`).

Hard caps enforced in code:
- US$5.00 total spend ceiling
- <= 80 attempted calls total (including repeats, max 1 call per question per trial, max_retries=0)
- <= 4,096 input tokens and <= 512 output tokens per call
- Public corpus only; private uploads hard-blocked offline

Outputs:
- `docs/scorecards/m5_hosted_experiment.json`
- `docs/scorecards/m5_hosted_experiment.md`
"""

from __future__ import annotations

import argparse
from decimal import Decimal
import json
import os
from pathlib import Path
import statistics
import sys
from typing import Any

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from configs.end_to_end import GENERATOR_MODEL_ID
from configs.financebench import P1_EMBEDDING_REVISION, P1_INDEX_ID, P1_PAGE_CACHE, P1_RUN
from src.decision.capability_registry import CAPABILITY_REGISTRY
from src.evaluation.filing_dev import development_inputs, development_vectors, judge_dev_answer
from src.ingestion.vn_narrative_index import search_and_verify_vn_narrative
from src.ingestion.vn_pdf_store import DEFAULT_VN_CACHE_ROOT, VnPilotCache
from src.research.corpus_map import CorpusMap
from src.research.filing_scope import FilingScope
from src.retrieval.embedder import Embedder
from src.retrieval.frozen_dense import FrozenDenseRetriever, FrozenPdfPages
from src.runtime.hosted_challenger import (
    BoundedHostedChallenger,
    CandidatePassage,
    HostedBudgetGuard,
    M5_MAX_ATTEMPTED_CALLS,
    M5_MAX_INPUT_TOKENS,
    M5_MAX_OUTPUT_TOKENS,
    M5_MAX_TOTAL_USD,
    M5_PROMPT_VERSION,
)
from src.runtime.variance_explainer import verify_management_explanation_passage

DEFAULT_M4_SEC = REPO_ROOT / ".local" / "milestones" / "m4-final" / "sec-serving-warm.json"
DEFAULT_VN_SUITE = REPO_ROOT / "tests" / "fixtures" / "vn_validation_30_suite.json"
DEFAULT_VN_MANIFEST = REPO_ROOT / "docs" / "scorecards" / "m4_vn_expanded_manifest.json"
DEFAULT_JSON_OUT = REPO_ROOT / "docs" / "scorecards" / "m5_hosted_experiment.json"
DEFAULT_MD_OUT = REPO_ROOT / "docs" / "scorecards" / "m5_hosted_experiment.md"


def _load_groq_key() -> str:
    env_key = os.environ.get("GROQ_API_KEY", "").strip()
    if env_key:
        return env_key
    dotenv = REPO_ROOT / ".env"
    if dotenv.is_file():
        for line in dotenv.read_text(encoding="utf-8").splitlines():
            s = line.strip()
            if s.startswith("GROQ_API_KEY="):
                return s.split("=", 1)[1].strip().strip('"').strip("'")
    return ""


def _pctl(vals: list[float], q: float) -> float:
    if not vals:
        return 0.0
    s = sorted(vals)
    idx = min(len(s) - 1, max(0, int(round((len(s) - 1) * q))))
    return round(s[idx], 2)


def run_m5_experiment(*, allow_hosted: bool) -> dict[str, Any]:
    api_key = _load_groq_key() if allow_hosted else ""
    budget = HostedBudgetGuard(
        max_total_usd=M5_MAX_TOTAL_USD,
        max_attempted_calls=M5_MAX_ATTEMPTED_CALLS,
        max_input_tokens=M5_MAX_INPUT_TOKENS,
        max_output_tokens=M5_MAX_OUTPUT_TOKENS,
    )
    challenger = BoundedHostedChallenger(
        api_key=api_key,
        model_id=GENERATOR_MODEL_ID,
        budget=budget,
        timeout_seconds=25.0,
    )

    # 1. Load M4 SEC baseline & frozen SEC retriever
    m4_sec = json.loads(DEFAULT_M4_SEC.read_text(encoding="utf-8"))
    m4_by_id = {c["id"]: c for c in m4_sec["arms"]["B"]["cases"]}
    dev_rows, dev_labels = development_inputs()
    unresolved_rows = [r for r in dev_rows if m4_by_id[r["case_id"]]["status"] != "VERIFIED"]

    # Temporarily point HF_HOME at .local/hf-cache for SEC nomic embedder if available
    prev_hf = os.environ.get("HF_HOME")
    sec_hf = REPO_ROOT / ".local" / "hf-cache"
    if sec_hf.is_dir():
        os.environ["HF_HOME"] = str(sec_hf)
    os.environ["HF_HUB_OFFLINE"] = "1"
    os.environ["TRANSFORMERS_OFFLINE"] = "1"

    chunks, vectors = development_vectors({v["company"] for v in dev_labels.values()})
    pages = FrozenPdfPages.from_run(P1_PAGE_CACHE, P1_RUN, documents=frozenset(c["document_id"] for c in chunks))
    corpus = CorpusMap.from_chunks(chunks, index_generation_id=P1_INDEX_ID)
    encoder = Embedder(device="cpu", revision=P1_EMBEDDING_REVISION)
    retriever = FrozenDenseRetriever(chunks, vectors, encoder, pdf_pages=pages)

    sec_trials: list[dict[str, Any]] = []
    sec_cands_cache: dict[str, list[CandidatePassage]] = {}
    latencies_ms: list[float] = []
    model_revisions: set[str] = set()
    prompt_hashes: list[str] = []

    allowed_ops = sorted(CAPABILITY_REGISTRY.keys())

    for row in unresolved_rows:
        fid = row["case_id"]
        q = row["question"]
        gold = dev_labels[fid]
        gold_pages_set = {int(e["evidence_page_num"]) for e in gold.get("evidence") or []}
        scope = FilingScope.resolve(q, corpus)
        cands: list[CandidatePassage] = []
        if scope.documents:
            hits = retriever.retrieve(q, top_k=8, document_ids=scope.documents)
            seen_pg: set[tuple[str, int]] = set()
            for idx, h in enumerate(hits, 1):
                doc = str(h.get("document_id") or h.get("doc_name") or "")
                pg = int(h.get("page_number", h.get("page", 0)))
                # Use full source page text (bounded inside prompt builder) so verbatim quotes aren't split mid-sentence
                pg_txt = retriever.get_source_page(doc, pg) or str(h.get("text") or "")
                if (doc, pg) in seen_pg or not pg_txt.strip():
                    continue
                seen_pg.add((doc, pg))
                cands.append(
                    CandidatePassage(
                        passage_id=f"P{len(cands) + 1}",
                        document_id=doc,
                        page=pg,
                        text=pg_txt,
                        chunk=h,
                    )
                )
        sec_cands_cache[fid] = cands
        outcome = challenger.propose(question=q, candidates=cands, allowed_operations=allowed_ops, is_private_upload=False)
        if outcome.latency_ms > 0:
            latencies_ms.append(outcome.latency_ms)
        if outcome.model_revision:
            model_revisions.add(outcome.model_revision)
        if outcome.prompt_sha256:
            prompt_hashes.append(outcome.prompt_sha256)

        judgment = "withheld"
        gold_page_hit = False
        gold_doc_hit = False
        if outcome.accepted and outcome.action == "select_passage" and outcome.verified_passage is not None and outcome.verified_answer:
            vp = outcome.verified_passage
            gold_doc_hit = vp.document_id == gold["doc_name"]
            gold_page_hit = vp.page in gold_pages_set
            ev_id = str(vp.chunk.get("chunk_id") or vp.passage_id)
            synthetic_result = {
                "status": "VERIFIED",
                "answer": outcome.verified_answer,
                "sources": [
                    {
                        "id": ev_id,
                        "document": vp.document_id,
                        "company": gold["company"],
                        "chunk_id": ev_id,
                        "page": vp.page + 1,
                        "quoted_span": outcome.verified_quote,
                    }
                ],
                "verification": {
                    "disposition": "VERIFIED",
                    "claims": [
                        {
                            "statement": outcome.verified_answer,
                            "type": "qualitative",
                            "status": "SUPPORTED",
                            "citation_status": "VALID",
                            "citations": [1],
                            "source_ids": [ev_id],
                        }
                    ],
                },
            }
            judgment = judge_dev_answer(gold, synthetic_result)

        sec_trials.append(
            {
                "id": fid,
                "company": gold["company"],
                "question": q,
                "offline_m4_status": m4_by_id[fid]["status"],
                "hosted_action": outcome.action,
                "accepted": outcome.accepted,
                "fallback_to_offline": outcome.fallback_to_offline,
                "reason": outcome.reason,
                "frozen_grader_judgment": judgment,
                "gold_doc_name": gold["doc_name"],
                "gold_pages_0based": sorted(gold_pages_set),
                "gold_answer": str(gold.get("answer") or "")[:260],
                "cited_document": outcome.verified_passage.document_id if outcome.verified_passage else None,
                "cited_page_0based": outcome.verified_passage.page if outcome.verified_passage else None,
                "gold_doc_hit": gold_doc_hit,
                "gold_page_hit": gold_page_hit,
                "verified_answer": outcome.verified_answer,
                "verified_quote": outcome.verified_quote,
                "prompt_tokens": outcome.prompt_tokens,
                "completion_tokens": outcome.completion_tokens,
                "estimated_cost_usd": format(outcome.estimated_cost_usd, "f"),
                "latency_ms": round(outcome.latency_ms, 2),
                "prompt_sha256": outcome.prompt_sha256,
            }
        )

    # Restore HF_HOME for VN multilingual-e5-small
    if prev_hf is None:
        os.environ.pop("HF_HOME", None)
    else:
        os.environ["HF_HOME"] = prev_hf

    # 2. Run on 8 public VN variance questions (using expanded official manifest)
    vn_suite = json.loads(DEFAULT_VN_SUITE.read_text(encoding="utf-8"))
    vn_manifest = json.loads(DEFAULT_VN_MANIFEST.read_text(encoding="utf-8"))
    vn_var_cases = [c for c in vn_suite["cases"] if c.get("eval_mode") == "variance_explain"]
    cache = VnPilotCache(root=DEFAULT_VN_CACHE_ROOT)

    vn_trials: list[dict[str, Any]] = []
    vn_cands_cache: dict[str, list[CandidatePassage]] = {}

    for case in vn_var_cases:
        cid = case["id"]
        tk = case["variance_ticker"]
        mid = case["variance_metric_id"]
        q = case["question"]
        prior_v = Decimal(str(case["expected_prior_value"]))
        curr_v = Decimal(str(case["expected_current_value"]))
        direction = "increase" if curr_v > prior_v else ("decrease" if curr_v < prior_v else "unchanged")

        cands_vn: list[CandidatePassage] = []
        for doc in vn_manifest["documents"]:
            if doc["ticker"] != tk or doc["scope"] != case["expected_scope"]:
                continue
            lp = REPO_ROOT / doc["local_path"]
            if not lp.is_file():
                continue
            raw_sha = doc["content_sha256"].removeprefix("sha256:")
            hits = search_and_verify_vn_narrative(
                lp,
                cache=cache,
                content_sha256=raw_sha,
                question=q,
                top_k=5,
                mode="hybrid",
                use_reranker=False,
            )
            for h in hits:
                cands_vn.append(
                    CandidatePassage(
                        passage_id=f"V{len(cands_vn) + 1}",
                        document_id=doc["doc_id"],
                        page=h.page_1based,
                        text=h.quoted_span,
                        chunk={"chunk_id": h.chunk_id, "page": h.page_1based},
                    )
                )
        vn_cands_cache[cid] = cands_vn
        outcome = challenger.propose(question=q, candidates=cands_vn, allowed_operations=(), is_private_upload=False)
        if outcome.latency_ms > 0:
            latencies_ms.append(outcome.latency_ms)
        if outcome.model_revision:
            model_revisions.add(outcome.model_revision)
        if outcome.prompt_sha256:
            prompt_hashes.append(outcome.prompt_sha256)

        vn_clause_verified = False
        vn_ver_reason = "not_proposed"
        if outcome.accepted and outcome.verified_quote:
            ok_v, _, vn_ver_reason = verify_management_explanation_passage(
                outcome.verified_quote,
                metric_id=mid,
                direction=direction,
                current_period=case["current_period"],
                target_scope=case["expected_scope"],
            )
            vn_clause_verified = ok_v

        vn_trials.append(
            {
                "id": cid,
                "issuer": tk,
                "metric_id": mid,
                "hosted_action": outcome.action,
                "proposal_accepted": outcome.accepted,
                "vn_clause_verified": vn_clause_verified,
                "vn_ver_reason": vn_ver_reason,
                "reason": outcome.reason,
                "cited_doc": outcome.verified_passage.document_id if outcome.verified_passage else None,
                "cited_page_1based": outcome.verified_passage.page if outcome.verified_passage else None,
                "verified_quote": outcome.verified_quote,
                "prompt_tokens": outcome.prompt_tokens,
                "completion_tokens": outcome.completion_tokens,
                "estimated_cost_usd": format(outcome.estimated_cost_usd, "f"),
                "latency_ms": round(outcome.latency_ms, 2),
            }
        )

    # 3. 12 prespecified repeats (first 6 unresolved SEC + first 6 VN variance cases) for repeatability!
    repeats: list[dict[str, Any]] = []
    for row in unresolved_rows[:6]:
        fid = row["case_id"]
        orig = next(t for t in sec_trials if t["id"] == fid)
        rep = challenger.propose(
            question=row["question"],
            candidates=sec_cands_cache[fid],
            allowed_operations=allowed_ops,
            is_private_upload=False,
        )
        if rep.latency_ms > 0:
            latencies_ms.append(rep.latency_ms)
        repeats.append(
            {
                "market": "SEC",
                "id": fid,
                "orig_action": orig["hosted_action"],
                "repeat_action": rep.action,
                "action_match": orig["hosted_action"] == rep.action,
                "exact_answer_match": orig["verified_answer"] == rep.verified_answer,
            }
        )
    for case in vn_var_cases[:6]:
        cid = case["id"]
        orig = next(t for t in vn_trials if t["id"] == cid)
        rep = challenger.propose(
            question=case["question"],
            candidates=vn_cands_cache[cid],
            allowed_operations=(),
            is_private_upload=False,
        )
        if rep.latency_ms > 0:
            latencies_ms.append(rep.latency_ms)
        repeats.append(
            {
                "market": "VN",
                "id": cid,
                "orig_action": orig["hosted_action"],
                "repeat_action": rep.action,
                "action_match": orig["hosted_action"] == rep.action,
                "exact_answer_match": orig["verified_quote"] == rep.verified_quote,
            }
        )

    # 4. Aggregate metrics & promotion gate
    sec_accepted = [t for t in sec_trials if t["accepted"] and t["hosted_action"] == "select_passage"]
    sec_grounded = [t for t in sec_accepted if t["frozen_grader_judgment"] == "grounded_correct"]
    sec_unjudged_gold_hit = [
        t for t in sec_accepted if t["frozen_grader_judgment"] == "unjudged" and t["gold_doc_hit"] and t["gold_page_hit"]
    ]
    sec_wrong_or_mismatch = [
        t
        for t in sec_accepted
        if t["frozen_grader_judgment"] not in {"grounded_correct", "unjudged"}
        or (t["frozen_grader_judgment"] == "unjudged" and not (t["gold_doc_hit"] and t["gold_page_hit"]))
    ]
    sec_gain_issuers = sorted({t["company"] for t in sec_grounded})
    sec_supported_issuers = sorted({t["company"] for t in [*sec_grounded, *sec_unjudged_gold_hit]})
    vn_newly_verified = [t for t in vn_trials if t["vn_clause_verified"]]
    repeat_action_matches = sum(1 for r in repeats if r["action_match"])
    repeat_answer_matches = sum(1 for r in repeats if r["exact_answer_match"])

    # Strict M5 promotion gate: >= 2 independently supported answers across >= 2 issuers AND 0 new unsupported/incorrect releases
    strict_supported_gains = len(sec_grounded)
    total_cost = budget.total_estimated_cost_usd
    cost_per_strict_gain = (
        format(total_cost / Decimal(strict_supported_gains), ".6f") if strict_supported_gains > 0 else None
    )
    qualifies_opt_in = (
        strict_supported_gains >= 2
        and len(sec_gain_issuers) >= 2
        and len(sec_wrong_or_mismatch) == 0
    )

    return {
        "schema": "fisco-m5-hosted-experiment-v1",
        "milestone": "M5",
        "default_mode": "offline",
        "opt_in_challenger_qualified": qualifies_opt_in,
        "decision": (
            "QUALIFIED_AS_OPT_IN_ONLY (offline remains default)"
            if qualifies_opt_in
            else "CLOSED_EXPERIMENT_RETAIN_OFFLINE_DEFAULT"
        ),
        "model_id": GENERATOR_MODEL_ID,
        "model_revisions_observed": sorted(model_revisions),
        "prompt_version": M5_PROMPT_VERSION,
        "caps": {
            "max_total_usd": str(M5_MAX_TOTAL_USD),
            "max_attempted_calls": M5_MAX_ATTEMPTED_CALLS,
            "max_input_tokens": M5_MAX_INPUT_TOKENS,
            "max_output_tokens": M5_MAX_OUTPUT_TOKENS,
            "private_uploads_blocked": True,
        },
        "usage": {
            "attempted_calls": budget.attempted_calls,
            "succeeded_calls": budget.succeeded_calls,
            "failed_calls": budget.failed_calls,
            "timeout_calls": budget.timeout_calls,
            "total_prompt_tokens": budget.total_prompt_tokens,
            "total_completion_tokens": budget.total_completion_tokens,
            "total_estimated_cost_usd": format(total_cost, ".6f"),
            "cost_per_additional_strict_correct_usd": cost_per_strict_gain,
            "latency_p50_ms": _pctl(latencies_ms, 0.50),
            "latency_p95_ms": _pctl(latencies_ms, 0.95),
            "latency_mean_ms": round(statistics.mean(latencies_ms), 2) if latencies_ms else 0.0,
        },
        "sec_summary": {
            "evaluated_unresolved": len(sec_trials),
            "prior_m4_verified_retained": 41,
            "prior_m4_grounded_correct_retained": 25,
            "hosted_accepted_verbatim": len(sec_accepted),
            "hosted_frozen_grader_grounded_correct": len(sec_grounded),
            "hosted_unjudged_with_exact_gold_page": len(sec_unjudged_gold_hit),
            "hosted_wrong_or_off_page": len(sec_wrong_or_mismatch),
            "strict_gain_issuers": sec_gain_issuers,
            "supported_gain_issuers": sec_supported_issuers,
        },
        "vn_summary": {
            "evaluated_variance_cases": len(vn_trials),
            "hosted_clause_verified": len(vn_newly_verified),
            "hosted_clause_verified_ids": [t["id"] for t in vn_newly_verified],
        },
        "repeatability": {
            "total_repeats": len(repeats),
            "action_matches": repeat_action_matches,
            "action_match_rate": round(repeat_action_matches / len(repeats), 4) if repeats else 0.0,
            "exact_answer_matches": repeat_answer_matches,
            "exact_answer_match_rate": round(repeat_answer_matches / len(repeats), 4) if repeats else 0.0,
            "records": repeats,
        },
        "sec_trials": sec_trials,
        "vn_trials": vn_trials,
    }


def render_markdown(report: dict[str, Any]) -> str:
    u = report["usage"]
    sec = report["sec_summary"]
    vn = report["vn_summary"]
    rep = report["repeatability"]
    lines = [
        "# M5 — Capped Hosted-Model Experiment (`openai/gpt-oss-120b` on Groq)",
        "",
        "## 1. Decision and Budget Accounting",
        "",
        f"- **Default serving mode:** `{report['default_mode']}` (unchanged; private uploads remain hard-blocked offline)",
        f"- **Experiment outcome:** `{report['decision']}`",
        f"- **Model:** `{report['model_id']}` (observed revisions: `{', '.join(report['model_revisions_observed']) or 'none'}`)",
        f"- **Prompt version:** `{report['prompt_version']}`",
        "",
        "| Budget / Operational Metric | Hard Cap | Measured |",
        "|---|---:|---:|",
        f"| Total estimated cost (USD) | <= $5.00 | **${u['total_estimated_cost_usd']}** |",
        f"| Attempted calls (incl. repeats) | <= 80 | **{u['attempted_calls']}** ({u['succeeded_calls']} ok, {u['failed_calls']} err, {u['timeout_calls']} timeout) |",
        f"| Input / Output tokens per call | <= 4,096 / <= 512 | total {u['total_prompt_tokens']:,} in / {u['total_completion_tokens']:,} out |",
        f"| Latency p50 / p95 | — | {u['latency_p50_ms']} ms / {u['latency_p95_ms']} ms |",
        f"| Repeatability (12 prespecified repeats) | — | action {rep['action_matches']}/{rep['total_repeats']} ({rep['action_match_rate']:.1%}), exact {rep['exact_answer_matches']}/{rep['total_repeats']} ({rep['exact_answer_match_rate']:.1%}) |",
        f"| Cost per additional strict correct answer | — | {('$' + u['cost_per_additional_strict_correct_usd']) if u['cost_per_additional_strict_correct_usd'] else 'N/A (0 strict gains)'} |",
        "",
        "## 2. SEC FinanceBench Dev Challenger Results (19 Unresolved M4 Cases)",
        "",
        f"- Prior M4 offline passes retained: **25/60 strict (`41/60 VERIFIED`)**",
        f"- Hosted verbatim-verified proposals accepted by FiSco: **{sec['hosted_accepted_verbatim']}/19**",
        f"- Frozen-grader `grounded_correct` gains: **{sec['hosted_frozen_grader_grounded_correct']}** (issuers: `{sec['strict_gain_issuers']}`)",
        f"- Frozen-grader `unjudged` with exact gold document & page hit: **{sec['hosted_unjudged_with_exact_gold_page']}**",
        f"- Wrong or off-page releases: **{sec['hosted_wrong_or_off_page']}**",
        "",
        "| Case ID | Issuer | Action | Accepted | Frozen Grader | Gold Page Hit | Reason / Note |",
        "|---|---|---|---|---|---|---|",
    ]
    for t in report["sec_trials"]:
        lines.append(
            f"| `{t['id']}` | {t['company']} | `{t['hosted_action']}` | {t['accepted']} | `{t['frozen_grader_judgment']}` | {t['gold_page_hit']} | `{t['reason'][:65]}` |"
        )
    lines += [
        "",
        "## 3. Public Vietnamese Variance Challenger Results (8 Cases)",
        "",
        f"- Hosted proposals passing strict clause-level consolidated verification: **{vn['hosted_clause_verified']}/8** (`{vn['hosted_clause_verified_ids']}`)",
        "",
        "| Case ID | Issuer | Metric | Action | Proposal Accepted | Clause Verified | Reason |",
        "|---|---|---|---|---|---|---|",
    ]
    for t in report["vn_trials"]:
        lines.append(
            f"| `{t['id']}` | {t['issuer']} | `{t['metric_id']}` | `{t['hosted_action']}` | {t['proposal_accepted']} | {t['vn_clause_verified']} | `{t['vn_ver_reason']}` |"
        )
    lines.append("")
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Run M5 capped hosted-model experiment")
    parser.add_argument("--allow-hosted", action="store_true", help="Explicit opt-in to call Groq API within hard caps")
    parser.add_argument("--json-out", type=Path, default=DEFAULT_JSON_OUT)
    parser.add_argument("--md-out", type=Path, default=DEFAULT_MD_OUT)
    args = parser.parse_args(argv)

    report = run_m5_experiment(allow_hosted=args.allow_hosted)
    args.json_out.parent.mkdir(parents=True, exist_ok=True)
    args.json_out.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    args.md_out.write_text(render_markdown(report), encoding="utf-8")
    print(
        json.dumps(
            {
                "decision": report["decision"],
                "usage": report["usage"],
                "sec_summary": report["sec_summary"],
                "vn_summary": report["vn_summary"],
                "repeatability": {k: v for k, v in report["repeatability"].items() if k != "records"},
            },
            ensure_ascii=False,
            indent=2,
        )
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
