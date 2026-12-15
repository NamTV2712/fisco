<div align="center">

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/assets/fisco-logo-dark.svg">
  <source media="(prefers-color-scheme: light)" srcset="docs/assets/fisco-logo-light.svg">
  <img alt="FiSco — Financial Scope" src="docs/assets/fisco-logo-light.svg" width="300">
</picture>

<p>Evidence-grounded agentic RAG platform for verifiable financial research across U.S. SEC filings and Vietnamese VAS financial reports.</p>

<p align="center">
  <img alt="Python" src="https://img.shields.io/badge/Python-3.12-334155?style=flat-square&logo=python&logoColor=white">
  <img alt="Agentic RAG" src="https://img.shields.io/badge/Architecture-Agentic_RAG-334155?style=flat-square">
  <img alt="LangGraph" src="https://img.shields.io/badge/LangGraph-1.2-334155?style=flat-square">
  <img alt="Pydantic" src="https://img.shields.io/badge/Pydantic-v2-334155?style=flat-square">
  <img alt="Starlette" src="https://img.shields.io/badge/Backend-Starlette-334155?style=flat-square">
  <br>
  <img alt="PostgreSQL" src="https://img.shields.io/badge/PostgreSQL-17-475569?style=flat-square&logo=postgresql&logoColor=white">
  <img alt="pgvector" src="https://img.shields.io/badge/pgvector-HNSW-475569?style=flat-square">
  <img alt="Hybrid Search" src="https://img.shields.io/badge/Retrieval-Hybrid_Search-475569?style=flat-square">
  <img alt="Cross-Encoder" src="https://img.shields.io/badge/Reranking-Cross_Encoder-475569?style=flat-square">
  <img alt="Hugging Face" src="https://img.shields.io/badge/Hugging_Face-Models-475569?style=flat-square&logo=huggingface&logoColor=white">
  <br>
  <img alt="Groq" src="https://img.shields.io/badge/Groq-LLM_Fallback-1E293B?style=flat-square">
  <img alt="Document Parsing" src="https://img.shields.io/badge/Parsing-iXBRL_%2B_PaddleOCR-1E293B?style=flat-square">
  <img alt="MCP" src="https://img.shields.io/badge/MCP-stdio_Server-1E293B?style=flat-square">
  <img alt="Docker" src="https://img.shields.io/badge/Docker-Compose-1E293B?style=flat-square&logo=docker&logoColor=white">
  <a href=".github/workflows/backend.yml"><img alt="GitHub Actions" src="https://img.shields.io/badge/CI-GitHub_Actions-1E293B?style=flat-square&logo=githubactions&logoColor=white"></a>
</p>

<p>
  <a href="#overview">Overview</a> ·
  <a href="#recorded-execution-examples">Examples</a> ·
  <a href="#core-features">Features</a> ·
  <a href="#system-architecture">Architecture</a> ·
  <a href="#technology-stack">Tech Stack</a> ·
  <a href="#evaluation-and-benchmarks">Benchmarks</a> ·
  <a href="#getting-started">Getting Started</a>
</p>

</div>

---

## Overview

FiSco (Financial Scope) is a financial research and verification engine designed to answer quantitative and qualitative questions over primary regulatory filings—U.S. SEC `10-K`/`10-Q`/`8-K` filings and Vietnamese VAS (`TT200`, `TT49`, `TT210`) corporate, bank, and brokerage reports—without relying on unconstrained LLM arithmetic or unverified citations.

For every query, FiSco compiles a typed financial plan, authorizes filing scope and point-in-time cutoffs (`knowledge_as_of`), routes between direct structured lookup and scoped hybrid retrieval, computes financial operations in Python `Decimal`, tracks all inputs in a request-scoped `EvidenceLedger`, and enforces a fail-closed claim verification gate before releasing an answer. Cross-encoder reranking (`MiniLM`) and hosted LLM inference (`openai/gpt-oss-120b` via Groq) are invoked conditionally under explicit token and USD caps rather than on every request.

**PostgreSQL Migration Status:** FiSco ships with a reversible dual-backend storage layer (`configs/settings.py`). Local file-backed indexes (`.npz` vectors, SQLite FTS5, and local VN caches) remain the zero-setup default (`METADATA_BACKEND=local`, `RETRIEVAL_BACKEND=local`). An opt-in **PostgreSQL 17 + `pgvector` HNSW + `tsvector` GIN** backend (`deploy/postgres/001`–`007`, `src/storage/metadata_store.py`, `src/retrieval/postgres_retriever.py`) is implemented and verified with idempotent backfill and citation/retrieval parity, while raw PDF binaries stay on filesystem/volume storage referenced by SHA-256.

---

## Recorded Execution Examples

*Application UI screenshots will be added after the planned workspace UI rebuild. The outputs below are recorded directly from frozen evaluation runs on commit `c97344e` and the repository's local replay suite.*

### 1. U.S. SEC Filing — Multi-Operand Deterministic Ratio (`0 LLM calls`, `231.6 ms`)

Recorded from FinanceBench run `c97344e` (`financebench_id_04103`):

> **Question:** *"What is the FY2019 cash conversion cycle (CCC) for General Mills? CCC is defined as: DIO + DSO - DPO... Round your answer to two decimal places."*
>
> **Result (`VERIFIED`):** `General Mills's FY2019 cash conversion cycle (CCC = DIO + DSO - DPO) is -3.70 days.`
> - **Components (`Decimal`):** `DIO = 52.60 days`, `DSO = 36.40 days`, `DPO = 92.70 days` (`52.597471 + 36.401095 - 92.699175 = -3.70 days`).
> - **Bound Operands (USD millions):** Net sales `$16,865.2` `[Source 1]`, Cost of sales `$11,108.4` `[Source 2]`, Inventories `$1,642.2` / `$1,559.3` `[Source 3, 4]`, Receivables `$1,684.2` / `$1,679.7` `[Source 5, 6]`, Accounts payable `$2,746.2` / `$2,854.1` `[Source 7, 8]`.
> - **Source Filing:** [`GENERALMILLS_2019_10K` (public 10-K PDF)](https://d18rn0p25nwr6d.cloudfront.net/CIK-0000040704/0fd13703-8eed-4b60-b46c-b2b3199887dc.pdf) — Consolidated Statements of Earnings (p. 53) and Balance Sheets (p. 55).

### 2. Vietnam VAS Filings — Cross-Bank Comparison (`0 LLM calls`, `3.5 ms`)

Recorded from internal VN80 run `c97344e` (`PEER_VCB_TCB_PBT`):

> **Question:** *"So sánh lợi nhuận trước thuế năm 2024 giữa VCB và TCB"* (Compare FY2024 profit before tax between Vietcombank and Techcombank.)
>
> **Result (`VERIFIED`):**
> - **Vietcombank (VCB):** `42.236.135 triệu đồng` (`FY2024`) `[Source 1]` (`VCB_FY2024_ANNUAL`, p. 67, `B03_XI`).
> - **Techcombank (TCB):** `27.538.368 triệu đồng` (`FY2024`) `[Source 2]` (`TCB_FY2024_HOSE_AUDITED`, p. 13, `B03_XI`).
> - **Spread (`VCB - TCB`):** `14.697.767 triệu đồng`.

### 3. Fail-Closed Abstention — Missing Required Operand

Recorded from the repo-contained PG & Cisco FY2026 replay ([`docs/DEMO_COMPARISON_REPLAY.md`](docs/DEMO_COMPARISON_REPLAY.md)):

> **Question:** *"What was The Procter & Gamble Company's FY2026 unadjusted EBITDA % margin using operating income and D&A from the cash flow statement?"*
>
> **Result (`ABSTAIN`):** `operating_income` (`FOUND`) and `revenue` (`FOUND`), but `depreciation_and_amortization` (`MISSING`). Rather than substituting operating income alone, the release gate withholds the answer and reports the exact missing operand.

---

## Core Features

- **Typed Planning & Finite Complexity Routing:** Compiles each question into required metrics, periods, reporting scopes (`consolidated`/`parent`), and formula DAGs (`src/decision/`), then routes deterministically (`FAST`, `RESEARCH`, or zero-budget `UNSUPPORTED`) under hard graph-step, retrieval, token, and wall-time caps (`src/agent/complexity_router.py`).
- **Dual-Path Retrieval with Bounded Follow-Up:** Resolves structured statement queries locally through `FinancialCellIndex`, SEC XBRL/Company Facts, and `VietnamVasProvider`; routes open filing research through scoped hybrid retrieval (`PostgresHybridRetriever` with `pgvector` HNSW + GIN FTS, or local `.npz` + SQLite FTS5) with request-scoped caching and fingerprint-deduplicated follow-up search (`src/agent/adaptive_retrieval.py`).
- **Deterministic Financial Computation:** Executes ratios, YoY/CAGR growth, Cash Conversion Cycle, Free Cash Flow, peer grids, and margin bridges in exact Python `Decimal` (`src/runtime/financial_operation_engine.py`), recording ordered operand provenance (`DERIVED_FACT`).
- **Fail-Closed Provenance & Verification:** Stores immutable request-scoped evidence, calculations, and claims in `EvidenceLedger` (`src/ledger/`), audits every `[Source N]` claim strictly against its cited physical PDF pages/spans (`src/verification/`), allows at most one deterministic arithmetic correction pass, and abstains on missing operands or `knowledge_as_of` temporal cutoff violations.
- **Dual-Market Document Intelligence:** Supports SEC EDGAR HTML/Inline XBRL (`Arelle`), layout-aware PDF table reconstruction (`pypdf`, `pypdfium2`), Vietnamese HOSE filings and scanned-PDF OCR (`PaddleOCR` for `TT200`/`TT49`/`TT210`), and live-formula Excel exports (`openpyxl`, verified via headless LibreOffice recalculation).
- **Multiple Integration Surfaces:** Loopback research workspace and NDJSON streaming API (`scripts/run_local_research.py`), 10-tool `stdio` MCP server (`src/mcp/sec_server.py`), and opt-in multi-user Starlette/Uvicorn enterprise pilot with OIDC/RBAC and PostgreSQL 17 job queues (`src/enterprise/`).

---

## System Architecture

<div align="center">
<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/assets/fisco-architecture-overview-dark.svg">
  <source media="(prefers-color-scheme: light)" srcset="docs/assets/fisco-architecture-overview-light.svg">
  <img alt="FiSco High-Level System Architecture" src="docs/assets/fisco-architecture-overview-light.svg" width="840">
</picture>
</div>

<details>
<summary><strong>Expand detailed 7-subsystem architecture blueprint</strong></summary>
<br/>

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/assets/fisco-system-architecture-dark.svg">
  <source media="(prefers-color-scheme: light)" srcset="docs/assets/fisco-system-architecture-light.svg">
  <img alt="FiSco Detailed End-to-End System Architecture" src="docs/assets/fisco-system-architecture-light.svg" width="100%">
</picture>

</details>

FiSco is organized into seven bounded subsystems across two logical planes:

1. **Interfaces & Integrations (`src/research_ui/`, `src/enterprise/`, `src/mcp/`):** Loopback HTTP/NDJSON research workspace (`127.0.0.1:8765`), opt-in Starlette/Uvicorn pilot API (`OIDC/RBAC`), optional 10-tool `stdio` MCP server, and live-formula `.xlsx` exports.
2. **Agent Orchestration & Routing (`src/runtime/application.py`, `src/agent/`, `src/decision/`):** Shared `answer_question()` entry enforcing `knowledge_as_of` cutoffs, typed `FinancialQuestionPlan` compilation, deterministic `ComplexityRouter` budget assignment, and LangGraph `SpecialistResearchGraph` with bounded `Send` parallel fan-out.
3. **Retrieval, Coverage & Deterministic Computation (`src/retrieval/`, `src/runtime/`):** Direct structured lookup (`FinancialCellIndex`, SEC XBRL, Vietnam VAS) alongside scoped hybrid retrieval (`pgvector` HNSW + GIN FTS or local `.npz` + SQLite FTS5), `EvidenceDecisionLayer` bounded follow-up loops, and the `Decimal` `FinancialOperationEngine`.
4. **Provenance, Conditional LLM & Verification Gate (`src/ledger/`, `src/generation/`, `src/verification/`):** Request-scoped `EvidenceLedger`, conditional budget-capped Groq fallback (`openai/gpt-oss-120b`), cited-chunk-only `AtomicClaimVerifier`/`ClaimLevelVerifier`, and fail-closed `verify_and_release()` (`VERIFIED`, `PARTIAL`, `ABSTAIN`, `REJECTED`).
5. **Ingestion & Indexing (`src/ingestion/`):** SEC EDGAR/iXBRL, layout-aware PDF tables, Vietnam HOSE + `PaddleOCR` extraction, structure-aware chunking, and pinned CPU embeddings (`nomic-embed-text-v1.5`, 768-d).
6. **Storage & PostgreSQL 17 Migration (`deploy/postgres/001`–`007`, `src/storage/`):** Opt-in PostgreSQL 17 (`pgvector/pgvector:pg17`) storing operational pilot tables (`001`–`005`), canonical `filing_metadata`/`chunk_metadata` (`006`), and `chunk_text` + GIN `search_tsv` + HNSW `embedding vector(768)` (`007`) with portable `embedding_json` fallback. Raw PDFs stay on disk/volume storage (`local_pdf_path` + SHA-256). Qdrant (`src/retrieval/vector_store.py`) remains only as a legacy standalone store.
7. **Evaluation, CI & Deployment Boundaries (`src/evaluation/`, `.github/workflows/backend.yml`, `deploy/`):** Frozen graders strictly isolated from inference, 3-job offline/staging/OCR GitHub Actions CI, and 3-service Docker Compose stack (`pgvector:pg17`, `api`, `edgar-worker`).

See [`docs/ARCHITECTURE.md`](docs/ARCHITECTURE.md) for supplementary diagrams detailing the runtime verification flow and PostgreSQL 17 storage migration topology.

---

## Technology Stack

| Layer | Technologies | Notes / Status |
|---|---|---|
| **Language & Contracts** | Python 3.12, `uv`, Pydantic v2, `pydantic-settings`, NumPy, `decimal.Decimal` | Core runtime; pinned `uv.lock` |
| **Agent Orchestration** | LangGraph 1.2 (`StateGraph`, `Send`), `ComplexityRouter`, `EvidenceLedger` | Bounded deterministic routing & fan-out |
| **Database & Storage** | PostgreSQL 17 (`pgvector/pgvector:pg17`), `psycopg 3`, SQL migrations `001`–`007`, SQLite FTS5, `.npz` | `local` default; `postgres` opt-in & verified; Qdrant retained as legacy standalone |
| **Retrieval & NLP** | PyTorch (CPU), Hugging Face Transformers, Sentence Transformers (`nomic-embed-text-v1.5`, `ms-marco-MiniLM-L-6-v2`), `rank-bm25` | Pinned model revisions; cross-encoder reranking is conditional |
| **LLM Inference (Conditional)** | Groq SDK (`openai/gpt-oss-120b`), `tiktoken` | Triggered only on unresolved gaps or translation under `LLMBudgetTracker` caps |
| **Document Intelligence** | `pypdf`, `pypdfium2`, BeautifulSoup4, `lxml`, `openpyxl`, `arelle-release` (`--extra ixbrl`), `paddleocr`/`paddlepaddle` (`--extra vn-ocr`) | Layout PDF tables, SEC Inline XBRL, VN VAS scanned OCR, live-formula Excel |
| **APIs & Integrations** | Python `ThreadingHTTPServer` (Local UI), Starlette + Uvicorn + Authlib (`--extra enterprise`), Official MCP SDK (`--extra mcp`) | Local UI uses loopback HTTP/NDJSON; Enterprise Pilot uses ASGI + OIDC/RBAC |
| **Testing, Lint & CI/CD** | `pytest` (195 test files), `ruff`, `mypy`, Docker Compose, GitHub Actions (`backend.yml`), LibreOffice Calc (CI `.xlsx` check) | CI active on `main`/PRs; cloud CD not yet deployed |

---

## Evaluation and Benchmarks

All figures below are frozen on pinned commit **`c97344e`** (`c97344e63abb740f416348f5d42a150c5a587de2`). Subsequent backend and PostgreSQL storage commits have not been rescored and are not claimed under these numbers.

| Suite | Primary Pass Rate | Numeric Accuracy | PDF Span Reopening | Latency (`p50` / `p95`) | Groq Usage & Cost |
|---|---:|---:|---:|---:|---:|
| **FinanceBench SEC (150)**<br>*Post-tuning full run* | **139 / 150 (92.7%)**<br>Grounded V2 (`M6: 54/150`) | **92 / 98 (93.9%)** | **488 / 488 (100%)** | Local: `29.2 / 320.9 ms`<br>All: `34.9 / 5,988.8 ms` | `19/150` cases (`21` calls, `$0.100` total) |
| **Vietnam VN80 (80)**<br>*Dev50 + Val30 (`Test30` sealed)* | **78 / 80 (97.5%)**<br>VN80 Rubric | **64 / 66 (97.0%)**<br>Calc: `24/24 (100%)` | **106 / 106 (100%)** | All local: `2.3 / 519.3 ms` | **0 / 80 cases** (`$0.00`) |

### Methodology & Limitations

- **Exposure Disclosure:** FinanceBench `Dev60` (`58/60`), `Val45` (`43/45`), and `Former Holdout45` (`38/45`) were exposed during iterative development prior to `c97344e`. The immutable first-exposure Holdout45 baseline is preserved separately at **`13 / 45 (28.89%)`**. Vietnamese `Sealed Test30` remains unopened.
- **Custom Rule-Based Graders vs. External Leaderboards:** `Grounded V2`, `M6 Strict`, `VN80 Rubric`, and VN rule-based `claim_faithfulness` (`66/68 = 97.1%`) are FiSco's frozen deterministic harnesses—not official FinanceBench leaderboard scores or RAGAS LLM-judge scores.
- **Internal Status vs. External Verdict:** External `PASS` (`139/150` SEC, `78/80` VN) is always reported separately from internal `VERIFIED` (`148/150` SEC, `60/80` VN).
- **Unmeasured Metrics:** RAGAS (`Faithfulness`, `Answer Relevancy`, `Context Precision`, `Context Recall`) was not executed on `c97344e` (`UNMEASURED`). Ranked retrieval `any_gold@k` applies strictly to the `53/150` SEC queries that invoked `retriever.retrieve()`; direct-table cases (`97/150` SEC, `80/80` VN) are reported as `UNMEASURED` rather than substituting final citations.

Full per-split breakdowns, SHA-256 receipts, and remaining error analyses are in [`docs/BENCHMARKS.md`](docs/BENCHMARKS.md).

---

## Getting Started

### Prerequisites

- Python `3.12` and [`uv`](https://docs.astral.sh/uv/) (`>=0.11.28`)
- Optional: `.env` copied from `.env.example` (`GROQ_API_KEY` for conditional LLM fallback/translation; `SEC_USER_AGENT` with contact email for Live SEC EDGAR downloads)
- Optional: Docker Desktop / Docker Engine for the PostgreSQL 17 + `pgvector` backend

### 1. Install & Run Offline Verification (`$0.00`, no network)

```powershell
uv sync --locked --python 3.12
.venv\Scripts\Activate.ps1
Copy-Item .env.example .env

# Run offline checks (syntax, unit, regression, and lightweight evaluation suites)
python -m scripts.run_offline_checks
```

### 2. Launch Local Research Workspace (Default `local` Backend)

```powershell
# Standard PG & Cisco FY2026 workspace (127.0.0.1:8765)
.\demo.ps1

# Side-by-side retrieval policy comparator (Research Lab)
.\demo.ps1 -ResearchLab

# Live SEC EDGAR discovery with point-in-time cutoffs (requires SEC_USER_AGENT)
.\demo.ps1 -LiveSEC
```

### 3. Optional: Run with PostgreSQL 17 + `pgvector` Storage & Hybrid Retrieval

```powershell
# Install enterprise extras (psycopg, Starlette, Uvicorn, Authlib)
uv sync --locked --python 3.12 --extra enterprise

# Start PostgreSQL 17 with pgvector
docker compose -f deploy/docker-compose.yml up -d postgres

# Idempotently backfill SEC & VN metadata, FTS text, and 768-d embeddings
python -m scripts.backfill_postgres_metadata `
  --dsn postgresql://filingscope:<password>@127.0.0.1:5432/filingscope `
  --sec-chunks data/acceptance-2026-v2/index/corpus_chunks.jsonl `
  --vn-cache-dir .local/vn-pilot `
  --include-embeddings --verify-idempotency

# Start local server using PostgreSQL for metadata and hybrid retrieval
python -m scripts.run_local_research `
  --bundle data/acceptance-2026-v2 `
  --metadata-backend postgres --retrieval-backend postgres `
  --postgres-dsn postgresql://filingscope:<password>@127.0.0.1:5432/filingscope
```

For full operator instructions, optional extras (`--extra mcp`, `--extra ixbrl`, `--extra vn-ocr`), and troubleshooting, see [`docs/OPERATOR_RUNBOOK.md`](docs/OPERATOR_RUNBOOK.md).

---

## Project Structure

```text
fisco/
├── configs/            # Pydantic settings (local/postgres switches, pinned model revisions) & corpus manifests
├── src/
│   ├── agent/          # ComplexityRouter, LangGraph SpecialistResearchGraph, specialist workers, adaptive follow-up
│   ├── decision/       # FinancialQuestionPlan, RequirementExtractor, FormulaCompiler, statement columns, policy
│   ├── ingestion/      # SEC EDGAR/iXBRL, layout PDF tables, VN HOSE & PaddleOCR extractors, chunking
│   ├── retrieval/      # PostgresHybridRetriever, FrozenDenseRetriever, SparseFts5Index, FinancialCellIndex, MiniLM
│   ├── storage/        # Opt-in PostgreSQL 17 metadata/embedding store, backfill & parity verification
│   ├── runtime/        # Decimal FinancialOperationEngine, note/disclosure readers, VN VAS provider, Groq fallback, Excel
│   ├── ledger/         # Request-scoped immutable EvidenceLedger & calculation provenance
│   ├── verification/   # AtomicClaimVerifier, ClaimLevelVerifier, candidate arbitration, fail-closed release policy
│   ├── generation/     # DeterministicWriter, budgeted OptionalProviderWriter, bilingual translation
│   ├── policy/         # Candidate evidence gate, calibration, JEV observer
│   ├── research/       # CorpusMap, FilingInventory, FilingScope authorization & task planner
│   ├── mcp/            # Optional 10-tool stdio MCP server for SEC & VN filings
│   ├── enterprise/     # Opt-in Starlette/Uvicorn multi-user pilot API, OIDC/RBAC, PostgreSQL job queue & worker
│   ├── research_ui/    # Loopback HTML/CSS/JS workspace and enterprise pilot UI assets
│   └── evaluation/     # Frozen Grounded V2, M6 Strict, VN80 adjudicator, budget ledger & citation lineage
├── scripts/            # Local server, PostgreSQL backfill CLI, offline checks, qualification & replay runners
├── deploy/             # Dockerfile, docker-compose.yml (pgvector:pg17), PostgreSQL migrations (001–007)
├── docs/               # Architecture & vector SVGs, benchmarks, operator runbook, MCP guide, examples
└── tests/              # 195 unit, integration, parity, OCR, and regression test suites
```

---

## Documentation

- **System Architecture & PostgreSQL Migration:** [`docs/ARCHITECTURE.md`](docs/ARCHITECTURE.md)
- **Frozen Benchmarks & Limitations (`c97344e`):** [`docs/BENCHMARKS.md`](docs/BENCHMARKS.md)
- **Windows Operator Runbook:** [`docs/OPERATOR_RUNBOOK.md`](docs/OPERATOR_RUNBOOK.md)
- **Local Research Workspace & Lab:** [`docs/LOCAL_RESEARCH.md`](docs/LOCAL_RESEARCH.md)
- **Local MCP Server (`stdio`):** [`docs/MCP_SERVER.md`](docs/MCP_SERVER.md)
- **Zero-Setup Retrieval Replay:** [`docs/DEMO_COMPARISON_REPLAY.md`](docs/DEMO_COMPARISON_REPLAY.md)
- **Milestone History & Legacy CLI:** [`docs/MILESTONE_HISTORY.md`](docs/MILESTONE_HISTORY.md)

---

## License

Released under the **MIT License**. See [`LICENSE`](LICENSE).
