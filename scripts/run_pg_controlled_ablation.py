"""Controlled PostgreSQL 17 Ablation Study runner on FinanceBench SEC150.

Implements single-variable controlled ablations against live PostgreSQL 17 + pgvector + GIN FTS
without modifying production `src/` defaults:

  - A0: Default PostgreSQL 17 hybrid retrieval (reranker OFF, offline_recovery ON,
        verification gate ON, adaptive ComplexityRouter ON, LLM fallback + refinement ON).
  - A1: Flip reranker ON (`cross-encoder/ms-marco-MiniLM-L-6-v2`, pinned revision, CPU),
        recording both pre-rerank and post-rerank rankings on the same candidate pool.
  - A2: Disable offline evidence recovery (`enable_offline_recovery=False`) only.
  - A3: Bypass verification gate strictly during offline grading (keeps identical inputs
        to the verification gate; never alters production release behavior).
  - A4: Replace adaptive ComplexityRouter with fixed `RESEARCH` routing (`force_research=True`),
        preserving equivalent tools, corpus, model, and budgets.
  - A4_fixed_fast: Complementary fixed `FAST` routing policy (forces supported `RESEARCH`
        decisions to `FAST` with `FAST_BUDGET`), testing the opposite direction of routing.
  - A2_diag_no_llm_fallback_rec_on / A2_diag_no_llm_fallback_rec_off: Optional auxiliary
        diagnostics (explicitly separated from full-system A0-A4) to check whether
        `offline_single_pass_recovery` activates when LLM fallback is disabled.

Budget safety:
  - Defaults to `--provider-mode cache-only` (ZERO network/API calls).
  - Reuses verified exact-prompt completions from `.local/milestones/pg-parity20/budget.sqlite`
    (keyed strictly by model_id, reasoning_effort, temperature, json_object, max_output_tokens,
    system_prompt, user_prompt).
  - Any uncached prompt in `cache-only` mode is recorded to `uncached_calls.jsonl` with
    estimated token & USD cost without making an outbound API call.
  - Hosted API calls require explicit `--provider-mode hosted --approved-cap-usd <USD>`
    and enforce a shared SQLite cost ledger across variants and retries.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import math
import os
import re
import shutil
import sqlite3
import statistics
import string
import subprocess
import sys
import threading
import time
from collections import Counter, defaultdict
from dataclasses import dataclass
from datetime import UTC, datetime
from decimal import Decimal
from pathlib import Path
from typing import Any

os.environ["HF_HUB_OFFLINE"] = "1"
os.environ["TRANSFORMERS_OFFLINE"] = "1"

REPO = Path(__file__).resolve().parents[1]
if str(REPO) not in sys.path:
    sys.path.insert(0, str(REPO))
if (REPO / ".local/hf-cache/hub").is_dir():
    os.environ.setdefault("HF_HOME", str(REPO / ".local/hf-cache"))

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
from src.agent.complexity_router import ExecutionPath, RouterExecution
from src.agent.specialist_graph import (
    SpecialistResearchGraph,
    _ordered_report_chunks,
    detect_sec_margin_variance_question,
)
from src.agent.specialists import SpecialistObservation, SpecialistStatus, SpecialistTaskResult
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
from src.retrieval.frozen_dense import CROSS_ENCODER_MODEL, CROSS_ENCODER_REVISION
from src.retrieval.postgres_retriever import PostgresHybridRetriever
from src.runtime.application import answer_question
from src.research.filing_scope import ScopedFilingRetriever
from src.storage.metadata_store import PostgresMetadataStore
from src.verification.atomic_claim_verifier import AtomicClaimVerifier
from src.verification.models import (
    CitationStatus,
    ClaimAssessment,
    ClaimStatus,
    ResponseDisposition,
    VerificationResult,
)
from src.verification.response_policy import verify_and_release

HOLD = "financebench_holdout45"
HOLD_CORPUS = REPO / ".local/milestones/fisco-market-readiness/financebench/holdout45/corpus"
DEFAULT_A0_REF_DIR = REPO / ".local/milestones/pg-parity20/pg_sec150_final"
DEFAULT_A0_BUDGET_DB = REPO / ".local/milestones/pg-parity20/budget.sqlite"
DEFAULT_C973_JUDGMENTS = REPO / ".local/milestones/full-eval-fe8f2e4/../full-eval-c97344e/sec150/judgments.jsonl"
FROZEN_V2_SHA256 = "cccb8971d459a4c510a01fa691ea57e58939fa87381c8c00ebd5fa112ea0d38f"
FROZEN_M6_SHA256 = "dd429c0f1d77c1091a6ff9886fc6a3a199dd43a5542583dc4d9c7590aee6ef52"

GROQ_MODEL_ID = "openai/gpt-oss-120b"
GROQ_REASONING_EFFORT = "medium"
GROQ_RATE_IN_PER_M = 0.33
GROQ_RATE_OUT_PER_M = 0.71


@dataclass(frozen=True)
class VariantSpec:
    name: str
    description: str
    primary: bool
    retrieval_mode: str = "hybrid"  # "hybrid" | "dense" | "fts"
    reranker_on: bool = False
    enable_offline_recovery: bool = True
    bypass_verification_gate_offline: bool = False
    routing_policy: str = "adaptive"  # "adaptive" | "fixed_research" | "fixed_fast"
    enable_llm_fallback: bool = True
    enable_financial_refinement: bool = True


VARIANTS: dict[str, VariantSpec] = {
    "A0": VariantSpec(
        name="A0",
        description="Default PostgreSQL 17 hybrid (pgvector+GIN RRF, reranker OFF, offline_recovery ON, verification ON, adaptive routing ON)",
        primary=True,
    ),
    "A1_dense": VariantSpec(
        name="A1_dense",
        description="A0 with PostgreSQL retrieval_mode='dense' only (pgvector cosine, no GIN FTS / RRF)",
        primary=True,
        retrieval_mode="dense",
    ),
    "A1_fts": VariantSpec(
        name="A1_fts",
        description="A0 with PostgreSQL retrieval_mode='fts' only (GIN tsvector, no pgvector dense / RRF)",
        primary=True,
        retrieval_mode="fts",
    ),
    "A1": VariantSpec(
        name="A1",
        description="A0 + Cross-Encoder reranker ON (ms-marco-MiniLM-L-6-v2, pinned revision)",
        primary=True,
        reranker_on=True,
    ),
    "A2": VariantSpec(
        name="A2",
        description="A0 with offline evidence recovery OFF (enable_offline_recovery=False)",
        primary=True,
        enable_offline_recovery=False,
    ),
    "A3": VariantSpec(
        name="A3",
        description="A0 with verification gate bypassed strictly during offline grading",
        primary=True,
        bypass_verification_gate_offline=True,
    ),
    "A4": VariantSpec(
        name="A4",
        description="A0 with fixed RESEARCH routing policy (force_research=True replacing adaptive FAST/RESEARCH)",
        primary=True,
        routing_policy="fixed_research",
    ),
    "A4_fixed_fast": VariantSpec(
        name="A4_fixed_fast",
        description="Auxiliary fixed FAST routing policy (forces supported RESEARCH routes to FAST with FAST_BUDGET)",
        primary=False,
        routing_policy="fixed_fast",
    ),
    "A2_diag_no_llm_rec_on": VariantSpec(
        name="A2_diag_no_llm_rec_on",
        description="Auxiliary diagnostic: LLM fallback & refinement OFF, offline_recovery ON (tests recovery activation)",
        primary=False,
        enable_offline_recovery=True,
        enable_llm_fallback=False,
        enable_financial_refinement=False,
    ),
    "A2_diag_no_llm_rec_off": VariantSpec(
        name="A2_diag_no_llm_rec_off",
        description="Auxiliary diagnostic: LLM fallback & refinement OFF, offline_recovery OFF",
        primary=False,
        enable_offline_recovery=False,
        enable_llm_fallback=False,
        enable_financial_refinement=False,
    ),
}


class CacheMissBlockedError(RuntimeError):
    """Raised in cache-only mode when a prompt misses the verified cache."""


def _prompt_cache_key(
    *,
    model_id: str,
    reasoning_effort: str,
    temperature: float,
    json_object: bool,
    max_output_tokens: int,
    system: str,
    user: str,
) -> str:
    payload = [
        model_id,
        reasoning_effort,
        temperature,
        json_object,
        max_output_tokens,
        system,
        user,
    ]
    return hashlib.sha256(json.dumps(payload, sort_keys=True).encode("utf-8")).hexdigest()


def load_verified_prompt_cache(
    a0_preds_path: Path = DEFAULT_A0_REF_DIR / "predictions.jsonl",
    a0_budget_db: Path = DEFAULT_A0_BUDGET_DB,
    a0_manifest_path: Path = DEFAULT_A0_REF_DIR / "candidate-manifest.json",
) -> dict[str, dict[str, Any]]:
    """Build exact-prompt cache from verified A0 predictions + budget.sqlite (read-only)."""
    if not a0_preds_path.is_file() or not a0_budget_db.is_file() or not a0_manifest_path.is_file():
        return {}
    manifest = json.loads(a0_manifest_path.read_text(encoding="utf-8"))
    head_sha = manifest["candidate_sha"]
    ns = f"fb150-profiled-{head_sha[:8]}"
    con = sqlite3.connect(f"file:{a0_budget_db}?mode=ro", uri=True)
    req_by_id = {
        r[0]: {
            "content": r[1],
            "prompt_tokens": int(r[2] or 0),
            "completion_tokens": int(r[3] or 0),
            "cost_usd": round(int(r[4] or 0) / 1_000_000.0, 6),
        }
        for r in con.execute(
            "SELECT id, content, prompt, completion, charged FROM requests WHERE state='completed'"
        ).fetchall()
    }
    con.close()

    cache: dict[str, dict[str, Any]] = {}
    for ln in a0_preds_path.read_text(encoding="utf-8").splitlines():
        if not ln.strip():
            continue
        row = json.loads(ln)
        for mi in row.get("model_input_contexts") or []:
            task = f"{ns}/{row['suite']}/{row['id']}"
            ev_digest = sha256_bytes((mi["system_prompt"] + "\0" + mi["user_prompt"]).encode("utf-8"))
            fp = sha256_bytes(
                json.dumps(
                    [task, "generator", mi["model_id"], 3072, True, GROQ_REASONING_EFFORT, None, "v1", 0.0, ev_digest],
                    sort_keys=True,
                ).encode("utf-8")
            )
            hit = req_by_id.get(f"{fp}:0")
            if hit is not None:
                pkey = _prompt_cache_key(
                    model_id=mi["model_id"],
                    reasoning_effort=GROQ_REASONING_EFFORT,
                    temperature=0.0,
                    json_object=True,
                    max_output_tokens=3072,
                    system=mi["system_prompt"],
                    user=mi["user_prompt"],
                )
                cache[pkey] = {**hit, "source_case_id": row["id"], "source_sha": head_sha}
    return cache


class _ResourceMonitor:
    def __init__(self) -> None:
        import psutil

        self._proc = psutil.Process(os.getpid())
        self._stop = threading.Event()
        self.peak_rss_bytes = self._proc.memory_info().rss
        self.start_rss_bytes = self.peak_rss_bytes
        self.start_cpu = self._proc.cpu_times()
        self.start_wall = time.perf_counter()
        self._thread = threading.Thread(target=self._loop, daemon=True)

    def start(self) -> None:
        self._thread.start()

    def _loop(self) -> None:
        while not self._stop.is_set():
            try:
                rss = self._proc.memory_info().rss
                if rss > self.peak_rss_bytes:
                    self.peak_rss_bytes = rss
            except Exception:
                pass
            self._stop.wait(0.05)

    def stop(self) -> dict[str, Any]:
        self._stop.set()
        self._thread.join(timeout=1.0)
        end_rss = self._proc.memory_info().rss
        if end_rss > self.peak_rss_bytes:
            self.peak_rss_bytes = end_rss
        end_cpu = self._proc.cpu_times()
        wall_s = max(1e-6, time.perf_counter() - self.start_wall)
        user_s = max(0.0, end_cpu.user - self.start_cpu.user)
        sys_s = max(0.0, end_cpu.system - self.start_cpu.system)
        cpu_total_s = user_s + sys_s
        ncpu = os.cpu_count() or 1
        return {
            "wall_time_s": round(wall_s, 3),
            "start_rss_mb": round(self.start_rss_bytes / (1024 * 1024), 2),
            "peak_rss_mb": round(self.peak_rss_bytes / (1024 * 1024), 2),
            "end_rss_mb": round(end_rss / (1024 * 1024), 2),
            "cpu_user_s": round(user_s, 3),
            "cpu_system_s": round(sys_s, 3),
            "cpu_total_s": round(cpu_total_s, 3),
            "cpu_avg_single_core_pct": round(100.0 * cpu_total_s / wall_s, 2),
            "cpu_avg_all_cores_pct": round(100.0 * cpu_total_s / (wall_s * ncpu), 2),
            "logical_cpus": ncpu,
        }


class _InstrumentedCrossEncoder:
    """Wraps CrossEncoder to measure rerank activations, pair count, and exact latency."""

    def __init__(self, model: Any) -> None:
        self._model = model
        self.reset_trace()

    def reset_trace(self) -> None:
        self.invocations = 0
        self.pairs_scored = 0
        self.latencies_ms: list[float] = []

    def predict(self, pairs: list[tuple[str, str]], *args: Any, **kwargs: Any) -> Any:
        t0 = time.perf_counter()
        scores = self._model.predict(pairs, *args, **kwargs)
        dt_ms = round((time.perf_counter() - t0) * 1000.0, 3)
        self.invocations += 1
        self.pairs_scored += len(pairs)
        self.latencies_ms.append(dt_ms)
        return scores


class _AblationSpyRetriever:
    """Records ranked results, latencies, and pre-rerank vs post-rerank candidates."""

    def __init__(self, inner: PostgresHybridRetriever, reranker_probe: _InstrumentedCrossEncoder | None = None) -> None:
        self._inner = inner
        self._reranker_probe = reranker_probe
        self.calls: list[dict[str, Any]] = []
        self.pre_rerank_calls: list[dict[str, Any]] = []
        self.call_latencies_ms: list[float] = []
        self.pre_capture_overhead_ms: float = 0.0
        self.capturing_pre_rerank: bool = False
        self.embed_cache_hits = 0
        self.embed_cache_misses = 0
        self.rerank_eligible_calls = 0
        self.rerank_activated_calls = 0
        self._wrap_embedder()

    def _wrap_embedder(self) -> None:
        emb = getattr(self._inner, "embedder", None)
        if emb is not None and hasattr(emb, "_cache") and hasattr(emb, "embed_query"):
            orig_embed = emb.embed_query
            spy_ref = self

            def _wrapped_embed(text: str, *args: Any, **kwargs: Any) -> Any:
                cache_obj = getattr(emb, "_cache", None)
                hit = False
                if isinstance(cache_obj, dict) and text in cache_obj:
                    hit = True
                elif hasattr(cache_obj, "get"):
                    try:
                        hit = cache_obj.get(text) is not None
                    except Exception:
                        hit = False
                if hit:
                    spy_ref.embed_cache_hits += 1
                else:
                    spy_ref.embed_cache_misses += 1
                return orig_embed(text, *args, **kwargs)

            try:
                emb.embed_query = _wrapped_embed
            except Exception:
                pass

    def reset_trace(self) -> None:
        self.calls = []
        self.pre_rerank_calls = []
        self.call_latencies_ms = []
        self.pre_capture_overhead_ms = 0.0
        self.capturing_pre_rerank = False
        self.embed_cache_hits = 0
        self.embed_cache_misses = 0
        self.rerank_eligible_calls = 0
        self.rerank_activated_calls = 0
        if self._reranker_probe is not None:
            self._reranker_probe.reset_trace()

    def retrieve(self, query: str, *args: Any, **kwargs: Any) -> Any:
        # Capture pre-rerank ranking on the exact same candidate pool without inflating latency or DB stats
        pre_recorded = None
        if self._inner.reranker is not None:
            saved_rr = self._inner.reranker
            self.capturing_pre_rerank = True
            t_pre = time.perf_counter()
            try:
                self._inner.reranker = None
                pre_hits = self._inner.retrieve(query, *args, **kwargs)
            finally:
                self._inner.reranker = saved_rr
                self.capturing_pre_rerank = False
                self.pre_capture_overhead_ms += (time.perf_counter() - t_pre) * 1000.0
            pre_recorded = [
                {
                    "rank": rank,
                    "chunk_id": item.get("chunk_id"),
                    "document_id": item.get("document_id") or item.get("doc_name"),
                    "page_number": item.get("page_number"),
                    "score": item.get("score"),
                }
                for rank, item in enumerate(pre_hits or (), start=1)
                if isinstance(item, dict)
            ]

        inv_before = self._reranker_probe.invocations if self._reranker_probe is not None else 0
        t0 = time.perf_counter()
        ok = True
        err_msg = None
        hits: Any = []
        try:
            hits = self._inner.retrieve(query, *args, **kwargs)
        except Exception as exc:
            ok = False
            err_msg = f"{type(exc).__name__}: {exc}"
            raise
        finally:
            dt_ms = round((time.perf_counter() - t0) * 1000.0, 3)
            self.call_latencies_ms.append(dt_ms)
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
            if len(recorded) > 1:
                self.rerank_eligible_calls += 1
            if self._reranker_probe is not None and self._reranker_probe.invocations > inv_before:
                self.rerank_activated_calls += 1
            self.calls.append(
                {
                    "query": query,
                    "top_k": kwargs.get("top_k"),
                    "returned_count": len(recorded),
                    "latency_ms": dt_ms,
                    "ok": ok,
                    "error": err_msg,
                    "results": recorded,
                }
            )
            if pre_recorded is not None:
                self.pre_rerank_calls.append({"query": query, "results": pre_recorded})
        return hits

    def __getattr__(self, name: str) -> Any:
        return getattr(self._inner, name)


def _install_a3_offline_verification_bypass(graph: SpecialistResearchGraph) -> dict[str, Any]:
    """Install offline-only verification gate bypass on a graph instance (never modifies production src/).

    Captures exact parallel telemetry of what the verification gate WOULD have decided on the exact
    same inputs before bypassing release gating.
    """
    diag: dict[str, Any] = {
        "verifier_node_calls": 0,
        "verifier_node_would_block": 0,
        "verifier_node_would_correct": 0,
        "verifier_node_bypassed_cases": [],
        "refinement_gate_calls": 0,
        "refinement_gate_bypassed": 0,
    }

    orig_verifier_node = graph._verifier_node

    def _bypass_verifier_node(state: Any, runtime: Any) -> dict[str, Any]:
        context = runtime.context
        answer = state.get("answer", "")
        chunks = _ordered_report_chunks(context)
        verifier = context.verifier
        # Margin variance reader is a specialized extraction path, not a passive release gate
        if isinstance(context.retriever, ScopedFilingRetriever) and detect_sec_margin_variance_question(state["question"]):
            return orig_verifier_node(state, runtime)

        diag["verifier_node_calls"] += 1
        would_disposition = None
        shadow = None
        if isinstance(verifier, AtomicClaimVerifier):
            shadow = verify_and_release(
                verifier,
                state["question"],
                answer,
                chunks,
                context.requirements,
                can_correct=lambda: graph.max_correction_passes == 1 and context.budget_tracker.can_start(tools=0),
            )
            would_disposition = shadow.result.disposition.value
            if shadow.correction_passes:
                diag["verifier_node_would_correct"] += 1
            if shadow.result.disposition != ResponseDisposition.VERIFIED and answer.strip() and not answer.startswith("I could not find sufficient"):
                diag["verifier_node_would_block"] += 1
                diag["verifier_node_bypassed_cases"].append(
                    {"question": state["question"][:120], "would_disposition": would_disposition}
                )
        # Pass the exact draft through without verification blocking; preserve exact claim/citation cell bindings
        from src.generation.answer_generator import is_fallback_answer

        bypass_disp = ResponseDisposition.ABSTAIN if is_fallback_answer(answer) else ResponseDisposition.VERIFIED
        if shadow is not None and shadow.initial.claims:
            bypass_claims = tuple(
                cl.model_copy(
                    update={
                        "status": ClaimStatus.SUPPORTED if bypass_disp == ResponseDisposition.VERIFIED else cl.status,
                    }
                )
                for cl in shadow.initial.claims
            )
            bypass_ver = shadow.initial.model_copy(
                update={
                    "disposition": bypass_disp,
                    "claims": bypass_claims,
                    "supported_claim_count": len(bypass_claims) if bypass_disp == ResponseDisposition.VERIFIED else shadow.initial.supported_claim_count,
                    "unsupported_claim_count": 0 if bypass_disp == ResponseDisposition.VERIFIED else shadow.initial.unsupported_claim_count,
                    "reason_codes": ("a3_verification_gate_bypassed_offline", f"shadow_verifier:{would_disposition or 'none'}"),
                }
            )
        else:
            cited_nums = tuple(sorted({int(m) for m in re.findall(r"\[Source\s+(\d+)\]", answer)}))
            cited_chunk_ids = tuple(
                chunks[i - 1]["chunk_id"]
                for i in cited_nums
                if 1 <= i <= len(chunks) and isinstance(chunks[i - 1], dict) and chunks[i - 1].get("chunk_id")
            )
            bypass_ver = VerificationResult(
                disposition=bypass_disp,
                claims=tuple(
                    [
                        ClaimAssessment(
                            claim_id="a3-unverified-bypass",
                            statement=answer[:500] or "empty",
                            claim_type="qualitative",
                            status=ClaimStatus.SUPPORTED if bypass_disp == ResponseDisposition.VERIFIED else ClaimStatus.UNSUPPORTED,
                            citation_status=CitationStatus.VALID if bypass_disp == ResponseDisposition.VERIFIED else CitationStatus.MISSING,
                            citations=cited_nums,
                            supporting_evidence_ids=cited_chunk_ids,
                            evidence_ids=cited_chunk_ids,
                        )
                    ]
                )
                if answer
                else (),
                supported_claim_count=1 if bypass_disp == ResponseDisposition.VERIFIED else 0,
                partial_claim_count=0,
                unsupported_claim_count=0 if bypass_disp == ResponseDisposition.VERIFIED else 1,
                contradicted_claim_count=0,
                unverifiable_claim_count=0,
                valid_citation_count=1 if bypass_disp == ResponseDisposition.VERIFIED else 0,
                invalid_citation_count=0,
                reason_codes=("a3_verification_gate_bypassed_offline", f"shadow_verifier:{would_disposition or 'none'}"),
            )
        bypass_ver = graph._record_verification(bypass_ver, context, "a3-offline-bypass")
        context.verification = bypass_ver
        result = SpecialistTaskResult(
            worker_id="claim_verifier",
            status=SpecialistStatus.COMPLETE if bypass_disp == ResponseDisposition.VERIFIED else SpecialistStatus.UNKNOWN,
            observations=(
                SpecialistObservation(key="disposition", value=bypass_disp.value),
                SpecialistObservation(key="a3_shadow_disposition", value=str(would_disposition)),
            ),
        )
        context.save_result(result)
        return {
            "trace": [*state.get("trace", ()), "claim_verifier"],
            "specialist_results": [*state.get("specialist_results", ()), result],
            "status": bypass_disp.value,
            "answer": answer,
        }

    graph._verifier_node = _bypass_verifier_node  # type: ignore[method-assign]
    graph.graph = graph._build_graph()
    return diag


def _apply_a3_unverified_refinement_bypass(
    row: dict[str, Any],
    raw_llm_responses: list[str],
    a3_diag: dict[str, Any],
) -> bool:
    """When verification gate rejected an LLM REFINE proposal (e.g. hallucinated quote),
    apply the unverified LLM proposal directly for offline A3 grading."""
    rd = row.get("refinement_diag")
    if not isinstance(rd, dict) or not rd.get("invoked"):
        return False
    a3_diag["refinement_gate_calls"] += 1
    if rd.get("decision") != "REFINE" or rd.get("adopted") is True or not raw_llm_responses:
        return False
    try:
        parsed = json.loads(raw_llm_responses[-1])
    except Exception:
        return False
    if not isinstance(parsed, dict) or parsed.get("decision") != "REFINE":
        return False
    parts: list[str] = []
    pc = str(parsed.get("primary_conclusion") or "").strip()
    if pc:
        parts.append(pc)
    for cl in parsed.get("proposed_claims") or []:
        if isinstance(cl, dict) and str(cl.get("statement") or "").strip():
            parts.append(str(cl["statement"]).strip())
    if not parts:
        return False
    # Bypass verbatim-quote & claim-verification gate: adopt unverified LLM proposal directly
    row["answer"] = "\n".join(parts)
    row["status"] = "VERIFIED"
    if isinstance(row.get("execution_trace"), dict):
        row["execution_trace"]["executed_reader"] = "evidence_grounded_refinement_unverified_a3"
        row["execution_trace"]["fallback_reason"] = "a3_verification_gate_bypassed_adopted_unverified_refine"
    if isinstance(row.get("verification"), dict):
        row["verification"]["reason_codes"] = [
            "a3_verification_gate_bypassed_offline",
            f"a0_dropped_reasons:{','.join(rd.get('dropped_reasons') or [])}",
        ]
    rd["a3_bypass_adopted"] = True
    a3_diag["refinement_gate_bypassed"] += 1
    return True


def _install_fixed_fast_router(graph: SpecialistResearchGraph) -> None:
    """Install fixed FAST routing policy: force supported RESEARCH classifications to FAST."""
    router = graph.router
    orig_classify_node = router._classify_node

    def _fixed_fast_classify(state: dict[str, Any]) -> dict[str, Any]:
        out = orig_classify_node(state)
        dec = out["decision"]
        if dec.path == ExecutionPath.RESEARCH:
            out["decision"] = dec.model_copy(
                update={
                    "path": ExecutionPath.FAST,
                    "reason_codes": (*dec.reason_codes, "a4_fixed_fast_policy"),
                }
            )
        return out

    router._classify_node = _fixed_fast_classify  # type: ignore[method-assign]
    router.graph = router._build_graph()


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


def _eval_retrieval_gold(
    ranked_calls: list[dict[str, Any]],
    gold_evidence: list[dict[str, Any]],
    k_values: tuple[int, ...] = (1, 3, 5, 10, 20),
) -> dict[str, Any] | None:
    if not ranked_calls:
        return None
    gold_pages = {
        (ev.get("doc_name"), int(ev["evidence_page_num"]) + 1)
        for ev in (gold_evidence or ())
        if ev.get("doc_name") and ev.get("evidence_page_num") is not None
    }
    if not gold_pages:
        return None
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


def _norm_squad(text: str) -> str:
    s = (text or "").lower()
    s = re.sub(r"\[source\s*\d+\]", " ", s)
    s = "".join(ch if ch not in string.punctuation else " " for ch in s)
    s = re.sub(r"\b(a|an|the)\b", " ", s)
    return " ".join(s.split())


def _token_f1(pred: str, gold: str) -> float:
    pt = _norm_squad(pred).split()
    gt = _norm_squad(gold).split()
    if not pt and not gt:
        return 1.0
    if not pt or not gt:
        return 0.0
    common = Counter(pt) & Counter(gt)
    ns = sum(common.values())
    if ns == 0:
        return 0.0
    p, r = ns / len(pt), ns / len(gt)
    return 2 * p * r / (p + r)


def _dcg(rels: list[int], k: int) -> float:
    return sum(r / math.log2(i + 2) for i, r in enumerate(rels[:k]) if r > 0)


def _ndcg(rels: list[int], ng: int, k: int) -> float:
    if ng <= 0:
        return 0.0
    idcg = _dcg([1] * min(ng, k), k)
    return _dcg(rels, k) / idcg if idcg > 0 else 0.0


def _ap(rels: list[int], ng: int, k: int | None = None) -> float:
    if ng <= 0:
        return 0.0
    arr = rels if k is None else rels[:k]
    h = 0
    s = 0.0
    for i, r in enumerate(arr, 1):
        if r > 0:
            h += 1
            s += h / i
    return s / ng


def compute_ranking_metrics_from_calls(
    preds: list[dict[str, Any]],
    fb_by_id: dict[str, dict[str, Any]],
    *,
    calls_field: str = "ranked_retrieval_calls",
) -> dict[str, Any]:
    """Compute Hit@K, AllGold@K, Recall@K, Precision@K, MRR, MRR@20, MAP, MAP@20, nDCG@5/10/20, AP."""
    ks = (1, 3, 5, 10, 20)
    r_rec = {k: 0.0 for k in ks}
    r_prec = {k: 0.0 for k in ks}
    r_hit = {k: 0 for k in ks}
    r_all = {k: 0 for k in ks}
    r_ndcg = {k: 0.0 for k in (5, 10, 20)}
    r_mrr = r_mrr20 = r_map = r_map20 = r_ctxp = 0.0
    ranked_n = 0

    for p in preds:
        fb = fb_by_id[p["id"]]
        gold_pages = {
            (ev.get("doc_name"), int(ev["evidence_page_num"]) + 1)
            for ev in (fb.get("evidence") or ())
            if ev.get("doc_name") and ev.get("evidence_page_num") is not None
        }
        rcalls = p.get(calls_field) or []
        if not (rcalls and gold_pages):
            continue
        ranked_n += 1
        seen: set[tuple[str, int]] = set()
        ordered: list[tuple[str, int]] = []
        for call in rcalls:
            for r in call.get("results") or ():
                doc, pg = r.get("document_id"), r.get("page_number")
                if isinstance(doc, str) and isinstance(pg, int) and (doc, pg) not in seen:
                    seen.add((doc, pg))
                    ordered.append((doc, pg))
        rels = [1 if x in gold_pages else 0 for x in ordered]
        ng = len(gold_pages)
        for k in ks:
            tk = ordered[:k]
            h = sum(1 for x in tk if x in gold_pages)
            r_rec[k] += h / ng
            r_prec[k] += h / k
            if h > 0:
                r_hit[k] += 1
            if h == ng:
                r_all[k] += 1
        for k in (5, 10, 20):
            r_ndcg[k] += _ndcg(rels, ng, k)
        for i, rv in enumerate(rels, 1):
            if rv:
                r_mrr += 1.0 / i
                if i <= 20:
                    r_mrr20 += 1.0 / i
                break
        r_map += _ap(rels, ng, None)
        r_map20 += _ap(rels, ng, 20)
        if sum(rels) > 0:
            r_ctxp += _ap(rels, sum(rels), None)

    return {
        "ranked_retrieval_n": ranked_n,
        "ranked_recall": {f"@{k}": round(r_rec[k] / ranked_n, 4) for k in ks} if ranked_n else {},
        "ranked_precision": {f"@{k}": round(r_prec[k] / ranked_n, 4) for k in ks} if ranked_n else {},
        "ranked_hit_rate": {
            f"@{k}": {"num": r_hit[k], "den": ranked_n, "rate": round(r_hit[k] / ranked_n, 4)} for k in ks
        }
        if ranked_n
        else {},
        "ranked_all_gold": {
            f"@{k}": {"num": r_all[k], "den": ranked_n, "rate": round(r_all[k] / ranked_n, 4)} for k in ks
        }
        if ranked_n
        else {},
        "ranked_mrr": round(r_mrr / ranked_n, 4) if ranked_n else None,
        "ranked_mrr20": round(r_mrr20 / ranked_n, 4) if ranked_n else None,
        "ranked_map": round(r_map / ranked_n, 4) if ranked_n else None,
        "ranked_map20": round(r_map20 / ranked_n, 4) if ranked_n else None,
        "ranked_ndcg": {f"@{k}": round(r_ndcg[k] / ranked_n, 4) for k in (5, 10, 20)} if ranked_n else {},
        "ranked_ctx_prec_ap": round(r_ctxp / ranked_n, 4) if ranked_n else None,
    }


def compute_sec150_offline_metrics(
    preds: list[dict[str, Any]],
    judgs: list[dict[str, Any]],
    scorecard: dict[str, Any],
    fb_by_id: dict[str, dict[str, Any]],
    *,
    c973_judgs_path: Path | None = DEFAULT_C973_JUDGMENTS,
) -> dict[str, Any]:
    """Compute all 51 offline metric items matching `.local/SEC150_OFFLINE_C3D3E76.json`."""
    n_cases = len(preds)
    j_by_id = {j["id"]: j for j in judgs}
    c973_j: dict[str, bool] | None = None
    if c973_judgs_path is not None and c973_judgs_path.is_file():
        c973_j = {
            j["id"]: bool(j["passed"])
            for j in map(json.loads, c973_judgs_path.read_text(encoding="utf-8").splitlines())
            if j["id"] in j_by_id
        }

    em_hits = 0
    f1s: list[float] = []
    qtype_tot: Counter[str] = Counter()
    qtype_pass: Counter[str] = Counter()
    num_tot = num_pass = qual_tot = qual_pass = 0
    any_cit = all_cit = prov_ok = cit_complete = 0
    cit_gold_micro = cit_tot_micro = 0
    cit_rec_m: list[float] = []
    cit_prec_m: list[float] = []
    claim_sup = claim_unsup = 0
    calc_tot = calc_pass = det_calc_tot = det_calc_pass = ms_tot = ms_pass = 0
    ver_tp = ver_fp = ver_fn = ver_tn = 0
    rec_cases = rec_pass = 0
    ref_inv = ref_ad = 0
    det_final_cnt = 0
    llm_free_pass = 0
    tool_calls: list[int] = []
    spy_calls: list[int] = []
    checked_pass = checked_tot = 0
    abstained_cnt = 0

    for p in preds:
        cid = p["id"]
        j = j_by_id[cid]
        fb = fb_by_id[cid]
        if _norm_squad(p.get("answer") or "") == _norm_squad(fb.get("answer") or ""):
            em_hits += 1
        f1s.append(_token_f1(p.get("answer") or "", fb.get("answer") or ""))
        qt = str(fb.get("question_type") or "unknown")
        qtype_tot[qt] += 1
        if j["passed"]:
            qtype_pass[qt] += 1

        v = j["verdict"]
        if v in {"grounded_exact", "grounded_rounding_or_format_equivalent", "numeric_mismatch"}:
            num_tot += 1
            if j["passed"]:
                num_pass += 1
        elif v in {"grounded_qualitative_verified", "polarity_mismatch"}:
            qual_tot += 1
            if j["passed"]:
                qual_pass += 1

        if j.get("provenance_ok"):
            prov_ok += 1
        if p.get("status") in {"ABSTAIN", "UNSUPPORTED"}:
            abstained_cnt += 1

        gold_pages = {
            (ev.get("doc_name"), int(ev["evidence_page_num"]) + 1)
            for ev in (fb.get("evidence") or ())
            if ev.get("doc_name") and ev.get("evidence_page_num") is not None
        }
        srcs = p.get("sources") or []
        cited_pages: set[tuple[str, int]] = set()
        for s in srcs:
            cit_tot_micro += 1
            doc, pg = s.get("document") or s.get("doc_name"), s.get("page")
            if isinstance(doc, str) and isinstance(pg, int):
                cited_pages.add((doc, pg))
                if (doc, pg) in gold_pages:
                    cit_gold_micro += 1
        if gold_pages:
            if gold_pages & cited_pages:
                any_cit += 1
            if gold_pages.issubset(cited_pages):
                all_cit += 1
            cit_rec_m.append(len(gold_pages & cited_pages) / len(gold_pages))
        if cited_pages:
            cit_prec_m.append(len(gold_pages & cited_pages) / len(cited_pages))

        cci = p.get("citation_coordinate_integrity") or {}
        chk = int(cci.get("checked") or 0)
        checked_tot += chk
        if j["passed"]:
            checked_pass += chk
        if chk > 0 and cci.get("reopened") == chk and cci.get("unresolved_reference_count", 0) == 0:
            cit_complete += 1

        for cl in (p.get("verification") or {}).get("claims") or ():
            if str(cl.get("status") or "").upper() == "SUPPORTED":
                claim_sup += 1
            else:
                claim_unsup += 1

        calcs = p.get("calculations") or []
        llm_c = int(p.get("llm_calls") or 0)
        if calcs:
            calc_tot += 1
            if j["passed"]:
                calc_pass += 1
            if llm_c == 0:
                det_calc_tot += 1
                if j["passed"]:
                    det_calc_pass += 1
            if len(calcs) >= 2 or any(c.get("depends_on_calculation_ids") for c in calcs):
                ms_tot += 1
                if j["passed"]:
                    ms_pass += 1

        is_ver = p.get("status") == "VERIFIED"
        if is_ver and j["passed"]:
            ver_tp += 1
        elif is_ver and not j["passed"]:
            ver_fp += 1
        elif not is_ver and j["passed"]:
            ver_fn += 1
        else:
            ver_tn += 1

        if llm_c == 0 and j["passed"]:
            llm_free_pass += 1

        er = (p.get("execution_trace") or {}).get("executed_reader")
        rd = p.get("refinement_diag")
        if isinstance(rd, dict) and rd.get("invoked"):
            ref_inv += 1
            if rd.get("adopted") or rd.get("a3_bypass_adopted"):
                ref_ad += 1
        if er not in {"evidence_gated_llm_reader", "evidence_grounded_refinement_unverified_a3"} and not (
            isinstance(rd, dict) and (rd.get("adopted") or rd.get("a3_bypass_adopted"))
        ):
            det_final_cnt += 1

        if int(p.get("recovery_passes") or 0) > 0:
            rec_cases += 1
            if j["passed"]:
                rec_pass += 1

        tool_calls.append(int((p.get("usage") or {}).get("tool_calls") or 0))
        rcalls = p.get("ranked_retrieval_calls") or []
        spy_calls.append(len(rcalls))

    ranking = compute_ranking_metrics_from_calls(preds, fb_by_id, calls_field="ranked_retrieval_calls")
    ranked_n = ranking["ranked_retrieval_n"]
    cb = scorecard["benchmark"]["combined_150"]
    tot_lat_s = sum(float(p["elapsed_ms"]) for p in preds) / 1000.0
    cost = float(cb["llm_cost_usd_total"])
    in_tok = int(cb["input_tokens_total"])
    out_tok = int(cb["output_tokens_total"])
    llm_calls = int(cb["llm_calls_total"])
    groq_cases = int(cb["groq_called_cases"])
    v2_pass = int(cb["grounded_v2_passed"])
    m6_pass = int(cb["m6_strict_passed"])
    released = sum(1 for p in preds if p.get("status") in {"VERIFIED", "PARTIAL"})
    wrong_rel = sum(
        1 for p in preds if p.get("status") in {"VERIFIED", "PARTIAL"} and not j_by_id[p["id"]]["passed"]
    )

    reg_block = None
    if c973_j:
        prior_passes = sum(c973_j.values())
        p2f = [cid for cid, ok in c973_j.items() if ok and not j_by_id[cid]["passed"]]
        f2p = [cid for cid, ok in c973_j.items() if not ok and j_by_id[cid]["passed"]]
        reg_block = {
            "pass_to_fail": len(p2f),
            "prior_passes": prior_passes,
            "rate": round(len(p2f) / prior_passes, 4) if prior_passes else None,
            "fixes": len(f2p),
        }

    return {
        "em": {"num": em_hits, "den": n_cases, "rate": round(em_hits / n_cases, 4) if n_cases else None},
        "answer_f1_mean": round(statistics.fmean(f1s), 4) if f1s else None,
        "answer_f1_median": round(statistics.median(f1s), 4) if f1s else None,
        "numeric_subscore": {"num": num_pass, "den": num_tot, "rate": round(num_pass / num_tot, 4) if num_tot else None},
        "qualitative_subscore": {"num": qual_pass, "den": qual_tot, "rate": round(qual_pass / qual_tot, 4) if qual_tot else None},
        "by_fb_question_type": {
            k: {"passed": qtype_pass[k], "total": qtype_tot[k], "rate": round(qtype_pass[k] / qtype_tot[k], 4)}
            for k in sorted(qtype_tot)
        },
        **ranking,
        "cited_any_gold": {"num": any_cit, "den": n_cases, "rate": round(any_cit / n_cases, 4) if n_cases else None},
        "cited_all_gold": {"num": all_cit, "den": n_cases, "rate": round(all_cit / n_cases, 4) if n_cases else None},
        "provenance_ok": {"num": prov_ok, "den": n_cases, "rate": round(prov_ok / n_cases, 4) if n_cases else None},
        "citation_support_precision": {
            "num": checked_pass,
            "den": checked_tot,
            "rate": round(checked_pass / checked_tot, 4) if checked_tot else None,
        },
        "citation_gold_page_micro": {
            "num": cit_gold_micro,
            "den": cit_tot_micro,
            "rate": round(cit_gold_micro / cit_tot_micro, 4) if cit_tot_micro else None,
        },
        "citation_recall_macro": round(statistics.fmean(cit_rec_m), 4) if cit_rec_m else None,
        "citation_precision_macro": round(statistics.fmean(cit_prec_m), 4) if cit_prec_m else None,
        "citation_completeness_cases": {
            "num": cit_complete,
            "den": n_cases,
            "rate": round(cit_complete / n_cases, 4) if n_cases else None,
        },
        "internal_claims_supported": {
            "num": claim_sup,
            "den": claim_sup + claim_unsup,
            "rate": round(claim_sup / (claim_sup + claim_unsup), 4) if (claim_sup + claim_unsup) else None,
        },
        "calc_accuracy": {"num": calc_pass, "den": calc_tot, "rate": round(calc_pass / calc_tot, 4) if calc_tot else None},
        "det_calc_accuracy": {
            "num": det_calc_pass,
            "den": det_calc_tot,
            "rate": round(det_calc_pass / det_calc_tot, 4) if det_calc_tot else None,
        },
        "multistep_accuracy": {"num": ms_pass, "den": ms_tot, "rate": round(ms_pass / ms_tot, 4) if ms_tot else None},
        "answer_coverage": {"num": released, "den": n_cases, "rate": round(released / n_cases, 4) if n_cases else None},
        "false_abstention": {
            "num": abstained_cnt,
            "den": n_cases,
            "rate": round(abstained_cnt / n_cases, 4) if n_cases else None,
        },
        "release_risk": {"num": wrong_rel, "den": released, "rate": round(wrong_rel / released, 4) if released else None},
        "regression_vs_c97344e": reg_block,
        "llm_free_cases": {
            "num": n_cases - groq_cases,
            "den": n_cases,
            "rate": round((n_cases - groq_cases) / n_cases, 4) if n_cases else None,
            "v2_pass": llm_free_pass,
        },
        "det_final_answer_cases": {
            "num": det_final_cnt,
            "den": n_cases,
            "rate": round(det_final_cnt / n_cases, 4) if n_cases else None,
        },
        "avg_tool_calls": round(statistics.fmean(tool_calls), 4) if tool_calls else None,
        "total_tool_calls": sum(tool_calls),
        "avg_ranked_retrieval_calls_all": round(statistics.fmean(spy_calls), 4) if spy_calls else None,
        "avg_ranked_retrieval_calls_on_ranked": round(sum(spy_calls) / ranked_n, 4) if ranked_n else None,
        "recovery_success": {
            "passed": rec_pass,
            "total": rec_cases,
            "rate": round(rec_pass / rec_cases, 4) if rec_cases else None,
        },
        "refinement_adoption": {"adopted": ref_ad, "invoked": ref_inv},
        "verification_vs_v2": {
            "tp": ver_tp,
            "fp": ver_fp,
            "fn": ver_fn,
            "tn": ver_tn,
            "acc": round((ver_tp + ver_tn) / n_cases, 4) if n_cases else None,
            "precision": round(ver_tp / (ver_tp + ver_fp), 4) if (ver_tp + ver_fp) else None,
        },
        "sequential_qps": round(n_cases / tot_lat_s, 4) if tot_lat_s else None,
        "cost_per_query": round(cost / n_cases, 6) if n_cases else None,
        "cost_per_v2_pass": round(cost / v2_pass, 6) if v2_pass else None,
        "cost_per_m6_pass": round(cost / m6_pass, 6) if m6_pass else None,
        "avg_llm_calls": round(llm_calls / n_cases, 4) if n_cases else None,
        "avg_in_tokens_all": round(in_tok / n_cases, 2) if n_cases else None,
        "avg_out_tokens_all": round(out_tok / n_cases, 2) if n_cases else None,
        "avg_tot_tokens_all": round((in_tok + out_tok) / n_cases, 2) if n_cases else None,
        "avg_tot_tokens_groq_case": round((in_tok + out_tok) / groq_cases, 2) if groq_cases else None,
    }


def _cache_miss(row: dict[str, Any]) -> bool:
    return row.get("measurement") == "UNMEASURED_CACHE_MISS"


def compare_variant_vs_a0(
    *,
    variant_name: str,
    a0_preds: list[dict[str, Any]],
    a0_judgs: list[dict[str, Any]],
    var_preds: list[dict[str, Any]],
    var_judgs: list[dict[str, Any]],
    eligible_ids: set[str],
    activated_ids: set[str],
) -> dict[str, Any]:
    """Paired case-ID comparison of a variant against A0 (full set + eligible subset)."""
    a0_p = {r["id"]: r for r in a0_preds}
    a0_j = {j["id"]: j for j in a0_judgs}
    v_p = {r["id"]: r for r in var_preds}
    v_j = {j["id"]: j for j in var_judgs}
    if not (a0_p.keys() == a0_j.keys() and v_p.keys() == v_j.keys() and v_p.keys() <= a0_p.keys()):
        raise ValueError("Each prediction needs a judgment and a matching A0 case.")
    common_ids = sorted(v_j)
    missed = {cid for cid in common_ids if _cache_miss(a0_p[cid]) or _cache_miss(v_p[cid])}
    m6_ok = {
        "grounded_correct",
        "exact_match",
        "rounding_equivalent",
        "grounded_exact",
        "grounded_rounding_or_format_equivalent",
    }

    def _subset_summary(ids: list[str]) -> dict[str, Any]:
        ids = [cid for cid in ids if cid not in missed]
        n = len(ids)
        if n == 0:
            return {
                "n": 0,
                "v2_passed": 0,
                "v2_rate": None,
                "a0_v2_passed": 0,
                "a0_v2_rate": None,
                "delta_v2_pp": None,
                "m6_passed": 0,
                "m6_rate": None,
                "delta_m6_pp": None,
                "fail_to_pass": [],
                "pass_to_fail": [],
                "verdict_changed": [],
                "answer_changed": [],
                "error_cases": 0,
                "provider_error_cases": 0,
                "abstentions": 0,
            }
        a0_v2 = sum(1 for cid in ids if a0_j[cid]["passed"])
        var_v2 = sum(1 for cid in ids if v_j[cid]["passed"])
        a0_m6 = sum(1 for cid in ids if a0_j[cid]["strict"] in m6_ok)
        var_m6 = sum(1 for cid in ids if v_j[cid]["strict"] in m6_ok)
        f2p = [cid for cid in ids if not a0_j[cid]["passed"] and v_j[cid]["passed"]]
        p2f = [cid for cid in ids if a0_j[cid]["passed"] and not v_j[cid]["passed"]]
        vchg = [cid for cid in ids if a0_j[cid]["verdict"] != v_j[cid]["verdict"]]
        achg = [cid for cid in ids if (a0_p[cid].get("answer") or "") != (v_p[cid].get("answer") or "")]
        errs = sum(1 for cid in ids if v_p[cid].get("runtime_error") or v_p[cid].get("measurement") == "ERROR")
        abst = sum(1 for cid in ids if v_p[cid].get("status") in {"ABSTAIN", "UNSUPPORTED"})
        return {
            "n": n,
            "v2_passed": var_v2,
            "v2_rate": round(var_v2 / n, 6),
            "a0_v2_passed": a0_v2,
            "a0_v2_rate": round(a0_v2 / n, 6),
            "delta_v2_pp": round(100.0 * (var_v2 - a0_v2) / n, 2),
            "m6_passed": var_m6,
            "m6_rate": round(var_m6 / n, 6),
            "delta_m6_pp": round(100.0 * (var_m6 - a0_m6) / n, 2),
            "fail_to_pass": f2p,
            "pass_to_fail": p2f,
            "verdict_changed": vchg,
            "answer_changed": achg,
            "error_cases": errs,
            "provider_error_cases": sum(bool(v_p[cid].get("llm_errors")) for cid in ids),
            "abstentions": abst,
        }

    elig_sorted = sorted(set(common_ids) & eligible_ids)
    act_sorted = sorted(set(common_ids) & activated_ids)
    status = "MEASURED"
    if variant_name != "A0" and not act_sorted:
        status = "N/A_NOT_ACTIVATED"
    elif missed:
        status = "PARTIAL_CACHE_COVERAGE" if len(missed) < len(common_ids) else "UNMEASURED"
    return {
        "variant": variant_name,
        "roster_count": len(common_ids),
        "unmeasured_pair_ids": sorted(missed),
        "eligible_count": len(elig_sorted),
        "activated_count": len(act_sorted),
        "causal_status": status,
        "full_set": _subset_summary(common_ids),
        "eligible_subset": _subset_summary(elig_sorted),
        "activated_subset": _subset_summary(act_sorted),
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
        raise RuntimeError("PostgreSQL password not found in env/.local/compose.env/.env")
    dsn = f"postgresql://filingscope:{pw}@127.0.0.1:5432/filingscope"
    return PostgresMetadataStore(dsn)


def _load_cross_encoder() -> Any:
    from sentence_transformers import CrossEncoder

    return CrossEncoder(
        CROSS_ENCODER_MODEL,
        revision=CROSS_ENCODER_REVISION,
        device="cpu",
        local_files_only=True,
    )


def _build_fresh_graph_from_cached_suite(
    suite_asset: dict[str, Any],
    *,
    pg_store: PostgresMetadataStore,
    docs_allowed: frozenset[str],
    retrieval_mode: str,
    reranker_probe: _InstrumentedCrossEncoder | None,
    pg_db_latencies_ms: list[float],
) -> tuple[SpecialistResearchGraph, _AblationSpyRetriever, Any]:
    """Instantiate a brand-new isolated Router, PostgresHybridRetriever, and SpecialistResearchGraph
    reusing only immutable read-only suite assets (pages, corpus_map, inventory, query-vector embedder)."""
    from src.agent.complexity_router import ComplexityRouter

    router = ComplexityRouter(suite_asset["corpus_map"])
    pg_r = PostgresHybridRetriever(
        store=pg_store,
        embedder=suite_asset["embedder"],
        reranker=reranker_probe,
        retrieval_mode=retrieval_mode,  # type: ignore[arg-type]
        pdf_pages=suite_asset["pages"],
        filing_inventory=suite_asset["inventory"],
        trusted_statement_documents=suite_asset["trusted_documents"],
        allowed_documents=docs_allowed,
        default_market="US_SEC",
    )
    orig_dense = pg_r._search_dense
    orig_fts = pg_r._search_fts

    spy_ref: list[_AblationSpyRetriever | None] = [None]

    def _t_dense(*a: Any, _fn: Any = orig_dense, **kw: Any) -> Any:
        t0 = time.perf_counter()
        try:
            return _fn(*a, **kw)
        finally:
            if not (spy_ref[0] is not None and spy_ref[0].capturing_pre_rerank):
                pg_db_latencies_ms.append(round((time.perf_counter() - t0) * 1000.0, 3))

    def _t_fts(*a: Any, _fn: Any = orig_fts, **kw: Any) -> Any:
        t0 = time.perf_counter()
        try:
            return _fn(*a, **kw)
        finally:
            if not (spy_ref[0] is not None and spy_ref[0].capturing_pre_rerank):
                pg_db_latencies_ms.append(round((time.perf_counter() - t0) * 1000.0, 3))

    pg_r._search_dense = _t_dense  # type: ignore[method-assign]
    pg_r._search_fts = _t_fts  # type: ignore[method-assign]
    spy = _AblationSpyRetriever(pg_r, reranker_probe=reranker_probe)
    spy_ref[0] = spy
    g = SpecialistResearchGraph(
        router=router,
        retriever=spy,
        ticker_by_company=dict(suite_asset["ticker_by_company"]),
    )
    return g, spy, suite_asset["pages"]


def run_variant(
    *,
    spec: VariantSpec,
    out_root: Path,
    pg_store: PostgresMetadataStore,
    sanitized_roster: list[dict[str, Any]],
    raw_all: list[dict[str, Any]],
    issuers_by_suite: dict[str, set[str]],
    docs_by_suite: dict[str, frozenset[str]],
    suite_packs: dict[str, Path],
    roster_sha: str,
    head_sha: str,
    provider_mode: str,
    budget_db: Path,
    approved_cap_usd: float,
    verified_prompt_cache: dict[str, dict[str, Any]],
    shared_cross_encoder: Any | None,
    suite_assets_cache: dict[str, dict[str, Any]] | None = None,
) -> dict[str, Any]:
    out_dir = out_root / spec.name
    out_dir.mkdir(parents=True, exist_ok=True)
    if DEFAULT_QV_CACHE.is_file() and not (out_dir / "dev-query-vectors.sqlite").is_file():
        shutil.copyfile(DEFAULT_QV_CACHE, out_dir / "dev-query-vectors.sqlite")

    policy = "financial-refinement-medium"
    script_sha = sha256_bytes(Path(__file__).read_bytes())

    manifest = {
        "schema_version": "fisco-pg-controlled-ablation-v1",
        "started_at": datetime.now(UTC).isoformat(),
        "variant": spec.name,
        "description": spec.description,
        "primary": spec.primary,
        "switches": {
            "retrieval_mode": spec.retrieval_mode,
            "reranker_on": spec.reranker_on,
            "reranker_model": CROSS_ENCODER_MODEL if spec.reranker_on else None,
            "reranker_revision": CROSS_ENCODER_REVISION if spec.reranker_on else None,
            "enable_offline_recovery": spec.enable_offline_recovery,
            "bypass_verification_gate_offline": spec.bypass_verification_gate_offline,
            "routing_policy": spec.routing_policy,
            "enable_llm_fallback": spec.enable_llm_fallback,
            "enable_financial_refinement": spec.enable_financial_refinement,
        },
        "candidate_sha": head_sha,
        "runner_sha256": script_sha,
        "provider_mode": provider_mode,
        "provider_policy": policy,
        "approved_cap_usd": approved_cap_usd if provider_mode == "hosted" else 0.0,
        "roster_count": len(sanitized_roster),
        "cohort_counts": dict(Counter(r["suite"] for r in sanitized_roster)),
        "roster_sha256": roster_sha,
        "grounded_v2_sha256": FROZEN_V2_SHA256,
        "frozen_m6_sha256": FROZEN_M6_SHA256,
        "postgres_pgvector": pg_store.has_pgvector(),
    }
    manifest_path = out_dir / "candidate-manifest.json"
    if manifest_path.is_file():
        previous = json.loads(manifest_path.read_text(encoding="utf-8"))
        for key in ("candidate_sha", "runner_sha256", "roster_sha256", "provider_mode", "switches"):
            if previous.get(key) != manifest[key]:
                raise ValueError(f"Changed {key} for {spec.name}. Use a fresh --out directory.")
    _write_frozen_jsonl(out_dir / "runtime-inputs.jsonl", sanitized_roster)
    manifest_path.write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")

    monitor = _ResourceMonitor()
    monitor.start()
    pg_db_latencies_ms: list[float] = []
    uncached_misses: list[dict[str, Any]] = []
    a3_diag_total: dict[str, Any] = {
        "verifier_node_calls": 0,
        "verifier_node_would_block": 0,
        "verifier_node_would_correct": 0,
        "refinement_gate_calls": 0,
        "refinement_gate_bypassed": 0,
    }

    pred_path = out_dir / "predictions.jsonl"
    sha_path = out_dir / "predictions.sha256"
    uncached_path = out_dir / "uncached_calls.jsonl"

    if pred_path.is_file() and sha_path.is_file():
        rows = [json.loads(ln) for ln in pred_path.read_text(encoding="utf-8").splitlines() if ln.strip()]
        pred_sha = sha_path.read_text(encoding="utf-8").strip().split()[0]
        assert sha256_bytes(pred_path.read_bytes()) == pred_sha and len(rows) == len(sanitized_roster)
        if uncached_path.is_file():
            uncached_misses = [
                json.loads(ln) for ln in uncached_path.read_text(encoding="utf-8").splitlines() if ln.strip()
            ]
    else:
        hosted_budget = (
            _open_budget(budget_db, policy=policy, cap_usd=Decimal(str(approved_cap_usd)))
            if provider_mode == "hosted"
            else None
        )
        graphs: dict[str, SpecialistResearchGraph] = {}
        spies: dict[str, _AblationSpyRetriever] = {}
        pages_map: dict[str, Any] = {}
        reranker_probes: dict[str, _InstrumentedCrossEncoder | None] = {}
        a3_diags_by_suite: dict[str, dict[str, Any]] = {}
        rows = []
        ns = f"pg-ablation-{spec.name}-{head_sha[:8]}"

        for idx, item in enumerate(sanitized_roster, 1):
            cid = item["case_id"]
            suite = item["suite"]
            question = item["question"]
            issuer = item["issuer"]
            ckpt_fp = sha256_bytes(
                json.dumps(
                    [head_sha, spec.name, manifest["switches"], roster_sha, suite, cid, question, issuer],
                    sort_keys=True,
                ).encode("utf-8")
            )
            ckpt = out_dir / "completed" / suite / f"{cid}.jsonl"
            if ckpt.is_file():
                row = json.loads(ckpt.read_text(encoding="utf-8"))
                if row.get("checkpoint_fingerprint") != ckpt_fp:
                    raise ValueError(f"Checkpoint mismatch for {spec.name}/{cid}")
                if row.get("uncached_llm_misses"):
                    uncached_misses.extend(row["uncached_llm_misses"])
                rows.append(row)
                continue

            if suite not in graphs:
                rr_probe = _InstrumentedCrossEncoder(shared_cross_encoder) if spec.reranker_on else None
                if suite_assets_cache is not None:
                    if suite not in suite_assets_cache:
                        base_g, base_pages = _dev_graph(out_root, issuers_by_suite[suite], pack=suite_packs[suite])
                        base_r = base_g.retriever
                        suite_assets_cache[suite] = {
                            "pages": base_pages,
                            "corpus_map": base_g.router.corpus_map,
                            "embedder": getattr(base_r, "embedder", None),
                            "inventory": getattr(base_r, "filing_inventory", None),
                            "trusted_documents": getattr(base_r, "trusted_statement_documents", frozenset()),
                            "ticker_by_company": dict(base_g.ticker_by_company),
                        }
                    g, spy, pages = _build_fresh_graph_from_cached_suite(
                        suite_assets_cache[suite],
                        pg_store=pg_store,
                        docs_allowed=docs_by_suite[suite],
                        retrieval_mode=spec.retrieval_mode,
                        reranker_probe=rr_probe,
                        pg_db_latencies_ms=pg_db_latencies_ms,
                    )
                else:
                    g, pages = _dev_graph(out_dir, issuers_by_suite[suite], pack=suite_packs[suite])
                    base_r = g.retriever
                    pg_r = PostgresHybridRetriever(
                        store=pg_store,
                        embedder=getattr(base_r, "embedder", None),
                        reranker=rr_probe,
                        retrieval_mode="hybrid",
                        pdf_pages=getattr(base_r, "pdf_pages", None),
                        filing_inventory=getattr(base_r, "filing_inventory", None),
                        trusted_statement_documents=getattr(base_r, "trusted_statement_documents", frozenset()),
                        allowed_documents=docs_by_suite[suite],
                        default_market="US_SEC",
                    )
                    orig_dense = pg_r._search_dense
                    orig_fts = pg_r._search_fts

                    def _t_dense(*a: Any, _fn: Any = orig_dense, **kw: Any) -> Any:
                        t0 = time.perf_counter()
                        try:
                            return _fn(*a, **kw)
                        finally:
                            pg_db_latencies_ms.append(round((time.perf_counter() - t0) * 1000.0, 3))

                    def _t_fts(*a: Any, _fn: Any = orig_fts, **kw: Any) -> Any:
                        t0 = time.perf_counter()
                        try:
                            return _fn(*a, **kw)
                        finally:
                            pg_db_latencies_ms.append(round((time.perf_counter() - t0) * 1000.0, 3))

                    pg_r._search_dense = _t_dense  # type: ignore[method-assign]
                    pg_r._search_fts = _t_fts  # type: ignore[method-assign]
                    spy = _AblationSpyRetriever(pg_r, reranker_probe=rr_probe)
                    g.retriever = spy

                if spec.bypass_verification_gate_offline:
                    a3_diags_by_suite[suite] = _install_a3_offline_verification_bypass(g)
                if spec.routing_policy == "fixed_fast":
                    _install_fixed_fast_router(g)

                graphs[suite] = g
                spies[suite] = spy
                pages_map[suite] = pages
                reranker_probes[suite] = rr_probe

            g = graphs[suite]
            spy = spies[suite]
            pages = pages_map[suite]
            rr_probe = reranker_probes[suite]
            spy.reset_trace()

            g.enable_offline_recovery = spec.enable_offline_recovery
            g.enable_llm_fallback = spec.enable_llm_fallback
            g.enable_financial_refinement = spec.enable_financial_refinement
            g.force_financial_refinement = False
            g._last_refinement_diag = None

            hosted_call = (
                hosted_budget.callable("generator", f"{ns}/{suite}/{cid}", reasoning_effort=GROQ_REASONING_EFFORT)
                if hosted_budget is not None
                else None
            )
            call_stats = {
                "calls": 0,
                "fresh_calls": 0,
                "cache_hits": 0,
                "prompt_tokens": 0,
                "completion_tokens": 0,
                "cost_usd_actual": 0.0,
                "cost_usd_cached_equiv": 0.0,
            }
            gen_latencies_ms: list[float] = []
            model_inputs: list[dict[str, Any]] = []
            raw_llm_responses: list[str] = []
            llm_errors: list[str] = []
            case_uncached: list[dict[str, Any]] = []

            def _propose(system: str, user: str) -> str:
                model_inputs.append(
                    {
                        "call_index": len(model_inputs) + 1,
                        "model_id": GROQ_MODEL_ID,
                        "system_prompt": system,
                        "user_prompt": user,
                    }
                )
                pkey = _prompt_cache_key(
                    model_id=GROQ_MODEL_ID,
                    reasoning_effort=GROQ_REASONING_EFFORT,
                    temperature=0.0,
                    json_object=True,
                    max_output_tokens=3072,
                    system=system,
                    user=user,
                )
                cached = verified_prompt_cache.get(pkey)
                if cached is not None:
                    call_stats["calls"] += 1
                    call_stats["cache_hits"] += 1
                    call_stats["prompt_tokens"] += int(cached["prompt_tokens"])
                    call_stats["completion_tokens"] += int(cached["completion_tokens"])
                    call_stats["cost_usd_cached_equiv"] += float(cached["cost_usd"])
                    raw_llm_responses.append(str(cached["content"]))
                    _propose.last_usage = {
                        "prompt_tokens": cached["prompt_tokens"],
                        "completion_tokens": cached["completion_tokens"],
                        "cache_hit": True,
                        "cost_usd": cached["cost_usd"],
                    }
                    return str(cached["content"])

                if provider_mode == "cache-only" or hosted_call is None:
                    est_in = max(1, (len(system) + len(user)) // 4)
                    est_out = 1300
                    est_usd = round((est_in * GROQ_RATE_IN_PER_M + est_out * GROQ_RATE_OUT_PER_M) / 1_000_000.0, 6)
                    miss = {
                        "variant": spec.name,
                        "case_id": cid,
                        "suite": suite,
                        "call_index": len(model_inputs),
                        "prompt_cache_key": pkey,
                        "est_input_tokens": est_in,
                        "est_output_tokens": est_out,
                        "est_cost_usd": est_usd,
                    }
                    case_uncached.append(miss)
                    uncached_misses.append(miss)
                    llm_errors.append("cache_miss_blocked_in_offline_mode")
                    raise CacheMissBlockedError(f"Cache miss on {spec.name}/{cid} (est ${est_usd:.6f})")

                before_micros = int(hosted_budget.report().get("charged_micros") or 0)
                gt0 = time.perf_counter()
                try:
                    resp = hosted_call(system, user)
                    gen_latencies_ms.append(round((time.perf_counter() - gt0) * 1000.0, 2))
                    after_micros = int(hosted_budget.report().get("charged_micros") or 0)
                    usage = hosted_call.last_usage or {}
                    call_stats["calls"] += 1
                    call_stats["prompt_tokens"] += int(usage.get("prompt_tokens") or 0)
                    call_stats["completion_tokens"] += int(usage.get("completion_tokens") or 0)
                    delta_usd = max(0, after_micros - before_micros) / 1_000_000.0
                    eff_usd = delta_usd if delta_usd > 0 else float(usage.get("cost_usd") or 0.0)
                    if usage.get("cache_hit"):
                        call_stats["cache_hits"] += 1
                        call_stats["cost_usd_cached_equiv"] += eff_usd
                    else:
                        call_stats["fresh_calls"] += 1
                        call_stats["cost_usd_actual"] += eff_usd
                    raw_llm_responses.append(resp)
                    _propose.last_usage = usage
                    return resp
                except Exception as exc:
                    llm_errors.append(f"{type(exc).__name__}: {exc}")
                    raise

            _propose.model_id = GROQ_MODEL_ID
            _propose.last_usage = {}
            g.llm_proposer = _propose

            collected_stages: list[dict[str, Any]] = []

            def _on_stage(st: Any) -> None:
                dt = round((st.end_time - st.start_time).total_seconds() * 1000.0, 3)
                collected_stages.append(
                    {
                        "stage": str(st.stage),
                        "duration_ms": dt,
                        "status": str(st.status),
                        "failure_reason": str(st.failure_reason) if st.failure_reason else None,
                        "tool_calls": int(st.tool_calls or 0),
                        "retrieval_calls": int(st.retrieval_calls or 0),
                        "llm_calls": int(st.llm_calls or 0),
                    }
                )

            req_mode = "research" if spec.routing_policy == "fixed_research" else "auto"
            t0 = time.perf_counter()
            runtime_err: str | None = None
            execution = None
            try:
                execution = answer_question(
                    g,
                    question,
                    mode=req_mode,
                    issuer_context=issuer,
                    request_id=f"ablation-{spec.name}-{suite}-{cid}",
                    on_stage_trace=_on_stage,
                )
            except Exception as exc:
                runtime_err = f"{type(exc).__name__}: {exc}"
            elapsed_ms = round(max(0.0, (time.perf_counter() - t0) * 1000.0 - spy.pre_capture_overhead_ms), 2)

            stage_records: list[dict[str, Any]] = []
            if execution is not None and getattr(execution, "stage_traces", None):
                for st in execution.stage_traces:
                    dt = round((st.end_time - st.start_time).total_seconds() * 1000.0, 3)
                    stage_records.append(
                        {
                            "stage": str(st.stage),
                            "duration_ms": dt,
                            "status": str(st.status),
                            "failure_reason": str(st.failure_reason) if st.failure_reason else None,
                            "tool_calls": int(st.tool_calls or 0),
                            "retrieval_calls": int(st.retrieval_calls or 0),
                            "llm_calls": int(st.llm_calls or 0),
                        }
                    )
            elif collected_stages:
                stage_records = collected_stages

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
                unavail = list(hosted_call.unavailable) if hosted_call is not None else []
                if case_uncached:
                    unavail.append("cache_miss_blocked_in_offline_mode")
                missing_inf = bool(case_uncached)
                meas = "UNMEASURED_CACHE_MISS" if missing_inf else "EXECUTED"
                rec_passes = execution.recovery_passes
            else:
                plan = compile_financial_question_plan(question, issuer_context=issuer)
                tc_audit = None
                unavail = [runtime_err] if runtime_err else []
                meas = "UNMEASURED_CACHE_MISS" if case_uncached else "ERROR"
                rec_passes = 0
                row = {
                    "answer": "",
                    "status": "ERROR",
                    "sources": [],
                    "calculations": [],
                    "verification": {"disposition": "ERROR", "claims": [], "reason_codes": [runtime_err or "runtime_error"]},
                    "citation_coordinate_integrity": {
                        "checked": 0,
                        "reopened": 0,
                        "raw_span_reopened": 0,
                        "normalized_valid": 0,
                        "valid_calculation_dependencies": 0,
                        "authorized_question_constants": 0,
                        "missing_source_ids": [],
                        "unresolved_reference_count": 0,
                        "reopening_rate": None,
                        "reopening_status": "NOT_APPLICABLE",
                        "semantic_citation_support": None,
                        "failures": [],
                        "lineage": [],
                    },
                }

            row.update(
                id=cid,
                suite=suite,
                question=question,
                issuer=issuer,
                variant=spec.name,
                candidate_sha=head_sha,
                provider_policy=policy,
                compiled_operation=plan.operation,
                compiled_periods=list(plan.periods),
                task_complete=bool(tc_audit.complete) if tc_audit is not None else False,
                task_missing_outputs=list(tc_audit.missing_outputs) if tc_audit is not None else [],
                ranked_retrieval_calls=list(spy.calls),
                pre_rerank_retrieval_calls=list(spy.pre_rerank_calls),
                ablation_telemetry={
                    "rerank_eligible_calls": spy.rerank_eligible_calls,
                    "rerank_activated_calls": spy.rerank_activated_calls,
                    "rerank_pairs_scored": rr_probe.pairs_scored if rr_probe is not None else 0,
                    "rerank_latencies_ms": list(rr_probe.latencies_ms) if rr_probe is not None else [],
                },
                profile_telemetry={
                    "stage_traces": stage_records,
                    "retrieval_call_latencies_ms": list(spy.call_latencies_ms),
                    "retrieval_total_ms": round(sum(spy.call_latencies_ms), 3),
                    "generation_latencies_ms": list(gen_latencies_ms),
                    "generation_total_ms": round(sum(gen_latencies_ms), 2),
                    "embed_cache_hits": spy.embed_cache_hits,
                    "embed_cache_misses": spy.embed_cache_misses,
                },
                model_input_contexts=model_inputs,
                llm_errors=llm_errors,
                uncached_llm_misses=case_uncached,
                runtime_error=runtime_err,
                recovery_passes=rec_passes,
                measurement=meas,
                inference_unavailable=unavail,
                llm_calls=call_stats["calls"],
                llm_fresh_calls=call_stats["fresh_calls"],
                llm_cache_hits=call_stats["cache_hits"],
                input_tokens=call_stats["prompt_tokens"],
                output_tokens=call_stats["completion_tokens"],
                llm_cost_usd=round(call_stats["cost_usd_actual"] + call_stats["cost_usd_cached_equiv"], 6),
                llm_cost_usd_actual=round(call_stats["cost_usd_actual"], 6),
                llm_cost_usd_cached_equiv=round(call_stats["cost_usd_cached_equiv"], 6),
                refinement_diag=getattr(g, "_last_refinement_diag", None),
                checkpoint_fingerprint=ckpt_fp,
                elapsed_ms=elapsed_ms,
            )

            if spec.bypass_verification_gate_offline:
                _apply_a3_unverified_refinement_bypass(row, raw_llm_responses, a3_diag_total)

            row["integrity_errors"] = integrity_errors(row)

            # Do NOT freeze/checkpoint an unmeasured cache-miss row if we plan to resume in hosted mode later
            if not case_uncached or provider_mode == "cache-only":
                ckpt.parent.mkdir(parents=True, exist_ok=True)
                write_rows(ckpt, (row,))
            rows.append(row)
            if idx % 25 == 0 or idx == len(sanitized_roster):
                print(
                    f"[{spec.name}] {idx:03d}/{len(sanitized_roster)} | last={cid} status={row['status']} "
                    f"llm={call_stats['calls']} (hit={call_stats['cache_hits']}, miss={len(case_uncached)}) ({elapsed_ms}ms)",
                    flush=True,
                )

        for d in a3_diags_by_suite.values():
            a3_diag_total["verifier_node_calls"] += d["verifier_node_calls"]
            a3_diag_total["verifier_node_would_block"] += d["verifier_node_would_block"]
            a3_diag_total["verifier_node_would_correct"] += d["verifier_node_would_correct"]

        if uncached_misses:
            write_rows(uncached_path, uncached_misses)

        # Only freeze predictions.jsonl + predictions.sha256 if all cases executed without cache-miss blocks
        pred_sha = _write_frozen_jsonl(pred_path, rows)

    resource_summary = monitor.stop()
    labels = {r["financebench_id"]: r for r in raw_all}
    judgments, _ = _score_frozen_predictions(rows=rows, pred_sha=pred_sha, labels=labels, suite_packs=suite_packs)
    _write_frozen_jsonl(out_dir / "judgments.jsonl", judgments)

    # Aggregate scorecard
    stage_durations: dict[str, list[float]] = defaultdict(list)
    stage_statuses: dict[str, Counter[str]] = defaultdict(Counter)
    all_ret_call_ms: list[float] = []
    all_gen_call_ms: list[float] = []
    all_rerank_ms: list[float] = []
    ret_ok = ret_total = 0
    for r in rows:
        pt = r.get("profile_telemetry") or {}
        for st in pt.get("stage_traces") or ():
            stage_durations[st["stage"]].append(float(st["duration_ms"]))
            stage_statuses[st["stage"]][st["status"]] += 1
        all_ret_call_ms.extend(float(x) for x in (pt.get("retrieval_call_latencies_ms") or ()))
        all_gen_call_ms.extend(float(x) for x in (pt.get("generation_latencies_ms") or ()))
        at = r.get("ablation_telemetry") or {}
        all_rerank_ms.extend(float(x) for x in (at.get("rerank_latencies_ms") or ()))
        for rc in r.get("ranked_retrieval_calls") or ():
            ret_total += 1
            if rc.get("ok", True):
                ret_ok += 1

    ret_evals = []
    for r in rows:
        ev_res = _eval_retrieval_gold(r.get("ranked_retrieval_calls") or [], labels[r["id"]].get("evidence") or [])
        if ev_res is not None:
            ret_evals.append({"id": r["id"], "suite": r["suite"], **ev_res})

    all_lat = [float(r["elapsed_ms"]) for r in rows]
    local_lat = [float(r["elapsed_ms"]) for r in rows if int(r.get("llm_calls") or 0) == 0]
    groq_lat = [float(r["elapsed_ms"]) for r in rows if int(r.get("llm_calls") or 0) > 0]

    def _cohort_block(sub_j: list[dict[str, Any]], sub_r: list[dict[str, Any]]) -> dict[str, Any]:
        roster_count = len(sub_r)
        sub_r = [r for r in sub_r if not _cache_miss(r)]
        scored_ids = {r["id"] for r in sub_r}
        sub_j = [j for j in sub_j if j["id"] in scored_ids]
        n = len(sub_j)
        v2_p = sum(1 for j in sub_j if j["passed"])
        m6_ok = {
            "grounded_correct",
            "exact_match",
            "rounding_equivalent",
            "grounded_exact",
            "grounded_rounding_or_format_equivalent",
        }
        m6_p = sum(1 for j in sub_j if j["strict"] in m6_ok)
        ver_p = sum(1 for j in sub_j if j["status"] == "VERIFIED")
        return {
            "total": n,
            "executed": sum(1 for j in sub_j if j["measurement"] == "EXECUTED"),
            "roster_count": roster_count,
            "unmeasured_cache_miss": roster_count - n,
            "grounded_v2_passed": v2_p,
            "grounded_v2_rate": round(v2_p / n, 6) if n else None,
            "m6_strict_passed": m6_p,
            "m6_strict_rate": round(m6_p / n, 6) if n else None,
            "internal_verified": ver_p,
            "internal_verified_rate": round(ver_p / n, 6) if n else None,
            "task_complete": sum(1 for r in sub_r if r.get("task_complete") is True),
            "groq_called_cases": sum(1 for r in sub_r if int(r.get("llm_calls") or 0) > 0),
            "llm_calls_total": sum(int(r.get("llm_calls") or 0) for r in sub_r),
            "llm_fresh_calls_total": sum(int(r.get("llm_fresh_calls") or 0) for r in sub_r),
            "llm_cache_hits_total": sum(int(r.get("llm_cache_hits") or 0) for r in sub_r),
            "input_tokens_total": sum(int(r.get("input_tokens") or 0) for r in sub_r),
            "output_tokens_total": sum(int(r.get("output_tokens") or 0) for r in sub_r),
            "llm_cost_usd_total": round(sum(float(r.get("llm_cost_usd") or 0.0) for r in sub_r), 6),
            "llm_cost_usd_actual": round(sum(float(r.get("llm_cost_usd_actual") or 0.0) for r in sub_r), 6),
            "llm_cost_usd_cached_equiv": round(sum(float(r.get("llm_cost_usd_cached_equiv") or 0.0) for r in sub_r), 6),
        }

    scored_rows = [r for r in rows if not _cache_miss(r)]
    scored_ids = {r["id"] for r in scored_rows}
    scored_judgments = [j for j in judgments if j["id"] in scored_ids]
    scorecard = {
        "schema_version": "fisco-pg-ablation-scorecard-v2",
        "generated_at": datetime.now(UTC).isoformat(),
        "variant": spec.name,
        "description": spec.description,
        "candidate_sha": head_sha,
        "predictions_sha256": pred_sha,
        "provider_mode": provider_mode,
        "uncached_miss_count": len(uncached_misses),
        "uncached_est_cost_usd": round(sum(float(m.get("est_cost_usd") or 0.0) for m in uncached_misses), 6),
        "benchmark": {
            "combined_150": _cohort_block(judgments, rows),
            "dev60": _cohort_block([j for j in judgments if j["suite"] == DEV], [r for r in rows if r["suite"] == DEV]),
            "val45": _cohort_block([j for j in judgments if j["suite"] == VAL], [r for r in rows if r["suite"] == VAL]),
            "former_holdout_45": _cohort_block(
                [j for j in judgments if j["suite"] == HOLD], [r for r in rows if r["suite"] == HOLD]
            ),
            "verdicts": dict(Counter(j["verdict"] for j in scored_judgments)),
        },
        "evidence_and_retrieval": {
            "citation_integrity": aggregate_citation_integrity(rows),
            "ranked_retrieval_measured_cases": len(ret_evals),
            "ranked_retrieval_total_cases": len(rows),
            **{
                f"any_gold@{k}": {"numerator": sum(1 for x in ret_evals if x[f"any_gold@{k}"]), "denominator": len(ret_evals)}
                for k in (1, 3, 5, 10, 20)
            },
            **{
                f"all_gold@{k}": {"numerator": sum(1 for x in ret_evals if x[f"all_gold@{k}"]), "denominator": len(ret_evals)}
                for k in (1, 3, 5, 10, 20)
            },
            "pre_rerank_ranking": (
                compute_ranking_metrics_from_calls(rows, labels, calls_field="pre_rerank_retrieval_calls")
                if spec.reranker_on
                else None
            ),
            "rerank_latency_ms": _lat_block(all_rerank_ms) if spec.reranker_on else None,
            "rerank_total_pairs": sum(int((r.get("ablation_telemetry") or {}).get("rerank_pairs_scored") or 0) for r in rows),
        },
        "operations": {
            "execution_coverage": {"numerator": sum(1 for r in rows if r["measurement"] == "EXECUTED"), "denominator": len(rows)},
            "llm_error_cases": sum(1 for r in rows if r.get("llm_errors")),
            "runtime_error_cases": sum(1 for r in rows if r.get("runtime_error")),
            "integrity_error_cases": sum(1 for r in rows if r.get("integrity_errors")),
            "latency_all_ms": _lat_block(all_lat),
            "latency_local_only_ms": _lat_block(local_lat),
            "latency_groq_assisted_ms": _lat_block(groq_lat),
            "generation_call_latency_ms": _lat_block(all_gen_call_ms),
            "retrieval_call_latency_ms": _lat_block(all_ret_call_ms),
            "postgres_db_query_latency_ms": _lat_block(pg_db_latencies_ms),
            "retrieval_backend": (
                f"postgres_pgvector_{spec.retrieval_mode}+rerank"
                if spec.reranker_on
                else f"postgres_pgvector_{spec.retrieval_mode}"
            ),
            "retrieval_call_success": {"ok": ret_ok, "total": ret_total},
            "stage_latencies_ms": {k: _lat_block(v) for k, v in sorted(stage_durations.items())},
            "stage_statuses": {k: dict(v) for k, v in sorted(stage_statuses.items())},
            "a3_verification_gate_diag": a3_diag_total if spec.bypass_verification_gate_offline else None,
            "resource_monitor": resource_summary,
        },
    }
    offline_metrics = compute_sec150_offline_metrics(scored_rows, scored_judgments, scorecard, labels)
    scorecard["offline"] = offline_metrics
    (out_dir / "scorecard.json").write_text(json.dumps(scorecard, indent=2) + "\n", encoding="utf-8")

    cb = scorecard["benchmark"]["combined_150"]
    print(
        f"[{spec.name} DONE] V2={cb['grounded_v2_passed']}/{cb['total']} | M6={cb['m6_strict_passed']}/{cb['total']} "
        f"| LLM={cb['llm_calls_total']} (hits={cb['llm_cache_hits_total']}, fresh={cb['llm_fresh_calls_total']}, "
        f"blocked_misses={len(uncached_misses)}) | p50={scorecard['operations']['latency_all_ms']['p50']}ms "
        f"| p95={scorecard['operations']['latency_all_ms']['p95']}ms",
        flush=True,
    )
    return {"scorecard": scorecard, "rows": rows, "judgments": judgments, "uncached_misses": uncached_misses}


def determine_eligible_and_activated(
    spec: VariantSpec,
    a0_rows: list[dict[str, Any]],
    var_rows: list[dict[str, Any]],
) -> tuple[set[str], set[str]]:
    """Compute pre-specified eligible case IDs and actually activated case IDs per variant."""
    a0_by_id = {r["id"]: r for r in a0_rows}
    v_by_id = {r["id"]: r for r in var_rows}
    all_ids = set(v_by_id)

    if spec.name == "A0":
        return all_ids, all_ids

    if spec.name in {"A1_dense", "A1_fts"}:
        eligible = {cid for cid, r in a0_by_id.items() if len(r.get("ranked_retrieval_calls") or []) > 0} | {
            cid for cid, r in v_by_id.items() if len(r.get("ranked_retrieval_calls") or []) > 0
        }
        activated = {cid for cid, r in v_by_id.items() if len(r.get("ranked_retrieval_calls") or []) > 0}
        return eligible, activated

    if spec.name == "A1":
        eligible = {
            cid for cid, r in v_by_id.items() if int((r.get("ablation_telemetry") or {}).get("rerank_eligible_calls") or 0) > 0
        } | {cid for cid, r in a0_by_id.items() if len(r.get("ranked_retrieval_calls") or []) > 0}
        activated = {
            cid for cid, r in v_by_id.items() if int((r.get("ablation_telemetry") or {}).get("rerank_activated_calls") or 0) > 0
        }
        return eligible, activated

    if spec.name == "A2":
        eligible = {cid for cid, r in a0_by_id.items() if int(r.get("recovery_passes") or 0) > 0}
        activated = set(eligible)
        return eligible, activated

    if spec.name == "A3":
        eligible = {
            cid
            for cid, r in a0_by_id.items()
            if any(
                s["stage"] == "claim_verifier"
                for s in (r.get("profile_telemetry") or {}).get("stage_traces") or []
            )
            or (isinstance(r.get("refinement_diag"), dict) and r["refinement_diag"].get("invoked"))
            or (r.get("execution_trace") or {}).get("executed_reader") == "evidence_gated_llm_reader"
        }
        activated = {
            cid
            for cid, r in v_by_id.items()
            if any(
                "a3_verification_gate_bypassed_offline" in str(rc)
                for rc in ((r.get("verification") or {}).get("reason_codes") or [])
            )
            or (isinstance(r.get("refinement_diag"), dict) and r["refinement_diag"].get("a3_bypass_adopted"))
        }
        return eligible, activated

    if spec.name == "A4":
        # Eligible: cases whose initial ComplexityRouter route was FAST (switched to RESEARCH);
        # Activated: FAST cases that actually executed through LangGraph SpecialistResearchGraph
        eligible = {
            cid for cid, r in a0_by_id.items() if (r.get("execution_trace") or {}).get("initial_route") == "FAST"
        }
        activated = {
            cid
            for cid, r in a0_by_id.items()
            if (r.get("execution_trace") or {}).get("initial_route") == "FAST"
            and any(
                s["stage"] in {"direct_sources", "filing_worker", "claim_verifier"}
                for s in (r.get("profile_telemetry") or {}).get("stage_traces") or []
            )
        }
        return eligible, activated

    if spec.name == "A4_fixed_fast":
        eligible = {
            cid for cid, r in a0_by_id.items() if (r.get("execution_trace") or {}).get("initial_route") == "RESEARCH"
        }
        activated = {
            cid
            for cid, r in a0_by_id.items()
            if (r.get("execution_trace") or {}).get("initial_route") == "RESEARCH"
            and any(
                s["stage"] in {"supervisor", "parallel_filing_worker", "claim_verifier"}
                for s in (r.get("profile_telemetry") or {}).get("stage_traces") or []
            )
        }
        return eligible, activated

    # Auxiliary diagnostics (A2_diag_*)
    eligible = {cid for cid, r in a0_by_id.items() if int(r.get("llm_calls") or 0) > 0}
    activated = {
        cid
        for cid in all_ids
        if int(v_by_id[cid].get("recovery_passes") or 0) > 0
        or (a0_by_id[cid].get("answer") or "") != (v_by_id[cid].get("answer") or "")
    }
    return eligible, activated


def main() -> None:
    parser = argparse.ArgumentParser(description="Controlled PostgreSQL 17 Ablation Study on SEC150")
    parser.add_argument("--out", type=Path, required=True, help="Isolated output directory under .local/")
    parser.add_argument(
        "--variants",
        nargs="+",
        default=list(VARIANTS),
        choices=list(VARIANTS.keys()),
    )
    parser.add_argument("--provider-mode", choices=["cache-only", "hosted"], default="cache-only")
    parser.add_argument("--budget-db", type=Path, default=None)
    parser.add_argument("--approved-cap-usd", type=float, default=0.0)
    parser.add_argument("--limit-dev", type=int, default=None, help="Smoke-test on first N Dev60 cases only")
    parser.add_argument("--case-ids", nargs="*", default=None, help="Run specific case IDs for targeted switch tests")
    args = parser.parse_args()

    if args.provider_mode == "hosted" and args.approved_cap_usd <= 0:
        raise ValueError("Hosted mode requires an explicit positive --approved-cap-usd approved by the user.")

    head_sha = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=str(REPO), text=True).strip()
    scorers = verify_frozen_scorers()
    assert scorers["v2_grader_sha256"] == FROZEN_V2_SHA256
    assert scorers["m6_grader_sha256"] == FROZEN_M6_SHA256

    raw_all = [
        json.loads(ln)
        for ln in pack.FINANCEBENCH_SOURCE_PATH.read_text(encoding="utf-8").splitlines()
        if ln.strip()
    ]
    assert len(raw_all) == 150
    split_by_co = build_company_splits(raw_all)
    suite_of_split = {"development": DEV, "validation": VAL, "held_out": HOLD}
    issuers_by_suite = {
        DEV: {r["company"] for r in raw_all if split_by_co[r["company"]] == "development"},
        VAL: {r["company"] for r in raw_all if split_by_co[r["company"]] == "validation"},
        HOLD: {r["company"] for r in raw_all if split_by_co[r["company"]] == "held_out"},
    }
    docs_by_suite = {
        DEV: frozenset(r["doc_name"] for r in raw_all if split_by_co[r["company"]] == "development"),
        VAL: frozenset(r["doc_name"] for r in raw_all if split_by_co[r["company"]] == "validation"),
        HOLD: frozenset(r["doc_name"] for r in raw_all if split_by_co[r["company"]] == "held_out"),
    }
    suite_packs = {DEV: pack.DEV_PACK, VAL: VALIDATION, HOLD: HOLD_CORPUS}

    sanitized_roster = [
        {
            "case_id": r["financebench_id"],
            "suite": suite_of_split[split_by_co[r["company"]]],
            "question": r["question"],
            "issuer": r["company"],
        }
        for r in raw_all
    ]
    if args.case_ids:
        wanted = set(args.case_ids)
        sanitized_roster = [r for r in sanitized_roster if r["case_id"] in wanted]
    elif args.limit_dev is not None:
        sanitized_roster = [r for r in sanitized_roster if r["suite"] == DEV][: args.limit_dev]

    args.out.mkdir(parents=True, exist_ok=True)
    roster_sha = _write_frozen_jsonl(args.out / "runtime-inputs.jsonl", sanitized_roster)
    budget_db = args.budget_db or (args.out / "ablation-shared-budget.sqlite")

    pg_store = _connect_postgres()
    print(f"[PG ABLATION] PostgreSQL 17 pgvector={pg_store.has_pgvector()} | cases={len(sanitized_roster)} | mode={args.provider_mode}", flush=True)

    verified_cache = load_verified_prompt_cache()
    print(f"[PG ABLATION] Loaded {len(verified_cache)} verified A0 prompt-cache entries (read-only).", flush=True)

    shared_ce = _load_cross_encoder() if any(VARIANTS[v].reranker_on for v in args.variants) else None
    if DEFAULT_QV_CACHE.is_file() and not (args.out / "dev-query-vectors.sqlite").is_file():
        shutil.copyfile(DEFAULT_QV_CACHE, args.out / "dev-query-vectors.sqlite")
    suite_assets_cache: dict[str, dict[str, Any]] = {}
    results: dict[str, dict[str, Any]] = {}
    for vname in args.variants:
        spec = VARIANTS[vname]
        results[vname] = run_variant(
            spec=spec,
            out_root=args.out,
            pg_store=pg_store,
            sanitized_roster=sanitized_roster,
            raw_all=raw_all,
            issuers_by_suite=issuers_by_suite,
            docs_by_suite=docs_by_suite,
            suite_packs=suite_packs,
            roster_sha=roster_sha,
            head_sha=head_sha,
            provider_mode=args.provider_mode,
            budget_db=budget_db,
            approved_cap_usd=args.approved_cap_usd,
            verified_prompt_cache=verified_cache,
            shared_cross_encoder=shared_ce,
            suite_assets_cache=suite_assets_cache,
        )

    # Load A0 reference (either just run, or historical c3d3e76 if A0 wasn't in --variants)
    if "A0" in results:
        a0_rows = results["A0"]["rows"]
        a0_judgs = results["A0"]["judgments"]
    else:
        a0_rows = [json.loads(ln) for ln in (DEFAULT_A0_REF_DIR / "predictions.jsonl").read_text(encoding="utf-8").splitlines() if ln.strip()]
        a0_judgs = [json.loads(ln) for ln in (DEFAULT_A0_REF_DIR / "judgments.jsonl").read_text(encoding="utf-8").splitlines() if ln.strip()]

    comparisons: dict[str, Any] = {}
    total_uncached_calls = 0
    total_uncached_est_usd = 0.0
    for vname, res in results.items():
        spec = VARIANTS[vname]
        elig, act = determine_eligible_and_activated(spec, a0_rows, res["rows"])
        comp = compare_variant_vs_a0(
            variant_name=vname,
            a0_preds=a0_rows,
            a0_judgs=a0_judgs,
            var_preds=res["rows"],
            var_judgs=res["judgments"],
            eligible_ids=elig,
            activated_ids=act,
        )
        comp["uncached_miss_count"] = len(res["uncached_misses"])
        comp["uncached_est_cost_usd"] = round(sum(float(m.get("est_cost_usd") or 0.0) for m in res["uncached_misses"]), 6)
        total_uncached_calls += comp["uncached_miss_count"]
        total_uncached_est_usd += comp["uncached_est_cost_usd"]
        comparisons[vname] = comp

    summary = {
        "schema_version": "fisco-pg-ablation-summary-v2",
        "generated_at": datetime.now(UTC).isoformat(),
        "candidate_sha": head_sha,
        "provider_mode": args.provider_mode,
        "roster_count": len(sanitized_roster),
        "roster_sha256": roster_sha,
        "total_uncached_calls": total_uncached_calls,
        "total_uncached_est_cost_usd": round(total_uncached_est_usd, 6),
        "comparisons": comparisons,
        "scorecards": {k: v["scorecard"] for k, v in results.items()},
    }
    summary_path = args.out / "ablation-summary.json"
    summary_path.write_text(json.dumps(summary, indent=2) + "\n", encoding="utf-8")
    print(f"\n[PG ABLATION COMPLETE] Summary written -> {summary_path}", flush=True)
    print(f"Total uncached API calls needed across selected variants: {total_uncached_calls} (est ${total_uncached_est_usd:.4f})", flush=True)


if __name__ == "__main__":
    main()
