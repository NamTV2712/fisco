# FiSco · Financial Scope

**From Filings to Insights — Từ báo cáo tài chính đến thông tin chuyên sâu.**

FiSco is an AI-powered financial analysis platform for investors and analysts. It uses Agentic RAG to retrieve SEC filings, analyze financial metrics, compare companies, examine disclosed risks, and prepare research briefs with verifiable citations. FiSco aims to reduce research time, improve accuracy, and support informed decisions.

*Financial Scope* mang ý nghĩa **góc nhìn toàn diện về tài chính**. FiSco giúp nhà đầu tư và chuyên viên phân tích đi từ báo cáo gốc đến số liệu, so sánh doanh nghiệp và nhận định có thể kiểm chứng.

The Python and LangGraph runtime routes requests to direct SEC fact lookup or filing research. Retrieval combines pinned `nomic-embed-text-v1.5` embeddings with scoped FTS5 full-text search and optional MiniLM cross-encoder reranking. Financial calculations use `Decimal`, and claim-level verification checks every published result against its evidence.

## Analyst-assisted release checkpoint

Serving policy uses scoped Hybrid retrieval. The structured index is opt-in for development measurements. The open-QA reader can search for missing table rows and bilingual disclosure passages. A search cue never proves a claim. Analysts must inspect citations before accepting an answer. The credit memo workflow and the development question runner have different coverage.

Resume from a clean main checkout with the prepared development models and public filings. Use the [operator runbook](docs/OPERATOR_RUNBOOK.md) for deployment prerequisites. In PowerShell, preserve existing immutable output folders and run only missing steps.

~~~powershell
$sha = git rev-parse --short HEAD
$out = ".local/milestones/upgrade/$sha"
$env:HF_HOME = (Resolve-Path .local/hf-cache).Path
$env:TIKTOKEN_CACHE_DIR = (Resolve-Path .local/tokenizer).Path
$env:HF_HUB_OFFLINE = '1'
$env:TRANSFORMERS_OFFLINE = '1'
$env:PYTHONUTF8 = '1'
.venv/Scripts/python.exe -m scripts.run_offline_checks
.venv/Scripts/python.exe -m scripts.test_postgres17 --browser
.venv/Scripts/python.exe -m scripts.qualify_product offline --out "$out/offline"
.venv/Scripts/python.exe -m scripts.qualify_product dry-run --out "$out/dry-run" --ragas-python .venv-eval/Scripts/python.exe
~~~

Set FILINGSCOPE_TEST_BROWSER_PATH and FILINGSCOPE_TEST_SEC_CACHE for the browser rehearsal. Inspect offline/routing-audit.jsonl alongside predictions and judgments. Initial route, unavailable inference, executed reader and final status describe different stages. For a failed run preserve the directory and check the manifest before resuming. Require successful checks on the exact SHA before handoff. Hosted measurement, sealed evaluations and deployment each need explicit approval. Roll back using the previous image, compatible database snapshot and pinned corpus generation. Reopen a previously approved memo and compare document hashes before restoring traffic.

## Why did Cisco’s product gross margin fall 270 bp?

Five signed drivers reconcile Cisco's product gross margin from 64.5% to 61.8%. Open the [90-second walkthrough](docs/examples/margin-bridge/cisco-walkthrough.mp4), inspect the [recalculated workbook](docs/examples/margin-bridge/cisco-product.xlsx), or read the [pilot scorecard and P&G replay](docs/M11_M14_PILOT_AND_MARGIN_BRIDGE.md).

## One question, one verified answer, one clickable filing page

- **Question (live PG/Cisco FY2026 demo):** *"What geographic segments does Cisco Systems, Inc. disclose in its FY2026 10-K?"*
- **Verified answer (`VERIFIED`):** `Cisco Systems, Inc reports three geographic segments: "Americas", "Europe, Middle East, and Africa (EMEA)" and "Asia Pacific, Japan, and China (APJC)". [Source 1]`
- **Primary filing citation:** `CSCO_FY2026_10K` ([SEC filing](https://www.sec.gov/Archives/edgar/data/858877/000085887726000132/csco-20260725.htm), opens directly to the cited PDF page in the local workspace)
- **Zero-setup GitHub replay (no API key or `.local/` needed):** Inspect a recorded side-by-side PG/Cisco comparison showing (1) page rankings changing under FTS5 + MiniLM while the verified answer stays identical, (2) the verifier catching a missing D&A operand and withholding release, and (3) a direct lookup skipping retrieval — in [`docs/DEMO_COMPARISON_REPLAY.md`](docs/DEMO_COMPARISON_REPLAY.md) ([raw JSON](docs/demo_comparison_replay.json)).

## Architecture

```mermaid
flowchart TD
    Q["English or Vietnamese question"] --> R["Resolve issuer, period, metric, operation, exclusions & sign convention"]
    R --> CR{"Complexity router"}
    CR -->|Direct lookup| DL["SEC Company Facts or pinned filing table cells"]
    CR -->|Filing research| RP{"Retrieval policy"}
    CR -->|Unsupported scope| US["Typed withholding reason"]
    RP -->|statement default| ST["Dense search with statement priorities"]
    RP -->|hybrid| HY["Dense + scoped FTS5 BM25 union → weighted fusion + statement priorities"]
    RP -->|dense control| DN["Raw dense control"]
    ST --> RR["Optional bounded MiniLM cross-encoder reranking"]
    HY --> RR
    ST --> CTX["Select evidence within context budget"]
    HY --> CTX
    RR --> CTX
    DN --> CTX
    DL --> LED["Request-scoped Evidence Ledger (filing, page, cell or passage)"]
    CTX --> LED
    LED --> CALC["Deterministic Decimal calculation or grounded answer writer"]
    CALC --> VER{"Do claims, operands & citations satisfy the original request?"}
    VER -->|Yes| OK["Verified answer with clickable filing citations"]
    VER -->|Missing or conflicting| ABS["Abstain with exact missing operand / conflict reason"]
```

## 90-second Windows walkthrough

1. **Standard demo (default `statement` serving policy, EN/VI support):**
   Set `GROQ_API_KEY` in `.env` (for narrative writing & VI↔EN translation; all numeric lookups, calculations, citations, and verification run deterministically in code) and launch:
   ```powershell
   .\demo.ps1
   ```
2. **Research Lab (live side-by-side retrieval comparison on PG & Cisco FY2026):**
   Builds/verifies the generation-bound FTS5 sidecar and warms the pinned MiniLM cross-encoder while keeping `statement` as the serving default:
   ```powershell
   .\demo.ps1 -ResearchLab
   ```
   Open the printed loopback URL, pick a challenger policy (`adaptive_v2_no_rerank`, `adaptive_v2`, `hybrid_statement`, `hybrid_statement_rerank`, `dense`) in **Compare against**, and click **Compare retrieval** to inspect route, stages executed, page rank deltas, isolated latency, and both release decisions side by side.
3. **Live SEC EDGAR discovery + Local stdio MCP server (any EDGAR issuer `10-K`, `10-Q`, `8-K`, and `/A` amendments; PFGC sealed/blocked):**
   Configure `SEC_USER_AGENT` in `.env` (no SEC API key required) and launch:
   ```powershell
   .\demo.ps1 -LiveSEC
   ```
   Ask a question once (e.g., *"What were Cisco's latest reported total assets?"* or PepsiCo's May 26, 2023 `8-K` credit facility increase) and optionally set a point-in-time **Knowledge as-of** cutoff (`2026-09-02` vs `2026-11-24`). External agents can connect to the exact same cached SEC service over stdio MCP (`sec_find_filings`, `sec_search_evidence`, `sec_read_evidence`); see [`docs/MCP_SERVER.md`](docs/MCP_SERVER.md).

## Live demo vs recorded benchmark results

- **Live Windows demo (PG & Cisco FY2026, generation `pgcisco-c355de5f-0f4a5ab04ef813bd`), Live SEC EDGAR (`2026-11-24`) & Enterprise M6–M10:**
  - Pinned UI workspace is strictly allowlisted to `PG_FY2026_10K` and `CSCO_FY2026_10K` (PFGC is sealed for independent final acceptance and rejected across pinned, Live SEC, MCP, peer grid, and watchlist modes).
  - Live SEC smoke verified: (1) Cisco's auto-discovered November 17, 2026 `10-Q` (`0000858877-26-000185`, `USD 129,458 million`, exact Inline XBRL cell `table 8 / row 17 / col 2`) with byte-identical App HTTP == real CLI subprocess == official Python MCP SDK (`mcp==1.12.4`) parity and zero Groq calls; (2) 4-cell Cisco vs PepsiCo Q2 FY2025 comparison (`USD 13,991M` / `22.25%` vs `USD 22,726M` / `7.87%`, `unequal_quarter_length` flagged, ranking suppressed); (3) **PepsiCo FY2024 Q2 standalone operating cash flow** (`1,315M - (-1,041M) = USD 2,356 million`, derived, both source statements preserved — downloadable example workbook: [`docs/examples/pepsico_q2_fy2024_ocf_grid.xlsx`](docs/examples/pepsico_q2_fy2024_ocf_grid.xlsx)); and (4) Cisco's Nov 12 `8-K` (`0000858877-26-000170`) + Nov 17 `10-Q` (`0000858877-26-000185`) dual-event watchlist tracking. Replay in [`docs/DEMO_COMPARISON_REPLAY.md`](docs/DEMO_COMPARISON_REPLAY.md); full M6–M10 engineering & enterprise report in [`docs/M6_M10_ENTERPRISE_AND_PEER_GRID_REPORT_2026-11-24.md`](docs/M6_M10_ENTERPRISE_AND_PEER_GRID_REPORT_2026-11-24.md).
  - Self-hosted multi-user pilot (OIDC/RBAC, PostgreSQL 17 schema, durable jobs, single cross-process EDGAR owner, verified backup/restore, Linux Docker Compose): [`deploy/docker-compose.yml`](deploy/docker-compose.yml).
- **Recorded FinanceBench development replay (60 questions, `statement` policy, offline CPU):**
  - Baseline (`24c0963`): 9 `VERIFIED` releases (4 genuinely grounded, 4 incorrect releases, 1 sign defect), 17 `ABSTAIN`, 34 `UNSUPPORTED`; isolated retriever call p50/p95 `103.0 / 150.7 ms` (`statement`), `135.3 / 196.4 ms` (`hybrid_statement`), `1,269.1 / 1,427.7 ms` (`hybrid_statement_rerank`). Full diagnosis in [`docs/M1_DEVELOPMENT_60_CASE_DIAGNOSIS.md`](docs/M1_DEVELOPMENT_60_CASE_DIAGNOSIS.md).
  - Post-M1.3 (`2716ee5`, compound EBITDA formulas, exclusion guards, payout sign convention, statement row labels): **13 / 13 genuinely grounded `VERIFIED` releases across 6 issuers with 0 incorrect releases and 0 sign defects**.
  - Post-M1.4 (`3c7c3ca`, scoped FTS5 `rowid` range pushdown): **100% bit-for-bit parity across 120 scoped queries (60 dev questions)** with **2.44× p50 / 2.08× p95** single-document SQLite FTS5 speedup (`22.86 → 9.36 ms` p50, `41.61 → 20.00 ms` p95).
  - Post-M2 (`c0b50e4`, `working_capital` + `mean_annual_ratio` + 7-policy paired evaluation): **16 / 16 genuinely grounded `VERIFIED` releases across 9 issuers (100% citation complete, 0 incorrect releases)** ([M2 decision & M4.1 audit](docs/M2_ADAPTIVE_RETRIEVAL_DECISION_2026-11-24.md)).
  - **Post-M3–M5 (`5d1570f`, historical Nov 2026):** **22 / 22 genuinely grounded `VERIFIED` releases across 10 issuers (`+6` newly grounded over `c0b50e4`, `100%` citation complete, `19/19` requested-format adherence, `21/60` claim-linked all-gold pages, `0` incorrect releases)**. `adaptive_v2_no_rerank` cut FTS5 calls by **75%** (`52 → 13`) at **`0.93×`** `statement` p95 (`162.5 ms` vs `174.0 ms`), and `adaptive_v2` cut MiniLM pairs by **95%** (`1,040 → 52`, **9.2×** faster p95 than `hybrid_statement_rerank`). Because no retrieval challenger cleared the pre-registered `+2` grounded-answer promotion gate (`10,000`-sample issuer-cluster bootstrap CI `[0, 0]`), **`statement` is retained as the serving default** and the 45-question validation split remains untouched ([M5 evaluation & Live SEC report](docs/M5_EVALUATION_AND_LIVE_SEC_REPORT_2026-11-24.md)).
  - **Roadmap M7–M12 qualification.** SEC FinanceBench Dev reached **31/60 strict** from **25/60 at M6**, with all 25 earlier passes retained. FiSco released 47/60 answers as `VERIFIED`. Layout-aware filing tables, period-scoped segment comparisons, reconciliations, and original-PDF citations produced the gains. Vietnam returned **3/8 complete consolidated explanations** in both Vietnamese and English on the expanded cohort, with matching Chat/API/MCP outputs in **16/16** comparisons. The qualification used the isolated dev package and preserved the sealed splits. [M12 report](docs/scorecards/m12_final_qualification.md) · [Per-case scorecard](docs/scorecards/m12_qualification.json) · [M6 history](docs/scorecards/m6_final_qualification.md) · [Replay guide](docs/ROADMAP_REPLAY.md).
  - **Roadmap M13–M18 qualification & Auditable Credit-Review Demo:**
    - **FinanceBench Dev60 (frozen M6 grader):** **33/60 strict** (**52/60 `VERIFIED`**; up from 31/60 strict & 47/60 `VERIFIED` at M12), with **52/52 exact reopenable spans/cells**, `0` prior passes lost, warm p95 **250.08 ms (`0.97×` M13 baseline)**, and `unstable_ids=[]` across `cold`/`warm`/`ties`.
    - **Fresh Dev24 Grounded Comparison (committed prediction hashes before scoring):** SEC `10/20` answerable verified (`+5` over M12) with `4/4` safe refusals and `0` false releases; VN `14/18` answerable verified (`77.8%`) with `5/6` safe refusals; VN Dev24 serving replay `16/16` supported + `8/8` refusals + `16/16` unpinned; VN companion explanations `3/8` (MSN) with `16/16` VI/EN Chat/HTTP/MCP/Direct parity; FinRank 130-question slice `3/130` released vs `0/130` in D1. Reviewer-held blind 120/market cohort handoff is ready with labels physically absent (`docs/scorecards/m13_reviewer_handoff.json`); all previously sealed SEC & VN splits remain **CLOSED_UNOPENED**.
    - **Median analyst time saved (auditable two-period credit-review workflow):** **`unmeasured`** (`0` human practitioner runs); 2 replayable VN & US SEC live-formula Excel workbooks with reviewer-pinned evidence fingerprints and point-in-time cutoff audit are ready to inspect: [`vn_msn_credit_review_memo.xlsx`](docs/examples/vn_msn_credit_review_memo.xlsx) · [`us_sec_credit_review_memo.xlsx`](docs/examples/us_sec_credit_review_memo.xlsx) · [M17 demo guide](docs/scorecards/m17_credit_review_demo.md) · [M18 final scorecard](docs/scorecards/m18_final_qualification.md) · [M18 locked comparison JSON](docs/scorecards/m18_locked_comparison.json).
  - **Roadmap M19–M23 & M34–M38 — Grounded Grader V2, Evidence-Gated Open-QA LLM Reader & Scope Disclosures:**
    - **FinanceBench Dev60 (M6 Frozen Grader 100% untouched `dd429c0f...`) & M34 Single-SHA Baseline:** Deterministic M20 (`0` inference LLM calls, `offline_replay`) raised `VERIFIED` to **55/60** (`33/60` M6 strict, **51/60 (85.0%)** deterministic Grader V2, **53/60 (88.3%)** with blind Groq judge). Opt-in **Evidence-Gated Open-QA LLM Reader** (Groq `openai/gpt-oss-120b`, `temperature=0`, hard Pre-Gate + verbatim physical-page span & Python `Decimal` Post-Verifier; only `5` LLM calls on remaining non-VERIFIED cases; upgraded through M32/M33 with **PageIndex-Lite Zero-Cost Tree Navigation** & self-contained executive answers) replays on M32/M34 (`archived_prediction` / `offline_replay`) at **`33/60` M6 frozen strict (`0` drift)**, **`54/60 (90.0%)` measured deterministic Grader V2**, **`55/60 (91.7%)` measured V2 with blind judge**, and **`59/60` stored internal `VERIFIED`** (reported strictly as 4 separate columns; any `55/60` det, `56/60` judge, or `57/60` figures from later single-case checks are **projected**, not full-60 measured runs). On **Fresh SEC Dev24**, a single-SHA full 24-question M34 run (`archived_prediction`, replacing M32's cumulative 4-case patch note) recorded **`16/18 (88.9%)` in-corpus `VERIFIED` + `1/18` `PARTIAL` (`17/18 = 94.4%` grounded)**, **`2/2` out-of-corpus safe refusals**, and on the 4 negative traps **`3/4` strict status refusals (`0` LLM)** + **`1/4` released factual premise refutation** (`m13_sec_22`, scored separately from strict withholding). [M34 Baseline & CI Scorecard](docs/scorecards/m34_baseline_and_ci.md) · [M34 Audit Matrix](docs/scorecards/m34_audit_matrix.md)
    - **FinRank 2025 (130 Open-QA questions, DVN & EOG FY2024 10-Ks) & M35/M37 Reconciled Baseline:** Upgrading Evidence-Gated LLM through **M24–M30** (`archived_prediction`) raised unseeded releases from `3/130` (M13) to `103/130 (79.2%)` (M30, Quantitative released `33/43`, reopenable verbatim spans `404/406 (99.51%)`, blind Groq LLM-as-a-Judge `38/103` `EQUIVALENT`). On those **same M30 predictions**, historical `score_numeric_answer` scored `0/43` while the locked final-conclusion scorer scored `11/43` — these are **two scorers on identical predictions**, not a `0 → 11` technical gain ([M35 Forensics](docs/scorecards/m35_finrank_forensics.md)). In **M37**, offline retrieval on the 68-case union (`offline_replay`) rose `20/68 → 29/68` (`all_gold@10`, EOG Exhibit hijacks `10 → 1`); on the 14-case paired live ablation (`archived_prediction`), the automated strict dual-scorer JSON gate recorded `0/11 → 1/11` (net `+1`, `EOG` only, `promotion_gate_passed: false`), with separate manual-review notes documented in a separate column ([M37 Reconciled Scorecard](docs/scorecards/m37_ablations.md)). M38 6-issuer onboarding (`tests/test_m38_operational_drill_and_onboarding.py:L186`) is an **offline fixture rehearsal** (`offline_product_run`), and **M39** (blind 120/market reviewer labels & 4-analyst timing study) remains strictly **`unmeasured`**. [M30 Full Unseeded Benchmark](docs/scorecards/m30_hybrid_benchmark.md) · [M38 Handoff](docs/scorecards/m38_pilot_candidate_handoff.md) · [M39 Commit 1 Locked Retrieval Baseline](docs/scorecards/m39_baseline_retrieval.md)
    - **Safety & Vietnam Multi-Issuer Expansion (`$0` LLM):** M29–M30 general VAS scanned-table upgrades (dynamic KPMG/PwC/Deloitte middle-column & EY left-column `Mã số` clustering, `100/200/270/300/400/440` B01 extraction, OCR dot/comma thousands-separator disambiguation, adjacent-column crop-edge trimming, VAS `Total Assets [270] = Total Resources [440]` identity, and TT210/TT334 securities positive-vs-negative expense sign convention on `SSI_FY2024_HOSE_AUDITED`) lifted **VN Dev24 (full 24q)** to **`17/18 (94.4%) VERIFIED` + `1/18` honest `PARTIAL` = `18/18 (100% grounded, 0 ABSTAIN misses)`** with **`6/6 (100%)` safe refusals (`0` false releases)** at **`$0.00` LLM cost**; official SHA-256 verified HOSE FY2024 companion corpus covers **`13` PDFs across `10` dev-exposed issuers** (`0` sealed), with **10/16 consolidated variance explanations across 6 issuers** (`FPT, HPG, MSN, PNJ, TCB, VNM`), **16/16 VI/EN parity**, and **`0` violations**.
    - **Parallel RAGAS 4-Metric Audit (M27–M34, Cited-Page Contextual Retrieval Disclosure + Official PyPI `ragas==0.4.4`):** On FinanceBench Dev60 (`60/60` released), FiSco's financial-aware RAGAS evaluator — explicitly evaluated on the **cited physical-page excerpts** actually used to generate/verify each answer (formatted with `[Filing: doc | Page p]` headers and `\n`-preserved tables, falling back to top ranked pages only on uncited cases) — achieved **Context Recall `0.9800` (`98.0%`)**, **Context Precision `0.9431` (`94.3%`)**, **Faithfulness `0.9416` (`94.2%`)**, and **Answer Relevancy `0.8056` (`80.6%`)** (head-to-head on Fresh SEC Dev24: **`+34.8 pp` Faithfulness `0.9643` vs `0.6167`**). On the same 15-row slice, unmodified official PyPI **`ragas==0.4.4`** (`.venv-eval` sharing root `.env`) recorded **Faithfulness `0.8499` (`+5.6 pp`)**, **Context Recall `0.7500` (`+11.7 pp`)**, **Context Precision `0.6759`**, and **Answer Relevancy `0.6715`** (all 4 metrics non-`NaN`). [M32/M33 RAGAS Scorecard](docs/scorecards/m32_ragas_eval.md) · [M33 PageIndex-Lite Probe](docs/scorecards/m33_pageindex_probe.md) · [Official `ragas==0.4.4` Cross-Check](docs/scorecards/m32_official_ragas_crosscheck.json)
    - **Deliverable Evaluation & Study Tooling:** Zero-label blind cohort CLI ([`scripts/run_blind_eval.py`](scripts/run_blind_eval.py)) and counterbalanced practitioner study runner ([`scripts/run_credit_review_study.py`](scripts/run_credit_review_study.py); real practitioner time saved remains strictly **`unmeasured`** until human sessions are logged). Full progression report: [M23 Final Scorecard](docs/scorecards/m23_final_report.md) · [M21 Hybrid Benchmark](docs/scorecards/m21_hybrid_benchmark.md) · [M22 VN Expanded Audit](docs/scorecards/m22_vn_expanded_audit.md).
- **Offline verification suite:** `python -m scripts.run_offline_checks` (**806 passed**, deterministic claim/citation disposition & claim accuracy `1.0 / 1.0`).

For historical milestones, SEC Inline XBRL replay (`docs/G2_SEC_INLINE_TRANSFORMS.md`), offline demo release (`docs/D8_OFFLINE_DEMO_RESULTS.md`), research report (`docs/G7_RESEARCH_REPORT.md`), and implementation progress (`docs/IMPLEMENTATION_PROGRESS.md`), see the sections below.

## Run the local demo (details)

### Offline hybrid retrieval and analyst checks

The Open-QA reader combines dense retrieval, page BM25 and section/statement signals. The experimental structured arm supplies extra votes only for pages already admitted by that scoped hybrid pool. BM25-only and dense-only are diagnostic controls. A new retrieval default needs paired final-answer review as well as page metrics. The live SEC structured fact route and VN VAS provider have separate coverage.

To compare the reader on a prepared public development pack, point the commands below to a **label-free** qualification question file and use fresh output paths. Keep the original filing bundle and pinned models local.

~~~powershell
$env:HF_HOME = (Resolve-Path ".local/hf-cache").Path
$env:HF_HUB_OFFLINE = "1"
$env:TRANSFORMERS_OFFLINE = "1"
$env:TIKTOKEN_CACHE_DIR = (Resolve-Path ".local/tokenizer").Path
$questions = ".local/recheck/offline/questions.jsonl"
.venv/Scripts/python.exe -m scripts.compare_chunk_retrieval $questions .local/pages-10.json --hybrid --budget 10
.venv/Scripts/python.exe -m scripts.compare_chunk_retrieval $questions .local/pages-16.json --hybrid --budget 16
~~~

To compare a separate structured dense and FTS5 index against Hybrid, build it once with the same local embedding model. Keep each ranking output in a fresh path.

~~~powershell
.venv/Scripts/python.exe -m scripts.compare_chunk_retrieval $questions .local/structured-finrank --build-structured
.venv/Scripts/python.exe -m scripts.compare_chunk_retrieval $questions .local/adaptive10-ranks.json --structured-index .local/structured-finrank --budget 10
.venv/Scripts/python.exe -m scripts.compare_chunk_retrieval $questions .local/adaptive16-ranks.json --structured-index .local/structured-finrank --budget 16
~~~

The adaptive experiment keeps the Hybrid ranking when the alternative finds no additional bound financial inputs. Its trace records missing requirements and targeted searches. These bindings are retrieval hints only. Use the verifier and the request Ledger to establish answer support.

The script writes physical zero-based page rankings, hashes them, then loads development page annotations. It reports any-page and complete-page hits, reciprocal rank and binary nDCG. A missing reranker produces unmeasured rows. Compare arms within each budget. Primary statement reservations depend on the requested page count, so the first ten pages of a sixteen-page request can differ from a ten-page request.

In the PostgreSQL pilot, choose a market and ask a question. Expand a source to reuse its filing ID for a new question. Changing markets clears the pin. SEC pins accept a single periodic filing accession for one explicit-period metric lookup. A comparative column may require the original filing to bind the period. Clear the pin or choose the original accession in that case. VN pins use the provider source ID and support reporting basis selection. Verify calculation inputs by opening the numbered source buttons. Feedback records a category in the workspace audit log and never approves a claim.

For a disposable PostgreSQL 17 rehearsal with Docker, installed Playwright, Chrome and a prepared public Cisco cache, set FILINGSCOPE_TEST_BROWSER_PATH and FILINGSCOPE_TEST_SEC_CACHE and run `.venv/Scripts/python.exe -m scripts.test_postgres17 --browser`. This is separate from the single-user launcher below.

### Single-user launcher

Clone the [FiSco repository](https://github.com/NamTV2712/fisco) into a folder named `fisco` and open PowerShell there.

Set `GROQ_API_KEY` in the environment or a local `.env`, then run
`.\demo.ps1` from PowerShell. The first run prepares the locked Python
environment, downloads the embedding model and registered PG/Cisco FY2026
filings, builds an immutable runtime generation, and atomically activates it
through `.local/filingscope/active.json`. Open the URL printed by the server.
Existing caches and pilot settings continue to use `.local/filingscope/` and
`FILINGSCOPE_*` so previously configured workspaces can be reused.
The answer-language selector supports automatic language matching, Vietnamese,
and English. Groq GPT-OSS 120B handles eligible narrative writing and
translation; structured calculations, citations and verification run in code.
The launcher requires a Groq key and network access while the hosted model is
used, with a modeled session cap of $20. It serves one local user and is not a
public deployment.

The active pointer resolves one verified PG/Cisco runtime generation at server
startup; an already-running server stays on that generation until restarted.
Only label-free PG/Cisco FY2026 is allowed in the UI. PFGC is reserved for
independent final acceptance and is rejected by the runtime even if its folder
is renamed. For baseline and historical reproduction, see
[the reproduction guide](docs/DEMO_REPRODUCTION.md).
For first-time setup, restart, bundle recovery and local error handling, see
the [Windows operator runbook](docs/OPERATOR_RUNBOOK.md).

The historical FinanceBench, FinRank and P0 retrieval workspaces below are
benchmark/evaluation inputs, not supported UI bundles. The
`scripts.run_local_research --bundle` option accepts only the exact label-free
PG/Cisco runtime bundle.

## P0 retrieval baseline

The migrated baseline includes:

- SEC EDGAR 10-K downloading and section extraction.
- Token-aware section chunking and financial statement table parsing.
- Nomic `nomic-embed-text-v1.5` document/query prefixes and a pinned revision.
- Qdrant dense search, BM25, query shaping, lexical candidates, reciprocal rank
  fusion, structured financial lookup, and the MS MARCO cross-encoder.
- Immutable embedding generation and index provenance manifests.
- Hermetic regression tests and a synthetic dense + lexical + reranking test.

The retrieval implementation is reused from the source project. P0 does not
include the source project's provider, generation, agent, API, or frontend
systems. See the [source audit](docs/SOURCE_CODE_AUDIT.md) and
[reuse matrix](docs/SOURCE_REUSE_MATRIX.md) for exact file-level provenance.

## Retrieval foundation

```text
SEC EDGAR 10-K HTML
        ↓
section extraction → token-aware chunks → supplemental financial tables
        ↓
pinned Nomic embeddings → immutable embedding generation → Qdrant index
        ↓
BM25 + dense Qdrant + lexical candidates → RRF → cross-encoder reranking
```

The `HybridRetriever.inspect()` method exposes a provider-free diagnostic
trace. It is not the production retrieval method and is not used to claim
retrieval accuracy. P0 has no benchmark dataset or measured retrieval scores.

## Evidence sufficiency decision (P2)

The decision layer maps a question into entity, metric, period, and operation
requirements, aligns retrieved evidence to those slots, checks provenance and
numeric consistency, then returns `ANSWER`, `RETRIEVE_MORE`, or `ABSTAIN` with
reason codes and evidence gaps. It does not use a single retrieval-score
threshold and does not generate an answer. On 15 fixed synthetic scenarios,
action and reason-code accuracy were both 100%; this controlled result is not a
general accuracy estimate. See
[`docs/ARCHITECTURE.md`](docs/ARCHITECTURE.md) and
[`docs/DECISION_EVALUATION.md`](docs/DECISION_EVALUATION.md).

## Adaptive retrieval (P3)

When P2 returns `RETRIEVE_MORE`, the bounded controller builds a targeted query
from the missing company, metric, and reporting period, calls the migrated
`HybridRetriever`, merges unique evidence with the initial chunks, and
reassesses. Query fingerprints, round/query limits, an evidence-token budget,
an elapsed-time budget, and coverage-progress checks stop repeated or
unproductive searches. On nine fixed synthetic scenarios, action and stop
reason accuracy were both 100%; both eligible multi-hop completion cases
resolved (2/2). These results are controlled checks, not a real-corpus success
estimate. The synchronous retriever's in-progress call cannot be interrupted
by the elapsed-time budget. See
[`docs/ADAPTIVE_RETRIEVAL_EVALUATION.md`](docs/ADAPTIVE_RETRIEVAL_EVALUATION.md).

## Claim and numerical verification (P4)

`ClaimLevelVerifier` maps answer clauses to entity, metric, period, value, and
canonical `[Source N]` references. It checks numeric facts only against the
corresponding cited chunks, recomputes percentage growth and period-to-period
differences with `Decimal`, detects contradictory cited values, and applies a
conservative evidence policy: verified, partial, rejected, or abstain. Topical
claims use lexical anchors and can miss valid paraphrases. The 15-case fixed
synthetic evaluation achieved 100% disposition agreement and 100% claim-status
agreement on 14 labeled claims. These controlled fixtures are not an answer
accuracy estimate for FinanceBench or real generated responses. See
[`docs/VERIFICATION_EVALUATION.md`](docs/VERIFICATION_EVALUATION.md).

## Local setup

Use the locked CPU environment on x86-64 Windows or Linux with Python 3.12
and uv. See the [G0 setup and reproduction guide](docs/G0_BASELINE.md#reproduce)
for Linux commands and the manual CUDA installation path.

`pyproject.toml` and `requirements.txt` pin Transformers 4.57.6 because the pinned Nomic embedding
revision uses custom model APIs that are unavailable in Transformers 5. Re-run
the offline end-to-end preflight before changing this pin.

```powershell
uv sync --locked --python 3.12
.venv\Scripts\Activate.ps1
Copy-Item .env.example .env
```

For SEC downloads, set `SEC_USER_AGENT` in `.env` to the project name and a
contact email you control. Do not commit `.env`. Qdrant local mode is the
default and uses a single-process file lock. The application downloads model
weights when the real embedding and reranking models are first loaded; model
caches are not included in this repository.

Run the offline tests from the repository root:

```powershell
python -c "import tiktoken; tiktoken.get_encoding('cl100k_base')"
python -m scripts.run_offline_checks
```

The synthetic retrieval test uses deterministic test vectors and a temporary
Qdrant collection. It does not download models or contact external services.
To run the SEC ingestion scripts against the live SEC service, configure the
contact value first and run:

```powershell
python -m scripts.download_filings
python -m scripts.chunk_filings
python -m scripts.add_table_chunks
```

Embedding and indexing require the pinned model revision and additional local
compute:

```powershell
python -m scripts.embed_chunks --generation-id <new-generation-id>
# Set EMBEDDING_GENERATION_PATH to the completed generation in .env.
python -m scripts.index_chunks
```

## Local research workspace

This command starts the historical M15 FinanceBench workspace. The current
Windows demo uses `demo.ps1` and the verified PG/Cisco active bundle described
above. The UI no longer loads arbitrary FinanceBench, FinRank or SEC bundles.
For current startup, use the [operator runbook](docs/OPERATOR_RUNBOOK.md).

```powershell
$env:HF_HUB_OFFLINE = '1'
$env:TRANSFORMERS_OFFLINE = '1'
uv run --offline python -m scripts.run_local_research
```

Open [FiSco on localhost](http://127.0.0.1:8765).
[Artifact setup and validation](docs/LOCAL_RESEARCH.md)

## FinanceBench retrieval evaluation

P1 uses the public 150-case FinanceBench sample and the 84 reports referenced
by its cases. Documents and benchmark files are downloaded locally with pinned
source revisions and SHA verification. The raw dataset, PDFs, extracted text,
vectors, and run outputs are git-ignored. Dataset licensing, company-grouped
splits, evidence alignment, and metric definitions are documented in
[`docs/DATASET_PROTOCOL.md`](docs/DATASET_PROTOCOL.md) and
[`docs/EVALUATION_PROTOCOL.md`](docs/EVALUATION_PROTOCOL.md).

After installing requirements, acquire the benchmark and run all four
retrieval presets:

```powershell
python -m scripts.download_financebench
python -m scripts.run_financebench_retrieval
```

The presets are BM25, dense Qdrant, hybrid reciprocal-rank fusion, and hybrid
with cross-encoder reranking. They score retrieved document-page evidence; they
do not evaluate generated answers. Measured results and failure analysis are
published in [`docs/RETRIEVAL_BENCHMARK_RESULTS.md`](docs/RETRIEVAL_BENCHMARK_RESULTS.md) and
[`docs/RETRIEVAL_FAILURE_ANALYSIS.md`](docs/RETRIEVAL_FAILURE_ANALYSIS.md).

P1's completed baseline found dense retrieval strongest on this sample
(Recall@10 0.4167; complete evidence-page coverage at 10 of 0.3733). Hybrid RRF
and hybrid reranking did not beat the dense baseline; the reranker improved
hybrid MRR@10 but increased latency. M2 stage diagnostics then confirmed that
the candidate union adds a small amount of recall while tested fusion and
reranking still trail dense. See the
[`M2 retrieval diagnostics`](docs/RETRIEVAL_DIAGNOSTICS_RESULTS.md) report and
the result/failure reports for full split metrics and limitations.

## End-to-end answer benchmark (P5)

P5 compares A0 dense retrieval, A1 hybrid retrieval, A2 reranked hybrid
retrieval, A3 evidence sufficiency decisions, A4 adaptive retrieval, and A5
claim verification. The full run uses the same 150 cases and pinned P1 corpus.
Gold answers stay in the evaluation layer and are never passed into the
generator. The raw per-case answers and metrics are written under the ignored
`data/financebench/e2e_runs/` directory.

First run the full local preflight. It loads the pinned P1 index, estimates the
provider request count and conservative token cost, makes no API calls, and
does not require an API key:

```powershell
python -m scripts.run_end_to_end_benchmark
```

After approving a maximum call count and spend cap, set `GROQ_API_KEY` only in
the local FiSco environment and run with both limits:

```powershell
python -m scripts.run_end_to_end_benchmark `
  --provider-run `
  --max-provider-calls <preflight-count> `
  --max-cost-usd <approved-usd-cap>
python -m scripts.summarize_end_to_end_benchmark `
  data/financebench/e2e_runs/<run-id>/results.json
```

The answer generator uses Groq's `openai/gpt-oss-120b` model with one request
per generated variant, temperature zero, and a 1,024-token output cap. Frozen
price inputs and the 25% prompt-token estimation margin are recorded in the
run manifest. Modeled costs use reported tokens and the published [Groq model
rates](https://console.groq.com/docs/model/openai/gpt-oss-120b); they are not
provider invoices. Dry-run estimates are forecasts only and are never reported
as answer quality. The deterministic text metrics measure lexical agreement,
not semantic equivalence; numeric exactness, citation validity, and claim
support are reported separately.

The completed provider run generates
[`docs/BENCHMARK_RESULTS.md`](docs/BENCHMARK_RESULTS.md),
[`docs/ABLATION_STUDY.md`](docs/ABLATION_STUDY.md),
[`docs/FAILURE_ANALYSIS.md`](docs/FAILURE_ANALYSIS.md), and three SVG charts in
`docs/assets/`. See the
[`P5 evaluation protocol`](docs/END_TO_END_EVALUATION_PROTOCOL.md) for variant,
metric, leakage, and reproduction details.

## Evaluation roadmap

| Phase | Scope | Status |
|---|---|---|
| P0 | Source audit, migration, independent retrieval smoke | Complete |
| P1 | FinanceBench acquisition, corpus coverage, retrieval baselines | Complete |
| P2 | Evidence requirements, coverage analysis, answer/retrieve/abstain | Complete |
| P3 | Bounded adaptive retrieval for explicit evidence gaps | Complete |
| P4 | Claim, citation, contradiction, and numerical verification | Complete |
| P5 | Controlled A0–A5 benchmark and failure analysis | Complete |
| M1 | End-to-end retrieval, decision, adaptive retrieval, generation, and verification baseline | Complete as an offline evaluation path |
| M2 | Retrieval stage diagnostics | Complete; dense baseline retained |
| M3 | Candidate Evidence Policy Engine and independent decision benchmark | Complete; synthetic behavior benchmark only |
| M4 | Runtime Corpus Map and corpus-aware planner | Complete; standalone evaluation component |
| M5 | Finite complexity router and bounded FAST/RESEARCH/UNSUPPORTED routes | Complete; deterministic behavior fixture and unlabeled FinanceBench route distribution |
| M6 | Shared Evidence Ledger | Complete; in-memory typed records and deterministic merge |
| M7 | Bounded specialist research graph | Complete; sequential fixture path, no quality benchmark |
| M8 | Bounded parallel filing research | Complete. Simulated search p50 fell from 251 ms to 87 ms |
| M9 | SEC financial facts and filing revisions | Complete. 8/8 published fixture slots matched |
| M10 | PDF parser and structure-aware chunk comparison | Complete. pypdf remains the default. [Results](docs/DOCUMENT_INTELLIGENCE.md) |
| M11 | Source-linked atomic verification and bounded correction | Complete. [Results](docs/ADVANCED_VERIFICATION.md) |
| M12 | Financial hard-negative retrieval | Complete. [24-case provenance benchmark](docs/HARD_NEGATIVE_RETRIEVAL.md) |
| M13 | Controlled solo and specialist ablation | Complete. [24-case results](docs/ABLATION_STUDY.md) |
| M14 | Parent context, ColBERT, and filing-graph retrieval experiments | Complete. [Fixed-pool results](docs/ADVANCED_RETRIEVAL.md) |
| M15 | Local evidence-first research UX | Implemented on loopback. [Local workspace](docs/LOCAL_RESEARCH.md) |
| G0–G1 | Reproducible baseline, eight primary metrics and offline Jev scaffold | Verified. [Progress](docs/IMPLEMENTATION_PROGRESS.md#g0-engineering-baseline) |
| G2–G4 | SEC iXBRL data, scoped Dense and requirement reuse | Parser and runtime comparisons verified. Mixed G2 cohorts remain provisional. [Progress](docs/IMPLEMENTATION_PROGRESS.md#g2-sec-data-and-benchmark-cohorts) |
| G5–G7 | Baseline comparison, independent handoff and research report | Groq and live Jev results documented. Independent scoring awaits reviewer inputs. [Research report](docs/G7_RESEARCH_REPORT.md) |

No answer quality or end-to-end agent performance claims are made by the
retrieval-only FinanceBench benchmark.

## Limitations

- FinanceBench retrieval evaluates the public 150-case sample, not the full
  10,231-case dataset.
- pypdf text extraction does not perform OCR; empty pages remain eligible and
  can reduce retrieval recall.
- Local SEC documents and Qdrant data are deliberately not included.
- The synthetic test validates code integration, not real-model quality.
- P2 and M3 use synthetic decision cases. M3's 60-case candidate benchmark
  verifies hand-authored rules and does not estimate general accuracy. There is
  no probability-producing backend or measured calibration result.
- P3's synthetic retrieval evaluation does not estimate FinanceBench multi-hop
  performance. Its elapsed-time budget is cooperative around synchronous
  retrieval calls.
- The ledger is in memory. The iXBRL pipeline is offline research tooling.
  The local interface uses the existing Company Facts and filing retrieval
  paths. The 2025+ lookup cohorts are provisional.
- The current A0–A5 path is an offline evaluation pipeline, not a deployed
  application. Its strict evidence checks expose useful failure modes but do
  not yet produce useful coverage on much of the held-out sample.

## License

MIT. See [LICENSE](LICENSE).
