<div align="center">

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/assets/fisco-logo-dark.svg">
  <source media="(prefers-color-scheme: light)" srcset="docs/assets/fisco-logo-light.svg">
  <img alt="FiSco — Financial Scope" src="docs/assets/fisco-logo-light.svg" width="300">
</picture>

<h2>Financial statement analysis with verifiable answers</h2>
<p>Compare companies, calculate financial metrics and trace each figure to a U.S. SEC filing or a Vietnamese financial report.</p>

<p>
  <a href="#routing-and-orchestration"><img alt="Agentic RAG" src="https://img.shields.io/badge/Agentic_RAG-106555?style=flat-square"></a>
  <a href="#routing-and-orchestration"><img alt="LangGraph StateGraph" src="https://img.shields.io/badge/LangGraph-StateGraph-115e59?style=flat-square&logo=langgraph&logoColor=white"></a>
  <a href="#retrieval-and-verification"><img alt="Hybrid retrieval" src="https://img.shields.io/badge/Hybrid_Retrieval-Dense_%2B_FTS-154f78?style=flat-square"></a>
  <img alt="RRF and reranking" src="https://img.shields.io/badge/RRF-Cross_Encoder-4f4685?style=flat-square">
  <img alt="Groq LLM" src="https://img.shields.io/badge/Groq-LLM-b44520?style=flat-square">
  <br>
  <img alt="Python 3.12" src="https://img.shields.io/badge/Python-3.12-305780?style=flat-square&logo=python&logoColor=white">
  <img alt="Pydantic v2" src="https://img.shields.io/badge/Pydantic-v2-8b345a?style=flat-square&logo=pydantic&logoColor=white">
  <img alt="PostgreSQL 17" src="https://img.shields.io/badge/PostgreSQL-17-305780?style=flat-square&logo=postgresql&logoColor=white">
  <img alt="pgvector HNSW" src="https://img.shields.io/badge/pgvector-HNSW-305780?style=flat-square">
  <img alt="SQLite FTS5" src="https://img.shields.io/badge/SQLite-FTS5-305780?style=flat-square&logo=sqlite&logoColor=white">
  <img alt="Hugging Face" src="https://img.shields.io/badge/Hugging_Face-Models-6b5021?style=flat-square&logo=huggingface&logoColor=white">
  <br>
  <img alt="SEC XBRL" src="https://img.shields.io/badge/SEC-XBRL-374862?style=flat-square">
  <img alt="PaddleOCR" src="https://img.shields.io/badge/PaddleOCR-374862?style=flat-square">
  <img alt="Starlette and Uvicorn" src="https://img.shields.io/badge/Starlette-Uvicorn-374862?style=flat-square">
  <img alt="MCP stdio" src="https://img.shields.io/badge/MCP-stdio-374862?style=flat-square">
  <img alt="Docker Compose" src="https://img.shields.io/badge/Docker-Compose-205d93?style=flat-square&logo=docker&logoColor=white">
  <a href=".github/workflows/backend.yml"><img alt="GitHub Actions CI" src="https://img.shields.io/badge/GitHub_Actions-CI-205d93?style=flat-square&logo=githubactions&logoColor=white"></a>
</p>

<p>
  <a href="#system-architecture">Architecture</a> ·
  <a href="#ingestion-and-indexing">Ingestion</a> ·
  <a href="#routing-and-orchestration">LangGraph</a> ·
  <a href="#retrieval-and-verification">Retrieval</a> ·
  <a href="#technology-stack">Tech stack</a> ·
  <a href="#getting-started">Run locally</a> ·
  <a href="#evaluation-and-benchmarks">Benchmarks</a>
</p>

</div>

## Overview

**FiSco (Financial Scope)** answers questions in English and Vietnamese. It combines financial statement lookups with **Agentic RAG** for questions that require evidence from several parts of a filing. Calculations use Python `Decimal`. Each result shows its verification status and the sources behind it.

> **What were Cisco Systems, Inc.'s latest reported total assets?**
>
> On September 2, 2026, the latest available 10-K reported **USD 129,637 million**. By November 24, a new 10-Q had been filed and the answer was **USD 129,458 million**.
>
> [Follow the same question across both filings](docs/DEMO_COMPARISON_REPLAY.md) to see how `knowledge_as_of` changes which evidence is eligible.

## System Architecture

### End-to-end pipeline

The [local API server](scripts/run_local_research.py) dispatches `POST /api/research` by `source_mode`. It streams progress events followed by a result or error as newline-delimited JSON (NDJSON).

![FiSco routes questions to frozen SEC, live EDGAR or Vietnam VAS and returns a checked result with citations.](docs/assets/fisco-analysis-pipeline.svg)

| Source mode | When to use it | What a citation can open |
|---|---|---|
| [`frozen`](src/runtime/application.py) · default | Reproduce a question against the pinned Procter & Gamble and Cisco FY2026 demo. | A physical PDF page, statement row or SEC Company Facts record. |
| [`live_sec`](src/runtime/live_sec.py) · enable with `-LiveSEC` | Look for a newly filed 10-K, 10-Q, 8-K or amendment as of a given date. | An EDGAR accession and official HTML cell, passage, exhibit or XBRL fact. |
| [`vn_filings`](src/runtime/vietnam_provider.py) | Query an official Vietnamese report or select an uploaded PDF by `selected_source_id`. | The PDF version and page, with a cell crop or quoted span when available. |

### Ingestion and indexing

The frozen demo builds its index ahead of time. Live SEC and Vietnam can acquire documents during a request and reuse cached files on later requests.

![Processing and storage of SEC snapshots, live EDGAR filings, HOSE reports and uploaded PDFs.](docs/assets/fisco-filing-ingestion.svg)

**Frozen SEC.** The [acquisition script](scripts/prepare_acceptance_2026.py) checks the PDFs against pinned SHA-256 digests and captures Company Facts through the bundle cutoff. The [index builder](scripts/prepare_independent_corpus.py) writes `pages.jsonl`, `index/corpus_chunks.jsonl`, `index/embedded_chunks.jsonl` and manifests. [Promotion](src/runtime/demo_bundle.py) validates a generation without questions or labels, then atomically updates `.local/filingscope/active.json`. Restart the server to load a promoted generation. Live filings never change this two-company inventory.

**Live SEC.** [LiveSecService](src/runtime/live_sec.py) resolves the issuer and selects eligible filings from EDGAR submissions. For event searches, it checks SEC full-text search candidates against those submissions. [SourceCache](src/ingestion/sec_corpus.py) checks cached bytes against SHA-256 receipts under `.local/filingscope/live-sec/`. Metric requests can publish an immutable snapshot of the selected filings and source receipts. A new filing can be used here without rebuilding the demo index.

**Vietnam.** The provider can fetch a Top-50 annual filing via `POST /api/vn/fetch`, discover annual or interim reports through [HOSE](src/ingestion/vn_hose_client.py), or accept a PDF via `POST /api/vn/upload`. [VnPilotCache](src/ingestion/vn_pdf_store.py) stores the original bytes by hash and tracks versions in `.local/vn-pilot/registry.json`. An undated upload must be selected explicitly for a fact lookup.

The [table extractor](src/ingestion/vn_table_extractor.py) reads native text and coordinates first. Scanned pages can use PaddleOCR when the optional package and model files are available. FiSco normalizes Vietnamese numbers and units, checks statement identities where applicable and caches the extraction. Only verified numeric cells become facts.

**PostgreSQL imports** are shown with dotted arrows. The [default settings](configs/settings.py) use `METADATA_BACKEND=postgres` and `RETRIEVAL_BACKEND=postgres`. Raw PDFs stay on disk.

- At startup, the server migrates the schema. If `chunk_metadata` is empty, it [imports](src/storage/metadata_store.py) SEC chunks and vectors from the active bundle plus available Vietnam filing and cell records. `--no-auto-backfill` disables this step.
- Once the table has rows, [refresh PostgreSQL explicitly](#refreshing-postgresql) to import later changes. A Vietnam upload can register filing metadata immediately. Extraction and narrative search continue to use the local PDF cache.

### Routing and orchestration

The frozen SEC path uses two LangGraph `StateGraph` workflows.

1. **Routing.** The [ComplexityRouter](src/agent/complexity_router.py) uses [EvidenceRequirementExtractor](src/decision/requirement_extractor.py) to identify companies, metrics and periods. Deterministic rules check the request against filing coverage. Conditional edges select a path with its own `RouteBudget` for tools, retrieval and model calls.
2. **Orchestration.** The [SpecialistResearchGraph](src/agent/specialist_graph.py) coordinates direct lookups or a supervisor and filing workers. The evidence analyst checks the inputs before calculation, writing and claim verification.

![LangGraph routing from ComplexityRouter through FAST, RESEARCH or UNSUPPORTED, with parallel filing workers, an evidence ledger and claim verification.](docs/assets/fisco-langgraph-routing.svg)

| Route | What happens | Example |
|---|---|---|
| `FAST` | Read a structured fact or [statement cell](src/retrieval/financial_cell_index.py). A complete lookup can skip ranked retrieval. | What were The Procter & Gamble Company's total assets in FY2026? |
| `RESEARCH` | The supervisor uses `Send` to distribute filing searches when concurrency is supported. Workers merge text, table and Company Facts evidence and reuse results within the request. | What was The Procter & Gamble Company's FY2026 unadjusted EBITDA margin using operating income and cash-flow D&A? |
| `UNSUPPORTED` | The graph stops without tool calls when no supported path applies. | What was Cisco Systems, Inc.'s FY2026 revenue excluding taxes and currency effects? |

[FinancialQuestionPlan](src/decision/financial_question_plan.py) identifies metrics, periods, inputs and expected outputs. [FilingScope](src/research/filing_scope.py) restricts eligible documents. The [financial operation engine](src/runtime/financial_operation_engine.py) can resolve supported calculations such as free cash flow and revenue CAGR directly from verified cells before the general workflow runs.

### Retrieval and verification

When a question needs ranked passages, the [PostgreSQL retriever](src/retrieval/postgres_retriever.py) combines semantic similarity and keyword matches by chunk ID. Reciprocal rank fusion (RRF) rewards passages that rank well in both lists.

![PostgreSQL dense and full-text retrieval, reciprocal rank fusion and optional reranking of the first 12 candidates.](docs/assets/fisco-hybrid-search.svg)

- **Inspect the ranking.** `POST /api/metadata/search` exposes `dense`, `fts` and `hybrid` results with document, market, publication and reporting-scope filters.
- **Run from files.** With `-LocalOnly`, [FrozenDenseRetriever](src/retrieval/frozen_dense.py) uses in-memory vectors and the `statement` policy. Other policies can add SQLite FTS5 or MiniLM reranking. The [bundle loader](src/runtime/filing_bundle.py) validates PDFs, pages and manifests even when PostgreSQL serves ranked search.
- **Check the answer.** The [evidence ledger](src/ledger/evidence_ledger.py) links inputs, calculations and claims. A budgeted Groq reader or writer can help with unresolved questions. The [release policy](src/verification/response_policy.py) checks cited evidence and permits one arithmetic correction followed by re-verification. It can release all or part of an answer, abstain or reject a draft.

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
| What was Cisco Systems, Inc.'s FY2026 free cash flow? | **VERIFIED** · USD 12,767 million | FY2026 cash flow statement, PDF p. 78. Operating cash flow of 14,177 less 1,410 spent on property and equipment, in USD millions. |
| What was Cisco Systems, Inc.'s revenue CAGR from FY2024 to FY2026? | **VERIFIED** · 8.5% | FY2026 statement of operations, PDF p. 76. Revenue grew from USD 53,803 million to USD 63,325 million over two years. |
| What was General Mills' FY2019 cash conversion cycle? | **VERIFIED** · −3.70 days | Days inventory outstanding + days sales outstanding − days payable outstanding. Inputs come from the [10-K](https://d18rn0p25nwr6d.cloudfront.net/CIK-0000040704/0fd13703-8eed-4b60-b46c-b2b3199887dc.pdf), pp. 53 and 55 (`financebench_id_04103`). |
| So sánh lợi nhuận trước thuế năm 2024 giữa VCB và TCB. | **VERIFIED** · VCB's pre-tax profit exceeded TCB's by VND 14.70 trillion | VCB reported 42,236,135 million VND on p. 67 and TCB reported 27,538,368 million VND on p. 13. Both use line `B03_XI` ([VN80](docs/BENCHMARKS.md), `PEER_VCB_TCB_PBT`). |
| What was The Procter & Gamble Company's FY2026 unadjusted EBITDA margin using operating income and cash-flow D&A? | **VERIFIED** · 26.3% | FY2026 PDF pp. 49 and 52. Operating income plus depreciation and amortization, divided by net sales, gives (19,748 + 3,160) / 87,032. |

The [earlier demo replay](docs/DEMO_COMPARISON_REPLAY.md) records an abstention on the EBITDA question. The current loader combines validated filing metadata with the PDF, and the parser recognizes the unit in the cash flow table header.

## Technology Stack

| Layer | Technologies and role |
|---|---|
| Language and contracts | Python 3.12, `uv`, Pydantic v2 and `pydantic-settings` for typed plans, validation and configuration |
| Routing and orchestration | **LangGraph** `StateGraph`, conditional edges and `Send` for **Agentic RAG**. `ComplexityRouter`, `RouteBudget` and specialist workers control execution. |
| Financial calculations | Python `Decimal`, [formula compiler](src/decision/financial_formula_compiler.py), [calculation trees](src/runtime/calc_tree.py) and `EvidenceLedger` for ratios, growth, cash flow and source lineage |
| SEC ingestion | EDGAR submissions, Company Facts, full-text search, Beautiful Soup, lxml, `pypdf` and optional Arelle for Inline XBRL (`--extra ixbrl`) |
| Vietnam ingestion | HOSE, VAS statement and note readers, PDFium via `pypdfium2`, Pillow and optional PaddleOCR / PaddlePaddle (`--extra vn-ocr` plus [verified model files](src/ingestion/vn_pdf_store.py)) |
| Hybrid retrieval | PostgreSQL 17, psycopg 3, pgvector HNSW, GIN full-text indexes and RRF. Local paths use NumPy and SQLite FTS5/BM25. [Qdrant](src/retrieval/vector_store.py) supports separate experiments. |
| Embeddings and reranking | CPU PyTorch, Hugging Face Transformers, Sentence Transformers, Nomic Embed Text v1.5, multilingual E5 and the MiniLM cross-encoder |
| Hosted language model | Groq SDK, `openai/gpt-oss-120b` and `tiktoken` for optional language tasks, including structured intent, evidence-based writing and translation |
| API and tools | Python `ThreadingHTTPServer`, NDJSON, [MCP over stdio](docs/MCP_SERVER.md) (`--extra mcp`), [Excel workbooks](src/runtime/peer_grid_export.py) with `openpyxl` and LibreOffice recalculation checks |
| Enterprise pilot | Starlette, Uvicorn, Authlib, OIDC, role-based access control and a PostgreSQL job queue (`--extra enterprise`) |
| Delivery and quality | [Docker Compose](deploy/docker-compose.yml) for PostgreSQL, the pilot API and EDGAR worker. [GitHub Actions](.github/workflows/backend.yml), pytest, Ruff and mypy for automated checks. The full pilot stack requires OIDC settings and secrets. |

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

<details>
<summary>How to interpret the earlier pilot results</summary>

The [M38 pilot handoff](docs/scorecards/m38_pilot_candidate_handoff.md) separates measured runs from projected scores. The six-issuer onboarding exercise was a synthetic fixture rehearsal. Independent analyst timing remained unmeasured. The FinRank scores of 0/43 and 11/43 came from two scorers on the same predictions. The separate M37 ablation recorded `promotion_gate_passed: false`.

</details>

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

- [SVG diagram source](docs/assets/render_pipeline.py) · Regenerate with `python docs/assets/render_pipeline.py`
- [System components and PostgreSQL migrations](docs/ARCHITECTURE.md)
- [Windows setup, bundle promotion and rollback](docs/OPERATOR_RUNBOOK.md)
- [Recorded retrieval comparisons and live SEC examples](docs/DEMO_COMPARISON_REPLAY.md)
- [MCP tools and configuration](docs/MCP_SERVER.md)
- [Workspace and retrieval comparisons](docs/LOCAL_RESEARCH.md)
- [Milestone history and legacy CLI](docs/MILESTONE_HISTORY.md)

## License

Released under the [MIT License](LICENSE).
