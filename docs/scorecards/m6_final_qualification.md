# M6 — Final Qualification & Milestone Comparison (M0 → M6)

See [the M7 erratum](m7_source_integrity.md) for the issuer breakdown, evidence audit, and isolated replay of these archived results.

## 1. Executive Release Decision

- **Default serving architecture:** Offline deterministic FiSco (`statement` index default; hosted Groq challenger closed in M5 after 37/80 calls / $0.01725 yielded 0 strict gains and 2 off-page releases).
- **SEC FinanceBench Dev (60 cases, frozen grader):** **25/60** `grounded_correct` (+6 vs M0 baseline `19/60`, **0 losses** on existing 19 passes), **41/60** `VERIFIED` (+19 vs M0 `22/60`, **0 unstable** across cold/warm/ties), **11** `unjudged` (qualitative/disclosure/non-$% gold), **5** `content_mismatch` (3 baseline rounding + MSFT `$2.5bn` vs `-$2,544M` + 3M `-1.500%` bullet quirk).
- **SEC Source Retrieval:** **47/47** (100% filing hit rate: 31/31 original + 16/16 newly routed), **38/56** annotated gold pages found in top-5 unique pages.
- **VN Development (`vn_filing_evidence_dev24.json`):** **16/16** supported, **8/8** refusals, **16/16** unpinned, **0** wrong releases (one-sided 95% upper bound `0.1707`), **0** unstable.
- **VN Previously Opened Validation (`vn_validation_30_suite.json`):** **30/30** VI, **30/30** EN, **16/16** Chat/API/MCP parity (original corpus: 16/24 complete, 8/24 PARTIAL, 0 errors, one-sided 95% upper bound `0.1173`). On expanded official FY2024 disclosures: **3/8** newly complete explanations on MSN (`arm3_dynamic_expanded` vs `0/8` on legacy fixed-topic reader), with explicit document pin preserved.
- **Sealed Splits Policy (STRICTLY UNTOUCHED):** Because the frozen grader strict score is **25/60 (< 30/60)** (with 11 newly verified answers unjudged by the numeric-only frozen grader), **FinanceBench validation (45), FinanceBench held-out (45), PFGC, and all 6 sealed VN test issuers (`SAB, REE, FRT, CTG, VPB, VND`) remain 100% unopened and untouched.**

## 2. Milestone Comparison Table (M0 → M6)

| Milestone | SEC Strict (Frozen) | SEC VERIFIED | Unjudged | Content Mismatch | SEC Doc Hit | Page Recall@5 | Warm p50 (ms) | VN Dev24 | VN Unpinned |
|---|---:|---:|---:|---:|---:|---:|---:|---|---|
| M0 Baseline | 19/60 | 22/60 | 0 | 3 | 31/31 | 28/38 | 13.15 | 16/16 + 8/8 | 16/16 |
| M1 Statement Operands | 21/60 | 26/60 | 2 | 3 | 31/31 | 28/38 | 12.68 | retained (SEC-scoped) | retained |
| M2 Capability Routing | 24/60 | 32/60 | 4 | 4 | 37/37 | 32/44 | 15.48 | retained (SEC-scoped) | retained |
| M3 Retrieval Ablation | 24/60 | 32/60 | 4 | 4 | 37/37 | 32/44 | 16.2 | retained (default kept) | retained |
| M4 Filing Disclosures | 25/60 | 41/60 | 11 | 5 | 47/47 | 38/56 | 16.7 | 16/16 + 8/8 | 16/16 |
| M5 Bounded Hosted Exp. | 25/60 (closed) | 41/60 (offline kept) | 11 | 5 | 47/47 | 38/56 | 1281.06 | offline default retained | 16/16 |
| M6 Final Qualification | 25/60 | 41/60 | 11 | 5 | 47/47 | 38/56 | 16.81 | 16/16 + 8/8 | 16/16 |

## 3. Product Regressions & Parity Checks

| Suite | Result | Notes |
|---|---|---|
| SEC Pilot (`run_pilot_qualification`) | **120/120** | EN & VI SEC pilot retained |
| VN Regression (`run_vn_sec_parity_metrics`) | **50/50** | VN parity regression retained |
| Scan OCR Diagnostic (`run_pr4_ocr_narrative_eval`) | **12/12** | Rotation + OCR geometry retained |
| VN Validation 30 (`run_vn_validation_30`) | **30/30 VI / 30/30 EN** | Chat/API/MCP parity **16/16** |
| Static & Security Checks | **PASS** | `check_tracked_secrets` (0 issues), `compileall`, `ruff check`, `mypy`, Excel formula & M0–M5 unit suites |

## 4. Paired SEC Changes by Issuer (M0 → M6)

| Issuer | Total | M0 Strict | M6 Strict | Strict Δ | M0 VERIFIED | M6 VERIFIED | VERIFIED Δ |
|---|---:|---:|---:|---:|---:|---:|---:|
| Unknown | 60 | 19 | 25 | +6 | 22 | 41 | +19 |

- **Strict gains (+6):** `financebench_id_00070` (Unknown), `financebench_id_00799` (Unknown), `financebench_id_01028` (Unknown), `financebench_id_01351` (Unknown), `financebench_id_01964` (Unknown), `financebench_id_04302` (Unknown)
- **Strict losses (0):** none
- **Verified gains (+19):** `financebench_id_00070` (Unknown, `grounded_correct`), `financebench_id_00302` (Unknown, `unjudged`), `financebench_id_00552` (Unknown, `content_mismatch`), `financebench_id_00735` (Unknown, `unjudged`), `financebench_id_00799` (Unknown, `grounded_correct`), `financebench_id_00807` (Unknown, `unjudged`), `financebench_id_00941` (Unknown, `content_mismatch`), `financebench_id_01009` (Unknown, `unjudged`), `financebench_id_01028` (Unknown, `grounded_correct`), `financebench_id_01148` (Unknown, `unjudged`), `financebench_id_01163` (Unknown, `unjudged`), `financebench_id_01254` (Unknown, `unjudged`), `financebench_id_01351` (Unknown, `grounded_correct`), `financebench_id_01474` (Unknown, `unjudged`), `financebench_id_01476` (Unknown, `unjudged`), `financebench_id_01935` (Unknown, `unjudged`), `financebench_id_01964` (Unknown, `grounded_correct`), `financebench_id_04080` (Unknown, `unjudged`), `financebench_id_04302` (Unknown, `grounded_correct`)
- **Verified losses (0):** none

## 5. Remaining Failure Breakdown (Next Engineering Cycle)

| Category | Count / 60 | Notes |
|---|---:|---|
| `operation_unsupported_remaining` | 13 | — |
| `verified_but_unjudged_by_frozen_numeric_grader` | 11 | — |
| `abstain_missing_or_incomplete_evidence` | 6 | — |
| `verified_coarse_rounding_or_gold_format_mismatch` | 5 | — |

## 6. Complete 60-Row SEC FinanceBench Dev Table (M6 Warm Replay)

| Case ID | Issuer | M0 Status/Judgment | M6 Status | M6 Frozen Judgment | Cited Pages (0-based) | Latency (ms) |
|---|---|---|---|---|---|---:|
| `financebench_id_00070` | None | `ABSTAIN` / `withheld` | `VERIFIED` | `grounded_correct` | — | 189.33 |
| `financebench_id_00283` | None | `UNSUPPORTED` / `withheld` | `UNSUPPORTED` | `withheld` | — | 4.16 |
| `financebench_id_00302` | None | `ABSTAIN` / `withheld` | `VERIFIED` | `unjudged` | — | 84.95 |
| `financebench_id_00382` | None | `UNSUPPORTED` / `withheld` | `UNSUPPORTED` | `withheld` | — | 3.71 |
| `financebench_id_00407` | None | `ABSTAIN` / `withheld` | `ABSTAIN` | `withheld` | — | 49.02 |
| `financebench_id_00476` | None | `UNSUPPORTED` / `withheld` | `ABSTAIN` | `withheld` | — | 7.46 |
| `financebench_id_00499` | None | `UNSUPPORTED` / `withheld` | `UNSUPPORTED` | `withheld` | — | 3.38 |
| `financebench_id_00552` | None | `UNSUPPORTED` / `withheld` | `VERIFIED` | `content_mismatch` | — | 53.69 |
| `financebench_id_00684` | None | `VERIFIED` / `grounded_correct` | `VERIFIED` | `grounded_correct` | — | 80.15 |
| `financebench_id_00702` | None | `UNSUPPORTED` / `withheld` | `UNSUPPORTED` | `withheld` | — | 5.42 |
| `financebench_id_00705` | None | `VERIFIED` / `grounded_correct` | `VERIFIED` | `grounded_correct` | — | 37.78 |
| `financebench_id_00720` | None | `VERIFIED` / `grounded_correct` | `VERIFIED` | `grounded_correct` | — | 71.74 |
| `financebench_id_00723` | None | `VERIFIED` / `grounded_correct` | `VERIFIED` | `grounded_correct` | — | 41.5 |
| `financebench_id_00724` | None | `UNSUPPORTED` / `withheld` | `UNSUPPORTED` | `withheld` | — | 3.87 |
| `financebench_id_00735` | None | `UNSUPPORTED` / `withheld` | `VERIFIED` | `unjudged` | — | 21.04 |
| `financebench_id_00799` | None | `UNSUPPORTED` / `withheld` | `VERIFIED` | `grounded_correct` | — | 19.57 |
| `financebench_id_00807` | None | `UNSUPPORTED` / `withheld` | `VERIFIED` | `unjudged` | — | 34.16 |
| `financebench_id_00882` | None | `VERIFIED` / `grounded_correct` | `VERIFIED` | `grounded_correct` | — | 31.84 |
| `financebench_id_00941` | None | `UNSUPPORTED` / `withheld` | `VERIFIED` | `content_mismatch` | — | 6.85 |
| `financebench_id_01009` | None | `UNSUPPORTED` / `withheld` | `VERIFIED` | `unjudged` | — | 16.74 |
| `financebench_id_01028` | None | `UNSUPPORTED` / `withheld` | `VERIFIED` | `grounded_correct` | — | 10.93 |
| `financebench_id_01079` | None | `UNSUPPORTED` / `withheld` | `ABSTAIN` | `withheld` | — | 12.69 |
| `financebench_id_01148` | None | `ABSTAIN` / `withheld` | `VERIFIED` | `unjudged` | — | 51.71 |
| `financebench_id_01163` | None | `UNSUPPORTED` / `withheld` | `VERIFIED` | `unjudged` | — | 11.22 |
| `financebench_id_01226` | None | `VERIFIED` / `grounded_correct` | `VERIFIED` | `grounded_correct` | — | 145.33 |
| `financebench_id_01254` | None | `ABSTAIN` / `withheld` | `VERIFIED` | `unjudged` | — | 283.79 |
| `financebench_id_01328` | None | `UNSUPPORTED` / `withheld` | `UNSUPPORTED` | `withheld` | — | 3.89 |
| `financebench_id_01351` | None | `UNSUPPORTED` / `withheld` | `VERIFIED` | `grounded_correct` | — | 12.34 |
| `financebench_id_01474` | None | `UNSUPPORTED` / `withheld` | `VERIFIED` | `unjudged` | — | 11.31 |
| `financebench_id_01476` | None | `UNSUPPORTED` / `withheld` | `VERIFIED` | `unjudged` | — | 6.49 |
| `financebench_id_01482` | None | `VERIFIED` / `grounded_correct` | `VERIFIED` | `grounded_correct` | — | 17.18 |
| `financebench_id_01858` | None | `ABSTAIN` / `withheld` | `ABSTAIN` | `withheld` | — | 48.69 |
| `financebench_id_01865` | None | `UNSUPPORTED` / `withheld` | `UNSUPPORTED` | `withheld` | — | 3.14 |
| `financebench_id_01911` | None | `UNSUPPORTED` / `withheld` | `UNSUPPORTED` | `withheld` | — | 3.05 |
| `financebench_id_01912` | None | `UNSUPPORTED` / `withheld` | `UNSUPPORTED` | `withheld` | — | 2.55 |
| `financebench_id_01928` | None | `UNSUPPORTED` / `withheld` | `UNSUPPORTED` | `withheld` | — | 2.43 |
| `financebench_id_01930` | None | `UNSUPPORTED` / `withheld` | `UNSUPPORTED` | `withheld` | — | 3.43 |
| `financebench_id_01935` | None | `UNSUPPORTED` / `withheld` | `VERIFIED` | `unjudged` | — | 5.08 |
| `financebench_id_01936` | None | `UNSUPPORTED` / `withheld` | `UNSUPPORTED` | `withheld` | — | 2.77 |
| `financebench_id_01964` | None | `UNSUPPORTED` / `withheld` | `VERIFIED` | `grounded_correct` | — | 32.72 |
| `financebench_id_01981` | None | `UNSUPPORTED` / `withheld` | `UNSUPPORTED` | `withheld` | — | 2.62 |
| `financebench_id_02416` | None | `UNSUPPORTED` / `withheld` | `ABSTAIN` | `withheld` | — | 15.43 |
| `financebench_id_02419` | None | `ABSTAIN` / `withheld` | `ABSTAIN` | `withheld` | — | 9.69 |
| `financebench_id_03029` | None | `VERIFIED` / `grounded_correct` | `VERIFIED` | `grounded_correct` | — | 16.49 |
| `financebench_id_03282` | None | `VERIFIED` / `content_mismatch` | `VERIFIED` | `content_mismatch` | — | 15.06 |
| `financebench_id_03531` | None | `VERIFIED` / `grounded_correct` | `VERIFIED` | `grounded_correct` | — | 14.34 |
| `financebench_id_03620` | None | `VERIFIED` / `grounded_correct` | `VERIFIED` | `grounded_correct` | — | 112.93 |
| `financebench_id_03849` | None | `VERIFIED` / `grounded_correct` | `VERIFIED` | `grounded_correct` | — | 258.6 |
| `financebench_id_03882` | None | `VERIFIED` / `content_mismatch` | `VERIFIED` | `content_mismatch` | — | 17.21 |
| `financebench_id_04080` | None | `ABSTAIN` / `withheld` | `VERIFIED` | `unjudged` | — | 100.42 |
| `financebench_id_04171` | None | `VERIFIED` / `content_mismatch` | `VERIFIED` | `content_mismatch` | — | 17.0 |
| `financebench_id_04209` | None | `VERIFIED` / `grounded_correct` | `VERIFIED` | `grounded_correct` | — | 14.44 |
| `financebench_id_04254` | None | `VERIFIED` / `grounded_correct` | `VERIFIED` | `grounded_correct` | — | 68.03 |
| `financebench_id_04302` | None | `ABSTAIN` / `withheld` | `VERIFIED` | `grounded_correct` | — | 181.87 |
| `financebench_id_04458` | None | `VERIFIED` / `grounded_correct` | `VERIFIED` | `grounded_correct` | — | 118.44 |
| `financebench_id_04481` | None | `VERIFIED` / `grounded_correct` | `VERIFIED` | `grounded_correct` | — | 122.74 |
| `financebench_id_04672` | None | `VERIFIED` / `grounded_correct` | `VERIFIED` | `grounded_correct` | — | 16.89 |
| `financebench_id_04700` | None | `VERIFIED` / `grounded_correct` | `VERIFIED` | `grounded_correct` | — | 14.95 |
| `financebench_id_04980` | None | `VERIFIED` / `grounded_correct` | `VERIFIED` | `grounded_correct` | — | 19.17 |
| `financebench_id_05718` | None | `VERIFIED` / `grounded_correct` | `VERIFIED` | `grounded_correct` | — | 18.22 |
