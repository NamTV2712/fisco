# Astra Review — Answer-Level Hybrid and Cross-Encoder Evaluation

**Date:** 2026-11-24
**Branch:** `main`
**Code changes:** `891f4e6` (`fix: reject unmodeled geographic revenue queries`), `c56e642` (`feat: add benchmark retrieval timing diagnostics and v4 public-replay accounting`), `24c0963` (`feat: extract chunk-provenanced tabular row labels in FTS5 sidecar`)
**Purpose:** Report the paired FinanceBench development runs after the verified semantic-scope overrelease fix, corrected retriever-call denominator accounting, isolated per-stage retrieval timing diagnostics, chunk-provenanced FTS5 v3 row labels, and decisions that need Astra review.

## Executive summary

The five D8 answer policies have now been evaluated on the same 60-question FinanceBench development split with Groq `openai/gpt-oss-120b`. This closes the previous gap between retrieval-only results and user-visible answer results.

The main finding is **not** a JEV routing failure or a Hybrid runtime exception. D8 produces identical route decisions across all five policies. Before the fix below, `statement`, Hybrid, and both Cross-Encoder policies returned a `VERIFIED` answer to a question asking which geographic region had the largest revenue decline. They instead reported Pfizer’s consolidated revenue decline. The arithmetic and citations were internally supported because question parsing had reduced the request to two consolidated revenue periods and had lost the requested geographic dimension.

Commit `891f4e6` extends the existing unsupported-scope guard to cover this wording. A shared-runtime smoke and the post-fix five-policy replay now return `UNSUPPORTED` for that question before retrieval. This is a safer disposition; geographic revenue comparison is still unsupported and must not be presented as implemented functionality.

After the fix, Hybrid recovers two more FinanceBench gold-page cases than `statement` (17 versus 15 fully covered across all 60 questions; 9 versus 7 among the 18 cases that actually invoked `FrozenDenseRetriever`) and raises final-source page recall from 0.2583 to 0.2917 over all 60 questions (0.4167 to 0.5278 over the 18 retriever-invoked cases). It does **not** increase answer coverage or numeric exactness. In the subsequent `24c0963` instrumented replay with chunk-provenanced FTS5 v3 row labels (20.28% chunk fill rate vs 0.90% in v2), Hybrid closes the retrieval-only Recall@10 and AllEvidence@10 gap to `statement` (both 0.6731 / 0.6538), but isolated retriever-call p95 is still **1.30×** `statement` (196.4 vs 150.7 ms; above the proposed 1.25× budget) and answer coverage/exactness remain unchanged. Cross-Encoder isolated call p95 is **9.09×–9.47×** `statement` (1,370.0–1,427.7 ms, dominated by ~1,121–1,217 ms CPU Cross-Encoder inference), degrades retrieval-only MRR and nDCG@10 with 95% intervals strictly below zero, and changes zero answers.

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

## Post-fix results (`891f4e6` with corrected denominator accounting)

`Final-source gold-page recall` measures overlap between cited physical source pages and FinanceBench’s annotated gold pages. It is a citation-page diagnostic, not answer correctness. Earlier wording conflated route-eligible questions with retriever-invoked questions. Exact per-case accounting verified identical across all five arms (analysis receipts `paired-answer-policy-analysis-v3.json` SHA-256 `582983095bd61e4dff75a14b96ae43b8cf21a09a51f2c58488459c224f5e7946` and `paired-answer-policy-analysis-v4.json` SHA-256 `0202ccfdb683f69fa1e4fc947becd8f1e2ca8de166f52c02aa98523c16d3eeac`):

- **All questions:** 60 (11 issuer clusters)
- **Pre-retrieval `UNSUPPORTED`:** 34 questions (0 retrieval calls, 0 tool calls)
- **Route-eligible (`route != UNSUPPORTED`):** 26 questions (11 issuer clusters), comprising:
  - **Direct-tool-only (`DIRECT_TABLE`, `retrieval_calls == 0`):** 8 questions (6 issuer clusters; 8 tool calls, 0 dense retriever calls; all 8 `VERIFIED`)
  - **Retriever-invoked (`usage.retrieval_calls > 0`):** 18 questions (8 issuer clusters; **26 total retriever calls**, 32 tool calls)
- **Total calls across all 60 cases:** **26 retriever calls** and **40 tool calls** in every arm (identical per case across all five policies).

| Policy | `VERIFIED / ABSTAIN / UNSUPPORTED` | Coverage | Legacy / Req-unit exact | Final-source page recall (all 60 / route-elig 26 / invoked 18) | All gold pages (all 60 / invoked 18) | Full-req p50 / p95 (all 60) | Full-req p50 / p95 (invoked 18) |
|---|---:|---:|---:|---:|---:|---:|---:|
| `statement` | 9 / 17 / 34 | 9/60 | 0/39 · 2/39 | 0.2583 / 0.5962 / 0.4167 | 15/60 · 7/18 | 5.862 / 154.298 ms | 105.189 / 1,157.569 ms |
| `dense` | 9 / 17 / 34 | 9/60 | 0/39 · 2/39 | 0.2500 / 0.5769 / 0.3889 | 14/60 · 6/18 | 5.292 / 112.941 ms | 90.786 / 1,150.386 ms |
| `hybrid_statement` | 9 / 17 / 34 | 9/60 | 0/39 · 2/39 | 0.2917 / 0.6731 / 0.5278 | 17/60 · 9/18 | 6.893 / 224.010 ms | 152.093 / 1,254.303 ms |
| `statement_rerank` | 9 / 17 / 34 | 9/60 | 0/39 · 2/39 | 0.3000 / 0.6923 / 0.5556 | 17/60 · 9/18 | 6.519 / 2,046.243 ms | 1,097.088 / 4,691.184 ms |
| `hybrid_statement_rerank` | 9 / 17 / 34 | 9/60 | 0/39 · 2/39 | 0.3000 / 0.6923 / 0.5556 | 17/60 · 9/18 | 5.001 / 1,760.183 ms | 890.793 / 3,974.992 ms |

Across all arms, legacy numeric exact remains **0/39**, including **0/8** among released numeric cases. The supplementary requested-unit measure remains **2/39**, including **2/8** released numeric cases. Neither Hybrid nor Cross-Encoder changes these values. Public narrative correctness is not adjudicated by this numeric scorer.

Every policy has the same status counts, the same 26 route-eligible questions, the same 18 retriever-invoked questions (26 retriever calls, 40 tool calls), and zero route differences from `statement`. All answer strings are identical across the five policies after the guard fix. The single Groq call (`financebench_id_01930`) accounts for the high full-request p95 on the 18-case slice in non-reranked arms, which is why isolated per-stage retrieval timing was added in `c56e642` and measured below.

### Paired issuer-cluster comparisons (`891f4e6` and reproduced identically at `24c0963`)

Intervals below use 10,000 issuer-cluster bootstrap resamples and seed `20261124`. Values are absolute differences against `statement`. This is a small exploratory sample (11 clusters on route-eligible 26; 8 clusters on retriever-invoked 18) with no multiple-comparison adjustment.

| Challenger vs `statement` | Δ page recall — route-elig 26 (95% CI) | Δ page recall — invoked 18 (95% CI) | Δ all-gold-pages — invoked 18 (95% CI) | Coverage / Numeric Δ |
|---|---:|---:|---:|---:|
| `dense` | -0.019 [-0.060, 0.000] | -0.028 [-0.094, 0.000] | -0.056 [-0.188, 0.000] | 0 / 0 |
| `hybrid_statement` | +0.077 [0.000, 0.167] | +0.111 [0.000, 0.211] | +0.111 [0.000, 0.211] | 0 / 0 |
| `statement_rerank` | +0.096 [-0.021, 0.212] | +0.139 [-0.033, 0.278] | +0.111 [-0.118, 0.278] | 0 / 0 |
| `hybrid_statement_rerank` | +0.096 [-0.021, 0.212] | +0.139 [-0.033, 0.278] | +0.111 [-0.118, 0.278] | 0 / 0 |

Hybrid adds full gold-page coverage on two cases, Amcor `financebench_id_00684` and MGM Resorts `financebench_id_01254`; both answers still abstain. The reranker arms also add a complete citation-page match for Pfizer `financebench_id_02419`, while losing the complete match for PepsiCo `financebench_id_03620`. These retrieval changes did not change answer text or coverage.

## Follow-up: per-stage timing diagnostics and chunk-provenanced FTS5 v3 (`24c0963`)

Commits `c56e642` and `24c0963` added:
1. Benchmark-only, text-free `RetrievalTimingRecorder` (`src/retrieval/retrieval_timing.py`, attached only by `scripts.bench predict --timing-output` and `scripts.run_d8_retrieval_ablation`) plus `filingscope-financebench-public-replay-v4` denominator slices (`all`, `route_eligible`, `retriever_invoked`, `retrieval_call_total`, `tool_call_total`). Unit tests verify identical candidate ordering and scores across all five policies with instrumentation attached.
2. Chunk-provenanced plain-text tabular row-label extraction (`chunk-tabular-v1` in `src/retrieval/sparse_fts5.py`) that parses multi-column tabular rows physically present inside each chunk while excluding Table of Contents pages, prose, headers, and cross-chunk copying. In the new immutable sidecar `sparse-index-v3` (manifest SHA-256 `154e7479a16df1f45fc1239d3bcdf079c90b1fb9cab769c2b855aeeb73c75678`, SQLite SHA-256 `20582a672d8d334faf61732bf95f5afcb616b9677de79dce2007b7367c60cdb1`), `row_label` coverage increased from **259 / 28,849 (0.90%)** to **5,851 / 28,849 (20.28%)** (statement-page chunks: 478/498 = 95.98%), while `heading` coverage stayed 28,314 / 28,849 (98.15%). The fusion recipe (`0.8 * dense_norm + 0.2 * sparse_norm`) remained fixed.

All five policies were re-evaluated from the same source revision (`24c09632f92616a9da10e0884359fa5cfbc7257c`, source fingerprint `sha256:ea9307c378219d056c9bdb632ad789defd74946c6f4f6ac62baa8e071e31df39`) on the same 60 FinanceBench development questions using warmed offline HF caches (`.local/hf-cache`) and `sparse-index-v3` for hybrid arms.

### Retrieval-only paired ablation (`24c0963`, `retrieval_called`: 26 questions, 29 calls, 11 clusters)

| Policy | Recall@10 | AllEv@10 | Recall@100 | MRR | nDCG@10 | Call p50 / p95 ms | Δ MRR vs `statement` (95% CI) | Δ nDCG@10 vs `statement` (95% CI) |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| `statement` | 0.6731 | 0.6538 | 0.9231 | 0.5743 | 0.5737 | 120.6 / 156.2 | baseline | baseline |
| `dense` | 0.6538 | 0.6154 | 0.9231 | 0.5243 | 0.5219 | 86.9 / 128.9 | -0.0500 [-0.1077, 0.0000] | -0.0519 [-0.1131, 0.0000] |
| `hybrid_statement` (v3) | 0.6731 | 0.6538 | 0.9231 | 0.5559 | 0.5561 | 147.6 / 219.9 | -0.0184 [-0.0881, +0.0427] | -0.0176 [-0.0709, +0.0304] |
| `statement_rerank` | 0.6731 | 0.6538 | 0.9231 | 0.4802 | 0.4896 | 1,250.3 / 1,370.9 | -0.0941 [-0.1709, -0.0227] | -0.0842 [-0.1560, -0.0168] |
| `hybrid_statement_rerank` (v3) | 0.6538 | 0.6154 | 0.9231 | 0.4795 | 0.4829 | 1,265.6 / 1,398.8 | -0.0948 [-0.1712, -0.0236] | -0.0908 [-0.1653, -0.0171] |

With `sparse-index-v3`, `hybrid_statement` closed the earlier v2 Recall@10 / AllEvidence@10 deficit against `statement` (Δ = 0.0000 for both; MRR/nDCG@10 deltas narrowed to ~-0.018 with 95% CIs crossing zero). Both Cross-Encoder arms still degraded MRR and nDCG@10 with 95% CIs strictly below zero.

### Answer-level isolated per-stage vs full-request latency (`24c0963`, 18 retriever-invoked cases, 26 retriever calls, 40 tool calls)

All answer metrics (9/60 `VERIFIED`, 17 `ABSTAIN`, 34 `UNSUPPORTED`, 0/39 legacy exact, 2/39 requested-unit exact, identical answer strings, identical page-recall deltas, 1 Groq call per arm for `financebench_id_01930`) reproduced the post-fix outcomes above. Isolated timing receipts (`*.timing.jsonl`, analysis `paired-answer-policy-analysis-v4.json` SHA-256 `bbaea66a66d74f8de968e712d86ddcf11f2c097e3fb011f895ab15ea9c0e9148`) separate retrieval work from external LLM calls:

| Policy | Full-req p50 / p95 (invoked 18, incl. 1 Groq call) | Full-req p50 / p95 (17 non-LLM invoked) | Isolated retriever call p50 / p95 (26 calls) | `query_embedding_ms` p50 / p95 | `dense_search_ms` p50 / p95 | `sparse_scope` + `sparse_search_ms` p50 / p95 | `statement_rank` / `fusion_ms` p50 / p95 | `cross_encoder_ms` p50 / p95 |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| `statement` | 148.8 / 1,387.2 ms | 148.8 / 359.2 ms | **103.0 / 150.7 ms** | 73.1 / 129.2 | 1.57 / 3.14 | — | 22.1 / 33.1 | — |
| `dense` | 121.1 / 5,492.2 ms | 121.1 / 287.1 ms | **71.2 / 123.7 ms** | 69.6 / 121.9 | 1.36 / 2.93 | — | — | — |
| `hybrid_statement` (v3) | 187.0 / 1,329.1 ms | 187.0 / 451.1 ms | **135.3 / 196.4 ms** (1.30×) | 65.5 / 121.6 | 1.51 / 3.16 | 4.44 + 30.45 / 4.54 + 45.92 | 23.2 / 37.7 | — |
| `statement_rerank` | 1,298.9 / 9,177.2 ms | 1,298.9 / 2,731.3 ms | **1,209.3 / 1,370.0 ms** (9.09×) | 66.8 / 121.8 | 1.53 / 3.33 | — | 22.2 / 36.2 | **1,120.7 / 1,205.5** |
| `hybrid_statement_rerank` (v3) | 1,325.1 / 5,207.1 ms | 1,325.1 / 2,872.6 ms | **1,269.1 / 1,427.7 ms** (9.47×) | 70.4 / 112.0 | 1.51 / 3.42 | 4.43 + 30.45 / 4.63 + 46.64 | 23.2 / 36.8 | **1,149.6 / 1,217.0** |

Direct statement lookups (`retrieve_statement_candidates`, 13 calls) took **0.008 / 0.012–0.017 ms** p50/p95 across all arms. The full-request p95 spikes on the 18-case slice (e.g., 5,492 ms on `dense`) are driven by external Groq network latency on the single LLM case `financebench_id_01930`; isolating the retriever shows `dense_search_ms` is ~1.5 ms, `query_embedding_ms` dominates `statement` (~73 ms p50), `hybrid_statement` adds ~35 ms median FTS5 work (1.30× `statement` call p95), and CPU Cross-Encoder inference adds ~1.12–1.22 seconds per call (>9× `statement` call p95).

**Policy verdict:** Retain `statement` as default. Neither `hybrid_statement` (even with 20.28% row-label fill rate) nor either Cross-Encoder arm improved answer coverage or numeric exactness, and all exceed the 1.25× call-p95 latency ceiling.

## Local-Qwen reference audit

Audited all tracked files for `qwen`, `llama`, `local_model`, and `gguf`. Zero product, launcher (`demo.ps1`), server (`scripts/run_local_research.py`), or `src/` runtime modules reference or invoke local Qwen. The only tracked references are:
- `scripts/run_g5_local_baselines.py` (archived G5 evaluation script; retained intact because `scripts/run_g5_groq_baselines.py`, `scripts/rescore_g5_groq_baselines.py`, and `tests/test_g5_local_baselines.py` import its shared types/helpers).
- `tests/test_local_research.py` line 29 (negative regression guard asserting product startup never imports `configs.local_model`, `src.generation.local_model_process`, or `src.generation.local_translator`).
- Historical documentation under `docs/`. No Qwen model was loaded or invoked.

## Root-cause assessment: Hybrid, reranker, and JEV

1. **JEV did not reject these requests.** JEV is not on the D8 route/retrieval path. The paired prediction receipts show zero route differences across all five policies, and all have the same 34 `UNSUPPORTED` no-call questions. Retrieval policy changes cannot affect those cases. See the prior [route and retrieval diagnosis](ASTRA_REVIEW_HYBRID_RERANK_DIAGNOSIS_2026-11-23.md).
2. **The new overrelease was a question-scope loss.** For Pfizer `financebench_id_00724`, the requirement layer extracted only company-wide revenue periods. The numeric verifier then correctly checked those *incomplete parsed requirements*, but did not verify that a requested geographic breakdown had been answered. This is the defect fixed by `891f4e6`.
3. **Hybrid is running and changes evidence selection.** It does not crash and it improves cited gold-page coverage on two questions. That evidence did not change whether those answers abstained. This is a retrieval improvement only, with no measured answer-accuracy gain.
4. **The tested Cross-Encoder is not a release candidate on this evidence.** It modestly improves cited-page coverage, but its intervals include zero, it changes no answer text or numeric result, and it adds substantial CPU latency.
5. **Unsupported route reasons remain the larger coverage issue.** After the geographic guard, the 34 cases are: 25 `metric_not_recognized`, six `operation_missing_required_period_scope`, two `percentage_requires_one_entity_and_period`, and one `geographic_revenue_scope_not_supported`. The guard intentionally sends the last case to a typed unsupported exit until geographic breakdowns are implemented.

Windows emitted the known Hugging Face symlink-cache warning and used the normal HTTP fallback because `hf_xet` is absent. The Nomic parent embedding revision is pinned, but the model config loads external custom code with `trust_remote_code=True` and no separate `code_revision`. The current cache resolves `nomic-ai/nomic-bert-2048` at `7710840340a098cfb869c4f65e87cf2b1b70caca`; cached custom-code hashes match the earlier handoff (`configuration_hf_nomic_bert.py`: `f7871694b8de3d3df4ac6640313d5799ce323261a0fb90c5cc567ecc34a0039e`; `modeling_hf_nomic_bert.py`: `3b24a366c4cc31b869466ccfb7bbb8879e138c97f8de06c83d4fa1e31a21f149`). The answer-arm manifests do not record this second revision, so exact embedding-code provenance for each arm is still not independently attested.

## Artifacts and reproduction

1. **Post-geographic-guard `891f4e6` receipts (preserved untouched):**
   `.local/release-20261220/financebench-groq120b-2026-11-23/paired-answer-arms-post-geographic-guard-20261124-891f4e6/`
   - Corrected denominator analysis v3: `paired-answer-policy-analysis-v3.json` (`582983095bd61e4dff75a14b96ae43b8cf21a09a51f2c58488459c224f5e7946`)
   - Corrected denominator + tool-call analysis v4: `paired-answer-policy-analysis-v4.json` (`0202ccfdb683f69fa1e4fc947becd8f1e2ca8de166f52c02aa98523c16d3eeac`)

2. **Unified `24c0963` receipts (per-stage timing + `sparse-index-v3`):**
   - Sidecar: `.local/release-20261220/financebench-groq120b-2026-11-23/sparse-index-v3/sparse-fts5.json` (`154e7479a16df1f45fc1239d3bcdf079c90b1fb9cab769c2b855aeeb73c75678`); SQLite (`20582a672d8d334faf61732bf95f5afcb616b9677de79dce2007b7367c60cdb1`)
   - Retrieval-only ablation: `.local/release-20261220/financebench-groq120b-2026-11-23/paired-retrieval-ablation-20261124-24c0963/`
     - `compare-hybrid_statement-vs-statement-retrieval_called.json` (`39d28b10bed97d4c28f906efe7aaceda206f4bb5415480624bf23cda0802bb4c`)
     - `compare-statement_rerank-vs-statement-retrieval_called.json` (`1f01e0a5d5832bb5644eea0bdbabe971a5982863ea2bd9e39f47a0439303dca2`)
     - `compare-hybrid_statement_rerank-vs-statement-retrieval_called.json` (`4cf049fb38383ad9d32c7abdd1f363ec34ceec12cd66bb1b643b87f16a2eec48`)
   - Answer-level replay + timing: `.local/release-20261220/financebench-groq120b-2026-11-23/paired-answer-arms-20261124-24c0963/`
     - Paired analysis v4: `paired-answer-policy-analysis-v4.json` (`bbaea66a66d74f8de968e712d86ddcf11f2c097e3fb011f895ab15ea9c0e9148`)

| Policy (`24c0963`) | Prediction SHA-256 | Score v4 SHA-256 | Timing SHA-256 |
|---|---|---|---|
| `statement` | `c82e81f7782a29a2b8b293b5fc53100c5317fc2e41500c6cbf75ca1777ab9e46` | `cb26c03e31e0779c54b5b902f0ab2c72fe13d7ed862ada288e6b6ea901e64506` | `e597352acfc951ed2d03393e06229381ba97dbc58a6e96ffdd7f9dae606f8a0c` |
| `dense` | `34dca192008208b950ac93b816495486f64b895d358a361021a7e66b0bfc57d8` | `0343a0001c456777f7cbe24742238a0d2233034b99c78cea4687483516e4853a` | `57b44b80ca565ee7fa7c52eb6bd14bb2568e43d9293ecba9343ba256de1c8623` |
| `hybrid_statement` | `7241869d73c71c5a99fabfe8201254532e36f91ff0a055f853d45c0b305bb7af` | `eb55713ff02a2098b3a12dd66fd3ac400a0448dfeb0f09568b2584657ed2a644` | `dabe6f2887a76bc8adcf453ebb3b3e6bae272694172cc8147fca8208617b7987` |
| `statement_rerank` | `c85bb989b6cdd14dbc06a75ea62310ec29723808f52021d5959f4894f8ed248b` | `9a52d17c2812bbd50156bc8e5bc45a88fc7e91fca83e2546523efd8a0d75f4d3` | `f2398d410491d94daf39d49af89e4e7246fd77bc641422304848b1a01cbb4f31` |
| `hybrid_statement_rerank` | `c9cd87bd6c6ace01313b8cc36b9eb9b1acade80c430953f9923613fcc04cdd22` | `88d23786a0c73893b7301ebec44cdf64721d6c64674ed7ead17843b7cc58fb0c` | `f799b43378cf1cf5d28644aa3386595171c38fe791d562132899ef012ddc5524` |

Reproduce prediction arms with the same `--bundle`, `--questions`, `--threads 6`, `--max-correction-passes 1`, `--timing-output <path>`, provider limits, and each policy from the table. Hybrid arms require `--retrieval-sidecar-dir` pointing to `sparse-index-v3`. Score only after every prediction receipt is complete:

```powershell
python -m scripts.bench score-public `
  --bundle .local\release-20261220\financebench-groq120b-2026-11-23\runtime `
  --questions .local\release-20261220\financebench-groq120b-2026-11-23\runtime\questions\development.jsonl `
  --predictions <completed-policy-predictions.jsonl> `
  --output <new-policy-score-public-v4.json>
```

## Decisions requested from Astra

1. **Geographic and other breakdown questions:** Keep geographic revenue out of scope with typed `UNSUPPORTED`, or implement typed dimension slots and per-region evidence/calculations? If implemented, require the full set of operands per region and verify the selected maximum decrease against those cells. Do not turn this into an answer-only keyword patch.
2. **Hybrid policy:** Retain the current FTS5 challenger for a larger independent validation after table row-label coverage is improved, or keep it evaluation-only? Development evidence shows modest citation-page gains, no answer gain, and p95 above the proposed latency budget.
3. **Cross-Encoder:** Keep the current CPU Cross-Encoder out of release. Decide whether a financial/table-aware model evaluation is warranted only after evidence extraction and the answer-verification scope are fixed. Any replacement needs paired validation and warm/cold latency.
4. **Coverage work:** Prioritize the 25 unrecognized metrics and six missing operation/period scopes, or first implement the geography dimension? FinanceBench still has only 9/60 verified answers after the safe abstention change.
5. **Embedding provenance:** Decide whether to pin `code_revision=7710840340a098cfb869c4f65e87cf2b1b70caca` and record it in manifests, and whether frozen vectors need regeneration if their original code revision cannot be recovered.
6. **Independent acceptance:** Keep PFGC final sealed until the independent reviewer freezes its bilingual 10-intent questions, gold answers, and rubric. Clean-host Windows rehearsal, bilingual UI acceptance, and the one-time final benchmark are still open.

## Validation and release state

- Focused tests (`test_frozen_dense_policy.py`, `test_bench.py`, `test_d8_retrieval_ablation.py`, `test_sparse_fts5.py`, `test_local_research.py`): **30 passed**.
- Ruff (`configs scripts src tests`) and configured Mypy: **passed**.
- `scripts.run_offline_checks`: **745 passed, 6 skipped**, 33 warnings; deterministic claim/citation evaluation **1.0 / 1.0**. Skips were three optional Arelle tests and three unavailable raw-document fixtures.
- Graphify refreshed with `update . --no-cluster` and `cluster-only . --no-label --no-viz` (3,912 nodes, 14,958 edges, 145 communities; zero semantic/model calls).
- Current release default remains `statement`. No Hybrid or Cross-Encoder answer-quality gain is demonstrated. PFGC final data remains sealed.
