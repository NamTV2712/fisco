<div align="center">

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/assets/fisco-logo-dark.svg">
  <source media="(prefers-color-scheme: light)" srcset="docs/assets/fisco-logo-light.svg">
  <img alt="FiSco — Financial Scope" src="docs/assets/fisco-logo-light.svg" width="300">
</picture>

<p>Financial research with citations to U.S. SEC filings and Vietnamese financial reports.</p>

<p>
  <img alt="Python 3.12" src="https://img.shields.io/badge/Python-3.12-334155?style=flat-square&logo=python&logoColor=white">
  <img alt="LangGraph" src="https://img.shields.io/badge/LangGraph-1.2-334155?style=flat-square">
  <img alt="PostgreSQL 17" src="https://img.shields.io/badge/PostgreSQL-17-475569?style=flat-square&logo=postgresql&logoColor=white">
  <img alt="pgvector" src="https://img.shields.io/badge/pgvector-HNSW-475569?style=flat-square">
  <a href=".github/workflows/backend.yml"><img alt="GitHub Actions" src="https://img.shields.io/badge/CI-GitHub_Actions-1E293B?style=flat-square&logo=githubactions&logoColor=white"></a>
</p>

<p>
  <a href="#system-architecture">Architecture</a> ·
  <a href="#ingestion-and-indexing">Ingestion</a> ·
  <a href="#retrieval-and-verification">Retrieval</a> ·
  <a href="#recorded-execution-examples">Examples</a> ·
  <a href="#getting-started">Getting started</a> ·
  <a href="#evaluation-and-benchmarks">Benchmarks</a> ·
  <a href="#documentation">Docs</a>
</p>

</div>

## Overview

FiSco (Financial Scope) combines structured financial data with retrieval-augmented generation (RAG). Ask in English or Vietnamese to look up a reported figure, calculate a ratio, compare issuers or find the passage that explains a change. You can trace the result to its source and inspect the inputs behind a calculation.

**What were Cisco's latest reported total assets?** In a [recorded lookup](docs/DEMO_COMPARISON_REPLAY.md), FiSco returned **USD 129,637 million** from the 10-K available on September 2, 2026. By November 24 a new 10-Q was available, and the same question returned **USD 129,458 million**. The reporting period identifies what the number measures. `knowledge_as_of` sets the publication cutoff for the evidence.

## System Architecture

### End-to-end pipeline

The [local research server](scripts/run_local_research.py) dispatches `POST /api/research` by `source_mode`. It streams progress events followed by a result or error as newline-delimited JSON (NDJSON).

```mermaid
flowchart TB
    Q["Question + optional publication cutoff"] --> M{"source_mode"}
    M -->|frozen| F["SpecialistResearchGraph<br/>Plan against pinned filings"]
    M -->|live_sec| L["LiveSecService<br/>Select EDGAR filings"]
    M -->|vn_filings| V["VietnamVasProvider<br/>Select a PDF version"]
    F --> FC["Read Company Facts,<br/>cells or ranked passages"]
    L --> LC["Bind XBRL facts or<br/>read HTML disclosures"]
    V --> VC["Extract VAS cells or<br/>search notes and text"]
    FC --> R["Each branch calculates and verifies<br/>against its own sources"]
    LC --> R
    VC --> R
    R --> O["NDJSON result with status,<br/>answer and available citations"]
```

| Source mode | When to use it | What a citation can open |
|---|---|---|
| [`frozen`](src/runtime/application.py) · default | Reproduce a question against the pinned Procter & Gamble and Cisco FY2026 demo. | A physical PDF page, statement row or SEC Company Facts record. |
| [`live_sec`](src/runtime/live_sec.py) · enable with `-LiveSEC` | Look for a newly filed 10-K, 10-Q, 8-K or amendment as of a given date. | An EDGAR accession and official HTML cell, passage, exhibit or XBRL fact. |
| [`vn_filings`](src/runtime/vietnam_provider.py) | Query an official Vietnamese report or select an uploaded PDF by `selected_source_id`. | The PDF version and page, with a cell crop or quoted span when available. |

### Ingestion and indexing

The frozen demo builds its index ahead of time. Live SEC and Vietnam can acquire documents during a request and reuse cached files on later requests.

```mermaid
flowchart TB
    P["Pinned SEC PDFs<br/>+ Company Facts snapshot"] --> B["Check hashes, extract pages,<br/>chunk and embed text"]
    B --> G["Validated demo generation<br/>PDFs, pages, facts, vectors"]
    E["EDGAR ticker map<br/>and submissions"] --> A["Select eligible accessions<br/>Fetch facts and filing HTML"]
    A --> C["Live SEC source cache<br/>and filing snapshots"]
    H["HOSE or uploaded PDF"] --> V["Hash PDF and register<br/>a document version"]
    V --> X["Read native text or OCR<br/>Cache extracted cells"]
    G -.->|SEC chunks and vectors| DB[("PostgreSQL 17<br/>filing_metadata + chunk_metadata")]
    X -.->|Cached VN cell metadata| DB
```

**Frozen SEC.** The [acquisition script](scripts/prepare_acceptance_2026.py) checks the PDFs against pinned SHA-256 digests and captures Company Facts through the bundle cutoff. The [index builder](scripts/prepare_independent_corpus.py) writes `pages.jsonl`, `index/corpus_chunks.jsonl`, `index/embedded_chunks.jsonl` and manifests. [Promotion](src/runtime/demo_bundle.py) validates a generation without questions or labels, then atomically updates `.local/filingscope/active.json`. Restart the server to load a promoted generation. Live filings never change this two-company inventory.

**Live SEC.** [LiveSecService](src/runtime/live_sec.py) resolves the issuer and selects eligible filings from EDGAR submissions. For event searches, it checks SEC full-text search candidates against those submissions. [SourceCache](src/ingestion/sec_corpus.py) checks cached bytes against SHA-256 receipts under `.local/filingscope/live-sec/`. Metric requests can publish an immutable snapshot of the selected filings and source receipts. A new filing can be used here without rebuilding the demo index.

**Vietnam.** The provider can fetch a Top-50 annual filing via `POST /api/vn/fetch`, discover annual or interim reports through [HOSE](src/ingestion/vn_hose_client.py), or accept a PDF via `POST /api/vn/upload`. [VnPilotCache](src/ingestion/vn_pdf_store.py) stores the original bytes by hash and tracks versions in `.local/vn-pilot/registry.json`. An undated upload must be selected explicitly for a fact lookup.

The [table extractor](src/ingestion/vn_table_extractor.py) reads native text and coordinates first. Scanned pages can use PaddleOCR when the optional package and model files are available. FiSco normalizes Vietnamese numbers and units, checks statement identities where applicable and caches the extraction. Only verified numeric cells become facts.

**PostgreSQL imports** are shown with dotted arrows. The [default settings](configs/settings.py) use `METADATA_BACKEND=postgres` and `RETRIEVAL_BACKEND=postgres`. Raw PDFs stay on disk.

- At startup, the server migrates the schema. If `chunk_metadata` is empty, it [imports](src/storage/metadata_store.py) SEC chunks and vectors from the active bundle plus available Vietnam filing and cell records. `--no-auto-backfill` disables this step.
- Once the table has rows, [refresh PostgreSQL explicitly](#refreshing-postgresql) to import later changes. A Vietnam upload can register filing metadata immediately. Extraction and narrative search continue to use the local PDF cache.

### Retrieval and verification

**Frozen SEC.** The [specialist graph](src/agent/specialist_graph.py) identifies the requested metrics, periods and operations, [narrows the filing scope](src/research/filing_scope.py) and sets a work budget. A direct lookup can finish with zero ranked searches. A research task can combine structured facts, statement tables and ranked passages.

```mermaid
flowchart TB
    P["Question plan, filing scope and budget"] --> D["Direct facts or statement cells"]
    P --> S["Scoped search over eligible chunks"]
    D -.->|Missing input and budget left| S
    S --> A["Dense cosine search<br/>Nomic + pgvector HNSW"]
    S --> B["Full-text search<br/>PostgreSQL GIN"]
    A --> F["Reciprocal rank fusion<br/>Optional reranking"]
    B --> F
    D --> C["Check evidence coverage and conflicts"]
    F --> C
    C -->|Sufficient| V["Calculate with Decimal as needed<br/>Write and verify cited claims"]
    C -->|Required evidence missing| W["Withhold unsupported claims"]
    V --> R["Release verified claims"]
    V -->|Verification failed| W
```

- **Routing.** The [complexity router](src/agent/complexity_router.py) chooses `FAST`, `RESEARCH` or `UNSUPPORTED`. Direct readers can use Company Facts or a [financial cell index](src/retrieval/financial_cell_index.py) built from local pages. Research workers can search in parallel, reuse results within the request and spend remaining budget on missing table evidence.
- **Ranked search.** The default [PostgreSQL retriever](src/retrieval/postgres_retriever.py) ranks 768-dimensional Nomic vectors and full-text matches separately. It combines ranks by chunk ID using reciprocal rank fusion (RRF, `k = 60`). A configured cross-encoder can rerank up to 12 candidates. The separate `POST /api/metadata/search` endpoint returns hits in `dense`, `fts` or `hybrid` mode.
- **File-backed search.** With `-LocalOnly`, [FrozenDenseRetriever](src/retrieval/frozen_dense.py) uses the bundle vectors in memory and the launcher's `statement` policy. Other policies can add a SQLite FTS5 index or MiniLM reranking. The [bundle loader](src/runtime/filing_bundle.py) validates PDFs, pages and manifests even when PostgreSQL serves ranked search.
- **Release.** The [evidence ledger](src/ledger/evidence_ledger.py) links inputs, calculations and claims within the request. A budgeted Groq reader or writer can help with unresolved questions. The [release policy](src/verification/response_policy.py) checks cited evidence and allows at most one arithmetic correction followed by re-verification. Its dispositions are `VERIFIED`, `PARTIAL`, `ABSTAIN` and `REJECTED`.

**Live SEC and Vietnam** use their own retrieval and verification paths. If a question is ambiguous, a configured [Groq fallback](src/runtime/neuro_symbolic.py) can propose a structured interpretation. The provider still has to find supporting evidence.

| Question | Live SEC | Vietnam VAS |
|---|---|---|
| What was the reported value? | Match Company Facts to an eligible accession, period and unit. Bind the value to an [HTML cell or XBRL locator](src/ingestion/sec_html_live.py). | Select a report version by issuer, cutoff and reporting scope. Read verified statement cells or note tables, keeping standalone quarters separate from year-to-date totals. |
| What does the filing say? | [Rank HTML sections and tables](src/runtime/narrative_qa.py), follow relevant note references within the filing and verify quoted clauses. | [Search PDF passages](src/ingestion/vn_narrative_index.py) with SQLite FTS5/BM25 and, when the model is cached, multilingual E5 vectors. Combine the rankings with RRF and check the quote against the page. |
| Can the result be calculated? | Check required operands and their filing provenance before computing a metric. | Check period, scope, units and the denominator before computing a ratio. A missing input can cause abstention. |

## Recorded Execution Examples

| Question | Result | Evidence |
|---|---|---|
| What were The Procter & Gamble Company's total assets in FY2026? | **VERIFIED** · USD 126,521,000,000 | [Direct XBRL lookup](docs/DEMO_COMPARISON_REPLAY.md) with zero ranked retrieval calls. |
| What was General Mills' FY2019 cash conversion cycle? | **VERIFIED** · −3.70 days | Days inventory outstanding + days sales outstanding − days payable outstanding. Inputs come from the [10-K](https://d18rn0p25nwr6d.cloudfront.net/CIK-0000040704/0fd13703-8eed-4b60-b46c-b2b3199887dc.pdf), pp. 53 and 55 (`financebench_id_04103`). |
| So sánh lợi nhuận trước thuế năm 2024 giữa VCB và TCB. | **VERIFIED** · VCB's pre-tax profit exceeded TCB's by VND 14.70 trillion | VCB reported 42,236,135 million VND on p. 67 and TCB reported 27,538,368 million VND on p. 13. Both use line `B03_XI` ([VN80](docs/BENCHMARKS.md), `PEER_VCB_TCB_PBT`). |
| What was P&G's FY2026 unadjusted EBITDA margin using operating income and cash-flow D&A? | **ABSTAIN** · missing depreciation and amortization | [Both retrieval policies](docs/DEMO_COMPARISON_REPLAY.md) found operating income and revenue. Neither established the required cash-flow input. |

## Getting Started

### Run the Windows demo

Use PowerShell from the repository root with Python 3.12 and [uv](https://docs.astral.sh/uv/) 0.11.28 or newer. To inspect results without installing anything, open the [recorded retrieval replay](docs/DEMO_COMPARISON_REPLAY.md).

```powershell
if (-not (Test-Path -LiteralPath .env)) { Copy-Item -LiteralPath .env.example -Destination .env }
```

Set `GROQ_API_KEY` in `.env`. The [launcher](demo.ps1) checks it in every mode, including `-LocalOnly`, and enables a hosted writer with a USD 20 process budget. Set `SEC_USER_AGENT` to a project name and real contact email for the first SEC download and for `-LiveSEC`. Initial setup can download packages, model weights and filings.

**Without PostgreSQL**, run the following command. `-LocalOnly` switches storage and retrieval to files. Hosted generation, translation and on-demand filing downloads can still use the network.

```powershell
.\demo.ps1 -LocalOnly
```

**With PostgreSQL**, use an existing PostgreSQL 17 database with pgvector and set `METADATA_POSTGRES_DSN`, or start a local database with Docker. This example matches the development credentials in [`.env.example`](.env.example) and binds the port to loopback.

```powershell
docker run -d --name fisco-postgres -p 127.0.0.1:5432:5432 `
  -e POSTGRES_USER=filingscope -e POSTGRES_DB=filingscope `
  -e POSTGRES_PASSWORD=filingscope -v fisco-pgdata:/var/lib/postgresql/data `
  pgvector/pgvector:pg17

docker exec fisco-postgres pg_isready -U filingscope -d filingscope
```

Once `pg_isready` reports that the database accepts connections, launch the workspace. On later starts, use `docker start fisco-postgres` if the container has stopped.

```powershell
.\demo.ps1
```

Open [the workspace](http://127.0.0.1:8765) and ask *What were The Procter & Gamble Company's total assets in FY2026?* Check [`/api/workspace`](http://127.0.0.1:8765/api/workspace) for the active backends and enabled sources. Use `Ctrl+C` before switching modes.

| Launcher option | Effect |
|---|---|
| `.\demo.ps1 -LiveSEC` | Enable EDGAR discovery alongside the frozen and Vietnam modes. |
| `.\demo.ps1 -ResearchLab -LocalOnly` | Compare retrieval policies on the same frozen generation. |
| `.\demo.ps1 -Rollback` | Revalidate and restore a previous demo generation if one exists. |

### Replay an existing bundle without Groq

If the Python environment, model cache and active demo generation are already present, start the local server directly. Use English for frozen questions because the demo's Vietnamese translation requires Groq.

```powershell
.\.venv\Scripts\python.exe -m scripts.run_local_research `
  --active-pointer .local/filingscope/active.json `
  --metadata-backend local --retrieval-backend local --no-llm-nlu
```

### Refreshing PostgreSQL

After the demo index exists, use the [backfill CLI](scripts/backfill_postgres_metadata.py) to import an updated bundle or newly extracted Vietnam cells. Set `METADATA_POSTGRES_DSN` in the **shell** for this CLI. The example uses the local Docker database above.

```powershell
$env:METADATA_POSTGRES_DSN = "postgresql://filingscope:filingscope@127.0.0.1:5432/filingscope"
uv run --locked --extra enterprise python -m scripts.backfill_postgres_metadata `
  --sec-chunks data/acceptance-2026-v2/index/corpus_chunks.jsonl `
  --vn-cache-dir .local/vn-pilot `
  --include-embeddings --verify-idempotency
```

The command imports existing text and embeddings, runs the upsert twice, compares row counts and reports metadata parity. Point `--sec-chunks` at the matching index if you use another generation.

### Offline checks

Install dependencies first. The [offline runner](scripts/run_offline_checks.py) guards outbound sockets and skips live-network tests. It does not need a Groq key.

```powershell
uv sync --locked --python 3.12
$env:METADATA_BACKEND = "local"
$env:RETRIEVAL_BACKEND = "local"
.\.venv\Scripts\python.exe -m scripts.run_offline_checks
```

## Technology Stack

| Component | Implementation |
|---|---|
| Runtime and planning | Python 3.12, Pydantic v2, LangGraph, [financial operations](src/runtime/financial_operation_engine.py) in Python `Decimal` |
| Documents | `pypdf`, `pypdfium2`, Beautiful Soup, lxml, optional Arelle (`--extra ixbrl`) and PaddleOCR (`--extra vn-ocr` plus [local OCR models](src/ingestion/vn_pdf_store.py)) |
| Retrieval | PostgreSQL 17, pgvector, GIN, NumPy, SQLite FTS5, Sentence Transformers. [Qdrant](src/retrieval/vector_store.py) is used by separate experiments. |
| Interfaces | Loopback HTTP/NDJSON, [MCP over stdio](docs/MCP_SERVER.md) (`--extra mcp`), [Excel exports](src/runtime/peer_grid_export.py) with live formulas |
| Enterprise pilot | Starlette, Uvicorn, OIDC/RBAC and a PostgreSQL job queue (`--extra enterprise`). The [Compose stack](deploy/docker-compose.yml) includes the API and EDGAR worker and requires pilot secrets and OIDC settings. |
| Verification and evaluation | [Claim checks](src/verification/), [frozen graders](src/evaluation/), pytest and [GitHub Actions](.github/workflows/backend.yml) |

## Evaluation and Benchmarks

These are **frozen results from `c97344e`**. They predate the PostgreSQL migration. The grades measure end-to-end answers under FiSco's own rubrics, and the latency figures apply to those runs only.

| Suite | External pass | Internal `VERIFIED` | Numeric checks | PDF spans reopened | Latency p50 / p95 | Hosted usage |
|---|---:|---:|---:|---:|---:|---:|
| FinanceBench SEC · Grounded V2 | **139/150 (92.7%)** | 148/150 | 92/98 | 488/488 | 34.9 / 5,988.8 ms | 21 calls in 19 cases · $0.100 |
| Vietnam · VN80 rubric | **78/80 (97.5%)** | 60/80 | 64/66 | 106/106 | 2.3 / 519.3 ms | 0 calls · $0.00 |

- **Exposure.** All 150 SEC cases were exposed during tuning. The original first-exposure holdout scored 13/45. The stricter M6 grader scored 54/150 on the full run. VN80 covers Dev50 and Validation30, with Test30 sealed.
- **Retrieval.** Only 53 SEC cases called `retriever.retrieve()`. Of those, 13/53 included a gold page in the top 10. Ranked retrieval was unmeasured for 97 direct SEC cases and for VN80, where the endpoint did not expose ranked chunks. Citation reopening is measured separately.
- **Interpretation.** A correct abstention can pass the grader. An internal `VERIFIED` answer can still fail it. These are project-specific evaluations. RAGAS was not run.

See [benchmark definitions, split results and prediction hashes](docs/BENCHMARKS.md).

## Project Structure

| Directory | Contents |
|---|---|
| [`configs/`](configs/) and [`scripts/`](scripts/) | Settings, corpus definitions, launchers, import and evaluation commands |
| [`src/ingestion/`](src/ingestion/), [`src/storage/`](src/storage/) and [`src/retrieval/`](src/retrieval/) | Source clients, PDF and HTML readers, metadata stores, indexes and rankers |
| [`src/agent/`](src/agent/), [`src/decision/`](src/decision/) and [`src/research/`](src/research/) | Task budgets, financial plans, filing scope and specialist workers |
| [`src/runtime/`](src/runtime/), [`src/ledger/`](src/ledger/) and [`src/verification/`](src/verification/) | Market-specific execution, calculations, evidence and claim checks |
| [`src/research_ui/`](src/research_ui/), [`src/mcp/`](src/mcp/) and [`src/enterprise/`](src/enterprise/) | Local workspace, MCP tools and opt-in pilot |
| [`deploy/postgres/`](deploy/postgres/) and [`tests/`](tests/) | Database migrations and test suites |

## Documentation

- [System components and PostgreSQL migrations](docs/ARCHITECTURE.md)
- [Windows setup, bundle promotion and rollback](docs/OPERATOR_RUNBOOK.md)
- [Recorded retrieval comparisons and live SEC examples](docs/DEMO_COMPARISON_REPLAY.md)
- [MCP tools and configuration](docs/MCP_SERVER.md)
- [Historical workspace and Research Lab](docs/LOCAL_RESEARCH.md)
- [Milestone history and legacy CLI](docs/MILESTONE_HISTORY.md)

## License

Released under the [MIT License](LICENSE).
