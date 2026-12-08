# M40 — Next-Period & Restatement Diff Workflow Rehearsal

- **Implementation:** `src/runtime/credit_review_memo.py` (`MetricRevisionDelta`, `MemoRevisionComparison`, `reconcile_memo_with_new_filing`)
- **Regression Suite:** `tests/test_m40_restatement_and_next_period_diff.py` (`4/4` PASS, `$0.00` LLM)

## Acceptance Matrix (4 Historical Filing Scenarios)

| # | Scenario | Decision Returned | Approved Memo at Old `knowledge_as_of` | New Draft Created? | Side-by-Side 2-Source Diff |
|---:|---|---|---|---|---|
| 1 | **Duplicate filing** (same SHA-256 & values) | `NOOP_DUPLICATE_FILING` | 100% preserved immutably | No (`None`) | `impacted_metric_ids=()` |
| 2 | **Number changed** (restatement `10-K/A` `14,694 → 14,680`) | `DRAFT_CREATED_NUMERIC_CHANGE` | 100% preserved immutably | Yes (`approval=None`, new fingerprint) | `AMCOR_2023_10K` vs `AMCOR_2023_10KA` |
| 3 | **Disclosure-only changed** (numbers identical, footnote updated) | `DRAFT_CREATED_DISCLOSURE_ONLY` | 100% preserved immutably | Yes (`approval=None`) | `change_kind=disclosure_only_changed` |
| 4 | **Post-cutoff revision** (`published_at > knowledge_as_of`) | `DEFERRED_POST_CUTOFF` | 100% preserved immutably | No (`None`) | `impacted_metric_ids=()` |

## Next-Cycle Upgrade Decision Gate (Post-M39)
- Do **NOT** invest in fine-tuning, visual retrieval, ANN/Qdrant tuning, standalone evidence graph, or Langfuse unless M39 human pilot data empirically proves a bottleneck (`AUD-11` deferred-with-trigger policy remains active).
