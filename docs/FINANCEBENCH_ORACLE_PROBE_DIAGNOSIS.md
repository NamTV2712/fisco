# FinanceBench Dev 60 — Oracle-Evidence Probe & UNSUPPORTED Triage

- **Scope:** Frozen FinanceBench `development` split ONLY (`60` cases). Sealed `validation` (`45`), `held_out` (`45`), and `PFGC` were **NOT** touched.
- **Baseline (`statement`, 0 LLM):** `22 VERIFIED`, `9 ABSTAIN`, `29 UNSUPPORTED`.
- **Oracle-Evidence Probe on the `9` `ABSTAIN` cases:**
  - `retrieval_limited` (unlocked to `VERIFIED` when given gold pages): **`0/9`**
  - `reader_or_calculator_limited` (still fails even with exact gold pages): **`9/9`**
  - `parser_or_empty_pdf_page_limited`: **`0/9`**

## 1. Per-Case Oracle Probe Results (`9 ABSTAIN`)

| Case ID | Company | Gold Pages | Gold Chunks | Oracle Status | Diagnosis | Question |
|---|---|---|---:|---|---|---|
| `financebench_id_00407` | MGM Resorts | `[10]` | 3 | `ABSTAIN` | **`reader_or_calculator_limited`** | Which type of debt received the largest investment among the short term investments for MG |
| `financebench_id_00684` | Amcor | `[49]` | 1 | `UNSUPPORTED` | **`reader_or_calculator_limited`** | Does AMCOR have an improving gross margin profile as of FY2023? If gross margin is not a u |
| `financebench_id_00720` | American Express | `[95]` | 2 | `ABSTAIN` | **`reader_or_calculator_limited`** | What drove gross margin change as of the FY2022 for American Express? If gross margin is n |
| `financebench_id_00723` | American Express | `[95]` | 2 | `ABSTAIN` | **`reader_or_calculator_limited`** | Does AMEX have an improving operating margin profile as of 2022? If operating margin is no |
| `financebench_id_01148` | Amcor | `[4]` | 2 | `UNSUPPORTED` | **`reader_or_calculator_limited`** | What industry does AMCOR primarily operate in? |
| `financebench_id_01226` | 3M | `[26]` | 2 | `UNSUPPORTED` | **`reader_or_calculator_limited`** | What drove operating margin change as of FY2022 for 3M? If operating margin is not a usefu |
| `financebench_id_01254` | MGM Resorts | `[31]` | 2 | `ABSTAIN` | **`reader_or_calculator_limited`** | Has MGM Resorts paid dividends to common shareholders in FY2022? |
| `financebench_id_01858` | 3M | `[61]` | 3 | `UNSUPPORTED` | **`reader_or_calculator_limited`** | Does 3M maintain a stable trend of dividend distribution? |
| `financebench_id_02419` | Pfizer | `[40]` | 3 | `UNSUPPORTED` | **`reader_or_calculator_limited`** | As of Q2'2023, is Pfizer spinning off any large business segments? |

## 2. Triage of `29 UNSUPPORTED` Cases

| Product Scope Bucket | Count |
|---|---:|
| `in_scope_candidate_disclosure_or_8k` | 9 |
| `in_scope_candidate_quantitative_metric` | 7 |
| `other_unsupported` | 1 |
| `out_of_scope_custom_nongaap_or_segment_exclusion` | 7 |
| `out_of_scope_subjective_or_guidance` | 5 |

## 3. Engineering Decision Implication

- **0/9 `ABSTAIN` cases are retrieval-limited** under the deterministic writer: upgrading embeddings or rerankers alone would add **0** `VERIFIED` answers on FinanceBench Dev 60. Keep `statement` as default and invest in **reader/calculator & narrative-explanation capabilities** (especially margin-change explanation and Quick Ratio / debt / tax-rate calculations).
