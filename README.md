<div align="center">

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/assets/fisco-logo-dark.svg">
  <source media="(prefers-color-scheme: light)" srcset="docs/assets/fisco-logo-light.svg">
  <img alt="FiSco — Financial Scope" src="docs/assets/fisco-logo-light.svg" width="194">
</picture>

<h2>From Financial Filings to Verifiable Answers</h2>
<p>Agentic RAG for U.S. SEC filings and Vietnamese financial statements.<br>
Trace a reported figure or a calculated metric back to the disclosure that supports it.</p>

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
  <a href="compose.yaml"><img alt="Docker · Compose" src="https://img.shields.io/badge/Docker-Compose-205d93?style=flat-square&amp;logo=docker&amp;logoColor=white"></a>
  <a href=".github/workflows/backend.yml"><img alt="GitHub Actions · CI" src="https://img.shields.io/badge/GitHub_Actions-CI-205d93?style=flat-square&amp;logo=githubactions&amp;logoColor=white"></a>
</p>

<a href="#worked-examples">Examples</a> ·
<a href="#system-architecture">Architecture (8 diagrams)</a> ·
<a href="#technology-stack">Tech stack</a> ·
<a href="#evaluation-and-benchmarks">Results</a> ·
<a href="#quick-start">Quick start</a>

</div>

## Overview

FiSco (Financial Scope) helps analysts and developers investigate company filings. You can look up a figure, calculate a metric, compare reporting periods or check what was public on a particular date.

Consider a question about free cash flow. Cisco calls capital spending *Acquisition of property and equipment*. Finding that row is only the first step. The answer also depends on the fiscal column, the scale of the figures and whether the outflow is already negative.

FiSco uses agentic retrieval-augmented generation (RAG) to decide which evidence to collect. It can read a structured fact directly, search for missing inputs or withhold a calculation. A reviewer can inspect the cited rows, formula and verification status.

## What you can do

- **Ask in English or Vietnamese.** Look up assets, revenue and cash flow, or calculate supported metrics such as free cash flow, working capital, EBITDA margin, revenue growth and cash conversion cycle.
- **Compare companies and periods.** Check the fiscal period, currency and reporting scope behind a comparison. Supported Excel exports include source references and live formulas for calculated cells.
- **Follow SEC filings.** Enable live discovery to find eligible 10-K, 10-Q and 8-K filings and amendments. Open the official filing or inspect the XBRL fact behind a result.
- **Analyze Vietnamese reports.** Select an available HOSE report or upload a PDF in the single-user workspace. Inspect statement cells, accounting notes or quoted passages. Scans can use optional OCR.
- **Inspect retrieval.** The [file-backed Research Lab](docs/DEMO_COMPARISON_REPLAY.md) compares two ranking policies on the same filings and shows which sources and answers changed.

## Worked examples

### What was Cisco Systems, Inc.'s FY2026 free cash flow?

**USD 12,767 million** using operating cash flow less capital spending. Both rows appear on PDF page 78 of Cisco's FY2026 annual report, in the consolidated cash flow statement for the year ended July 25, 2026. [SEC filing](https://www.sec.gov/Archives/edgar/data/858877/000085887726000132/csco-20260725.htm)

| Cash flow statement | USD millions |
|---|---:|
| Net cash provided by operating activities | 14,177 |
| Acquisition of property and equipment | (1,410) |
| **Free cash flow, calculated** | **12,767** |

The [financial engine](src/runtime/financial_operation_engine.py) subtracts the magnitude of the outflow once. **14,177 − 1,410 = 12,767**. Both input rows remain attached to the [calculation trace](#financial-calculations).

### So sánh lợi nhuận trước thuế năm 2024 giữa VCB và TCB

**VCB cao hơn TCB 14.697.767 triệu đồng.** In the [VN80 replay](docs/BENCHMARKS.md), FiSco matched FY2024 pre-tax profit in two bank reports. Vietcombank reported 42,236,135 million VND on page 67 and Techcombank reported 27,538,368 million VND on page 13. Both reports use the same unit. The difference is approximately VND 14.70 trillion.

### Two recorded execution traces

| FY2026 question | Execution | Cited result |
|---|---|---|
| What were Procter & Gamble's total assets? | `FAST` checked Company Facts and a statement table. **0 ranked searches** in 24.6 ms. | The June 30 XBRL fact `Assets` supported **USD 126.521 billion**. Citation 2, `VERIFIED`. |
| Which geographic segments did Cisco disclose? | `RESEARCH` ran **2 searches** in 178.5 ms. A filing passage supported the answer even though the table search found no match. | Page 80 supported Americas, EMEA and APJC. Citation 1, `VERIFIED`. |

These are single requests using the historical file-backed `statement` policy. Both recorded zero LLM calls. Adding lexical search and reranking changed Cisco's top pages and raised request time to 1,400.3 ms, with the same answer. [Compare the traces](docs/DEMO_COMPARISON_REPLAY.md) · [Inspect the recorded JSON](docs/demo_comparison_replay.json)

## System architecture

[Overview](#end-to-end-workflow) · [Query execution](#query-execution) · [Ingestion](#document-processing) · [Agentic RAG](#single-pass-and-agentic-rag) · [LangGraph](#langgraph-routing) · [Hybrid search](#hybrid-retrieval) · [Recovery](#evidence-recovery) · [Calculation](#financial-calculations)

### End-to-end workflow

The [single-user workspace](compose.yaml) streams answers from frozen SEC, live SEC and Vietnam providers. Its assistant can explain a formula, find a filing and pass a follow-up question to the same research pipeline shown below. The [authenticated pilot](deploy/docker-compose.yml) queues live SEC and Vietnam jobs for a separate worker. Both stacks use PostgreSQL.

![The local API routes frozen SEC requests to LangGraph, live requests to EDGAR and Vietnam requests to a versioned PDF reader. Each path checks evidence before release.](docs/assets/excalidraw/system.svg)

| Workspace `source_mode` | Evidence and execution |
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

A single retrieval pass can miss one side of a formula. FiSco uses the required operands to check coverage. A worker can spend remaining budget on a table-specific query, then stop if the evidence still cannot support the calculation.

<details>
<summary>View single-pass and agentic RAG</summary>

![Single-pass generation alongside a financial plan that checks inputs and can retry a search within budget.](docs/assets/excalidraw/comparison.svg)

</details>

### LangGraph routing

Frozen SEC uses two LangGraph `StateGraph` workflows. **ComplexityRouter** chooses a route and resource limits. When a specialist workflow is needed, **SpecialistResearchGraph** coordinates the workers. Only filing tasks fan out through `Send`. Structured facts and tables are checked in sequence on the research route.

![Two LangGraph workflows showing FAST, RESEARCH and UNSUPPORTED, conditional filing fan-out, evidence analysis and claim checks.](docs/assets/excalidraw/routing.svg)

[Graph state, route budgets and evidence reuse](docs/ARCHITECTURE.md#agentic-financial-reasoning) · [Edit diagram 4](docs/assets/excalidraw/routing.excalidraw)

### Hybrid retrieval

PostgreSQL combines keyword matches for exact labels with vector matches for related wording. Reciprocal rank fusion (RRF) uses rank positions so the two scoring scales can differ. An optional cross-encoder rescores up to 12 candidates when at least two are available.

<details>
<summary>View hybrid retrieval</summary>

![pgvector HNSW and PostgreSQL full-text search with GIN, rank fusion and optional reranking.](docs/assets/excalidraw/retrieval.svg)

</details>

### Evidence recovery

Reranking reorders existing candidates. Follow-up retrieval can find a missing row. After the first decision, two optional checks can review remaining gaps. When both are enabled, FiSco considers an evidence-gated model answer first, then checks whether one offline recovery pass is still warranted.

<details>
<summary>View adaptive retrieval, evidence recovery and LLM fallback</summary>

![Initial retrieval, bounded worker retries, optional evidence-gated reading, offline recovery and a separate evaluation controller.](docs/assets/excalidraw/evidence-recovery.svg)

</details>

[Eligibility and stopping rules](docs/ARCHITECTURE.md#adaptive-retrieval-and-evidence-recovery) · [Edit diagram 8](docs/assets/excalidraw/evidence-recovery.excalidraw)

### Financial calculations

FiSco uses `Decimal` for supported formulas and records the inputs with their source IDs. The [Cisco example](#worked-examples) shows why sign handling matters when subtracting capital spending.

<details>
<summary>View the calculation trace</summary>

![Cisco FY2026 free cash flow from two cited statement rows through unit checks and Decimal arithmetic.](docs/assets/excalidraw/calculation.svg)

</details>

[Implementation details and verification rules](docs/ARCHITECTURE.md) · [Edit all eight Excalidraw diagrams](docs/assets/excalidraw/)

## Technology stack

| Engineering area | Implementation and purpose |
|---|---|
| Application and API | Python 3.12, FastAPI, Pydantic v2 and Uvicorn serve the [Docker pilot](src/enterprise/pilot_api.py) and [streaming demo](scripts/run_local_research.py). |
| Agent orchestration | LangGraph controls dispatch. FiSco's [financial planner](src/decision/financial_question_plan.py) specifies operations, periods and evidence requirements. |
| Financial reasoning | Python `Decimal`, calculation trees, [evidence ledger](src/ledger/evidence_ledger.py) and [claim checks](src/verification/claim_verifier.py) keep arithmetic and citations inspectable. |
| Language models | Optional Groq `openai/gpt-oss-120b` for supported interpretation, writing and translation tasks. Provider budgets limit usage. |
| Retrieval and storage | PostgreSQL 17 and psycopg 3 persist metadata and chunks. pgvector HNSW indexes vectors and GIN indexes search text. File-backed policies can use NumPy and SQLite FTS5/BM25. |
| Model inference | PyTorch and Sentence Transformers run pretrained Nomic embeddings for SEC passages, optional multilingual E5 for Vietnam and MiniLM for selected reranking policies. |
| Document processing | SEC Company Facts, XBRL, Beautiful Soup, lxml, pypdf and PDFium. Optional Arelle for Inline XBRL and PaddleOCR for scanned Vietnamese pages. |
| Integration and export | [MCP over stdio](docs/MCP_SERVER.md), openpyxl workbook generation and LibreOffice recalculation checks. |
| Engineering and evaluation | [uv lockfile](uv.lock), pytest, Ruff, mypy, Docker and [GitHub Actions CI](.github/workflows/backend.yml). Frozen predictions separate execution from grading. |

[Deployment and interfaces](docs/ARCHITECTURE.md#interfaces-and-deployment) covers OIDC, role checks, audit records and job processing. See the [dependency declarations](pyproject.toml) for versions.

## Evaluation and benchmarks

The 20 December 2026 evaluation at [`fe8f2e4`](https://github.com/NamTV2712/fisco/commit/fe8f2e469f3214e7b862ed0710a15b99b09886e2) covered **150 public FinanceBench questions** and **80 internal Vietnam questions**. On the same SEC questions, file-backed retrieval passed **19 more cases** than the default PostgreSQL configuration.

| Suite and configuration | Grader | Passed | Runtime `VERIFIED` | p50 / p95 | Groq calls · cost |
|---|---|---:|---:|---:|---:|
| FinanceBench SEC · PostgreSQL 17 + pgvector | Grounded V2 | **121/150 (80.7%)** | 129/150 | 107 ms / 13.34 s | 46 · $0.1930 |
| FinanceBench SEC · file-backed | Grounded V2 | **140/150 (93.3%)** | 150/150 | 44 ms / 1.11 s | 7 · $0.0321 |
| Vietnam VN80 · PostgreSQL 17 | VN80 rubric | **78/80 (97.5%)** | 60/80 | 30 ms / 1.59 s | 0 · $0.00 |

FiSco's graders score frozen predictions independently of the runtime's `VERIFIED` status. Timings are per question. Costs cover answer generation for each run and exclude evaluation and infrastructure.

- **FinanceBench.** All questions had been seen during development. The original holdout scored **13/45** on first exposure. On the full post-tuning set, the stricter M6 grader accepted **36/150** with PostgreSQL and **54/150** with file-backed retrieval.
- **Evidence.** The PostgreSQL run cited a reference page for **140/150** SEC questions. Of the 53 questions with ranked search, **16/53** had a reference page in the first ten distinct pages.
- **Vietnam.** FiSco answered 68 questions and correctly abstained on all 12 unanswerable cases. **66/68** answers passed, and **106/106** checked PDF spans reopened. VN80 covers Dev50 and Validation30. Test30 remains sealed.

<details>
<summary>RAG quality across 230 PostgreSQL predictions</summary>

FiSco's [custom evaluator](docs/BENCHMARKS.md#rag-evaluation) measured faithfulness and answer relevancy on released answers, and context precision and recall on all questions.

| Suite | Released / total | Faithfulness | Answer relevancy | Context precision | Context recall |
|---|---:|---:|---:|---:|---:|
| FinanceBench | 142/150 | 0.8875 | 0.6979 | 0.8903 | 0.8953 |
| VN80 | 68/80 | 0.7111 | 0.2015 | 0.9917 | 0.9469 |

The model judge returned 17 invalid faithfulness verdicts. The separate RAGAS library pilot covered only a small sample.

</details>

[Full scorecards](docs/BENCHMARKS.md) · [Retrieval and reranking](docs/BENCHMARKS.md#retrieval-and-reranking) · [Latency and load tests](docs/BENCHMARKS.md#latency-and-load-tests)

## Limitations

The frozen demo covers two companies. Live results depend on available filings, and Vietnamese coverage varies by issuer and period. Scans and complex tables can obscure units, column boundaries or note references. Accounting definitions and reporting scopes can also differ across companies. FiSco may return a partial answer or abstain. A citation lets you inspect the source. Internal verification can still miss an incorrect interpretation.

<details>
<summary>How to interpret the earlier pilot results</summary>

The [M38 pilot handoff](docs/scorecards/m38_pilot_candidate_handoff.md) separates measured runs from projected scores. The six-issuer onboarding exercise was a synthetic fixture rehearsal. Independent analyst timing remained unmeasured. The FinRank scores of 0/43 and 11/43 came from two scorers on the same predictions. The separate M37 ablation recorded `promotion_gate_passed: false`.

</details>

## Quick start

**Docker workspace.** [Prepare the SEC bundle, model cache and database password](docs/OPERATOR_RUNBOOK.md#run-the-docker-workspace), then run the following from the repository root.

```sh
docker compose up -d --build --wait
docker compose ps
```

Open [FiSco](http://127.0.0.1:8765). Try *Find Cisco filings* and then *What about total assets in FY2026?* Groq is optional for this workspace. Keep it on loopback.

**Authenticated pilot.** [Configure PostgreSQL, OIDC and SEC access](docs/OPERATOR_RUNBOOK.md#run-the-docker-pilot), then run these commands from the repository root.

```sh
docker compose -f deploy/docker-compose.yml up -d --build --wait
curl -fsS http://127.0.0.1:8765/health/ready
```

[Grant a role](docs/OPERATOR_RUNBOOK.md#run-the-docker-pilot) before signing in. Research requests return a job ID.

**Single-user demo.** Follow the [Windows setup](docs/OPERATOR_RUNBOOK.md#getting-started) for Python 3.12, uv and credentials. Run `.\demo.ps1` with PostgreSQL or `.\demo.ps1 -LocalOnly` for file-backed storage and retrieval. Both launcher modes require a Groq key. [Explore a recorded run without setup](docs/DEMO_COMPARISON_REPLAY.md).

<details>
<summary>Streaming API example for the single-user workspace</summary>

Use either the Docker workspace or the Windows demo on port 8765. The authenticated pilot has a separate job API. Run the following command in a POSIX shell.

```sh
curl -N http://127.0.0.1:8765/api/research -H 'Content-Type: application/json' -d @- <<'JSON'
{"question":"What were The Procter & Gamble Company's total assets in FY2026?","language":"en","source_mode":"frozen"}
JSON
```

The demo streams newline-delimited JSON. These abbreviated events use the current format and the [recorded P&G result](docs/demo_comparison_replay.json). Only the cited source is shown.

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
