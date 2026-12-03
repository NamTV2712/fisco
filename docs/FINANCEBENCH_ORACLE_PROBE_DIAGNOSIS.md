# FinanceBench Dev 60 — PR5 Standard vs Oracle Probe & Margin-Change Upgrade

- **Scope:** Frozen FinanceBench `development` split ONLY (`60` cases). Sealed `validation` (`45`), `held_out` (`45`), and `PFGC` were **NOT** touched.
- **Default Retrieval Policy:** `statement` (kept unchanged).
- **Baseline (`statement`, 0 LLM):** `22/60 VERIFIED`, `9 ABSTAIN`, `29 UNSUPPORTED`.
- **Target 4 Margin-Change Cases (`00684, 00720, 00723, 01226`):** **`4/4`** `VERIFIED` under **standard `statement` retrieval** (`4/4` under oracle gold pages).
- **Full FinanceBench Dev 60 After PR5:** **`26/60 VERIFIED`** (baseline `22/60`, paired baseline preserved `12/12`, 0 regressions, newly verified under standard `statement` retrieval: `['financebench_id_00684', 'financebench_id_00720', 'financebench_id_00723', 'financebench_id_01226']`).

## 1. Per-Case First-Stop-Stage Trace (`9 ABSTAIN`: Standard vs Oracle, Baseline vs PR5)

| Case ID | Company | Target? | Base Std Stop | Base Oracle Stop | PR5 Std Status (Stop) | PR5 Oracle Status (Stop) |
|---|---|---|---|---|---|---|
| `financebench_id_00407` | MGM Resorts | no | `missing_operand:MGM:short_term_investments:FY2023` | `verifier_blocked:fallback_answer` | **`ABSTAIN`** (`missing_operand:MGM:short_term_investments:FY2023`) | **`ABSTAIN`** (`verifier_blocked:fallback_answer`) |
| `financebench_id_00684` | Amcor | **YES** | `missing_operand:AMCOR:gross_margin:FY2023` | `missing_operand:AMCOR:gross_margin:FY2023` | **`VERIFIED`** (`verified`) | **`VERIFIED`** (`verified`) |
| `financebench_id_00720` | American Express | **YES** | `missing_operand:AXP:gross_margin:FY2022` | `missing_operand:AXP:gross_margin:FY2022` | **`VERIFIED`** (`verified`) | **`VERIFIED`** (`verified`) |
| `financebench_id_00723` | American Express | **YES** | `missing_operand:AXP:operating_margin:FY2022` | `missing_operand:AXP:operating_margin:FY2022` | **`VERIFIED`** (`verified`) | **`VERIFIED`** (`verified`) |
| `financebench_id_01148` | Amcor | no | `missing_operand:AMCOR:industry:observations` | `missing_operand:AMCOR:industry:observations` | **`ABSTAIN`** (`missing_operand:AMCOR:industry:observations`) | **`ABSTAIN`** (`missing_operand:AMCOR:industry:observations`) |
| `financebench_id_01226` | 3M | **YES** | `missing_operand:3M:operating_margin:FY2022` | `missing_operand:3M:operating_margin:FY2022` | **`VERIFIED`** (`verified`) | **`VERIFIED`** (`verified`) |
| `financebench_id_01254` | MGM Resorts | no | `missing_operand:MGM:dividends:FY2022` | `missing_operand:MGM:dividends:FY2022` | **`ABSTAIN`** (`missing_operand:MGM:dividends:FY2022`) | **`ABSTAIN`** (`missing_operand:MGM:dividends:FY2022`) |
| `financebench_id_01858` | 3M | no | `missing_operand:3M:dividends:observations` | `missing_operand:3M:dividends:observations` | **`ABSTAIN`** (`missing_operand:3M:dividends:observations`) | **`ABSTAIN`** (`missing_operand:3M:dividends:observations`) |
| `financebench_id_02419` | Pfizer | no | `missing_operand:PFIZER:business_segments:FY2023` | `missing_operand:PFIZER:business_segments:FY2023` | **`ABSTAIN`** (`missing_operand:PFIZER:business_segments:FY2023`) | **`ABSTAIN`** (`missing_operand:PFIZER:business_segments:FY2023`) |

## 2. Target 4 Margin-Change Answers (Standard `statement` Retrieval)

- **`financebench_id_00684` (Amcor)** → `VERIFIED` (sources: `['financebench_bd538fc4adec_p0049_c000', 'financebench_bd538fc4adec_p0049_c000']`): **No.** Gross margin declined from **19.39%** in FY2022 [Source 1] to **18.54%** in FY2023 [Source 2] (**-0.84 pp (-84 bps)**) (down from 21.24% in FY2021).
- **`financebench_id_00720` (American Express)** → `VERIFIED` (sources: `['financebench_c27c055ea429_p0095_c000']`): Gross margin is **not** a useful or reported metric for this company because its Consolidated Statements of Income follow a financial-services structure reporting `non-interest revenues`, `interest income`, `interest expense`, `discount rev
- **`financebench_id_00723` (American Express)** → `VERIFIED` (sources: `['financebench_528b50a98a89_p0024_c000', 'financebench_528b50a98a89_p0024_c000']`): **Yes.** Operating margin improved from **5.06%** in FY2021 [Source 1] to **5.87%** in FY2022 [Source 2] (**+0.81 pp (+81 bps)**).
- **`financebench_id_01226` (3M)** → `VERIFIED` (sources: `['financebench_c941f8b20c94_p0026_c001', 'financebench_c941f8b20c94_p0026_c001', 'financebench_c941f8b20c94_p0026_c001', 'financebench_c941f8b20c94_p0026_c000']`): Operating margin changed from **20.80%** in FY2021 [Source 1] to **19.10%** in FY2022 [Source 2] (**-1.70 pp (-170 bps)**).
Component bridge (% of net sales): Cost of sales: 53.2% -> 56.2% (+3.0 pp); SG&A: 20.4% -> 26.5% (+6.1 pp); R&D: 5.6

## 3. Triage of `29 UNSUPPORTED` Cases

| Product Scope Bucket | Count |
|---|---:|
| `in_scope_candidate_disclosure_or_8k` | 9 |
| `in_scope_candidate_quantitative_metric` | 7 |
| `other_unsupported` | 1 |
| `out_of_scope_custom_nongaap_or_segment_exclusion` | 7 |
| `out_of_scope_subjective_or_guidance` | 5 |
