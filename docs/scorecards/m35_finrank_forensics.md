# M35 — FinRank 130 Forensic Audit, Dual Scoring & Locked Improvement Targets

- **Git SHA:** `42d52b4760d47b71cc180cb1d9c10001d478faeb` | **M6 Grader SHA-256:** `dd429c0f1d77c1091a6ff9886fc6a3a199dd43a5542583dc4d9c7590aee6ef52` (untouched)
- **Hosted LLM Spend:** `$0.00` (100% offline primary-filing inspection, dual scoring, and retrieval oracle)
- **Sealed Splits:** `100% CLOSED_UNOPENED` (FinanceBench validation 45, held-out 45, PFGC, VN CTG/FRT/REE/SAB/VND/VPB)

## 1. Scope & Deduplicated Union
- FinRank 130 total: `130` (`87` Qualitative, `43` Quantitative; DVN & EOG FY2024 10-Ks).
- Union reviewed case-by-case: **`43` Quantitative ∪ `30` VERIFIED/DISAGREE** (overlap = `5`) = **`68` deduplicated cases**.

## 2. Dual Scoring Decomposition of Historical `0/43` Quantitative

| Metric (same M30 predictions, `$0.00`) | Score | Notes |
|---|---:|---|
| Historical `score_numeric_answer` (`numeric_exact`) | **0/43** | Fails on `x` multiples, parses calendar day `13` as `$13`, turns `(37.32%)` negative, penalizes extra supporting operands |
| Locked Final-Conclusion Scorer (`conclusion_match`) | **11/43** | Enforces final ratio/rate/multiple presence; `missing_final_conclusion` strictly fails raw-operand dumps |
| Locked Final-Conclusion Scorer (`exact_match`) | **8/43** | Exact numeric value match on final target(s) without tolerance |
| M30 Blind Judge (`EQUIVALENT` on Quant 43) | **9/43** | Includes multi-year / qualitative-assisted matches (`6ecda9ee` 2024 exact) |

**Root-Cause Breakdown of Quantitative 43 (`dual_failure_bucket`):**
- `missing_final_conclusion`: **14**
- `not_released`: **10**
- `matched_conclusion_extra_supporting_or_parser_diff_in_historical`: **8**
- `financial_value_mismatch`: **5**
- `matched_conclusion_rounding_or_unit_diff_in_historical`: **3**
- `partial_numeric_mismatch`: **2**
- `partial_series_final_year_matched`: **1**

## 3. Step-by-Step Oracle Attribution (68 Union Cases)
- **Gold Page in Top-10 Retrieval:** `20/68` (all gold pages present)
- **Gold Page in Top-20 Retrieval:** `26/68`
- **All Gold Pages Cited:** `22/68`
- **EOG Exhibit Index (`p.110–116`) Top-5 Retrieval Hijack:** **`10` cases** (Exhibit Index boilerplate crowded out Income Statement/Balance Sheet/Cash Flow on `Altman Z`, `CCC`, `RLI`, `RNTCE`, `EVA`, `Beneish`, etc.!)

**First Saving Oracle Step (68 Union Cases):**
- `step2_page_retrieval_oracle`: **21**
- `step4_operand_and_formula_oracle`: **18**
- `step0_already_passing`: **9**
- `step5_gold_or_definition_unresolved`: **8**
- `step4_synthesis_conclusion_oracle`: **7**
- `step2_page_retrieval_oracle_exhibit_hijack`: **3**
- `step3_table_cell_oracle`: **1**
- `step5_external_assumption_or_dcf`: **1**

## 4. Primary 10-K Verified Adjudications (Released Errors vs Gold Defects / Disputes)

> Disputes remain labeled `unresolved` / `gold_defect_candidate_unresolved` pending an independent second reviewer.

| Case ID | Ticker | Status/Judge | Adjudication | Primary 10-K Evidence (`pages.jsonl`) |
|---|---|---|---|---|
| `0592af0d` | DVN | `VERIFIED/DISAGREE` | `gold_defect_candidate_unresolved` | DVN_FY2024_10K#p66 table 'Effective income tax rate': 2024=21%, 2023=18%, 2022=22%. Gold claimed 18%-21%, omitting 2022=22%. |
| `4a5f22e4` | DVN | `VERIFIED/DISAGREE` | `definition_dispute_unresolved` | DVN_FY2024_10K#p50 Cash Flows lists 'Repurchases of common stock (1,057)'; p80 Share Repurchase Program table lists '2024 Shares Purchased $1,044M'. Both numbers are verbatim in the 10-K. |
| `58f208c8` | DVN | `VERIFIED/DISAGREE` | `definition_dispute_unresolved` | DVN_FY2024_10K#p48: Marketing & midstream $4,743M / Total revenues $15,940M = 29.76% vs / Revenues from contracts with customers $15,919M = 29.79% (0.03 pp denominator choice). |
| `63ec8b0b` | EOG | `VERIFIED/DISAGREE` | `gold_defect_candidate_unresolved` | EOG_FY2024_10K#p39 & p47 verbatim: 'EOG's debt-to-total capitalization ratio was 14% at December 31, 2024 and 12% at December 31, 2023.' Gold claimed a flat 12% ratio. |
| `718beaca` | DVN | `PARTIAL/DISAGREE` | `gold_defect_candidate_unresolved` | DVN_FY2024_10K#p49 Inventory=$294M; p48 Total revenues=$15,940M ($294/$15,940=1.84%, $294/$15,919=1.85%). Gold '18.07%' equals Total Current Assets $2,880M / $15,940M = 18.07%. |
| `725f0289` | EOG | `VERIFIED/GOLD_LABEL_DEFECT` | `gold_defect_confirmed_by_judge` | EOG_FY2024_10K#p65: CapEx ($5,353M + $1,019M = $6,372M) / Operating Cash Flow ($12,143M) = 52.50%. Gold '28.97%' already flagged GOLD_LABEL_DEFECT. |
| `7e41b20c` | DVN | `VERIFIED/DISAGREE` | `gold_defect_candidate_unresolved` | DVN_FY2024_10K#p55 verbatim: Oil=$9,368M, Gas=$398M, NGL=$1,410M (sum=$11,176M). Gold wrote Oil=$9,268M (sum=$11,076M != $11,176M). |
| `a480e3e4` | DVN | `PARTIAL/DISAGREE` | `gold_defect_candidate_unresolved` | DVN_FY2024_10K#p61 Grayson Mill PPA verbatim: Proved PP&E=$3,056M, Unproved PP&E=$1,771M (sum=$4,827M). Gold transposed digits to $3,506M (3,506+1,771=5,277 != 4,827). |
| `d448453a` | EOG | `VERIFIED/DISAGREE` | `fisco_released_table_column_error` | EOG_FY2024_10K#p86 Fair Value table: Natural Gas Basis Swaps is Level 2 ($1M), Level 3 is '—'; only Brent Linked Gas Sales Contract ($110M) is Level 3. FiSco shifted Level 2 into Level 3. |

## 5. Locked Top-2 Failure Families for M37 (Max 2)

1. **FF1 (`P0`) — Derived-Calculation Verification & Final-Conclusion Completion** (`25` union cases + SEC Dev24 `m13_sec_03` + Dev60 `00552`): Fix false drops (`ungrounded_operand`, `invalid_or_unsafe_formula`, `ungrounded_formula_literal`) for formulas using verified filing operands, question-stated parameters, standard accounting/unit constants, or chained intermediate results; require emitting the final computed conclusion/synthesis instead of bare operand lists.
2. **FF2 (`P0`) — Financial-Query Retrieval Hygiene & Table-Column Binding** (`22` union cases + Dev60 `00702`/`01981` + confirmed released Level-2→Level-3 error `d448453a`): Demote boilerplate Item 15 Exhibit Index pages on financial queries, add domain-general financial acronym expansion (`CCC`, `RLI`, `EVA`, `EBITDAX`, `1P/2P`, etc.), guarantee primary statement pages enter top-K for financial ratios, and enforce table column-header binding to prevent cross-column shifts.

## 6. FinanceBench Dev60 M6 Frozen Strict Gap (`33/60` → Pre-Registered Target `>= 35/60`)
- Stored M32 baseline: `33/60` M6 frozen strict (`control_set_passing_count=25`), `12` actionable non-passing cases (`9 content_mismatch + 2 review_alternate_page + 1 withheld`).
- Cleanest general fixes (zero hardcoding): `00552` (FF1 final net debt decrease conclusion), `00702` (FF2 retrieval of Pfizer p.56 non-operating JV gain vs p.77 ViiV dividend), `01981` (FF2 Amex p.44 card retention retrieval).
- Rounding-only differences (`03282` `5466.312` vs `5466.00`, `03882` `1615.9` vs `1616.00`, `04171` `302.578` vs `303.00`) are **NOT hacked** — exact unrounded filing numbers are preserved.

## 7. Pre-Registered M35–M38 Gates & Hosted Budget Caps
- **FinanceBench Dev60:** `>= 35/60` M6 frozen strict, `0` regressions on the 33 passing control cases.
- **FinRank 130:** `>= +2` net complete grounded answers across `>= 2` issuers, `0` new critical financial errors, warm `p95 <= 1.25x` baseline.
- **M36 Hard Scope:** `0` observed hard-scope violations across mandatory 10-case scope/cache matrix.
- **Hosted Budget Caps (Groq `$0.33/$0.71`):** M35 `$0.00`, M36 `$0.00`, M37 ablations `<= $0.60`, M38 full qualification `<= $1.50`.

## 8. Complete 68-Case Forensic Table (Deduplicated Union)

| # | ID | Ticker | Subset | Status/Judge | Gold P | Top10 P | Cited P | Dual Bucket | Root-Cause Family | First Saving Step | Adjudication |
|---:|---|---|---|---|---|---|---|---|---|---|---|
| 1 | `019a569f` | DVN | Q | `PARTIAL/DISAGREE` | 49,50,72 | 5,50,49,81 | 43,49,50 | `missing_final_conclusion` | `FF1_derived_calc_drop_or_missing_conclusion` | `step4_operand_and_formula_oracle` | `fisco_missing_final_conclusion` |
| 2 | `01f57c47` | EOG | Q | `UNSUPPORTED/None` | 62,63,65 | 112,113,114,110 | - | `not_released` | `external_market_assumption_or_multiyear_model` | `step2_page_retrieval_oracle_exhibit_hijack` | `external_assumption_required` |
| 3 | `0592af0d` | DVN | Q+VD | `VERIFIED/DISAGREE` | 66 | 66,5,68,98 | 34,66 | `matched_conclusion_extra_supporting_or_parser_diff_in_historical` | `external_gold_defect_or_definition_dispute` | `step5_gold_or_definition_unresolved` | `gold_defect_candidate_unresolved` |
| 4 | `08af2b1e` | DVN | +VD | `VERIFIED/DISAGREE` | 80 | 52,5,61,26 | 27,28,36 | `-` | `FF2_retrieval_miss_or_exhibit_hijack` | `step2_page_retrieval_oracle` | `fisco_incomplete_retrieval_and_synthesis` |
| 5 | `0dab2855` | DVN | +VD | `VERIFIED/DISAGREE` | 24,81 | 5,82,97,55 | 81,82 | `-` | `FF2_retrieval_miss_or_exhibit_hijack` | `step2_page_retrieval_oracle` | `fisco_incomplete_retrieval_and_synthesis` |
| 6 | `18f9f097` | EOG | +VD | `VERIFIED/DISAGREE` | 62 | 114,112,76,113 | 38,39 | `-` | `FF2_retrieval_miss_or_exhibit_hijack` | `step2_page_retrieval_oracle` | `fisco_incomplete_retrieval_and_synthesis` |
| 7 | `204460dd` | DVN | +VD | `VERIFIED/DISAGREE` | 15,39 | 5,72,66,98 | 58 | `-` | `FF2_retrieval_miss_or_exhibit_hijack` | `step2_page_retrieval_oracle` | `fisco_missed_gold_page` |
| 8 | `22a0e4b3` | DVN | Q | `ABSTAIN/None` | 85 | 5,50,81,68 | 5,48,50,55 | `not_released` | `FF2_retrieval_miss_or_exhibit_hijack` | `step2_page_retrieval_oracle` | `fisco_retrieval_or_routing_miss` |
| 9 | `24cb1575` | EOG | Q | `VERIFIED/EQUIVALENT` | 84,88 | 84,39,35,68 | 65,84,88 | `partial_numeric_mismatch` | `correct_equivalent_to_gold` | `step0_already_passing` | `verified_equivalent` |
| 10 | `26dec69d` | EOG | Q | `VERIFIED/EQUIVALENT` | 7,65 | 65,40,35,37 | 41,65 | `matched_conclusion_extra_supporting_or_parser_diff_in_historical` | `correct_equivalent_to_gold` | `step0_already_passing` | `verified_equivalent` |
| 11 | `2bfa940c` | EOG | Q | `VERIFIED/EQUIVALENT` | 86 | 86,40,87,37 | 86 | `matched_conclusion_extra_supporting_or_parser_diff_in_historical` | `correct_equivalent_to_gold` | `step0_already_passing` | `verified_equivalent` |
| 12 | `32195974` | EOG | Q | `PARTIAL/DISAGREE` | 62,63 | 39,37,108,112 | 62 | `missing_final_conclusion` | `FF1_derived_calc_drop_or_missing_conclusion` | `step4_operand_and_formula_oracle` | `fisco_missing_final_conclusion` |
| 13 | `35fbcfbb` | EOG | +VD | `VERIFIED/DISAGREE` | 17,50 | 12,11,37,38 | 10,11,24,63 | `-` | `FF2_retrieval_miss_or_exhibit_hijack` | `step2_page_retrieval_oracle` | `fisco_incomplete_retrieval_and_synthesis` |
| 14 | `38a06a33` | DVN | Q | `VERIFIED/EQUIVALENT` | 76 | 98,99,76,97 | 76 | `matched_conclusion_extra_supporting_or_parser_diff_in_historical` | `correct_equivalent_to_gold` | `step0_already_passing` | `verified_equivalent` |
| 15 | `4a5f22e4` | DVN | Q+VD | `VERIFIED/DISAGREE` | 80,81 | 50,68,48,51 | 50 | `matched_conclusion_rounding_or_unit_diff_in_historical` | `external_gold_defect_or_definition_dispute` | `step5_gold_or_definition_unresolved` | `definition_dispute_unresolved` |
| 16 | `4f6ba710` | DVN | Q | `PARTIAL/DISAGREE` | 48 | 5,55,48,68 | 48 | `missing_final_conclusion` | `FF1_derived_calc_drop_or_missing_conclusion` | `step4_operand_and_formula_oracle` | `fisco_missing_final_conclusion` |
| 17 | `51a4d400` | EOG | +VD | `VERIFIED/DISAGREE` | 3,16,37,62 | 66,37,39,48 | 37,39,40,48 | `-` | `FF2_retrieval_miss_or_exhibit_hijack` | `step2_page_retrieval_oracle` | `fisco_incomplete_retrieval_and_synthesis` |
| 18 | `51f7646b` | EOG | Q | `PARTIAL/EQUIVALENT` | 8,42 | 40,104,37,62 | 42 | `matched_conclusion_extra_supporting_or_parser_diff_in_historical` | `correct_equivalent_to_gold` | `step0_already_passing` | `verified_equivalent` |
| 19 | `56d0c36f` | EOG | Q | `UNSUPPORTED/None` | 1 | 35,114,55,71 | - | `not_released` | `FF2_retrieval_miss_or_exhibit_hijack` | `step2_page_retrieval_oracle` | `fisco_retrieval_or_routing_miss` |
| 20 | `589108d3` | EOG | Q | `PARTIAL/DISAGREE` | 62,63,65,91… | 39,93,112,100 | 63,108 | `financial_value_mismatch` | `FF2_retrieval_miss_or_exhibit_hijack` | `step2_page_retrieval_oracle` | `fisco_incomplete_retrieval_and_synthesis` |
| 21 | `58f208c8` | DVN | Q+VD | `VERIFIED/DISAGREE` | 48,55 | 5,55,48,68 | 48 | `matched_conclusion_rounding_or_unit_diff_in_historical` | `external_gold_defect_or_definition_dispute` | `step5_gold_or_definition_unresolved` | `definition_dispute_unresolved` |
| 22 | `59761303` | EOG | +VD | `VERIFIED/DISAGREE` | 112,113 | 112,111,113,55 | 55,112 | `-` | `FF2_retrieval_miss_or_exhibit_hijack` | `step2_page_retrieval_oracle` | `fisco_incomplete_retrieval_and_synthesis` |
| 23 | `5f5369bb` | DVN | Q+VD | `VERIFIED/DISAGREE` | 0,43,49,72 | 5,68,81,50 | 0,49,86 | `missing_final_conclusion` | `FF1_derived_calc_drop_or_missing_conclusion` | `step4_operand_and_formula_oracle` | `fisco_missing_final_conclusion` |
| 24 | `6177332c` | EOG | Q | `PARTIAL/DISAGREE` | 7,98 | 112,113,114,110 | 3,41 | `missing_final_conclusion` | `FF1_derived_calc_drop_or_missing_conclusion` | `step4_operand_and_formula_oracle` | `fisco_missing_final_conclusion` |
| 25 | `621a8056` | EOG | +VD | `VERIFIED/DISAGREE` | 40,49,66 | 63,66,93,39 | 67 | `-` | `FF2_retrieval_miss_or_exhibit_hijack` | `step2_page_retrieval_oracle` | `fisco_incomplete_retrieval_and_synthesis` |
| 26 | `6375acfe` | EOG | Q | `UNSUPPORTED/None` | 62,63 | 114,112,110,113 | - | `not_released` | `FF2_retrieval_miss_or_exhibit_hijack` | `step2_page_retrieval_oracle` | `fisco_retrieval_or_routing_miss` |
| 27 | `63ec8b0b` | EOG | +VD | `VERIFIED/DISAGREE` | 3 | 37,48,39,66 | 39,47,48 | `-` | `external_gold_defect_or_definition_dispute` | `step5_gold_or_definition_unresolved` | `gold_defect_candidate_unresolved` |
| 28 | `686e1978` | DVN | Q | `PARTIAL/DISAGREE` | 86 | 5,55,81,83 | 5,48,55,68 | `missing_final_conclusion` | `FF1_derived_calc_drop_or_missing_conclusion` | `step4_operand_and_formula_oracle` | `fisco_missing_final_conclusion` |
| 29 | `6a06d4cf` | EOG | Q | `PARTIAL/DISAGREE` | 7,98 | 112,40,113,37 | 3,41 | `missing_final_conclusion` | `FF1_derived_calc_drop_or_missing_conclusion` | `step4_operand_and_formula_oracle` | `fisco_missing_final_conclusion` |
| 30 | `6ce2fffa` | EOG | Q | `VERIFIED/EQUIVALENT` | 1 | 35,114,37,63 | 1 | `missing_final_conclusion` | `correct_equivalent_to_gold` | `step0_already_passing` | `verified_equivalent` |
| 31 | `6ecda9ee` | DVN | Q | `PARTIAL/EQUIVALENT` | 89 | 90,66,72,5 | 89 | `partial_series_final_year_matched` | `correct_equivalent_to_gold` | `step0_already_passing` | `verified_equivalent` |
| 32 | `709826cd` | DVN | Q | `PARTIAL/DISAGREE` | 31,50 | 5,52,55,81 | 10,35 | `missing_final_conclusion` | `FF1_derived_calc_drop_or_missing_conclusion` | `step4_operand_and_formula_oracle` | `fisco_missing_final_conclusion` |
| 33 | `718beaca` | DVN | Q | `PARTIAL/DISAGREE` | 48,49 | 5,55,26,1 | 49,55 | `financial_value_mismatch` | `external_gold_defect_or_definition_dispute` | `step5_gold_or_definition_unresolved` | `gold_defect_candidate_unresolved` |
| 34 | `725f0289` | EOG | Q | `VERIFIED/GOLD_LABEL_DEFECT` | 62,65 | 112,113,114,63 | 65 | `financial_value_mismatch` | `external_gold_defect_or_definition_dispute` | `step5_gold_or_definition_unresolved` | `gold_defect_confirmed_by_judge` |
| 35 | `7348b1d4` | DVN | Q | `PARTIAL/DISAGREE` | 31 | 5,81,55,86 | 31 | `missing_final_conclusion` | `FF1_derived_calc_drop_or_missing_conclusion` | `step4_operand_and_formula_oracle` | `fisco_missing_final_conclusion` |
| 36 | `7670ba0d` | DVN | +VD | `VERIFIED/DISAGREE` | 60 | 61,60,37,52 | 1,5,23,37 | `-` | `FF1_raw_fact_dump_missing_synthesis_conclusion` | `step4_synthesis_conclusion_oracle` | `fisco_missing_analytical_conclusion` |
| 37 | `7e41b20c` | DVN | Q+VD | `VERIFIED/DISAGREE` | 55 | 55,5,81,26 | 5,48,50,55 | `matched_conclusion_rounding_or_unit_diff_in_historical` | `external_gold_defect_or_definition_dispute` | `step5_gold_or_definition_unresolved` | `gold_defect_candidate_unresolved` |
| 38 | `7e65f079` | EOG | Q | `PARTIAL/DISAGREE` | 0,7,62,91… | 35,63,56,86 | 62,63 | `missing_final_conclusion` | `FF1_derived_calc_drop_or_missing_conclusion` | `step4_operand_and_formula_oracle` | `fisco_missing_final_conclusion` |
| 39 | `80133c65` | EOG | Q | `UNSUPPORTED/None` | 7,62 | 40,37,107,62 | - | `not_released` | `FF1_derived_calc_drop_or_missing_conclusion` | `step4_operand_and_formula_oracle` | `fisco_refused_with_pages_present` |
| 40 | `84e6535a` | EOG | +VD | `VERIFIED/DISAGREE` | 49,66 | 113,112,66,76 | 107 | `-` | `FF2_retrieval_miss_or_exhibit_hijack` | `step2_page_retrieval_oracle` | `fisco_incomplete_retrieval_and_synthesis` |
| 41 | `8833c214` | DVN | +VD | `VERIFIED/DISAGREE` | 5,60 | 61,73,60,37 | 37,60,73 | `-` | `FF2_retrieval_miss_or_exhibit_hijack` | `step2_page_retrieval_oracle` | `fisco_incomplete_retrieval_and_synthesis` |
| 42 | `8b664bcf` | EOG | +VD | `VERIFIED/DISAGREE` | 3,16,37,62… | 39,37,63,49 | 39,63,65 | `-` | `FF2_retrieval_miss_or_exhibit_hijack` | `step2_page_retrieval_oracle` | `fisco_incomplete_retrieval_and_synthesis` |
| 43 | `9311a317` | DVN | +VD | `VERIFIED/DISAGREE` | 28,30 | 5,98,68,66 | 5,28,30 | `-` | `FF1_raw_fact_dump_missing_synthesis_conclusion` | `step4_synthesis_conclusion_oracle` | `fisco_missing_analytical_conclusion` |
| 44 | `9c6db9fa` | EOG | +VD | `VERIFIED/DISAGREE` | 62,63,65 | 52,110,51,49 | 62,63 | `-` | `FF2_retrieval_miss_or_exhibit_hijack` | `step2_page_retrieval_oracle` | `fisco_incomplete_retrieval_and_synthesis` |
| 45 | `a06cdf55` | EOG | Q | `UNSUPPORTED/None` | 7,62,63,65… | 39,86,63,92 | - | `not_released` | `external_market_assumption_or_multiyear_model` | `step5_external_assumption_or_dcf` | `external_assumption_required` |
| 46 | `a0a29de2` | DVN | Q | `PARTIAL/DISAGREE` | 60,76 | 61,60,37,52 | 49,61 | `financial_value_mismatch` | `FF1_derived_calc_drop_or_missing_conclusion` | `step4_operand_and_formula_oracle` | `fisco_missing_final_conclusion` |
| 47 | `a384a1b4` | EOG | Q | `UNSUPPORTED/None` | 62,63 | 113,112,114,110 | - | `not_released` | `FF2_retrieval_miss_or_exhibit_hijack` | `step2_page_retrieval_oracle` | `fisco_retrieval_or_routing_miss` |
| 48 | `a433d145` | EOG | +VD | `VERIFIED/DISAGREE` | 3 | 112,40,66,37 | 3,6,7,14 | `-` | `FF1_raw_fact_dump_missing_synthesis_conclusion` | `step4_synthesis_conclusion_oracle` | `fisco_missing_analytical_conclusion` |
| 49 | `a480e3e4` | DVN | Q | `PARTIAL/DISAGREE` | 60 | 61,60,5,37 | 61,70 | `partial_numeric_mismatch` | `external_gold_defect_or_definition_dispute` | `step5_gold_or_definition_unresolved` | `gold_defect_candidate_unresolved` |
| 50 | `abd1ac97` | DVN | +VD | `VERIFIED/DISAGREE` | 80 | 60,61,37,80 | 61,80 | `-` | `FF1_raw_fact_dump_missing_synthesis_conclusion` | `step4_synthesis_conclusion_oracle` | `fisco_missing_analytical_conclusion` |
| 51 | `aed443e4` | DVN | +VD | `VERIFIED/DISAGREE` | 70 | 71,97,5,70 | 71 | `-` | `FF2_retrieval_miss_or_exhibit_hijack` | `step2_page_retrieval_oracle` | `fisco_incomplete_retrieval_and_synthesis` |
| 52 | `aed47b01` | EOG | Q | `UNSUPPORTED/None` | 62,63,65,74 | 112,114,113,110 | - | `not_released` | `external_market_assumption_or_multiyear_model` | `step2_page_retrieval_oracle_exhibit_hijack` | `external_assumption_required` |
| 53 | `af94c1e1` | EOG | Q | `VERIFIED/EQUIVALENT` | 7,94 | 37,91,103,102 | 3,7 | `matched_conclusion_extra_supporting_or_parser_diff_in_historical` | `correct_equivalent_to_gold` | `step0_already_passing` | `verified_equivalent` |
| 54 | `b06c4f9b` | EOG | Q | `PARTIAL/DISAGREE` | 7,62 | 40,62,112,63 | 3,7,41 | `financial_value_mismatch` | `FF1_derived_calc_drop_or_missing_conclusion` | `step4_operand_and_formula_oracle` | `fisco_missing_final_conclusion` |
| 55 | `b6ca8819` | DVN | Q | `PARTIAL/DISAGREE` | 89 | 66,68,67,90 | 89 | `missing_final_conclusion` | `FF1_derived_calc_drop_or_missing_conclusion` | `step4_operand_and_formula_oracle` | `fisco_missing_final_conclusion` |
| 56 | `bb84965f` | DVN | +VD | `VERIFIED/DISAGREE` | 38,42 | 5,50,26,37 | 33 | `-` | `FF2_retrieval_miss_or_exhibit_hijack` | `step2_page_retrieval_oracle` | `fisco_incomplete_retrieval_and_synthesis` |
| 57 | `bd967ae2` | DVN | Q | `VERIFIED/EQUIVALENT` | 32 | 5,72,48,26 | 32 | `matched_conclusion_extra_supporting_or_parser_diff_in_historical` | `correct_equivalent_to_gold` | `step0_already_passing` | `verified_equivalent` |
| 58 | `d15bee40` | EOG | Q | `UNSUPPORTED/None` | 62,63,65 | 40,37,75,13 | - | `not_released` | `FF1_derived_calc_drop_or_missing_conclusion` | `step4_operand_and_formula_oracle` | `fisco_refused_with_pages_present` |
| 59 | `d448453a` | EOG | +VD | `VERIFIED/DISAGREE` | 86 | 86,63,47,40 | 86 | `-` | `FF2_table_column_shift_error` | `step3_table_cell_oracle` | `fisco_released_table_column_error` |
| 60 | `d8ed3c3c` | DVN | Q | `PARTIAL/DISAGREE` | 43,74 | 42,57,81,1 | 43 | `missing_final_conclusion` | `FF1_derived_calc_drop_or_missing_conclusion` | `step4_operand_and_formula_oracle` | `fisco_missing_final_conclusion` |
| 61 | `daa07a83` | EOG | +VD | `VERIFIED/DISAGREE` | 63,66 | 63,67,113,86 | 63 | `-` | `FF2_retrieval_miss_or_exhibit_hijack` | `step2_page_retrieval_oracle` | `fisco_incomplete_retrieval_and_synthesis` |
| 62 | `dbfa4803` | EOG | +VD | `VERIFIED/DISAGREE` | 14 | 14,52,86,66 | 14,15,16,35 | `-` | `FF1_raw_fact_dump_missing_synthesis_conclusion` | `step4_synthesis_conclusion_oracle` | `fisco_missing_analytical_conclusion` |
| 63 | `e5b24e94` | DVN | +VD | `VERIFIED/DISAGREE` | 60 | 61,60,37,46 | 28,61,73,91 | `-` | `FF2_retrieval_miss_or_exhibit_hijack` | `step2_page_retrieval_oracle` | `fisco_incomplete_retrieval_and_synthesis` |
| 64 | `e6e2830d` | EOG | +VD | `VERIFIED/DISAGREE` | 62 | 75,112,40,80 | 62 | `-` | `FF1_raw_fact_dump_missing_synthesis_conclusion` | `step4_synthesis_conclusion_oracle` | `fisco_missing_analytical_conclusion` |
| 65 | `ed6327fe` | DVN | Q | `PARTIAL/DISAGREE` | 48 | 5,81,48,72 | 5,48,55,68 | `missing_final_conclusion` | `FF1_derived_calc_drop_or_missing_conclusion` | `step4_operand_and_formula_oracle` | `fisco_missing_final_conclusion` |
| 66 | `efe6e425` | EOG | +VD | `VERIFIED/DISAGREE` | 63 | 66,14,37,48 | 63,65 | `-` | `FF1_raw_fact_dump_missing_synthesis_conclusion` | `step4_synthesis_conclusion_oracle` | `fisco_missing_analytical_conclusion` |
| 67 | `f8d16e47` | EOG | Q | `UNSUPPORTED/None` | 62,63,65 | 112,110,114,113 | - | `not_released` | `external_market_assumption_or_multiyear_model` | `step2_page_retrieval_oracle_exhibit_hijack` | `external_assumption_required` |
| 68 | `f9df841a` | DVN | Q | `PARTIAL/DISAGREE` | 50 | 5,67,81,60 | 35 | `matched_conclusion_extra_supporting_or_parser_diff_in_historical` | `FF1_derived_calc_drop_or_missing_conclusion` | `step4_operand_and_formula_oracle` | `fisco_missing_final_conclusion` |
