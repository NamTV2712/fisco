# FiSco M19–M23 Closing Scorecard & Progression Report (M12 → M18 → M23)

- **Frozen M6 Grader SHA-256:** `dd429c0f1d77c1091a6ff9886fc6a3a199dd43a5542583dc4d9c7590aee6ef52` (**100% untouched** across M12–M23)
- **Sealed Evaluation Sets:** FinanceBench `validation` (45), FinanceBench `held-out` (45), SEC `PFGC`, and VN sealed test issuers (`CTG`, `FRT`, `REE`, `SAB`, `VND`, `VPB`) remain **100% CLOSED_UNOPENED**.
- **LLM Model (Opt-in Hybrid Arm & Blind Judge):** Groq `openai/gpt-oss-120b` (`temperature=0`, `max_calls=1` per escalated question, hard Pre-Gate + Deterministic Verbatim-Span & Python `Decimal` Post-Verifier; total M21 live benchmark spend `~$0.092` hybrid / well under `$0.50` cap).

## 1. End-to-End Benchmark Progression (M12 → M18 → M20 Deterministic → M21–M23 Hybrid)

| Measure | M12 Baseline | M18 Deterministic | **M20 Deterministic (`0` LLM)** | **M21–M23 Hybrid (Evidence-Gated Groq)** |
|---|---:|---:|---:|---:|
| **FinanceBench Dev60 — M6 Frozen Strict** (untouched) | 31/60 | 33/60 | 33/60 | **33/60** (`0` regressions) |
| **FinanceBench Dev60 — `VERIFIED` Releases** | 47/60 | 52/60 | **55/60** (`+3` disclosures) | **58/60 (96.7%)** (only 5 LLM calls) |
| **FinanceBench Dev60 — Grader V2 (Deterministic)** | — | 49/60 (81.7%) | **51/60 (85.0%)** | **53/60 (88.3%)** |
| **FinanceBench Dev60 — Grader V2 (+Blind Groq Judge)** | — | 51/60 (85.0%) | **53/60 (88.3%)** | **55/60 (91.7%)** |
| **FinanceBench Dev60 — Reopenable Physical Citations** | 44/47 | 52/52 (100%) | **55/55 (100%)** | **100%** of cited spans |
| **FinRank 2025 Public Slice (130 Open-QA, DVN & EOG FY24)** | 0/130 (D1) | 3/130 (M13) | 3/130 | **106/130 (81.5%) released** (M29 Cross-Page Derived Formulas + Verifier Self-Repair + Section/Note Map: **`76 VERIFIED`** + `30 PARTIAL`, **35.3×** over M13; M21 `39` → M24 `61` → M25 `90` → M26 `97` → M28 `99` → M29 `106`) |
| **FinRank 2025 — Blind Judge Strict Equivalence (Honest Precision)** | — | — | — | **57/106 (53.8%) of released · 57/130 (43.8%) overall** (`+23.9 pp` over M26 `29/97 = 29.9%`; Qualitative **`47/75 (62.7%)`**, Quantitative **`10/31 (32.3%)`**) |
| **FinRank 2025 — Publisher Gold Pages Cited (`/31`)** | 0/31 | 1/31 | 1/31 | **18/31 (58.1%) all-gold · 27/31 (87.1%) any-gold** (**3.00×** unverified LLM baseline `6/31`; offline top-12 recall `23/31` all-gold / `29/31` any-gold) |
| **FinRank 2025 — Reopenable Cited Verbatim Spans** | — | 100% (3) | 100% (3) | **385/387 (99.48% total; 100% of LLM-cited spans reopen verbatim on physical PDF pages)** |
| **Fresh SEC Dev24 — Answerable `VERIFIED` (`/20`)** | 5/20 | 10/20 | 10/20 | **15/20 (75.0%; `15/18 = 83.3%` of 18 in-corpus questions)** (2 questions ask FY2022 on Netflix/Costco where only FY2017/FY2021 filings exist) |
| **Fresh SEC Dev24 — Negative Safe Refusals (`/4`)** | 4/4 | 4/4 | 4/4 | **3/4 Pre-Gate (`0` LLM) + 1/4 factual refutation** (vs `0/4` on LLM baseline: `4/4` false releases) |
| **Fresh VN Dev24 — Answerable & Negative Refusals (`$0` LLM)** | — | `14/18` · `5/6` | `14/18` · `6/6` | **M29: `16/18` (`88.9%`) `VERIFIED` + `1/18` honest `PARTIAL` (`17/18 = 94.4%` grounded) · `6/6 (100%)` safe refusals (`0` false releases)** (`HCM 24/24`, `VNM 28/30`, `DGC 27/31` cells `0-VND` verified) |
| **VN Companion Corpus (Official SHA-256 HOSE PDFs)** | 5 PDFs (3 issuers) | 5 PDFs (3 issuers) | 5 PDFs (3 issuers) | **13 PDFs across 10 dev-exposed issuers** (`0` sealed) |
| **VN Consolidated Variance Explanations** | 3/8 (1 issuer: `MSN`) | 3/8 (1 issuer: `MSN`) | 3/8 (1 issuer: `MSN`) | **Original 8: 3/8 (`MSN`) · New 8: 7/8 (5 issuers) · Combined 16: 10/16 across 6 issuers** (`FPT, HPG, MSN, PNJ, TCB, VNM`), `16/16` VI/EN parity, `0` violations |
| **RAGAS 4-Metric Parallel Audit (Dev60, 60q — Groq + Local BGE)** | — | — | — | **M29: Faithfulness `0.9438` (`94.4%`) · Context Recall `0.9333` (`93.3%`) · Context Precision `0.9306` (`93.1%`) · Answer Relevancy `0.7800` (`78.0%`)** (`98/308` SQLite cache hits; M27 baseline: `0.882 / 0.753 / 0.759 / 0.763`) |
| **RAGAS Head-to-Head (SEC Dev24 — Same Groq Model)** | — | — | — | **FiSco Faithfulness `0.9643` vs Baseline `0.6167` (`+34.8 pp`) · Answer Relevancy `0.8533` vs `0.6820` (`+17.1 pp`)** |
| **Blind 120/Market Evaluation (`scripts/run_blind_eval.py`)** | Unrun | Schema/manifest ready | Schema/manifest ready | **Deliverable zero-label CLI + SHA-256 commit + exposure-disjointness + G6 Wilson 95% gate** (awaits external reviewer blind pack) |
| **Practitioner Productivity Study (`scripts/run_credit_review_study.py`)** | Unmeasured | Harness ready (`0` runs) | Harness ready (`0` runs) | **Deliverable timed session logger & summarizer (`status: unmeasured`, `0` real human runs)** |

## 2. Milestone-by-Milestone Evidence Links

- **M19 — Parallel Grounded Grader V2:** [`src/evaluation/grounded_grader_v2.py`](../../src/evaluation/grounded_grader_v2.py) · [`docs/scorecards/m19_dual_grader_dev60.md`](m19_dual_grader_dev60.md) (`49/60` deterministic V2, `51/60` with blind Groq judge; M6 SHA-256 unchanged).
- **M20 — Deterministic VN Cross-Scope Guard & SEC Multi-Page Disclosure Readers:** [`src/runtime/vietnam_provider.py`](../../src/runtime/vietnam_provider.py) · [`src/runtime/sec_disclosure_reader.py`](../../src/runtime/sec_disclosure_reader.py) · [`docs/scorecards/m20_dual_grader_dev60.md`](m20_dual_grader_dev60.md) (`55/60` VERIFIED, `51/60` det / `53/60` judge V2, VN Dev24 `0/6` false releases).
- **M21 — Evidence-Gated Open-QA LLM Reader & Live Groq Benchmark:** [`src/runtime/evidence_gated_llm_reader.py`](../../src/runtime/evidence_gated_llm_reader.py) · [`scripts/run_m21_hybrid_benchmark.py`](../../scripts/run_m21_hybrid_benchmark.py) · [`docs/scorecards/m21_hybrid_benchmark.md`](m21_hybrid_benchmark.md) (`58/60` Dev60 VERIFIED / `55/60` V2; `39/130` FinRank 2025; `7/31` gold pages beating baseline `6/31`).
- **M22 — Expanded Multi-Issuer VN Companion Corpus:** [`docs/examples/vn_companion_disclosures.json`](../examples/vn_companion_disclosures.json) · [`scripts/run_m22_vn_expanded_audit.py`](../../scripts/run_m22_vn_expanded_audit.py) · [`docs/scorecards/m22_vn_expanded_audit.md`](m22_vn_expanded_audit.md) (`13` official SHA-256 HOSE PDFs across `10` dev issuers; `10/16` complete consolidated explanations across `6` issuers; `16/16` VI/EN parity; `0` violations).
- **M23 — Blind Evaluation CLI & Practitioner Study Runner:** [`scripts/run_blind_eval.py`](../../scripts/run_blind_eval.py) · [`scripts/run_credit_review_study.py`](../../scripts/run_credit_review_study.py) · [`tests/test_m23_blind_eval_and_study.py`](../../tests/test_m23_blind_eval_and_study.py).
- **M24–M29 — Section/Note 10-K Retrieval, 2-Round TOC Search, Multi-Part Escalation, Cross-Page Derived Formulas, Verifier-Guided Self-Repair, SQLite LLM Cache, VN Scanned VAS Table Upgrades & Parallel RAGAS 4-Metric Audit:** [`src/runtime/llm_disk_cache.py`](../../src/runtime/llm_disk_cache.py) · [`src/evaluation/ragas_eval.py`](../../src/evaluation/ragas_eval.py) · [`src/ingestion/vn_table_extractor.py`](../../src/ingestion/vn_table_extractor.py) · [`scripts/run_m27_ragas_eval.py`](../../scripts/run_m27_ragas_eval.py) · [`scripts/run_official_ragas_compat.py`](../../scripts/run_official_ragas_compat.py) · [`docs/scorecards/m29_hybrid_benchmark.md`](m29_hybrid_benchmark.md) · [`docs/scorecards/m29_ragas_eval.md`](m29_ragas_eval.md).

## 3. Honest Remaining Gaps Requiring External Inputs

1. **External Reviewer Blind Cohort:** `scripts/run_blind_eval.py` enforces zero exposure overlap against `docs/scorecards/m13_exposure_manifest.json` and commits SHA-256 receipts prior to label release, but real blind scores cannot be claimed until an independent reviewer supplies unseen SEC and VN filings & labels.
2. **Human Credit-Analyst Timing Study:** `scripts/run_credit_review_study.py` records timed counterbalanced sessions and strictly reports `status: "unmeasured"` (`practitioner_runs_completed: 0`) until real credit analysts execute the manual-vs-FiSco protocol.
3. **Remaining 5 Dev60 Non-Passed V2 Cases:** `00283` (Pfizer numeric `70.00` vs `77.78` ratio basis), `00702` (Pfizer 2019 non-operating JV gain `PARTIAL`), `00807` (3M quick ratio liquidity qualitative judgment `PARTIAL`), `01858` (3M 65th consecutive dividend year on alternate verified 10-K page), `01981` (AmEx card-member retention on alternate verified 10-K page).
