# FilingScope — Retrieval Redesign

## Current decision status — 2026-11-23

Astra approved T5 for implementation. Run FTS5 and MiniLM as separate
comparisons on the current D8 runtime. Keep `statement` as the serving control
until the paired D8 answer and citation evaluation clears the
[promotion criteria](ASTRA_DECISION_HYBRID_AND_FINAL_FREEZE_2026-11-23.md).

## Release choice

Keep `Dense + FinancialStatementRanker` as the release default. Keep raw `dense`
as a genuine control. Do not enable Hybrid Search, Jev, or a Cross-Encoder
Reranker unless a paired evaluation demonstrates a gain on the same candidate
pool without harming evidence completeness, answer safety, or latency.

## Historical P1 retrieval results

| P1 arm | Recall@10 | AllEvidence@10 | MRR@10 | nDCG@5 | Retrieval p95 |
|---|---:|---:|---:|---:|---:|
| Dense | **0.4167** | **0.3733** | **0.2496** | **0.2442** | **122 ms** |
| Hybrid RRF | 0.3167 | 0.2600 | 0.1315 | 0.1287 | 1,728 ms |
| Hybrid + Cross-Encoder | 0.3100 | 0.2600 | 0.2044 | 0.1897 | 2,053 ms |

At depth 50, the Dense/BM25 candidate union recovered some additional gold
pages, but equal RRF displaced stronger Dense results. A weighted fusion
experiment still did not beat Dense Recall@10. A separate statement-ranking
ablation improved grounded answers from 14/17 to 17/17 on its tested cohort;
that result is development evidence, not independent acceptance.

## Retrieval contract

1. Keep 450-token chunks with 75-token overlap, immutable document/chunk/page
   identities, and the pinned Nomic document/query prefixes.
2. Resolve issuer aliases, period, metric, units, and operation before search.
   Translate Vietnamese once while preserving dates, signs, and financial
   atoms. Hard-filter only explicit or unambiguous scopes.
3. Use exact Dense search and the existing scoped statement candidate pool.
   Expand a table hit only to its physical page, row label, column header,
   unit declaration, and cells needed to verify the requested operand.
4. Keep direct table/SEC workers in end-to-end runs. Measure pure retrieval
   separately so worker evidence is not misreported as retriever recall.
5. Construct evidence per requirement. Retain every required operand even if
   cells share a PDF page; deduplicate pages only for page-level metrics.
6. For recognized narrative-driver requests, use a bounded deterministic query
   expansion and search within the resolved filing scope. On the AutoZone FY2026
   development filing, focused sales-driver and capex-driver queries placed the
   source chunks at ranks 7 and 5; the unexpanded questions did not put them in
   the ten-candidate pool. Coverage then extracts one exact sentence with its
   physical page, period, and source URL. The verifier releases only that
   sentence. This two-question development result needs validation on other
   issuers before it supports a general retrieval claim.

## Approved hybrid challenger

The proposed bounded challenger is an offline SQLite FTS5 sidecar keyed by the
same `chunk_id` and corpus hash. Use `row_label`, `heading`, and `body` with
BM25 weights 3/2/1; apply document scope before limiting; combine Dense top 100
and sparse top 20; deduplicate; normalize channel scores within each query;
fuse `0.8 * dense + 0.2 * sparse`; and apply existing statement priority to the
best 100. This is not release behavior yet.

Test MiniLM on both the statement and hybrid top-20 pools on development.
A fixed pool can improve rank even when candidate recall is flat. Preserve
financial priorities and compare each reranked result against its own pool.

Promote at most one challenger after validation shows at least two additional
fully grounded answers from two issuers, no increase in incorrect releases, no
drop in AllEvidence@10, and warm retrieval p95 no more than 1.25x the `statement`
baseline. Use paired issuer-cluster bootstrap with 10,000 resamples. Apply the
claim, operand, citation and regression checks in the Astra decision above.
A tie, failure or incomplete comparison retains `statement`.

## Other candidates

- Query expansion: deterministic financial aliases only; avoid generated
  query-documents that can introduce issuers, periods, or metrics.
- Parent/context expansion: use real headings and adjacent text only when a
  cited passage needs it. Do not add an LLM-generated index by default.
- Financial embedding replacements, SPLADE, and multilingual rerankers: defer
  until measured candidate recall remains the dominant failure.
- Agentic retrieval: keep the bounded LangGraph workers; retry only a named
  missing requirement within the route budget.
- Jev: keep in evaluation only. It has not changed Python policy outcomes in
  the recorded live cohort.

Historical evidence is summarized in
[`RETRIEVAL_BENCHMARK_RESULTS.md`](RETRIEVAL_BENCHMARK_RESULTS.md) and
[`RETRIEVAL_DIAGNOSTICS_RESULTS.md`](RETRIEVAL_DIAGNOSTICS_RESULTS.md).
