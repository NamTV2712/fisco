# FilingScope — Retrieval Redesign

## Current decision status — 2026-11-23

The user has asked that Hybrid Search and a Reranker be prioritized to improve
accuracy. The historical P1 results below compare the older Qdrant/RRF pipeline
on retrieval metrics; they do not evaluate the proposed FTS5 challenger in the
D8 `statement` answer path. T5 is therefore **open for Astra review**, not
closed as unnecessary. Keep `statement` as the serving control until a paired
D8 answer-level and citation evaluation supports promotion. See the
[Astra decision request](ASTRA_REVIEW_REQUEST_HYBRID_AND_FINAL_FREEZE_2026-11-23.md).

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

## Proposed hybrid challenger (Astra review pending)

The proposed bounded challenger is an offline SQLite FTS5 sidecar keyed by the
same `chunk_id` and corpus hash. Use `row_label`, `heading`, and `body` with
BM25 weights 3/2/1; apply document scope before limiting; combine Dense top 100
and sparse top 20; deduplicate; normalize channel scores within each query;
fuse `0.8 * dense + 0.2 * sparse`; and apply existing statement priority to the
best 100. This is not release behavior yet.

Test the existing MiniLM Cross-Encoder only if the hybrid pool recovers extra
development gold evidence. Rerank at most 20 candidates and compare against
the same pool without the model. On a tie, keep `statement`.

Promote at most one challenger after validation shows at least two additional
fully grounded answers from two issuers, no increase in incorrect releases, no
drop in AllEvidence@10, and warm retrieval p95 no more than 1.25x the `statement`
baseline. Use paired issuer-cluster bootstrap with 10,000 resamples. If this
gate fails, retain `statement` as the serving control; Astra should decide
whether to test a different hybrid candidate or revise the promotion gate.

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
