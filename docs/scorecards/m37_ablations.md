# M37 — Top-2 Failure-Family Fixes (FF1 + FF2) & Paired Controlled Ablations (Reconciled)

> **Reconciliation Notice (Commit 1):** All headline counts and the automated promotion gate below are generated directly from [`docs/scorecards/m37_ablations.json`](m37_ablations.json). The earlier narrative `+7` manual assessment is preserved strictly in a **separate manual-review column** with its explicit rubric, per-case verdicts, and primary-filing citations; it does **not** override the automated JSON gate.

- **Evidence Class:** `archived_prediction` (live M37 ablation run at SHA `3af45373fda2896c1be88722ae9d629e768b5ee1`, generated `2026-12-08T14:23:28.604567+00:00`) + `offline_replay` (68-case retrieval ablation)
- **M6 Grader SHA-256:** `dd429c0f1d77c1091a6ff9886fc6a3a199dd43a5542583dc4d9c7590aee6ef52` (untouched)
- **Historical Live Groq Spend:** `$0.09788` / `$0.35` cap (`25` live calls, `0` cache hits, `222,488` input / `34,443` output tokens)
- **Sealed Splits:** `100%_CLOSED_UNOPENED`

## 1. Automated Gate Summary (Generated Directly from `m37_ablations.json`)

| Metric (Automated JSON Source of Truth) | Value | Evidence Class |
|---|---:|---|
| Quantitative Strict Dual-Scorer Before (`11` Quant cases) | **`0/11`** | `archived_prediction` |
| Quantitative Strict Dual-Scorer After (`11` Quant cases) | **`1/11`** | `archived_prediction` |
| Automated Net Quantitative Gain | **`+1`** (only `6177332c` EOG RLI) | `archived_prediction` |
| Issuers Improved (JSON `issuers_improved`) | **`EOG`** (quant-only: `EOG`) | `archived_prediction` |
| Level 2→Level 3 Table-Column Error Fixed (`d448453a`) | **`True`** | `archived_prediction` |
| Automated Promotion Gate (`promotion_gate_passed`) | **`FAIL (`promotion_gate_passed: false`)`** | `archived_prediction` |
| Paired Live Latency p50 (`before → after`) | `10009.09 ms → 8729.75 ms` | `archived_prediction` |
| Paired Live Latency p95 (`before → after`) | `12879.25 ms → 12003.16 ms` | `archived_prediction` |
| Dev60 M6 Strict (`baseline → projected`) | `33/60 → 33/60` (`+0`) | `archived_prediction` |

## 2. Offline Retrieval Ablation on FinRank 68-Case Union (`m37_ablations.json`, `$0.00`)

| Metric (Cohort: M35 68-case union, Run: M37 SHA `3af4537` + FF2) | Pre-M37 (M35) | Post-M37 (FF2) | Delta | Evidence Class |
|---|---:|---:|---:|---|
| `all_gold@10` | `20/68` (`29.4%`) | **`29/68` (`42.6%`)** | **`+9`** | `offline_replay` |
| `any_gold@10` | `n/a in JSON` | **`51/68` (`75.0%`)** | `n/a` | `offline_replay` |
| EOG Exhibit Index (`p.110–116`) Top-5 Hijacks | `10` (M35) | **`1`** | **`-9`** | `offline_replay` |

## 3. Per-Case Paired Table — Automated JSON Metric vs Separate Manual Review Column

**Separate Manual-Review Rubric (historical `+7` explanation):** Manual analyst inspection of M37 14-case paired outputs against primary 10-K filings (strictly separate from the automated dual-scorer gate in m37_ablations.json). A case is marked manual_improved ONLY if M30 failed/omitted the conclusion or had a confirmed error AND M37 produced a grounded, filing-supported conclusion; cases with missing intermediate years or wrong denominator/proxy are NOT counted as full wins.
- **Cases counted in historical manual `+7` (`7`: `3` DVN `709826cd, 686e1978, b6ca8819` + `4` EOG `6177332c, e6e2830d, efe6e425, d448453a`):** note that `709826cd`, `686e1978`, and `b6ca8819` are **partial/wording-mismatched** under strict multi-year scoring, and `d448453a` fixed a critical Level-2→3 error while already passing `dual_match=True`. Under the strict automated gate (`m37_ablations.json`), net quantitative gain is strictly **`+1`** (`0/11 → 1/11`, `6177332c` EOG only) and **`promotion_gate_passed: false`**.

| Prefix | Ticker | Type | Automated Before (`status` / `dual_match` / `bucket`) | Automated After (`status` / `dual_match` / `bucket`) | Automated Gain? | Separate Manual Review Verdict (`+7` col) | Filing Evidence / Caveat |
|---|---|---|---|---|---|---|---|
| `709826cd` | DVN | Quantitative | `PARTIAL` / `False` / `missing_final_conclusion` | `VERIFIED` / `False` / `missing_final_conclusion` | **NO** | `partial_unit_wording_win` (`in_+7=True`) | DVN_FY2024_10K#p50 ($3,645M CapEx) & #p26 (270 MMBoe); $3,645M/270MMBoe = $13.50/boe vs gold $13.55/boe (rounded annual volume diff). Automated dual scorer rejected 'million USD per MMBoe' wording. |
| `ed6327fe` | DVN | Quantitative | `PARTIAL` / `False` / `missing_final_conclusion` | `VERIFIED` / `False` / `financial_value_mismatch` | **NO** | `wrong_period_mode_cumulative_not_yoy` (`in_+7=False`) | DVN_FY2024_10K#p48: computed 2022->2024 cumulative -20.65% instead of step-by-step YoY (-23.37% in 2023, +3.57% in 2024). |
| `686e1978` | DVN | Quantitative | `PARTIAL` / `False` / `missing_final_conclusion` | `VERIFIED` / `False` / `partial_numeric_mismatch` | **NO** | `partial_endpoints_only_missing_2023_yoy` (`in_+7=True`) | DVN_FY2024_10K#p48 & #p55: computed 50.50% (2022) -> 33.85% (2024), -16.65 pp, but omitted 2023 intermediate YoY steps (-10.9 pp, -5.8 pp). |
| `d8ed3c3c` | DVN | Quantitative | `PARTIAL` / `False` / `missing_final_conclusion` | `ABSTAIN` / `False` / `not_released` | **NO** | `no_gain_abstain` (`in_+7=False`) | DVN_FY2024_10K: routed to deterministic ABSTAIN (missing EBITDAX operand). |
| `b6ca8819` | DVN | Quantitative | `PARTIAL` / `False` / `missing_final_conclusion` | `VERIFIED` / `False` / `partial_numeric_mismatch` | **NO** | `partial_fy24_only_missing_2022_2023` (`in_+7=True`) | DVN_FY2024_10K#p98 standardized measure: computed FY24 14.55% (gold 14.5%), but omitted FY23 (17.0%) and FY22 (19.5%). |
| `7348b1d4` | DVN | Quantitative | `PARTIAL` / `False` / `missing_final_conclusion` | `VERIFIED` / `False` / `missing_final_conclusion` | **NO** | `incomplete_missing_midpoint_pct` (`in_+7=False`) | DVN_FY2024_10K: gave 737 -> 805-825 (+68-88 MBoe/d) without computing +10.58% midpoint increase. |
| `6177332c` | EOG | Quantitative | `PARTIAL` / `False` / `missing_final_conclusion` | `VERIFIED` / `True` / `matched_conclusion_rounding_or_unit_diff_in_historical` | **YES (+1)** | `full_automated_and_manual_win` (`in_+7=True`) | EOG_FY2024_10K#p100 (4,748 MMBoe) & production (391 MMBoe) -> 12.14 yrs vs gold 12.22 yrs. ONLY automated dual-scorer quantitative gain (0/11 -> 1/11). |
| `6a06d4cf` | EOG | Quantitative | `PARTIAL` / `False` / `missing_final_conclusion` | `VERIFIED` / `False` / `financial_value_mismatch` | **NO** | `wrong_scope_us_only_333_vs_389_total` (`in_+7=False`) | EOG_FY2024_10K: used 333 MMBoe (U.S./partial) instead of 388.7 MMBoe total (7.01% vs 8.18%). False VERIFIED risk. |
| `b06c4f9b` | EOG | Quantitative | `PARTIAL` / `False` / `financial_value_mismatch` | `UNSUPPORTED` / `False` / `not_released` | **NO** | `no_gain_unsupported` (`in_+7=False`) | EOG_FY2024_10K: safe UNSUPPORTED refusal in M37. |
| `e6e2830d` | EOG | Qualitative | `VERIFIED` / `False` / `missing_final_conclusion` | `VERIFIED` / `False` / `missing_final_conclusion` | **n/a (Qual)** | `qualitative_synthesis_win` (`in_+7=True`) | EOG_FY2024_10K#p35-38 & #p62: moved from raw bullets to cost-driver synthesis (-$1.52B op inc, +$616M DD&A, +$189M impairments, +$118M lease & well). |
| `efe6e425` | EOG | Qualitative | `VERIFIED` / `False` / `missing_final_conclusion` | `VERIFIED` / `False` / `missing_final_conclusion` | **n/a (Qual)** | `qualitative_synthesis_win` (`in_+7=True`) | EOG_FY2024_10K#p39 & #p63: moved from raw bullets to liquidity synthesis (+34.38% cash to $7,092M, 0.67 debt/cash). |
| `80133c65` | EOG | Quantitative | `UNSUPPORTED` / `False` / `not_released` | `UNSUPPORTED` / `False` / `not_released` | **NO** | `no_gain_unsupported` (`in_+7=False`) | EOG_FY2024_10K: unchanged UNSUPPORTED. |
| `6375acfe` | EOG | Quantitative | `UNSUPPORTED` / `False` / `not_released` | `PARTIAL` / `False` / `financial_value_mismatch` | **NO** | `retrieval_unblocked_but_wrong_proxy_ccc` (`in_+7=False`) | EOG_FY2024_10K#p62-63: cleared Exhibit hijack, but used Total Operating Expenses ($15,616M) as COGS proxy -> +6.24d vs gold -49.16d (PARTIAL). |
| `d448453a` | EOG | Qualitative | `VERIFIED` / `True` / `matched_conclusion_extra_supporting_or_parser_diff_in_historical` | `VERIFIED` / `True` / `matched_conclusion_extra_supporting_or_parser_diff_in_historical` | **n/a (Qual)** | `critical_error_fix_level2_to_level3` (`in_+7=True`) | EOG_FY2024_10K#p86 Fair Value table: removed Natural Gas Basis Swaps (Level 2) from Level 3; now cites only Brent Linked Gas Sales Contract ($110M). Already dual_match=True in both before/after. |

## 4. Cross-Suite Paired Checks (`m37_ablations.json`, `archived_prediction`)

- **SEC Dev24 `m13_sec_03`:** `PARTIAL` (`evidence_gated_partial_dropped:invalid_or_unsafe_formula`) → `VERIFIED` (`15100.09 ms`). Note: M37 output computed EBITDA/interest (`16.55x vs 15.95x`) rather than EBIT/interest (`14.15x vs 15.09x`); subsequently fixed in `da04392` smoke receipt (`14.15x vs 15.09x`).
- **Dev60 `financebench_id_00702` (Pfizer):** `VERIFIED`, M6 judgment=`unjudged`, cited=`[['PFIZER_2021_10K', 56]]`, expected=`[['PFIZER_2021_10K', 56]]`, reopenable=`2/2`.
- **Dev60 `financebench_id_01981` (American Express):** `UNSUPPORTED`, M6 judgment=`withheld`, cited=`[]`, expected=`[['AMERICANEXPRESS_2022_10K', 44]]`, reopenable=`0/0`.
- **Dev60 M6 Strict (measured):** `33/60` → `33/60` (`newly_passing_m6_strict=0`). Any V2 lift (`54/60 → 55/60` det or `55/60 → 56/60` judge) from fixing `00702` alone is **projected** pending a full 60-case replay.

## 5. Reproduction Command (`$0.00`)

```powershell
python -m scripts.build_m39_commit1_baseline
```
