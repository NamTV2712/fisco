# FiSco benchmarks

[Back to the README](../README.md#evaluation-and-benchmarks) · [Unseen60](#one-shot-unseen-evaluation-unseen60) · [FinanceBench](#financebench-sec) · [Vietnam](#vietnam-vn80) · [Retrieval](#retrieval-and-reranking) · [RAG evaluation](#rag-evaluation) · [Ablations](#ablation-results) · [Performance](#latency-and-load-tests)

## FinanceBench SEC

The 20 December 2026 rerun at [`c3d3e76`](https://github.com/NamTV2712/fisco/commit/c3d3e763e250076ba1fef3f9ad52d19d5cad4d5c) scored **140/150 (93.33%)** with PostgreSQL 17, pgvector and full-text search. The [aggregate scorecard](scorecards/sec150-postgres-c3d3e76.json) records the candidate commit, frozen prediction hash, grading results and timings. The question roster and both graders match the earlier runs.

**All 150 public questions had been seen during development.** The original holdout scored **13/45 (28.89%)** on first exposure. The following post-tuning results use FiSco's project graders. Grounded V2 checks the answer and its cited evidence. M6 Strict applies tighter formatting and page-matching rules.

| Cohort | Grounded V2 | M6 Strict | Runtime `VERIFIED` | Groq calls |
|---|---:|---:|---:|---:|
| Dev60 | 58/60 | 29/60 | 60/60 | 2 |
| Validation45 | 43/45 | 14/45 | 45/45 | 3 |
| Former Holdout45 | 39/45 | 12/45 | 45/45 | 2 |
| **All questions** | **140/150** | **55/150** | **150/150** | **7** |

PostgreSQL now returns physical statement candidates, makes scoped filing chunks available for recovery and preserves reporting periods in ranked results. Recovered PDF covers can cite ledger evidence even when no indexed chunk exists. The rerun retained all 121 previous PostgreSQL passes and recovered 19 more. Its Grounded V2 pass/fail decisions matched the earlier file-backed run on all 150 questions. The answer text matched on 148.

| PostgreSQL measure | Earlier · `fe8f2e4` | Rerun · `c3d3e76` |
|---|---:|---:|
| Grounded V2 | 121/150 | 140/150 |
| M6 Strict | 36/150 | 55/150 |
| Checked citation spans reopened | 417/467 | 490/490 |
| Questions with citation failures | 6 | 1 |
| Groq calls | 46 | 7 |
| Inference cost | $0.193025 | $0.033029 |
| Per-question p50 | 107.12 ms | 102.45 ms |
| Per-question p95 | 13,338.59 ms | 1,013.64 ms |

In the rerun, 143/150 questions (95.3%) required no LLM call. Grounded V2 accepted 136/143 (95.1%) of those answers and 4/7 of the answers that used Groq. These counts group frozen judgments by recorded LLM calls. The runtime selected which questions needed assistance, so the two groups differ in difficulty.

Grounded V2 accepted 74 exact numeric answers, 19 rounding or formatting equivalents and 47 qualitative answers. Six numeric mismatches, three alternate citation pages and one polarity mismatch account for the ten non-passes. The runtime flagged two integrity issues, an unresolved citation on `04854` and an incomplete ranking universe on `00859`. The unresolved reference was outside the 490 checked spans.

The rerun completed all 65 ranked searches across 41 questions. At least one reference page appeared in the first 5, 10 and 20 distinct pages for **4/41**, **9/41** and **16/41** questions respectively. The other 109 questions had no ranked lists. Benchmark latencies cover individual questions. The load tests below use the earlier revision. The updated RAG evaluation uses the rerun’s SEC predictions.

### Worked check on the cash conversion cycle

FinanceBench case `financebench_id_04103` specifies a purchases-based denominator for General Mills' FY2019 days payable outstanding (DPO). The [10-K](https://d18rn0p25nwr6d.cloudfront.net/CIK-0000040704/0fd13703-8eed-4b60-b46c-b2b3199887dc.pdf) shows cost of sales on PDF page 53 and the balance sheet inputs on page 55. All amounts below are USD millions.

- Average accounts payable = (2,746.2 + 2,854.1) / 2 = 2,800.15.
- Estimated purchases = cost of sales + closing inventory − opening inventory = 11,108.4 + 1,559.3 − 1,642.2 = 11,025.5.
- DPO = 365 × 2,800.15 / 11,025.5 = **92.70 days**.

With the recorded inventory and receivable days, the cash conversion cycle is **52.60 + 36.40 − 92.70 = −3.70 days**. Using cost of sales alone would change the definition requested in this case.

## Vietnam VN80

The VN80 reference run used [`fe8f2e4`](https://github.com/NamTV2712/fisco/commit/fe8f2e469f3214e7b862ed0710a15b99b09886e2). The independent VN80 adjudicator (`fisco-independent-adjudicator-v2`) checks the company, metric, period, currency, scale, reporting basis, calculation, PDF evidence and whether the question should be answered. The [split manifest](VN_EVAL_SPLIT_MANIFEST.json) reserves six other issuers for a future blind test. VN80 excludes them.

| Cohort | Passed | `VERIFIED` | `PARTIAL` | `ABSTAIN` or `UNSUPPORTED` |
|---|---:|---:|---:|---:|
| Dev50 | 48/50 | 44 | 0 | 6 |
| Validation30 | 30/30 | 16 | 8 | 6 |
| **VN80** | **78/80** | **60** | **8** | **12** |

FiSco passed 40/42 numeric questions, 11/11 ratios, 5/5 comparisons, 8/8 variance explanations and 2/2 narrative questions. It correctly abstained on 12/12 unanswerable questions and withheld none of the 68 answerable ones.

| Measure | Result |
|---|---:|
| Grounded exact answers | 66/68 |
| Rule-based claim faithfulness | 66/68 |
| Incorrect or unsupported releases | 2/68 |
| Numeric values | 64/66 |
| Company, metric, period, currency, scale and reporting basis | 66/66 each |
| Calculations | 24/24 |
| Expected operands | 10/10 |
| All reference pages cited | 68/68 |
| Citation support precision | 98/98 |
| Checked PDF spans reopened | 106/106 |

The two numeric misses were `CORP_FPT_HR24` and `BANK_VCB_HR24`. Both count as failures under the frozen rubric.

## Earlier retrieval comparison

The 20 December 2026 evaluation used [`fe8f2e4`](https://github.com/NamTV2712/fisco/commit/fe8f2e469f3214e7b862ed0710a15b99b09886e2). Two runs covered the **same 150 public FinanceBench questions**. A third covered **80 internal Vietnam questions**. Each project grader scored frozen predictions. The suites use different rubrics, so their percentages do not support a comparison between markets.

| Run | Primary grader | Passed | Answers released | Runtime `VERIFIED` |
|---|---|---:|---:|---:|
| FinanceBench · PostgreSQL 17 + pgvector | Grounded V2 | **121/150 (80.67%)** | 142/150 | 129/150 |
| FinanceBench · file-backed | Grounded V2 | **140/150 (93.33%)** | 150/150 | 150/150 |
| Vietnam · PostgreSQL 17 | VN80 rubric | **78/80 (97.50%)** | 68/80 | 60/80 |

A released answer can be partial. The runtime assigns `VERIFIED` before grading. For example, the file-backed run marked every answer as verified, but Grounded V2 rejected ten. The VN80 rubric also credits correct abstentions.

### Earlier SEC scores

**All 150 questions had been seen during development.** The original holdout scored **13/45 (28.89%)** on first exposure. Both runs below are post-tuning evaluations using FiSco's own graders. Grounded V2 checks the answer against the reference and cited filing evidence. M6 Strict applies tighter formatting and page-matching rules.

| Cohort | PostgreSQL · Grounded V2 | File-backed · Grounded V2 | PostgreSQL · M6 Strict | File-backed · M6 Strict |
|---|---:|---:|---:|---:|
| Dev60 | 41/60 | 58/60 | 13/60 | 29/60 |
| Validation45 | 43/45 | 43/45 | 14/45 | 14/45 |
| Former Holdout45 | 37/45 | 39/45 | 9/45 | 11/45 |
| **All questions** | **121/150** | **140/150** | **36/150** | **54/150** |

The file-backed run passed 19 questions that the PostgreSQL run missed, including 17 in Dev60 and two in the former holdout. Every question that passed with PostgreSQL also passed with file-backed retrieval. The runs differed in model use as well as retrieval, so the gap cannot be attributed to the database alone.

| Grounded V2 verdict | PostgreSQL | File-backed |
|---|---:|---:|
| Exact numeric match | 66 | 74 |
| Equivalent after rounding or formatting | 13 | 19 |
| Verified qualitative answer | 42 | 47 |
| Numeric mismatch | 10 | 6 |
| Alternate page requiring review | 10 | 3 |
| Polarity mismatch | 1 | 1 |
| Answer withheld | 8 | 0 |

Among verdicts classified as numeric, **79/89** passed with PostgreSQL and **93/99** with file-backed retrieval. The qualitative figures were **42/43** and **47/48**. These subsets exclude withheld answers and alternate pages requiring review.

### Answer quality and evidence

| Measure | PostgreSQL | File-backed |
|---|---:|---:|
| Grounded V2 · domain-relevant | 44/50 | 46/50 |
| Grounded V2 · metrics-generated | 44/50 | 50/50 |
| Grounded V2 · novel-generated | 33/50 | 44/50 |
| Calculations passing | 78/86 | 88/96 |
| Multi-step questions passing | 36/40 | 36/40 |
| Released answers failing Grounded V2 | 21/142 | 10/150 |
| At least one reference page cited | 140/150 | 149/150 |
| All reference pages cited | 137/150 | 147/150 |
| Citation support precision | 364/467 | 459/492 |
| Checked PDF spans reopened | 417/467 | 492/492 |
| Questions with citation failures | 6/150 | 1/150 |

Reopening confirms that a cited span can be located. Support checks ask whether the evidence backs the answer. The reopening denominator excludes unresolved references. One question in each run had unresolved references, four with PostgreSQL and one with file-backed retrieval.

## Retrieval and reranking

At `fe8f2e4`, ranked search ran on **53/150** SEC questions with PostgreSQL and **41/150** with file-backed retrieval. The other questions had no ranked lists. The [page scoring procedure](../scripts/run_sec150_fresh_eval.py) keeps the first occurrence of each document and page pair in call order. A hit means at least one reference page appeared in the first *k* distinct pages. Final citations can also come from other readers.

| SEC ranking measure | PostgreSQL · 53 questions | File-backed · 41 questions |
|---|---:|---:|
| Hits at 1 / 3 / 5 | 2 / 7 / 9 | 0 / 3 / 4 |
| Hits at 10 / 20 | 16 / 28 | 9 / 16 |
| All reference pages at 10 / 20 | 16 / 26 | 9 / 15 |
| Precision@10 | 0.0302 | 0.0220 |
| Recall@10 | 0.3019 | 0.2195 |
| Recall@20 | 0.5094 | 0.3780 |
| MRR@20 | 0.1194 | 0.0640 |
| MAP@20 | 0.1183 | 0.0633 |
| nDCG@10 | 0.1501 | 0.0909 |

The two subsets differ. VN80 recorded four narrative search calls, too few to report a suite-wide ranking score.

### Offline reranking experiment

A separate CPU replay used `cross-encoder/ms-marco-MiniLM-L-6-v2` on up to 20 candidates per ranked question. Each row compares the same candidate pool before and after reranking.

| Pool | Hits@10 | nDCG@10 | MRR@20 | Reranking p50 / p95 |
|---|---:|---:|---:|---:|
| PostgreSQL · 894 pairs | 16/53 → 18/53 | 0.1501 → 0.1373 | 0.1194 → 0.0978 | 688 / 898 ms |
| File-backed · 526 pairs | 9/41 → 11/41 | 0.0909 → 0.0991 | 0.0640 → 0.0639 | 411 / 883 ms |

Reranking brought a reference page into the top ten for two more questions in each run. The PostgreSQL pool also lost two hits in the top five. The experiment measured ranking only.

## RAG evaluation

FiSco's [custom evaluator](../src/evaluation/ragas_eval.py) uses Groq `openai/gpt-oss-120b` with medium reasoning effort. Answer relevancy also uses `sentence-transformers/all-MiniLM-L6-v2` to compare the original question with questions generated from the answer. These are RAGAS-inspired diagnostics. The separate official RAGAS pilot covered only eight cases.

The 21 December 2026 evaluation used the frozen PostgreSQL 17 predictions from SEC150 (`c3d3e76`) and VN80 (`fe8f2e4`). The [aggregate results](scorecards/pg17-ablation-55b8de9.json) include the denominators and invalid judgments.

| Suite | Released / total | Context precision | Context recall | Faithfulness | Answer relevancy |
|---|---:|---:|---:|---:|---:|
| FinanceBench | 150/150 | 94.69% | 94.87% | 89.26% | 70.16% |
| Vietnam | 68/80 | 99.17% | 94.69% | 71.11% | 20.15% |
| **Combined** | **218/230** | **96.25%** | **94.80%** | **83.60%** | **54.56%** |

- **Context precision and recall** cover all 230 questions. The evaluator sees the evidence supplied to it, which can include cited pages and financial table cells. Ranked page metrics above cover only queries with ranked lists.
- **Faithfulness and answer relevancy** cover 218 released answers. The VN80 grader expected ten abstentions and two unsupported requests for investment advice. All twelve were correctly withheld.
- **Faithfulness** averages each answer’s fraction of supported statements. The evaluator discarded 17 invalid statement judgments across three answers (two judgments on SEC150 and 15 on VN80). All three retained valid judgments. Excluding those answers entirely gives 83.72% on 215 answers as a sensitivity check.
- **Cost.** The original evaluation used 798 cache hits and 107 fresh Groq calls ($0.081489). A subsequent cache-only replay reproduced all 230 per-question records with zero fresh calls. Generation costs are separate.

The earlier `fe8f2e4` evaluation used 880 calls ($0.527536). It scored 92.55% context precision and 91.33% context recall on 230 questions, plus 83.04% faithfulness and 53.72% relevancy on 210 released answers. The answer sets differ between runs.

## Ablation results

The [PostgreSQL 17 study](ABLATION_STUDY.md#postgresql-17-ablation-study) compares variants on matched question IDs. It separates the independent VN80 rubric from SEC Grounded V2. The change from 121 to 140 SEC passes above spans multiple code changes.

| Experiment | Observed result |
|---|---|
| SEC retrieval | Hybrid and dense-only each passed 140/150. Full-text alone passed 130/150, a gap of 6.67 percentage points. |
| SEC cross-encoder | On the reranker run’s 41 ranked questions, MRR@20 rose from 0.0803 to 0.0898. The final pass count stayed at 140/150. |
| SEC routing | Adaptive routing passed 140/150, fixed RESEARCH 139/150 and fixed FAST 137/150. One fixed FAST regression coincided with a provider error. |
| SEC verification | On 148 measured pairs, the reference passed 140 and the offline bypass passed 139. Two cache misses were excluded. |
| Vietnam retrieval | Adding note tables and narrative search to statements raised the pass count from 75 to 78 out of 80. |

The [study](ABLATION_STUDY.md#vietnam-vn80) also reports an offline simulation that rewrote final VN80 statuses. Its 58/80 score cannot establish the effect of disabling runtime verification.

## Latency and load tests

The following timings and load tests apply to `fe8f2e4`. See the [newer PostgreSQL run](#financebench-sec) for updated SEC latency. Groq costs cover inference across each run. The custom four-metric evaluation cost an additional $0.527536 for 880 calls.

| Run | p50 | p95 | p99 | Questions using Groq | Calls | Groq cost |
|---|---:|---:|---:|---:|---:|---:|
| SEC · PostgreSQL | 107.12 ms | 13,338.59 ms | 29,624.68 ms | 34/150 | 46 | $0.193025 |
| SEC · file-backed | 44.12 ms | 1,111.81 ms | 7,356.25 ms | 7/150 | 7 | $0.032081 |
| VN80 · PostgreSQL | 30.33 ms | 1,585.45 ms | 19,534.97 ms | 0/80 | 0 | $0.00 |

For SEC with PostgreSQL, median latency was **55.84 ms** for 116 questions without model calls and **6,655.21 ms** for the 34 that used Groq. The 106 ranked retrieval calls had a median of 104.51 ms. VN80 recorded 111 PDF cache hits and zero misses.

### FastAPI concurrency

A separate FastAPI and Uvicorn load test used the PostgreSQL 17 Vietnam extraction cache with the rate limit set to 10,000 requests per minute. Only the single-client test completed without errors.

| Concurrent clients | 1 | 4 | 8 | 16 | 20 |
|---|---:|---:|---:|---:|---:|
| Successful requests / attempted | 20/20 | 1/40 | 3/64 | 5/80 | 5/100 |

The single-client run measured 35.65 successful requests per second and 47.86 ms p95 latency. The high failure rates at higher concurrency prevent extrapolation to multi-user capacity.

## One-shot unseen evaluation (Unseen60)

To separate post-tuning regression results from genuine unseen generalization, FiSco was evaluated **one-shot** on the frozen [`acc88cf`](https://github.com/NamTV2712/fisco/commit/acc88cfd81f3f918740ba9fb0ba738971a481352) runtime across **60 newly authored unseen questions** (30 US SEC + 30 Vietnam HOSE). No code or prompts were modified during or after the run. The aggregate receipt is published at [unseen-60-acc88cf.json](scorecards/unseen-60-acc88cf.json).

- **Split composition (80% out-of-corpus / 20% in-corpus):**
  - **US SEC Out-of-Corpus (24 questions):** 6 S&P 500 issuers strictly disjoint from FinanceBench's 32 companies (`AAPL`, `NVDA`, `GOOGL`, `META`, `V`, `ORCL`), evaluated live via `LiveSecService` against official SEC EDGAR Company Facts and 10-K filings.
  - **US SEC In-Corpus (6 questions):** 6 brand-new queries on `DEV_PACK` issuers (`MSFT`, `NKE`, `PEP`, `MMM`) with zero overlap with FinanceBench 150.
  - **Vietnam Out-of-Corpus (24 questions):** 6 HOSE issuers strictly disjoint from both the 15 VN80 Dev/Val issuers and the 6 reserved blind-test issuers (`POW`, `GMD`, `PLX`, `VHM`, `STB`, `HDB`), evaluated on official audited FY2025 consolidated HOSE PDFs (including 5 scanned PDFs processed locally with PaddleOCR v5) with ground-truth values independently verified against the source pages.
  - **Vietnam In-Corpus (6 questions):** 6 brand-new queries on existing VN80 issuers (`FPT`, `DGC`, `VNM`, `MWG`, `HPG`) with zero overlap with VN80.
  - **Reserved blind test untouched:** The 6 issuers in [VN_EVAL_SPLIT_MANIFEST.json](VN_EVAL_SPLIT_MANIFEST.json) (`CTG`, `FRT`, `REE`, `SAB`, `VND`, `VPB`) were not accessed or evaluated.

| Measure | US SEC Unseen30 | Vietnam VN Unseen30 | Combined Unseen60 |
|---|---:|---:|---:|
| Overall pass rate | **21/30 (70.00%)** | **24/30 (80.00%)** | **45/60 (75.00%)** |
| Out-of-corpus (unseen issuers) | 18/24 (75.00%) | 18/24 (75.00%) | **36/48 (75.00%)** |
| In-corpus (unseen queries) | 3/6 (50.00%) | 6/6 (100.00%) | **9/12 (75.00%)** |
| Answerable numerical / analytical accuracy (total) | 16/24 (66.67%) | 18/24 (75.00%) | **34/48 (70.83%)** |
| Precision on released answerable responses | 16/18 (88.89%) | 18/18 (100.00%) | **34/36 (94.44%)** |
| Unanswerable / adversarial traps blocked | 5/6 (83.33%) | 6/6 (100.00%) | **11/12 (91.67%)** |
| False `VERIFIED` releases | **0/16 (0.00%)** | **0/18 (0.00%)** | **0/34 (0.00%)** |
| Official source citation coverage (released) | 18/18 (100%) | 18/18 (100%) | **36/36 (100%)** |
| Zero-LLM / deterministic resolution | 25/30 (83.33%) | 30/30 (100.00%) | **55/60 (91.67%)** |
| Hosted Groq calls / spend | 8 / $0.023915 | 0 / $0.00 | **8 / $0.023915** |

### Failure taxonomy (15 non-passes, 0 false `VERIFIED`)

- **US SEC (9 non-passes: 6 `ABSTAIN`, 3 `PARTIAL`):**
  - **4 `ABSTAIN`** (`SEC_OOC_07`, `08`, `13`, `18`): A comma in `"Meta Platforms, Inc."` caused registrant extraction to isolate `"Inc"` and abstain on ambiguity.
  - **2 `ABSTAIN`** (`SEC_OOC_17`, `19`): Multi-year FY2025 → FY2026 YoY growth pairing missed the FY2026 live XBRL operand and abstained.
  - **2 `PARTIAL`** (`SEC_INC_27`, `28`): In-corpus graph returned verified raw dollar components rather than computing the gross margin percentage.
  - **1 `PARTIAL`** (`SEC_INC_30`): In-corpus investment-advice trap returned partial market-cap facts instead of an explicit `UNSUPPORTED` refusal.
- **Vietnam (6 non-passes: 6 `ABSTAIN`):**
  - **4 `ABSTAIN`** (`VN_OOC_01`, `02`, `11`, `17`): `POW`'s FY2025 PDF carries a corrupted pre-embedded OCR text layer that bypassed PaddleOCR fallback; the fail-closed gate abstained safely.
  - **2 `ABSTAIN`** (`VN_OOC_16`, `19`): `STB`'s B03/TCTD-HN income statement splits across PDF pages 10 and 11 (line XIII net income appears on page 11); cross-page continuation was not merged and abstained safely.

## Earlier pilot results

The [M38 pilot handoff](scorecards/m38_pilot_candidate_handoff.md) separates measured runs from projected scores. The six-issuer onboarding exercise used synthetic fixtures. Independent analyst timing remained unmeasured. Two scorers evaluated the same FinRank predictions and reported 0/43 and 11/43. The separate M37 ablation recorded `promotion_gate_passed: false`.

## Run identifiers

<details>
<summary>Frozen prediction and grader hashes (SHA-256)</summary>

| Artifact | SHA-256 |
|---|---|
| SEC predictions · PostgreSQL · `c3d3e76` | `c0f6e7d3466f31a94598eadd1c56776a4f43f98cdb79f7f44e98bfd762cce88d` |
| SEC predictions · PostgreSQL · `fe8f2e4` | `5e3e4e53a167e0953e1e34b1aa4a19ee3048a1c10fef2f4509c6880ca20025af` |
| SEC predictions · file-backed | `ff2b998d31b43949bdb714d9b081b9030b451d3a8280ea653485765f04596453` |
| VN80 predictions · PostgreSQL | `43033814da605bfc8da64f5df864f4c86153115a26983d5161522a6284a81830` |
| SEC question roster | `e1ef761b675e3b7d955f5fb6d814e6d8f02e58223c1437e1671089b01c4b1924` |
| Grounded V2 | `cccb8971d459a4c510a01fa691ea57e58939fa87381c8c00ebd5fa112ea0d38f` |
| M6 Strict | `dd429c0f1d77c1091a6ff9886fc6a3a199dd43a5542583dc4d9c7590aee6ef52` |

</details>

[Earlier scorecard for `c97344e`](https://github.com/NamTV2712/fisco/blob/fe8f2e469f3214e7b862ed0710a15b99b09886e2/docs/BENCHMARKS.md) · [Milestone history](MILESTONE_HISTORY.md)
