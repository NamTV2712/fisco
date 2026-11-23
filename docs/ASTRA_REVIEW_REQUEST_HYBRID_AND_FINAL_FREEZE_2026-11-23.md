# Astra review request — Hybrid/Reranker priority and final cohort freeze

Date: 2026-11-23
Branch baseline: `main` at `ed211bf`
Status: decision requested; no retrieval-policy change made

## User direction

The user explicitly wants Hybrid Search and a Reranker prioritized to improve
retrieval strength and answer accuracy. The current plan labels the FTS5 hybrid
and reranker work “deferred/optional.” That wording does not reflect the user's
priority. Review the scope and promotion decision before the next T5
implementation step.

## Evidence to weigh

The checked-in P1 retrieval-only benchmark uses 150 FinanceBench questions and
84 PDFs. It compares an older Qdrant/BM25/RRF pipeline on a frozen P1 index; it
does not evaluate the proposed FTS5 settings or the current D8 `statement`
answer path.

| P1 arm | Recall@10 | AllEvidence@10 | MRR@10 | nDCG@5 | Retrieval p95 |
|---|---:|---:|---:|---:|---:|
| Dense | **0.4167** | **0.3733** | **0.2496** | **0.2442** | **122 ms** |
| Hybrid RRF | 0.3167 | 0.2600 | 0.1315 | 0.1287 | 1,728 ms |
| Hybrid + Cross-Encoder | 0.3100 | 0.2600 | 0.2044 | 0.1897 | 2,053 ms |

The reranker improved MRR and nDCG over equal RRF but remained below Dense on
these retrieval metrics and was slower. At candidate depth 50, Dense recall was
0.6989; the union of Dense and BM25 candidates reached 0.7256. This shows some
complementary sparse evidence, while the tested RRF fusion displaced stronger
Dense top results. Weighted RRF reached 0.3800 Recall@10, still below Dense.

These results support retaining Dense as the control and rejecting automatic
promotion of the old RRF configuration. They do not demonstrate that the
planned SQLite FTS5 challenger cannot improve D8 grounded answers.

Sources: [`RETRIEVAL_BENCHMARK_RESULTS.md`](RETRIEVAL_BENCHMARK_RESULTS.md),
[`RETRIEVAL_DIAGNOSTICS_RESULTS.md`](RETRIEVAL_DIAGNOSTICS_RESULTS.md), and
[`RETRIEVAL_REDESIGN.md`](RETRIEVAL_REDESIGN.md).

## Proposed T5 experiment for review

The existing design proposes an immutable SQLite FTS5 sidecar keyed by the
same `chunk_id` and corpus fingerprint:

- Index `row_label`, `heading`, and `body`, with BM25 weights 3, 2, and 1.
- Retrieve Dense top 100 and sparse top 20 within the same resolved scope.
- Deduplicate by `chunk_id`, normalize each channel per query, and test the
  fixed `0.8 × Dense + 0.2 × sparse` fusion followed by statement priority.
- Run the pinned MiniLM Cross-Encoder on the best 20 only if the hybrid pool
  recovers additional gold evidence on development.
- Record source candidates, per-channel scores, scopes, physical pages,
  timings, final evidence, answer claims, citations, and provider usage.

The prior validation gate requires at least two additional fully grounded
answers from two issuers, no increase in incorrect releases, no drop in
AllEvidence@10, and warm retrieval p95 at most 1.25× the `statement` baseline.
It also calls for issuer-cluster paired bootstrap. This is a proposed gate, not
a measured outcome.

## Decisions requested from Astra

1. Should T5 become a required experiment for this release increment, rather
   than remain deferred? The user's stated priority is to evaluate and use
   Hybrid + Reranker to improve accuracy.
2. Should `statement` stay the serving default until the D8 answer-level gate
   passes, or should Hybrid + Reranker be required in the release path even if
   the paired experiment regresses the historical retrieval metrics?
3. Is the fixed FTS5 design above the right first challenger? Should sparse
   retrieval recover candidates while preserving Dense top results, before
   fusion or reranking, to avoid repeating the old RRF failure mode?
4. Should the existing 1.25× latency cap and two-issuer answer gain remain the
   promotion gate? If changed, specify observable quality and latency limits
   before looking at validation results.
5. Should T5 run before the one-time sealed PFGC acceptance, or can it proceed
   in parallel while the independent reviewer prepares the final cohort?

**Working recommendation for Astra to accept or revise:** make the FTS5 hybrid
and bounded reranker comparison a required development task, honoring the
user's priority, while retaining `statement` as the serving default until a
paired D8 grounded-answer and citation evaluation clears a predeclared gate.
Do not claim an accuracy gain from retrieval-only recall or from an LLM judge
alone.

## Separate gate: PFGC final cohort review

Performance Food Group FY2026 remains the selected final source. The
label-free indexed runtime bundle exists, but there is no final score. Before
the sole final Groq run, an independent reviewer must:

- Verify exposure, aliases/successors, filing identity, source PDF, and the
  current 72-CIK / 94-document crosswalk.
- Freeze 10 intents (3 lookups, 2 calculations, 2 narratives, 3 negatives),
  each with EN and VI questions, for 20 prediction rows.
- Freeze and hash the answer key and rubric separately from the label-free
  prediction inputs; sign the review and provide the operator only the
  questions and freeze receipt.

No PFGC questions, labels, gold, predictions, or scores were read or produced
in the current work. Astra may review readiness and identify missing checks,
but this request does not substitute for the independent reviewer's sign-off.
See the [release-cohort decision and reviewer handoff](ASTRA_HANDOFF_RELEASE_COHORT_2026-11-23.md)
for the source and exposure receipts.

## Current Windows rehearsal evidence

On a detached clean worktree at `ed211bf`, `uv sync --locked --python 3.12`
created a new venv and installed 94 packages. With the already prepared,
label-free PG/Cisco generation and existing tokenizer/model caches, `demo.ps1`
cold-start and warm-restart succeeded. `GET /api/workspace` returned two
documents and the `statement` policy. `demo.ps1 -Rollback` reactivated the
previous generation and the server loaded it; the prepare command then
re-promoted the content-fingerprinted generation. This is clean-checkout
evidence on the existing Windows host, not a fresh-host or cold-network
acceptance run. No question was sent during those startup/rollback checks.

A later live API smoke harness stopped after it failed to parse one terminal
NDJSON event. It produced no receipt or quality score, and the server was
stopped. Treat that attempt as inconclusive; repair the client harness before
counting any bilingual flow. No final-cohort evaluation was run.

After Astra returns the decisions above, resume the active implementation goal
from this document. Preserve the current `statement` behavior and all existing
receipts while carrying out the selected comparison.
