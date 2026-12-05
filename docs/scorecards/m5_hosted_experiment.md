# M5 — Capped Hosted-Model Experiment (`openai/gpt-oss-120b` on Groq)

## 1. Decision and Budget Accounting

- **Default serving mode:** `offline` (unchanged; private uploads remain hard-blocked offline)
- **Experiment outcome:** `CLOSED_EXPERIMENT_RETAIN_OFFLINE_DEFAULT`
- **Model:** `openai/gpt-oss-120b` (observed revisions: `openai/gpt-oss-120b`)
- **Prompt version:** `fisco-m5-proposal-only-v1`

| Budget / Operational Metric | Hard Cap | Measured |
|---|---:|---:|
| Total estimated cost (USD) | <= $5.00 | **$0.017250** |
| Attempted calls (incl. repeats) | <= 80 | **37** (37 ok, 0 err, 0 timeout) |
| Input / Output tokens per call | <= 4,096 / <= 512 | total 72,493 in / 11,746 out |
| Latency p50 / p95 | — | 1281.06 ms / 2465.93 ms |
| Repeatability (12 prespecified repeats) | — | action 12/12 (100.0%), exact 10/12 (83.3%) |
| Cost per additional strict correct answer | — | N/A (0 strict gains) |

## 2. SEC FinanceBench Dev Challenger Results (19 Unresolved M4 Cases)

- Prior M4 offline passes retained: **25/60 strict (`41/60 VERIFIED`)**
- Hosted verbatim-verified proposals accepted by FiSco: **2/19**
- Frozen-grader `grounded_correct` gains: **0** (issuers: `[]`)
- Frozen-grader `unjudged` with exact gold document & page hit: **0**
- Wrong or off-page releases: **2**

| Case ID | Issuer | Action | Accepted | Frozen Grader | Gold Page Hit | Reason / Note |
|---|---|---|---|---|---|---|
| `financebench_id_00283` | Pfizer | `missing_evidence` | False | `withheld` | False | `hosted_reported_missing_evidence:expected payment amount Pfizer e` |
| `financebench_id_00382` | MGM Resorts | `select_passage` | True | `review_alternate_page` | False | `verified_verbatim_passage_selection` |
| `financebench_id_00407` | MGM Resorts | `missing_evidence` | False | `withheld` | False | `hosted_reported_missing_evidence:short term investments breakdown` |
| `financebench_id_00476` | American Express | `missing_evidence` | False | `withheld` | False | `hosted_reported_missing_evidence:registered debt securities` |
| `financebench_id_00499` | 3M | `missing_evidence` | False | `withheld` | False | `hosted_reported_missing_evidence:FY2022 capital expenditures amou` |
| `financebench_id_00702` | Pfizer | `invalid_proposal` | False | `withheld` | False | `malformed_json_response` |
| `financebench_id_00724` | Pfizer | `invalid_proposal` | False | `withheld` | False | `malformed_json_response` |
| `financebench_id_01079` | Amcor | `missing_evidence` | False | `withheld` | False | `hosted_reported_missing_evidence:major acquisitions for FY2022 an` |
| `financebench_id_01328` | PepsiCo | `missing_evidence` | False | `withheld` | False | `hosted_reported_missing_evidence:restructuring costs for FY2022` |
| `financebench_id_01858` | 3M | `select_passage` | True | `review_alternate_page` | False | `verified_verbatim_passage_selection` |
| `financebench_id_01865` | 3M | `invalid_proposal` | False | `withheld` | False | `malformed_json_response` |
| `financebench_id_01911` | MGM Resorts | `missing_evidence` | False | `withheld` | False | `hosted_reported_missing_evidence:FY2022 Interest Expense` |
| `financebench_id_01912` | MGM Resorts | `missing_evidence` | False | `withheld` | False | `hosted_reported_missing_evidence:FY2022 topline performance by re` |
| `financebench_id_01928` | Amcor | `missing_evidence` | False | `withheld` | False | `hosted_reported_missing_evidence:Adjusted Non GAAP EBITDA for FY ` |
| `financebench_id_01930` | Amcor | `invalid_proposal` | False | `withheld` | False | `malformed_json_response` |
| `financebench_id_01936` | Amcor | `missing_evidence` | False | `withheld` | False | `hosted_reported_missing_evidence:restructuring liability nature a` |
| `financebench_id_01981` | American Express | `missing_evidence` | False | `withheld` | False | `hosted_reported_missing_evidence:explicit disclosure of card memb` |
| `financebench_id_02416` | Pfizer | `invalid_proposal` | False | `withheld` | False | `malformed_json_response` |
| `financebench_id_02419` | Pfizer | `missing_evidence` | False | `withheld` | False | `hosted_reported_missing_evidence:disclosure of any spin-off of la` |

## 3. Public Vietnamese Variance Challenger Results (8 Cases)

- Hosted proposals passing strict clause-level consolidated verification: **1/8** (`['VAL_VAR_MSN_GM']`)

| Case ID | Issuer | Metric | Action | Proposal Accepted | Clause Verified | Reason |
|---|---|---|---|---|---|---|
| `VAL_VAR_MSN_REV` | MSN | `revenue` | `invalid_proposal` | False | False | `not_proposed` |
| `VAL_VAR_MSN_GM` | MSN | `gross_margin` | `select_passage` | True | True | `verified` |
| `VAL_VAR_MSN_NI` | MSN | `net_income` | `missing_evidence` | False | False | `not_proposed` |
| `VAL_VAR_GAS_REV` | GAS | `revenue` | `missing_evidence` | False | False | `not_proposed` |
| `VAL_VAR_GAS_GM` | GAS | `gross_margin` | `missing_evidence` | False | False | `not_proposed` |
| `VAL_VAR_DGC_REV` | DGC | `revenue` | `skipped` | False | False | `not_proposed` |
| `VAL_VAR_BID_NII` | BID | `nii` | `missing_evidence` | False | False | `not_proposed` |
| `VAL_VAR_BID_CIR` | BID | `cir` | `select_passage` | False | False | `not_proposed` |
