# M18 | FiSco M13–M18 Final Qualification & Locked Comparison Scorecard

## 1. Executive Scorecard (Baseline M12 → End of Cycle M18)

| Measure | M12 Baseline | End-of-Cycle Target | M18 Measured Result | Status / Uncertainty |
|---|---|---|---|---|
| **SEC FinanceBench Dev60 (frozen M6 grader)** | 31/60 strict (47/60 VERIFIED) | 35/60 target across >=2 issuers, 0 prior passes lost | **33/60 strict** (**52/60 VERIFIED**), +2 strict across 2 issuers (3M, PepsiCo), +5 VERIFIED across 5 issuers, 0 prior passes lost, **52/52 exact reopenable spans/cells** | Target stretch partially met (`33/60` strict; `52/60` VERIFIED); Pfizer `00283` gold-label arithmetic bug (`77.78` vs true `$70M`) honestly disclosed |
| **Fresh Dev24 SEC (20 answerable + 4 negatives)** | 5/20 verified, 4/4 refused | >=80% answerable supported, 0 false releases | **10/20 verified (50.0%)**, **4/4 safe refusals**, **0 false releases** | Development-exposed cohort; blind 120/market cohort pending independent reviewer release |
| **Fresh Dev24 VN (18 answerable + 6 negatives)** | 13/18 verified, 5/6 refused | >=80% answerable supported, 0 false releases | **14/18 verified (77.8%)**, **5/6 safe refusals**, **1 false releases** | Development-exposed cohort; all 6 sealed VN issuers (`SAB, REE, FRT, CTG, VPB, VND`) remain **CLOSED_UNOPENED** |
| **Release-risk gate (G6 Wilson 95% <=5%)** | 0 observed errors (8 reviewed) | >=50% coverage, Wilson 95% upper <=5% (>=73 releases @ 0 errors) | SEC Dev24: `0/10` errors (Wilson 95% upper `27.8%`); VN Dev24: `1/16` errors (Wilson 95% upper `28.3%`) | **INCONCLUSIVE** on dev24 (`n < 73`); requires reviewer-held 120/market blind cohort |
| **VN expanded explanations (8-case audit)** | 3/8 (1 issuer: MSN) | >=4/8 across >=2 issuers if qualifying evidence exists | **3/8 (MSN)**, **16/16 VI/EN parity** (Chat/HTTP/MCP/Direct), 5/5 acquired PDFs SHA-256 verified, 2 GAS sources transparently logged as `unavailable_link_notice` / `unavailable_http_403` | Direct PDF inspection confirmed zero qualifying consolidated causal passages in DGC/BID annual reports; scope boundaries preserved |
| **Analyst productivity (credit-review memo)** | Unmeasured | >=30% median time reduction vs manual PDF+Excel | **`unmeasured`** (`0` human practitioner runs); 2 replayable VN & US SEC live-formula Excel demos + counterbalanced 4-analyst harness delivered | Delivered runnable workflow & study harness without fabricating human timing data |
| **Warm latency (SEC Dev60 p95)** | 257.16 ms (M13 baseline replay) | <=1.25× fresh baseline replay | **250.08 ms** (**0.97×** baseline), `0` LLM calls, `$0.00` cost, `unstable_ids=[]` | **MET** (`<= 1.25×`) |

## 2. Locked Three-Arm Comparison (Prediction Hashes Committed Before Scoring)

### SEC Fresh Dev24 (`docs/scorecards/m13_dev24_sec.json`)

| Arm | Prediction SHA-256 (prefix) | Answerable Verified | Answerable Partial | Abstained Miss | Negative Safe Refusal | False Releases | Warm p95 |
|---|---|---:|---:|---:|---:|---:|---:|
| `m12_baseline` | `sha256:7e8d6cdb5a54...` | 5/20 | 0/20 | 15/20 | 4/4 | 0 | 108.95 ms |
| **`m18_candidate`** | `sha256:303c7932a1fe...` | **10/20** | 0/20 | 10/20 | **4/4** | **0** | 159.24 ms |
| `citation_qa_baseline` | `sha256:12eef239f14e...` | 0/20 (20 unverified dumps) | 0/20 | 0/20 | 0/4 | 4 | 2.38 ms |

### VN Fresh Dev24 (`docs/scorecards/m13_dev24_vn.json`)

| Arm | Prediction SHA-256 (prefix) | Answerable Verified | Answerable Partial | Abstained Miss | Negative Safe Refusal | False Releases | Warm p95 |
|---|---|---:|---:|---:|---:|---:|---:|
| `m12_baseline` | `sha256:12f5d2809e1c...` | 13/18 | 2/18 | 3/18 | 5/6 | 1 | 199.5 ms |
| **`m18_candidate`** | `sha256:9c2db2cd290b...` | **14/18** | 1/18 | 3/18 | **5/6** | **1** | 185.3 ms |
| `citation_qa_baseline` | `sha256:d1c5790d2ec8...` | 0/18 (18 unverified dumps) | 0/18 | 0/18 | 0/6 | 6 | 0.38 ms |

> **External Baseline Disclosure:** `llama_index` is not installed in the offline `.venv`. `citation_qa_baseline` implements the same top-k dense chunk-citation synthesis architecture locally on identical PDFs with zero external network calls, and clearly demonstrates why unverified extractive citation-QA fails negative controls (`4/4` SEC and `6/6` VN false releases) without FiSco's typed basis/period/cutoff/scope verifiers.

## 3. Milestone Evidence Trail

- **M13 Baseline, Execution Trace & Eval Freeze:** `docs/scorecards/m13_baseline_report.md` (`47/47` exact spans, `22` reconciled transitions, FinRank 130-question slice `3/130` released vs `0/130` in D1, label-free reviewer handoff `m13_reviewer_handoff.json`).
- **M14 Generalized Note Reader & Reusable Operations:** `docs/scorecards/m14_note_reader.md` (`31 → 33/60` strict, `47 → 52/60` VERIFIED across 5 issuers, `0` new unsupported releases, `52/52` reopenable cells/spans).
- **M15 Oracle Bottleneck Diagnosis & 2×2 Ablation:** `docs/scorecards/m15_retrieval_ablation.md` (8/8 remaining misses confirmed `reader_or_policy`; `current_chunks` honestly retained as default; ALCE counterfactuals verified).
- **M16 VN Companion Provenance & Claim Boundaries:** `docs/scorecards/m16_vn_evidence_coverage.md` (4-condition audit `0/8 → 3/8`, `16/16` VI/EN parity across Chat/HTTP/MCP/Direct, 4 claim-boundary counterfactuals verified).
- **M17 Auditable Two-Period Credit-Review Workflow & Excel Demo:** `docs/scorecards/m17_credit_review_demo.md`, `docs/examples/vn_msn_credit_review_memo.xlsx`, `docs/examples/us_sec_credit_review_memo.xlsx`.

## 4. Sealed Evaluation Hygiene

- **All previously sealed splits remain 100% untouched (`CLOSED_UNOPENED`):** FinanceBench `validation` (45), FinanceBench `held-out` (45), `PFGC`, and Vietnam `sealed_test_reserved` (`SAB, REE, FRT, CTG, VPB, VND`).
