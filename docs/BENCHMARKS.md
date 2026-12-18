# FiSco Benchmarks (`c97344e`)

This page documents the frozen evaluation results for **FinanceBench SEC (150 questions)** and **Vietnam Filings VN80 (80 questions)** on pinned commit `c97344e63abb740f416348f5d42a150c5a587de2`.

All predictions were generated fresh for every case, frozen, and SHA-256 hashed prior to scoring. Gold answers and grader feedback were excluded from inference.

These runs predate PostgreSQL retrieval, FastAPI and subsequent changes to financial cell selection. They describe the recorded configurations. The two suites have not been rerun to measure the current architecture. The public FinanceBench questions and the internal VN80 questions use different graders, so the percentages cannot rank one market against the other.

---

## 1. Evaluation Setup & Frozen Graders

| Item | FinanceBench SEC (150) | Vietnam VN80 (80) |
|---|---|---|
| **Pinned Commit** | `c97344e63abb740f416348f5d42a150c5a587de2` | `c97344e63abb740f416348f5d42a150c5a587de2` |
| **Question Count & Splits** | **150** (`Dev60`: 60, `Val45`: 45, `Former Holdout45`: 45) | **80** (`Dev50`: 50, `Validation30`: 30; Sealed `Test30` unopened) |
| **Execution Route** | `answer_question` via `SpecialistResearchGraph` | Local `/api/research` (`vn_filings`, `language=vi`) |
| **Hosted Model Policy** | Optional Groq `openai/gpt-oss-120b` (`medium` reasoning, `$5.00` cap) | Deterministic-first with frozen R1–R4 fallback (`$0.50` cap) |
| **Primary Grader** | **Grounded V2** (`cccb8971d459a4c510a01fa691ea57e58939fa87381c8c00ebd5fa112ea0d38f`) | **VN80 Rubric** (`independent_adjudicator` + `visible_vn`) |
| **Secondary Grader** | **M6 Strict** (`dd429c0f1d77c1091a6ff9886fc6a3a199dd43a5542583dc4d9c7590aee6ef52`) | `shared_primary_metrics` (`NumericChecks`, `ClaimAdjudication`) |
| **Predictions SHA-256** | `2c51698702682b36c326ced5cdd523acf0c13295c44426dab75579a000350dbd` | `0726a3ffa9952bf5b5560f06c173111f1e6d05ae3081395049e237d61ba8de89` |

### Grader Definitions
- **FinanceBench Grounded V2:** Rule-based verifier checking numerical/qualitative equivalence against FinanceBench reference answers alongside cited filing page evidence.
- **FinanceBench M6 Strict:** Stricter legacy grader enforcing tighter string/number formatting and exact page-matching constraints.
- **VN80 Rubric (`independent_adjudicator` + `visible_vn`):** Checks entity, metric, fiscal period, currency/unit, scale, consolidation scope, formula calculation, PDF bounding-box reopening, cutoff compliance on negative traps, and rendered-answer consistency.
- **PASS vs. VERIFIED:** `VERIFIED` is the runtime's internal self-verification status (`148/150` SEC, `60/80` VN). `PASS` is the external post-freeze benchmark verdict (`139/150` SEC Grounded V2, `78/80` VN80 Rubric). Both are always reported separately.

---

## 2. FinanceBench SEC (150 Questions — Post-Tuning Full Run)

> **Holdout Disclosure:** `Dev60`, `Val45`, and `Former Holdout45` were all exposed during iterative development prior to `c97344e`. The **original immutable first-exposure Holdout45 score is preserved separately at 13 / 45 (28.89%)**. The `38 / 45 (84.44%)` figure below is a **post-tuning** evaluation on that same cohort.

### Split Results

| Cohort | Executed | Grounded V2 PASS | M6 Strict PASS | Internal `VERIFIED` | Groq Cases (Calls) | Groq Spend |
|---|---:|---:|---:|---:|---:|---:|
| **Dev60** | 60 / 60 | **58 / 60 (96.67%)** | 29 / 60 (48.33%) | 60 / 60 (100.0%) | 5 (5) | $0.024189 |
| **Val45** | 45 / 45 | **43 / 45 (95.56%)** | 14 / 45 (31.11%) | 45 / 45 (100.0%) | 6 (7) | $0.034514 |
| **Dev + Val (105)** | 105 / 105 | **101 / 105 (96.19%)** | 43 / 105 (40.95%) | 105 / 105 (100.0%) | 11 (12) | $0.058703 |
| **Former Holdout45 (post-tuning)** | 45 / 45 | **38 / 45 (84.44%)** | 11 / 45 (24.44%) | 43 / 45 (95.56%) | 8 (9) | $0.041561 |
| **Combined SEC 150** | **150 / 150** | **139 / 150 (92.67%)** | **54 / 150 (36.00%)** | **148 / 150 (98.67%)** | **19 (21)** | **$0.100264** |

### Grounded V2 Verdict & Subscore Breakdown (150)
- **Passes (139):** `grounded_exact = 74`, `grounded_rounding_or_format_equivalent = 18`, `grounded_qualitative_verified = 47`.
- **Non-passes (11):** `numeric_mismatch = 6`, `review_alternate_page = 4`, `polarity_mismatch = 1`.
- **Numeric V2 Subscore:** **92 / 98 (93.88%)**.
- **Qualitative V2 Subscore:** **47 / 48 (97.92%)**.
- **Task Completion (`task_complete`):** **147 / 150 (98.00%)**; **Zero tool/runtime errors:** **150 / 150 (100.0%)**.

### Evidence, Retrieval & Operations (SEC 150)
- **PDF citation reopening.** All 488 raw spans that reached the check reopened. One additional reference could not be resolved, so one of the 150 cases still had a citation failure.
- **Integrity checks.** Three cases carried flags. Two had incomplete answers, including the unresolved citation case, and one had an incomplete ranking universe. A completed runtime call can still leave a question unresolved.
- **Cited Gold-Page Coverage (separate from ranked retrieval):** `any_gold_page_in_citations = 148/150 (98.67%)`, `all_gold_pages_in_citations = 146/150 (97.33%)`.
- **Ranked retrieval.** The [scoring script](../scripts/run_sec150_fresh_eval.py) walks ranked hits in call order and keeps the first occurrence of each document and page pair. The 53 questions with ranked calls supply the denominator. Final citations are checked separately.

  | Reference pages found | First 5 pages | First 10 pages | First 20 pages |
  |---|---:|---:|---:|
  | At least one | 6/53 | 13/53 | 21/53 |
  | All | 4/53 | 12/53 | 19/53 |

- **Unmeasured ranking.** The other 97 predictions recorded no ranked calls. Their `execution_trace.executed_reader` values were `financial_operation_engine` (52), `sec_disclosure_reader` (33) and `specialist_research_graph` (12). The scorecard groups these under `unmeasured_direct_path_cases`. That field counts missing rankings across multiple routes, including RESEARCH.
- **Model use.** 131/150 requests recorded zero LLM calls, including 34 of the 53 with ranked retrieval. The remaining 19 requests made 21 calls. Search and generation are separate decisions.
- **End-to-End Latency:**
  - All (`n=150`): `p50 = 34.91 ms`, `p95 = 5,988.79 ms`
  - Local-only (`n=131`): `p50 = 29.24 ms`, `p95 = 320.94 ms`
  - Groq-assisted (`n=19`): `p50 = 5,645.65 ms`, `p95 = 7,836.54 ms`
- **Cost per Query:** **$0.000668 / query** across all 150 cases (**$0.005277 / query** across the 19 Groq-assisted cases).

---

### Worked check on the cash conversion cycle

FinanceBench case `financebench_id_04103` specifies a purchases-based denominator for General Mills' FY2019 days payable outstanding (DPO). The [10-K](https://d18rn0p25nwr6d.cloudfront.net/CIK-0000040704/0fd13703-8eed-4b60-b46c-b2b3199887dc.pdf) shows cost of sales on PDF page 53 and the balance sheet inputs on page 55. All amounts below are USD millions.

- Average accounts payable = (2,746.2 + 2,854.1) / 2 = 2,800.15.
- Estimated purchases = cost of sales + closing inventory − opening inventory = 11,108.4 + 1,559.3 − 1,642.2 = 11,025.5.
- DPO = 365 × 2,800.15 / 11,025.5 = **92.70 days**.

With the recorded inventory and receivable days, the cash conversion cycle is **52.60 + 36.40 − 92.70 = −3.70 days**. Using cost of sales alone would change the definition requested in this case.

## 3. Vietnam Filings VN80 (80 Questions)

### Split Results

| Cohort | Executed | VN80 Rubric PASS | Internal `VERIFIED` | Internal `PARTIAL` | `ABSTAIN` / `UNSUPPORTED` | Groq Calls / Spend |
|---|---:|---:|---:|---:|---:|---:|
| **Dev50** | 50 / 50 | **48 / 50 (96.00%)** | 44 / 50 | 0 / 50 | 6 / 50 | 0 / $0.00 |
| **Validation30** | 30 / 30 | **30 / 30 (100.00%)** | 16 / 30 | 8 / 30 | 6 / 30 | 0 / $0.00 |
| **Combined VN80** | **80 / 80** | **78 / 80 (97.50%)** | **60 / 80** | **8 / 80** | **12 / 80** | **0 / $0.00** |

*Note: Vietnamese `Sealed Test30` remains unopened.*

### Rule-Based Financial & Evidence Metrics (VN80)
- **By Question Type:** `numeric = 40/42`, `ratio = 11/11`, `comparison = 5/5`, `variance_explain = 8/8`, `narrative = 2/2`, `trap (cutoff/insufficient) = 12/12`.
- **Financial Dimensions (`NumericChecks`):**
  - `values`: **64 / 66 (96.97%)**
  - `company`: **66 / 66 (100.0%)**
  - `metric`: **66 / 66 (100.0%)**
  - `period`: **66 / 66 (100.0%)**
  - `currency`: **66 / 66 (100.0%)**
  - `scale`: **66 / 66 (100.0%)**
  - `reporting_basis`: **66 / 66 (100.0%)**
  - `calculation`: **24 / 24 (100.0%)**
- **Primary & Safety Metrics:**
  - `grounded_exact_accuracy`: **66 / 68 (97.06%)**
  - `claim_faithfulness` (rule-based adjudicator): **66 / 68 (97.06%)**
  - `citation_support_precision`: **98 / 98 (100.0%)**
  - `pdf_span_reopening`: **106 / 106 (100.0%)**
  - `answer_coverage`: **68 / 80 (85.00%)** (12 negative traps)
  - `correct_abstention`: **12 / 12 (100.0%)**; `false_abstention`: **0 / 68 (0.00%)**
  - `incorrect_or_unsupported_release_risk`: **2 / 68 (2.94%)** (both are frozen `visible_vn.py` formatting/quote-regex mismatches on `CORP_FPT_HR24` and `BANK_VCB_HR24`, where the underlying extracted values `54,687` and `38M VND/month` and PDF citations are exact)
- **Ranked retrieval** was unmeasured for all 80 cases because the endpoint did not expose ranked chunks. No top-k score is available.
- **Latency & Cost:** All 80 cases executed locally (`0` Groq calls, **`$0.00 / query`**) with `p50 = 2.27 ms` and `p95 = 519.25 ms`.

---

## 4. Limitations & Unmeasured Metrics

1. **RAGAS Not Run on `c97344e`:** RAGAS (`Faithfulness`, `Answer Relevancy`, `Context Precision`, `Context Recall`) was intentionally **not** executed on commit `c97344e` and is **UNMEASURED** for this checkpoint.
2. **Custom Metrics vs. External Benchmarks:** `Grounded V2`, `M6 Strict`, `VN80 Rubric`, and `claim_faithfulness` are FiSco's deterministic/rule-based evaluation harnesses. They must not be presented as official FinanceBench leaderboard scores or RAGAS LLM-judge scores.
3. **Post-Tuning Exposure:** SEC `139/150` reflects post-tuning evaluation on exposed cohorts (`Dev60`, `Val45`, `Former Holdout45`); original Holdout45 first-exposure remains `13/45`.
4. **Remaining Disagreements:** Of the 11 SEC Grounded V2 non-passes, several reflect benchmark reference disagreements (e.g., `00283` Pfizer `$70M` vs. reference `700/9 = $77.78M`, `00585` Boeing effective tax rate sign convention, `02419` Pfizer Upjohn spin-off completed in 2020) or valid alternate citation pages (`00215`, `00517`, `02024`).
