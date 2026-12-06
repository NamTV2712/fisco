# M16 | Vietnam Companion Provenance, 4-Condition Audit & Claim Boundaries

## 1. Four-Condition Eight-Case Audit (`old/new source inventory × old/new reader`)

| Condition | Eligible Source Available | Required Passage Found | Consolidated Explanation Supported | Issuers |
|---|---:|---:|---:|---|
| `old_inventory__old_reader` | 0/8 | 0/8 | **0/8** | `none` |
| `old_inventory__new_reader` | 0/8 | 0/8 | **0/8** | `none` |
| `new_inventory__old_reader` | 6/8 | 5/8 | **3/8** | `MSN` |
| `new_inventory__new_reader` | 6/8 | 5/8 | **3/8** | `MSN` |

- **Serving parity (Chat / HTTP / MCP / Direct, VI & EN):** **16/16** (`VI=3/8`, `EN=3/8`).

## 2. Per-Case Three-Stage Evidence Funnel (`new_inventory__new_reader`)

| Case | Issuer | Metric | Eligible Source | Passages Retrieved | Status | Consolidated Explanation |
|---|---|---|---|---:|---|---|
| `VAL_VAR_MSN_REV` | MSN | `revenue` | `True` | 7 | `VERIFIED` | `True` |
| `VAL_VAR_MSN_GM` | MSN | `gross_margin` | `True` | 5 | `VERIFIED` | `True` |
| `VAL_VAR_MSN_NI` | MSN | `net_income` | `True` | 8 | `VERIFIED` | `True` |
| `VAL_VAR_GAS_REV` | GAS | `revenue` | `False` | 0 | `PARTIAL` | `False` |
| `VAL_VAR_GAS_GM` | GAS | `gross_margin` | `False` | 0 | `PARTIAL` | `False` |
| `VAL_VAR_DGC_REV` | DGC | `revenue` | `True` | 0 | `PARTIAL` | `False` |
| `VAL_VAR_BID_NII` | BID | `nii` | `True` | 4 | `PARTIAL` | `False` |
| `VAL_VAR_BID_CIR` | BID | `cir` | `True` | 4 | `PARTIAL` | `False` |

## 3. Provenance & Acquisition Outcome Catalog

| Source ID | Ticker | Scope | Published | Outcome | SHA-256 Verified |
|---|---|---|---|---|---|
| `VN_DOC:MSN_FY2024_ANNUAL_REPORT` | MSN | `consolidated` | 2025-04-25 | `acquired_hash_verified` | `True` |
| `VN_DOC:MSN_FY2024_MGMT_EXPLANATION` | MSN | `consolidated` | 2025-03-03 | `acquired_hash_verified` | `True` |
| `VN_DOC:DGC_FY2024_MGMT_EXPLANATION` | DGC | `parent` | 2025-03-03 | `acquired_hash_verified` | `True` |
| `VN_DOC:DGC_FY2024_ANNUAL_REPORT` | DGC | `consolidated` | 2025-03-14 | `acquired_hash_verified` | `True` |
| `VN_DOC:BID_FY2024_ANNUAL_REPORT` | BID | `consolidated` | 2025-04-18 | `acquired_hash_verified` | `True` |
| `VN_DOC:GAS_FY2024_ANNUAL_REPORT_NOTICE` | GAS | `consolidated` | 2025-04-18 | `unavailable_link_notice` | `n/a (unavailable)` |
| `VN_DOC:GAS_FY2024_AGM_CONSOLIDATED_ASSESSMENT` | GAS | `consolidated` | 2025-05-01 | `unavailable_http_403` | `n/a (unavailable)` |

## 4. Honest Boundary Assessment

3/8 complete consolidated explanations (all MSN) verified identically in VI & EN across Chat, HTTP, MCP, and Direct (16/16 parity). Direct inspection of DGC and BID FY2024 annual reports confirmed zero qualifying consolidated causal explanations (DGC separate letter is parent-only; BID CIR is commercial-bank standalone), and PV GAS AGM PDFs returned HTTP 403 / link notice. Scope and causality boundaries were strictly preserved.
