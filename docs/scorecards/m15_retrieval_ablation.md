# M15 | Oracle Bottleneck Diagnosis & Matched 2×2 Retrieval Ablation

## 1. Matched 2×2 Ablation (`current_chunks` vs `structure_preserving_chunks` × `m12_reader` vs `m14_reader`)

Identical PDF bytes, filing filters, candidate pool, context budget, offline CPU hardware, `0` LLM calls, `$0.00` cost.

| Arm | Strict (M6 grader) | VERIFIED | Reopenable Located | Wrong VERIFIED | Doc Hit | Page Recall@5 | Warm p50 | Warm p95 |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| `current_chunks__m12_reader` | 31/60 | 47/60 | 47/47 | 6 | 53/53 | 38/63 | 33.41 ms | 238.39 ms |
| `structure_chunks__m12_reader` | 31/60 | 47/60 | 47/47 | 6 | 53/53 | 38/63 | 32.48 ms | 229.47 ms |
| `current_chunks__m14_reader` | 33/60 | 52/60 | 52/52 | 6 | 57/58 | 40/70 | 42.08 ms | 257.73 ms |
| `structure_chunks__m14_reader` | 33/60 | 52/60 | 52/52 | 6 | 57/58 | 40/70 | 44.5 ms | 237.7 ms |

## 2. Three-Stage Oracle Bottleneck Diagnosis (Remaining 8 Non-VERIFIED SEC Dev60 Cases)

| Case | Issuer | Normal Retrieval | Oracle Page | Oracle Span | Primary Bottleneck |
|---|---|---|---|---|---|
| `financebench_id_00702` | Pfizer | `UNSUPPORTED` | `UNSUPPORTED` | `UNSUPPORTED` | `reader_or_policy` |
| `financebench_id_00807` | 3M | `PARTIAL` | `PARTIAL` | `ABSTAIN` | `reader_or_policy` |
| `financebench_id_01009` | PepsiCo | `ABSTAIN` | `ABSTAIN` | `ABSTAIN` | `reader_or_policy` |
| `financebench_id_01079` | Amcor | `ABSTAIN` | `ABSTAIN` | `ABSTAIN` | `reader_or_policy` |
| `financebench_id_01858` | 3M | `ABSTAIN` | `ABSTAIN` | `ABSTAIN` | `reader_or_policy` |
| `financebench_id_01981` | American Express | `UNSUPPORTED` | `UNSUPPORTED` | `UNSUPPORTED` | `reader_or_policy` |
| `financebench_id_02416` | Pfizer | `ABSTAIN` | `ABSTAIN` | `ABSTAIN` | `reader_or_policy` |
| `financebench_id_02419` | Pfizer | `ABSTAIN` | `ABSTAIN` | `ABSTAIN` | `reader_or_policy` |

## 3. Promotion Decision

- **Default chunking retained:** `current_chunks` (`promoted=False`)
- **Rationale:** Retained current_chunks as default: oracle diagnosis and 2x2 ablation confirm remaining SEC misses are reader/policy boundaries rather than chunking/retrieval bottlenecks.
- **Warm p95 latency ratio (`structure_chunks__m14` / `current_chunks__m12`):** **1.00×** (target `<= 1.25×`)
