"""Load the label-free FinanceBench runtime workspace."""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path

import torch

from configs.financebench import (
    FINANCEBENCH_GITHUB_REVISION,
    FINANCEBENCH_LICENSE,
    P1_CORPUS_FINGERPRINT,
    P1_EMBEDDING_REVISION,
    P1_INDEX_ID,
    P1_PAGE_CACHE,
    P1_RUN,
)
from src.agent.complexity_router import ComplexityRouter
from src.agent.specialist_graph import SpecialistResearchGraph
from src.research.corpus_map import CorpusMap
from src.retrieval.canonical_json import sha256_file
from src.retrieval.embedder import Embedder
from src.retrieval.financial_statement_ranker import FinancialStatementRanker
from src.retrieval.frozen_artifacts import load_frozen_corpus, load_frozen_vectors
from src.retrieval.frozen_dense import (
    CROSS_ENCODER_MODEL, CROSS_ENCODER_REVISION, FrozenDenseRetriever, RETRIEVAL_POLICIES,
)
from src.retrieval.pdf_page_cache import FrozenPdfPages
from src.retrieval.sparse_fts5 import SparseFts5Index


@dataclass(frozen=True)
class FinanceBenchRuntime:
    graph: SpecialistResearchGraph
    corpus_fingerprint: str
    index_id: str
    input_sha256: str
    question_sha256: str
    workspace_manifest_sha256: str
    retrieval_policy: str
    retrieval_manifest_sha256: str | None = None
    reranker_model_id: str | None = None
    reranker_revision: str | None = None


def _read(path: Path) -> dict:
    return json.loads(path.read_bytes())


def validate_workspace(workspace: Path, questions: Path) -> tuple[dict, dict]:
    """Validate the runtime-only manifest and that its questions are label-free."""
    workspace = workspace.resolve()
    manifest_path = workspace / "workspace.json"
    input_path = workspace / "inputs.json"
    acquisition_path = workspace / "acquisition_manifest.json"
    manifest = _read(manifest_path)
    inputs = _read(input_path)
    acquisition = _read(acquisition_path)
    if manifest.get("schema") != "filingscope-financebench-workspace-v1":
        raise ValueError("Unsupported FinanceBench workspace manifest")
    if manifest.get("license") != FINANCEBENCH_LICENSE:
        raise ValueError("Unexpected FinanceBench license")
    if sha256_file(input_path) != manifest.get("inputs_sha256"):
        raise ValueError("FinanceBench runtime inputs differ from the frozen workspace manifest")
    if sha256_file(acquisition_path) != manifest.get("acquisition_manifest_sha256"):
        raise ValueError("FinanceBench source provenance differs from the frozen workspace manifest")
    if (acquisition.get("dataset", {}).get("github_revision") != FINANCEBENCH_GITHUB_REVISION
            or acquisition.get("dataset", {}).get("license") != FINANCEBENCH_LICENSE):
        raise ValueError("FinanceBench source revision or license differs from the pinned dataset")
    if inputs.get("corpus") != P1_CORPUS_FINGERPRINT:
        raise ValueError("FinanceBench corpus fingerprint differs from the pinned runtime")
    if manifest.get("corpus_fingerprint") != P1_CORPUS_FINGERPRINT or manifest.get("index_id") != P1_INDEX_ID:
        raise ValueError("FinanceBench index identity differs from the pinned runtime")
    if set(inputs.get("documents", {})) != set(manifest.get("document_sha256", {})):
        raise ValueError("FinanceBench document manifest is incomplete")
    if inputs["documents"] != manifest["document_sha256"]:
        raise ValueError("FinanceBench document hashes differ from the frozen manifest")
    acquired_documents = {row["doc_name"]: row["sha256"] for row in acquisition.get("files", {}).get("source_pdfs", [])}
    if acquired_documents != inputs["documents"]:
        raise ValueError("FinanceBench document bytes differ from the acquisition manifest")
    source_questions = acquisition.get("files", {}).get("source_jsonl", {}).get("data/financebench_open_source.jsonl", {})
    if source_questions.get("sha256") != manifest.get("question_file_sha256"):
        raise ValueError("FinanceBench questions differ from the acquisition manifest")
    counts = manifest.get("split_counts", {})
    if (set(counts) != {"development", "validation", "held_out"}
            or any(type(count) is not int or count < 0 for count in counts.values())
            or sum(counts.values()) != len(inputs.get("questions", {}))):
        raise ValueError("Invalid FinanceBench split manifest")
    if not questions.resolve().is_relative_to(workspace):
        raise ValueError("FinanceBench questions must come from the label-free runtime workspace")
    question_sha = sha256_file(questions)
    try:
        split = questions.resolve().relative_to((workspace / "questions").resolve()).stem
    except ValueError as error:
        raise ValueError("FinanceBench questions path must be under runtime/questions") from error
    expected = manifest.get("question_files_sha256", {}).get(split)
    if expected is None or question_sha != expected:
        raise ValueError("FinanceBench question split differs from the frozen runtime manifest")
    rows = [json.loads(line) for line in questions.read_text(encoding="utf-8").splitlines() if line.strip()]
    if any(set(row) - {"case_id", "question", "language", "mode"} for row in rows):
        raise ValueError("Runtime questions contain evaluation labels or unapproved fields")
    ids = [row.get("case_id") for row in rows]
    if len(ids) != len(set(ids)) or len(rows) != manifest["split_counts"].get(split):
        raise ValueError("FinanceBench runtime question set is incomplete or duplicated")
    if any(case_id not in inputs["questions"] or inputs["questions"][case_id] != row.get("question")
           for case_id, row in zip(ids, rows, strict=True)):
        raise ValueError("FinanceBench question text differs from the frozen public input")
    return manifest, inputs


def load_financebench_runtime(
    workspace: Path,
    questions: Path,
    *,
    retrieval_policy: str = "statement",
    generator=None,
    provider_limits=None,
    max_correction_passes: int = 1,
    p1_run: Path = P1_RUN,
    statement_pages: Path | None = None,
    retrieval_sidecar_dir: Path | None = None,
    threads: int = 6,
) -> FinanceBenchRuntime:
    """Build the same D8 graph as the local app, without FinanceBench gold labels."""
    if retrieval_policy not in RETRIEVAL_POLICIES:
        raise ValueError(f"retrieval_policy must be one of {sorted(RETRIEVAL_POLICIES)}")
    if not 1 <= threads <= 16:
        raise ValueError("threads must be between 1 and 16")
    manifest, inputs = validate_workspace(workspace, questions)
    torch.set_num_threads(threads)
    chunks = load_frozen_corpus(p1_run, index_id=P1_INDEX_ID, fingerprint=P1_CORPUS_FINGERPRINT)
    documents = {row["doc_name"] for row in chunks}
    if documents != set(inputs["documents"]):
        raise ValueError("Frozen FinanceBench index documents differ from the runtime inputs")
    vectors = load_frozen_vectors(
        p1_run, chunks, fingerprint=P1_CORPUS_FINGERPRINT,
        embedding_revision=P1_EMBEDDING_REVISION,
    )
    page_path = statement_pages or (P1_PAGE_CACHE if P1_PAGE_CACHE.is_file() else None)
    pages = FrozenPdfPages.from_run(page_path, p1_run) if page_path is not None else None
    if retrieval_policy != "dense" and pages is None:
        raise ValueError("statement-aware retrieval requires the pinned physical-page cache")
    router = ComplexityRouter(CorpusMap.from_chunks(chunks, index_generation_id=P1_INDEX_ID).with_cover_symbols(pages))
    trusted_documents = frozenset(inputs["documents"])
    ranker = (FinancialStatementRanker(
        pages, router.extractor, trusted_statement_documents=trusted_documents,
    ) if pages is not None and retrieval_policy != "dense" else None)
    sparse_index = None
    if retrieval_policy in {"hybrid_statement", "hybrid_statement_rerank", "adaptive_no_rerank", "adaptive", "adaptive_v2_no_rerank", "adaptive_v2"}:
        if retrieval_sidecar_dir is None:
            raise ValueError("Hybrid/adaptive retrieval requires --retrieval-sidecar-dir")
        if page_path is None:
            raise ValueError("Hybrid/adaptive retrieval requires the pinned physical-page cache")
        sparse_index = SparseFts5Index(
            retrieval_sidecar_dir,
            index_id=P1_INDEX_ID,
            corpus_fingerprint_value=P1_CORPUS_FINGERPRINT,
            chunks_sha256=sha256_file(p1_run / "corpus_chunks.jsonl"),
            pages_sha256=sha256_file(page_path),
        )
    reranker = None
    if retrieval_policy in {"statement_rerank", "hybrid_statement_rerank", "adaptive", "adaptive_v2"}:
        from sentence_transformers import CrossEncoder

        reranker = CrossEncoder(CROSS_ENCODER_MODEL, revision=CROSS_ENCODER_REVISION, device="cpu")
    retriever = FrozenDenseRetriever(
        chunks, vectors, Embedder(device="cpu", revision=P1_EMBEDDING_REVISION),
        pdf_pages=pages, statement_ranker=ranker, trusted_statement_documents=trusted_documents,
        retrieval_policy=retrieval_policy, sparse_index=sparse_index, reranker=reranker,
    )
    ticker_by_company: dict[str, str] = {}
    for chunk in chunks:
        company, ticker = chunk.get("company"), chunk.get("ticker")
        if isinstance(company, str) and isinstance(ticker, str):
            old = ticker_by_company.setdefault(company, ticker)
            if old != ticker:
                raise ValueError(f"FinanceBench company has conflicting tickers: {company}")
    graph = SpecialistResearchGraph(
        router=router,
        retriever=retriever,
        sec_client=None,
        ticker_by_company=ticker_by_company,
        generator=generator,
        provider_limits=provider_limits,
        max_correction_passes=max_correction_passes,
    )
    return FinanceBenchRuntime(
        graph=graph,
        corpus_fingerprint=manifest["corpus_fingerprint"],
        index_id=manifest["index_id"],
        input_sha256=manifest["inputs_sha256"],
        question_sha256=sha256_file(questions),
        workspace_manifest_sha256=sha256_file(workspace.resolve() / "workspace.json"),
        retrieval_policy=retrieval_policy,
        retrieval_manifest_sha256=sparse_index.manifest_sha256 if sparse_index else None,
        reranker_model_id=CROSS_ENCODER_MODEL if reranker else None,
        reranker_revision=CROSS_ENCODER_REVISION if reranker else None,
    )
