# Astra Follow-up — FilingScope Answer Quality and Evaluation Audit

**Date:** 2026-11-23
**Purpose:** Record completed fixes, a fresh FinanceBench development replay, and newly verified issues that need a technical decision.
**Prior retrieval diagnosis:** [Hybrid, Cross-Encoder, and route attribution](ASTRA_REVIEW_HYBRID_RERANK_DIAGNOSIS_2026-11-23.md).

> **Update 2026-11-24:** The paired answer-level run and geographic-scope
> overrelease fix are recorded in
> [ASTRA_REVIEW_ANSWER_LEVEL_HYBRID_RERANK_2026-11-24.md](ASTRA_REVIEW_ANSWER_LEVEL_HYBRID_RERANK_2026-11-24.md).
> This document preserves the evidence available on 2026-11-23; statements
> below that no answer-level policy comparison had run are historical.

## Executive summary

Three changes are now on `main`:

| Commit | Change |
|---|---|
| `5f782ec` | Preserve explicit requested currency scale and format deterministic financial facts and absolute differences in that scale. |
| `0f83094` | Fix FinanceBench public citation-page scoring, converting one-based user-facing PDF page numbers to zero-based physical page indices. Bump scorer schema to v2. |
| `4eec431` | Add `requested_unit_numeric_exact` as a supplementary FinanceBench metric while retaining the historical numeric exact metric unchanged. Bump scorer schema to v3. |

A fresh 60-question FinanceBench development replay used `statement`, the Groq model `openai/gpt-oss-120b`, and the D8 shared runtime. Status and coverage did not improve from the earlier answer baseline: 10 `VERIFIED`, 17 `ABSTAIN`, 33 `UNSUPPORTED`; answer coverage **10/60**; legacy numeric exact **0/39**, including **0/8** released numeric cases. The supplementary requested-unit metric is **2/39**, including **2/8** released numeric cases. It is a deterministic value comparison, not blinded answer-quality adjudication.

The replay fixed the observed Netflix unit rendering: **USD 5,466.312 million** from a source row of **USD 5,466,312 thousand**. FinanceBench gold is `$5466.00`, so that case remains numerically unequal under both exact metrics. By contrast, Nike FY2019 and Costco FY2021 answers now match their public gold values in the question's requested display scale, but the legacy metric marks both unequal because it treats the gold's omitted scale as base currency.

The page scorer had a separate one-page offset bug. Correcting it changed the same prediction file's average final-source gold-page recall from **0.0583** to **0.2750**, and full gold-page coverage from **3/60** to **16/60**. The old page metric should not be used.

The current Nomic embedding setup also has an unpinned remote-code dependency: the pinned model config references custom code in a second Hub repository, and the runtime enables `trust_remote_code=True` without a separate `code_revision`. The smoke run resolved that code from `main` at commit `7710840340a098cfb869c4f65e87cf2b1b70caca`. This is a reproducibility and cold-start issue, not evidence of malicious code or of a retrieval-quality regression.

**Keep `statement` as the release default.** Do not claim that Hybrid or Cross-Encoder improves answer quality. Keep PFGC final acceptance sealed. Astra should decide the model-code pin and gold-precision policy before a paired answer-policy evaluation is treated as a reproducible promotion experiment.

## Scope and safety

- Prediction and scoring used only the public FinanceBench development split (60 questions, 11 issuers) and its public labels after prediction completed.
- No PFGC final questions, gold labels, rubric, predictions, or scores were opened or used.
- No local Qwen model was loaded or called. The one Groq provider call in the 60-question replay used `openai/gpt-oss-120b`; the rest of the answers were deterministic.
- The prediction receipt recorded `source_revision=5f782ec`, the dirty/untracked-aware source fingerprint, workspace hash, question hash, model ID, provider limits, and the `statement` policy.

## Completed fixes

### Requested display scale

`QuestionRequirements` now carries an optional `requested_scale` for explicit thousand, million, or billion requests. Requirement extraction recognizes forms such as “in USD millions”. Deterministic fact and absolute-difference rendering converts normalized `Decimal` values to that scale and includes the unit. If no display scale is requested, serialized requirements and answers retain the existing behavior.

The public Netflix regression now renders:

> Netflix reported current liabilities of USD 5,466.312 million for FY2017. [Source 1]

The result is `VERIFIED`, cites displayed PDF page 45, and its source record reports `5,466,312` with original scale `thousands`. This one-case smoke took the D8 `FAST` route, used one Financial tables tool call, and made no Groq call.

### FinanceBench page scoring

PDF ingestion stores zero-based physical page indices. The public response converts those indices to one-based PDF pages for people and links. FinanceBench gold stores zero-based `evidence_page_num`. The old public scorer compared these two representations directly.

`score-public` now subtracts one from valid public source pages before matching the zero-based gold indices. The corrected behavior is covered by `test_public_source_pages_are_normalized_to_zero_based_physical_indices`. New receipts use schema `filingscope-financebench-public-replay-v2` or later; the v1 page recall is invalid.

### Supplementary requested-unit metric

The historical `legacy_numeric_exact` metric remains unchanged for comparability. New schema v3 receipts also include `requested_unit_numeric_exact`: when gold omits a display scale, it uses the explicit scale and currency in the question; explicit units in the answer are still normalized to base units. It does not apply rounding tolerance, assess citations, verify operations, or substitute for human judgments.

This distinction is demonstrated by two cases:

| Case | Question / answer | Legacy exact | Requested-unit exact | Interpretation |
|---|---|---:|---:|---|
| `financebench_id_04209` | Costco FY2021 total assets, requested USD millions; answer `USD 59,268 million`; gold `$59268.00` | False | True | Same requested display amount; the legacy parser treats the gold's omitted unit as base USD. |
| `financebench_id_03282` | Netflix FY2017 current liabilities, requested USD millions; answer `USD 5,466.312 million`; gold `$5466.00` | False | False | The public gold and the filing-derived amount differ by 0.312 million. This requires gold-precision adjudication, not a silent answer-rounding rule. |

The supplementary metric is intentionally not a promotion gate yet. Astra should decide how the project handles rounded or imprecise public gold and whether to retain this metric as the typed numeric report for later runs.

## Fresh FinanceBench development replay

| Item | Value |
|---|---|
| Dataset | Frozen public development split, 60 English questions, 11 issuers |
| Runtime | D8 shared `answer_question`, `statement` retrieval policy |
| Answer model | Groq `openai/gpt-oss-120b` |
| Provider use | 1 call; 451 input tokens; 171 output tokens |
| Status | 10 `VERIFIED`, 17 `ABSTAIN`, 33 `UNSUPPORTED` |
| Answer coverage | 10/60 (**16.7%**) |
| Legacy numeric exact | 0/39 overall; 0/8 among released numeric cases |
| Requested-unit numeric exact | 2/39 overall; 2/8 among released numeric cases |
| Corrected source-page score | Average recall **0.2750**; all annotated gold pages present on **16/60** cases |
| Per-question latency | p50 **6.883 ms**; p95 **561.74 ms** (does not include first model download/load) |
| Full `financebench-public-replay-v3` result | `score-public-v3.json`, SHA-256 `1af8593f8dee383c001b8dc1e643b8a20178d151a2252136fccfca073c715df6` |
| Prediction receipt | `statement-groq120b.jsonl`, SHA-256 `9eaaa157bb822fdae5c7e7b4727fbc2759da6eca2b626afd1e630660165969e0` |
| Source fingerprint | `sha256:c333f1f9b1bdc92ce77f6f7b94cc8f36dd62dea2ee0ec1d709c0605a1a4d7995` |
| Question hash | `sha256:11eb14110e0404c6c42af57e1ed0c2987195a8c3bd2adbcb4854de8dedaab4d4` |
| Workspace hash | `sha256:fdb308528b5099ee07f19f124727e22d99fc45cd391d417735522936f7af83ed` |
| Public labels hash | `sha256:4d5468a5e82583745a0d89b16e32fd4ae87ab162f01a75d048d9f80e4e07c805` |

Local artifacts are under `.local/release-20261220/financebench-groq120b-2026-11-23/post-scale-fix-20261123-5f782ec/`. A separate corrected v2 score file is retained beside the v3 score for audit. The scorer binds each score to the prediction and input hashes.

The unchanged all-question status counts show that scale formatting did not repair route coverage. The three unadjusted EBITDA failures remain: the runtime releases operating income without D&A and, for margin questions, without the revenue denominator. These cases need either a complete, evidence-backed operation or a typed abstention. Do not expand EBITDA handling without Astra reviewing the supported formula and verification boundary.

## Newly verified model-code provenance gap

The project pins the Nomic weights/config repository to `e9b6763023c676ca8431644204f50c2b100d9aab` in [`configs/financebench.py`](../configs/financebench.py). Its cached model `config.json` contains `auto_map` references to `nomic-ai/nomic-bert-2048`. [`src/retrieval/embedder.py`](../src/retrieval/embedder.py) calls `SentenceTransformer(..., revision=revision, trust_remote_code=True)` but does not pass a separate code revision.

The cold smoke fetched custom code from `nomic-ai/nomic-bert-2048` and cached it at revision `7710840340a098cfb869c4f65e87cf2b1b70caca`:

| Cached file | SHA-256 |
|---|---|
| `configuration_hf_nomic_bert.py` | `f7871694b8de3d3df4ac6640313d5799ce323261a0fb90c5cc567ecc34a0039e` |
| `modeling_hf_nomic_bert.py` | `3b24a366c4cc31b869466ccfb7bbb8879e138c97f8de06c83d4fa1e31a21f149` |

The repository therefore pins the top-level weights/config but not the external code repository through its current `Embedder` call. Hugging Face documents `code_revision` as the separate pin for code hosted in another repository, with a default of `main`; it also warns that `trust_remote_code=True` executes Hub-hosted code. See [Transformers Auto classes](https://huggingface.co/docs/transformers/model_doc/auto) and [Sentence Transformers model loading](https://www.sbert.net/docs/package_reference/sentence_transformer/model.html).

The cold run also emitted a Windows symlink-cache warning and reported that `hf_xet` was absent, so the Hub used ordinary HTTP downloads. The cached Nomic weights file is 546,938,168 bytes. Cold-start duration was not captured in a structured timing artifact; the interactive smoke required several minutes before the answer returned. This must be measured on the clean demo host.

This finding does not show that the Nomic code changed behavior or invalidate the answer-only scale test. It means a clean, reproducible paired query-embedding evaluation must record or pin both the model revision and the custom-code revision. The existing retrieval ablation receipts record the weights revision but do not include the external custom-code commit/hash.

## Hybrid, Cross-Encoder, and route status

The previously recorded D8 retrieval-only ablation remains the available policy comparison; no new answer-generation arm was run per retrieval policy. Its evaluation split had 33/60 `UNSUPPORTED` no-call requests and 27/60 requests with retrieval. On the called slice:

| Policy | Recall@10 | AllEvidence@10 | MRR | nDCG@10 | Retrieval p95 |
|---|---:|---:|---:|---:|---:|
| `statement` | 0.6852 | 0.6667 | 0.5571 | 0.5636 | 187 ms |
| `hybrid_statement` | 0.6481 | 0.6296 | 0.5227 | 0.5243 | 198 ms |
| `hybrid_statement_rerank` | 0.6296 | 0.5926 | 0.4639 | 0.4650 | 1,951 ms |

All arms tied at Recall@100 **0.9259**. JEV did not route or reject these D8 questions. Route, plan, query, and scope signatures matched across arms. The Cross-Encoder retained the same candidate set and changed ordering in 30/31 task calls. These numbers are retrieval diagnostics on a small called slice, not answer-quality gains. See the [complete retrieval report](D8_HYBRID_RETRIEVAL_RESULTS_2026-11-23.md) and [prior Astra diagnosis](ASTRA_REVIEW_HYBRID_RERANK_DIAGNOSIS_2026-11-23.md).

## Validation and working-tree state

- Tracked Python test suite: **737 passed, 6 skipped**.
- `scripts.run_offline_checks`: **743 passed, 6 skipped**; deterministic claim/citation evaluation returned **1.0 / 1.0**. The six additional discovered tests were untracked local-translator helper tests; they did not invoke Qwen.
- Ruff: passed.
- Configured mypy: passed.
- Graphify code graph refreshed after source changes.
- Three implementation commits are on `main`: `5f782ec`, `0f83094`, and `4eec431`.
- The tracked working tree is clean. Existing untracked local-model files and `tmp/` remain untouched.
- A clean Windows installation/restart, production-scale independent acceptance, and PFGC final scoring remain open.
- Optional Arelle tests and local AAPL/MSFT/table fixtures account for the six skips. Remaining warnings are the known local-Qdrant payload-index warning and BeautifulSoup/lxml deprecation warnings.

## Decisions requested from Astra

1. **Embedding reproducibility:** Pin the external `nomic-bert-2048` code revision as well as the parent embedding revision. Confirm how the pinned `sentence-transformers==5.6.0` passes that pin to `transformers`; decide whether frozen vectors require regeneration if the historical code commit cannot be recovered. Add both revisions and code hashes to the runtime/index manifest.
2. **Numeric scoring:** Keep the historical metric for comparability, but decide whether `requested_unit_numeric_exact` is the intended typed numeric measure. Adjudicate the Netflix `$5,466.00` gold against the source-derived `5,466.312 million`; do not round answers merely to raise the legacy score.
3. **Answer correctness sequence:** Decide whether to repair the three incomplete EBITDA releases, the Amcor `Trade receivables, net` row mapping, or the 33 unsupported route cases first. Require complete operation and evidence verification before an answer is released.
4. **Retrieval work:** Decide whether to improve table-aware sparse candidates or test a new Cross-Encoder only after fixing the question-to-evidence losses. Retain `statement` as the product default unless the paired validation gate is met.
5. **Final cohort:** Keep PFGC sealed until an independent reviewer freezes its bilingual questions, gold answers, and rubric.

Suggested order for the next run: pin and fingerprint model code; reproduce the statement baseline; address one answer-level loss with regression tests; then run paired statement/Hybrid/reranker answer arms on the same frozen questions and inputs. Do not update the release default from this development result.
