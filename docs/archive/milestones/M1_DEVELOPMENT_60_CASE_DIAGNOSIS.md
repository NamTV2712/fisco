# Milestone 1.2 — Development-Only 60-Case Diagnosis (`24c0963`)

**Date:** 2026-11-24
**Source revision:** `24c09632f92616a9da10e0884359fa5cfbc7257c` (`statement` baseline)
**Diagnosis artifact:** `.local/release-20261220/financebench-groq120b-2026-11-23/m1-60-case-diagnosis-20261124-24c0963.json` (`sha256:3bdf3b0bcf2c2a432396a5684aca59c4afc9d95dbe775856648e48f776359229`)
**Boundary:** Development-only evaluator analysis. Gold labels and diagnostic artifacts remain strictly outside the prediction runtime.

## Executive findings

Of the 60 FinanceBench development cases under `statement` (identical text across all five policies):
- **4 / 60** are genuinely grounded answers:
  - 2 exact in requested units (`financebench_id_03531` Nike FY2019 current assets; `financebench_id_04209` Costco FY2021 total assets).
  - 2 filing-exact where public gold is rounded (`financebench_id_03282` Netflix FY2017 current liabilities `USD 5,466.312 million` vs `$5466.00`; `financebench_id_04672` 3M FY2018 net PP&E `USD 8.738 billion` vs `$8.70`).
- **56 / 60** failures survive even perfect page selection, confirming that retrieval alone cannot improve answer accuracy until interpretation, statement cell extraction, calculation, sign rendering, and release verification are repaired.

## First-demonstrated failure breakdown (all 60 cases)

| Outcome / First demonstrated failure | Count | Key cases & mechanical root cause |
|---|---:|---|
| Grounded correct (exact / filing-precision) | 4 | `03531`, `04209`, `03282`, `04672` |
| **Incorrect release (overrelease)** | **4** | `04254`, `04458`, `04481` (returned operating income alone for unadjusted EBITDA / EBITDA % margin; D&A operand and formula ignored); `01930` (Amcor: returned two GAAP revenue totals while dropping requested FX/passthrough/one-off exclusions) |
| **Rendering sign convention defect** | **1** | `05718` (AWK FY2020 cash dividends paid: rendered signed outflow `-0.389 billion` instead of positive payout magnitude `0.389 billion`) |
| Cell extraction row-label missing (gold page in top-10, `recognized=True`) | 3 | `03029` (3M CapEx: `"Purchases of property, plant and equipment (PP&E)"` unparsed → coverage fell back to `entity_mismatch`), `04980` (PepsiCo CapEx: `"Capital spending"` unparsed → `entity_mismatch`), `03882` (Amcor Net AR: `"Trade receivables, net"` unparsed → `entity_mismatch`) |
| Interpretation + cell extraction (compound formula) | 1 | `03620` (PepsiCo FY2022 unadjusted EBITDA less capex: both gold pages in top-10; EBITDA/D&A unmodeled and `"Capital spending"` unparsed) |
| Page header recognition | 1 | `04171` (MGM FY2018 accounts payable: multi-line `CONSOLIDATED / BALANCE SHEETS` header failed recognition) |
| Retrieval + basis guard + row label | 1 | `04700` (Microsoft FY2016 COGS: gold page p.51 missed top-10, triggered `nonstandard_reporting_basis_not_verified`, and `"Total cost of revenue"` unparsed) |
| Interpretation: missing operand / short year | 2 | `04080` (Nike inventory turnover: extracted COGS only, dropped average inventory), `00302` (Pfizer PP&E growth: `FY20`/`FY21` short years unbound) |
| Margin trend / driver (retrieval miss or unmodeled) | 4 | `00684` (Amcor — Hybrid recovered gold page p.49), `00720`, `00723` (AmEx), `01226` (3M) |
| Disclosure passage extraction (`ABSTAIN`) | 5 | `00407`, `01148`, `01254` (Hybrid recovered gold page p.31), `01858`, `02419` |
| `UNSUPPORTED`: disclosure / event / guidance tasks | 16 | Notes, 8-K agenda, AGM vote, legal battles, registered debt securities, acquisitions, operating geographies (`01009`, `01028`), credit limits (`00882`, `00705`), guidance (`01474`, `01476`, `00702`) |
| `UNSUPPORTED`: unmodeled financial metrics / calculations | 10 | Working capital (`00070`), 3-year mean ratios (`03849`, `04302`), quick ratio (`00799`, `00807`), effective tax rate (`01351`), debt change (`00552`), restructuring costs (`01328`), interest coverage (`01911`), cash flow max (`01163`), largest liability (`01964`), adj. non-GAAP EBITDA (`01928`) |
| `UNSUPPORTED`: typed out-of-scope (geographic quantitative / organic segment / subjective judgment) | 6 | Geographic quantitative (`00724`, `00382`, `01912`), organic M&A segment drag (`01865`), subjective analyst judgments (`00499`, `01981`) |

## Key diagnostic verification: 3M CapEx (`financebench_id_03029`)

On `financebench_id_03029` (*"What is the FY2018 capital expenditure amount (in USD millions) for 3M?"*):
- Retrieval placed `3M_2018_10K` physical page 59 (`Consolidated Statement of Cash Flow s`) in the top 10.
- `parse_statement_columns` recognized page 59 (`recognized=True`) and extracted `operating_cash_flow`, `investing_cash_flow`, and `financing_cash_flow`, but did not recognize the line item `"Purchases of property, plant and equipment (PP&E) (1,577) (1,373) (1,420)"`.
- Because no structured `capital_expenditures` fact was emitted from page 59, coverage fell back to generic text matching and reported `entity_mismatch` on the unmatched chunks. The exact same mechanism caused `financebench_id_04980` (PepsiCo `"Capital spending"`) and `financebench_id_03882` (Amcor `"Trade receivables, net"`).

## Actionable M1.3 & M2.1 priority map

1. **M1.3 (Immediate — eliminates 4/4 incorrect releases + fixes sign + recovers verified lookups/EBITDA):**
   - Extend `QuestionRequirements` with requested operation/formula, operand roles, requested exclusions/adjustments, source restrictions, display scale, and sign convention (`positive_magnitude` for payout/capex questions while preserving signed cash flow in evidence).
   - Reject unadjusted GAAP releases whenever requested exclusions/adjustments (e.g., FX, passthrough costs, one-off items) are not grounded in cited disclosure text (`financebench_id_01930`).
   - Add `depreciation_and_amortization` (cash-flow D&A, excluding content-asset amortization on Netflix), `"net revenue"`, `"total cost of revenue"`, `"purchases of property, plant and equipment"`, `"capital spending"`, and `"trade receivables, net"` to statement parsing.
   - Implement explicit `unadjusted EBITDA` (`operating_income + D&A`), `unadjusted EBITDA % margin` (`(operating_income + D&A) / revenue * 100`), and `unadjusted EBITDA less capex` (`(operating_income + D&A) - |capex|`) in the `Decimal` financial reasoner and verifier — requiring every operand to be bound to cited cells from the same issuer/period and withholding with explicit missing-operand reason if any operand is missing, ambiguous, duplicate, or from the wrong period.
2. **M2.1 (Two reusable financial tasks):**
   - Explicitly scoped working capital (`current_assets - current_liabilities`, covering `financebench_id_00070`).
   - Arithmetic mean of annual ratios across consecutive fiscal years (computing each year's ratio before averaging, covering `financebench_id_03849` and `financebench_id_04302`).
