# D8 Hybrid Retrieval and Cross-Encoder Results — 2026-11-23

> **Update 2026-11-24:** This report remains the retrieval-only ablation.
> A separate post-fix paired answer-level run is available in
> [ASTRA_REVIEW_ANSWER_LEVEL_HYBRID_RERANK_2026-11-24.md](ASTRA_REVIEW_ANSWER_LEVEL_HYBRID_RERANK_2026-11-24.md).
> The answer-level status and numeric results in this report describe the
> earlier 2026-11-23 checkpoint.

## Decision

Keep `statement` as the runtime default. The FTS5 `hybrid_statement` policy is implemented and available for evaluation, but it did not beat `statement` on the frozen FinanceBench development split. The pinned Cross-Encoder lowered ranking metrics and exceeded the retrieval latency gate by a wide margin. No challenger advances to validation.

The Cross-Encoder runs are diagnostic only: the approved T5 condition required Hybrid to recover additional gold evidence before reranking. Hybrid did not improve candidate recall at `@100`, so that condition was not met. These runs do not justify promoting either Hybrid or Cross-Encoder.

This was a retrieval-only ablation. It did not run Groq generation separately for each policy and provides no answer-accuracy result. The current D8 answer-level development receipt remains **0/39 legacy numeric exact**, including **0/8** among released numeric answers; status counts are **10 `VERIFIED`, 17 `ABSTAIN`, 33 `UNSUPPORTED`** over 60 questions. The ignored local receipt `development-groq120b-r1.score.json` has SHA-256 `e6a47a63b66be2e03c53c01055991570853fec97445bf8b781fc6b5593e75f86`. Retrieval changes cannot be credited with improving those answers.

## Frozen experiment

- Split: 60 English FinanceBench development questions, 11 issuers. Prediction code used the label-free frozen FinanceBench workspace; labels were loaded only by the separate scorer.
- Frozen inputs: corpus `sha256:9f45dcd8586fe1f52a8b5b48c0dfeeb201498c166f78b01a5a3acd6c00662c48`; workspace `sha256:fdb308528b5099ee07f19f124727e22d99fc45cd391d417735522936f7af83ed`; questions `sha256:11eb14110e0404c6c42af57e1ed0c2987195a8c3bd2adbcb4854de8dedaab4d4`.
- Prediction source revision: `182421353a3fb19789ca5af27762b35473fbf730`. Rescoring used the code committed as `184340e`; scorer SHA-256 is `204d6f3a60eb42a35ded2086695ef26a593b34e6e7cf5a1c6a10fdf8b160bbb6`.
- The router returned `UNSUPPORTED` for **33/60** questions, so there were no retrieval calls for those cases. The other **27** questions generated **31** retrieval-task calls. The scorer now reports both the all-question system view and `retrieval_called` view, and paired comparisons can select either population.
- Retrieval-call latency is nearest-rank p50/p95 over the 31 timed retrieval tasks, after one warm-up retrieval, with `threads=6` on Windows 11. It excludes answer generation and request routing. Quality scores are macro averages over questions, with binary relevance on deduplicated physical PDF pages. `Recall@K`, `AllEvidence@K`, MRR and nDCG use the same frozen annotated pages in every arm.
- Paired intervals use 10,000 issuer-cluster bootstrap resamples, seed `20261123`. The retrieval-called comparison covers 27 paired questions across 11 issuer clusters. The small development sample limits precision; these are development diagnostics, not held-out confirmation.

### Policies

| Policy | Behavior |
|---|---|
| `statement` | Release baseline: exact Dense candidates with the existing `FinancialStatementRanker` and scoped statement priority. |
| `dense` | Raw exact Dense ranking control. |
| `hybrid_statement` | Dense top 100 plus FTS5 top 20; exact cosine on their union; normalized channels fused at `0.8 × dense + 0.2 × sparse`; existing statement priority applied afterward. |
| `statement_rerank` | `statement` candidate pool, with the pinned Cross-Encoder reordering its top 20. |
| `hybrid_statement_rerank` | Hybrid candidate pool, with the same Cross-Encoder reordering its top 20. |

Cross-Encoder: `cross-encoder/ms-marco-MiniLM-L-6-v2`, revision `233902d25c440f23af6f7d6e94d2946bac0bee0a`, CPU inference. The FTS5 v2 sidecar contains 28,849 chunks, has inherited heading coverage **98.15%** and row-label coverage **0.90%**, and binds to the frozen corpus/index. Sidecar manifest SHA-256 is `8b5870c710ff17bb2e3897a0e076a6922564f5e986efdc7c58ed81250ba0207c`; SQLite SHA-256 is `bb6349490db4bfef555f86a4ca5a1aa9ee1feac720b58f75e3dcb9a7c0422fcc`.

## Results across all 60 questions

The system-level view counts an unrouted `UNSUPPORTED` question as having no retrieved evidence. All policies had the same router behavior and 33 no-call cases.

| Policy | Recall@10 | AllEvidence@10 | MRR | nDCG@10 | Retrieval-call p95 |
|---|---:|---:|---:|---:|---:|
| `statement` | **0.3083** | **0.3000** | **0.2507** | **0.2536** | 187 ms |
| `dense` | 0.3000 | 0.2833 | 0.2293 | 0.2314 | **127 ms** |
| `hybrid_statement` | 0.2917 | 0.2833 | 0.2352 | 0.2360 | 198 ms |
| `statement_rerank` | 0.2917 | 0.2833 | 0.2090 | 0.2121 | 1,764 ms |
| `hybrid_statement_rerank` | 0.2833 | 0.2667 | 0.2087 | 0.2093 | 1,951 ms |

Recall@100 was **0.4167** for every arm. The 33 no-call cases lower the absolute system-view retrieval scores; they do not explain the paired differences because their route and evidence result were identical in every arm.

## Results on the 27 questions that invoked retrieval

This view isolates ranking behavior after the router chose a retrieval path. Candidate recall at `@100` was **0.9259** for every arm, so this ablation did not add recoverable gold pages at the measured candidate depth.

| Policy | Recall@10 | AllEvidence@10 | MRR | nDCG@10 | Retrieval-call p50 / p95 |
|---|---:|---:|---:|---:|---:|
| `statement` | **0.6852** | **0.6667** | **0.5571** | **0.5636** | 131 / 187 ms |
| `dense` | 0.6667 | 0.6296 | 0.5095 | 0.5142 | **84 / 127 ms** |
| `hybrid_statement` | 0.6481 | 0.6296 | 0.5227 | 0.5243 | 157 / 198 ms |
| `statement_rerank` | 0.6481 | 0.6296 | 0.4645 | 0.4714 | 1,398 / 1,764 ms |
| `hybrid_statement_rerank` | 0.6296 | 0.5926 | 0.4639 | 0.4650 | 1,466 / 1,951 ms |

### Paired deltas versus `statement`

The interval is a 95% issuer-cluster bootstrap interval. Values are absolute metric differences, not relative percentages.

| Challenger | Δ Recall@10 (95% CI) | Δ AllEvidence@10 (95% CI) | Δ MRR (95% CI) | Δ nDCG@10 (95% CI) |
|---|---:|---:|---:|---:|
| `dense` | -0.0185 [-0.0600, 0.0000] | -0.0370 [-0.1200, 0.0000] | -0.0476 [-0.1064, 0.0011] | -0.0494 [-0.1111, 0.0012] |
| `hybrid_statement` | -0.0370 [-0.1154, 0.0000] | -0.0370 [-0.1154, 0.0000] | -0.0344 [-0.0843, -0.0033] | -0.0393 [-0.0992, -0.0037] |
| `statement_rerank` | -0.0370 [-0.1071, 0.0000] | -0.0370 [-0.1071, 0.0000] | -0.0926 [-0.1646, -0.0221] | -0.0922 [-0.1626, -0.0217] |
| `hybrid_statement_rerank` | -0.0556 [-0.1250, 0.0000] | -0.0741 [-0.1613, 0.0000] | -0.0932 [-0.1649, -0.0228] | -0.0986 [-0.1719, -0.0228] |

Hybrid retrieval was about **1.06×** the `statement` p95 latency and failed the quality comparison. `statement_rerank` and `hybrid_statement_rerank` were about **9.43×** and **10.43×** the `statement` p95, respectively. Their MRR and nDCG intervals are below zero on this development sample. The Cross-Encoder improved neither the release baseline nor the Hybrid result.

The low row-label coverage is a concrete data-quality limitation for lexical retrieval. It may explain part of Hybrid's lack of gain, but the ablation does not establish causality. The retrieved-only result also shows that the current `statement` ranking remains stronger than the tested generic reranker. Do not tune Fusion weights or a replacement model against this same sample and describe it as an independent gain.

## Artifacts and next work

Ignored local artifacts are under `.local/release-20261220/financebench-groq120b-2026-11-23/`. The five scored receipts are named `retrieval-<policy>-dev-score-v2-184340e.json`; their SHA-256 hashes are:

| Policy | Scored receipt SHA-256 |
|---|---|
| `statement` | `37e4cd42d802bd0a27115e1f0390b879a65301a0e0d3d7c08d6fdc6f0e8873e1` |
| `dense` | `7613a3ab02dd2f6c88270cb421ec95a4313bee5fee96745087a418e1c8211513` |
| `hybrid_statement` | `7a480d3dbc8cfee8737ab865edecac738cc124850677ce9ff7db29484c50b896` |
| `statement_rerank` | `3dafd977d11e51da4ad09bbb968c7642c1b0e1ee5baded47c1fd72a792c7a336` |
| `hybrid_statement_rerank` | `cfaa0444a2518979e973d2a15fcf93ae12d6ff7eaede6c306a306dce509eae40` |

Retrieval predictions and paired comparison receipts are also retained locally and were not added to Git.

Next, fix route and requirement losses on the development data without weakening evidence policy, then repeat answer-level scoring on the same frozen split. Keep `statement` as default unless a new, separately justified validation experiment meets the existing paired promotion gate. PFGC final acceptance remains sealed pending the independent reviewer freeze of 10 bilingual intents, gold answers and rubric.

Alternative model research is not performance evidence. The BGE v2 M3 model card documents multilingual reranking and Apache-2.0 licensing; the GTE multilingual reranker card documents 306M parameters, support for 70+ languages and long input; Jina's multilingual reranker card lists a non-commercial license. None has been tested on FilingScope FinanceBench. Do not switch models or change dependencies based on vendor benchmark claims alone. [BGE reranker model card](https://huggingface.co/BAAI/bge-reranker-v2-m3) · [GTE multilingual reranker model card](https://huggingface.co/Alibaba-NLP/gte-multilingual-reranker-base) · [Jina multilingual reranker model card](https://huggingface.co/jinaai/jina-reranker-v2-base-multilingual).

## Follow-up root-cause attribution

A subsequent artifact and source review confirmed that JEV is not on the D8 route or retrieval path. All five arms had identical route/plan/query/scope signatures; 33 questions exited as UNSUPPORTED before retrieval. Among the 27 called questions, Cross-Encoder arms kept the exact same candidate sets as their corresponding non-reranked arms but changed order in 30/31 task calls. The Amcor FY2020 net-receivables case and an observed statement-row mapping gap are documented in the [Astra review request](ASTRA_REVIEW_HYBRID_RERANK_DIAGNOSIS_2026-11-23.md). The review also records the separate answer-level result of 0/39 legacy numeric exact and 0/8 among released numeric answers. Keep the current retrieval policies evaluation-only until Astra reviews the diagnosis and the existing paired promotion gates are met.
