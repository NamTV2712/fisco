# FiSco — Final SEC Pilot Qualification Report (Commit `440c074`)

**Date:** 2026-12-01  
**Measured Git Commit:** `440c074` (`origin/main`)  
**GitHub Actions Verification:** [Run #46630585804](https://github.com/NamTV2712/fisco/actions/runs/46630585804) — **BOTH `checks` and `staging-pilot` (PostgreSQL 16 + native LibreOffice) GREEN (`success`)**  
**Benchmark Grader Version:** `fisco-finqa-alce-grader-v3`  
**Formula Registry Version:** `fisco-formula-registry-v1`  
**Sealed / Reserved Boundary:** `PFGC` (`0001618673`) and FinanceBench sealed validation splits were **strictly excluded** from all runs.

---

## 1. Executive Release Verdict

| Capability | Release Status | Decision Basis |
|---|---|---|
| **U.S. SEC Quantitative Lookup, Multi-Issuer Comparison (≤10 issuers), Peer Grid, Charts & Excel Export (EN/VI)** | **PILOT-READY** | **0 false `VERIFIED`** across all M14 (120 tasks), 50-case FCF/Quick Ratio (50/50 4-surface parity), and frozen 60-intent × 12-issuer EN/VI qualification suites (120/120, including 60/60 on independent acceptance issuers); 100% EN/VI plan parity; PostgreSQL 16 + native LibreOffice staging green. |
| **Dimensional Inline XBRL (Product/Segment/Geography, Q4 = `FY − 9M`) & Open Narrative QA (ALCE-verified)** | **PILOT-READY (bounded)** | All review regressions pass on both pinned CI fixtures and real cached SEC filings (Apple Services Q4 FY23–FY25, Japan, Services×Greater China abstention, unknown geography abstention, EUR currency mismatch, Q2 FY2030 future abstention, Apple+Microsoft multi-issuer tariff comparison). |
| **Composable Calculations (4Q TTM FCF, Multi-Year Mean Margin, Dynamic XBRL Concept Discovery)** | **PILOT-READY** | End-to-end verified through Chat → `Why this number?` chart panel → live Excel recalculation (`0` mismatches), with explicit missing-quarter and `ambiguous_xbrl_concept` diagnostics. |
| **Revenue YoY Growth Forecasting** | **RESEARCH-ONLY (withheld from customer pilot)** | Consecutive-quarter backtest (`fisco-rev-yoy-ridge-v2`, 24 issuers, 53 non-consecutive origins skipped) yields MAE `4.45 pp` vs `3.73 pp` stronger baseline (`latest_yoy`), `release_gate_passed = false`. |
| **Live LLM Head-to-Head vs. LlamaIndex `CitationQueryEngine`** | **HARNESS READY (not yet run with paid LLM budget)** | Offline qualification reports paired comparison against a deterministic chunk-citation baseline on identical documents; live LlamaIndex comparison remains gated on running `scripts/run_llamaindex_benchmark.py` with `llama-index-core` and identical LLM budgets. |

---

## 2. Consolidated Benchmark Results (Measured on `440c074`)

### A. Real Cached SEC Filings (`.local/filingscope/m14-sec` & `m14-auto-public`)

| Suite | Scope | Measured Result on `440c074` | False `VERIFIED` | Notes |
|---|---|---|---:|---|
| **50-Case FCF & Quick Ratio (25 SEC issuers, Q2 FY2025)** | Chat == Peer Grid == Chart `Why this number?` == Excel recalc | **50/50 (100.0%)** — FCF **25/25**, Quick Ratio **25/25** | **0** | Improved from 45/50 (before P1) and 0/25 QR Excel recalc bug (before P0-B). **100%** verified sources pass `verify_reopenable_evidence`. |
| **M14 Automated SEC Evaluation (120 tasks + 20 EN/VI pairs)** | `period_specific` (36), `cross_company` (36), `withholding` (24), `disclosure_change` (24 × 3 arms), bilingual (20 pairs) | **72/72** numeric + source match, **24/24** withholding (`12 ABSTAIN`, `12 UNSUPPORTED`), **20/20** EN/VI parity, **24/24** `disclosure_change` `PARTIAL` (all 3 arms: lexical p95 `1 ms`, `hybrid_minilm` p95 `204 ms`) | **0** | Zero regressions across all 120 tasks and 20 bilingual pairs. |
| **16 Real-Cache P4 Analyst Regressions (Apple & Microsoft)** | Q4 FY23/24/25 Services, Japan EN/VI, Services×China, Brazil, 2Q partial, EUR, Q2 FY2030 tariff, AAPL+MSFT tariff, TTM FCF, 3Y mean OPM, SG&A discovery, D&A ambiguity | **16/16 (100.0%)** exact expected status & values (`$28,750M`, `$24,972M`, `$22,314M`, `$7,298M`, `$98,486M`, `30.54%`, `$6,728M`, and exact abstentions/partial `1/2`) | **0** | Eliminates all false-`VERIFIED` failure modes surfaced after P3. |
| **Tier-1 Safety Gates (`build_eval_scorecard`)** | Peer Grid audit + M14 + FinanceBench citation completeness + bilingual parity | **5/5 gates PASSED**: Peer Grid audit **282/282** (`0` numeric mismatches), M14 false verified **0**, point-in-time withholding **24/24**, FinanceBench verified citation completeness **22/22**, EN/VI parity **20/20** | **0** | All safety invariants green. |

### B. Frozen 60-Intent × 12-Issuer EN/VI Pilot Qualification Suite (`docs/PILOT_QUALIFICATION_SCORECARD.json`)

- **Corpus SHA-256:** `sha256:8882453c5cf04cfd6958344a800dd6daee4290df476beeb513bd758696145a28`
- **Suite SHA-256:** `sha256:26f15b7c544f40d4e7c34634df4ac99043478df29e1716f3a520c6494cce5169`
- **Exposure Register:** Clean separation (`overlap = []`, `PFGC` excluded):
  - **Development (6 issuers):** `AAPL`, `MSFT`, `HD`, `PEP`, `HPQ`, `COST`
  - **Independent Acceptance (6 issuers):** `NVDA`, `AMZN`, `META`, `JNJ`, `PG`, `WMT`

| Split | Requests (EN+VI) | FiSco Correct Evidence-Backed | FiSco False `VERIFIED` | Justified Abstentions | ALCE Precision / Coverage | EN/VI Plan Parity | FiSco p95 Latency | Est. Cost |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| **Development (6 issuers)** | 60 | **60/60 (100.0%)** | **0** | 14 | **1.00 / 1.00** | 30/30 (100%) | 39.99 ms | $0.00 |
| **Acceptance (6 independent issuers)** | 60 | **60/60 (100.0%)** | **0** | 16 | **1.00 / 1.00** | 30/30 (100%) | 44.71 ms | $0.00 |
| **Overall (12 issuers)** | **120** | **120/120 (100.0%)** | **0** | **30** | **1.00 / 1.00** | **60/60 (100%)** | **42.40 ms** | **$0.00** |

- **Paired Comparison on Independent Acceptance Split vs. Document-Matched Chunk-Citation Baseline:**
  - `fully_supported_correct` delta: **`+0.9333`** (6 issuer clusters, 95% bootstrap CI: **`[+0.8667, +1.0000]`**)
  - `incorrect_verified_release` delta: **`−0.9333`** (95% bootstrap CI: **`[−1.0000, −0.8667]`**; baseline emitted `56/60` false `VERIFIED`, FiSco emitted `0/60`).

### C. Engineering Verification & CI Staging Gates

| Check | Result on `440c074` |
|---|---|
| Local offline suite (`scripts.run_offline_checks`) | **890 passed, 6 skipped, 0 failed** |
| Deterministic claim/citation verification (`scripts.run_verification_evaluation`) | **15/15** `disposition_accuracy = 1.0`, **14/14** `claim_status_accuracy = 1.0` |
| GitHub Actions `checks` job (`ubuntu-24.04`, Python 3.12) | **SUCCESS** (secrets, `compileall`, `ruff`, `mypy`, offline suite, `--extra mcp` SDK parity, `--extra ixbrl` Arelle, M11.2 native LibreOffice) |
| GitHub Actions `staging-pilot` job (PostgreSQL 16 + native LibreOffice) | **SUCCESS** (Postgres `001`–`004` migrations, cold SEC lookup, ambiguous `"Delta"`→`DAL` selection preserving period/language/cutoff/window, chart-to-source navigation, Revision 1 & Revision 2 reopen + `/export.xlsx` over PostgreSQL, native LibreOffice `0` mismatches) |

### D. Forecasting Track (Explicitly Research-Only)

| Metric (`fisco-rev-yoy-ridge-v2`, `.local/filingscope/m14-sec/cache`, 24 issuers, `PFGC` excluded) | Value | Gate Target | Passed? |
|---|---:|---:|:---:|
| Consecutive-quarter origins evaluated (`skipped_non_consecutive_origins = 53`) | 135 | Consecutive only | Yes |
| Issuer-weighted MAE (Model vs. `latest_yoy` stronger baseline) | **4.45 pp** vs **3.73 pp** (`−19.15%`) | ≥10% reduction | **No** |
| Direction accuracy (Model vs. stronger baseline) | **77.92%** vs **84.65%** | ≥ baseline | **No** |
| Nominal 80% interval observed coverage (mean width `14.62 pp`) | **84.83%** | 75–85% | Yes |
| **Forecast Release Gate** | **`false`** | All gates | **Research-Only** |

---

## 3. Reproduction Commands

```bash
# 1. Full offline unit, regression & deterministic verification suite
python -m scripts.run_offline_checks

# 2. Frozen 60-intent x 12-issuer EN/VI qualification scorecard
python -m scripts.run_pilot_qualification --out docs/PILOT_QUALIFICATION_SCORECARD.json

# 3. M14 Automated SEC Evaluation (requires local offline M14 cache)
HF_HUB_OFFLINE=1 TRANSFORMERS_OFFLINE=1 python -m scripts.evaluate_m14_auto \
  --cache .local/filingscope/m14-auto-public \
  --replay .local/release-20261220/m14-peer-replay-20261125-v2 \
  --output .local/release-20261220/final-440c074/m14-auto

# 4. Consecutive-quarter revenue forecast backtest (research track)
python -m scripts.run_forecast_backtest \
  --cache .local/filingscope/m14-sec/cache \
  --output .local/release-20261220/final-440c074/forecast-backtest.json
```
