"""Qualify one frozen FiSco candidate through the product request path."""

from __future__ import annotations

import argparse
import importlib.metadata
import json
import os
import platform
import re
import shutil
import subprocess
import sys
import time
from collections import Counter
from contextlib import nullcontext
from dataclasses import asdict
from decimal import Decimal
from pathlib import Path
from typing import Any

from configs.offline_guard import offline_socket_guard

REPO = Path(__file__).resolve().parents[1]
VECTOR_CACHE = REPO / ".local/milestones/m14-note-reader-v2/query-vectors.sqlite"
PREDICTION_MODES = {"offline", "full", "dry-run"}


def _audit_routes(rows, out):
    """Explain the initial planner decision separately from inference and final disposition."""
    from src.retrieval.operand_coverage import passage_queries, requirements

    audit = []
    for row in rows:
        if row["suite"] != "finrank_130":
            continue
        trace = row["execution_trace"]
        reason = trace.get("first_unmet_requirement")
        fallback = trace.get("fallback_reason") or ""
        missing = bool(row["inference_unavailable"])
        if row["status"] in {"VERIFIED", "PARTIAL"}:
            outcome = "released"
        elif fallback.startswith("eligible_filing_missing"):
            outcome = "missing_eligible_filing"
        elif missing:
            outcome = "inference_unavailable"
        elif reason == "predictive_or_advisory_request_unsupported":
            outcome = "capability_restriction"
        else:
            outcome = "review_required"
        audit.append({
            "id": row["id"], "initial_route": row["route"], "status": row["status"],
            "reader": trace["executed_reader"], "reason": reason, "fallback": fallback,
            "inference_unavailable": missing, "outcome": outcome,
            "table_hints": [m.key for m in requirements(row["question"])],
            "passage_hint_count": len(passage_queries(row["question"])),
        })
    if len({r["id"] for r in audit}) != len(audit):
        raise ValueError("Duplicate route audit IDs")
    path = out / "routing-audit.jsonl"
    content = "".join(json.dumps(r, sort_keys=True) + "\n" for r in audit).encode()
    if path.exists():
        if path.read_bytes() != content:
            raise ValueError("Route audit differs on resume")
    else:
        path.write_bytes(content)
    return {
        "rows": len(audit), "outcomes": dict(Counter(r["outcome"] for r in audit)),
        "initial_routes": dict(Counter(r["initial_route"] for r in audit)),
        "table_hints": sum(bool(r["table_hints"]) for r in audit),
        "passage_hints": sum(bool(r["passage_hint_count"]) for r in audit),
    }


def _git(*args: str) -> str:
    return subprocess.check_output(["git", *args], cwd=REPO, text=True).strip()


def _offline_environment() -> None:
    os.environ["HF_HUB_OFFLINE"] = "1"
    os.environ["TRANSFORMERS_OFFLINE"] = "1"
    os.environ.setdefault("PYTHONUTF8", "1")
    os.environ.setdefault("TOKENIZERS_PARALLELISM", "false")
    os.environ["RAGAS_DO_NOT_TRACK"] = "true"
    if (REPO / ".local/hf-cache/hub").is_dir():
        os.environ.setdefault("HF_HOME", str(REPO / ".local/hf-cache"))
    if (REPO / ".local/tokenizer").is_dir():
        os.environ.setdefault("TIKTOKEN_CACHE_DIR", str(REPO / ".local/tokenizer"))


def _profiles(rates: Path | None = None):
    from configs.end_to_end import GENERATOR_INPUT_USD_PER_MILLION, GENERATOR_MODEL_ID, GENERATOR_OUTPUT_USD_PER_MILLION
    from src.evaluation.qualification_budget import ModelBudget

    generator = ModelBudget(GENERATOR_MODEL_ID, GENERATOR_INPUT_USD_PER_MILLION, GENERATOR_OUTPUT_USD_PER_MILLION)
    shadow = ModelBudget("openai/gpt-oss-20b", Decimal("0.10"), Decimal("0.35"), max_output_tokens=1024)
    profiles = {"generator": generator, "shadow_judge": shadow, "ragas_official": shadow, "ragas_financial": shadow}
    if rates is None:
        return profiles
    approved = json.loads(rates.read_bytes())
    if set(approved) != set(profiles):
        raise ValueError("approved rates must cover all four provider roles")
    for role, values in approved.items():
        original = profiles[role]
        if values["model"] != original.model:
            raise ValueError(f"model for {role} differs from the frozen candidate")
        profiles[role] = ModelBudget(
            original.model, Decimal(str(values["input_usd_per_million"])),
            Decimal(str(values["output_usd_per_million"])), original.max_output_tokens, original.max_input_tokens,
        )
    return profiles


def _budget(args: argparse.Namespace):
    from scripts.qualification_ragas import fake_transport
    from src.evaluation.qualification_budget import SharedProviderBudget, groq_transport

    mode = {"offline": "offline", "full": "hosted", "dry-run": "fake"}[args.mode]
    transport = {"offline": None, "full": groq_transport, "dry-run": fake_transport}[args.mode]
    cap = {"offline": Decimal(0), "full": args.approved_cap_usd, "dry-run": Decimal(50)}[args.mode]
    db_path = getattr(args, "budget_db", None) or (args.out / "provider.sqlite")
    backoff = 1.5 if mode == "hosted" else 0.0
    return SharedProviderBudget(
        db_path, mode=mode, cap_usd=cap, profiles=_profiles(args.approved_rates),
        transport=transport, rate_limit_backoff_seconds=backoff,
    )


def _dev_graph(out: Path, companies: set[str], pack: Path | None = None):
    from configs.financebench import P1_INDEX_ID
    from scripts.financebench_dev_pack import DEV_PACK
    from scripts.run_filing_evidence_replay import QueryVectors
    from src.agent.complexity_router import ComplexityRouter
    from src.agent.specialist_graph import SpecialistResearchGraph
    from src.evaluation.filing_dev import development_vectors
    from src.research.corpus_map import CorpusMap
    from src.research.filing_inventory import FilingDocumentInventory
    from src.retrieval.financial_statement_ranker import FinancialStatementRanker
    from src.retrieval.frozen_dense import FrozenDenseRetriever
    from src.retrieval.pdf_page_cache import FrozenPdfPages

    DEV_PACK = pack or DEV_PACK
    chunks, vectors = development_vectors(companies, run=DEV_PACK)
    pages = FrozenPdfPages.from_run(DEV_PACK / "pages.jsonl", DEV_PACK,
                                    documents=frozenset(c["document_id"] for c in chunks))
    corpus_map = CorpusMap.from_chunks(chunks, index_generation_id=P1_INDEX_ID).with_cover_symbols(pages)
    router = ComplexityRouter(corpus_map)
    inventory = FilingDocumentInventory.build(pages, chunks, corpus_map=corpus_map)
    trusted_documents = frozenset(doc for doc, rec in inventory.records.items() if rec.pdf_sha256 and not rec.conflicts)
    cache = out / "dev-query-vectors.sqlite"
    if not cache.exists() and VECTOR_CACHE.is_file():
        shutil.copyfile(VECTOR_CACHE, cache)
    ranker = FinancialStatementRanker(
        pages, router.extractor, trusted_statement_documents=trusted_documents, inventory=inventory,
    )
    retriever = FrozenDenseRetriever(
        chunks, vectors, QueryVectors(cache), pdf_pages=pages,
        statement_ranker=ranker, trusted_statement_documents=trusted_documents,
    )
    ticker_by_company: dict[str, str] = {}
    for chunk in chunks:
        comp, tkr = chunk.get("company"), chunk.get("ticker")
        if isinstance(comp, str) and isinstance(tkr, str):
            ticker_by_company.setdefault(comp, tkr)
    return SpecialistResearchGraph(router=router, retriever=retriever, ticker_by_company=ticker_by_company), pages


def _worker(args: argparse.Namespace) -> None:
    from scripts.financebench_dev_pack import DEV_PACK
    from scripts.run_m39_offline_abc_replay import FINRANK_BUNDLE
    from src.evaluation.qualification_receipts import (
        freeze_predictions, load_frozen_predictions, question_inputs, restrict_prediction_reads, sha256_bytes, write_rows,
    )
    from src.local_research import public_result
    from src.runtime.application import answer_question
    from src.runtime.evidence_gated_llm_reader import _SYSTEM_PROMPT
    from src.verification.citation_resolver import CitationResolver

    out = args.out
    question_path = out / "questions.jsonl"
    budget_db = getattr(args, "budget_db", None) or (out / "provider.sqlite")
    from scripts.financebench_105 import VALIDATION
    files = [
        VECTOR_CACHE, question_path, budget_db, Path(f"{budget_db}-journal"), Path(f"{budget_db}-wal"), Path(f"{budget_db}-shm"),
        *(DEV_PACK / name for name in ("embedded_chunks.jsonl", "embedding_manifest.json", "index_manifest.json",
                                       "pages.jsonl", "run_manifest.json")),
        *(FINRANK_BUNDLE / name for name in ("corpus.json", "filing-inventory.json", "pages.jsonl")),
    ]
    if getattr(args, "suite", None) == "financebench_105":
        files.extend(VALIDATION / name for name in ("embedded_chunks.jsonl", "embedding_manifest.json",
                     "index_manifest.json", "pages.jsonl", "run_manifest.json"))
    if args.approved_rates is not None:
        files.append(args.approved_rates)
    restrict_prediction_reads(
        REPO, allowed_files=files,
        allowed_roots=(
            out, Path(sys.prefix), REPO / ".local/hf-cache", REPO / ".local/tokenizer",
            DEV_PACK / "pdfs", *([VALIDATION / "pdfs"] if getattr(args, "suite", None) == "financebench_105" else []), FINRANK_BUNDLE / "index", FINRANK_BUNDLE / "filings", FINRANK_BUNDLE / "sec",
        ),
    )
    roster = question_inputs(question_path, digest=args.questions_sha256)
    prediction_path = out / "predictions.jsonl"
    if prediction_path.is_file() and prediction_path.with_suffix(".sha256").is_file():
        load_frozen_predictions(prediction_path, roster)
        return

    budget = _budget(args)
    prompt_sha = sha256_bytes(_SYSTEM_PROMPT.encode("utf-8"))
    manifest = out / "candidate-manifest.json"
    campaign_sha = sha256_bytes(manifest.read_bytes()) if manifest.is_file() else None
    if args.mode == "full" and not campaign_sha:
        raise ValueError("Missing frozen candidate manifest")
    gen_model_id = budget.profiles["generator"].model
    active_suite = None
    graph, pages = None, None
    rows: list[dict[str, Any]] = []
    for item in roster:
        expected_ckpt_fp = sha256_bytes(
            json.dumps(
                [args.questions_sha256, item.suite, item.id, item.question, item.issuer, prompt_sha, gen_model_id, campaign_sha, args.mode],
                sort_keys=True,
            ).encode("utf-8")
        )
        checkpoint = out / "completed" / item.suite / f"{item.id}.jsonl"
        if checkpoint.is_file():
            row = json.loads(checkpoint.read_bytes())
            if (row["suite"], row["id"], row["question"]) != (item.suite, item.id, item.question):
                raise ValueError("resume checkpoint belongs to another question")
            if row.get("checkpoint_fingerprint") != expected_ckpt_fp:
                raise ValueError(f"stale or mixed-candidate checkpoint detected for {item.id}")
            rows.append(row)
            continue
        if getattr(args, "suite", None) == "financebench_105":
            if active_suite != item.suite:
                if item.suite not in {"financebench_dev60", "financebench_validation45"}:
                    raise ValueError("Unexpected FinanceBench split")
                graph, pages = _dev_graph(out, {q.issuer for q in roster if q.suite == item.suite},
                                          VALIDATION if item.suite == "financebench_validation45" else DEV_PACK)
        elif args.mode == "dry-run":
            from scripts.qualification_ragas import fixture_graph

            graph, pages = fixture_graph(item)
        elif item.suite == "finrank_130" and active_suite != "finrank_130":
            from src.runtime.filing_bundle import load_filing_runtime

            runtime = load_filing_runtime(FINRANK_BUNDLE)
            graph, pages = runtime.graph, runtime.pages
        elif graph is None:
            graph, pages = _dev_graph(out, {q.issuer for q in roster if q.suite == "financebench_dev60"})
        active_suite = item.suite
        active_graph = graph
        assert active_graph is not None
        active_graph.enable_offline_recovery = True
        active_graph.enable_llm_fallback = True
        call = budget.callable("generator", f"{getattr(args, 'task_prefix', '')}{item.suite}/{item.id}",
                               reasoning_effort=getattr(args, "effort", "low"),
                               repair_effort="medium" if getattr(args, "suite", None) and not hasattr(args, "effort") else None)
        frames = []
        prepared = []

        def propose(system: str, user: str) -> str:
            payload = json.loads(user)
            prepared.append({"round": payload.get("retrieval_round"), "excerpts": payload.get("filing_excerpts", []),
                             "input_bound": len(system.encode()) + len(user.encode()) + 512})
            response = call(system, user)
            propose.last_usage = call.last_usage
            frames.append({
                "round": payload.get("retrieval_round"),
                "filing_excerpts": payload.get("filing_excerpts", []),
                "filing_toc": payload.get("filing_toc"),
                "document_structure_tree": payload.get("document_structure_tree"),
                "usage": call.last_usage,
            })
            return response

        if getattr(args, "suite", None) == "financebench_105":
            propose.retrieval_trace = {}
        propose.model_id = call.model_id
        active_graph.llm_proposer = propose
        start = time.perf_counter()
        execution = answer_question(active_graph, item.question, pinned_document=item.pinned_document,
                                    issuer_context=item.issuer,
                                    request_id=f"qual-{item.suite}-{item.id}")
        row = public_result(execution)
        sources = {s["id"]: s for s in row["sources"]}
        ledger_records = {
            rec.evidence_id: rec
            for rec in execution.ledger_snapshot.evidence_records
        }
        linked = {sid for claim in (row.get("verification") or {}).get("claims", ())
                  if claim["status"] == "SUPPORTED" for sid in claim.get("source_ids", ())}
        linked.update(term["source_id"] for calc in row.get("calculations", ())
                      for term in calc.get("inputs", ()) if term.get("source_id"))
        span_failures: list[dict[str, Any]] = []
        span_checked = 0
        span_reopened_count = 0
        span_norm_valid_count = 0
        for evidence_id in sorted(linked):
            source = sources.get(evidence_id)
            if not source or pages is None:
                continue
            span_checked += 1
            rec = ledger_records.get(evidence_id)
            resolver_payload = dict(source)
            if rec is not None:
                resolver_payload.setdefault("page_text_span", rec.page_text_span)
                resolver_payload.setdefault("raw_text_span", rec.raw_text_span)
                resolver_payload.setdefault("raw_value", rec.raw_value)
                resolver_payload.setdefault("pdf_extraction", rec.pdf_extraction)
                resolver_payload.setdefault("pdf_sha256", rec.pdf_sha256)
                resolver_payload.setdefault("table_cell_id", rec.table_cell_id)
                resolver_payload.setdefault("calculation_id", rec.calculation_id)
            resolution = CitationResolver.resolve(resolver_payload, pages)
            source["span_reopened"] = resolution.reopened
            source["resolved_raw_span"] = resolution.resolved_span
            source["resolved_normalized_span"] = resolution.resolved_normalized_span
            source["normalized_span_valid"] = resolution.normalized_span_valid
            source["resolved_pdf_sha256"] = resolution.pdf_sha256
            source["span_match_method"] = resolution.match_method
            if resolution.reopened:
                span_reopened_count += 1
            if resolution.normalized_span_valid is True:
                span_norm_valid_count += 1
            if not resolution.reopened or resolution.normalized_span_valid is False:
                span_failures.append({
                    "source_id": evidence_id,
                    "document": source.get("document"),
                    "page": source.get("page"),
                    "match_method": resolution.match_method,
                    "normalized_span_valid": resolution.normalized_span_valid,
                })
        row["citation_coordinate_integrity"] = {
            "checked": span_checked,
            "reopened": span_reopened_count,
            "normalized_valid": span_norm_valid_count,
            "failures": span_failures,
        }
        missing_inference = call.unavailable and row["status"] != "VERIFIED"
        row.update(
            id=item.id, suite=item.suite, question=item.question, issuer=item.issuer,
            execution_class="product_execution", recovery_passes=execution.recovery_passes,
            measurement="UNMEASURED" if missing_inference else "EXECUTED",
            inference_unavailable=call.unavailable, generation_context=frames,
            checkpoint_fingerprint=expected_ckpt_fp,
            elapsed_ms=round((time.perf_counter() - start) * 1000, 2),
        )
        if getattr(args, "suite", None) == "financebench_105":
            row.update(prepared_context=prepared, provider_errors=call.unavailable,
                       retrieval_trace=propose.retrieval_trace)
            if args.mode == "full":
                if "shared_budget_exhausted" in set(call.unavailable):
                    raise RuntimeError("Provider stopped before checkpoint: shared_budget_exhausted")
                if set(call.unavailable).intersection({
                    "provider_attempt_outcome_unknown",
                    "previous_provider_attempt_unresolved",
                    "provider_usage_outside_reservation",
                }) and row["status"] != "VERIFIED":
                    # WP10: Write immutable UNMEASURED checkpoint preserving reservation and continue remaining questions.
                    row["status"] = "UNMEASURED"
                    row["measurement"] = "UNMEASURED"
        write_rows(checkpoint, (row,))
        rows.append(row)
        if len(rows) % 20 == 0:
            print(f"{args.mode}: {len(rows)}/{len(roster)} questions executed", flush=True)
    freeze_predictions(prediction_path, rows, roster)


def _manifest(args, questions_sha: str, sha: str) -> dict[str, Any]:
    from configs.financebench import P1_EMBEDDING_CODE_REVISION, P1_EMBEDDING_REVISION, P1_INDEX_ID
    from scripts.financebench_dev_pack import DEV_PACK, M6_GRADER
    from scripts.run_m39_offline_abc_replay import FINRANK_BUNDLE, FINRANK_DATASET, RUBRIC_VERSION, SEC_DEV24
    from src.evaluation.qualification_receipts import sha256_bytes
    from src.retrieval.canonical_json import sha256_file
    from src.retrieval.query_shaper import QUERY_SHAPER_FINGERPRINT
    from src.runtime.evidence_gated_llm_reader import _SYSTEM_PROMPT
    from src.runtime.filing_models import Corpus

    finrank = Corpus.model_validate_json((FINRANK_BUNDLE / "corpus.json").read_bytes())
    return {
        "git_sha": sha, "mode": args.mode, "questions_sha256": questions_sha,
        "development_datasets": {str(path): sha256_file(path) for path in (
            DEV_PACK / "questions.jsonl", FINRANK_DATASET, SEC_DEV24, Path("docs/scorecards/m13_dev24_vn.json"),
        )},
        "corpus_generations": {"financebench_dev60": P1_INDEX_ID, "finrank_130": finrank.index_id},
        "corpus_receipts": {"finrank": finrank.fingerprint,
                            "financebench": sha256_file(DEV_PACK / "run_manifest.json")},
        "model_profiles": {k: asdict(v) for k, v in _profiles(args.approved_rates).items()},
        "model_revisions": {"embedding": P1_EMBEDDING_REVISION, "embedding_code": P1_EMBEDDING_CODE_REVISION},
        "prompt_hashes": {"reader": sha256_bytes(_SYSTEM_PROMPT.encode("utf-8")),
                          "evaluation_source": sha256_file(Path("scripts/qualification_ragas.py"))},
        "retrieval_policy": "statement", "query_shaper_fingerprint": QUERY_SHAPER_FINGERPRINT,
        "recovery_policy": "one_authorized_evidence_pass",
        "cache_policy": "same_run_provider_fingerprint_and_pinned_query_vector_cache",
        "evaluators": {"frozen_m6_sha256": M6_GRADER, "qualification_rubric": RUBRIC_VERSION,
                       "official_ragas": "0.4.4",
                       "financial_ragas_sha256": sha256_file(Path("src/evaluation/ragas_eval.py"))},
        "environment": {"python": platform.python_version(), "platform": platform.platform(),
                        "processor": platform.processor(), "torch": importlib.metadata.version("torch"),
                        "lockfile_sha256": sha256_file(Path("uv.lock"))},
        "authorized_hosted_usd": str(args.approved_cap_usd if args.mode == "full" else Decimal(0)),
        "prior_all_in_estimate_usd": "1.55", "prior_proposed_cap_usd": "1.50",
    }


def _launch_worker(args, questions_sha: str) -> None:
    command = [sys.executable, "-m", "scripts.qualify_product", args.mode, "--out", str(args.out),
               "--predict-worker", "--questions-sha256", questions_sha]
    if getattr(args, "suite", None):
        command.extend(["--suite", args.suite])
    if getattr(args, "budget_db", None):
        command.extend(["--budget-db", str(args.budget_db)])
    if args.mode == "full":
        if getattr(args, "authorization_hash", None):
            command.extend(["--authorization-hash", args.authorization_hash])
        command.extend(["--approved-sha", args.approved_sha, "--approved-cap-usd", str(args.approved_cap_usd),
                        "--approved-rates", str(args.approved_rates)])
    subprocess.run(command, cwd=REPO, check=True)


def _vietnam_dev24(output: Path) -> dict[str, Any]:
    from src.evaluation.qualification_receipts import sha256_bytes, write_rows
    from src.ingestion.vn_pdf_store import VnPilotCache
    from src.runtime.vietnam_provider import VietnamVasProvider

    cases = json.loads(Path("docs/scorecards/m13_dev24_vn.json").read_bytes())["cases"]
    issuers = {case["issuer"] for case in cases}
    cache = VnPilotCache()
    cache._events = {e.event_id: e for e in cache.events if e.issuer in issuers
                     and e.owner_workspace is None and e.source_type != "user_upload"}
    cache._versions = {v.version_id: v for v in cache.versions if v.event_id in cache._events}
    provider = VietnamVasProvider(cache=cache, auto_fetch_hose=False, auto_fetch_top50=False,
                                  use_narrative_reranker=False)
    available = {version.issuer for version in cache.versions if cache.cached_pdf_path(version) is not None}
    evidence_fields = ("source_id", "content_sha256", "page", "cell_id", "period", "scope", "value",
                       "normalized_value", "unit", "currency", "bbox", "accounting_regime")

    def machine_values(value):
        if isinstance(value, dict):
            return {k: machine_values(v) for k, v in value.items()
                    if k != "definition" and not (k.startswith("display_") or k.endswith("_display"))}
        if isinstance(value, list):
            return [machine_values(v) for v in value]
        return value

    def stable(result):
        return (
            result["status"],
            [{key: field.get(key) for key in evidence_fields} for field in result.get("sources", [])],
            machine_values(result.get("cells")),
            machine_values(result.get("change")),
        )

    rows = []
    for case in cases:
        question = case["question"]
        date_match = re.search(r"\b20\d\d-\d\d-\d\d\b", question)
        cutoff = date_match[0] if date_match else "2025-05-15"
        if case["answerable"] and case["issuer"] not in available:
            rows.append({"id": case["id"], "issuer": case["issuer"], "measurement": "UNMEASURED",
                         "reason": f"missing_hash_verified_development_filing:{case['issuer']}"})
            continue
        primary = provider.answer_question(question, knowledge_as_of=cutoff, language=case.get("language", "vi"))
        other_language = "en" if case.get("language", "vi") == "vi" else "vi"
        opposite = provider.answer_question(question, knowledge_as_of=cutoff, language=other_language)
        rows.append({"id": case["id"], "issuer": case["issuer"], "measurement": "EXECUTED",
                     "answerable": case["answerable"], "status": primary["status"],
                     "language_rendering_parity": stable(primary) == stable(opposite),
                     "primary": primary, "opposite_language": opposite})
    digest = write_rows(output / "vn-dev24.jsonl", rows)
    return {
        "count": len(rows), "executed": sum(r["measurement"] == "EXECUTED" for r in rows),
        "unmeasured": {r["id"]: r["reason"] for r in rows if r["measurement"] == "UNMEASURED"},
        "language_rendering_parity": sum(r.get("language_rendering_parity") is True for r in rows),
        "answerable_statuses": dict(Counter(r["status"] for r in rows if r.get("answerable") is True)),
        "negative_releases": [r["id"] for r in rows if r.get("answerable") is False
                              and r["status"] in {"VERIFIED", "PARTIAL"}],
        "artifact_sha256": digest,
        "development_pdf_versions": sha256_bytes(json.dumps(
            sorted((v.source_id, v.content_sha256) for v in cache.versions), ensure_ascii=False,
        ).encode("utf-8")),
    }


def _grounded_diagnostic(rows, out: Path, digest: str) -> dict:
    """Score displayed content separately from availability of hosted inference."""
    from scripts.score_dev60_v2 import (
        ComplexityRouter, DEV_PACK, FrozenPdfPages, GRADER_V2_VERSION, judge_grounded_v2,
        linked_locations, load_dev_questions,
    )
    from src.evaluation.qualification_receipts import write_once

    _, gold = load_dev_questions(DEV_PACK)
    pages = FrozenPdfPages.from_run(DEV_PACK / "pages.jsonl", DEV_PACK)
    extractor = ComplexityRouter().extractor
    results = []
    for row in rows:
        if row["suite"] != "financebench_dev60":
            continue
        label = gold[row["id"]]
        claims = (row.get("verification") or {}).get("claims", [])
        case = {**row, "claims": claims, "verification": {"claims": claims}}
        verdict = judge_grounded_v2(
            label, case, requested_scale=extractor.extract(label["question"]).requested_scale,
            reopenable_locations=linked_locations(case, pages),
        )
        results.append({"id": row["id"], "measurement": row["measurement"], "status": row["status"], **verdict})
    if len(results) != len(gold) or {item["id"] for item in results} != set(gold):
        raise ValueError("Development diagnostic requires the complete Dev60 snapshot")
    executed = [r for r in results if r["measurement"] == "EXECUTED"]
    summary = {
        "version": GRADER_V2_VERSION, "prediction_sha256": digest,
        "displayed_pass": sum(r["passed"] for r in results), "total": len(results),
        "executed_pass": sum(r["passed"] for r in executed), "executed": len(executed),
        "verdicts": dict(Counter(r["verdict"] for r in results)),
    }
    write_once(out / "grounded-v2.json", json.dumps({**summary, "cases": results}, indent=2).encode())
    return summary


def _finish(args, sha: str) -> dict[str, Any]:
    from scripts.qualification_ragas import evaluate_locked_snapshot, fixture_labels
    from scripts.run_m39_offline_abc_replay import audit_archived_finrank, load_labels, score_candidate, summarize_judgments
    from src.evaluation.qualification_receipts import load_frozen_predictions, question_inputs, write_once
    from src.evaluation.filing_dev import development_vectors
    from scripts.financebench_dev_pack import DEV_PACK

    roster = question_inputs(args.out / "questions.jsonl")
    digest, rows = load_frozen_predictions(args.out / "predictions.jsonl", roster)
    if args.mode == "dry-run":
        from src.evaluation.qualification_receipts import judge_predictions

        labels = fixture_labels(roster)
        judgments = judge_predictions(
            args.out / "predictions.jsonl", roster, label_loader=lambda: labels,
            judge=lambda row, label: {"verdict": "fixture_match" if row["status"] == label["expected"] else "fixture_mismatch",
                                      "correct": row["status"] == label["expected"]},
            destination=args.out / "judgments.jsonl",
        )
        if not all(j["correct"] for j in judgments):
            failures = [j["id"] for j in judgments if not j["correct"]]
            raise ValueError(f"dry-run product dispositions differ for {failures}")
        controls = {row["id"]: row for row in rows if row["suite"] == "dry_run"}
        for case_id in ("numeric", "causal", "numeric-missing", "causal-missing"):
            control = controls[case_id]
            if (control["recovery_passes"] != 1
                    or control["execution_trace"]["executed_reader"] != "offline_single_pass_recovery"
                    or not all(s.get("span_reopened") for s in control["sources"] if s.get("citation") is not None)):
                raise ValueError(f"product recovery or citation reopening failed: {case_id}")
        if controls["denied"]["recovery_passes"] or controls["denied"]["generation_context"]:
            raise ValueError("denied request reached recovery or the provider")
        if controls["deterministic"]["recovery_passes"] or controls["deterministic"]["generation_context"]:
            raise ValueError("deterministic control escalated")
        for first, second in (("numeric-missing", "numeric"), ("baseline-withheld", "causal")):
            if controls[first]["question"] != controls[second]["question"]:
                raise ValueError("paired intervention changed the question")
        measurement = {"successful_product_fixtures": len(judgments), "total": len(roster),
                       "paired_interventions": [
                           {"input_changed": "gross interest source row", "before": "numeric-missing", "after": "numeric"},
                           {"input_changed": "operating income causal clause", "before": "baseline-withheld", "after": "causal"},
                       ]}
    else:
        chunks, _ = development_vectors({q.issuer for q in roster if q.suite == "financebench_dev60"}, run=DEV_PACK)
        judgments = score_candidate(args.out, source_chunks={c["chunk_id"]: c for c in chunks})
        measurement = summarize_judgments(rows, judgments)
        measurement["finrank_routes"] = _audit_routes(rows, args.out)
        measurement["dev60_diagnostic"] = _grounded_diagnostic(rows, args.out, digest)
        measurement["historical_reconciliation"] = audit_archived_finrank(args.out)
        if args.mode == "offline":
            measurement["vietnam_dev24"] = _vietnam_dev24(args.out)
        labels = load_labels()
    budget = _budget(args)
    evaluators = evaluate_locked_snapshot(
        rows, labels, output=args.out, prediction_sha=digest, budget=budget, mode=args.mode,
        ragas_python=args.ragas_python,
    )
    summary = {
        "git_sha": sha, "prediction_sha256": digest, "execution_class": "product_execution",
        "mode": args.mode, "dispositions": dict(Counter(row["status"] for row in rows)),
        "measurements": measurement, "provider": budget.report(), "evaluators": evaluators,
    }
    write_once(args.out / "summary.json", (json.dumps(summary, ensure_ascii=False, indent=2) + "\n").encode("utf-8"))
    return summary


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("mode", choices=sorted(PREDICTION_MODES))
    parser.add_argument("--suite", choices=["financebench_105"])
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--ragas-python", type=Path, help="Python executable with pinned ragas==0.4.4")
    parser.add_argument("--approved-sha")
    parser.add_argument("--approved-cap-usd", type=Decimal)
    parser.add_argument("--approved-rates", type=Path)
    parser.add_argument("--budget-db", type=Path, help="Optional shared cumulative SQLite budget ledger path")
    parser.add_argument("--readiness-manifest", type=Path)
    parser.add_argument("--authorization-hash", help=argparse.SUPPRESS)
    parser.add_argument("--predict-worker", action="store_true", help=argparse.SUPPRESS)
    parser.add_argument("--questions-sha256", help=argparse.SUPPRESS)
    args = parser.parse_args()
    args.out = args.out.resolve()
    if not args.out.is_relative_to(REPO / ".local"):
        parser.error("--out must be inside the ignored .local directory")
    _offline_environment()
    sha = _git("rev-parse", "HEAD")
    if args.mode == "full":
        if (args.approved_sha != sha or _git("status", "--porcelain", "--untracked-files=no")
                or args.approved_cap_usd is None or args.approved_cap_usd <= 0 or args.approved_rates is None
                or (args.ragas_python is None and not args.suite)):
            parser.error("full requires the approved exact clean SHA, explicit total cap, rates file and RAGAS Python")
        if args.suite:
            from src.evaluation.qualification_receipts import sha256_bytes, write_once
            if not args.budget_db or not args.budget_db.is_file() or args.approved_cap_usd > Decimal(5):
                parser.error("A shared campaign ledger and cap up to USD 5 are required")
            if _git("status","--porcelain","--untracked-files=all"):
                parser.error("Untracked or changed files in candidate")
            launch = args.budget_db.with_name(f"{args.budget_db.stem}.{sha[:12]}.launch.json")
            if args.predict_worker:
                lock = json.loads(launch.read_bytes())
                receipt = json.loads((args.out/"candidate-manifest.json").read_bytes())
                if (not args.authorization_hash or lock["authorization"] != args.authorization_hash
                        or lock["output"] != str(args.out) or lock["candidate"] != sha
                        or lock["rates"] != sha256_bytes(args.approved_rates.read_bytes())
                        or receipt["launch_authorization"] != args.authorization_hash
                        or receipt["questions_sha256"] != args.questions_sha256
                        or receipt["git_sha"] != sha or receipt["mode"] != "full"):
                    parser.error("Missing or mismatched hosted launch receipt")
            else:
                from scripts.verify_financial_readiness import authorize
                authorize(args,sha)
                args.authorization_hash = sha256_bytes(args.readiness_manifest.read_bytes())
                lock = dict(output=str(args.out),candidate=sha,authorization=args.authorization_hash,
                            rates=sha256_bytes(args.approved_rates.read_bytes()))
                write_once(launch,json.dumps(lock,sort_keys=True).encode())
        if not args.predict_worker and not os.getenv("GROQ_API_KEY"):
            from configs.settings import settings

            os.environ["GROQ_API_KEY"] = settings.groq_api_key.get_secret_value().strip()
        if not os.getenv("GROQ_API_KEY"):
            parser.error("hosted qualification requires a configured GROQ_API_KEY")
    elif any((args.approved_sha, args.approved_cap_usd is not None, args.approved_rates)):
        parser.error("offline modes use a fixed zero hosted budget")
    if args.predict_worker:
        if not args.questions_sha256:
            parser.error("predict worker requires a locked question input hash")
        with offline_socket_guard() if args.mode != "full" else nullcontext():
            _worker(args)
        return
    with offline_socket_guard() if args.mode != "full" else nullcontext():
        from scripts.qualification_ragas import prepare_fixture_questions
        from scripts.run_m39_offline_abc_replay import prepare_questions
        from src.evaluation.qualification_receipts import write_once

        if args.suite:
            from scripts.financebench_105 import run
            print(json.dumps(run(args, sha), indent=2))
            return
        prepare = prepare_fixture_questions if args.mode == "dry-run" else prepare_questions
        questions_sha = prepare(args.out / "questions.jsonl")
        manifest = _manifest(args, questions_sha, sha)
        write_once(args.out / "candidate-manifest.json",
                   (json.dumps(manifest, ensure_ascii=False, indent=2, default=str) + "\n").encode("utf-8"))
        if (args.out / "summary.json").is_file():
            from src.evaluation.qualification_receipts import load_frozen_predictions, question_inputs

            load_frozen_predictions(args.out / "predictions.jsonl", question_inputs(args.out / "questions.jsonl"))
            print((args.out / "summary.json").read_text(encoding="utf-8"))
            return
        _launch_worker(args, questions_sha)
        print(json.dumps(_finish(args, sha), ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
