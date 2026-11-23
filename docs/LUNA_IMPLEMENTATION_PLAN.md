# FilingScope — implementation status and next steps

**Updated:** 2026-11-23. **Target:** a single-user English/Vietnamese Windows demo by 2026-12-20. The release cohort is AutoZone FY2026 for development and Performance Food Group FY2026 for final acceptance. See the [cohort decision and reviewer handoff](ASTRA_HANDOFF_RELEASE_COHORT_2026-11-23.md).

## Current status

| Task | Status | Evidence and remaining gate |
|---|---|---|
| T0 — Preserve baseline | **Complete** | The initial dirty baseline and untracked files were snapshotted under `.local/pre-luna-2026-11-22/`. Keep the unrelated local-model experiment files outside product commits. |
| T1 — Remove PageIndex and fix regressions | **Complete** | PageIndex is removed from the active path; `statement` is the default and `dense` is a real control. The Walmart January header regression is fixed. Latest full suite: 724 passed, 6 skipped. |
| T2 — Comparable FinanceBench baseline | **Complete** | Label-free 60/45/45 workspaces, fingerprinted prediction receipts, scoring, and reports exist. The latest 60-question development replay remains 0/39 legacy numeric exact; report it plainly. |
| T3 — Independent SEC inputs | **Runtime inputs and indexes ready; independent review open** | Label-free indexes exist at `.local/release-20261220/acceptance/auto-zone-development-v6` and `.local/release-20261220/acceptance/pfgc-final-indexed-v1`. The PFGC index uses the staged source manifest and passed a load-only smoke. PFGC source hashes and the 72-CIK/94-document exposure draft are recorded. The reviewer still must verify historical exposure and freeze final questions, gold, and rubric. |
| T4 — Route-to-evidence losses | **Partial** | Cisco FY2026 percentage retrieval is fixed. AutoZone r5 achieved 10/10 typed numeric, 4/4 calculations, and complete citations; four narrative claims await blinded review. Legacy numeric exact remains 6/10. FinanceBench numeric quality remains open. The AutoZone labels are provisional development labels. |
| T5 — Retrieval ablation | **Open; Astra decision requested** | The user wants Hybrid + Reranker prioritized for accuracy. Historical P1 RRF lagged Dense, but the proposed FTS5 challenger has not been measured on D8 answer quality. Review required scope, serving default and promotion gate in [the Astra decision request](ASTRA_REVIEW_REQUEST_HYBRID_AND_FINAL_FREEZE_2026-11-23.md). |
| T6 — Windows application lifecycle | **Partial** | Atomic active-pointer promotion, immutable PG/Cisco generations, rollback, startup resolution and PFGC rejection are implemented and locally tested. The clean-host and browser rehearsal remain. |
| T7 — Freeze and score | **Open; reviewer-dependent** | Do not run PFGC prediction or scoring until an independent reviewer signs the exposure review and freezes 10 bilingual intents, gold, and rubric. Then allow one final Groq 120B prediction run. |
| T8 — Clean Windows rehearsal | **Partial** | The sequential 30-request local API slice passed on PG/Cisco regression data. A detached clean worktree installed a fresh venv, started/restarted the launcher, rolled back and re-promoted a bundle, and returned the two-document workspace. A fresh Windows host, browser-driven bilingual flows and completed live smoke remain open. |

## Serving boundary and diagnostic finding

The checked-in demo does **not** implement a production FastAPI service. `scripts/run_local_research.py` uses the standard-library `ThreadingHTTPServer`, binds to `127.0.0.1`, calls the synchronous `answer_question` path, and permits one active research request; an overlapping request receives HTTP 409. This matches the single-user local-demo target. Public hosting and multi-user production are outside the December scope.

The exploratory PG/Cisco Groq receipt at `.local/release-20261220/regression/pg-cisco-groq120b-http-2026-11-23-r1.json` completed all 8 requests with terminal `result` events. Its 3/8 expected-status match is an answer-pipeline outcome, not a provider transport failure or a production-load result. The Cisco calculation defect is fixed in commit `f1e447d`; deterministic `auto` and `research` runs now verify 5.57% with both operands tied to the same statement and accession. See the [diagnostic receipt](.local/release-20261220/regression/local-serving-diagnostic-2026-11-23-f1e447d.json) and [calculation receipt](.local/release-20261220/regression/cisco-fy2026-percentage-deterministic-2026-11-23-f1e447d.json).

If a separate production FastAPI deployment is intended, that application and its configuration are not present in this repository; evaluate it as a separate deployment target. Do not attribute the local demo's answer statuses to FastAPI.

## Next work order

1. Continue T4 fixes on AutoZone development and the exposed PG/Cisco regression cohort. Keep every run fingerprinted; do not use PFGC gold or labels.
2. Obtain Astra's T5 decision, then run the selected paired Hybrid/Reranker development comparison without changing the sealed PFGC cohort. Rehearse the implemented T6 lifecycle through the browser on clean Windows; keep concurrency at one and document the 409 busy response.
3. Obtain the independent reviewer’s exposure sign-off and frozen PFGC materials. Prediction processes receive only the label-free questions and freeze receipt.
4. Freeze runtime, retrieval policy, prompt, scorer, and Groq model; run and score the PFGC final cohort once.
5. Complete the clean-host Windows rehearsal and publish the demo, runbook, per-case report, and open limitations.

The AutoZone growth-calculation scorer defect is fixed and regression-tested.
The current r5 score is recorded in `IMPLEMENTATION_PROGRESS.md`. PFGC has an
indexed, label-free benchmark bundle; do not rebuild it unless its source
manifest changes. The independent reviewer gate remains open. Astra selected
and this branch implemented the atomic demo lifecycle: `.local/filingscope/active.json`
points to an immutable, content-fingerprinted PG/Cisco generation, resolves
once per server startup, and retains one verified generation for rollback. See
the [Astra lifecycle decision](ASTRA_HANDOFF_BUNDLE_LIFECYCLE_2026-11-23.md)
and [operator runbook](OPERATOR_RUNBOOK.md).

## Reproduction and validation

```powershell
uv sync --locked --python 3.12
uv run --offline --locked ruff check configs scripts src tests
uv run --offline --locked mypy
uv run --offline --locked python -m pytest -q
uv run --offline --locked python -m scripts.run_offline_checks
rg -ni 'pageindex|dense_tree' configs scripts src tests demo.ps1 pyproject.toml requirements.txt uv.lock
```

For a fresh label-free workspace rebuild, use a new versioned output directory; the existing receipts are immutable:

```powershell
uv run --locked python -m scripts.prepare_release_acceptance --cohort development --bundle .local\release-20261220\acceptance\auto-zone-development-v7 --acquire --index
uv run --locked python -m scripts.prepare_release_acceptance --cohort final --bundle .local\release-20261220\acceptance\pfgc-final-indexed-v2 --acquire --index
```

Never run the final PFGC prediction command until the signed reviewer freeze is available. Do not install or invoke local Qwen.
