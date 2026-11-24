# Astra Review — Answer-Level Hybrid and Cross-Encoder Evaluation

**Date:** 2026-11-24
**Branch:** `main`
**Code change:** `891f4e6` — `fix: reject unmodeled geographic revenue queries`
**Purpose:** Report the paired FinanceBench development run after a verified semantic-scope overrelease, including the fix, current answer-level results, and decisions that need Astra review.

## Executive summary

The five D8 answer policies have now been evaluated on the same 60-question FinanceBench development split with Groq `openai/gpt-oss-120b`. This closes the previous gap between retrieval-only results and user-visible answer results.

The main finding is **not** a JEV routing failure or a Hybrid runtime exception. D8 produces identical route decisions across all five policies. Before the fix below, `statement`, Hybrid, and both Cross-Encoder policies returned a `VERIFIED` answer to a question asking which geographic region had the largest revenue decline. They instead reported Pfizer’s consolidated revenue decline. The arithmetic and citations were internally supported because question parsing had reduced the request to two consolidated revenue periods and had lost the requested geographic dimension.

Commit `891f4e6` extends the existing unsupported-scope guard to cover this wording. A shared-runtime smoke and the post-fix five-policy replay now return `UNSUPPORTED` for that question before retrieval. This is a safer disposition; geographic revenue comparison is still unsupported and must not be presented as implemented functionality.

After the fix, Hybrid recovers two more FinanceBench gold-page cases than `statement` (17 versus 15 fully covered) and raises final-source page recall from 0.2583 to 0.2917 over all 60 questions. It does **not** increase answer coverage or numeric exactness. Its retrieval-call p95 is 1.45× `statement`, above the proposed 1.25× budget. The Cross-Encoder policies recover two more complete-page cases than `statement`, but their p95 is 13.3× and 7.9× the corresponding non-reranked arms. Neither reranker changes answer text or numeric exactness in this run.

**Recommendation for Astra:** keep `statement` as the runtime default; retain Hybrid and Cross-Encoder as evaluation policies. Decide whether the next quality change should implement typed geographic/segment breakdown requirements and calculations, or keep those requests on a typed abstention path while prioritizing the much larger unsupported-metric population. Do not claim an answer-quality gain from the page-recall differences.

## The confirmed overrelease and contained fix

FinanceBench case `financebench_id_00724` asks:

> For Pfizer, which geographic region had the biggest drop in Q22023 year over year revenues (on a percentage basis)?

Before `891f4e6`, the parsed coverage slots contained only:

- `PFIZER:revenue:Q2_FY2022`
- `PFIZER:revenue:Q2_FY2023`

The deterministic reasoner calculated `-54.10%` from consolidated values of USD 27,742 million and USD 12,734 million. The verifier marked both facts and the calculation `SUPPORTED`, then returned `VERIFIED` with reason `all_claims_supported`. No requirement represented “geographic region,” so this did not establish that the answer resolved the question’s requested dimension.

Before the fix, `statement`, `hybrid_statement`, `statement_rerank`, and `hybrid_statement_rerank` released the consolidated answer. Raw `dense` abstained because it did not resolve the revenue operands. The existing `_GEOGRAPHIC_REVENUE_SCOPE` guard in [`requirement_extractor.py`](../src/decision/requirement_extractor.py) already rejected certain regional revenue phrasings, but missed “which geographic region … revenue drop”. The guard now recognizes region/geography/market questions and revenue comparisons by region. Regression variants were added to [`test_financial_normalization.py`](../tests/test_financial_normalization.py).

Post-fix `bench ask` result on the shared FinanceBench runtime:

```json
{
  "status": "UNSUPPORTED",
  "route": "UNSUPPORTED",
  "coverage_issues": ["geographic_revenue_scope_not_supported"],
  "sources": [],
  "retrieval_calls": 0,
  "provider_calls": 0
}
```

The request completed in 1.09 ms. The replay after the fix confirms this disposition under all five retrieval policies. The fix prevents the known false release; it does not compute the correct regional answer.

## Paired answer-level protocol

| Item | Frozen value |
|---|---|
| Dataset | FinanceBench public development split: 60 English questions, 11 issuer clusters |
| Runtime | Shared D8 `answer_question` through `scripts.bench predict` |
| Answer model | Groq `openai/gpt-oss-120b`; prompt `financial-evidence-grounded-v2`; temperature 0 |
| Retrieval policies | `dense`, `statement`, `hybrid_statement`, `statement_rerank`, `hybrid_statement_rerank` |
| Reranker | `cross-encoder/ms-marco-MiniLM-L-6-v2`, revision `233902d25c440f23af6f7d6e94d2946bac0bee0a`, CPU |
| Threads / correction | 6 threads; one correction pass |
| Platform | Python 3.12.7, Windows 11 |
| Corpus / index | 28,849 frozen chunks; index `3ea92c895826e46ccf03ee52248771cc83e779e90b1660c390d29f2c4abfd18f` |
| Questions hash | `sha256:11eb14110e0404c6c42af57e1ed0c2987195a8c3bd2adbcb4854de8dedaab4d4` |
| Workspace hash | `sha256:fdb308528b5099ee07f19f124727e22d99fc45cd391d417735522936f7af83ed` |
| Source revision / fingerprint | `891f4e617cb7fa1bec06700b764a3839dd911b68` / `sha256:73cdbf7c8d9bc7e356a899b4513e1c0f8d9f4b4a917530e92819a732d202a7f7` |
| FTS5 sidecar | v2 manifest `sha256:8b5870c710ff17bb2e3897a0e076a6922564f5e986efdc7c58ed81250ba0207c` |
| Labels boundary | Prediction used the label-free runtime workspace. `score-public` loaded public labels only after all five prediction receipts completed. Labels hash: `sha256:4d5468a5e82583745a0d89b16e32fd4ae87ab162f01a75d048d9f80e4e07c805`. |
| Provider usage | Exactly one Groq call in each arm, for the same case `financebench_id_01930`; 451 input and 171 output tokens per arm; no translation calls. |

All arms have identical question/workspace/source fingerprints. The score receipts are schema `filingscope-financebench-public-replay-v3` and bind to the exact prediction hashes. The current source fingerprint includes the committed geographic guard. No local Qwen was loaded or invoked. No PFGC final QA, gold labels, predictions, or scores were accessed.

## Post-fix results

`Final-source gold-page recall` measures overlap between cited physical source pages and FinanceBench’s annotated gold pages. It is a citation-page diagnostic, not answer correctness. The “retrieval-called” column excludes the 34 questions rejected before retrieval; it has 26 questions and the same 11 issuer clusters.

| Policy | `VERIFIED / ABSTAIN / UNSUPPORTED` | Coverage | Legacy numeric exact | Requested-unit exact | Final-source page recall (all 60 / called 26) | All gold pages present (all 60) | Warm request p50 / p95 |
|---|---:|---:|---:|---:|---:|---:|---:|
| `statement` | 9 / 17 / 34 | 9/60 | 0/39 | 2/39 | 0.2583 / 0.5962 | 15/60 | 5.862 / 154.298 ms |
| `dense` | 9 / 17 / 34 | 9/60 | 0/39 | 2/39 | 0.2500 / 0.5769 | 14/60 | 5.292 / 112.941 ms |
| `hybrid_statement` | 9 / 17 / 34 | 9/60 | 0/39 | 2/39 | 0.2917 / 0.6731 | 17/60 | 6.893 / 224.010 ms |
| `statement_rerank` | 9 / 17 / 34 | 9/60 | 0/39 | 2/39 | 0.3000 / 0.6923 | 17/60 | 6.519 / 2,046.243 ms |
| `hybrid_statement_rerank` | 9 / 17 / 34 | 9/60 | 0/39 | 2/39 | 0.3000 / 0.6923 | 17/60 | 5.001 / 1,760.183 ms |

Across all arms, legacy numeric exact remains **0/39**, including **0/8** among released numeric cases. The supplementary requested-unit measure remains **2/39**, including **2/8** released numeric cases. Neither Hybrid nor Cross-Encoder changes these values. Public narrative correctness is not adjudicated by this numeric scorer.

Every policy now has the same status counts, the same 26 retrieval-called questions, and zero route differences from `statement`. All answer strings are identical across the five policies after the guard fix. The single Groq call does not explain policy deltas: it occurred on the same case in each arm.

### Paired issuer-cluster comparisons

Intervals below use 10,000 issuer-cluster bootstrap resamples and seed `20261124`, on the 26 retrieval-called questions. The same resampled issuer clusters are paired between each challenger and `statement`. Values are absolute differences. This is a small exploratory sample; the intervals are wide and no adjustment was made for multiple challenger comparisons.

| Challenger vs `statement` | Δ final-source page recall (95% CI) | Δ all-gold-page cases / 26 (95% CI) | Answer coverage delta | Numeric exact delta |
|---|---:|---:|---:|---:|
| `dense` | -0.019 [-0.060, 0.000] | -0.038 [-0.120, 0.000] | 0 | 0 |
| `hybrid_statement` | +0.077 [0.000, 0.167] | +0.077 [0.000, 0.167] | 0 | 0 |
| `statement_rerank` | +0.096 [-0.021, 0.212] | +0.077 [-0.074, 0.208] | 0 | 0 |
| `hybrid_statement_rerank` | +0.096 [-0.021, 0.212] | +0.077 [-0.074, 0.208] | 0 | 0 |

Hybrid adds full gold-page coverage on two cases, Amcor `financebench_id_00684` and MGM Resorts `financebench_id_01254`; both answers still abstain. The reranker arms also add a complete citation-page match for Pfizer `financebench_id_02419`, while losing the complete match for PepsiCo `financebench_id_03620`. These retrieval changes did not change answer text or coverage.

The Cross-Encoder request p95 is **13.3×** the `statement` p95 for `statement_rerank`, and **7.9×** the `hybrid_statement` p95 for `hybrid_statement_rerank`. Hybrid alone is **1.45×** `statement` p95. These are warm per-request timings after model/runtime loading; cold download and model initialization are excluded. The proposed validation latency budget is at most 1.25× the `statement` baseline.

## Root-cause assessment: Hybrid, reranker, and JEV

1. **JEV did not reject these requests.** JEV is not on the D8 route/retrieval path. The paired prediction receipts show zero route differences across all five policies, and all have the same 34 `UNSUPPORTED` no-call questions. Retrieval policy changes cannot affect those cases. See the prior [route and retrieval diagnosis](ASTRA_REVIEW_HYBRID_RERANK_DIAGNOSIS_2026-11-23.md).
2. **The new overrelease was a question-scope loss.** For Pfizer `financebench_id_00724`, the requirement layer extracted only company-wide revenue periods. The numeric verifier then correctly checked those *incomplete parsed requirements*, but did not verify that a requested geographic breakdown had been answered. This is the defect fixed by `891f4e6`.
3. **Hybrid is running and changes evidence selection.** It does not crash and it improves cited gold-page coverage on two questions. That evidence did not change whether those answers abstained. This is a retrieval improvement only, with no measured answer-accuracy gain.
4. **The tested Cross-Encoder is not a release candidate on this evidence.** It modestly improves cited-page coverage, but its intervals include zero, it changes no answer text or numeric result, and it adds substantial CPU latency.
5. **Unsupported route reasons remain the larger coverage issue.** After the geographic guard, the 34 cases are: 25 `metric_not_recognized`, six `operation_missing_required_period_scope`, two `percentage_requires_one_entity_and_period`, and one `geographic_revenue_scope_not_supported`. The guard intentionally sends the last case to a typed unsupported exit until geographic breakdowns are implemented.

Windows emitted the known Hugging Face symlink-cache warning and used the normal HTTP fallback because `hf_xet` is absent. The Nomic parent embedding revision is pinned, but the model config loads external custom code with `trust_remote_code=True` and no separate `code_revision`. The current cache resolves `nomic-ai/nomic-bert-2048` at `7710840340a098cfb869c4f65e87cf2b1b70caca`; cached custom-code hashes match the earlier handoff (`configuration_hf_nomic_bert.py`: `f7871694b8de3d3df4ac6640313d5799ce323261a0fb90c5cc567ecc34a0039e`; `modeling_hf_nomic_bert.py`: `3b24a366c4cc31b869466ccfb7bbb8879e138c97f8de06c83d4fa1e31a21f149`). The answer-arm manifests do not record this second revision, so exact embedding-code provenance for each arm is still not independently attested.

## Artifacts and reproduction

Local, ignored run directory:

`.local/release-20261220/financebench-groq120b-2026-11-23/paired-answer-arms-post-geographic-guard-20261124-891f4e6/`

The saved [paired analysis script](../.local/release-20261220/financebench-groq120b-2026-11-23/paired-answer-arms-post-geographic-guard-20261124-891f4e6/paired_answer_policy_analysis.py) reproduces the summary and issuer-cluster intervals. Its JSON output SHA-256 is `4dd40221bb68aca7ba6615f43ebcc4a1f9d398e2f17088aab69580e91830d1c8`.

| Policy | Prediction SHA-256 | Score SHA-256 |
|---|---|---|
| `statement` | `6a93898305e2562af6b43fc9ecea150f2852342975a136c6f8afcd0392683887` | `0b1ff2719f5c17e3c58e86a9e1203a05dc9d6057dd8a29ba1a3784bf11de93de` |
| `dense` | `1f4b84edfb1bb560c97a72c6f27666de07b9075b1911324635f6b7e4d2b67f19` | `fc5d399d9f483c8a95a423fafba3e6ad74b1f6a4049459e29e0b64b0016ee208` |
| `hybrid_statement` | `f2fdb54debb92a4234885bedc1557d4a8fda69ac0ba409017f0ee9b4c7a5dd59` | `967d9295896e00b4473114983fb513fd6ed557ebe8c26aa1b323521d3bfcda11` |
| `statement_rerank` | `9f5687c3a49a6a4d1798aad5a18442bbe1c82f57a8e8d4fa3e878535c412bea1` | `825a6491a36645d87c7de83005a84db5cde44a354e4a45c401ef895c0bcf148c` |
| `hybrid_statement_rerank` | `c1a253fd54dbeae2fde550ec92dfb639460b01a3ad3025fd64b3231305a8727b` | `f94a091b3fd0239919918b13c1a4cb62590865ecd252561d43c9e2493a25a364` |

Reproduce prediction arms with the same `--bundle`, `--questions`, `--threads 6`, `--max-correction-passes 1`, provider limits, and each policy from the table. Hybrid arms also require `--retrieval-sidecar-dir` pointing to `sparse-index-v2`. Score only after every prediction receipt is complete:

```powershell
python -m scripts.bench score-public `
  --bundle .local\release-20261220\financebench-groq120b-2026-11-23\runtime `
  --questions .local\release-20261220\financebench-groq120b-2026-11-23\runtime\questions\development.jsonl `
  --predictions <completed-policy-predictions.jsonl> `
  --output <new-policy-score-public-v3.json>
```

## Decisions requested from Astra

1. **Geographic and other breakdown questions:** Keep geographic revenue out of scope with typed `UNSUPPORTED`, or implement typed dimension slots and per-region evidence/calculations? If implemented, require the full set of operands per region and verify the selected maximum decrease against those cells. Do not turn this into an answer-only keyword patch.
2. **Hybrid policy:** Retain the current FTS5 challenger for a larger independent validation after table row-label coverage is improved, or keep it evaluation-only? Development evidence shows modest citation-page gains, no answer gain, and p95 above the proposed latency budget.
3. **Cross-Encoder:** Keep the current CPU Cross-Encoder out of release. Decide whether a financial/table-aware model evaluation is warranted only after evidence extraction and the answer-verification scope are fixed. Any replacement needs paired validation and warm/cold latency.
4. **Coverage work:** Prioritize the 25 unrecognized metrics and six missing operation/period scopes, or first implement the geography dimension? FinanceBench still has only 9/60 verified answers after the safe abstention change.
5. **Embedding provenance:** Decide whether to pin `code_revision=7710840340a098cfb869c4f65e87cf2b1b70caca` and record it in manifests, and whether frozen vectors need regeneration if their original code revision cannot be recovered.
6. **Independent acceptance:** Keep PFGC final sealed until the independent reviewer freezes its bilingual 10-intent questions, gold answers, and rubric. Clean-host Windows rehearsal, bilingual UI acceptance, and the one-time final benchmark are still open.

## Validation and release state

- Added five geographic-revenue wording variants to the existing regression test. `tests/test_financial_normalization.py`: **20 passed**.
- Ruff: passed.
- `scripts.run_offline_checks`: **743 passed, 6 skipped**, 33 warnings; deterministic claim/citation evaluation **1.0 / 1.0**. Skips were three optional Arelle tests and three unavailable raw-document fixtures. Warnings were the existing local-Qdrant payload-index warning and BeautifulSoup/lxml deprecations.
- Graphify was refreshed with `update --no-cluster` and `cluster-only --no-label --no-viz`; no semantic/model calls.
- Current release default remains `statement`. No Hybrid or Cross-Encoder answer-quality gain is demonstrated. PFGC final data remains sealed.
