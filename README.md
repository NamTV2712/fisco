<div align="center">

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/assets/fisco-logo-dark.svg">
  <source media="(prefers-color-scheme: light)" srcset="docs/assets/fisco-logo-light.svg">
  <img alt="FiSco — Financial Scope" src="docs/assets/fisco-logo-light.svg" width="194">
</picture>

<h2>From Financial Filings to Verifiable Answers</h2>
<p>An Agentic RAG platform that combines adaptive retrieval, financial reasoning,<br>
and deterministic computation across U.S. and Vietnamese markets.</p>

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
  <a href="src/enterprise/pilot_api.py"><img alt="FastAPI · Uvicorn" src="https://img.shields.io/badge/FastAPI-Uvicorn-08735e?style=flat-square&amp;logo=fastapi&amp;logoColor=white"></a>
  <a href="docs/MCP_SERVER.md"><img alt="MCP · stdio" src="https://img.shields.io/badge/MCP-stdio-394b66?style=flat-square"></a>
  <a href="deploy/docker-compose.yml"><img alt="Docker · Compose" src="https://img.shields.io/badge/Docker-Compose-205d93?style=flat-square&amp;logo=docker&amp;logoColor=white"></a>
  <a href=".github/workflows/backend.yml"><img alt="GitHub Actions · CI" src="https://img.shields.io/badge/GitHub_Actions-CI-205d93?style=flat-square&amp;logo=githubactions&amp;logoColor=white"></a>
</p>

<a href="#worked-examples">Examples</a> ·
<a href="#system-architecture">Architecture (8 diagrams)</a> ·
<a href="#technology-stack">Tech stack</a> ·
<a href="#evaluation-and-benchmarks">Results</a> ·
<a href="#quick-start">Quick start</a>

</div>

## Overview

FiSco (Financial Scope) helps analysts and developers answer questions about U.S. SEC filings and Vietnamese financial statements. You can look up a reported figure, calculate a metric, compare companies or check what was public on a particular date.

FiSco uses agentic retrieval-augmented generation (RAG) to choose how to answer. A single figure may come straight from a structured fact. A calculation may require several statements, a follow-up search and a check that the figures share the right period and units. FiSco links supported claims to their sources and can withhold a number when an input is missing.

### Why financial questions need more than a text match

A search for “capital expenditure” can miss a row called *Acquisition of property and equipment*. Even a perfect match can point to last year's column, a parent company's statement or a filing published after the date under review.

| Research problem | How FiSco handles it |
|---|---|
| A formula needs figures from different statements. | Plan the required inputs, check coverage and look for missing evidence where the route permits. |
| A value depends on a header, unit or accounting definition. | Keep the table row and period together, normalize scale and apply an explicit formula. |
| A new filing or amendment changes the answer. | Restrict eligible disclosures by publication date and retain the selected version. |
| An answer sounds plausible but lacks support. | Check claims against cited evidence and withhold unsupported results. |

## What you can do

- **Ask in English or Vietnamese.** Look up assets, revenue and cash flow, or calculate supported metrics such as free cash flow, working capital, EBITDA margin, revenue growth and cash conversion cycle.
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

### Two recorded execution traces

| Frozen FY2026 question | What ran | Evidence and result |
|---|---|---|
| What were P&G’s total assets? | `FAST` checked structured facts and a statement table. **0 ranked searches.** | The `Assets` XBRL fact at June 30 supported **USD 126.521 billion**. Citation 2, `VERIFIED`. |
| Which geographic segments did Cisco disclose? | `RESEARCH` dispatched a filing worker, checked facts and tables, then assessed the evidence. **2 searches** per policy. | Page 80 supported Americas, EMEA and APJC. Reranking changed the top pages. Both policies returned the same `VERIFIED` answer. |

These [recorded runs](docs/DEMO_COMPARISON_REPLAY.md) used file-backed retrieval without Groq. The [replay JSON](docs/demo_comparison_replay.json) includes worker stages, timings and citations.

## Why Agentic RAG?

A single search for free cash flow can find operating cash flow and miss capital spending. FiSco plans the inputs first. That gives the workers a reason to search a table, a way to detect conflicting figures and a stopping rule. Python computes supported formulas with `Decimal`, so a reviewer can reproduce the arithmetic from the cited rows.

## System architecture

[Overview](#end-to-end-workflow) · [Ingestion](#document-processing) · [Agentic RAG](#single-pass-and-agentic-rag) · [LangGraph](#langgraph-routing) · [Hybrid search](#hybrid-retrieval) · [Calculation](#financial-calculations) · [Query execution](#query-execution) · [Recovery](#evidence-recovery)

### End-to-end workflow

**Docker Compose** runs an authenticated FastAPI service, PostgreSQL and an EDGAR worker. The service queues live SEC and Vietnam research jobs so the browser can poll for results. The **single-user workspace** streams answers directly and also supports frozen filings. The diagram below shows that workspace.

![The local API routes frozen SEC requests to LangGraph, live requests to EDGAR and Vietnam requests to a versioned PDF reader. Each path checks evidence before release.](docs/assets/excalidraw/system.svg)

The workspace uses `source_mode` to choose the provider.

| Mode | Evidence and execution |
|---|---|
| `frozen` · default | Pinned Cisco and Procter & Gamble FY2026 demo. LangGraph coordinates direct lookups and specialist workers. PostgreSQL handles ranked search by default. |
| `live_sec` · opt-in | Discover eligible EDGAR filings at request time. Resolve facts and disclosures against official sources. [Replay a change in Cisco's reported assets](docs/DEMO_COMPARISON_REPLAY.md). |
| `vn_filings` | Select a Vietnamese report version. Read structured cells, notes and PDF passages, distinguishing separate from consolidated statements. |

### Query execution

![A FastAPI question branches by source. Frozen SEC uses a router, early readers or specialist workers, a request ledger and release checks.](docs/assets/excalidraw/query-execution.svg)

[Follow a request through both FastAPI interfaces](docs/ARCHITECTURE.md#end-to-end-query-execution) · [Edit diagram 7](docs/assets/excalidraw/query-execution.excalidraw)

### Document processing

The frozen SEC index is built ahead of time. Live SEC fetches eligible filings on demand. Vietnamese reports enter through HOSE or PDF upload, with optional OCR for scanned pages. The dotted arrows show which records are imported into PostgreSQL.

<details>
<summary>View document processing</summary>

![Processing and storage paths for SEC snapshots, live EDGAR filings and Vietnamese reports.](docs/assets/excalidraw/ingestion.svg)

</details>

### Single-pass and agentic RAG

If a search finds operating cash flow but misses capital spending, FiSco can request more evidence where the policy allows it. If an input remains missing, the calculation stops.

<details>
<summary>View single-pass and agentic RAG</summary>

![Single-pass generation alongside a financial plan that checks inputs and can retry a search within budget.](docs/assets/excalidraw/comparison.svg)

</details>

### LangGraph routing

In frozen SEC mode, `ComplexityRouter` assigns a route and a budget. LangGraph can send filing tasks to parallel workers, while a simple lookup can go straight to structured evidence.

<details>
<summary>View LangGraph routing</summary>

![FAST, RESEARCH and UNSUPPORTED routes with LangGraph Send, evidence checks, financial reasoning and claim verification.](docs/assets/excalidraw/routing.svg)

</details>

### Hybrid retrieval

PostgreSQL runs both vector search and keyword search. Reciprocal rank fusion (RRF) combines their rankings by chunk ID. A configured cross-encoder rescores up to 12 leading candidates when at least two are available.

<details>
<summary>View hybrid retrieval</summary>

![pgvector HNSW and PostgreSQL full-text search with GIN, rank fusion and optional reranking.](docs/assets/excalidraw/retrieval.svg)

</details>

### Evidence recovery

Reranking changes the order of existing candidates. A follow-up search can bring in a missing row. The frozen graph also supports two opt-in checks after the first decision. If both are enabled, it considers the evidence-gated reader before single-pass offline recovery.

<details>
<summary>View adaptive retrieval, evidence recovery and LLM fallback</summary>

![Initial retrieval, bounded worker retries, optional evidence-gated reading, offline recovery and a separate evaluation controller.](docs/assets/excalidraw/evidence-recovery.svg)

</details>

[Eligibility and stopping rules](docs/ARCHITECTURE.md#adaptive-retrieval-and-evidence-recovery) · [Edit diagram 8](docs/assets/excalidraw/evidence-recovery.excalidraw)

### Financial calculations

For the [Cisco example](#worked-examples), both inputs must come from the same fiscal column. The calculation preserves the source rows and treats the parenthesized amount as a cash outflow.

<details>
<summary>View the calculation trace</summary>

![Cisco FY2026 free cash flow from two cited statement rows through unit checks and Decimal arithmetic.](docs/assets/excalidraw/calculation.svg)

</details>

[Implementation details and verification rules](docs/ARCHITECTURE.md) · [Edit all eight Excalidraw diagrams](docs/assets/excalidraw/)

## Technology stack

| Engineering area | Implementation and purpose |
|---|---|
| Application and API | Python 3.12, FastAPI, Pydantic v2 and Uvicorn serve the [Docker pilot](src/enterprise/pilot_api.py) and [streaming demo](scripts/run_local_research.py). |
| Agent orchestration | LangGraph `StateGraph`, conditional edges and `Send` dispatch bounded tasks. [Financial plans](src/decision/financial_question_plan.py) specify the inputs and periods needed. |
| Financial reasoning | Python `Decimal`, calculation trees, [evidence ledger](src/ledger/evidence_ledger.py) and [claim checks](src/verification/claim_verifier.py) keep arithmetic and citations inspectable. |
| Language models | Optional Groq `openai/gpt-oss-120b` for supported interpretation, writing and translation tasks. Provider budgets limit usage. |
| Retrieval and storage | PostgreSQL 17, psycopg 3, pgvector HNSW and GIN full-text search. Reciprocal rank fusion combines results. Local policies can use NumPy, SQLite FTS5 and BM25. |
| Model inference | CPU PyTorch and Sentence Transformers run pretrained Nomic embeddings, multilingual E5 or MiniLM reranking on the paths that use them. |
| Document processing | SEC Company Facts, XBRL, Beautiful Soup, lxml, pypdf and PDFium. Optional Arelle for Inline XBRL and PaddleOCR for scanned Vietnamese pages. |
| Integration and export | [MCP over stdio](docs/MCP_SERVER.md), openpyxl workbook generation and LibreOffice recalculation checks. |
| Engineering and evaluation | [uv lockfile](uv.lock), pytest, Ruff, mypy, Docker and [GitHub Actions CI](.github/workflows/backend.yml). Frozen predictions separate execution from grading. |

[Deployment and interfaces](docs/ARCHITECTURE.md#interfaces-and-deployment) covers OIDC, role checks, audit records and job processing. See the [dependency declarations](pyproject.toml) for versions.

## Evaluation and benchmarks

These frozen runs used [`c97344e`](https://github.com/NamTV2712/fisco/commit/c97344e63abb740f416348f5d42a150c5a587de2), before PostgreSQL retrieval and FastAPI. Timings are per question. Model costs exclude infrastructure. These runs do not measure the current Docker deployment.

| Questions | Post-run grader | Runtime `VERIFIED` | p50 / p95 | Groq calls · total model cost |
|---|---|---:|---:|---:|
| Public FinanceBench SEC, all 150 after tuning | Grounded V2 **139/150 (92.7%)** · strict M6 **54/150** | 148/150 | 34.91 / 5,988.79 ms | 21 across 19 cases · $0.100264 |
| Internal Vietnam VN80, Dev50 + Validation30 | VN80 rubric **78/80 (97.5%)** | 60/80 | 2.27 / 519.25 ms | 0 · $0.00 |

The project graders assess frozen answers independently of the runtime's release decision. A correct abstention can pass. All 150 SEC cases had been exposed during development. The original first-exposure holdout scored **13/45**. Vietnam Test30 remains sealed.

Only 53 SEC questions invoked ranked retrieval. Of those, 13 had a reference page in the top 10. Ranking was unmeasured for 97 direct cases and for VN80. [Scoring methods, splits, citation checks, latency and costs](docs/BENCHMARKS.md)

## Limitations

The frozen demo covers two companies. Live results depend on available filings, and Vietnamese coverage varies by issuer and period. Scans and complex tables can obscure units, column boundaries or note references. Accounting definitions and reporting scopes can also differ across companies. FiSco may return a partial answer or abstain. A citation lets you inspect the source. Internal verification can still miss an incorrect interpretation.

<details>
<summary>How to interpret the earlier pilot results</summary>

The [M38 pilot handoff](docs/scorecards/m38_pilot_candidate_handoff.md) separates measured runs from projected scores. The six-issuer onboarding exercise was a synthetic fixture rehearsal. Independent analyst timing remained unmeasured. The FinRank scores of 0/43 and 11/43 came from two scorers on the same predictions. The separate M37 ablation recorded `promotion_gate_passed: false`.

</details>

## Quick start

**Docker pilot.** From the repository root, [configure the database password, session secret, OIDC client and SEC access](docs/ARCHITECTURE.md#run-the-docker-pilot). Start the three services and check readiness with the default port.

```sh
docker compose -f deploy/docker-compose.yml up -d --build --wait
curl -fsS http://127.0.0.1:8765/health/ready
```

[Grant a workspace role](docs/ARCHITECTURE.md#run-the-docker-pilot) before signing in. The pilot returns a job ID for research requests. To inspect a result without setup, open the [recorded replay](docs/DEMO_COMPARISON_REPLAY.md).

<details>
<summary>Streaming API example for the single-user workspace</summary>

Start the [Windows demo](docs/OPERATOR_RUNBOOK.md#getting-started) separately. Both launchers default to port 8765. This request uses the demo’s frozen bundle.

```sh
curl -N http://127.0.0.1:8765/api/research -H 'Content-Type: application/json' -d @- <<'JSON'
{"question":"What were The Procter & Gamble Company's total assets in FY2026?","language":"en","source_mode":"frozen"}
JSON
```

The API streams newline-delimited JSON. This abbreviated example uses the [recorded P&G result](docs/demo_comparison_replay.json) and the current event format. Intermediate events, other fields and the other source are omitted.

```jsonl
{"type":"progress","stage":"understanding_question"}
{"type":"result","result":{"status":"VERIFIED","route":"FAST","answer":"The Procter & Gamble Company reported total assets of USD 126,521,000,000 for FY2026. [Source 2]","sources":[{"citation":2,"type":"XBRL_FACT","tag":"Assets","end":"2026-06-30","accession":"0000080424-26-000103"}],"verification":{"disposition":"VERIFIED"}}}
```

</details>

## Documentation

- [Editable Excalidraw diagrams](docs/assets/excalidraw/) and [earlier SVG sources](docs/assets/render_pipeline.py)
- [System components and PostgreSQL migrations](docs/ARCHITECTURE.md)
- [Getting started and local setup](docs/OPERATOR_RUNBOOK.md#getting-started) · [Project structure](docs/ARCHITECTURE.md#project-structure)
- [Recorded retrieval comparisons and live SEC examples](docs/DEMO_COMPARISON_REPLAY.md)
- [MCP tools and configuration](docs/MCP_SERVER.md)
- [Historical M15 workspace and retrieval comparisons](docs/LOCAL_RESEARCH.md)
- [Milestone history and legacy CLI](docs/MILESTONE_HISTORY.md)

## License

Released under the [MIT License](LICENSE).
