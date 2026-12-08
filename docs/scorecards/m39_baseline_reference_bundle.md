# M39 Commit 1 — Locked Starting Point & Frozen Reference Bundle (`$0.00`)

- **Git `HEAD`:** `da043920e1ebf75e885105844d7576c6002ac46a`
- **Git `origin/main`:** `da043920e1ebf75e885105844d7576c6002ac46a`
- **Historical Reference Baseline:** `da043920e1ebf75e885105844d7576c6002ac46a`
- **Working Tree Clean at Capture:** `False`
- **M6 Frozen Grader SHA-256:** `dd429c0f1d77c1091a6ff9886fc6a3a199dd43a5542583dc4d9c7590aee6ef52` (untouched)
- **Sealed Splits Status:** `100%_CLOSED_UNOPENED`
- **Outbound Network Guard:** `configs.offline_guard.offline_socket_guard()` active · **`hosted_calls = 0`** · **Spend = `$0.00`**

## 1. Evidence Classification Policy

- `archived_prediction`: Previously recorded predictions/receipts re-scored or catalogued without re-running generation.
- `offline_replay`: Deterministically re-executed offline at `$0.00` using local corpus, embeddings, retrieval, verifier, and frozen scorers.
- `offline_product_run`: Full product-path execution (`SpecialistResearchGraph` / Ledger / citations / Excel) using local deterministic routes or fake/mocked LLM (`hosted_calls == 0`).
- `unmeasured`: Requires future live inference or external human reviewers (`requires_live_inference` / M39 human study).

## 2. Frozen Reference Bundle Summary (`.local/milestones/m39-offline-hardening/frozen_reference_bundle.json`)

| Cohort | Count | Evidence Class | Notes / Missing Receipt Disclosure |
|---|---:|---|---|
| `da04392` 6-case live smoke receipts | `6` | `archived_prediction` | Extracted verbatim from local stdout receipt (`task-3725.log`); missing full untruncated answers & structured Ledger JSON (explicitly flagged, never fabricated) |
| M37 FinRank paired cases (7 DVN + 7 EOG) | `14` | `archived_prediction` | Source: `docs/scorecards/m37_ablations.json` (320-char previews; full untruncated M37 text & Ledger JSON not persisted in M37) |
| Nhóm A critical error cases (`b06c4f9b`, `6a06d4cf`, `d8ed3c3c`, `6375acfe`, `d448453a`) | `5` | `archived_prediction` | Wrong line-item, regional vs consolidated scope, net vs gross interest, OpEx-as-COGS proxy, Level 2→3 shift |
| M35 Disputed gold / definition cases | `8` | `archived_prediction` | **Kept in denominator** with explicit `disputed_gold_label=true` tag pending independent 2nd reviewer |
| FinRank M30 passing controls (`EQUIVALENT`) | `38` | `archived_prediction` | Regression sentinel set (11 Quant `conclusion_match=True` + Qual equivalents) |
| FinanceBench Dev60 M6 passing controls | `33` | `archived_prediction` | Frozen M6 strict passing IDs from M32 locked predictions (`33/60` measured) |
| SEC Dev24 M34 verified controls | `17` | `archived_prediction` | Single-SHA M34 measured verified IDs (`16/18` in-corpus verified + `1` factual premise refutation `m13_sec_22`) |

## 3. Baseline Accuracy Clarity (`0/43` vs `11/43` on FinRank M30)

- On the **exact same M30 archived predictions** (`.local/milestones/m30-hybrid/finrank_130_checkpoint.json`), historical `score_numeric_answer` produced `0/43` while the locked final-conclusion scorer (`score_final_conclusion_numeric`) produced `11/43`.
- These are **two scorers on identical predictions**, **NOT** a `0 → 11` technical improvement. Every future gain claim (`X → Y`) must use the same question set, same rubric, and same scorer.

## 4. Pinned Input SHA-256 Manifest

| Input | Path | SHA-256 (prefix) |
|---|---|---|
| `finrank_pages` | `data/independent-final/finrank-2025/pages.jsonl` | `3e3117bf43a07c55...` |
| `finrank_inventory` | `data/independent-final/finrank-2025/filing-inventory.json` | `b365f86f1cb1d796...` |
| `finrank_questions` | `data/independent-final/public-sources/FinRank.jsonl` | `e9295f680bd60853...` |
| `finrank_m30_predictions` | `.local/milestones/m30-hybrid/finrank_130_checkpoint.json` | `a069fc89dc06d87d...` |
| `finrank_m30_blind_judge` | `.local/milestones/m30-hybrid/finrank_m30_blind_judge.json` | `7f3ff1cd0947fcbb...` |
| `dev60_questions` | `.local/milestones/financebench-dev-pack/questions.jsonl` | `904170c54bb51497...` |
| `dev60_pages` | `.local/milestones/financebench-dev-pack/pages.jsonl` | `b39cfc0db0823829...` |
| `dev60_manifest` | `.local/milestones/financebench-dev-pack/manifest.json` | `922d0dd1427e154f...` |
| `dev60_m32_predictions` | `.local/milestones/m32-ragas/dev60-m32-hybrid-warm.json` | `e582fc1ad2e12f44...` |
| `sec_dev24_questions` | `docs/scorecards/m13_dev24_sec.json` | `9d16eef160c1142f...` |
| `sec_dev24_m34_predictions` | `.local/milestones/m34-baseline/sec_dev24_single_sha_predictions.json` | `43a2bc54b86c1aab...` |
| `m35_forensics_json` | `docs/scorecards/m35_finrank_forensics.json` | `60dcda66b62d3085...` |
| `m37_ablations_json` | `docs/scorecards/m37_ablations.json` | `f9f34cc9bc349b9d...` |
| `scorer_financial_conclusion` | `src/evaluation/financial_conclusion_scorer.py` | `a2c205bb08e9365d...` |
| `scorer_answer_metrics` | `src/evaluation/answer_metrics.py` | `c90c2fbef9ea738a...` |
| `scorer_replay_comparison` | `src/evaluation/replay_comparison.py` | `05d36d43f62ab8c2...` |
| `retrieval_reader` | `src/runtime/evidence_gated_llm_reader.py` | `dcc6352cefc368f6...` |
| `capability_registry` | `src/decision/capability_registry.py` | `a323dd0f98f4f4df...` |
| `filing_scope` | `src/research/filing_scope.py` | `9adbd0f6bec2b385...` |

## 5. Reproduction Command (`$0.00`)

```powershell
python -m scripts.build_m39_commit1_baseline
```
