# M13 | Baseline Replay, Execution Trace Reconciliation & Evaluation Freeze

## 1. Isolated SEC FinanceBench Dev60 Replay

- **Strict grounded correct (frozen M6 grader):** **31/60** (matches M12 31/60; `grader_sha256=dd429c0f1d77...`)
- **VERIFIED releases:** **47/60** (`unstable_ids=[]` across `cold`, `warm`, `ties`)
- **Exact evidence locators:** **47/47** (`unlocated_evidence_cases=[]`, down from `3` in M12)
- **Warm latency (p50 / p95):** **34.21 ms / 257.16 ms**
- **Filing hit / Page Recall@5:** **53/53** / **38/63**

### Upgraded legacy 8-K page-only citations (3 → 0 unlocated)

| Case | Document | Page (1-based) | Normalized page span | Reopened |
|---|---|---:|---|---|
| `financebench_id_00705` | `PEPSICO_2023_8K_dated-2023-05-30` | 2 | `[2198, 2830]` | `True` |
| `financebench_id_00882` | `PEPSICO_2023_8K_dated-2023-05-30` | 2 | `[424, 2830]` | `True` |
| `financebench_id_01482` | `PEPSICO_2023_8K_dated-2023-05-05` | 4 | `[1050, 1207]` | `True` |

## 2. Execution Route Trace Reconciliation

- **Reconciled `UNSUPPORTED → reader` transitions:** **22** total (**18 VERIFIED** + **4 withheld**), zero unexplained transitions.
- **Stopped at capability routing (`unsupported_route`):** **7** cases (`00283`, `00499`, `00702`, `01328`, `01911`, `01930`, `01981`), each tagged with its exact `first_unmet_requirement`.

| Case | Issuer | Executed reader | First unmet requirement |
|---|---|---|---|
| `financebench_id_00283` | Pfizer | `unsupported_route` | `metric_not_recognized` |
| `financebench_id_00499` | 3M | `unsupported_route` | `metric_not_recognized` |
| `financebench_id_00702` | Pfizer | `unsupported_route` | `insufficient_period_scope` |
| `financebench_id_01328` | PepsiCo | `unsupported_route` | `metric_not_recognized` |
| `financebench_id_01911` | MGM Resorts | `unsupported_route` | `metric_not_recognized` |
| `financebench_id_01930` | Amcor | `unsupported_route` | `requested_exclusions_not_supported` |
| `financebench_id_01981` | American Express | `unsupported_route` | `metric_not_recognized` |

## 3. Historical 130-Question FinRank 2025 Re-run (DVN & EOG FY2024 10-Ks)

| Run | Cases | Released (VERIFIED) | UNSUPPORTED | ABSTAIN | All gold pages retrieved | All gold pages cited | Numeric exact | Median latency |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| Historical D1 baseline | 130 | 0 | 107 | 23 | 0/31 | 0/31 | 0/38 | — |
| M13 current (`C_routed`) | 130 | 3 | 110 | 17 | 4/31 | 1/31 | 0/38 | 5.52 ms |
| M13 current (`B_adaptive`) | 130 | 3 | 110 | 17 | 4/31 | 1/31 | 0/38 | 2.67 ms |

## 4. Development Suites & Evaluation Freeze

- **Fresh SEC dev24:** `docs/scorecards/m13_dev24_sec.json` (20 answerable + 4 negative controls across exposed dev issuers only)
- **Fresh VN dev24:** `docs/scorecards/m13_dev24_vn.json` (18 answerable + 6 negative/scope/cutoff controls across exposed dev/opened-validation issuers only)
- **Exposure manifest:** `docs/scorecards/m13_exposure_manifest.json` (all previously sealed SEC `validation`/`held-out`/`PFGC` and VN `SAB, REE, FRT, CTG, VPB, VND` splits remain **CLOSED_UNOPENED**)
- **Reviewer handoff:** `docs/scorecards/m13_reviewer_handoff.json` (label-free, market-qualified `issuer_ids` schema verified in `src/evaluation/independent_final.py`)
