# M4 — Filing Disclosures (SEC Disclosure QA & Vietnamese Explanation Coverage)

## 1. SEC FinanceBench Dev Results (60 cases, frozen grader)

| Metric | M0 Baseline | M2 / M3 | M4 Disclosures | Delta vs M3 |
|---|---:|---:|---:|---:|
| Frozen grader `grounded_correct` | 19/60 | 24/60 | **25/60** | +1 |
| `VERIFIED` coverage (reported separately) | 22/60 | 32/60 | **41/60** | +9 |
| Frozen grader `unjudged` (qualitative / non-numeric gold) | 0 | 4 | **11** | +7 |
| Frozen grader `content_mismatch` | 3 | 4 | **5** | +1 (`00941` hyphen-bullet quirk) |
| Source filing hit rate | 31/31 | 37/37 | **47/47** | +10/10 newly routed |
| Gold page Recall@5 | 28/38 | 32/44 | **38/56** | +6 |
| Unstable across cold / warm / ties | 0/60 | 0/60 | **0/60** | 0 |
| Warm serving latency p50 / p95 | 16.4 / 108.5 ms | 16.2 / 117.2 ms | **16.7 / 138.1 ms** | +0.5 ms p50 |

All 24 prior frozen-grader passes and all 32 prior `VERIFIED` answers are 100% retained with zero regressions.

### Newly verified SEC disclosures (+9 across 5 issuers)

| Case ID | Issuer | Capability | Cited Filing & Page (1-based) | Frozen Grader | Independent Evidence Audit |
|---|---|---|---|---|---|
| `financebench_id_01028` | American Express | `geographic_regions_disclosure` | `AMERICANEXPRESS_2022_10K` p.155 | `grounded_correct` | Exact match (`United States, EMEA, APAC, and LACC`). |
| `financebench_id_00735` | PepsiCo | `legal_proceedings_disclosure` | `PEPSICO_2022_10K` p.26 | `unjudged` | Exact Item 3 disclosure (`will not have a material adverse effect`). |
| `financebench_id_00941` | 3M | `registered_debt_securities` | `3M_2023Q2_10Q` p.1 | `content_mismatch` | Exact 3 NYSE notes (`1.500% due 2026`, `1.750% due 2030`, `1.500% due 2031`); frozen grader parses `-1.500%` bullet in gold as negative `-1.5%`. |
| `financebench_id_01009` | PepsiCo | `geographic_regions_disclosure` | `PEPSICO_2022_10K` p.4, p.5 | `unjudged` | Exact all operating geographies citing both annotated pages. |
| `financebench_id_01148` | Amcor | `business_industry_disclosure` | `AMCOR_2023_10K` p.5 | `unjudged` | Verbatim Item 1 Business industry description. |
| `financebench_id_01254` | MGM Resorts | `dividend_policy_disclosure` | `MGMRESORTS_2022_10K` p.32 | `unjudged` | Exact `USD 0.01 per share` annual dividend maintained throughout FY2022. |
| `financebench_id_01474` | PepsiCo | `management_guidance_disclosure` | `PEPSICO_2023Q1_EARNINGS` p.1 | `unjudged` | Verbatim management disclosure citing strong start to FY2023. |
| `financebench_id_01476` | PepsiCo | `management_guidance_disclosure` | `PEPSICO_2023Q1_EARNINGS` p.1 | `unjudged` | Exact `Decimal` calculation: `1 percentage point (from 8% to 9%)`. |
| `financebench_id_01935` | Amcor | `dated_8k_agenda` | `AMCOR_2022_8K_dated-2022-07-01` p.2 | `unjudged` | Verbatim Item 8.01 Supplemental Indentures disclosure matching exact filing date. |

**Fail-closed negative controls retained as `ABSTAIN`:**
- `financebench_id_00476` (American Express FY2022 Section 12(b) cover is an empty/image-only cover page in text layer → `operand_missing:section_12b_table_unavailable`).
- `financebench_id_01079` (Amcor) & `financebench_id_02416` (Pfizer): acquisitions completeness guard prevents partial list releases.

---

## 2. Vietnamese Disclosure QA & 2×2 Corpus-by-Reader Ablation

### Retention on original corpora
- **VN Dev24 (`vn_filing_evidence_dev24.json`):** `16/16` grounded_correct, `8/8` correct refusals, `16/16` unpinned, `0` wrong releases, `0` unstable across cold/warm/ties.
- **VN Previously Opened Validation (`vn_validation_30_suite.json`, original audited BCTCs only):** `30/30` EN & VI, `16/24` complete, `8/24` PARTIAL, `16/16` Chat/API/MCP transport parity.

### Dynamic VN causal reader (`src/retrieval/vn_causal_passage.py`)
Replaced the fixed `_TOPICS` allowlist with `extract_dynamic_vn_terms(question, chunks)` backed by `VN_METRIC_ALIASES`, dynamic filing heading phrases, financial acronym extraction (with ticker exclusion), and explicit consolidated-vs-parent scope & comparative-year guards. Preserved `legacy_fixed_topics=True` for matched ablation.

### 2×2 Corpus-by-Reader Comparison on the 8 VN PARTIAL Variance Questions

Manifest: [`m4_vn_expanded_manifest.json`](m4_vn_expanded_manifest.json) (strictly ≤1 official FY2024 Annual Report and ≤1 official FY2024 Management Explanation per relevant issuer: `MSN`, `GAS`, `DGC`, `BID`; sealed VN test issuers strictly untouched). Machine-readable output: [`m4_vn_2x2_ablation.json`](m4_vn_2x2_ablation.json).

| Arm | Reader | Corpus | Complete / 8 | PARTIAL / 8 | Completed Issuers |
|---|---|---|---:|---:|---|
| `arm0_legacy_original` | Legacy fixed `_TOPICS` | Original audited BCTCs | 0/8 | 8/8 | `[]` |
| `arm1_dynamic_original` | Dynamic M4 reader | Original audited BCTCs | 0/8 | 8/8 | `[]` |
| `arm2_legacy_expanded` | Legacy fixed `_TOPICS` | Expanded official FY2024 disclosures | 0/8 | 8/8 | `[]` |
| `arm3_dynamic_expanded` | Dynamic M4 reader + companion verification | Expanded official FY2024 disclosures | **3/8** | **5/8** | `['MSN']` |

- **Explicit document pin check (`VAL_VAR_MSN_REV` pinned to `MSN_FY2024_HOSE_AUDITED`):** remained `PARTIAL` (`stayed_partial_as_required: true`) even with expanded disclosures loaded.
- **Newly completed explanations (3/8, all verified consolidated Group disclosures):**
  - `VAL_VAR_MSN_REV`: `VN_DOC:MSN_FY2024_ANNUAL_REPORT` p.51 (consolidated FY2024 revenue +6.3% driven by core consumer-retail and MHT contractual deliveries).
  - `VAL_VAR_MSN_GM`: `VN_DOC:MSN_FY2024_ANNUAL_REPORT` p.69 (consolidated FY2024 gross margin 28.3% → 29.7% driven by operational efficiency and cost management).
  - `VAL_VAR_MSN_NI`: `VN_DOC:MSN_FY2024_ANNUAL_REPORT` p.50 (consolidated FY2024 NPAT growth driven by core consumer-retail profitability).
- **Remaining 5/8 kept honestly `PARTIAL` (missing or scope-mismatched official disclosures):**
  - `DGC` (`VAL_VAR_DGC_REV`): HOSE management explanation (`2025-03-03`) explicitly explains **separate parent-company profit after tax** (subsidiary profit distributions), NOT consolidated net revenue; Annual Report (`2025-03-14`) gives revenue breakdown tables without a causal consolidated revenue sentence.
  - `BID` (`VAL_VAR_BID_NII`, `VAL_VAR_BID_CIR`): Annual Report (`2025-04-18`, p.33) reports **standalone commercial bank (`khối NHTM`) CIR declining 33.6% → 33.5%** (opposite scope and opposite direction to consolidated audited CIR `34.35% → 34.50%`), and provides no consolidated causal prose for NII. Scope and direction guards correctly blocked release.
  - `GAS` (`VAL_VAR_GAS_REV`, `VAL_VAR_GAS_GM`): HOSE filing (`2025-03-19`) is a 2-page CBTT notice pointing to `pvgas.com.vn`, which returns HTTP 403 WAF; retained honestly as missing official disclosure.
