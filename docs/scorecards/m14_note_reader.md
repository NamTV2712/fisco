# M14 | Generalized Financial Note Reader & Reusable SEC Operations

## Paired Dev60 Scorecard (M13 Baseline → M14 Candidate)

| Measure | M13 Baseline | M14 Candidate | Delta |
|---|---:|---:|---:|
| Strict grounded correct (frozen M6 grader) | 31/60 | **33/60** | +2 / -0 |
| VERIFIED complete releases | 47/60 | **52/60** | +5 across 5 issuers |
| Wrong / mismatched VERIFIED | 6 | **6** | 0 newly introduced |
| Exact reopenable locators (`unlocated`) | 47/47 (`0`) | **52/52 (`0`)** | +5 located |
| Warm p95 latency | 257.16 ms | **249.34 ms** | 0.97× |
| Determinism (`cold`/`warm`/`ties` unstable) | `[]` | **`[]`** | Stable |

### Gains Reported Separately

- **Strict score gains (`+2`):** `financebench_id_00499, financebench_id_01328` (3M & PepsiCo)
- **Evidence-support gains (`+5` newly VERIFIED across 5 issuers):** `financebench_id_00283, financebench_id_00499, financebench_id_01328, financebench_id_01911, financebench_id_01930`
- **Presentation-only gains (`0`):** None — all 31 prior passes retained verbatim; zero presentation hacks.

### Newly Supported Complete Answers

| Case | Issuer | Reusable Operation | M13 → M14 | Frozen Grader | Reopenable Cells/Spans |
|---|---|---|---|---|---:|
| `financebench_id_00283` | Pfizer | `explicit_disclosure_or_absence` | `UNSUPPORTED` → **`VERIFIED`** | `unjudged` | 2 (`True`) |
| `financebench_id_00499` | 3M | `user_defined_ratio` | `UNSUPPORTED` → **`VERIFIED`** | `grounded_correct` | 4 (`True`) |
| `financebench_id_01328` | PepsiCo | `explicit_disclosure_or_absence` | `UNSUPPORTED` → **`VERIFIED`** | `grounded_correct` | 2 (`True`) |
| `financebench_id_01911` | MGM Resorts | `user_defined_ratio` | `UNSUPPORTED` → **`VERIFIED`** | `unjudged` | 4 (`True`) |
| `financebench_id_01930` | Amcor | `disclosed_amount_with_exclusions` | `UNSUPPORTED` → **`VERIFIED`** | `unjudged` | 5 (`True`) |

### Disclosed Reference Note

- **`financebench_id_00283` (Pfizer):** `Pfizer_2023Q2_10Q` p.41 explicitly states *"We expect to incur costs of approximately $700 million in connection with separating Upjohn, of which approximately 90% has been incurred since inception and through the second quarter of 2023."* Remaining expected cost = `$700M × (1 − 90%) = $70.00 million` (verified with exact Decimal math and verbatim spans; the FinanceBench reference `77.78` reflects `700/9` rather than `700 × 0.10`).

**Promotion gate:** `PASSED`.
