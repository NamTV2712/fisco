# M1 — SEC Statement Operand Recovery Traces

Paired replay against M0 (`09ea058`, `19/60` grounded_correct, `22/60` VERIFIED) on the frozen 60-question FinanceBench development split (`statement` retrieval default, zero losses).

| Metric | M0 Baseline | M1 Operands | Delta |
|---|---:|---:|---:|
| Grounded correct (frozen grader) | 19/60 | **21/60** | **+2** |
| VERIFIED releases | 22/60 | **26/60** | **+4** |
| Wrong VERIFIED (rounding discrepancies) | 3/22 | 3/26 | 0 |
| Unjudged VERIFIED (source-supported) | 0 | 2 | +2 (`00302`, `04080`) |
| Document hit (routed queries) | 31/31 | 31/31 | 0 |
| Page Recall@5 | 28/38 | 28/38 | 0 |
| Cold/Warm/Ties instability | 0 | 0 | 0 |

## Before / After Traces for the 4 Recovered Calculations

### 1. `financebench_id_00070` — American Water Works FY2022 working capital
- **Before (M0):** `ABSTAIN` (`entity_mismatch` — `"American Water Works Company, Inc. and Subsidiary Companies"` above `Consolidated Balance Sheets` failed registrant matching because `"and subsidiary companies"` was not stripped).
- **After (M1):** `VERIFIED` · Frozen grader: **`grounded_correct`** · Source-supported: **Exact**
- **Operands & physical sources:**
  - `current_assets` FY2022 = `USD 1,250 million` (`AMERICANWATERWORKS_2022_10K`, PDF page 81, col 0, raw `1,250`)
  - `current_liabilities` FY2022 = `USD 2,811 million` (`AMERICANWATERWORKS_2022_10K`, PDF page 82, col 0, raw `2,811`)
- **Calculation:** `1,250M - 2,811M = USD -1,561,000,000 (negative)` (reference: `-$1561M`).

### 2. `financebench_id_00302` — Pfizer FY20→FY21 PP&E growth
- **Before (M0):** `ABSTAIN` (`entity_mismatch` — `"Pfizer Inc. and Subsidiary Companies"` appeared immediately below `"Consolidated Balance Sheets"` and included `"and subsidiary companies"`).
- **After (M1):** `VERIFIED` · Frozen grader: **`unjudged`** (yes/no growth polarity outside frozen typed numeric evaluator) · Source-supported: **Exact**
- **Operands & physical sources:**
  - `net_property_plant_equipment` FY2020 = `USD 13,745 million` (`PFIZER_2021_10K`, PDF page 59, col 1, raw `13,745`)
  - `net_property_plant_equipment` FY2021 = `USD 14,882 million` (`PFIZER_2021_10K`, PDF page 59, col 0, raw `14,882`)
- **Calculation:** `(14,882 - 13,745) / 13,745 = +8.27%` positive YoY growth (reference: `Yes, change in PPNE was positive year over year`).

### 3. `financebench_id_04080` — Nike FY2021 inventory turnover ratio
- **Before (M0):** `ABSTAIN` (`metric_mismatch` on `cost_of_revenue` — consolidated income statement `NIKE, INC. CONSOLIDATED STATEMENTS OF INCOME` lacked registrant verification on duration statements).
- **After (M1):** `VERIFIED` · Frozen grader: **`unjudged`** (plain ratio outside frozen typed evaluator) · Source-supported: **Exact**
- **Operands & physical sources:**
  - `cost_of_revenue` FY2021 = `USD 24,576 million` (`NIKE_2021_10K`, PDF page 59, col 0, raw `24,576`)
  - `net_inventory` FY2020 = `USD 7,367 million` (`NIKE_2021_10K`, PDF page 61, col 1, raw `7,367`)
  - `net_inventory` FY2021 = `USD 6,854 million` (`NIKE_2021_10K`, PDF page 61, col 0, raw `6,854`)
- **Calculation:** `24,576 / ((7,367 + 6,854) / 2) = 24,576 / 7,110.5 = 3.46` (reference: `3.46`).

### 4. `financebench_id_04302` — Nike 3-year average COGS % of revenue (FY2016–FY2018)
- **Before (M0):** `ABSTAIN` (`metric_mismatch` on `cost_of_revenue` FY2016–FY2018 — same missing duration-statement registrant verification).
- **After (M1):** `VERIFIED` · Frozen grader: **`grounded_correct`** · Source-supported: **Exact**
- **Operands & physical sources (`NIKE_2018_10K`, PDF page 46):**
  - FY2016: `17,405` (col 2) / `$ 32,376` (col 2) = `53.75896%`
  - FY2017: `19,038` (col 1) / `$ 34,350` (col 1) = `55.42358%`
  - FY2018: `20,441` (col 0) / `$ 36,397` (col 0) = `56.16122%`
- **Calculation:** `mean(53.75896%, 55.42358%, 56.16122%) = 55.1%` (reference: `55.1%`).

## Reproduction

```powershell
python -m scripts.run_milestone_replay --milestone M1 --market sec --out .local/milestones/m1-operands --write-scorecard docs/scorecards/m1_operands.json
```
