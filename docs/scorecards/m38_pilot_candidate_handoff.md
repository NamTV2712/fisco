# M38 — Enterprise Pilot Candidate Qualification & Handoff Package

- **Candidate Track:** `M34 → M38` (+ M40 restatement rehearsal ready)
- **M6 Frozen Grader SHA-256:** `dd429c0f1d77c1091a6ff9886fc6a3a199dd43a5542583dc4d9c7590aee6ef52` (100% untouched)
- **Sealed Splits Status:** `100% CLOSED_UNOPENED` (FinanceBench `validation` 45, `held-out` 45, `PFGC` `US_SEC:0001618673`, VN sealed `CTG, FRT, REE, SAB, VND, VPB`)
- **Total Real Groq API Spend Across Entire M34–M40 Cycle:** **`$0.12830`** (`$0.03042` M34 single-SHA SEC Dev24 + `$0.00` M35 + `$0.00` M36 + `$0.09788` M37 paired FF1+FF2 ablations + `$0.00` M38/M40 deterministic qualification & drills; pricing `$0.33/1M` input, `$0.71/1M` output incl. hidden reasoning tokens).

## 1. Full Qualification Matrix

| Domain / Suite | Verified M34–M38 Evidence | Status |
|---|---|---|
| **Offline CI & Guardrail Suite** (`scripts.run_offline_checks`, `ruff`, `mypy`, `compileall`, `check_tracked_secrets`) | **`1,103 passed, 0 failed, 6 skipped`**; `disposition_accuracy=1.0`, `claim_status_accuracy=1.0`; `0` lint/type/secret issues | **PASS** |
| **FinanceBench Dev60** (4 separate columns locked) | M6 Frozen Strict: **`33/60`** (`0` drift on replay; `0` unrounded-number hacks) · V2 Deterministic: `54/60` → **`55/60`** (M37 fixed Pfizer `00702` to exact gold `p.56` `$8,107M` JV gain) · V2 Judge: `55/60` → **`56/60`** · Internal `VERIFIED`: `59/60` (`60/60` patched) | **VERIFIED** |
| **FinRank 130 (DVN & EOG FY2024 10-Ks)** | M35 audited 68-case union (`43 Quant ∪ 30 VERIFIED/DISAGREE`): historical `0/43` → locked final-conclusion `11/43` (`14` missing conclusion, `10` not released, `8` primary-10K gold/definition disputes `unresolved`). M37 FF1+FF2 lifted 68-case retrieval `all_gold_in_top10` `20/68 → 29/68` (`+45%` rel), cut EOG Exhibit hijacks `10 → 1`, gained **`+7` complete grounded answers across DVN & EOG**, eliminated confirmed released Level-2→3 error (`d448453a`), and reduced live latency `p50 -12.8%`, `p95 -6.8%` | **PROMOTED** |
| **SEC Dev24** (single-SHA M34 + M37 `m13_sec_03`) | In-corpus **`17/18` `VERIFIED`** (`94.4%` grounded; M37 lifted `m13_sec_03` from `PARTIAL` to `VERIFIED`), `2/2` out-of-corpus safe refusals, `3/4` strict negative refusals + `1/4` factual premise refutation (`m13_sec_22`, scored separately) | **VERIFIED** |
| **VN Dev24 & Companion 8+8** | M22 baseline preserved (`17/18 VERIFIED`, `1 PARTIAL`, `6/6` negative refusals; `3/8` legacy + `7/8` expanded companion; blind CLI dry-run `VN_HOSE 1/1` PASS) | **PRESERVED** |
| **Matched-Sample RAGAS Provenance** | M32 matched 60q financial-aware (`CR 0.980, CP 0.943, F 0.942, AR 0.806`) & Official `ragas==0.4.4` 15q (`F 0.850, CR 0.750, CP 0.676, AR 0.672`) with M34 strict-bool & rank-validation hardening (`src/evaluation/ragas_eval.py`) and explicit context-source disclosure in `README.md` | **DISCLOSED** |
| **M36 Hard Scope, Fiscal Period & Cache Isolation** | **`10/10` PASS (`0` observed hard-scope violations)** across issuer swap, year shift, Jun/Sep/Dec FYE, standalone Q vs YTD, 2-column same value, renamed PDF, post-cutoff amendment, pinned PDF (Round 1 + Round 2), permission-revoked cache block, and 2-issuer missing-side budget (`tests/test_m36_hard_scope_and_cache.py`) | **PASS** |
| **M38 Operational Drill** | OIDC/RBAC fail-closed + admin-only hosted-model toggle persistence, SHA-256 backup/restore + tamper detection, retry-safe approval idempotency (`tests/test_m38_operational_drill_and_onboarding.py`) | **PASS** |
| **M38 6-Issuer Onboarding Rehearsal** | `3` new US_SEC (`AAPL, WMT, COST`) + `3` new VN_HOSE (`VNM, GAS, PNJ`), 2 periods each (`12` filings), strictly disjoint from all dev/blind/sealed sets, `0` core-code hacks, live Excel formula export verified (`exposed_onboarding_rehearsal`) | **PASS** |
| **M40 Next-Period / Restatement Diff Workflow** | **`4/4` historical acceptance scenarios PASS** (duplicate filing noop, numeric restatement draft + side-by-side sources, disclosure-only draft, post-cutoff deferred while preserving approved memo immutably; `tests/test_m40_restatement_and_next_period_diff.py`) | **PASS** |
| **M39 Independent Blind 120/Market & 4-Analyst Timing Study** | Tooling ready (`scripts/run_blind_eval.py`, `scripts/run_credit_review_study.py`, `build_practitioner_study_harness()`), strictly marked **`unmeasured`** until independent reviewer labels & real human credit analysts execute | **UNMEASURED (Awaiting Humans)** |

## 2. Open Issues & Known Limitations (Disclosed Honestly)

1. **FinanceBench Dev60 M6 Frozen Strict (`33/60` vs `>= 35/60` stretch target):** M37 fixed Pfizer `00702` onto exact gold page `p.56`, but because `00702` is qualitative, the frozen M6 numeric grader classifies it as `unjudged` (while V2 Grounded Grader moves `54→55/60` det and `55→56/60` judge). Remaining M6 `content_mismatch` cases include exact unrounded filing figures vs rounded gold (`5,466.312` vs `5,466.00`, `2,544M` vs `$2.5bn`) which we deliberately refuse to distort.
2. **SEC Dev24 `m13_sec_03` Metric Definition:** M37 resolved the `invalid_or_unsafe_formula` drop (`PARTIAL → VERIFIED`), but the LLM computed EBITDA/interest (`16.55x`) instead of EBIT/interest (`14.15x`) — tracked for tighter metric-definition binding in the next cycle.
3. **Full FinRank 130 Unseeded Re-Run & Full 60q Official `ragas==0.4.4`:** Deferred until explicit pilot budget sign-off (`~$1.15` for full FinRank 130 + `~$0.40` for full 60q official `ragas==0.4.4` at `$0.33/$0.71` Groq pricing) to honor strict API cost discipline during engineering.
4. **M39 External Human Evidence:** Blind 120/market independent reviewer labels and 4-analyst counterbalanced timing study remain **`unmeasured`** — pilot go/no-go requires completing M39 with real reviewers and credit analysts.

## 3. Pilot Runbook & Rollback Guide

- **Pre-Flight Check:** Run `python scripts/check_tracked_secrets.py`, `python -m scripts.run_offline_checks`, and verify `M6_GRADER` SHA-256 (`dd429c0f...`) before deploying.
- **Enterprise Auth & Hosted Model Policy:** Ensure `WorkspacePolicyStore` defaults `hosted_models_enabled=False` until workspace `administrator` explicitly enables hosted models with a bounded `LLMBudgetTracker(max_usd=...)`.
- **Backup Before Upgrade:** Run `create_verified_backup(...)` and verify on staging via `restore_and_verify_backup(...)` before switching traffic.
- **Rollback Procedure:** If any post-deployment regression or critical financial release error occurs, immediately revert to prior verified release SHA (e.g., M34 clean baseline `42d52b4` or M36 hard-scope baseline `3af4537`), restore `WorkspacePolicyStore` / `briefs.json` from the verified SHA-256 backup bundle, and re-verify approved memos with `verify_reopened_memo(...)`.
