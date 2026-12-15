<div align="center">

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/assets/fisco-logo-dark.svg">
  <source media="(prefers-color-scheme: light)" srcset="docs/assets/fisco-logo-light.svg">
  <img alt="FiSco — Financial Scope" src="docs/assets/fisco-logo-dark.svg" width="340">
</picture>

<br/>

![FinanceBench Grounded V2](https://img.shields.io/badge/FinanceBench_V2-92.7%25_(139%2F150)-06B6D4?style=flat-square)
![Vietnam VN80](https://img.shields.io/badge/VN80_Rubric-97.5%25_(78%2F80)-10B981?style=flat-square)
![PDF Reopening](https://img.shields.io/badge/PDF_Span_Reopening-100%25-34D399?style=flat-square)
![Local Resolution](https://img.shields.io/badge/Local_Deterministic-87.3%25_(0_LLM)-0EA5E9?style=flat-square)
![License: MIT](https://img.shields.io/badge/License-MIT-475569?style=flat-square)

![Python 3.12](https://img.shields.io/badge/Python-3.12-3776AB?style=flat-square&logo=python&logoColor=white)
![Agentic RAG](https://img.shields.io/badge/Agentic_RAG-Hybrid_%2B_Decimal-0284C7?style=flat-square)
![LangGraph](https://img.shields.io/badge/LangGraph-Orchestration-1C3C3C?style=flat-square&logo=langchain&logoColor=white)
![Qdrant](https://img.shields.io/badge/Qdrant-Vector_Search-DC244C?style=flat-square)
![SQLite FTS5](https://img.shields.io/badge/SQLite_FTS5-BM25_Pushdown-003B57?style=flat-square&logo=sqlite&logoColor=white)
![PostgreSQL 17](https://img.shields.io/badge/PostgreSQL-17_Pilot-4169E1?style=flat-square&logo=postgresql&logoColor=white)
![PyTorch](https://img.shields.io/badge/PyTorch-CPU_Inference-EE4C2C?style=flat-square&logo=pytorch&logoColor=white)
![HuggingFace](https://img.shields.io/badge/HuggingFace-Nomic_%2B_MiniLM-FFD21E?style=flat-square&logo=huggingface&logoColor=black)
![Pydantic v2](https://img.shields.io/badge/Pydantic-v2_Contracts-E92063?style=flat-square&logo=pydantic&logoColor=white)
![MCP](https://img.shields.io/badge/MCP-stdio_Server-6366F1?style=flat-square)
![Groq](https://img.shields.io/badge/Groq-GPT--OSS_120B-F55036?style=flat-square)
![Docker](https://img.shields.io/badge/Docker-Compose_Pilot-2496ED?style=flat-square&logo=docker&logoColor=white)

<br/>

**An agentic RAG platform for financial research across U.S. SEC filings and Vietnamese financial reports.**

Deterministic `Decimal` math · Physical PDF citation verification · Point-in-time cutoff enforcement · Conditional hybrid retrieval &amp; bounded LLM fallback.

<p>
  <a href="#why-fisco">Why FiSco</a> ·
  <a href="#benchmark-snapshot-c97344e">Benchmarks</a> ·
  <a href="#real-examples-c97344e">Examples</a> ·
  <a href="#architecture">Architecture</a> ·
  <a href="#interfaces--integrations">Interfaces</a> ·
  <a href="#tech-stack">Tech Stack</a> ·
  <a href="#quickstart-windows-powershell">Quickstart</a>
</p>

</div>

---

For each question, FiSco routes between direct financial-table lookup and filing research, runs a bounded follow-up search when required operands or disclosures are missing, computes ratios and period comparisons with Python `Decimal`, and verifies every citation against physical PDF pages—or abstains with the exact missing gap. Cross-encoder reranking and hosted LLM calls (`openai/gpt-oss-120b` via Groq) are conditional, not run on every query.

## Why FiSco?

| Capability | Typical Financial PDF Chat (Naive RAG) | FiSco (Agentic Financial RAG) |
|---|---|---|
| **Financial Arithmetic** | LLM mental math with rounding drift and ungrounded formulas | **Deterministic Python `Decimal` engine** with typed operand binding & calculation-DAG lineage (`24/24 = 100%` VN calc accuracy) |
| **Citation Grounding** | Unchecked page guesses or chunk-level summaries | **Request-scoped `EvidenceLedger`** with physical PDF page/span reopening (`488/488` SEC + `106/106` VN = **100%**) |
| **Missing Data & Cutoffs** | Hallucinates missing operands or leaks future filings | **Fail-closed release policy (`ABSTAIN`)** with `knowledge_as_of` point-in-time enforcement (`12/12 = 100%` VN trap abstention) |
| **Retrieval Strategy** | Single-pass top-k vector similarity | **LangGraph dual-path routing**: direct `FinancialCellIndex` / XBRL / VAS lookup vs. scoped Qdrant + FTS5 + PageIndex-Lite + bounded follow-up |
| **Multi-Market Filings** | English text chunks that scramble multi-column tables | **Layout-aware PDF table reconstruction**, SEC Inline XBRL (`Arelle`), and **VN VAS scanned-PDF OCR (`PaddleOCR`)** (`TT200 / TT49 / TT210`) |
| **Latency & Unit Cost** | Calls an LLM on every query (`3–10s`, `$0.05–$0.20/q`) | **87.3% local deterministic resolution** (`p50 = 29.2 ms` SEC local, `2.3 ms` VN80; **`$0.0007/q`** SEC, **`$0.00/q`** VN80) |
| **Analyst & Agent UX** | Chat box only | **Local Research UI + Research Lab**, **Official `stdio` MCP Server**, **Live-Formula Excel (`.xlsx`) exports**, and **PostgreSQL 17 + OIDC/RBAC Docker pilot** |

---

## Benchmark Snapshot (`c97344e`)

<div align="center">
  <img alt="FiSco Evaluation Scorecard on commit c97344e" src="docs/assets/fisco-benchmarks-c97344e.svg" width="100%">
</div>

<br/>

<div align="center">
  <img alt="FiSco FinanceBench Dev+Val 105 Grounded V2 Progression from 56.2% to 96.2%" src="docs/assets/fisco-progression.svg" width="100%">
</div>

| Suite | Primary Pass Rate | Numeric Accuracy | PDF Span Reopening | Latency (`p50` / `p95`) | Groq Usage & Cost |
|---|---:|---:|---:|---:|---:|
| **FinanceBench SEC (150)**<br>*Post-tuning full run* | **139 / 150 (92.7%)**<br>*Grounded V2* (`M6: 54/150`) | **92 / 98 (93.9%)** | **488 / 488 (100%)** | Local: `29.2 / 320.9 ms`<br>All: `34.9 / 5,988.8 ms` | `19/150` cases (`$0.100` total, `$0.0007/q`) |
| **Vietnam VN80 (80)**<br>*Dev50 + Val30 (`Test30` sealed)* | **78 / 80 (97.5%)**<br>*VN80 Rubric* | **64 / 66 (97.0%)**<br>*Calc: `24/24 (100%)`* | **106 / 106 (100%)** | All local: `2.3 / 519.3 ms` | **0 / 80 cases** (`$0.00`) |

- **Key distinctions:** Original first-exposure Holdout45 (`13/45`) is preserved separately from post-tuning Holdout45 (`38/45`). External `PASS` is kept separate from internal `VERIFIED` (`148/150` SEC, `60/80` VN). VN claim faithfulness (`66/68 = 97.1%`) is rule-based, not RAGAS; trap abstention is `12/12 (100%)`. RAGAS was not run on `c97344e` (`UNMEASURED`). Full breakdowns and limitations live in [`docs/BENCHMARKS.md`](docs/BENCHMARKS.md).

---

## Real Examples (`c97344e`)

### 1. U.S. SEC Filing — Multi-Operand Ratio Calculation
Recorded from the frozen FinanceBench run (`financebench_id_04103`, **0 LLM calls**, **231.6 ms**):

> **Question:** *"What is the FY2019 cash conversion cycle (CCC) for General Mills? CCC is defined as: DIO + DSO - DPO... Round your answer to two decimal places."*
>
> **Answer (`VERIFIED`):** `General Mills's FY2019 cash conversion cycle (CCC = DIO + DSO - DPO) is -3.70 days.`
> - **Components:** `DIO = 52.60 days`, `DSO = 36.40 days`, `DPO = 92.70 days` (`52.597471 + 36.401095 - 92.699175 = -3.70 days`)
> - **Inputs (USD millions):** Net sales `$16,865.2` `[Source 1]`, Cost of sales `$11,108.4` `[Source 2]`, Inventories `$1,642.2` / `$1,559.3` `[Source 3, 4]`, Receivables `$1,684.2` / `$1,679.7` `[Source 5, 6]`, Accounts payable `$2,746.2` / `$2,854.1` `[Source 7, 8]`
> - **Filing Citation:** [`GENERALMILLS_2019_10K` (public 10-K PDF)](https://d18rn0p25nwr6d.cloudfront.net/CIK-0000040704/0fd13703-8eed-4b60-b46c-b2b3199887dc.pdf) — Income Statement (p. 53) and Balance Sheet (p. 55).

### 2. Vietnam VAS Filings — Cross-Bank Peer Comparison
Recorded from the frozen VN80 run (`PEER_VCB_TCB_PBT`, **0 LLM calls**, **3.5 ms**):

> **Question:** *"So sánh lợi nhuận trước thuế năm 2024 giữa VCB và TCB"* (Compare FY2024 profit before tax between Vietcombank and Techcombank)
>
> **Answer (`VERIFIED`):**
> - **Vietcombank (VCB):** `42.236.135 triệu đồng` (`FY2024`) `[Source 1]` (`VCB_FY2024_ANNUAL`, p. 67, B03_XI)
> - **Techcombank (TCB):** `27.538.368 triệu đồng` (`FY2024`) `[Source 2]` (`TCB_FY2024_HOSE_AUDITED`, p. 13, B03_XI)
> - **Spread (`VCB − TCB`):** `14.697.767 triệu đồng`

### 3. Fail-Closed Abstention — Missing Operand Caught Before Release
Recorded in the repo-contained PG & Cisco FY2026 replay ([`docs/DEMO_COMPARISON_REPLAY.md`](docs/DEMO_COMPARISON_REPLAY.md)):

> **Question:** *"What was The Procter & Gamble Company's FY2026 unadjusted EBITDA % margin using operating income and D&A from the cash flow statement?"*
>
> **Outcome (`ABSTAIN`):** `operating_income` (`FOUND`) and `revenue` (`FOUND`), but `depreciation_and_amortization` (`MISSING`). Instead of silently substituting operating income alone, the release policy withholds the answer and reports the exact missing operand.

---

## Architecture

<div align="center">
  <img alt="FiSco Agentic RAG Architecture" src="docs/assets/fisco-architecture.svg" width="100%">
</div>

---

## Engineering Highlights

### Agentic Orchestration & Retrieval
- **Finite Complexity Routing (`LangGraph`):** Compiles each question into a typed `FinancialQuestionPlan` and `FinancialTaskContract`, routing across `FAST`, `RESEARCH`, and `UNSUPPORTED` paths with explicit attempt, token, and wall-time budgets.
- **Scoped Hybrid Search:** Combines pinned `nomic-embed-text-v1.5` dense vectors (Qdrant) with SQLite FTS5 BM25 (`rowid` pushdown) and conditional bounded MiniLM cross-encoder reranking (`sentence-transformers`), plus PageIndex-Lite structural TOC navigation.
- **Point-in-Time Scope Enforcement:** Every retrieval and lookup honors `FilingScope` authorization and `knowledge_as_of` publication cutoffs to prevent look-ahead leakage.

### Document Intelligence & Financial Computation
- **Layout-Aware PDF & XBRL Extraction:** Reconstructs multi-column financial tables from PDFs (`pypdf`, `pypdfium2`), parses SEC Inline XBRL / Company Facts (`arelle-release`), and supports live EDGAR `10-K` / `10-Q` / `8-K` discovery.
- **Vietnamese VAS Scanned-PDF Pipeline:** Handles corporate (TT200), bank (TT49), and securities (TT210/TT334) reports with optional `PaddleOCR` table extraction, dynamic Big-4 column clustering, `Mã số` code mapping, and balance-sheet identity checks (`270 = 440`).
- **Deterministic `Decimal` Engine:** Computes ratios (CCC, DPO/DSO/DIO, working capital, retention/payout ratio, FCF conversion, effective tax rate), peer comparisons, version diffs, and gross-margin bridges with full calculation-DAG lineage.

### Verification & Evaluation Rigor
- **Claim & Span Verification:** Request-scoped `EvidenceLedger` binds every numeric claim and formula operand to physical PDF pages/spans and checks sign, period, unit, and consolidation scope before release.
- **Reproducible Evaluation Harness:** Freezes and SHA-256 hashes predictions before scoring, tracks microdollar-exact Groq spend in SQLite (`SharedProviderBudget`), and enforces offline regression tests (`192` test files across `pytest`, `ruff`, and `mypy`).

---

## Interfaces & Integrations

| Interface | What It Provides | Where to Inspect |
|---|---|---|
| **Local Research UI & Research Lab** | Interactive loopback web workspace (`127.0.0.1:8765`) with NDJSON streaming, PDF citation inspection, live SEC discovery, and side-by-side retrieval comparison | [`src/research_ui/`](src/research_ui/) · [`docs/LOCAL_RESEARCH.md`](docs/LOCAL_RESEARCH.md) |
| **Official `stdio` MCP Server** | Exposes `sec_find_filings`, `sec_search_evidence`, and `sec_read_evidence` tools to external AI agents (Claude Desktop, Cursor, custom MCP clients) | [`src/mcp/`](src/mcp/) · [`docs/MCP_SERVER.md`](docs/MCP_SERVER.md) |
| **Live-Formula Excel Workbooks** | Exports auditable `.xlsx` credit-review memos and OCF grids with live Excel formulas (`openpyxl`) linked to verified filing cells | [PepsiCo OCF Grid](docs/examples/pepsico_q2_fy2024_ocf_grid.xlsx) · [US Memo](docs/examples/us_sec_credit_review_memo.xlsx) · [VN Memo](docs/examples/vn_msn_credit_review_memo.xlsx) |
| **Self-Hosted Enterprise Pilot** | Multi-user Starlette + Uvicorn API with PostgreSQL 17 (`psycopg`), OIDC/RBAC (`authlib`), and Docker Compose deployment scaffold | [`src/enterprise/`](src/enterprise/) · [`deploy/docker-compose.yml`](deploy/docker-compose.yml) |

---

## Tech Stack

| Layer | Technologies |
|---|---|
| **Core & Orchestration** | ![Python 3.12](https://img.shields.io/badge/Python-3.12-3776AB?style=flat-square&logo=python&logoColor=white) ![LangGraph](https://img.shields.io/badge/LangGraph-1.2-1C3C3C?style=flat-square&logo=langchain&logoColor=white) ![Pydantic v2](https://img.shields.io/badge/Pydantic-v2-E92063?style=flat-square&logo=pydantic&logoColor=white) ![uv](https://img.shields.io/badge/uv-Package_Manager-DE5FE9?style=flat-square&logo=uv&logoColor=white) ![Decimal](https://img.shields.io/badge/Decimal-Exact_Math-0EA5E9?style=flat-square) |
| **Retrieval & Embeddings** | ![Qdrant](https://img.shields.io/badge/Qdrant-Vector_DB-DC244C?style=flat-square) ![SQLite FTS5](https://img.shields.io/badge/SQLite_FTS5-BM25-003B57?style=flat-square&logo=sqlite&logoColor=white) ![PyTorch](https://img.shields.io/badge/PyTorch-CPU-EE4C2C?style=flat-square&logo=pytorch&logoColor=white) ![Transformers](https://img.shields.io/badge/HuggingFace-Transformers-FFD21E?style=flat-square&logo=huggingface&logoColor=black) ![Nomic](https://img.shields.io/badge/Nomic_Embed-v1.5_(768d)-06B6D4?style=flat-square) ![MiniLM](https://img.shields.io/badge/MiniLM-Cross--Encoder-0284C7?style=flat-square) |
| **LLM & Agent Protocols** | ![Groq](https://img.shields.io/badge/Groq-GPT--OSS_120B-F55036?style=flat-square) ![MCP](https://img.shields.io/badge/MCP-Official_SDK_(stdio)-6366F1?style=flat-square) ![tiktoken](https://img.shields.io/badge/tiktoken-Token_Budgets-475569?style=flat-square) |
| **Financial Document Parsing** | ![SEC EDGAR](https://img.shields.io/badge/SEC_EDGAR-10--K%2F10--Q%2F8--K-1E3A8A?style=flat-square) ![Arelle iXBRL](https://img.shields.io/badge/Arelle-Inline_XBRL-0F766E?style=flat-square) ![PyPDF](https://img.shields.io/badge/PyPDF_%2B_PyPDFium2-Layout_Tables-DC2626?style=flat-square) ![PaddleOCR](https://img.shields.io/badge/PaddleOCR-VN_Scanned_PDFs-2563EB?style=flat-square) ![openpyxl](https://img.shields.io/badge/openpyxl-Live_Excel-15803D?style=flat-square) |
| **API, Pilot Infra & Auth** | ![Starlette](https://img.shields.io/badge/Starlette_%2B_Uvicorn-ASGI_API-0F172A?style=flat-square) ![PostgreSQL 17](https://img.shields.io/badge/PostgreSQL-17_Pilot-4169E1?style=flat-square&logo=postgresql&logoColor=white) ![Authlib](https://img.shields.io/badge/Authlib-OIDC_%2F_RBAC-7C3AED?style=flat-square) ![Docker Compose](https://img.shields.io/badge/Docker-Compose-2496ED?style=flat-square&logo=docker&logoColor=white) |
| **Verification & Quality** | ![pytest](https://img.shields.io/badge/pytest-192_Test_Suites-0A9EDC?style=flat-square&logo=pytest&logoColor=white) ![Ruff](https://img.shields.io/badge/Ruff-Linter-D7FF64?style=flat-square&logo=ruff&logoColor=black) ![Mypy](https://img.shields.io/badge/Mypy-Static_Typing-2A6DB2?style=flat-square) ![SHA-256](https://img.shields.io/badge/SHA--256-Frozen_Graders-10B981?style=flat-square) |

---

## Repository Structure

```text
fisco/
├── src/
│   ├── agent/          # LangGraph SpecialistResearchGraph, ComplexityRouter, specialist workers
│   ├── decision/       # FinancialQuestionPlan, FinancialTaskContract, formula compiler, statement columns
│   ├── ingestion/      # SEC EDGAR/iXBRL, layout-aware PDF tables, VN HOSE & OCR extractors
│   ├── retrieval/      # Qdrant dense search, SQLite FTS5, MiniLM reranker, FinancialCellIndex
│   ├── runtime/        # Decimal FinancialOperationEngine, note readers, Groq refiner, VN VAS provider, Excel export
│   ├── ledger/         # Request-scoped typed EvidenceLedger & calculation provenance
│   ├── verification/   # AtomicClaimVerifier, ClaimLevelVerifier, response release policy
│   ├── generation/     # DeterministicWriter & budgeted OptionalProviderWriter
│   ├── research/       # CorpusMap, FilingScope authorization & point-in-time cutoffs
│   ├── mcp/            # Local stdio MCP server for external agents
│   ├── research_ui/    # Local loopback web UI & Research Lab comparator
│   ├── enterprise/     # Self-hosted multi-user pilot API (Starlette, PostgreSQL 17, OIDC/RBAC)
│   └── evaluation/     # Frozen Grounded V2, M6, VN adjudicator, citation lineage, SQLite budget tracker
├── scripts/            # Offline checks, fresh eval runners, local server & ingestion CLIs
├── deploy/             # Dockerfile, docker-compose.yml, PostgreSQL 17 pilot schema
├── docs/               # Benchmarks, operator runbook, architecture, MCP guide, examples, milestone history
└── tests/              # 192 offline unit, integration, and regression test modules
```

---

## Quickstart (Windows PowerShell)

Prerequisites: Python 3.12, [`uv`](https://docs.astral.sh/uv/), and `.env` configured from `.env.example` (`GROQ_API_KEY` for optional narrative refinement and VI/EN translation; `SEC_USER_AGENT` for live SEC EDGAR downloads).

```powershell
uv sync --locked --python 3.12
.venv\Scripts\Activate.ps1
Copy-Item .env.example .env

# Run offline verification ($0.00, no network)
python -m scripts.run_offline_checks

# Launch the local UI (127.0.0.1:8765)
.\demo.ps1               # Standard PG & Cisco FY2026 workspace
.\demo.ps1 -ResearchLab  # Side-by-side retrieval comparison
.\demo.ps1 -LiveSEC      # Live SEC EDGAR discovery + point-in-time cutoffs
```

See the [Windows Operator Runbook](docs/OPERATOR_RUNBOOK.md) for setup details, bundle lifecycle, and troubleshooting.

---

## Documentation

- **Benchmarks & Limitations (`c97344e`):** [`docs/BENCHMARKS.md`](docs/BENCHMARKS.md)
- **Windows Operator Runbook:** [`docs/OPERATOR_RUNBOOK.md`](docs/OPERATOR_RUNBOOK.md)
- **System Architecture:** [`docs/ARCHITECTURE.md`](docs/ARCHITECTURE.md)
- **Local MCP Server (`stdio`):** [`docs/MCP_SERVER.md`](docs/MCP_SERVER.md)
- **Zero-Setup Retrieval Replay:** [`docs/DEMO_COMPARISON_REPLAY.md`](docs/DEMO_COMPARISON_REPLAY.md)
- **Milestone History & Legacy CLI:** [`docs/MILESTONE_HISTORY.md`](docs/MILESTONE_HISTORY.md)

## License

MIT. See [LICENSE](LICENSE).
