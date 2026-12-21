# Milestone 2 Research Cycle: Adaptive Retrieval Evaluation & Promotion Decision (2026-11-24)

**Commit evaluated:** `c0b50e4` (repaired stack with M1.1–M1.5 + M2.1–M2.2)  
**Baseline compared:** `24c0963` (`paired-answer-arms-20261124-24c0963`)  
**Dataset:** Frozen public FinanceBench development split (`60` questions, `11` issuer clusters; label-free runtime; offline CPU, `6` threads, warmed local HF cache, `sparse-index-v3`).  
**Sealed data status:** Performance Food Group (**PFGC**) final acceptance data was **not** accessed, predicted, or scored. The 45-question FinanceBench validation split was **not** consumed because no challenger cleared the pre-registered development promotion gate.  
**Analysis receipt:** `.local/release-20261220/financebench-groq120b-2026-11-23/m2-3-paired-7policy-20261124-c0b50e4/m2-3-paired-analysis.json`  
**SHA-256:** `680e99d54155145b72e635c7a3cf292d9b31132f6666a4167a2b5c5a3378ba27`

---

## 1. Isolating Stack Repairs (`24c0963` → `c0b50e4` on `statement`)

Fixing financial interpretation, compound formulas (`unadjusted_ebitda`, `ebitda_margin`, `ebitda_less_capex`, `working_capital`, `mean_annual_ratio`), exclusion guards, payout sign conventions, and statement row labels drove the entire grounded-answer gain on the development split:

| Metric (`statement` policy, 60 dev questions) | Old Stack (`24c0963`) | Repaired Stack (`c0b50e4`) | Delta |
|---|---:|---:|---:|
| Total `VERIFIED` releases | 9 | **16** | +7 |
| **Genuinely grounded `VERIFIED` answers** | **4** | **16** | **+12 (4.0×)** |
| Incorrect `VERIFIED` releases | 4 | **0** | **-4** |
| Payout sign defects | 1 | **0** | **-1** |
| Distinct issuers with grounded answers | 4 | **9** | +5 |
| Citation completeness on `VERIFIED` | — | **16 / 16 (100%)** | — |
| Required-operand coverage | 13 / 29 (44.8%) | **36 / 49 (73.5%)** | +28.6 pp |
| Route-eligible / retriever-invoked cases | 26 / 18 | **29 / 20** | +3 / +2 |
| `all_gold_evidence_pages_present` (returned sources, 60 cases) | **15** *(corrected from 11; see §4)* | **19** | +4 |

All 16 released `VERIFIED` answers on `c0b50e4` match the filing evidence with zero incorrect releases:
- **M1.3 recoveries & fixes:** `04254` AWK FY2021 unadjusted EBITDA (`USD 1,832 million`), `04458` Netflix FY2015 EBITDA margin (`5.43%`), `04481` PepsiCo FY2022 EBITDA margin (`16.52%`), `03620` PepsiCo FY2022 EBITDA less CapEx (`USD 9,068 million`), `05718` AWK FY2020 cash dividends paid (`USD 0.389 billion`, signed `-389M` preserved in ledger), `03029` 3M FY2018 CapEx (`USD 1,577 million`), `04980` PepsiCo FY2021 CapEx (`USD 4.625 billion`), `03882` Amcor FY2020 net AR (`USD 1,615.9 million`), `04700` Microsoft FY2016 COGS (`USD 32,780 million`), plus `01930` Amcor FX/passthrough exclusion cleanly withheld (`UNSUPPORTED`).
- **M2.1 recoveries:** `00070` AWK FY2022 working capital (`USD -1,561,000,000 (negative)` across two-page balance sheet), `04302` Nike FY2016–FY2018 3-year mean COGS/revenue (`55.11%`), `03849` MGM Resorts FY2018–FY2020 3-year mean CapEx/revenue (`7.87%`).
- **Retained baseline groundings:** `03282` Netflix FY2017 current liabilities, `03531` Nike FY2019 current assets, `04209` Costco FY2021 total assets, `04672` 3M FY2018 net PP&E.

---

## 2. Frozen Repaired Stack (`c0b50e4`) Across All 7 Retrieval Policies

Denominators were identical across all seven arms: `60` total questions (`11` clusters), `29` route-eligible, `20` retriever-invoked (`50` total `retrieve()` calls, `61` tool calls), `0` Groq LLM calls.

| Policy | Grounded `VERIFIED` | Incorrect Releases | Citation Complete | `AllEv@10` (20 invoked) | `AllGoldPages` (60) | Operand Cov | Isolated Call p50 / p95 (ms) | p95 vs `statement` | FTS5 Calls | MiniLM Pairs |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| **`statement` (default)** | **16** | **0** | 16/16 | 11/20 | 19 | 36/49 | **124.8 / 183.6** | **1.00×** | 0 | 0 |
| `dense` | 16 | 0 | 16/16 | 11/20 | 19 | 36/49 | 96.3 / 150.7 | 0.82× | 0 | 0 |
| `hybrid_statement` | 16 | 0 | 16/16 | 12/20 | 21 | 36/49 | 130.5 / 198.0 | 1.08× | 49 | 0 |
| `adaptive_no_rerank` | 16 | 0 | 16/16 | 12/20 | 21 | 36/49 | 120.3 / 171.4 | 0.93× | 19 | 0 |
| `adaptive` | 16 | 0 | 16/16 | 13/20 | 22 | 36/49 | 139.5 / 626.1 | 3.41× | 19 | 152 |
| `statement_rerank` | 16 | 0 | 16/16 | 13/20 | 22 | 36/49 | 1,274.8 / 3,185.4 | 17.35× | 0 | 980 |
| `hybrid_statement_rerank` | 16 | 0 | 16/16 | 13/20 | 22 | 36/49 | 1,284.8 / 3,174.0 | 17.29× | 49 | 980 |

### Adaptive escalation telemetry (`49` adaptive-eligible calls out of `50` total; 1 specialized disclosure scan)
- **`adaptive_no_rerank`:** `30 / 49` calls (`61.2%`) satisfied directly by `statement` (`0` FTS5 calls; p50/p95 `129.0 / 171.4 ms`); `19 / 49` escalated to scoped FTS5 once (`p50/p95 102.5 / 150.3 ms`). Matched `hybrid_statement` page coverage (`12/20` `AllEv@10`, `21/60` `AllGoldPages`) at **`0.93×`** `statement` p95.
- **`adaptive`:** `30 / 49` satisfied directly by `statement` (`p50/p95 126.9 / 174.6 ms`); `19 / 49` escalated to scoped FTS5 + bounded `<=8` MiniLM reranking (`152` pairs total vs `980` for unconditional reranking — **84.5% fewer cross-encoder pairs**, cutting isolated p95 by **5.1×** from `3,174.0 ms` to `626.1 ms` while matching full `hybrid_statement_rerank` page coverage at `13/20` `AllEv@10` and `22/60` `AllGoldPages`).
- **M1.4 FTS5 optimization impact:** `hybrid_statement` isolated p95 overhead dropped from `1.30×` (`24c0963`) to **`1.08×`** `statement` (`198.0 ms` vs `183.6 ms`).

---

## 3. M2.4 Promotion Decision

**Decision (2026-11-24): RETAIN `statement` as the serving default. Do NOT promote any challenger and do NOT consume the 45-question FinanceBench validation split.**

### Gate check against pre-registered criteria
1. **≥ +2 additional fully grounded answers across ≥ 2 issuers:** **FAILED** — every challenger produced **`+0` additional grounded answers** (`16` vs `16`, 10,000-resample issuer-cluster bootstrap 95% CI `[0.0000, 0.0000]`).
2. **0 increase in incorrect releases / no unsupported claim:** Passed (`0` incorrect releases across all 7 arms).
3. **No regression in citation completeness or `AllEv@10`:** Passed (`16/16` citation complete; `AllEv@10` rose from `11/20` to `12/20` or `13/20`).
4. **Warm isolated retrieval p95 ≤ 1.25× `statement`:** Passed for `dense` (`0.82×`), `adaptive_no_rerank` (`0.93×`), and `hybrid_statement` (`1.08×`); failed for `adaptive` (`3.41×`), `hybrid_statement_rerank` (`17.29×`), and `statement_rerank` (`17.35×`).

### Rationale
The remaining 13 `ABSTAIN` and 31 `UNSUPPORTED` development cases are dominated by unmodeled financial disclosures/ratios (e.g., DPO, ROA, fixed-asset turnover, qualitative debt/liquidity questions), not retrieval misses on already-modeled metrics. Although `adaptive_no_rerank` (`0.93×` p95, `+1` `AllEv@10`) and `adaptive` (`3.41×` p95, `+2` `AllEv@10`, `84.5%` fewer MiniLM pairs than unconditional reranking) improved evidence-page coverage cleanly, neither converted into additional grounded answers on the frozen repaired stack. Retaining `statement` as the default while keeping all challengers executable and inspectable in `.\demo.ps1 -ResearchLab` preserves both serving speed and validation-split hygiene.

---

## 4. M4.1 Baseline Audit & Metric Corrections (2026-11-24)

An automated validation pass (`src/evaluation/replay_comparison.py`, `scripts/bench.py`) audited the `24c0963` vs `c0b50e4` comparison directly from versioned score and prediction receipts and corrected four measurement ambiguities:

1. **Returned-source baseline count (`15/60` → `19/60`, not `11` → `19`):** `24c0963` (`statement.score-public-v4.json`) had `groups.overall.all_gold_evidence_pages_present = 15 / 60`. The earlier `11` figure was an erroneous key lookup against a non-existent `groups.all` structure. `load_validated_score()` now enforces `groups.overall` and fails closed on missing keys.
2. **Evidence stages separated cleanly:**
   | Metric (60 dev cases) | `24c0963` (`statement`) | `c0b50e4` (`statement`) | `c0b50e4` (`adaptive_no_rerank`) | `c0b50e4` (`adaptive`) |
   |---|---:|---:|---:|---:|
   | **Retrieved pages (top-10 union across retriever calls)** | 8 / 18 invoked | 11 / 20 invoked | 12 / 20 invoked | 13 / 20 invoked |
   | **Returned sources (all gold pages present)** | 15 / 60 | 19 / 60 | 21 / 60 | 22 / 60 |
   | **Claim-linked sources (`SUPPORTED` claims only)** | 5 / 60 | **15 / 60** | **15 / 60** | **15 / 60** |
   | **Typed final-result numeric match (on `VERIFIED`)** | 3 / 8 | **14 / 16** | **14 / 16** | **14 / 16** |
   | **Requested-format adherence (on `VERIFIED`)** | 6 / 8 | **14 / 16** | **14 / 16** | **14 / 16** |
3. **Requested-format defects isolated from numeric correctness:** On `c0b50e4`, two `VERIFIED` ratio answers matched numerically but returned 2 decimal places when the question explicitly requested 1 decimal place (`03849` MGM Resorts: `7.87%` vs `7.9%`; `04302` Nike: `55.11%` vs `55.1%`). Both are targeted in M4.2 via single-stage final rounding.
4. **Writer-setting mismatch disclosed:** `24c0963` ran with `answer_model_id = openai/gpt-oss-120b` (`provider_limits` enabled, `1` LLM call), whereas `c0b50e4` ran with `answer_model_id = filingscope-deterministic-report-writer` (`0` LLM calls). `compare_versioned_runs()` now checks `answer_model_id`, `translation_model_id`, `provider_limits`, and `llm_calls_total` and flags unmatched writer settings explicitly. Future M4–M5 answer-stack comparisons must use matched writer settings on identical denominators.
