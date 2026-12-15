# FiSco — System Architecture

This document describes the current implemented architecture of **FiSco** (Financial Scope) based on direct inspection of the codebase, SQL migrations (`deploy/postgres/001`–`007`), runtime configuration (`configs/settings.py`), and deployment manifests (`deploy/docker-compose.yml`, `.github/workflows/backend.yml`).

Historical milestone design notes (P0–P5 and M1–M15) remain preserved in [`MILESTONE_HISTORY.md`](MILESTONE_HISTORY.md) and the individual milestone documents under `docs/`.

---

## 1. End-to-End System Overview

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="assets/fisco-system-architecture-dark.svg">
  <source media="(prefers-color-scheme: light)" srcset="assets/fisco-system-architecture-light.svg">
  <img alt="FiSco End-to-End System Architecture" src="assets/fisco-system-architecture-light.svg" width="100%">
</picture>

*Vector source: [`docs/assets/render_architecture.py`](assets/render_architecture.py).*

FiSco separates **evidence acquisition and research** from **deterministic computation, provenance tracking, and fail-closed claim verification**. Rather than delegating extraction, arithmetic, and citation generation simultaneously to an LLM, FiSco resolves structured financial statements deterministically whenever possible and invokes hosted LLM inference (`openai/gpt-oss-120b` via Groq) only as a bounded, budget-capped fallback for unresolved extraction or narrative synthesis.

---

## 2. Subsystem Inventory & Component Status

| Subsystem | Primary Code Paths | Status | Role |
|---|---|---|---|
| **Local Research UI & HTTP/NDJSON API** | `src/research_ui/`, `scripts/run_local_research.py` | Implemented (Default) | Loopback research server (`127.0.0.1:8765`), NDJSON stage streaming, PDF evidence drawer, Research Lab policy comparison, VN PDF upload, and `/api/metadata/*` endpoints. |
| **Enterprise Pilot API & Worker** | `src/enterprise/pilot_api.py`, `pilot_worker.py`, `auth_rbac.py`, `job_queue.py` | Opt-in (`--extra enterprise`) | Multi-user Starlette + Uvicorn ASGI service with OIDC/RBAC (`authlib`), watchlists, comparisons, briefs, audit logs, and lease-based background EDGAR job queue. |
| **MCP `stdio` Server** | `src/mcp/sec_server.py` | Optional (`--extra mcp`) | Exposes 10 JSON-RPC/MCP tools (`sec_find_filings`, `sec_search_evidence`, `sec_read_evidence`, `sec_answer_question`, `sec_peer_grid`, `sec_explain_margin_change`, `vn_find_filings`, `vn_answer_question`, `compare_cross_market`, `explain_metric_change`). |
| **Live-Formula Excel & Reporting** | `src/runtime/peer_grid_export.py`, `credit_review_memo.py`, `xlsx_recalc.py` | Implemented | Generates auditable `.xlsx` workbooks (`openpyxl`) with live Excel formulas verified via headless LibreOffice recalculation in CI. |
| **Agent Orchestration & Routing** | `src/runtime/application.py`, `src/agent/complexity_router.py`, `specialist_graph.py`, `specialists.py`, `adaptive_retrieval.py` | Implemented | Shared `answer_question()` entry, `ComplexityRouter` (`FAST` / `RESEARCH` / `UNSUPPORTED` + `RouteBudget`), LangGraph `StateGraph` with bounded `Send` parallel fan-out, and bounded follow-up retrieval. |
| **Planning & Financial Semantics** | `src/decision/financial_question_plan.py`, `requirement_extractor.py`, `financial_formula_compiler.py`, `statement_columns.py`, `policy.py` | Implemented | Compiles typed question plans, metric/period/scope requirements, formula DAGs, multi-column financial statement parsing, and `EvidenceDecisionLayer` (`ANSWER` / `RETRIEVE_MORE` / `ABSTAIN`). |
| **Deterministic Financial Engine** | `src/runtime/financial_operation_engine.py`, `sec_capability_ops.py`, `sec_disclosure_reader.py`, `financial_note_readers.py`, `vietnam_provider.py` | Implemented | Python `Decimal` execution of ratios, YoY/CAGR growth, Cash Conversion Cycle, Free Cash Flow, peer grids, margin bridges, and Vietnam VAS (`TT200 / TT49 / TT210`) computations. |
| **Retrieval & Metadata (PostgreSQL 17)** | `src/storage/metadata_store.py`, `src/retrieval/postgres_retriever.py`, `scripts/backfill_postgres_metadata.py` | **Primary (Default)** | PostgreSQL 17 + `pgvector` HNSW cosine search (`vector(768)`) + `tsvector` GIN FTS + RRF (`k=60`) with single-query SQL pushdown (`document_ids`, `market`, `published_on <= cutoff`, `reporting_scope`), auto first-boot backfill, and `embedding_json` fallback. |
| **Retrieval & Indexing (Local Fallback)** | `src/retrieval/frozen_dense.py`, `sparse_fts5.py`, `financial_cell_index.py`, `pdf_page_cache.py` | Reversible Fallback (`local`) | Direct cell/table lookup (`FinancialCellIndex`), `.npz` dense cosine retrieval, SQLite FTS5 BM25 sidecar, and conditional `cross-encoder/ms-marco-MiniLM-L-6-v2` reranking for offline CI and no-DB runs. |
| **Qdrant Vector Store** | `src/retrieval/vector_store.py`, `hybrid_retriever.py` | Legacy / Standalone | Local/cloud Qdrant vector store retained for the standalone ingestion/ablation pipeline; superseded by `.npz` frozen bundles locally and `pgvector` in the PostgreSQL backend. |
| **Evidence Ledger & Verification** | `src/ledger/evidence_ledger.py`, `src/verification/atomic_claim_verifier.py`, `claim_verifier.py`, `response_policy.py` | Implemented | Request-scoped immutable provenance snapshots, cited-chunk-only claim verification, `Decimal` recomputation, max-1 bounded arithmetic correction pass, and fail-closed `VERIFIED` / `PARTIAL` / `ABSTAIN` / `REJECTED` release policy. |
| **Conditional LLM Fallback** | `src/runtime/evidence_gated_llm_reader.py`, `src/generation/grounded_writer.py`, `groq_translation.py`, `src/runtime/llm_disk_cache.py` | Conditional | Groq `openai/gpt-oss-120b` invoked only for unresolved complex extraction/narrative synthesis or EN/VI translation, governed by `LLMBudgetTracker` call/token/USD hard caps and content-hashed disk caching. |
| **Document Ingestion & OCR** | `src/ingestion/sec_client.py`, `inline_xbrl.py`, `pdf_layout_tables.py`, `vn_hose_client.py`, `vn_ocr_paddle.py`, `vn_table_extractor.py`, `chunker.py` | Implemented (iXBRL / OCR optional extras) | SEC EDGAR HTML/iXBRL (`Arelle`), layout-aware PDF tables (`pypdf`, `pypdfium2`), Vietnam HOSE downloads & scanned-PDF OCR (`PaddleOCR`), structure-aware chunking, and pinned CPU embeddings (`nomic-embed-text-v1.5`, 768-d). |
| **Evaluation Harness** | `src/evaluation/`, `scripts/qualify_product.py` | Implemented (Isolated) | Frozen Grounded V2, M6 Strict, VN80 Rubric, `SharedProviderLedger` SQLite spend tracker, and SHA-256 prediction freezing. Strictly separated from runtime inference. |

---

## 3. Runtime Execution, Conditional Fallback & Verification Flow

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="assets/fisco-runtime-verification-dark.svg">
  <source media="(prefers-color-scheme: light)" srcset="assets/fisco-runtime-verification-light.svg">
  <img alt="FiSco Runtime Execution, Conditional Fallback and Verification Flow" src="assets/fisco-runtime-verification-light.svg" width="100%">
</picture>

### Execution Stages

1. **Scope Authorization & Question Compilation (`src/runtime/application.py`, `src/decision/financial_question_plan.py`)**
   - Normalizes bilingual (EN/VI) calendar dates and binds any point-in-time constraint (`knowledge_as_of` / `published_by`) before retrieval begins.
   - Extracts requested entities, canonical financial metrics, explicit fiscal periods, reporting scope (`consolidated` vs `parent`), and arithmetic operations into a typed `FinancialQuestionPlan`.
   - Checks `CorpusMap` availability and authorizes document access through `FilingScope`.

2. **Finite Complexity Routing (`src/agent/complexity_router.py`)**
   - Routes every query deterministically to one of three branches with an explicit `RouteBudget` (graph steps, tool calls, retrieval calls, candidate chunks, context tokens, LLM calls, concurrency, wall time):
     - `FAST`: 4-node direct lookup, analysis, deterministic writing, and claim verification.
     - `RESEARCH`: 8-node specialist graph with LangGraph `Send` parallel filing fan-out across `FilingResearchWorker`, `StructuredFinancialDataWorker`, `TableEvidenceWorker`, `EvidenceAnalyst`, and `FinancialReasoner`.
     - `UNSUPPORTED`: zero downstream tool/LLM budget; returns an explicit insufficiency response immediately.

3. **Evidence Coverage & Bounded Follow-Up (`src/decision/policy.py`, `src/agent/adaptive_retrieval.py`)**
   - `EvidenceDecisionLayer` inspects only retrieved/structured evidence (never LLM confidence or raw retrieval scores) to verify operand presence, currency/scale compatibility, period alignment, and conflict-free provenance.
   - When a specific slot or operation operand is missing and budget remains, `adaptive_retrieval.py` issues a targeted follow-up query deduplicated by query fingerprint and terminates on no-progress or budget exhaustion.
   - A request-scoped `retrieval_cache` eliminates duplicate retrieval calls within the same question execution.

4. **Deterministic Computation & Conditional LLM Fallback (`src/runtime/financial_operation_engine.py`, `evidence_gated_llm_reader.py`)**
   - Standard financial ratios, multi-period comparisons, YoY/CAGR growth, Cash Conversion Cycle (`DIO + DSO - DPO`), Free Cash Flow, peer spreads, and margin bridges execute in Python `Decimal` and record ordered operand lineage (`DERIVED_FACT`) into the `EvidenceLedger`.
   - If structured paths cannot satisfy a narrative or complex note disclosure request and a hosted provider is enabled, `evidence_gated_llm_reader.py` / `OptionalProviderWriter` invokes Groq (`openai/gpt-oss-120b`) within `LLMBudgetTracker` hard limits.

5. **Claim Verification & Fail-Closed Release (`src/ledger/`, `src/verification/`)**
   - `EvidenceLedger` maintains immutable, request-scoped records linking every generated claim to canonical `[Source N]` citations with physical PDF page numbers, character spans, bounding boxes, and document SHA-256 hashes. Raw source text is kept out of public graph state.
   - `AtomicClaimVerifier` and `ClaimLevelVerifier` inspect **only** the chunks explicitly cited by each claim, verify entity/metric/period/unit alignment, and recompute numerical claims in `Decimal`.
   - `verify_and_release()` (`src/verification/response_policy.py`) permits at most one deterministic arithmetic/sign correction pass before full re-verification, then emits a final disposition (`VERIFIED`, `PARTIAL`, `ABSTAIN`, or `REJECTED`). Missing operands or cutoff violations fail closed (`ABSTAIN`).

---

## 4. Data Ingestion & PostgreSQL 17 Migration Topology

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="assets/fisco-storage-migration-dark.svg">
  <source media="(prefers-color-scheme: light)" srcset="assets/fisco-storage-migration-light.svg">
  <img alt="FiSco Data Ingestion, Indexing and PostgreSQL 17 Migration Topology" src="assets/fisco-storage-migration-light.svg" width="100%">
</picture>

### Current PostgreSQL Primary Storage Architecture

FiSco uses **PostgreSQL 17 (`pgvector/pgvector:pg17`)** as its primary metadata and hybrid retrieval backend (`METADATA_BACKEND=postgres`, `RETRIEVAL_BACKEND=postgres` in [`configs/settings.py`](../configs/settings.py)), while retaining a reversible `local` file-backed fallback for offline CI and frozen benchmark replay:

| Migration File | Schema Scope | Status |
|---|---|---|
| `001_enterprise_schema.sql` | `workspaces`, `watchlists`, `filing_events`, `alerts`, `briefs`, `brief_revisions`, `jobs`, `audit_log` | Active (Pilot API & CI) |
| `002_pilot_runtime.sql` | `workspace_members`, `pilot_sessions`, lease-based job columns, `pilot_poll_cursors`, `pilot_grid_snapshots`, `pilot_edgar_rate` | Active (Pilot API & CI) |
| `003_unified_postgres_and_market.sql` | Multi-market columns (`market`, `provider`), `evidence_ledgers`, `filing_chunks` (`search_tsv` GIN + conditional `vector(768)`), `mda_embedding_cache`, `scenario_runs`, `forecast_runs` | Active (Pilot API & CI) |
| `004_comparison_revisions.sql` | `comparisons`, `comparison_revisions` | Active (Pilot API & CI) |
| `005_chunk_visibility.sql` | `filing_chunk_grants` (workspace-level chunk access control) | Active (Pilot API & CI) |
| `006_filing_chunk_metadata.sql` | Canonical `filing_metadata` & `chunk_metadata` (stable IDs, `US_SEC`/`VN_VAS`, issuer, period, reporting scope, `published_on` cutoff, SHA-256, page/span/bbox locators) | **Primary Default** (`METADATA_BACKEND=postgres`) |
| `007_pgvector_hybrid_retrieval.sql` | `chunk_text`, `embedding_model_revision`, `embedding_dim`, `embedding_json`, generated `search_tsv` GIN index (`idx_chunk_metadata_fts_gin`), and native `pgvector` `embedding vector(768)` + HNSW cosine index (`idx_chunk_metadata_embedding_hnsw`) | **Primary Default** (`RETRIEVAL_BACKEND=postgres`) |

### Key Storage Boundaries

- **Raw PDFs remain on filesystem / volume storage:** PDF binaries are never stored as database BLOBs. Both PostgreSQL and local fallback stores reference immutable PDFs via `local_pdf_path` and `content_sha256`. In `deploy/docker-compose.yml`, the API container mounts `sec_volume` read-only while `edgar-worker` holds write access.
- **Primary `postgres` with reversible `local` fallback:** `METADATA_BACKEND` and `RETRIEVAL_BACKEND` default to `"postgres"`. Empty PostgreSQL databases automatically bootstrap idempotently from the active local bundle/VN cache on first startup (`--no-auto-backfill` to disable). Setting `METADATA_BACKEND=local` and `RETRIEVAL_BACKEND=local` (or `.\demo.ps1 -LocalOnly`) switches back to offline file-backed indexes without modifying or deleting local files.
- **Native `pgvector` + JSON fallback:** Both `deploy/docker-compose.yml` and `.github/workflows/backend.yml` (`staging-pilot`) run `pgvector/pgvector:pg17` (enabling native HNSW `<=>` cosine search). Against plain PostgreSQL hosts without the `vector` extension, migration `007` skips the HNSW column safely and `PostgresHybridRetriever` falls back to cosine scoring over `embedding_json` alongside native GIN full-text search.
- **Verified parity & idempotency:** `scripts/backfill_postgres_metadata.py --include-embeddings --verify-idempotency` has been verified against `pgvector/pgvector:pg17` across 21 real SEC + VN filings and 1,096 chunks/cells (including 672 real 768-d Nomic SEC embeddings), passing double-run idempotency, 10/10 citation provenance parity, dense top-K overlap parity (`>= 0.95`), and rollback to `local`.

---

## 5. Deployment, Security & Evaluation Boundaries

- **Self-Hosted Deployment (`deploy/docker-compose.yml`):** Three-service stack (`postgres` on `pgvector/pgvector:pg17`, `api` running Starlette/Uvicorn behind OIDC + RBAC, and `edgar-worker` consuming leased jobs from PostgreSQL).
- **Local Security Defaults (`scripts/run_local_research.py`):** Binds strictly to `127.0.0.1`, validates `Host`/`Origin` headers, sets strict `Content-Security-Policy` and `Cache-Control: no-store`, and keeps research questions out of server logs.
- **Evaluation Isolation (`src/evaluation/`):** Benchmark labels (`FinanceBench` gold answers, `VN80` rubrics, and sealed `VN Test30`) live strictly outside runtime inference. Predictions are written, frozen, and SHA-256 hashed prior to independent scoring.
- **CI Pipeline (`.github/workflows/backend.yml`):** Three jobs on `ubuntu-24.04` with `HF_HUB_OFFLINE=1` — (1) `checks`: tracked-secret scan, `compileall`, `ruff`, `mypy`, offline test suite (`195` test files across the repo), MCP SDK parity, Inline XBRL fixtures, and headless LibreOffice `.xlsx` formula recalculation; (2) `staging-pilot`: live `postgres:17-alpine` integration and staging qualification; (3) `vn-ocr-real`: real `PaddleOCR` + `pypdfium2` Vietnamese PDF extraction verification.
