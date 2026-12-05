# M2 — Capability Matrix & 60-Question Routing Diff

Paired replay against M1 (`7751cc5`, `21/60` grounded_correct, `26/60` VERIFIED) on the frozen 60-question FinanceBench development split.

| Metric | M0 | M1 | M2 | Delta vs M1 |
|---|---:|---:|---:|---:|
| Grounded correct (frozen grader) | 19/60 | 21/60 | **24/60** | **+3** (2 issuers: Amcor, American Express) |
| VERIFIED releases | 22/60 | 26/60 | **32/60** | **+6** (5 issuers) |
| Wrong VERIFIED (coarse-rounding discrepancies) | 3/22 | 3/26 | 4/32 | +1 (`00552` MSFT exact `-2,544M` vs `$2.5bn`) |
| Unjudged VERIFIED (source-supported exact) | 0 | 2 | 4 | +2 (`00807` 3M `0.96`, `01163` Nike operating) |
| Cold/Warm/Ties instability | 0 | 0 | 0 | 0 |

## Capability Matrix (`src/decision/capability_registry.py`)

| Operation ID | Family | Formula Variant | Complete Set? | Zero-When-Absent? |
|---|---|---|---|---|
| `lookup` | lookup | `as_reported` | False | False |
| `growth` | period_comparison | `(current - prior) / prior * 100` | False | False |
| `difference` | period_comparison | `current - prior` | False | False |
| `percentage` | ratio | `numerator / denominator * 100` | False | False |
| `working_capital` | period_comparison | `current_assets - current_liabilities` | False | False |
| `inventory_turnover` | ratio | `cost_of_revenue / mean(opening_inventory, closing_inventory)` | False | False |
| `mean_annual_ratio` | average | `mean_y(numerator_y / denominator_y * 100)` | False | False |
| `unadjusted_ebitda` | period_comparison | `operating_income + depreciation_and_amortization` | False | False |
| `ebitda_margin` | ratio | `(operating_income + depreciation_and_amortization) / revenue * 100` | False | False |
| `ebitda_less_capex` | period_comparison | `operating_income + depreciation_and_amortization - abs(capital_expenditures)` | False | False |
| `margin_variance` | percentage_point_change | `(current_margin - prior_margin) * 100 pp` | False | False |
| `debt_movement` | period_comparison | `sum(debt_lines_current) - sum(debt_lines_prior)` | True | True |
| `quick_ratio` | ratio | `(current_assets - net_inventory) / current_liabilities` | True | False |
| `quick_ratio_change` | period_comparison | `quick_ratio(current) vs quick_ratio(prior) where quick_ratio = (current_assets - net_inventory) / current_liabilities` | True | False |
| `effective_tax_rate_change` | percentage_point_change | `effective_tax_rate_current - effective_tax_rate_prior (percentage points)` | True | False |
| `cash_flow_category_ranking` | ranking | `argmax/argmin({operating_cash_flow, investing_cash_flow, financing_cash_flow})` | True | False |
| `balance_sheet_category_ranking` | ranking | `argmax/argmin(section_line_items) subject to sum(items) == section_total` | True | False |

## Retrieval Breakdown (Original 31 vs Newly Routed 6)

- Original 31 routed queries: doc hit **31/31**, page Recall@5 **28/38**
- Newly routed 6 queries: doc hit **6/6**, page Recall@5 **4/6**

## Per-Question Routing Diff (All 60 FinanceBench Dev Questions)

| Case ID | Issuer | M1 Status (Verdict) | M2 Status (Verdict) | Change |
|---|---|---|---|---|
| `financebench_id_00070` | American Water Works | VERIFIED (grounded_correct) | VERIFIED (grounded_correct) |  |
| `financebench_id_00283` | Pfizer | UNSUPPORTED (withheld) | UNSUPPORTED (withheld) |  |
| `financebench_id_00302` | Pfizer | VERIFIED (unjudged) | VERIFIED (unjudged) |  |
| `financebench_id_00382` | MGM Resorts | UNSUPPORTED (withheld) | UNSUPPORTED (withheld) |  |
| `financebench_id_00407` | MGM Resorts | ABSTAIN (withheld) | ABSTAIN (withheld) |  |
| `financebench_id_00476` | American Express | UNSUPPORTED (withheld) | UNSUPPORTED (withheld) |  |
| `financebench_id_00499` | 3M | UNSUPPORTED (withheld) | UNSUPPORTED (withheld) |  |
| `financebench_id_00552` | Microsoft | UNSUPPORTED (withheld) | VERIFIED (content_mismatch) | **GAIN** |
| `financebench_id_00684` | Amcor | VERIFIED (grounded_correct) | VERIFIED (grounded_correct) |  |
| `financebench_id_00702` | Pfizer | UNSUPPORTED (withheld) | UNSUPPORTED (withheld) |  |
| `financebench_id_00705` | PepsiCo | VERIFIED (grounded_correct) | VERIFIED (grounded_correct) |  |
| `financebench_id_00720` | American Express | VERIFIED (grounded_correct) | VERIFIED (grounded_correct) |  |
| `financebench_id_00723` | American Express | VERIFIED (grounded_correct) | VERIFIED (grounded_correct) |  |
| `financebench_id_00724` | Pfizer | UNSUPPORTED (withheld) | UNSUPPORTED (withheld) |  |
| `financebench_id_00735` | PepsiCo | UNSUPPORTED (withheld) | UNSUPPORTED (withheld) |  |
| `financebench_id_00799` | Amcor | UNSUPPORTED (withheld) | VERIFIED (grounded_correct) | **GAIN** |
| `financebench_id_00807` | 3M | UNSUPPORTED (withheld) | VERIFIED (unjudged) | **GAIN** |
| `financebench_id_00882` | PepsiCo | VERIFIED (grounded_correct) | VERIFIED (grounded_correct) |  |
| `financebench_id_00941` | 3M | UNSUPPORTED (withheld) | UNSUPPORTED (withheld) |  |
| `financebench_id_01009` | PepsiCo | UNSUPPORTED (withheld) | UNSUPPORTED (withheld) |  |
| `financebench_id_01028` | American Express | UNSUPPORTED (withheld) | UNSUPPORTED (withheld) |  |
| `financebench_id_01079` | Amcor | UNSUPPORTED (withheld) | UNSUPPORTED (withheld) |  |
| `financebench_id_01148` | Amcor | ABSTAIN (withheld) | ABSTAIN (withheld) |  |
| `financebench_id_01163` | Nike | UNSUPPORTED (withheld) | VERIFIED (unjudged) | **GAIN** |
| `financebench_id_01226` | 3M | VERIFIED (grounded_correct) | VERIFIED (grounded_correct) |  |
| `financebench_id_01254` | MGM Resorts | ABSTAIN (withheld) | ABSTAIN (withheld) |  |
| `financebench_id_01328` | PepsiCo | UNSUPPORTED (withheld) | UNSUPPORTED (withheld) |  |
| `financebench_id_01351` | American Express | UNSUPPORTED (withheld) | VERIFIED (grounded_correct) | **GAIN** |
| `financebench_id_01474` | PepsiCo | UNSUPPORTED (withheld) | UNSUPPORTED (withheld) |  |
| `financebench_id_01476` | PepsiCo | UNSUPPORTED (withheld) | UNSUPPORTED (withheld) |  |
| `financebench_id_01482` | PepsiCo | VERIFIED (grounded_correct) | VERIFIED (grounded_correct) |  |
| `financebench_id_01858` | 3M | ABSTAIN (withheld) | ABSTAIN (withheld) |  |
| `financebench_id_01865` | 3M | UNSUPPORTED (withheld) | UNSUPPORTED (withheld) |  |
| `financebench_id_01911` | MGM Resorts | UNSUPPORTED (withheld) | UNSUPPORTED (withheld) |  |
| `financebench_id_01912` | MGM Resorts | UNSUPPORTED (withheld) | UNSUPPORTED (withheld) |  |
| `financebench_id_01928` | Amcor | UNSUPPORTED (withheld) | UNSUPPORTED (withheld) |  |
| `financebench_id_01930` | Amcor | UNSUPPORTED (withheld) | UNSUPPORTED (withheld) |  |
| `financebench_id_01935` | Amcor | UNSUPPORTED (withheld) | UNSUPPORTED (withheld) |  |
| `financebench_id_01936` | Amcor | UNSUPPORTED (withheld) | UNSUPPORTED (withheld) |  |
| `financebench_id_01964` | American Express | UNSUPPORTED (withheld) | VERIFIED (grounded_correct) | **GAIN** |
| `financebench_id_01981` | American Express | UNSUPPORTED (withheld) | UNSUPPORTED (withheld) |  |
| `financebench_id_02416` | Pfizer | UNSUPPORTED (withheld) | UNSUPPORTED (withheld) |  |
| `financebench_id_02419` | Pfizer | ABSTAIN (withheld) | ABSTAIN (withheld) |  |
| `financebench_id_03029` | 3M | VERIFIED (grounded_correct) | VERIFIED (grounded_correct) |  |
| `financebench_id_03282` | Netflix | VERIFIED (content_mismatch) | VERIFIED (content_mismatch) |  |
| `financebench_id_03531` | Nike | VERIFIED (grounded_correct) | VERIFIED (grounded_correct) |  |
| `financebench_id_03620` | PepsiCo | VERIFIED (grounded_correct) | VERIFIED (grounded_correct) |  |
| `financebench_id_03849` | MGM Resorts | VERIFIED (grounded_correct) | VERIFIED (grounded_correct) |  |
| `financebench_id_03882` | Amcor | VERIFIED (content_mismatch) | VERIFIED (content_mismatch) |  |
| `financebench_id_04080` | Nike | VERIFIED (unjudged) | VERIFIED (unjudged) |  |
| `financebench_id_04171` | MGM Resorts | VERIFIED (content_mismatch) | VERIFIED (content_mismatch) |  |
| `financebench_id_04209` | Costco | VERIFIED (grounded_correct) | VERIFIED (grounded_correct) |  |
| `financebench_id_04254` | American Water Works | VERIFIED (grounded_correct) | VERIFIED (grounded_correct) |  |
| `financebench_id_04302` | Nike | VERIFIED (grounded_correct) | VERIFIED (grounded_correct) |  |
| `financebench_id_04458` | Netflix | VERIFIED (grounded_correct) | VERIFIED (grounded_correct) |  |
| `financebench_id_04481` | PepsiCo | VERIFIED (grounded_correct) | VERIFIED (grounded_correct) |  |
| `financebench_id_04672` | 3M | VERIFIED (grounded_correct) | VERIFIED (grounded_correct) |  |
| `financebench_id_04700` | Microsoft | VERIFIED (grounded_correct) | VERIFIED (grounded_correct) |  |
| `financebench_id_04980` | PepsiCo | VERIFIED (grounded_correct) | VERIFIED (grounded_correct) |  |
| `financebench_id_05718` | American Water Works | VERIFIED (grounded_correct) | VERIFIED (grounded_correct) |  |

## Reproduction

```powershell
python -m scripts.run_milestone_replay --milestone M2 --market sec --out .local/milestones/m2-routing --write-scorecard docs/scorecards/m2_routing.json
```
