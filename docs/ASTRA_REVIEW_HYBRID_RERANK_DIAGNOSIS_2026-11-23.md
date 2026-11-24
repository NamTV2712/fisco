# Astra Review Request — Hybrid Search, Cross-Encoder, and Route Attribution

> **Update 2026-11-24:** The post-fix paired answer-level comparison is now
> complete. See
> [ASTRA_REVIEW_ANSWER_LEVEL_HYBRID_RERANK_2026-11-24.md](ASTRA_REVIEW_ANSWER_LEVEL_HYBRID_RERANK_2026-11-24.md)
> for current answer coverage, citation-page effects, latency, the confirmed
> geographic-scope overrelease, and its fix. This document preserves the
> 2026-11-23 retrieval-only diagnosis.

**Date:** 2026-11-23

**Purpose:** Give GPT-6.2 Astra an evidence-based handoff to verify the retrieval findings, investigate the remaining defects, and choose the next implementation path.

**Scope:** FinanceBench development only. No PFGC final acceptance questions, gold labels, predictions, or scores were opened or used.

## Decision requested

Please independently review the source and artifacts, then decide which work should happen next:

1. Repair answer-level correctness and financial statement row mapping before further retrieval tuning.
2. Continue Hybrid Search experiments by improving sparse candidates and table-aware metadata.
3. Replace or redesign the Cross-Encoder path, then compare it on identical candidate pools.
4. Recover eligible request coverage currently stopped by the ComplexityRouter.

Please specify the order, bounded code changes, paired evaluation, release gates, and any issue that needs a separate Astra architecture decision. Keep the runtime default on statement unless new evidence meets the existing promotion gate. Do not unseal or evaluate the PFGC final cohort before independent reviewer freeze.

## Executive assessment

The Hybrid and Cross-Encoder policies ran successfully. “Failure” here means lower ranking quality and substantially higher retrieval latency, not an exception or a missing model call.

JEV did not route or reject any request in this experiment. The D8 runner calls the rule-based ComplexityRouter directly; JevCandidateObserver is an optional policy observer exercised by a separate G5 observer evaluation. Every retrieval arm had identical route, plan, query, and scope for all 60 questions.

The router is still a major coverage limitation: 33/60 questions were marked UNSUPPORTED and therefore made no retrieval call. This reduces end-to-end retrieval coverage, but cannot explain why Hybrid or reranking lost relative to statement because those 33 outcomes were identical across all five arms.

On the 27 questions that did call retrieval, Hybrid did not add gold-page recall at depth 100 for any case. Reranking retained the same complete candidate set in 31/31 task calls, but changed ordering in 30/31. The Cross-Encoder lowered MRR both when reranking statement candidates and when reranking Hybrid candidates. A concrete Amcor case shows the correct balance-sheet page falling from rank 1 to rank 5 despite being in the same candidate pool.

There is a second baseline-quality issue: the FinancialStatementRanker has no nonzero-priority candidate in 14/31 task calls that do have quantitative requirement slots. For Amcor’s FY2020 net receivables question, the parser recognizes the balance-sheet page but does not emit the Trade receivables, net row as current_net_accounts_receivable. The default statement policy therefore does not protect this correct page with a table-slot priority in that case.

The broader answer-level baseline is also not acceptable: numeric exact accuracy is 0/39 overall and 0/8 among released numeric answers. All eight released numeric answers were marked VERIFIED despite unit-scale or calculation omissions. Retrieval tuning alone cannot resolve these defects.

## Experiment provenance

- Dataset: frozen FinanceBench public development split, 60 English questions and 11 issuers.
- Retrieval-only prediction revision: 182421353a3fb19789ca5af27762b35473fbf730.
- Scoring and paired-comparison code revision: 184340e.
- Frozen corpus SHA-256: 9f45dcd8586fe1f52a8b5b48c0dfeeb201498c166f78b01a5a3acd6c00662c48.
- Runtime workspace SHA-256: fdb308528b5099ee07f19f124727e22d99fc45cd391d417735522936f7af83ed.
- Question split SHA-256: 11eb14110e0404c6c42af57e1ed0c2987195a8c3bd2adbcb4854de8dedaab4d4.
- Sparse sidecar manifest SHA-256: 8b5870c710ff17bb2e3897a0e076a6922564f5e986efdc7c58ed81250ba0207c.
- Cross-Encoder: cross-encoder/ms-marco-MiniLM-L-6-v2, revision 233902d25c440f23af6f7d6e94d2946bac0bee0a, CPU inference.
- Retrieval prediction and comparison receipts are retained under .local/release-20261220/financebench-groq120b-2026-11-23/ and are not checked into Git.
- Paired intervals use 10,000 issuer-cluster bootstrap resamples with seed 20261123. The called slice contains 27 questions across 11 issuers.
- The retrieval-only ablation made no provider calls. A separate answer-level baseline used Groq openai/gpt-oss-120b.

The D8 retrieval report contains the complete policy definitions, scored receipt hashes, latency protocol, and historical comparison: [D8 Hybrid Retrieval Results](D8_HYBRID_RETRIEVAL_RESULTS_2026-11-23.md).

## What is in the active retrieval path

The D8 prediction runner invokes ComplexityRouter.route, skips retrieval when the selected path is UNSUPPORTED, then invokes the configured FrozenDenseRetriever once per planned task. The runner records the route reason, planned task, query, document scope, candidate IDs, retrieval scores, and latency. See [the D8 runner](../scripts/run_d8_retrieval_ablation.py#L69), [ComplexityRouter](../src/agent/complexity_router.py#L429), and [FrozenDenseRetriever](../src/retrieval/frozen_dense.py#L85).

JevCandidateObserver lives in [jev_observer.py](../src/policy/jev_observer.py#L70). A repository call-site search found the only use outside its definition and tests in the separate G5 evaluation script, scripts/run_g5_offline_observers.py. It has no route-selection or authorization field. The D8 ablation does not import or invoke it. Thus JEV is not responsible for the D8 unsupported cases or the pairwise Hybrid/reranker deltas.

## Route and coverage findings

Across the same 60 questions, all five policies had identical route counts:

| Route disposition | Questions | Retrieval behavior |
|---|---:|---|
| FAST | 22 | Scoped retrieval tasks were executed |
| RESEARCH | 5 | Scoped retrieval tasks were executed |
| UNSUPPORTED | 33 | No retrieval plan or retrieval call |

The 33 unsupported route reason codes were:

| Reason code | Count |
|---|---:|
| metric_not_recognized | 25 |
| operation_missing_required_period_scope | 6 |
| percentage_requires_one_entity_and_period | 2 |

There were 31 task calls from the 27 questions that entered a retrieval path. All 31 calls had nonempty document scope. The scope sizes were one document for 23 calls, two documents for three calls, three documents for four calls, and five documents for one call.

The 33 unsupported cases are not yet adjudicated as 33 false rejections. They mix statement metrics outside the current alias set, multi-year operations, and narrative or event questions that may be outside this demo’s supported answer contract. Examples include effective-tax-rate change, net AR and adjusted EBITDA aliases, acquisitions, registered debt securities, legal disclosures, geographic operations, and a three-year average. Astra should decide which cases match the four product flows and which should remain typed abstentions. Do not force every unknown metric into research.

The route is a coverage issue, not an explanation for the pairwise retrieval loss: all five arms made exactly the same route, task, query, and scope decisions on every question. The route counts are encoded in the per-case receipts, and the route gate is explicit in the D8 runner.

## Retrieval metrics

### All 60 questions

This system-level view counts each UNSUPPORTED route as having no retrieved evidence.

| Policy | Recall@10 | AllEvidence@10 | MRR | nDCG@10 | Retrieval-call p95 |
|---|---:|---:|---:|---:|---:|
| statement | 0.3083 | 0.3000 | 0.2507 | 0.2536 | 187 ms |
| dense | 0.3000 | 0.2833 | 0.2293 | 0.2314 | 127 ms |
| hybrid_statement | 0.2917 | 0.2833 | 0.2352 | 0.2360 | 198 ms |
| statement_rerank | 0.2917 | 0.2833 | 0.2090 | 0.2121 | 1,764 ms |
| hybrid_statement_rerank | 0.2833 | 0.2667 | 0.2087 | 0.2093 | 1,951 ms |

Recall@100 is 0.4167 for every arm. The 33 identical no-call cases reduce all-question coverage, but do not cause the relative score differences.

### The 27 questions that invoked retrieval

| Policy | Recall@10 | AllEvidence@10 | MRR | nDCG@10 | Retrieval-call p50 / p95 |
|---|---:|---:|---:|---:|---:|
| statement | 0.6852 | 0.6667 | 0.5571 | 0.5636 | 131 / 187 ms |
| dense | 0.6667 | 0.6296 | 0.5095 | 0.5142 | 84 / 127 ms |
| hybrid_statement | 0.6481 | 0.6296 | 0.5227 | 0.5243 | 157 / 198 ms |
| statement_rerank | 0.6481 | 0.6296 | 0.4645 | 0.4714 | 1,398 / 1,764 ms |
| hybrid_statement_rerank | 0.6296 | 0.5926 | 0.4639 | 0.4650 | 1,466 / 1,951 ms |

Every policy has the same per-question gold-page Recall@100 and AllEvidence@100 as statement across the 27 called questions. Hybrid therefore added no gold-page recovery at this candidate depth in this sample.

The exact paired deltas versus statement are:

| Policy | Δ Recall@10 (95% CI) | Δ AllEvidence@10 (95% CI) | Δ MRR (95% CI) | Δ nDCG@10 (95% CI) |
|---|---:|---:|---:|---:|
| dense | -0.0185 [-0.0600, 0.0000] | -0.0370 [-0.1200, 0.0000] | -0.0476 [-0.1064, 0.0011] | -0.0494 [-0.1111, 0.0012] |
| hybrid_statement | -0.0370 [-0.1154, 0.0000] | -0.0370 [-0.1154, 0.0000] | -0.0344 [-0.0843, -0.0033] | -0.0393 [-0.0992, -0.0037] |
| statement_rerank | -0.0370 [-0.1071, 0.0000] | -0.0370 [-0.1071, 0.0000] | -0.0926 [-0.1646, -0.0221] | -0.0922 [-0.1626, -0.0217] |
| hybrid_statement_rerank | -0.0556 [-0.1250, 0.0000] | -0.0741 [-0.1613, 0.0000] | -0.0932 [-0.1649, -0.0228] | -0.0986 [-0.1719, -0.0228] |

The direct Cross-Encoder comparison inside Hybrid is also available in the local paired-comparison receipt, SHA-256 720d8fac29863001dd925f872501231d417df5150c3a336256a1bd3ab1ceebd8:

| Change | Δ Recall@10 (95% CI) | Δ AllEvidence@10 (95% CI) | Δ MRR (95% CI) | Δ nDCG@10 (95% CI) |
|---|---:|---:|---:|---:|
| hybrid_statement → hybrid_statement_rerank | -0.0185 [-0.1167, 0.0962] | -0.0370 [-0.1515, 0.0870] | -0.0589 [-0.1244, -0.0003] | -0.0593 [-0.1370, 0.0179] |

The MRR interval for this direct Hybrid comparison only narrowly excludes zero; the other intervals cross zero. Treat this as a small development diagnostic, not a robust general claim.

Retrieval p95 is about 1.06 times statement for Hybrid, 9.43 times for statement_rerank, and 10.43 times for hybrid_statement_rerank. Cross-Encoder output scores are present in the prediction receipts, so the model did run.

## Candidate and rank-order attribution

### The router did not change between policies

Per-policy receipt comparison found zero route, plan, query, or scope mismatches against statement across all 60 questions. The 33 no-call cases and the 31 task calls are identical in every arm. This rules out JEV and route drift as the cause of the relative Hybrid/reranker score reduction.

### The Cross-Encoder changes order, not candidate membership

Across 31 task calls:

| Comparison | Same complete candidate set | Ordering changed |
|---|---:|---:|
| statement → statement_rerank | 31/31 | 30/31 |
| hybrid_statement → hybrid_statement_rerank | 31/31 | 30/31 |

The case-level MRR comparison on the 27 called questions gives:

| Comparison | Worse | Better | Tied |
|---|---:|---:|---:|
| statement → statement_rerank | 8 | 2 | 17 |
| hybrid_statement → hybrid_statement_rerank | 7 | 2 | 18 |
| statement → hybrid_statement | 8 | 3 | 16 |
| statement → hybrid_statement_rerank | 10 | 3 | 14 |

This isolates reranking as an ordering regression in this sample. It is not loss of candidates at the route boundary.

### Concrete table-evidence failure: Amcor FY2020 net receivables

FinanceBench case financebench_id_03882 asks for Amcor FY2020 net accounts receivable, using the balance sheet. The gold evidence is physical page 49. The scoped task query and document scope are identical across arms.

| Policy | Gold page rank | Cross-Encoder score for page 49 |
|---|---:|---:|
| statement | 1 | — |
| dense | 1 | — |
| hybrid_statement | 1 | — |
| statement_rerank | 5 | -3.0096 |
| hybrid_statement_rerank | 5 | -3.0096 |

The same Cross-Encoder scores are assigned in both rerank arms. It ranks Amcor page 50, a cash-flow statement containing a change in trade receivables, above page 49, the balance sheet containing the exact Trade receivables, net balance. The model therefore confuses a related phrase in a different financial statement with the requested balance-sheet amount in this example.

This is direct evidence of a table/statement-type relevance error for one case; it does not prove the same mechanism explains every degraded case. It is consistent with a generic MS MARCO reranker receiving raw chunk text without typed statement, row, column, period, or unit features.

### FTS5 is mostly reordering Dense candidates in this sample

Across the 31 task calls, the final Hybrid top-100 added 28 per-task candidate entries whose IDs were absent from the corresponding Dense/statement top-100; this count is summed by task and does not deduplicate an ID reused by a different query. Fourteen tasks had no unique additions; the remaining 17 tasks added one to four candidates. Every called question retained exactly the same gold-page Recall@100 and AllEvidence@100 after fusion.

The sidecar reports row-label metadata on only 0.90% of 28,849 chunks and inherited heading metadata on 98.15%. It searches row_label, heading, and body with BM25 weights 3, 2, and 1; its query builder ORs normalized query tokens and adds a small fixed alias set. These facts make sparse feature coverage and query formulation reasonable investigation targets, but the current run does not establish either as the cause of the Hybrid result.

### The statement baseline has a measured table-mapping gap

The D8 statements policy attaches FinancialStatementRanker when a document scope is supplied. Its ranker derives requested slots from EvidenceRequirementExtractor, parses candidate source pages, and boosts only candidates with a matching parsed slot.

On the 31 task calls:

- 29 task queries produced quantitative statement slots.
- 15/31 task calls had at least one top-100 candidate with nonzero statement priority.
- 14/29 calls with a quantitative slot had no candidate with nonzero priority.
- Two calls had no quantitative slot because they asked for industry or business-segment disclosure.

For financebench_id_03882, the extractor correctly produces current_net_accounts_receivable for FY2020. The physical page 49 is parsed as a recognized balance sheet, but parse_statement_columns emits cash, total assets, and liabilities and omits the Trade receivables, net row. Consequently that exact candidate receives priority zero. This is a parser/metric mapping gap, not a routing or JEV issue.

Therefore the pairwise experiment still shows that the current statement policy is the strongest tested implementation on this split, but it does not show that all intended statement-slot ranking behavior is functioning. Astra should decide whether to repair and re-baseline this behavior before choosing Hybrid fusion settings.

## Separate answer-level findings

The answer-level baseline receipt uses Groq openai/gpt-oss-120b and the statement policy. Its score file SHA-256 is e6a47a63b66be2e03c53c01055991570853fec97445bf8b781fc6b5593e75f86.

- Statuses over 60 questions: 10 VERIFIED, 17 ABSTAIN, 33 UNSUPPORTED.
- Legacy numeric exact: 0/39 overall; 0/8 among released numeric answers.
- All eight released numeric answers are marked VERIFIED by runtime, even though their required value, unit, or operation is incomplete.

| Case | Observed release defect |
|---|---|
| financebench_id_03282, Netflix FY2017 current liabilities in USD millions | Reports USD 5,466,312,000 instead of answering in the requested millions scale |
| financebench_id_03531, Nike FY2019 current assets in USD millions | Reports USD 16,525,000,000 instead of the requested millions scale |
| financebench_id_04209, Costco FY2021 total assets in USD millions | Reports USD 59,268,000,000 instead of the requested millions scale |
| financebench_id_04672, 3M FY2018 net PP&E in USD billions | Reports USD 8,738,000,000 instead of the requested billions scale |
| financebench_id_05718, American Water Works FY2020 dividends paid in USD billions | Reports negative USD 389,000,000, with both requested scale and payout sign unresolved |
| financebench_id_04254, American Water Works FY2021 unadjusted EBITDA | Releases operating income only; omits D&A and the requested sum |
| financebench_id_04458, Netflix FY2015 unadjusted EBITDA margin | Releases operating income only; omits D&A, revenue denominator, and margin |
| financebench_id_04481, PepsiCo FY2022 unadjusted EBITDA margin | Releases operating income only; omits D&A, revenue denominator, and margin |

The scale defects are consistent with normalized base-dollar values being rendered without honoring the requested display unit. The EBITDA defects are consistent with requirement extraction collapsing the user request to operating_income and then verifying that narrower fact. These are observations and likely causes; Astra should confirm the exact source path before implementation.

The full answer-level receipt records are under .local/release-20261220/financebench-groq120b-2026-11-23/. No retrieval-policy-specific answer-generation arm has been evaluated, so the retrieval ranking metrics must not be presented as answer-quality improvements.

## Why this differs from the historical P1 reranker result

The historical P1 retrieval-only benchmark reported MRR@10 of 0.1315 for equal RRF and 0.2044 after Cross-Encoder reranking, while Dense remained higher at 0.2496. That result came from the older Qdrant/BM25/lexical-ladder candidate pipeline, an RRF candidate pool, and a Cross-Encoder pool of 50 over the full public sample. See [historical retrieval results](RETRIEVAL_BENCHMARK_RESULTS.md) and [retrieval diagnostics](RETRIEVAL_DIAGNOSTICS_RESULTS.md).

The D8 test uses a different runtime and question population: frozen NumPy Dense top-100, FTS5 top-20, weighted 0.8/0.2 fusion, statement-slot priority, a Cross-Encoder pool of 20, and route-gated retrieval on only 27 of the 60 development questions. The Cross-Encoder revision is the same, but the initial candidate order, candidate contents, scope, reranker pool, timing protocol, and evaluated questions differ.

These results do not establish a universal Cross-Encoder regression or contradict each other. They show that the model helped reorder the older RRF candidate pool but hurt ranking under the current D8 policies. Astra should require an identical-candidate-pool ablation before attributing the difference to a model defect or selecting a replacement.

## Confirmed facts, plausible explanations, and open questions

| Item | Confidence | Evidence and limit |
|---|---|---|
| JEV did not drop or route D8 requests | Confirmed | D8 runner directly calls ComplexityRouter; JevCandidateObserver is not imported or called there. |
| Router no-call coverage lowers the all-question score | Confirmed | 33/60 routes are UNSUPPORTED with zero tasks in every policy. |
| Router explains the Hybrid/reranker pairwise difference | Rejected | Route, plan, query, and scope signatures are identical across arms. |
| Cross-Encoder is associated with lower ranking quality on this development sample | Confirmed for these runs | Same candidates, changed ordering, lower paired MRR/nDCG versus statement; limited to 27 called questions and 11 issuers. |
| Cross-Encoder generally misunderstands financial statements | Plausible, not established | Amcor page 50 outranks the exact balance-sheet page 49; requires more labeled cases and alternative query/document representations. |
| FTS5 lacks useful table metadata | Plausible, not established | Row-label coverage is 0.90%; row content still exists in body text, and no causal ablation isolated this field. |
| Statement ranker fully represents the release baseline | False in at least one concrete case | Amcor page 49 is recognized as a balance sheet but its receivable row is absent from parsed values and gets priority zero. |
| Correcting retrieval alone will fix answer accuracy | Rejected | All eight released numeric answers have unit or operation defects; no answer-level arm-by-policy comparison exists. |

## Recommended decision sequence for Astra to consider

1. Keep statement as the release default; retain Hybrid and Cross-Encoder as evaluation-only policies. Do not promote the current FTS5 fusion or MS MARCO reranker from these results.
2. Decide whether answer correctness is the next release blocker. The 0/8 released-numeric result suggests first repairing requested-unit rendering, operation coverage for defined calculations, operand citations, and verification of the complete requested operation.
3. Repair and measure statement-row mapping, starting with Trade receivables, net → current_net_accounts_receivable and a regression for Amcor FY2020 page 49. Repeat the same frozen retrieval split so the statement baseline is known to have working slot ranking.
4. Adjudicate the 33 unsupported cases against the four advertised flows. Add explicit, bounded routes only for supported intent families; preserve unsupported exits for out-of-scope requests and missing periods.
5. If Hybrid remains a priority, instrument the FTS top-20 union and per-channel contributions, then test one change at a time: financial alias/query normalization, table row/column/unit context, or a better licensed reranker. Compare on the same query, scope, candidate IDs, scoring protocol, and host. Measure retrieval and answer-level outcomes separately.
6. Test any replacement reranker first on the fixed candidate pools, including the exact Amcor table example and similar wrong-statement negatives. A reranker should improve grounded answer and citation results without increasing incorrect releases. Measure end-to-end p95 and CPU/RSS; the current Cross-Encoder is roughly 9–10 times slower.
7. Promote no challenger until the existing validation gate is met on the 45-question validation split and the sealed PFGC final set remains untouched until reviewer freeze.

This is an engineering recommendation for sequencing, not a claim that Hybrid Search has no value. FTS5 did add some new candidates and correctly surfaced the Amcor page in the non-reranked Hybrid arm. The measured issue is that the current fusion did not improve gold recall at depth 100, and the tested reranker then demoted relevant statement pages.

## Astra review prompt

Act as the independent GPT-6.2 Astra technical decision reviewer for FilingScope. Verify this report against the source and local receipts, paying particular attention to the D8 route gate, the candidate-set comparisons, the statement-row priority diagnostic, and the Amcor FY2020 counterexample. Decide the next work sequence and state concrete file-level tasks, paired validation, and acceptance criteria. Explicitly decide whether answer correctness, financial row mapping, route coverage, Hybrid fusion, or Cross-Encoder redesign should be done first. Preserve the current statement default unless evidence supports promotion. Do not open, score, predict on, or unseal the PFGC final cohort before the independent reviewer freezes its bilingual intents, gold answers, and rubric. Do not claim a production-quality gain from retrieval-only metrics.
