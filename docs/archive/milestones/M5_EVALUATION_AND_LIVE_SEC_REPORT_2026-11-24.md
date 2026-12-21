# FilingScope M3–M5 Evaluation, Live SEC Discovery & Promotion Decision (2026-11-24)

**Commit evaluated:** `5d1570f` (M3 Live SEC Discovery + Local MCP, M4.1 Measurement Repair, M4.2–M4.3 Financial Interpretation & Disclosures, M4.4 `adaptive_v2` Challengers)  
**Matched-writer baseline:** `c0b50e4` (`m2-3-paired-7policy-20261124-c0b50e4`, deterministic writer, `0` Groq LLM calls)  
**Dataset:** Frozen public FinanceBench development split (`60` questions, `11` issuer clusters; label-free runtime; offline CPU, `6` threads, warmed local HF cache, `sparse-index-v3`).  
**Sealed data status:** Performance Food Group (**PFGC**, CIK `0001618673`) final acceptance data was **not** accessed, discovered, predicted, or scored; `RESERVED_ACCEPTANCE_CIKS` explicitly blocks PFGC in Live SEC mode as well. The 45-question FinanceBench validation split was **not** consumed because no retrieval challenger cleared the pre-registered development promotion gate.  
**Analysis receipt:** `.local/release-20261220/financebench-groq120b-2026-11-23/m5-paired-6policy-20261124-5d1570f/m5-paired-analysis.json`  
**SHA-256:** `sha256:5f7b08b9df98c94976e5f788dcfefab90164195559f316e9d3ea8fb5827e9697`

---

## 1. Matched-Writer Answer-Stack Gains (`c0b50e4` → `5d1570f` on `statement`)

Both runs used identical deterministic writer settings (`writer_settings_matched = true`, `answer_model_id = filingscope-deterministic-report-writer`, `0` Groq API calls) on the exact same 60-question development split:

| Metric (`statement` policy, 60 dev questions) | M2 Baseline (`c0b50e4`) | M5 Candidate (`5d1570f`) | Delta |
|---|---:|---:|---:|
| Total `VERIFIED` releases | 16 | **22** | **+6** |
| **Genuinely grounded `VERIFIED` answers** | **16** | **22** | **+6 (+37.5%)** |
| Incorrect `VERIFIED` releases | 0 | **0** | **0** |
| Distinct issuers with grounded answers | 9 | **10** | **+1** (Pfizer added) |
| Citation completeness on `VERIFIED` | 16 / 16 (100%) | **22 / 22 (100%)** | 0 pp |
| Requested-format adherence on `VERIFIED` | 14 / 16 (87.5%) | **19 / 19 (100%)** | **+12.5 pp** |
| Typed final-result exact on `VERIFIED` | 14 / 16 | **16 / 19** | +2 |
| `ABSTAIN` / `UNSUPPORTED` counts | 13 / 31 | **9 / 29** | -4 / -2 |
| Route-eligible / retriever-invoked cases | 29 / 20 | **31 / 21** | +2 / +1 |
| Retrieved top-10 union complete (`AllEv@10`) | 11 / 20 (55.0%) | **14 / 21 (66.7%)** | **+3 cases** |
| Returned sources with all gold pages (60 cases) | 19 / 60 | **23 / 60** | **+4** |
| **Claim-linked sources with all gold pages (60 cases)** | **15 / 60** | **21 / 60** | **+6** |

> **Target check (M4.2–M4.3):** Added **6** newly grounded `VERIFIED` answers across **4** issuers (**PepsiCo** ×3 disclosures, **Nike**, **MGM Resorts**, **Pfizer**) — exceeding the `≥ 4` cases across `≥ 3` issuers target — with **0** newly incorrect releases, **2** formatting-only repairs counted separately (`03849` MGM `7.9%`, `04302` Nike `55.1%`), and `100%` (`19/19`) requested-format adherence.

### Blinded-Review Diff Table (All 9 Changed Cases, `c0b50e4` → `5d1570f`, `statement`)

| Case ID | Issuer | Change Type | Status (`old → new`) | Gold Filing & Page (`claim_gold`) | Verified Output Summary (`5d1570f`) | Grounded? |
|---|---|---|---|---|---|---|
| `financebench_id_00302` | Pfizer | **Newly grounded** (abbreviated `FY20`/`FY21` + growth display name) | `ABSTAIN → VERIFIED` | `PFIZER_2021_10K` p.58 (`True`) | Net PP&E `USD 13,745M` (FY2020) → `USD 14,882M` (FY2021), growth `+8.27%` `[Source 1]` | Yes |
| `financebench_id_00705` | PepsiCo | **Newly grounded** (8-K credit facility increase) | `UNSUPPORTED → VERIFIED` | `PEPSICO_2023_8K_dated-2023-05-30` p.1 (`True`) | Increased 5-year unsecured revolving credit agreement on May 26, 2023 by `USD 400,000,000` (`$3.8B → $4.2B`) `[Source 1]` | Yes |
| `financebench_id_00882` | PepsiCo | **Newly grounded** (8-K total credit capacity + page hydration) | `UNSUPPORTED → VERIFIED` | `PEPSICO_2023_8K_dated-2023-05-30` p.1 (`True`) | Total committed borrowing capacity `USD 8,400,000,000` (`$4.2B` 364-day + `$4.2B` 5-year) `[Source 1]` | Yes |
| `financebench_id_01482` | PepsiCo | **Newly grounded** (8-K AGM shareholder vote) | `UNSUPPORTED → VERIFIED` | `PEPSICO_2023_8K_dated-2023-05-05` p.3 (`True`) | Net-zero congruency report shareholder proposal **defeated** (`For 19,718,780`, `Against 977,228,788`, `Abstain 23,200,321`) `[Source 1]` | Yes |
| `financebench_id_04080` | Nike | **Newly grounded** (`inventory_turnover` + split balance-sheet header) | `ABSTAIN → VERIFIED` | `NIKE_2021_10K` p.58, p.60 (`True`) | COGS `USD 24,576M` / avg inventory (`7,367M`, `6,854M`) = **`3.46`** `[Source 1] [Source 2]` | Yes |
| `financebench_id_04171` | MGM Resorts | **Newly grounded** (Exhibit 99.3 affiliate exclusion) | `ABSTAIN → VERIFIED` | `MGMRESORTS_2018_10K` p.56 (`True`) | Consolidated FY2018 accounts payable `USD 302.578 million` (`$302,578 thousand` exact; gold rounds to `$303.00M`) `[Source 1]` | Yes |
| `financebench_id_03849` | MGM Resorts | **Format repair** (counted separately; Exhibit 99.3 excluded) | `VERIFIED → VERIFIED` | `MGMRESORTS_2020_10K` p.64, p.66 (`True`) | 3-year mean CapEx/revenue `7.87%` → **`7.9%`** (requested 1 decimal place) `[Source 1–4]` | Yes |
| `financebench_id_04302` | Nike | **Format repair** (counted separately) | `VERIFIED → VERIFIED` | `NIKE_2018_10K` p.45 (`True`) | 3-year mean COGS/revenue `55.11%` → **`55.1%`** (requested 1 decimal place) `[Source 1]` | Yes |
| `financebench_id_01928` | Amcor | **Basis guard** (Adjusted Non-GAAP EBITDA withheld pre-retrieval) | `ABSTAIN → UNSUPPORTED` | `AMCOR_2023Q4_EARNINGS` p.11 (`False`) | Cleanly withheld (`requested_ebitda_basis_not_supported`) without substituting GAAP operating income | N/A (withheld) |

*Note on temporal negative guard (`financebench_id_02419`, Pfizer Upjohn spin-off):* remained cleanly `ABSTAIN` (not falsely released).

---

## 2. Frozen `5d1570f` Paired Evaluation Across All 6 Retrieval Policies

Denominators were identical across all six arms: `60` total questions (`11` issuer clusters), `31` route-eligible, `21` retriever-invoked (`53` total `retrieve()` calls, `65` tool calls), `0` Groq LLM calls.

| Policy | Grounded `VERIFIED` (Issuers) | Incorrect Releases | Citation Complete | Format Adherent | `AllEv@10` (21 invoked) | Returned Gold (60) | Claim-Linked Gold (60) | Isolated Call p50 / p95 (ms) | p95 vs `statement` | FTS5 Calls | MiniLM Pairs |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| **`statement` (default)** | **22 (10)** | **0** | 22/22 | 19/19 | 14/21 | 23 | 21 | **102.2 / 174.0** | **1.00×** | 0 | 0 |
| `dense` | 22 (10) | 0 | 22/22 | 19/19 | 14/21 | 23 | **22** | 69.4 / 138.4 | 0.80× | 0 | 0 |
| `hybrid_statement` | 22 (10) | 0 | 22/22 | 19/19 | 15/21 | 25 | 21 | 105.3 / 171.6 | 0.99× | 52 | 0 |
| `adaptive_v2_no_rerank` | 22 (10) | 0 | 22/22 | 19/19 | 15/21 | 25 | 21 | **89.2 / 162.5** | **0.93×** | **13** | 0 |
| `adaptive_v2` | 22 (10) | 0 | 22/22 | 19/19 | 15/21 | 25 | 21 | 126.5 / 277.3 | 1.59× | **13** | **52** |
| `hybrid_statement_rerank` | 22 (10) | 0 | 22/22 | 19/19 | **16/21** | **26** | 21 | 1,044.1 / 2,559.6 | 14.71× | 52 | 1,040 |

### `adaptive_v2` / `adaptive_v2_no_rerank` Escalation Telemetry (`52` adaptive-eligible calls out of `53`)
- **Satisfied directly by `statement` (0 escalation):** `38 / 52` calls (`73.1%`), plus `1 / 52` empty-requirement call served directly by `statement` with `0` FTS5 calls and `0` MiniLM pairs (`statement_direct_no_requirements`).
- **Targeted escalations (`13 / 52` calls, `25.0%`):** triggered strictly by unmet typed requirements (`operating_margin:FY2022` ×4, `gross_margin:FY2023` ×2, `gross_margin:FY2022` ×2, `short_term_investments:FY2023` ×1, `credit_facility_capacity` ×1, `dividends:FY2022` ×1, `dividends:any` ×1, `capital_expenditures:FY2020` ×1), adding `28` (`adaptive_v2_no_rerank`) / `29` (`adaptive_v2`) new evidence chunks.
- **Efficiency gains:**
  - `adaptive_v2_no_rerank` cut FTS5 calls by **75.0%** (`52 → 13`) while matching `hybrid_statement` on `AllEv@10` (`15/21`) and returned gold pages (`25/60`) at **`0.93×`** `statement` p95 (`162.5 ms` vs `174.0 ms`).
  - `adaptive_v2` cut MiniLM cross-encoder pairs by **95.0%** (`1,040 → 52`, capped at `<= 4` candidates per escalated call) and lowered isolated p95 by **9.2×** (`2,559.6 ms → 277.3 ms`) compared to unconditional `hybrid_statement_rerank`.

---

## 3. Promotion Decision & Bootstrap Gate Check

**Decision (2026-11-24): RETAIN `statement` as the serving default. Do NOT promote any retrieval challenger and do NOT consume the 45-question FinanceBench validation split.**

| Challenger vs `statement` | Grounded Delta | 10,000-Sample Cluster Bootstrap 95% CI (`11` clusters, seed `20261124`) | `AllEv@10` Delta | Citation Complete | p95 vs `statement` (`≤ 1.25×`) | Promotion Gate |
|---|---:|---|---:|---:|---:|---|
| `dense` | `0` (`22` vs `22`) | `[0.0000, 0.0000]` | `0` | `22/22` (Pass) | `0.796×` (Pass) | **FAIL** (needs `≥ +2` grounded across `≥ 2` issuers) |
| `hybrid_statement` | `0` (`22` vs `22`) | `[0.0000, 0.0000]` | `+1` | `22/22` (Pass) | `0.986×` (Pass) | **FAIL** |
| `adaptive_v2_no_rerank` | `0` (`22` vs `22`) | `[0.0000, 0.0000]` | `+1` | `22/22` (Pass) | `0.934×` (Pass) | **FAIL** |
| `adaptive_v2` | `0` (`22` vs `22`) | `[0.0000, 0.0000]` | `+1` | `22/22` (Pass) | `1.594×` (Fail) | **FAIL** |
| `hybrid_statement_rerank` | `0` (`22` vs `22`) | `[0.0000, 0.0000]` | `+2` | `22/22` (Pass) | `14.711×` (Fail) | **FAIL** |

All six policies remain executable and inspectable side-by-side in `.\demo.ps1 -ResearchLab`. Because every challenger achieved `0` additional grounded answers over `statement`, preserving `statement` as default keeps serving latency low and preserves the 45-question validation split for a future genuine retrieval-gated breakthrough.

---

## 4. Dated Live SEC EDGAR Discovery & Local MCP Smoke Results (2026-11-24)

Executed against live official SEC EDGAR APIs (`data.sec.gov` + `www.sec.gov` + isolated EFTS fallback) with content-addressed caching under `.local/filingscope/live-sec-smoke-20261124/` and **zero Groq API key**:

| Acceptance Probe | `knowledge_as_of` | Disposition | Official SEC Accession & Form | Verified Answer / Outcome | Source SHA-256 |
|---|---|---|---|---|---|
| **Cisco latest total assets (EN & VI)** | `2026-11-24` | `VERIFIED` | `0000858877-26-000185` (`10-Q`, filed `2026-11-17`) | **USD 129,458 million** as of October 24, 2026 (auto-discovered newer Q1 FY2027 10-Q beyond the Sep 2 bundle) | `sha256:184dbb1f0f1506bff480577eae32d55d06f35e2c10e5771ec1b08977786b0bd6` |
| **Cisco latest total assets (Point-in-time Sep 2)** | `2026-09-02` | `VERIFIED` | `0000858877-26-000132` (`10-K`, filed `2026-09-02`) | **USD 129,637 million** as of July 25, 2026 (strictly excludes November 17 10-Q) | `sha256:cd590eef023d8a8b6c215f965503c5bd76d177f275ede9f09e463135a36dedbb` |
| **PepsiCo May 26, 2023 credit facility increase** | `2026-11-24` | `VERIFIED` | `0001104659-23-066134` (`8-K`, filed `2023-05-30`, Item 8.01) | **USD 400 million** (`$4,200M - $3,800M`, paired terminated/entered paragraphs) | `sha256:c0b3f04bd02b67b3ffab6dd76eabb94c14d7049e4fc140512c41d6f5356e23f8` |
| **PepsiCo cutoff exclusion guard** | `2023-05-26` | `ABSTAIN` | `null` (`freshness_outcome: no_filing_on_or_before_cutoff`) | Withheld before filing date `2023-05-30` (zero look-ahead leakage) | N/A |
| **App == CLI == MCP Parity (`verify_live_sec_parity`)** | `2026-11-24` | `parity_verified: true` | `0000858877-26-000185` (identical across `/api/research`, CLI, stdio MCP) | Exact accession + `source_sha256` match with `0` Groq API key | `sha256:184dbb1f...` |
| **Offline byte-identical replay (`client=None`)** | `2026-11-24` | `true` | Both Cisco & PepsiCo replayed strictly from `SourceCache` | Zero network calls; byte-identical output and hashes | Verified |

---

## 5. Sealed Data & Open Release Gates

- **Sealed PFGC boundary:** Performance Food Group (**PFGC**, CIK `0001618673`) was never accessed, downloaded, predicted, or scored; `src/ingestion/sec_client.py` (`RESERVED_ACCEPTANCE_CIKS`) and `src/runtime/live_sec.py` enforce the block in Live SEC and MCP modes as well.
- **Open release gates (remaining operational/human checks outside code):**
  1. **Clean-host Windows verification:** Fresh `.\demo.ps1` / `.\demo.ps1 -LiveSEC` installation, warm restart, interrupted bundle update/rollback, and browser-driven four-flow rehearsal on a clean Windows host.
  2. **Independent human reviewer scoring:** Independent exposure review and blinded final adjudication (required before opening the sealed PFGC final-acceptance cohort).
