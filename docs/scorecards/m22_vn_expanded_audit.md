# M22 Expanded Multi-Issuer VN Companion Audit

- **Official Verified Companion PDFs:** `13` across `10` dev-exposed VN issuers (BID, DGC, FPT, HPG, MSN, MWG, PNJ, SSI, TCB, VNM)
- **Sealed VN Issuers Touched:** `0` (`CTG, FRT, REE, SAB, VND, VPB` remain 100% closed)
- **Unavailable Sources Disclosed Transparently:** `2` (`GAS` link notice & HTTP 403)

## 1. Cohort Summary (Strict Scope + Causality Verification)

| Cohort | Complete Consolidated Explanations | Issuers With Complete | Scope / Causality Violations | Funnel (Source -> Passage -> Supported) |
|---|---:|---|---:|---|
| Baseline (No Companions, 16 cases) | 1/16 | FPT | 0 | 0 -> 0 -> 1 |
| Original M11/M16 Slice (Preserved Separately) | 3/8 | MSN | 0 | 6 -> 5 -> 3 |
| **New M22 Multi-Issuer Slice (5 New Issuers)** | **7/8** | **FPT, HPG, PNJ, TCB, VNM** | **0** | 8 -> 7 -> 7 |
| **Combined 16-Case Multi-Issuer Audit** | **10/16** | **FPT, HPG, MSN, PNJ, TCB, VNM (6 issuers)** | **0** | 14 -> 12 -> 10 |

## 2. VI / EN Parity: **16/16** (`vi_complete=10`, `en_complete=10`)

## 3. Per-Case Outcomes (16 Cases)

| Case ID | Cohort | Issuer | Metric | Status | Supported | Sources |
|---|---|---|---|---|---|---|
| `VAL_VAR_MSN_REV` | `original_m11_8` | `MSN` | `revenue` | `VERIFIED` | `True` | VN_DOC:MSN_FY2024_ANNUAL_REPORT |
| `VAL_VAR_MSN_GM` | `original_m11_8` | `MSN` | `gross_margin` | `VERIFIED` | `True` | VN_DOC:MSN_FY2024_ANNUAL_REPORT |
| `VAL_VAR_MSN_NI` | `original_m11_8` | `MSN` | `net_income` | `VERIFIED` | `True` | VN_DOC:MSN_FY2024_ANNUAL_REPORT |
| `VAL_VAR_GAS_REV` | `original_m11_8` | `GAS` | `revenue` | `PARTIAL` | `False` | — |
| `VAL_VAR_GAS_GM` | `original_m11_8` | `GAS` | `gross_margin` | `PARTIAL` | `False` | — |
| `VAL_VAR_DGC_REV` | `original_m11_8` | `DGC` | `revenue` | `PARTIAL` | `False` | — |
| `VAL_VAR_BID_NII` | `original_m11_8` | `BID` | `nii` | `PARTIAL` | `False` | — |
| `VAL_VAR_BID_CIR` | `original_m11_8` | `BID` | `cir` | `PARTIAL` | `False` | — |
| `m22_vn_fpt_rev` | `m22_expanded_8` | `FPT` | `revenue` | `VERIFIED` | `True` | FPT_FY2024_ANNUAL |
| `m22_vn_fpt_ni` | `m22_expanded_8` | `FPT` | `net_income` | `PARTIAL` | `False` | — |
| `m22_vn_hpg_rev` | `m22_expanded_8` | `HPG` | `revenue` | `VERIFIED` | `True` | VN_DOC:HPG_FY2024_ANNUAL_REPORT |
| `m22_vn_vnm_rev` | `m22_expanded_8` | `VNM` | `revenue` | `VERIFIED` | `True` | VN_DOC:VNM_FY2024_ANNUAL_REPORT |
| `m22_vn_vnm_ni` | `m22_expanded_8` | `VNM` | `net_income` | `VERIFIED` | `True` | VN_DOC:VNM_FY2024_ANNUAL_REPORT |
| `m22_vn_pnj_rev` | `m22_expanded_8` | `PNJ` | `revenue` | `VERIFIED` | `True` | VN_DOC:PNJ_FY2024_ANNUAL_REPORT |
| `m22_vn_pnj_ni` | `m22_expanded_8` | `PNJ` | `net_income` | `VERIFIED` | `True` | VN_DOC:PNJ_FY2024_ANNUAL_REPORT |
| `m22_vn_tcb_ni` | `m22_expanded_8` | `TCB` | `net_income` | `VERIFIED` | `True` | VN_DOC:TCB_FY2024_ANNUAL_REPORT |
