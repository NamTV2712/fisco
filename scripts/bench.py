"""Prepare, run, score, and report reproducible FilingScope benchmarks."""

import argparse
import hashlib
import json
import os
import platform
import subprocess
import sys
from decimal import Decimal
from pathlib import Path
from time import perf_counter

from src.decision.requirement_extractor import EvidenceRequirementExtractor
from src.evaluation.answer_metrics import score_numeric_answer_in_requested_units
from src.evaluation.financebench_v2 import prepare, rank_dense, score_pages
from src.evaluation.primary_metrics import SCORING_VERSION, ScoredCase, score_primary_metrics
from src.local_research import public_result
from src.retrieval.canonical_json import canonical_json_bytes, canonical_sha256, sha256_file
from src.retrieval.frozen_dense import (
    CROSS_ENCODER_MODEL, CROSS_ENCODER_REVISION, RETRIEVAL_POLICIES,
)
from src.retrieval.retrieval_timing import (
    STAGE_KEYS, TIMING_SCHEMA, WARMUP_QUERY, RetrievalTimingRecorder,
)
from src.runtime.application import answer_question


def _read_questions(path: Path) -> list[dict]:
    rows = [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]
    if not rows:
        raise ValueError("Question file is empty")
    if any(not isinstance(row, dict) or set(row) - {"case_id", "question", "language", "mode"}
           for row in rows):
        raise ValueError("Questions may contain only case_id, question, language, and mode")
    if any(not isinstance(row.get("case_id"), str) or not row["case_id"]
           or not isinstance(row.get("question"), str) or not row["question"].strip() for row in rows):
        raise ValueError("Every question needs a non-empty case_id and question")
    if len({row["case_id"] for row in rows}) != len(rows):
        raise ValueError("Question IDs must be unique")
    return rows


def _zero_based_public_source_pages(sources: object) -> set[tuple[str, int]]:
    """Normalize one-based public PDF page numbers to physical page indices."""
    if not isinstance(sources, list):
        return set()
    return {
        (source["document"], source["page"] - 1)
        for source in sources
        if isinstance(source, dict)
        and isinstance(source.get("document"), str)
        and type(source.get("page")) is int
        and source["page"] >= 1
    }


def _source_fingerprint() -> tuple[str, str | None]:
    """Fingerprint dirty and untracked source, falling back when packaged without Git."""
    revision = None
    try:
        revision_result = subprocess.run(
            ["git", "rev-parse", "HEAD"], check=True, capture_output=True, text=True,
        )
        revision = revision_result.stdout.strip()
        listed = subprocess.run(
            ["git", "ls-files", "--cached", "--others", "--exclude-standard", "-z"],
            check=True, capture_output=True,
        ).stdout.split(b"\0")
        paths = [Path(item.decode("utf-8")) for item in listed if item]
    except (OSError, subprocess.CalledProcessError):
        roots = (Path("configs"), Path("scripts"), Path("src"), Path("tests"))
        paths = [path for root in roots if root.exists() for path in root.rglob("*") if path.is_file()]
        paths.extend(path for path in map(Path, (
            "pyproject.toml", "uv.lock", "requirements.txt", "README.md", "demo.ps1",
        )) if path.is_file())
    digest = hashlib.sha256()
    count = 0
    for path in sorted(set(paths), key=lambda item: item.as_posix().casefold()):
        normalized = path.as_posix().casefold()
        if (not path.is_file() or normalized.startswith(("data/", ".local/", ".venv/", ".git/", "docs/"))
                or path.name.casefold() in {".env", ".env.local"}
                or path.suffix.casefold() in {".md", ".pem", ".key", ".pfx"}):
            continue
        payload = path.read_bytes()
        digest.update(path.as_posix().encode("utf-8"))
        digest.update(b"\0")
        digest.update(hashlib.sha256(payload).digest())
        count += 1
    if count == 0:
        raise ValueError("No source files are available for a run fingerprint")
    return f"sha256:{digest.hexdigest()}", revision


def _manifest(
    bundle: Path, questions: Path, retrieval_policy: str, *, model_id: str | None,
    workspace_kind: str = "sec", p1_run: Path | None = None, statement_pages: Path | None = None,
    retrieval_sidecar_dir: Path | None = None,
    threads: int = 6, max_correction_passes: int = 1, provider_limits=None,
) -> dict:
    source_fingerprint, revision = _source_fingerprint()
    if workspace_kind == "financebench":
        workspace_manifest = json.loads((bundle / "workspace.json").read_bytes())
        index_id = workspace_manifest["index_id"]
        corpus_sha = workspace_manifest["corpus_fingerprint"]
        workspace_sha = sha256_file(bundle / "workspace.json")
        p1_manifest = json.loads(((p1_run or Path("data/financebench/runs") / index_id)
                                  / "index_manifest.json").read_bytes())
        index_sha = sha256_file((p1_run or Path("data/financebench/runs") / index_id) / "index_manifest.json")
        run_manifest = json.loads(((p1_run or Path("data/financebench/runs") / index_id)
                                   / "run_manifest.json").read_bytes())
        default_pages = Path("data/financebench/cache/extracted_pages_d5c2a1369d9997a3055a.jsonl")
        page_path = statement_pages or default_pages
        page_sha = sha256_file(page_path) if page_path.is_file() else run_manifest.get("extracted_page_cache_sha256")
    else:
        corpus = json.loads((bundle / "corpus.json").read_bytes())
        index_id = corpus["index_id"]
        corpus_sha = sha256_file(bundle / "corpus.json")
        index_sha = corpus["index_manifest_sha256"]
        workspace_sha = None
        p1_manifest = {}
        page_sha = corpus.get("pages_sha256")
    retrieval_manifest_sha = None
    if retrieval_policy in {"hybrid_statement", "hybrid_statement_rerank"}:
        sidecar_dir = (retrieval_sidecar_dir or (bundle / "index" if workspace_kind == "sec" else None))
        if sidecar_dir is None:
            raise ValueError("FinanceBench hybrid predictions require --retrieval-sidecar-dir")
        sidecar_manifest = sidecar_dir / "sparse-fts5.json"
        if not sidecar_manifest.is_file():
            raise ValueError(f"Verified FTS5 sidecar manifest is missing: {sidecar_manifest}")
        retrieval_manifest_sha = sha256_file(sidecar_manifest)
    limits = None if provider_limits is None else {
        "max_calls": provider_limits.max_calls,
        "max_input_tokens": provider_limits.max_input_tokens,
        "max_output_tokens": provider_limits.max_output_tokens,
        "max_cost_usd": str(provider_limits.max_cost_usd),
        "max_evidence_tokens": provider_limits.max_evidence_tokens,
    }
    from configs.end_to_end import PROMPT_VERSION
    from configs.financebench import (
        P1_EMBEDDING_CODE_REPOSITORY, P1_EMBEDDING_CODE_REVISION, P1_EMBEDDING_REVISION,
    )
    from src.retrieval.embedder import MODEL_NAME as EMBEDDING_MODEL_NAME

    return {
        "type": "manifest",
        "schema": "filingscope-predictions-v2",
        "source_revision": revision,
        "source_fingerprint": source_fingerprint,
        "workspace_kind": workspace_kind,
        "workspace_sha256": workspace_sha,
        "bundle_corpus_sha256": corpus_sha,
        "bundle_index_sha256": index_sha,
        "index_id": index_id,
        "index_manifest_sha256": sha256_file((p1_run or Path("data/financebench/runs") / index_id)
                                              / "index_manifest.json") if workspace_kind == "financebench" else index_sha,
        "embedding_manifest_sha256": p1_manifest.get("embedding_manifest_sha256"),
        "embedding_model_id": EMBEDDING_MODEL_NAME,
        "embedding_model_revision": P1_EMBEDDING_REVISION,
        "embedding_code_repository": P1_EMBEDDING_CODE_REPOSITORY,
        "embedding_code_revision": P1_EMBEDDING_CODE_REVISION,
        "page_cache_sha256": page_sha,
        "questions_sha256": sha256_file(questions),
        "questions_file": str(questions.resolve()),
        "retrieval_policy": retrieval_policy,
        "retrieval_manifest_sha256": retrieval_manifest_sha,
        "reranker_model_id": CROSS_ENCODER_MODEL if retrieval_policy in {
            "statement_rerank", "hybrid_statement_rerank", "adaptive", "adaptive_v2",
        } else None,
        "reranker_revision": CROSS_ENCODER_REVISION if retrieval_policy in {
            "statement_rerank", "hybrid_statement_rerank", "adaptive", "adaptive_v2",
        } else None,
        "answer_model_id": model_id or "filingscope-deterministic-report-writer",
        "translation_model_id": model_id,
        "prompt_version": PROMPT_VERSION,
        "scoring_version": SCORING_VERSION,
        "python_version": platform.python_version(),
        "platform": platform.platform(),
        "threads": threads,
        "max_correction_passes": max_correction_passes,
        "provider_limits": limits,
    }


def _provider(args):
    if not args.provider_run:
        if any(getattr(args, key, None) is not None for key in (
            "max_provider_calls", "max_provider_input_tokens", "max_provider_output_tokens", "max_provider_cost_usd",
        )):
            raise ValueError("Provider limits require --provider-run")
        return None, None, None
    from pydantic import ValidationError

    from configs.end_to_end import GENERATOR_MAX_OUTPUT_TOKENS, GENERATOR_MODEL_ID
    from configs.settings import settings
    from src.generation.answer_generator import GroqAnswerGenerator
    from src.generation.grounded_writer import ProviderLimits
    from src.generation.groq_translation import GroqTranslator

    try:
        limits = ProviderLimits(
            max_calls=args.max_provider_calls,
            max_input_tokens=args.max_provider_input_tokens,
            max_output_tokens=args.max_provider_output_tokens,
            max_cost_usd=args.max_provider_cost_usd,
            max_evidence_tokens=args.max_provider_evidence_tokens or 4096,
        )
    except ValidationError as error:
        raise ValueError("--provider-run needs positive call, token, and cost limits") from error
    key = settings.groq_api_key.get_secret_value()
    if not key:
        raise ValueError("--provider-run requires GROQ_API_KEY in the environment or local .env")
    generator = GroqAnswerGenerator(
        api_key=key,
        model_id=GENERATOR_MODEL_ID,
        max_output_tokens=min(GENERATOR_MAX_OUTPUT_TOKENS, limits.max_output_tokens),
        timeout_seconds=10.0,
    )
    return generator, limits, GroqTranslator(client=generator.client)


def _usage_snapshot(runtime, translator) -> dict:
    graph = getattr(runtime, "graph", runtime)
    writer = getattr(graph, "provider_writer", None)
    writer_usage = writer.usage if writer is not None else None
    translation_usage = getattr(translator, "usage", None)
    return {
        "provider_calls": writer_usage.attempted_calls if writer_usage else 0,
        "provider_responses": writer_usage.responses if writer_usage else 0,
        "provider_input_tokens": writer_usage.observed_input_tokens if writer_usage else 0,
        "provider_output_tokens": writer_usage.observed_output_tokens if writer_usage else 0,
        "provider_reported_cost_usd": writer_usage.reported_cost_usd if writer_usage else Decimal(0),
        "provider_reserved_cost_usd": writer_usage.cost_upper_bound_usd if writer_usage else Decimal(0),
        "translation_calls": translation_usage.attempted_calls if translation_usage else 0,
        "translation_responses": translation_usage.responses if translation_usage else 0,
        "translation_input_tokens": translation_usage.prompt_tokens if translation_usage else 0,
        "translation_output_tokens": translation_usage.completion_tokens if translation_usage else 0,
        "translation_cost_usd": translation_usage.estimated_cost_usd if translation_usage else Decimal(0),
    }


def _usage_delta(before: dict, after: dict) -> dict:
    return {
        key: str(value - before[key]) if isinstance(value, Decimal)
        else value - before[key]
        for key, value in after.items()
    }


def _add_provider_options(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--provider-run", action="store_true",
                        help="Use Groq GPT-OSS 120B for eligible narrative answers and Vietnamese translation")
    parser.add_argument("--max-provider-calls", type=int)
    parser.add_argument("--max-provider-input-tokens", type=int)
    parser.add_argument("--max-provider-output-tokens", type=int)
    parser.add_argument("--max-provider-cost-usd", type=Decimal)
    parser.add_argument("--max-provider-evidence-tokens", type=int)


def _prediction_digest(row: dict) -> str:
    payload = {key: value for key, value in row.items() if key != "prediction_sha256"}
    return canonical_sha256(payload)


def _read_checkpoint(path: Path, manifest: dict, questions: list[dict]) -> tuple[set[str], bool]:
    """Validate a resumable receipt and repair only a torn final JSONL record."""
    raw = path.read_bytes()
    if not raw.endswith(b"\n"):
        boundary = raw.rfind(b"\n") + 1
        tail = raw[boundary:]
        try:
            json.loads(tail)
        except (UnicodeDecodeError, json.JSONDecodeError):
            with path.open("r+b") as stream:
                stream.truncate(boundary)
                stream.flush()
                os.fsync(stream.fileno())
            raw = raw[:boundary]
        else:
            with path.open("ab") as stream:
                stream.write(b"\n")
                stream.flush()
                os.fsync(stream.fileno())
            raw += b"\n"
    lines = raw.splitlines(keepends=True)
    if len(lines) < 1 or json.loads(lines[0]) != manifest:
        raise ValueError("Prediction checkpoint belongs to different frozen inputs or configuration")
    expected_ids = {row["case_id"] for row in questions}
    expected_ids_sha = canonical_sha256(sorted(expected_ids))
    completed: set[str] = set()
    records_hash = hashlib.sha256()
    saw_complete = False
    for index, raw_line in enumerate(lines[1:], start=1):
        row = json.loads(raw_line)
        if row.get("type") == "complete":
            if saw_complete or index != len(lines) - 1:
                raise ValueError("Completion marker must be the last unique record")
            if (row.get("case_count") != len(expected_ids) or row.get("case_ids_sha256") != expected_ids_sha
                    or row.get("prediction_records_sha256") != f"sha256:{records_hash.hexdigest()}"
                    or completed != expected_ids):
                raise ValueError("Prediction completion marker does not match its records")
            saw_complete = True
            continue
        if saw_complete or row.get("type") != "prediction" or not isinstance(row.get("case_id"), str):
            raise ValueError("Malformed prediction checkpoint")
        if row.get("prediction_sha256") != _prediction_digest(row):
            raise ValueError("Prediction record checksum mismatch")
        case_id = row["case_id"]
        if case_id not in expected_ids or case_id in completed:
            raise ValueError("Prediction checkpoint contains an unknown or duplicate case")
        answer_digest = canonical_sha256(row.get("answer"))
        if row.get("answer_sha256") != answer_digest:
            raise ValueError(f"Prediction answer checksum mismatch for {case_id}")
        completed.add(case_id)
        records_hash.update(raw_line)
    return completed, saw_complete


def _stage_trace_summary(traces: list) -> list[dict]:
    return [
        {
            "stage": trace.stage,
            "status": str(trace.status),
            "duration_ms": round((trace.end_time - trace.start_time).total_seconds() * 1000, 3),
            "tool_calls": trace.tool_calls,
            "retrieval_calls": trace.retrieval_calls,
            "llm_calls": trace.llm_calls,
        }
        for trace in traces
    ]


def _retriever_stage_totals(calls: list[dict]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for key in STAGE_KEYS:
        values = [float(call["stages_ms"][key]) for call in calls if key in (call.get("stages_ms") or {})]
        if values:
            totals[key] = round(sum(values), 3)
    return totals


def _predict(args) -> None:
    bundle = args.bundle.resolve()
    questions = _read_questions(args.questions)
    timing_output: Path | None = getattr(args, "timing_output", None)
    if timing_output is not None and timing_output.exists():
        raise FileExistsError(f"Refusing to overwrite timing receipt: {timing_output}")
    generator, provider_limits, translator = _provider(args)
    manifest = _manifest(
        bundle, args.questions, args.retrieval_policy,
        model_id=generator.model_id if generator is not None else None,
        workspace_kind=args.workspace_kind,
        p1_run=args.p1_run,
        statement_pages=args.statement_pages,
        retrieval_sidecar_dir=args.retrieval_sidecar_dir,
        threads=args.threads,
        max_correction_passes=args.max_correction_passes,
        provider_limits=provider_limits,
    )
    completed: set[str] = set()
    finished = False
    if args.output.exists():
        completed, finished = _read_checkpoint(args.output, manifest, questions)
        if finished:
            if timing_output is not None:
                raise ValueError("--timing-output requires a fresh prediction output path")
            print(f"Existing complete receipt: {args.output}")
            return
        if timing_output is not None and completed:
            raise ValueError("--timing-output cannot be combined with a partial prediction checkpoint")
    if args.workspace_kind == "sec":
        from src.runtime.filing_bundle import load_filing_runtime

        runtime = load_filing_runtime(
            bundle, retrieval_policy=args.retrieval_policy, generator=generator,
            retrieval_sidecar_dir=args.retrieval_sidecar_dir,
            provider_limits=provider_limits, max_correction_passes=args.max_correction_passes,
        )
    else:
        from src.runtime.financebench_workspace import load_financebench_runtime

        runtime = load_financebench_runtime(
            bundle, args.questions, retrieval_policy=args.retrieval_policy, generator=generator,
            provider_limits=provider_limits, max_correction_passes=args.max_correction_passes,
            p1_run=args.p1_run, statement_pages=args.statement_pages, threads=args.threads,
            retrieval_sidecar_dir=args.retrieval_sidecar_dir,
        )
    retriever = getattr(getattr(runtime, "graph", None), "retriever", None)
    recorder: RetrievalTimingRecorder | None = None
    warmup_ms: float | None = None
    if timing_output is not None and retriever is not None and hasattr(retriever, "timing_recorder"):
        warmup_started = perf_counter()
        if hasattr(retriever, "retrieve"):
            retriever.retrieve(WARMUP_QUERY, top_k=1)
        warmup_ms = round((perf_counter() - warmup_started) * 1000, 3)
        recorder = RetrievalTimingRecorder()
        retriever.timing_recorder = recorder
    args.output.parent.mkdir(parents=True, exist_ok=True)
    if not args.output.exists():
        with args.output.open("xb") as stream:
            stream.write(canonical_json_bytes(manifest) + b"\n")
            stream.flush()
            os.fsync(stream.fileno())
    timing_stream = None
    timing_digest = hashlib.sha256()
    timing_case_ids: list[str] = []
    timing_retrieval_total = 0
    timing_tool_total = 0
    if timing_output is not None:
        timing_output.parent.mkdir(parents=True, exist_ok=True)
        timing_stream = timing_output.open("xb")
        timing_manifest = {
            **manifest,
            "type": "manifest",
            "schema": TIMING_SCHEMA,
            "predictions_file": str(args.output.resolve()),
            "warmup_ms": warmup_ms,
        }
        timing_stream.write(canonical_json_bytes(timing_manifest) + b"\n")
        timing_stream.flush()
        os.fsync(timing_stream.fileno())

    try:
        with args.output.open("ab") as stream:
            for row in questions:
                if row["case_id"] in completed:
                    continue
                usage_before = _usage_snapshot(runtime, translator)
                stage_traces: list = []
                if recorder is not None:
                    recorder.drain()
                started = perf_counter()
                execution = answer_question(
                    runtime, row["question"], language=row.get("language", "auto"),
                    mode=row.get("mode", "auto"), translator=translator,
                    on_stage_trace=stage_traces.append if timing_stream is not None else None,
                )
                wall_time_ms = round((perf_counter() - started) * 1000, 3)
                drained_calls = recorder.drain() if recorder is not None else []
                provider_delta = _usage_delta(usage_before, _usage_snapshot(runtime, translator))
                public_answer = public_result(execution)
                prediction = {
                    "type": "prediction",
                    "case_id": row["case_id"],
                    "question": row["question"],
                    "language": row.get("language", "auto"),
                    "answer": public_answer,
                    "provider_usage": provider_delta,
                    "wall_time_ms": wall_time_ms,
                }
                prediction["answer_sha256"] = canonical_sha256(prediction["answer"])
                prediction["prediction_sha256"] = _prediction_digest(prediction)
                stream.write(canonical_json_bytes(prediction) + b"\n")
                stream.flush()
                os.fsync(stream.fileno())
                completed.add(row["case_id"])
                if timing_stream is not None:
                    retrieve_calls = [call for call in drained_calls if call.get("method") == "retrieve"]
                    direct_calls = [call for call in drained_calls if call.get("method") == "retrieve_statement_candidates"]
                    usage = public_answer.get("usage") or {}
                    case_retrieval_calls = int(usage.get("retrieval_calls", 0))
                    case_tool_calls = int(usage.get("tool_calls", 0))
                    timing_retrieval_total += case_retrieval_calls
                    timing_tool_total += case_tool_calls
                    timing_record = {
                        "type": "timing",
                        "case_id": row["case_id"],
                        "route": public_answer.get("route"),
                        "status": public_answer.get("status"),
                        "source_capability": public_answer.get("source_capability"),
                        "wall_time_ms": wall_time_ms,
                        "graph_wall_time_ms": round(float(usage.get("wall_time_ms", 0.0)), 3),
                        "retrieval_calls": case_retrieval_calls,
                        "tool_calls": case_tool_calls,
                        "llm_calls": int(usage.get("llm_calls", 0)),
                        "provider_calls": int(provider_delta.get("provider_calls", 0)),
                        "translation_calls": int(provider_delta.get("translation_calls", 0)),
                        "stage_traces": _stage_trace_summary(stage_traces),
                        "retriever_call_count": len(retrieve_calls),
                        "direct_statement_call_count": len(direct_calls),
                        "retriever_total_ms": round(sum(float(call["total_ms"]) for call in retrieve_calls), 3),
                        "direct_statement_total_ms": round(sum(float(call["total_ms"]) for call in direct_calls), 3),
                        "retriever_stage_totals_ms": _retriever_stage_totals(retrieve_calls),
                        "retriever_calls": drained_calls,
                    }
                    payload = canonical_json_bytes(timing_record) + b"\n"
                    timing_stream.write(payload)
                    timing_stream.flush()
                    os.fsync(timing_stream.fileno())
                    timing_digest.update(payload)
                    timing_case_ids.append(row["case_id"])
            if completed != {row["case_id"] for row in questions}:
                raise ValueError("Prediction run ended without covering every question")
            records = [
                json.loads(line) for line in args.output.read_text(encoding="utf-8").splitlines()[1:]
                if line.strip() and json.loads(line).get("type") == "prediction"
            ]
            records_sha = hashlib.sha256(b"".join(canonical_json_bytes(row) + b"\n" for row in records)).hexdigest()
            complete = {
                "type": "complete",
                "case_count": len(completed),
                "case_ids_sha256": canonical_sha256(sorted(completed)),
                "prediction_records_sha256": f"sha256:{records_sha}",
            }
            stream.write(canonical_json_bytes(complete) + b"\n")
            stream.flush()
            os.fsync(stream.fileno())
        if timing_stream is not None:
            timing_complete = {
                "type": "complete",
                "case_count": len(timing_case_ids),
                "case_ids_sha256": canonical_sha256(sorted(timing_case_ids)),
                "timing_records_sha256": f"sha256:{timing_digest.hexdigest()}",
                "prediction_sha256": sha256_file(args.output),
                "retrieval_call_total": timing_retrieval_total,
                "tool_call_total": timing_tool_total,
            }
            timing_stream.write(canonical_json_bytes(timing_complete) + b"\n")
            timing_stream.flush()
            os.fsync(timing_stream.fileno())
    finally:
        if timing_stream is not None:
            timing_stream.close()
        if recorder is not None and retriever is not None:
            retriever.timing_recorder = None


def _score(args) -> None:
    from pydantic import TypeAdapter

    with args.predictions.open(encoding="utf-8") as stream:
        manifest = json.loads(next(stream))
        remaining_lines = [line for line in stream if line.strip()]
        parsed = [json.loads(line) for line in remaining_lines]
    if manifest.get("schema") != "filingscope-predictions-v2":
        raise ValueError("Scoring requires an integrity-checked v2 prediction receipt")
    predictions = [row for row in parsed if row.get("type") == "prediction"]
    complete_rows = [row for row in parsed if row.get("type") == "complete"]
    if len(complete_rows) != 1 or parsed[-1] is not complete_rows[0]:
        raise ValueError("Scoring requires a complete prediction receipt")
    prediction_ids = [row.get("case_id") for row in predictions]
    reconstructed_questions = [{"case_id": case_id} for case_id in prediction_ids]
    completed, finished = _read_checkpoint(args.predictions, manifest, reconstructed_questions)
    if not finished or completed != set(prediction_ids):
        raise ValueError("Prediction receipt failed completion validation")
    labels = TypeAdapter(list[ScoredCase]).validate_json(args.judgments.read_bytes())
    prediction_map = {row["case_id"]: row for row in predictions}
    if len(prediction_map) != len(predictions) or prediction_map.keys() != {row.case_id for row in labels}:
        raise ValueError("Predictions and adjudications must cover the same unique question IDs")
    for label in labels:
        prediction = prediction_map[label.case_id]
        if label.prediction_sha256 is None or label.prediction_sha256 != prediction["prediction_sha256"]:
            raise ValueError(f"Adjudication is not bound to the immutable prediction for {label.case_id}")
        result = prediction["answer"]
        released = result["status"] in {"VERIFIED", "PARTIAL"}
        if released != label.released:
            raise ValueError(f"Adjudication release status differs for {label.case_id}")
        if label.released and label.claims is not None:
            actual_claims = {
                claim["id"]: claim for claim in (result.get("verification") or {}).get("claims", [])
            }
            adjudicated_claims = {claim.claim_id: claim for claim in label.claims}
            if actual_claims.keys() != adjudicated_claims.keys():
                raise ValueError(f"Claim adjudications do not match prediction claims for {label.case_id}")
            available_sources = {source["id"] for source in result.get("sources", [])}
            for claim_id, adjudication in adjudicated_claims.items():
                actual = actual_claims[claim_id]
                source_ids = set(actual.get("source_ids", []))
                judged_ids = {citation.citation_id for citation in adjudication.citations}
                if not judged_ids <= available_sources or judged_ids != source_ids:
                    raise ValueError(f"Citation adjudications do not match prediction evidence for {label.case_id}/{claim_id}")
                if adjudication.calculation_id != actual.get("calculation_id"):
                    raise ValueError(f"Calculation adjudication does not match prediction for {label.case_id}/{claim_id}")
        if label.released and label.numeric_applicable and label.numeric_checks is not None:
            calculation_ids = {item["id"] for item in result.get("calculations", [])}
            if any(claim.calculation_id is not None and claim.calculation_id not in calculation_ids
                   for claim in label.claims or ()):
                raise ValueError(f"Numeric adjudication references an unknown calculation for {label.case_id}")
    scored = score_primary_metrics(labels)
    timing = sorted(row["wall_time_ms"] for row in predictions)
    result = {
        "schema": "filingscope-score-v1",
        "prediction_manifest": manifest,
        "prediction_sha256": sha256_file(args.predictions),
        "judgments_sha256": sha256_file(args.judgments),
        "metrics": scored,
        "latency_ms": {
            "count": len(timing),
            "p50": timing[(len(timing) - 1) // 2],
            "p95": timing[max(0, int(len(timing) * 0.95 + 0.999999) - 1)],
        },
        "provider_usage": {
            "answer_calls": sum(row["provider_usage"]["provider_calls"] for row in predictions),
            "translation_calls": sum(row["provider_usage"]["translation_calls"] for row in predictions),
            "input_tokens": sum(row["provider_usage"]["provider_input_tokens"] +
                                 row["provider_usage"]["translation_input_tokens"] for row in predictions),
            "output_tokens": sum(row["provider_usage"]["provider_output_tokens"] +
                                  row["provider_usage"]["translation_output_tokens"] for row in predictions),
            "answer_cost_usd": str(sum((Decimal(row["provider_usage"]["provider_reported_cost_usd"])
                                         for row in predictions), Decimal(0))),
            "translation_cost_usd": str(sum((Decimal(row["provider_usage"]["translation_cost_usd"])
                                              for row in predictions), Decimal(0))),
        },
    }
    args.output.parent.mkdir(parents=True, exist_ok=True)
    if args.output.exists():
        raise ValueError("Score output already exists; choose a fresh path")
    args.output.write_bytes(canonical_json_bytes(result) + b"\n")
    print(json.dumps(scored["primary"], sort_keys=True))


def _score_public_replay(args) -> None:
    """Re-score the public FinanceBench gold only at this explicit evaluation boundary."""
    from src.evaluation.answer_metrics import score_numeric_answer
    from src.evaluation.replay_comparison import (
        claim_linked_zero_based_pages,
        evaluate_final_result_and_format,
    )

    manifest = json.loads(args.predictions.read_text(encoding="utf-8").splitlines()[0])
    questions = _read_questions(args.questions)
    completed, finished = _read_checkpoint(args.predictions, manifest, questions)
    if not finished or manifest.get("workspace_kind") != "financebench":
        raise ValueError("Public scoring requires a complete FinanceBench prediction receipt")
    runtime = args.bundle.resolve()
    workspace_manifest = json.loads((runtime / "workspace.json").read_bytes())
    inputs = json.loads((runtime / "inputs.json").read_bytes())
    labels_path = runtime.parent / "scoring" / "labels.json"
    if (manifest.get("workspace_sha256") != sha256_file(runtime / "workspace.json")
            or manifest.get("questions_sha256") != sha256_file(args.questions)
            or workspace_manifest.get("inputs_sha256") != sha256_file(runtime / "inputs.json")):
        raise ValueError("Public scoring inputs differ from the prediction receipt")
    labels = json.loads(labels_path.read_bytes())
    split_name = args.questions.stem
    if (not completed <= set(labels)
            or any(labels[case_id].get("split") != split_name for case_id in completed)):
        raise ValueError("Public labels do not match the predicted FinanceBench split")
    predictions = {}
    for line in args.predictions.read_text(encoding="utf-8").splitlines()[1:]:
        row = json.loads(line)
        if row.get("type") == "prediction":
            predictions[row["case_id"]] = row
    if predictions.keys() != completed:
        raise ValueError("Prediction rows do not cover the frozen questions")

    question_by_id = {item["case_id"]: item["question"] for item in questions}
    requirement_extractor = EvidenceRequirementExtractor()
    details = {}
    grouped: dict[str, list[dict]] = {"overall": []}
    for case_id in sorted(completed):
        label = labels[case_id]
        prediction = predictions[case_id]
        result = prediction["answer"]
        scored = score_numeric_answer(result["answer"], label["answer"])
        requirements = requirement_extractor.extract(question_by_id[case_id])
        requested_unit_scored = score_numeric_answer_in_requested_units(
            result["answer"], label["answer"],
            requested_scale=requirements.requested_scale,
            requested_currency=requirements.requested_currency,
        )
        gold = {(row["doc_name"], row["evidence_page_num"]) for row in label["evidence"]}
        # Public source receipts use one-based PDF pages; FinanceBench gold uses
        # zero-based physical page indices, matching PDF ingestion.
        observed = _zero_based_public_source_pages(result.get("sources", []))
        hits = gold & observed
        claim_linked = claim_linked_zero_based_pages(result)
        claim_linked_hits = gold & claim_linked
        typed_eval = evaluate_final_result_and_format(
            question=question_by_id[case_id],
            answer=result["answer"],
            gold_answer=label["answer"],
            requested_scale=requirements.requested_scale,
        )
        usage = result.get("usage") or {}
        retrieval_calls = int(usage.get("retrieval_calls", 0))
        tool_calls = int(usage.get("tool_calls", 0))
        route = result.get("route")
        route_eligible = route != "UNSUPPORTED"
        retriever_invoked = retrieval_calls > 0
        row = {
            "case_id": case_id,
            "split": label["split"],
            "route": route,
            "route_eligible": route_eligible,
            "retrieval_calls": retrieval_calls,
            "tool_calls": tool_calls,
            "retriever_invoked": retriever_invoked,
            "status": result["status"],
            "released": result["status"] in {"VERIFIED", "PARTIAL"},
            "numeric_scored": scored["scored"],
            "numeric_exact": scored["exact_match"],
            "numeric_true_positives": scored["true_positive_count"],
            "predicted_numeric_count": scored["predicted_numeric_count"],
            "gold_numeric_count": scored["gold_numeric_count"],
            "requested_unit_numeric_scored": requested_unit_scored["scored"],
            "requested_unit_numeric_exact": requested_unit_scored["exact_match"],
            "requested_unit_numeric_true_positives": requested_unit_scored["true_positive_count"],
            "requested_unit_predicted_numeric_count": requested_unit_scored["predicted_numeric_count"],
            "requested_unit_gold_numeric_count": requested_unit_scored["gold_numeric_count"],
            "typed_final_result_scored": typed_eval["typed_scored"],
            "typed_final_result_exact": typed_eval["typed_final_result_exact"],
            "requested_format_adherent": typed_eval["requested_format_adherent"],
            "gold_evidence_page_count": len(gold),
            "source_page_count": len(observed),
            "gold_evidence_pages_found": len(hits),
            "gold_evidence_page_recall": len(hits) / len(gold) if gold else None,
            "all_gold_evidence_pages_present": hits == gold,
            "claim_linked_source_page_count": len(claim_linked),
            "claim_linked_gold_evidence_pages_found": len(claim_linked_hits),
            "claim_linked_gold_page_recall": len(claim_linked_hits) / len(gold) if gold else None,
            "claim_linked_all_gold_evidence_pages_present": bool(gold) and claim_linked_hits == gold,
            "wall_time_ms": prediction["wall_time_ms"],
        }
        details[case_id] = row
        grouped["overall"].append(row)
        grouped.setdefault(label["split"], []).append(row)
        if route_eligible:
            grouped.setdefault("route_eligible", []).append(row)
        if retriever_invoked:
            grouped.setdefault("retriever_invoked", []).append(row)

    def aggregate(rows: list[dict]) -> dict:
        numeric = [row for row in rows if row["numeric_scored"]]
        requested_unit_numeric = [row for row in rows if row["requested_unit_numeric_scored"]]
        times = sorted(row["wall_time_ms"] for row in rows)
        status_counts: dict[str, int] = {}
        for row in rows:
            status_counts[row["status"]] = status_counts.get(row["status"], 0) + 1
        return {
            "case_count": len(rows),
            "route_eligible_count": sum(bool(row["route_eligible"]) for row in rows),
            "retriever_invoked_count": sum(bool(row["retriever_invoked"]) for row in rows),
            "retrieval_call_total": sum(int(row["retrieval_calls"]) for row in rows),
            "tool_call_total": sum(int(row["tool_calls"]) for row in rows),
            "status_counts": status_counts,
            "answer_coverage": sum(row["released"] for row in rows) / len(rows) if rows else 0.0,
            "legacy_numeric_exact": {
                "numerator": sum(row["numeric_exact"] is True for row in numeric),
                "denominator": len(numeric),
                "value": (sum(row["numeric_exact"] is True for row in numeric) / len(numeric)
                          if numeric else None),
            },
            "legacy_numeric_exact_on_released": {
                "numerator": sum(row["numeric_exact"] is True and row["released"] for row in numeric),
                "denominator": sum(row["released"] for row in numeric),
                "value": (sum(row["numeric_exact"] is True and row["released"] for row in numeric)
                          / sum(row["released"] for row in numeric) if any(row["released"] for row in numeric) else None),
            },
            "requested_unit_numeric_exact": {
                "numerator": sum(row["requested_unit_numeric_exact"] is True for row in requested_unit_numeric),
                "denominator": len(requested_unit_numeric),
                "value": (sum(row["requested_unit_numeric_exact"] is True for row in requested_unit_numeric)
                          / len(requested_unit_numeric) if requested_unit_numeric else None),
            },
            "requested_unit_numeric_exact_on_released": {
                "numerator": sum(row["requested_unit_numeric_exact"] is True and row["released"]
                                 for row in requested_unit_numeric),
                "denominator": sum(row["released"] for row in requested_unit_numeric),
                "value": (sum(row["requested_unit_numeric_exact"] is True and row["released"]
                              for row in requested_unit_numeric)
                          / sum(row["released"] for row in requested_unit_numeric)
                          if any(row["released"] for row in requested_unit_numeric) else None),
            },
            "final_source_gold_page_recall": (
                sum(row["gold_evidence_page_recall"] or 0 for row in rows) / len(rows) if rows else 0.0
            ),
            "all_gold_evidence_pages_present": sum(row["all_gold_evidence_pages_present"] for row in rows),
            "claim_linked_gold_page_recall": (
                sum(row["claim_linked_gold_page_recall"] or 0 for row in rows) / len(rows) if rows else 0.0
            ),
            "claim_linked_all_gold_evidence_pages_present": sum(
                row["claim_linked_all_gold_evidence_pages_present"] for row in rows
            ),
            "typed_final_result_exact_on_released": {
                "numerator": sum(row["typed_final_result_exact"] is True and row["released"] for row in rows),
                "denominator": sum(row["typed_final_result_scored"] is True and row["released"] for row in rows),
            },
            "requested_format_adherent_on_released": {
                "numerator": sum(row["requested_format_adherent"] is True and row["released"] for row in rows),
                "denominator": sum(row["requested_format_adherent"] is not None and row["released"] for row in rows),
            },
            "latency_ms": {
                "p50": times[(len(times) - 1) // 2] if times else None,
                "p95": times[max(0, int(len(times) * 0.95 + 0.999999) - 1)] if times else None,
            },
        }

    score = {
        "schema": "filingscope-financebench-public-replay-v4",
        "prediction_sha256": sha256_file(args.predictions),
        "prediction_manifest": manifest,
        "labels_sha256": sha256_file(labels_path),
        "runtime_inputs_sha256": sha256_file(runtime / "inputs.json"),
        "scope_note": "Public benchmark numeric parsing and final source page coverage; not a blinded human answer-quality judgment.",
        "groups": {name: aggregate(rows) for name, rows in grouped.items()},
        "cases": details,
    }
    args.output.parent.mkdir(parents=True, exist_ok=True)
    if args.output.exists():
        raise ValueError("Score output already exists; choose a fresh path")
    args.output.write_bytes(canonical_json_bytes(score) + b"\n")
    print(json.dumps(score["groups"]["development"], sort_keys=True))


def _report(args) -> None:
    scored = json.loads(args.score.read_bytes())
    if str(scored.get("schema", "")).startswith("filingscope-financebench-public-replay-v"):
        groups = scored["groups"]
        lines = [
            "# FilingScope FinanceBench public replay",
            "",
            f"Prediction SHA-256: `{scored['prediction_sha256']}`",
            f"Labels SHA-256: `{scored['labels_sha256']}`",
            f"Model: `{scored['prediction_manifest']['answer_model_id']}`",
            "",
            scored["scope_note"],
            "",
            "| Split | Cases | Status counts | Numeric exact | Answer coverage | Final source gold-page recall | p50 / p95 ms |",
            "| --- | ---: | --- | ---: | ---: | ---: | ---: |",
        ]
        for name in ("development", "validation", "held_out", "overall", "route_eligible", "retriever_invoked"):
            if name not in groups:
                continue
            group = groups[name]
            exact = group["legacy_numeric_exact"]
            lines.append(
                f"| {name} | {group['case_count']} | `{json.dumps(group['status_counts'], sort_keys=True)}` "
                f"| {exact['numerator']}/{exact['denominator']} "
                f"| {group['answer_coverage']:.3f} | {group['final_source_gold_page_recall']:.3f} "
                f"| {group['latency_ms']['p50']:.1f} / {group['latency_ms']['p95']:.1f} |"
            )
        lines.extend(["", "Public replay results are not independent human acceptance judgments.", ""])
        content = "\n".join(lines)
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(content, encoding="utf-8")
        print(args.output)
        return
    metrics = scored["metrics"]["primary"]
    def show(name: str) -> str:
        item = metrics[name]
        denominator = item["denominator"]
        return f"{item['numerator']}/{denominator}" if denominator else "N/A"

    content = "\n".join([
        "# FilingScope benchmark report",
        "",
        f"Prediction SHA-256: `{scored['prediction_sha256']}`",
        "",
        "| Metric | Numerator / denominator | Rate |",
        "| --- | ---: | ---: |",
        f"| Grounded answer accuracy | {show('grounded_exact_accuracy')} | {metrics['grounded_exact_accuracy']['value']} |",
        f"| Answer coverage | {show('answer_coverage')} | {metrics['answer_coverage']['value']} |",
        f"| Incorrect or unsupported release risk | {show('incorrect_or_unsupported_release_risk')} | {metrics['incorrect_or_unsupported_release_risk']['value']} |",
        f"| Latency p50 / p95 | {scored['latency_ms']['p50']} / {scored['latency_ms']['p95']} ms | — |",
        f"| GPT-OSS 120B answer cost | {scored['provider_usage']['answer_cost_usd']} USD | — |",
        f"| Translation cost | {scored['provider_usage']['translation_cost_usd']} USD | — |",
        "",
    ])
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(content, encoding="utf-8")
    print(args.output)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    setup = commands.add_parser("prepare")
    setup.add_argument("--source", type=Path, default=Path("data/financebench"))
    setup.add_argument("--output", type=Path, required=True)
    rank = commands.add_parser("rank")
    rank.add_argument("--inputs", type=Path, required=True)
    rank.add_argument("--output", type=Path, required=True)
    score = commands.add_parser("score-pages")
    score.add_argument("--bundle", type=Path, required=True)
    score.add_argument("--ranking", type=Path, required=True)
    score.add_argument("--ranking-sha256", required=True)
    score.add_argument("--output", type=Path, required=True)
    ask = commands.add_parser("ask", help="Ask one question through the shared application runtime")
    ask.add_argument("--bundle", type=Path, required=True)
    ask.add_argument("--question", required=True)
    ask.add_argument("--language", choices=("auto", "vi", "en"), default="auto")
    ask.add_argument("--mode", choices=("auto", "research"), default="auto")
    ask.add_argument("--workspace-kind", choices=("sec", "financebench"), default="sec")
    ask.add_argument("--retrieval-policy", choices=tuple(sorted(RETRIEVAL_POLICIES)), default="statement")
    ask.add_argument("--retrieval-sidecar-dir", type=Path,
                     help="Verified FTS5 directory (defaults to bundle/index for SEC bundles)")
    ask.add_argument("--p1-run", type=Path, default=Path("data/financebench/runs/3ea92c895826e46ccf03ee52248771cc83e779e90b1660c390d29f2c4abfd18f"))
    ask.add_argument("--statement-pages", type=Path)
    ask.add_argument("--threads", type=int, default=6)
    ask.add_argument("--max-correction-passes", type=int, choices=(0, 1), default=1)
    _add_provider_options(ask)
    predict = commands.add_parser("predict", help="Run or resume label-free questions against a filing bundle")
    predict.add_argument("--bundle", type=Path, required=True)
    predict.add_argument("--questions", type=Path, required=True)
    predict.add_argument("--output", type=Path, required=True)
    predict.add_argument("--workspace-kind", choices=("sec", "financebench"), default="sec")
    predict.add_argument("--retrieval-policy", choices=tuple(sorted(RETRIEVAL_POLICIES)), default="statement")
    predict.add_argument("--retrieval-sidecar-dir", type=Path,
                         help="Verified FTS5 directory (defaults to bundle/index for SEC bundles)")
    predict.add_argument("--p1-run", type=Path, default=Path("data/financebench/runs/3ea92c895826e46ccf03ee52248771cc83e779e90b1660c390d29f2c4abfd18f"))
    predict.add_argument("--statement-pages", type=Path)
    predict.add_argument("--threads", type=int, default=6)
    predict.add_argument("--max-correction-passes", type=int, choices=(0, 1), default=1)
    predict.add_argument(
        "--timing-output", type=Path,
        help="Optional benchmark-only JSONL receipt for per-stage graph and retriever timing",
    )
    _add_provider_options(predict)
    score_answers = commands.add_parser("score", help="Score predictions against explicit claim adjudications")
    score_answers.add_argument("--predictions", type=Path, required=True)
    score_answers.add_argument("--judgments", type=Path, required=True)
    score_answers.add_argument("--output", type=Path, required=True)
    public_score = commands.add_parser("score-public", help="Score a frozen FinanceBench public replay outside the runtime process")
    public_score.add_argument("--bundle", type=Path, required=True, help="Label-free FinanceBench runtime directory")
    public_score.add_argument("--questions", type=Path, required=True)
    public_score.add_argument("--predictions", type=Path, required=True)
    public_score.add_argument("--output", type=Path, required=True)
    report = commands.add_parser("report", help="Render a Markdown report from a scored run")
    report.add_argument("--score", type=Path, required=True)
    report.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    if args.command == "prepare":
        print(prepare(args.source, args.output))
    elif args.command == "rank":
        print(rank_dense(args.inputs, args.output))
    elif args.command == "score-pages":
        print(score_pages(args.bundle, args.ranking, args.ranking_sha256, args.output))
    elif args.command == "ask":
        generator, provider_limits, translator = _provider(args)
        if args.workspace_kind == "sec":
            from src.runtime.filing_bundle import load_filing_runtime

            runtime = load_filing_runtime(
                args.bundle, retrieval_policy=args.retrieval_policy,
                retrieval_sidecar_dir=args.retrieval_sidecar_dir,
                generator=generator, provider_limits=provider_limits,
                max_correction_passes=args.max_correction_passes,
            )
        else:
            from src.runtime.financebench_workspace import load_financebench_runtime

            runtime = load_financebench_runtime(
                args.bundle, args.bundle / "questions" / "development.jsonl",
                retrieval_policy=args.retrieval_policy, generator=generator, provider_limits=provider_limits,
                max_correction_passes=args.max_correction_passes, p1_run=args.p1_run,
                statement_pages=args.statement_pages, threads=args.threads,
                retrieval_sidecar_dir=args.retrieval_sidecar_dir,
            )
        usage_before = _usage_snapshot(runtime, translator)
        execution = answer_question(
            runtime, args.question, language=args.language, mode=args.mode, translator=translator,
        )
        result = public_result(execution)
        result["provider_usage"] = _usage_delta(usage_before, _usage_snapshot(runtime, translator))
        print(json.dumps(result, ensure_ascii=False, sort_keys=True))
    elif args.command == "predict":
        _predict(args)
    elif args.command == "score":
        _score(args)
    elif args.command == "score-public":
        _score_public_replay(args)
    else:
        _report(args)


if __name__ == "__main__":
    main()
