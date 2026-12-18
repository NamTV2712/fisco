<div align="center">

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/assets/fisco-logo-dark.svg">
  <source media="(prefers-color-scheme: light)" srcset="docs/assets/fisco-logo-light.svg">
  <img alt="FiSco — Financial Scope" src="docs/assets/fisco-logo-light.svg" width="194">
</picture>

<h2>Agentic RAG for Financial Research and Analysis</h2>
<p>Ask questions about U.S. SEC filings and Vietnamese financial statements.<br>
Trace each calculation to the figures, reporting periods and disclosures behind it.</p>

<p>
  <a href="#langgraph-routing"><img alt="LangGraph · Agentic RAG" src="https://img.shields.io/badge/LangGraph-Agentic_RAG-106555?style=flat-square&amp;logo=langgraph&amp;logoColor=white"></a>
  <a href="#hybrid-retrieval"><img alt="Hybrid Retrieval · RRF" src="https://img.shields.io/badge/Hybrid_Retrieval-RRF-156985?style=flat-square"></a>
  <a href="#hybrid-retrieval"><img alt="Reranking · Cross Encoder" src="https://img.shields.io/badge/Reranking-Cross_Encoder-5b4896?style=flat-square"></a>
  <a href="#technology-stack"><img alt="Groq · LLM" src="https://img.shields.io/badge/Groq-LLM-b44520?style=flat-square"></a>
  <a href="#technology-stack"><img alt="Hugging Face · Models" src="https://img.shields.io/badge/Hugging_Face-Models-8a5b11?style=flat-square&amp;logo=huggingface&amp;logoColor=white"></a>
  <br>
  <a href="#hybrid-retrieval"><img alt="PostgreSQL 17 · pgvector" src="https://img.shields.io/badge/PostgreSQL_17-pgvector-305780?style=flat-square&amp;logo=postgresql&amp;logoColor=white"></a>
  <a href="#document-processing"><img alt="SQLite · FTS5" src="https://img.shields.io/badge/SQLite-FTS5-305780?style=flat-square&amp;logo=sqlite&amp;logoColor=white"></a>
  <a href="#document-processing"><img alt="SEC · XBRL" src="https://img.shields.io/badge/SEC-XBRL-14665e?style=flat-square"></a>
  <a href="#document-processing"><img alt="Vietnam · PaddleOCR" src="https://img.shields.io/badge/Vietnam-PaddleOCR-71409b?style=flat-square"></a>
  <a href="#financial-calculations"><img alt="Excel · openpyxl" src="https://img.shields.io/badge/Excel-openpyxl-106555?style=flat-square"></a>
  <br>
  <a href="pyproject.toml"><img alt="Python · 3.12" src="https://img.shields.io/badge/Python-3.12-305780?style=flat-square&amp;logo=python&amp;logoColor=white"></a>
  <a href="pyproject.toml"><img alt="Pydantic · v2" src="https://img.shields.io/badge/Pydantic-v2-923967?style=flat-square&amp;logo=pydantic&amp;logoColor=white"></a>
  <a href="src/enterprise/pilot_api.py"><img alt="Starlette · Uvicorn" src="https://img.shields.io/badge/Starlette-Uvicorn-394b66?style=flat-square"></a>
  <a href="docs/MCP_SERVER.md"><img alt="MCP · stdio" src="https://img.shields.io/badge/MCP-stdio-394b66?style=flat-square"></a>
  <a href="deploy/docker-compose.yml"><img alt="Docker · Compose" src="https://img.shields.io/badge/Docker-Compose-205d93?style=flat-square&amp;logo=docker&amp;logoColor=white"></a>
  <a href=".github/workflows/backend.yml"><img alt="GitHub Actions · CI" src="https://img.shields.io/badge/GitHub_Actions-CI-205d93?style=flat-square&amp;logo=githubactions&amp;logoColor=white"></a>
</p>

<a href="#worked-examples">Examples</a> ·
<a href="#system-architecture">Architecture (6 diagrams)</a> ·
<a href="#technology-stack">Tech stack</a> ·
<a href="#evaluation-and-benchmarks">Results</a> ·
<a href="#getting-started">Run locally</a>

</div>

## Overview

FiSco (Financial Scope) helps analysts and developers investigate company filings in English and Vietnamese. You can look up a reported figure, calculate a financial metric, compare companies or check what was public on a particular date. The answer includes a verification status and, when available, the source records and calculation steps.

### Why financial questions need more than a text match

A search for “capital expenditure” can miss a row called *Acquisition of property and equipment*. Even a perfect match can point to last year's column, a parent company's statement or a filing published after the date under review.

| Research problem | How FiSco handles it |
|---|---|
| A formula needs figures from different statements. | Plan the required inputs, check coverage and look for missing evidence where the route permits. |
| A value depends on a header, unit or accounting definition. | Keep the table row and period together, normalize scale and apply an explicit formula. |
| A new filing or amendment changes the answer. | Restrict eligible disclosures by publication date and retain the selected version. |
| An answer sounds plausible but lacks support. | Check claims against cited evidence and withhold unsupported results. |

## What you can do

- **Read financial statements.** Look up assets, revenue and cash flow, or calculate supported metrics such as free cash flow, working capital, EBITDA margin, revenue growth and cash conversion cycle.
- **Compare companies and periods.** Check the fiscal period, currency and reporting scope behind a comparison. Supported Excel exports include source references and live formulas for calculated cells.
- **Follow SEC filings.** Enable live discovery to find eligible 10-K, 10-Q and 8-K filings and amendments. Open the official filing or inspect the XBRL fact behind a result.
- **Analyze Vietnamese reports.** Select an available HOSE report or upload a PDF. Inspect statement cells, accounting notes or quoted passages. Scans can use optional OCR.
- **Inspect retrieval.** In Research Lab, compare policies on the same frozen filings, inspect ranking changes and check whether the supporting evidence or answer changed. [See a recorded comparison](docs/DEMO_COMPARISON_REPLAY.md).

## Worked examples

### What was Cisco Systems, Inc.'s FY2026 free cash flow?

**USD 12,767 million** · `VERIFIED` in the frozen demo. Both inputs appear on PDF page 78 of Cisco's FY2026 annual report, in the cash flow statement for the year ended July 25, 2026. [SEC filing](https://www.sec.gov/Archives/edgar/data/858877/000085887726000132/csco-20260725.htm)

| Cash flow statement | USD millions |
|---|---:|
| Net cash provided by operating activities | 14,177 |
| Acquisition of property and equipment | (1,410) |
| **Free cash flow, calculated** | **12,767** |

The [financial engine](src/runtime/financial_operation_engine.py) subtracts the magnitude of the outflow once. **14,177 − 1,410 = 12,767**. Both input rows remain attached to the [calculation trace](#financial-calculations).

### So sánh lợi nhuận trước thuế năm 2024 giữa VCB và TCB

**VCB cao hơn TCB 14.697.767 triệu đồng.** In the [VN80 replay](docs/BENCHMARKS.md), FiSco matched FY2024 pre-tax profit in two bank reports. Vietcombank reported 42,236,135 million VND on page 67 and Techcombank reported 27,538,368 million VND on page 13. Both reports use the same unit. The difference is approximately VND 14.70 trillion.

## Why Agentic RAG?

A simple retrieval-augmented generation (RAG) workflow retrieves passages once and asks a language model to answer from them. This works well when one passage contains everything needed. A cash flow calculation needs two specific figures from the same period. Finding only one is a signal to keep looking or stop short of a number.

FiSco makes that choice explicit. The frozen SEC workflow can answer a direct lookup from structured data without ranked search or a model call. For more involved questions, it can plan several searches, check missing inputs and compute the result in Python. A configured language model can help interpret or write an answer. The evidence determines what FiSco can release. [Compare the execution paths](#single-pass-and-agentic-rag).

## System architecture

[Overview](#end-to-end-workflow) · [Ingestion](#document-processing) · [Agentic RAG](#single-pass-and-agentic-rag) · [LangGraph](#langgraph-routing) · [Hybrid search](#hybrid-retrieval) · [Calculation](#financial-calculations)

### End-to-end workflow

![The local API routes frozen SEC requests to LangGraph, live requests to EDGAR and Vietnam requests to a versioned PDF reader. Each path checks evidence before release.](docs/assets/excalidraw/system.svg)

The local workspace selects a provider through `source_mode`. The three providers have different sources, search methods and verification rules.

| Mode | Evidence and execution |
|---|---|
| `frozen` · default | Pinned Cisco and Procter & Gamble FY2026 demo. LangGraph coordinates direct lookups and specialist workers. PostgreSQL handles ranked search by default. |
| `live_sec` · opt-in | Discover eligible EDGAR filings at request time. Resolve facts and disclosures against official sources. [Replay a change in Cisco's reported assets](docs/DEMO_COMPARISON_REPLAY.md). |
| `vn_filings` | Select a Vietnamese report version. Read structured cells, notes and PDF passages, distinguishing separate from consolidated statements. |

### Document processing

The frozen SEC index is built ahead of time. Live SEC fetches eligible filings on demand. Vietnamese reports enter through HOSE or PDF upload, with optional OCR for scanned pages. The dotted arrows show which records are imported into PostgreSQL.

![Processing and storage paths for SEC snapshots, live EDGAR filings and Vietnamese reports.](docs/assets/excalidraw/ingestion.svg)

### Single-pass and agentic RAG

If a search finds operating cash flow but misses capital spending, FiSco can request more evidence where the policy allows it. If an input remains missing, the calculation stops.

![Single-pass generation alongside a financial plan that checks inputs and can retry a search within budget.](docs/assets/excalidraw/comparison.svg)

### LangGraph routing

In frozen SEC mode, `ComplexityRouter` assigns a route and a budget. LangGraph can send filing tasks to parallel workers, while a simple lookup can go straight to structured evidence.

![FAST, RESEARCH and UNSUPPORTED routes with LangGraph Send, evidence checks, financial reasoning and claim verification.](docs/assets/excalidraw/routing.svg)

### Hybrid retrieval

PostgreSQL runs both vector search and keyword search. Reciprocal rank fusion (RRF) combines their rankings by chunk ID. An optional cross-encoder rescores up to 12 leading candidates.

![pgvector HNSW and PostgreSQL full-text search with GIN, rank fusion and optional reranking.](docs/assets/excalidraw/retrieval.svg)

### Financial calculations

For the [Cisco example](#worked-examples), both inputs must come from the same fiscal column. The calculation preserves the source rows and treats the parenthesized amount as a cash outflow.

![Cisco FY2026 free cash flow from two cited statement rows through unit checks and Decimal arithmetic.](docs/assets/excalidraw/calculation.svg)

[Implementation details and verification rules](docs/ARCHITECTURE.md) · [Edit the six Excalidraw diagrams](docs/assets/excalidraw/)

## Technology stack

| Engineering area | Implementation and purpose |
|---|---|
| Application and API | Python 3.12, Pydantic v2, [ThreadingHTTPServer](scripts/run_local_research.py) and streamed NDJSON progress and results. |
| Agent orchestration | LangGraph `StateGraph`, conditional edges and `Send` dispatch bounded tasks. [Financial plans](src/decision/financial_question_plan.py) specify the inputs and periods needed. |
| Financial reasoning | Python `Decimal`, calculation trees, [evidence ledger](src/ledger/evidence_ledger.py) and [claim checks](src/verification/claim_verifier.py) keep arithmetic and citations inspectable. |
| Language models | Optional Groq `openai/gpt-oss-120b` for supported interpretation, writing and translation tasks. Provider budgets limit usage. |
| Retrieval and storage | PostgreSQL 17, psycopg 3, pgvector HNSW and GIN full-text search. Reciprocal rank fusion combines results. Local policies can use NumPy, SQLite FTS5 and BM25. |
| Model inference | CPU PyTorch and Sentence Transformers run pretrained Nomic embeddings, multilingual E5 or MiniLM reranking on the paths that use them. |
| Document processing | SEC Company Facts, XBRL, Beautiful Soup, lxml, pypdf and PDFium. Optional Arelle for Inline XBRL and PaddleOCR for scanned Vietnamese pages. |
| Integration and export | [MCP over stdio](docs/MCP_SERVER.md), openpyxl workbook generation and LibreOffice recalculation checks. |
| Engineering and evaluation | [uv lockfile](uv.lock), pytest, Ruff, mypy, Docker and [GitHub Actions CI](.github/workflows/backend.yml). Frozen predictions separate execution from grading. |

**Optional services.** With live SEC enabled, the local API exposes watchlist polling and briefs. The [enterprise pilot](src/enterprise/pilot_api.py) adds Starlette, Uvicorn, OIDC sign-in, role-based access, audit records and background jobs. Its [Docker Compose stack](deploy/docker-compose.yml) requires separate configuration. See [interfaces and deployment](docs/ARCHITECTURE.md#interfaces-and-deployment) and [dependency declarations](pyproject.toml).

## Evaluation and benchmarks

These frozen runs used [`c97344e`](https://github.com/NamTV2712/fisco/commit/c97344e63abb740f416348f5d42a150c5a587de2), before the PostgreSQL migration. They have not been repeated on the current backend.

| Questions | Post-run grader | Runtime `VERIFIED` |
|---|---|---:|
| Public FinanceBench SEC, all 150 after tuning | Grounded V2 **139/150 (92.7%)** · strict M6 **54/150** | 148/150 |
| Internal Vietnam VN80, Dev50 + Validation30 | VN80 rubric **78/80 (97.5%)** | 60/80 |

The project graders assess frozen answers independently of the runtime's release decision. A correct abstention can pass. All 150 SEC cases had been exposed during development. The original first-exposure holdout scored **13/45**. Vietnam Test30 remains sealed.

Only 53 SEC questions invoked ranked retrieval. Of those, 13 had a reference page in the top 10. Ranking was unmeasured for 97 direct cases and for VN80. [Scoring methods, splits, citation checks, latency and costs](docs/BENCHMARKS.md)

## Limitations

The frozen demo covers two companies. Live results depend on available filings, and Vietnamese coverage varies by issuer and period. Scans and complex tables can obscure units, column boundaries or note references. Accounting definitions and reporting scopes can also differ across companies. FiSco may return a partial answer or abstain. A citation lets you inspect the source. Internal verification can still miss an incorrect interpretation.

<details>
<summary>How to interpret the earlier pilot results</summary>

The [M38 pilot handoff](docs/scorecards/m38_pilot_candidate_handoff.md) separates measured runs from projected scores. The six-issuer onboarding exercise was a synthetic fixture rehearsal. Independent analyst timing remained unmeasured. The FinRank scores of 0/43 and 11/43 came from two scorers on the same predictions. The separate M37 ablation recorded `promotion_gate_passed: false`.

</details>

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

- [Editable Excalidraw diagrams](docs/assets/excalidraw/) and [earlier SVG sources](docs/assets/render_pipeline.py)
- [System components and PostgreSQL migrations](docs/ARCHITECTURE.md)
- [Windows setup, bundle promotion and rollback](docs/OPERATOR_RUNBOOK.md)
- [Recorded retrieval comparisons and live SEC examples](docs/DEMO_COMPARISON_REPLAY.md)
- [MCP tools and configuration](docs/MCP_SERVER.md)
- [Historical M15 workspace and retrieval comparisons](docs/LOCAL_RESEARCH.md)
- [Milestone history and legacy CLI](docs/MILESTONE_HISTORY.md)

## License

Released under the [MIT License](LICENSE).
