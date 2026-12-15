# FiSco

FiSco is an agentic RAG platform for financial research across U.S. SEC filings and Vietnamese financial reports.

For each question, FiSco routes between direct financial-table lookup and filing research, runs a bounded follow-up search when required operands or disclosures are missing, computes ratios and period comparisons with `Decimal`, and verifies every citation against physical PDF pages—or abstains with the exact missing gap. Reranking and hosted LLM calls (`openai/gpt-oss-120b` via Groq) are conditional, not run on every query.

- **Dual-path routing & targeted recovery:** Direct structured lookups (`FinancialCellIndex`, SEC XBRL, VN VAS tables) handle standard metrics locally; open-QA questions use scoped hybrid retrieval with bounded follow-up search when evidence is incomplete.
- **Deterministic math & strict verification:** Financial formulas execute in Python `Decimal` with claim-level citation checks (`VERIFIED`, `PARTIAL`, or `ABSTAIN` on missing operands or point-in-time cutoff traps).
- **Measured on pinned commit `c97344e`:** **92.7% Grounded V2 pass rate** (`139/150`) on FinanceBench after tuning; **97.5% rubric pass rate** (`78/80`) on the internal VN80 suite with **zero Groq calls** on that run — see [full benchmarks and limitations](docs/BENCHMARKS.md).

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

For a repo-contained side-by-side retrieval and verifier replay (no API key or local data required), see [`docs/DEMO_COMPARISON_REPLAY.md`](docs/DEMO_COMPARISON_REPLAY.md).

---

## What FiSco Can Do

| Capability | What It Covers | Reference |
|---|---|---|
| **U.S. SEC Financial Research** | 10-K, 10-Q, and 8-K parsing (statement tables, footnotes, legal proceedings, segment/customer disclosures), `Decimal` ratio/growth/variance engine, and physical PDF span verification. | [`docs/BENCHMARKS.md`](docs/BENCHMARKS.md) |
| **Vietnamese VAS Filings (EN/VI)** | Corporate (TT200), bank (TT49), and securities (TT210/TT334) reports, scanned OCR table extraction, peer comparisons, version diffs, and strict point-in-time cutoff enforcement. | [`docs/BENCHMARKS.md`](docs/BENCHMARKS.md) |
| **Live SEC EDGAR & MCP Server** | On-demand EDGAR filing discovery with `knowledge_as_of` cutoffs and a local `stdio` MCP server (`sec_find_filings`, `sec_search_evidence`, `sec_read_evidence`) for external coding/research agents. | [`docs/MCP_SERVER.md`](docs/MCP_SERVER.md) |
| **Auditable Workbooks & Bridges** | Multi-quarter peer grids, gross-margin driver bridges, and live-formula Excel memos with pinned filing provenance. | [PepsiCo OCF Grid](docs/examples/pepsico_q2_fy2024_ocf_grid.xlsx) · [US Memo](docs/examples/us_sec_credit_review_memo.xlsx) · [VN Memo](docs/examples/vn_msn_credit_review_memo.xlsx) |

---

## Architecture

```mermaid
flowchart TD
    Q["Question (EN / VI) + Cutoff"] --> R["Question Plan & Complexity Router"]

    R -->|"Direct table / metric"| D["Structured Cells & XBRL / VN VAS"]
    R -->|"Open-QA / multi-hop"| H["Scoped Hybrid Search (Dense + FTS5/BM25)"]
    R -->|"Out of scope"| U["Typed Abstention (UNSUPPORTED)"]

    H -->|"Conditional: bounded rerank"| RR["MiniLM Cross-Encoder"]
    H --> L["Evidence Ledger"]
    RR --> L
    D --> L

    L -->|"Missing operand / page"| H
    L --> C["Deterministic Decimal Engine & Writer"]
    C -->|"Conditional: unresolved SEC gap"| G["Bounded Groq Fallback (gpt-oss-120b)"]
    G --> V{"Citation & Claim Check"}
    C --> V

    V -->|"Verified"| OK["VERIFIED Answer + Page Citations"]
    V -->|"Missing or conflicting"| ABS["ABSTAIN / PARTIAL + Exact Gap"]
```

**Core stack:** Python 3.12 · LangGraph · Pydantic · Qdrant + SQLite FTS5 · `nomic-embed-text-v1.5` · MiniLM Cross-Encoder · Groq (`openai/gpt-oss-120b`) · MCP (`stdio`) · Local Web UI (`127.0.0.1:8765`).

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

See the [Windows Operator Runbook](docs/OPERATOR_RUNBOOK.md) for prerequisites, bundle lifecycle, and troubleshooting.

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
