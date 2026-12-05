# M3 — Structural Chunking & Matched 4-Arm Retrieval Ablation

- **Decision:** `statement (retained; no challenger cleared +2 across >=2 issuers gate)`
- **Fixed controls:** P1 frozen corpus (`60` FinanceBench dev questions), `nomic-embed-text-v1.5` (`e9b67630`), `FilingScope`, identical context budget, warm query cache.
- **Promotion rule:** Optional retrieval component promoted only if it adds `>= 2` grounded answers across `>= 2` issuers with `0` losses.

## Stage-by-Stage Matched Comparison

| Arm | Policy | Sections | Grounded / 60 | VERIFIED / 60 | Wrong VERIFIED | Doc Hit | Page Recall@5 | Linked Cells | Warm p50 (ms) | Warm p95 (ms) | Gate |
|---|---|---|---:|---:|---:|---:|---:|---:|---:|---:|---|
| `arm0_statement_default` | `statement` | False | 24/60 | 32/60 | 4 | 37/37 | 32/44 | 27 | 16.2 | 117.24 | BASELINE |
| `arm1_structural_chunks` | `statement` | True | 24/60 | 32/60 | 4 | 37/37 | 32/44 | 27 | 15.62 | 142.76 | RETAIN_SERVING_DEFAULT |
| `arm2_structural_hybrid` | `hybrid_statement` | True | 24/60 | 32/60 | 4 | 37/37 | 32/44 | 27 | 16.32 | 163.89 | RETAIN_SERVING_DEFAULT |
| `arm3_structural_hybrid_rerank` | `hybrid_statement_rerank` | True | 24/60 | 32/60 | 4 | 37/37 | 35/44 | 27 | 30.26 | 3358.18 | RETAIN_SERVING_DEFAULT |

## 3-Stage Oracle Bottleneck Ladder (Remaining Non-Grounded Cases)

| First Recovery Stage | Count |
|---|---:|
| `oracle_span_unavailable` | 6 |
| `routing_or_reader_or_grader` | 30 |

PageIndex remains excluded because document hit is already 100% on routed queries (`stage1_document` recoveries = `0`). Remaining gaps are dominated by disclosure/routing coverage (addressed in M4/M5).

## Reproduction

```powershell
python -m scripts.run_m3_retrieval_ablation --out .local/milestones/m3-retrieval --write-json docs/scorecards/m3_retrieval_ablation.json --write-md docs/scorecards/m3_retrieval_ablation.md
```
