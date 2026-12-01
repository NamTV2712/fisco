# FiSco — Final SEC Pilot Qualification & Full 35-Metric Scorecard Report

**Date:** 2026-12-01  
**Measured Codebase:** `440c074` / `e5cc6a2f952b` (`origin/main`, `git_dirty: false`)  
**GitHub Actions CI:** [Run #46630585804](https://github.com/NamTV2712/fisco/actions/runs/46630585804) — **BOTH `checks` and `staging-pilot` (PostgreSQL 16 + native LibreOffice) GREEN (`success`)**  
**Benchmark Grader Version:** `fisco-finqa-alce-grader-v3`  
**Formula Registry Version:** `fisco-formula-registry-v1`  
**Sealed / Reserved Boundary (100% Intact):** `PFGC` (`0001618673`) and the 45-question FinanceBench sealed validation split were **NOT** accessed, predicted, or scored.

---

## 1. Executive Release Verdict

| Capability | Release Status | Decision Basis |
|---|---|---|
| **U.S. SEC Quantitative Lookup, Multi-Issuer Comparison (≤10 issuers), Peer Grid, Charts & Excel Export (EN/VI)** | **PILOT-READY** | **0 false `VERIFIED`** across all M14 (120 tasks), 50-case FCF/Quick Ratio (50/50 4-surface parity), and frozen 60-intent × 12-issuer EN/VI qualification suites (120/120, including 60/60 on independent acceptance issuers); 100% EN/VI plan parity; PostgreSQL 16 + native LibreOffice staging green. |
| **Dimensional Inline XBRL (Product/Segment/Geography, Q4 = `FY − 9M`) & Open Narrative QA (ALCE-verified)** | **PILOT-READY (bounded)** | 16/16 real-cache P4 regressions + 120/120 frozen EN/VI intents pass with **0** false `VERIFIED` (Apple Q4 FY23–FY25 Services, Japan, Services×Greater China abstention, unknown geography abstention, EUR currency mismatch, Q2 FY2030 future abstention, Apple+Microsoft multi-issuer tariff comparison). |
| **Composable Calculations (4Q TTM FCF, Multi-Year Mean Margin, Dynamic XBRL Concept Discovery)** | **PILOT-READY** | End-to-end verified through Chat → `Why this number?` chart panel → live Excel recalculation (`0` mismatches), with explicit missing-quarter and `ambiguous_xbrl_concept` diagnostics. |
| **Revenue YoY Growth Forecasting** | **RESEARCH-ONLY (withheld from customer pilot)** | Consecutive-quarter backtest (`fisco-rev-yoy-ridge-v2`, 24 issuers, 53 non-consecutive origins skipped) yields MAE `4.45 pp` vs `3.73 pp` stronger baseline (`latest_yoy`), `release_gate_passed = false`. |
| **Live LLM Head-to-Head vs. LlamaIndex `CitationQueryEngine`** | **HARNESS READY** | Offline qualification reports paired comparison against a deterministic chunk-citation baseline on identical documents; live LLM head-to-head awaits running `scripts/run_llamaindex_benchmark.py` with `llama-index-core` and matched LLM budgets. |

---

## 2. Full Unified 35-Metric Evaluation Scorecard (100% Freshly Measured)

### 2.1 Tier 1 — Safety & Grounding Gates (5 / 5 PASSED)

| # | Metric | Fresh Result | Target | Gate |
|---|---|---:|---:|:---:|
| 1 | `incorrect_verified_releases_m14` (False `VERIFIED` on M14) | **0 / 120** | `0` | **PASS** |
| 2 | `selective_precision_peer_grid_audit` (Peer Grid numeric audit) | **282 / 282 (100.0%, 0 mismatches)** | `100%` | **PASS** |
| 3 | `point_in_time_and_withholding_guard` (M14 refusal / no look-ahead) | **24 / 24 (100.0%)** | `100%` | **PASS** |
| 4 | `citation_completeness_financebench_verified` (FinanceBench dev 60) | **22 / 22 (100.0%)** | `100%` | **PASS** |
| 5 | `bilingual_en_vi_evidence_parity` (M14 EN/VI pairs) | **20 / 20 (100.0%)** | `20/20` | **PASS** |

### 2.2 Standard IR Ranking Metrics — FinanceBench Dev 60 (`statement` policy, `retrieval_called`, n=31)

| # | Metric | Fresh Result (`e5cc6a2`) | Notes |
|---|---|---:|---|
| 6 | `recall_at_5` | **77.42%** | Up from 61.1% on stale receipt `184340e` |
| 7 | `recall_at_10` | **80.65%** | Up from 68.5% on stale receipt `184340e` |
| 8 | `all_evidence_at_10` | **80.65%** | `recall_at_50 = 90.32%`, `recall_at_100 = 93.55%` |
| 9 | `document_hit_at_10` | **100.00%** | Exact filing hit in top-10 for all 31 retrieved queries |
| 10 | `mrr` | **0.7139** | Up from 0.5571 on stale receipt `184340e` |
| 11 | `ndcg_at_5` | **0.7230** | Up from 0.5408 on stale receipt `184340e` |
| 12 | `ndcg_at_10` | **0.7332** | Up from 0.5636 on stale receipt `184340e` |

### 2.3 RAG Quality / RAGAS Metrics — FinanceBench Dev 60 (`0` Groq calls, deterministic writer) & SEC

| # | Metric | Fresh Result (`e5cc6a2`) | Notes |
|---|---|---:|---|
| 13 | `claim_faithfulness` (FinanceBench verified claims) | **52 / 52 (100.0%)** | Every released claim verified supported |
| 14 | `citation_accuracy` (FinanceBench verified claims) | **52 / 52 (100.0%)** | 100% valid claim-to-source citation links |
| 15 | `context_precision_claim_linked` | **95.45%** | Claim-linked gold page precision on verified answers |
| 16 | `source_page_accuracy_on_verified` | **95.45%** | `21 / 22` verified answers link all gold pages |
| 17 | `context_recall_in_scope_statement` | **74.19%** | `statement` policy (`23 / 31` route-eligible) |
| 18 | `context_recall_in_scope_hybrid_rerank` | **83.87%** | `hybrid_statement_rerank` (`26 / 31` route-eligible) |
| 19 | `hit_rate_in_scope_statement` | **74.19%** | Route-eligible gold page hit rate (`statement`) |
| 20 | `hit_rate_in_scope_hybrid_rerank` | **83.87%** | Route-eligible gold page hit rate (`hybrid_rerank`) |
| 21 | `in_scope_answer_coverage` | **70.97%** | `22 / 31` route-eligible cases answered `VERIFIED` |
| 22 | `financebench_dev_grounded_yield` (overall 60 cases) | **22 / 60 (36.67%)** | `22 VERIFIED`, `9 ABSTAIN`, `29 UNSUPPORTED`, `0` false `VERIFIED` |
| 23 | `format_adherence_on_verified` | **19 / 19 (100.0%)** | Exact requested formatting adhered on all 19 formatted answers |
| 24 | `hallucination_rate_on_released` | **0.00%** | Zero unsupported figures released |
| 25 | `numeric_unit_temporal_accuracy_sec` | **100.00%** | M14 `72/72` exact numeric + source + period |
| 26 | `refusal_accuracy` | **100.00%** | M14 `24/24` + P4 hard-negative abstentions |

### 2.4 Tier 2 — Live SEC Coverage, 4-Surface Parity & Frozen Pilot Qualification

| # | Metric / Suite | Fresh Result | False `VERIFIED` |
|---|---|---|---:|
| 27 | `sec_period_specific_accuracy` (M14 real SEC cache) | **36 / 36 (100.0%)** | **0** |
| 28 | `sec_cross_company_accuracy` (M14 real SEC cache) | **36 / 36 (100.0%)** | **0** |
| 29 | `sec_margin_bridge_arms` (`lexical` / `nomic_bm25` / `hybrid_minilm`) | **24/24 PARTIAL** (p95: `1 ms` / `10,614 ms` / `204 ms`) | **0** |
| 30 | **50-Case FCF + Quick Ratio (25 real SEC issuers, Q2 FY2025)** | **50 / 50 (100.0%)** 4-surface parity (Chat = Grid = Chart = Excel; FCF **25/25**, QR **25/25**, 100% reopenable) | **0** |
| 31 | **16 Real-Cache P4 Analyst Regressions (Apple & MSFT)** | **16 / 16 (100.0%)** (Q4 FY23/24/25 Services `$22,314M / $24,972M / $28,750M`, Japan `$7,298M` EN/VI, Services×China & Brazil `ABSTAIN`, 2Q `PARTIAL 1/2`, EUR `currency_mismatch`, Q2 FY2030 `ABSTAIN`, AAPL+MSFT tariff `2/2`, TTM FCF `$98,486M`, 3Y mean OPM `30.54%`, SG&A `$6,728M`, D&A `ABSTAIN`) | **0** |
| 32 | **Frozen 60-Intent × 12-Issuer EN/VI Qualification** ([PILOT_QUALIFICATION_SCORECARD.json](PILOT_QUALIFICATION_SCORECARD.json)) | **120 / 120 (100.0%)** — Dev **60/60**, Independent Acceptance **60/60**, EN/VI parity **60/60 (100%)**, ALCE **1.00 / 1.00**, paired acceptance delta **`+0.9333`** (95% CI `[+0.8667, +1.0000]`) | **0** |
| 33 | **Deterministic Verification & Offline Test Suite** | **890 passed, 6 skipped, 0 failed**; `disposition_accuracy = 15/15 (1.0)`, `claim_status_accuracy = 14/14 (1.0)` | **0** |

### 2.5 Tier 3 — System Latency, Cost & Research-Only Forecasting

| # | Metric | Fresh Result | Status / Gate |
|---|---|---:|---|
| 34 | **Production E2E Latency** (`benchmark_e2e_production`, `5/5 VERIFIED`) | Cold p95 **`342.0 ms`** (p50 `258.1 ms`) · Warm p95 **`70.1 ms`** (p50 `44.2 ms`) · Post-restart p95 **`69.4 ms`** (p50 `40.5 ms`) | Measured (`$0.00` deterministic; `$0.000915`/brief budgeted LLM estimate) |
| 35 | **FinanceBench `statement` Call Latency** (`m5-paired-analysis`) | p50 **`82.8 ms`** / p95 **`160.7 ms`** (`0` FTS5, `0` MiniLM; vs `hybrid_rerank` p95 `1,668.6 ms` = `10.38×`) | `statement` retained as serving default |
| 36 | **Forecast Rolling-Origin Backtest** (`fisco-rev-yoy-ridge-v2`, 24 issuers, `135` consecutive origins, `53` skipped) | MAE **`4.45 pp`** vs **`3.73 pp`** `latest_yoy` (`−19.15%`), Direction **`77.92%`** vs **`84.65%`**, 80% Interval Coverage **`84.83%`** (width `14.62 pp`) | **`release_gate_passed = false` (Research-Only)** |

---

## 3. Receipt Provenance (All Computed on `440c074` / `e5cc6a2f952b`)

- **Frozen 12-Issuer Corpus SHA-256:** `sha256:8882453c5cf04cfd6958344a800dd6daee4290df476beeb513bd758696145a28`
- **Frozen 60-Intent Suite SHA-256:** `sha256:26f15b7c544f40d4e7c34634df4ac99043478df29e1716f3a520c6494cce5169`
- **Fresh M14 Task Score SHA-256:** `sha256:c97c91aa06bdd5735fd350c255fd147630ded37df1b18f5c63935709f4368913`
- **Fresh FinanceBench IR Score SHA-256:** `sha256:687f2f18cd9946026930bf6003c7d2021b7abd2fdac495f0b01436b0e8a4f86e`
- **Fresh FinanceBench Dev 60 Analysis SHA-256:** `sha256:bddcea522742cc8e90a6b475182381cd99ffc46634eb62d4138a9c217f3db7b4`
- **Fresh Forecast Backtest SHA-256:** `sha256:e4dac1fc7f4e76bd6240277d012f555099f348c8ce10546d3a794adc18e58d4c`
- **GitHub Actions CI Staging:** [Run #46630585804](https://github.com/NamTV2712/fisco/actions/runs/46630585804) (`checks` + `staging-pilot` with PostgreSQL 16 + native LibreOffice = **SUCCESS**)
