<div align="center">

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/assets/fisco-logo-dark.svg">
  <source media="(prefers-color-scheme: light)" srcset="docs/assets/fisco-logo-light.svg">
  <img alt="FiSco — Financial Scope" src="docs/assets/fisco-logo-dark.svg" width="320">
</picture>

<br/>

![FinanceBench V2](https://img.shields.io/badge/FinanceBench_V2-92.7%25_(139%2F150)-06B6D4?style=flat-square)
![VN80 Rubric](https://img.shields.io/badge/VN80_Rubric-97.5%25_(78%2F80)-10B981?style=flat-square)
![PDF Span Reopening](https://img.shields.io/badge/PDF_Span_Reopening-100%25-34D399?style=flat-square)
[![GitHub Actions CI](https://img.shields.io/badge/CI-GitHub_Actions-2088FF?style=flat-square&logo=githubactions&logoColor=white)](.github/workflows/backend.yml)
![License: MIT](https://img.shields.io/badge/License-MIT-475569?style=flat-square)

<br/>

**An agentic RAG platform for evidence-grounded financial research across U.S. SEC filings and Vietnamese financial reports.**

Deterministic `Decimal` math · Physical PDF citation verification · Point-in-time cutoff enforcement · Conditional hybrid retrieval &amp; bounded LLM fallback.

<p>
  <a href="#why-fisco">Why FiSco</a> ·
  <a href="#benchmarks--efficiency-c97344e">Benchmarks</a> ·
  <a href="#real-examples-c97344e">Examples</a> ·
  <a href="#architecture">Architecture</a> ·
  <a href="#technical-stack">Technical Stack</a> ·
  <a href="#quickstart-windows-powershell">Quickstart</a>
</p>

</div>

---

For each question, FiSco compiles a typed financial plan, routes between direct financial-table lookup and scoped hybrid filing research, runs a bounded follow-up search when required operands or disclosures are missing, computes ratios and period bridges with Python `Decimal`, and verifies every citation against physical PDF pages—or abstains with the exact missing gap. Cross-encoder reranking and hosted LLM calls (`openai/gpt-oss-120b` via Groq) are conditional, not run on every query.

## Why FiSco?

| Capability | Typical Financial PDF Chat | FiSco (Agentic Financial RAG) |
|---|---|---|
| **Financial Math** | LLM mental arithmetic & rounding drift | **Deterministic Python `Decimal` engine** with typed operand binding & calculation DAG (`24/24 = 100%` VN calc accuracy) |
| **Citation Grounding** | Unverified page guesses or chunk summaries | **Request-scoped `EvidenceLedger`** with physical PDF page/span reopening (`594/594 = 100%` across SEC + VN) |
| **Missing Data & Cutoffs** | Hallucinates missing values or leaks future filings | **Fail-closed release gate (`ABSTAIN`)** with `knowledge_as_of` cutoff enforcement (`12/12 = 100%` VN trap abstention) |
| **Multi-Market Parsing** | English text chunks break multi-column tables | **Layout-aware PDF tables**, SEC Inline XBRL (`Arelle`), and **VN VAS scanned OCR (`PaddleOCR`)** (`TT200 / TT49 / TT210`) |
| **Latency & Cost** | Calls an LLM on every step (`3–10s`, `$0.05+/q`) | **87.3% SEC / 100% VN local resolution** (`p50 = 29.2 ms` SEC local, `2.3 ms` VN80; **`$0.0007/q`** SEC, **`$0.00/q`** VN80) |
| **Integrations** | Single chat box | **Local Research UI & Lab**, **Official `stdio` MCP Server**, **Live-Formula Excel (`.xlsx`)**, and **PostgreSQL 17 Pilot** |

---

## Benchmarks & Efficiency (`c97344e`)

<div align="center">
  <img alt="FiSco Accuracy, Grounding Fidelity, and Dev+Val 105 Progression on pinned commit c97344e" src="docs/assets/fisco-eval-overview.png" width="100%">
</div>

<br/>

<div align="center">
  <img alt="FiSco Execution Path, Cost Efficiency, and Latency Profile on pinned commit c97344e" src="docs/assets/fisco-latency-cost.png" width="100%">
</div>

| Suite | Primary Pass Rate | Numeric Accuracy | PDF Reopening | Latency (`p50` / `p95`) | Groq Usage & Cost |
|---|---:|---:|---:|---:|---:|
| **FinanceBench SEC (150)**<br>*Post-tuning full run* | **139 / 150 (92.7%)**<br>*Grounded V2* (`M6: 54/150`) | **92 / 98 (93.9%)** | **488 / 488 (100%)** | Local: `29.2 / 320.9 ms`<br>All: `34.9 / 5,988.8 ms` | `19/150` cases (`$0.100` total, `$0.0007/q`) |
| **Vietnam VN80 (80)**<br>*Dev50 + Val30 (`Test30` sealed)* | **78 / 80 (97.5%)**<br>*VN80 Rubric* | **64 / 66 (97.0%)**<br>*Calc: `24/24 (100%)`* | **106 / 106 (100%)** | All local: `2.3 / 519.3 ms` | **0 / 80 cases** (`$0.00`) |

> **Measurement Notes:** All figures above are frozen on pinned commit `c97344e` (subsequent backend/storage commits are not rescored here). Original first-exposure Holdout45 (`13/45`) is preserved separately from post-tuning (`38/45`). External `PASS` is reported separately from internal `VERIFIED` (`148/150` SEC, `60/80` VN). VN claim faithfulness (`66/68 = 97.1%`) is rule-based, not RAGAS; RAGAS was not run on `c97344e` (`UNMEASURED`). Full details and limitations live in [`docs/BENCHMARKS.md`](docs/BENCHMARKS.md).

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
> **Outcome (`ABSTAIN`):** `operating_income` (`FOUND`) and `revenue` (`FOUND`), but `depreciation_and_amortization` (`MISSING`). Instead of silently substituting operating income alone, the release gate withholds the answer and reports the exact missing operand.

---

## Architecture

<div align="center">
  <img alt="FiSco Agentic RAG System Architecture (generated with D2)" src="docs/assets/fisco-architecture.svg" width="760">
</div>

<p align="center"><sub>Architecture diagram compiled with <a href="https://github.com/terrastruct/d2">D2</a> from <a href="docs/assets/fisco-architecture.d2"><code>docs/assets/fisco-architecture.d2</code></a>.</sub></p>

---

## Technical Stack

- **Core:** Python 3.12, `uv`, NumPy, Pydantic v2, exact `Decimal` arithmetic
- **Generative AI & Orchestration:** Agentic RAG, LangGraph, LLMs, MCP (`stdio` server), Groq (`openai/gpt-oss-120b`), Prompt & Context Engineering
- **NLP & Information Retrieval:** PyTorch (CPU), Hugging Face Transformers, Sentence Transformers (`nomic-embed-text-v1.5`, MiniLM Cross-Encoder), Qdrant, SQLite FTS5 / BM25, Hybrid Retrieval, Cross-Encoder Reranking, PageIndex-Lite Query Routing
- **Document Intelligence:** Layout-Aware PDF Table Parsing (`pypdf`, `pypdfium2`), PaddleOCR (Vietnamese VAS `TT200 / TT49 / TT210`), SEC Inline XBRL (`Arelle`), Structure-Aware Chunking, Live-Formula Excel (`openpyxl`)
- **Backend & Database:** REST / NDJSON HTTP API, Starlette + Uvicorn (ASGI), PostgreSQL 17 (opt-in filing/chunk metadata backend & self-hosted pilot), SQL, Authlib (OIDC / RBAC)
- **AI Reliability & Optimization:** Hallucination Mitigation, Deterministic Financial Reasoning, Physical PDF Citation Verification, FinanceBench & VN80 Benchmarking, Request-Scoped Caching, Conditional Model Routing, Cost & Latency Optimization
- **DevOps & Testing:** Git, Docker Compose, GitHub Actions CI ([`backend.yml`](.github/workflows/backend.yml): secret scan, lint, types, offline tests, MCP, iXBRL, LibreOffice XLSX recalc, PostgreSQL 17 integration; CD planned), `pytest` (194 test suites), Ruff, Mypy

---

## Interfaces & Integrations

| Interface | What It Provides | Where to Inspect |
|---|---|---|
| **Local Research UI & Lab** | Loopback workspace (`127.0.0.1:8765`) with NDJSON streaming, PDF citation drawer, live SEC discovery, and side-by-side retrieval comparison | [`src/research_ui/`](src/research_ui/) · [`docs/LOCAL_RESEARCH.md`](docs/LOCAL_RESEARCH.md) |
| **Official `stdio` MCP Server** | Exposes `sec_find_filings`, `sec_search_evidence`, and `sec_read_evidence` tools to external agents (Claude Desktop, Cursor, MCP clients) | [`src/mcp/`](src/mcp/) · [`docs/MCP_SERVER.md`](docs/MCP_SERVER.md) |
| **Live-Formula Excel Exports** | Generates auditable `.xlsx` credit-review memos and OCF grids with live Excel formulas (`openpyxl`) linked to verified filing cells | [PepsiCo OCF Grid](docs/examples/pepsico_q2_fy2024_ocf_grid.xlsx) · [US Memo](docs/examples/us_sec_credit_review_memo.xlsx) · [VN Memo](docs/examples/vn_msn_credit_review_memo.xlsx) |
| **Self-Hosted Enterprise Pilot** | Multi-user Starlette + Uvicorn API with PostgreSQL 17 (`psycopg`), OIDC/RBAC (`authlib`), opt-in metadata backfill, and Docker Compose | [`src/enterprise/`](src/enterprise/) · [`src/storage/`](src/storage/) · [`deploy/docker-compose.yml`](deploy/docker-compose.yml) |

---

## Repository Structure

```text
fisco/
├── src/
│   ├── agent/          # LangGraph SpecialistResearchGraph, ComplexityRouter, specialist workers
│   ├── decision/       # FinancialQuestionPlan, FinancialTaskContract, formula compiler, statement columns
│   ├── ingestion/      # SEC EDGAR/iXBRL, layout-aware PDF tables, VN HOSE & PaddleOCR extractors
│   ├── retrieval/      # Qdrant dense search, SQLite FTS5, MiniLM reranker, FinancialCellIndex
│   ├── runtime/        # Decimal FinancialOperationEngine, note readers, Groq refiner, VN VAS provider, Excel export
│   ├── storage/        # Opt-in PostgreSQL 17 filing/chunk metadata store, idempotent backfill & parity verifier
│   ├── ledger/         # Request-scoped typed EvidenceLedger & calculation provenance
│   ├── verification/   # AtomicClaimVerifier, ClaimLevelVerifier, financial risk assessor, release policy
│   ├── generation/     # DeterministicWriter & budgeted OptionalProviderWriter
│   ├── research/       # CorpusMap, FilingScope authorization & point-in-time cutoffs
│   ├── mcp/            # Local stdio MCP server for external agents
│   ├── research_ui/    # Local loopback web UI & Research Lab comparator
│   ├── enterprise/     # Self-hosted multi-user pilot API (Starlette, PostgreSQL 17, OIDC/RBAC)
│   └── evaluation/     # Frozen Grounded V2, M6, VN adjudicator, citation lineage, SQLite budget tracker
├── scripts/            # Offline checks, PostgreSQL backfill CLI, fresh eval runners, local server
├── deploy/             # Dockerfile, docker-compose.yml, PostgreSQL 17 migrations (001–006)
├── docs/               # Benchmarks, D2 architecture source, charts, operator runbook, MCP guide, examples
└── tests/              # 194 offline unit, integration, and regression test modules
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

See the [Windows Operator Runbook](docs/OPERATOR_RUNBOOK.md) for setup details, PostgreSQL metadata backfill, and troubleshooting.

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
