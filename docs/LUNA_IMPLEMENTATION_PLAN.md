# FilingScope — Implementation Status

**Delivery target:** single-user English/Vietnamese Windows demo by December 20,
2026. Preserve the original D8 runtime and current dirty worktree. Do not
rewrite the application or change acceptance criteria without an explicit
decision.

| Task | Status on 2026-11-23 | Completion evidence / remaining gate |
|---|---|---|
| T0 — Preserve baseline | **Complete** | Original `HEAD`, staged/unstaged diff, and 21 untracked files saved under `.local/pre-luna-2026-11-22/`. |
| T1 — Remove PageIndex and fix regressions | **Complete** | PageIndex removed from active code, configs, UI, CLI and dedicated tests. `statement` stays default; `dense` control restored. Walmart January parser regression fixed. Full suite before T3 additions: 666 passed, 3 skipped. |
| T2 — Comparable FinanceBench baseline | **Complete** | Added label-free 60/45/45 runtime splits, strict workspace validation, fingerprinted append-only predictions, `score-public`, integrity tests and reports. Frozen baseline and current Groq 120B development receipts exist; numeric exact remains 0/39 on the latest 60-case candidate. |
| T3 — Independent SEC inputs | **In progress** | Astra selected source replacement over OCR. AutoZone FY2026 is development; Performance Food Group FY2026 is provisional final candidate. SEC hashes and text-presence checks are pinned in config; label-free workspace builder and source tests are added. Company Facts acquisition succeeded; indexed workspace and independent reviewer sign-off remain open. See [decision record](ASTRA_DECISION_HANDOFF_2026-11-22.md) and [amendment](ASTRA_HANDOFF_RELEASE_COHORT_2026-11-23.md). |
| T4 — Route-to-evidence losses | **Partial** | Added aliases, conditional PDF-statement routing, table/operand fixes, OCR-split title handling, period-scoped narrative-driver retrieval, and exact sentence verification. AutoZone's four development narrative EN/VI rows are 4/4 verified. FinanceBench development numeric exact remains 0/39. Keep the broad-quality limitation visible; validate on unseen issuers. |
| T5 — Retrieval ablation | **Deferred / optional** | Dense remains best historical P1 arm. Do not spend time on FTS5 or reranking until answer/evidence failures and development value are measured. |
| T6 — Windows app lifecycle | **Partial** | Groq translation is separated from Qwen modules; localized safe abstentions survive API serialization. Benchmark Groq timeout now fits the FAST route budget. Remaining: terminal NDJSON event on all failures, versioned atomic bundle publication, operator runbook, and lifecycle/rollback checks. |
| T7 — Freeze and score | **Open** | Requires T3–T6 and reviewer-signed labels. Run validation first, then held-out and sealed final once. Publish all denominators and per-case receipts. |
| T8 — Clean Windows rehearsal | **Open** | Run `demo.ps1` on a clean Windows x64 environment; test cold start, warm restart, bundle update interruption/restore, four bilingual flows, and 30 mixed requests. |

## Order of work

1. Finish label-free AutoZone development and Performance Food Group candidate workspaces;
   both include the same PG/Cisco distractors and immutable PDF/Company Facts
   hashes. Keep the final candidate's questions and labels outside runtime.
2. Verify the source-exposure crosswalk, review development statement/table
   extraction, and obtain independent reviewer sign-off for final materials.
3. Finish high-value answer/evidence corrections on development only. Keep
   FinanceBench broad replay and PG/Cisco regression separate.
4. Complete API and Windows lifecycle checks. Keep optional retrieval work
   last; drop it if it competes with release blockers.
5. Lock the prompt, scorer, model, corpus, and candidate before the single
   final unblinding. Rehearse on a clean Windows environment.

## Validation commands

```powershell
uv sync --locked --python 3.12
uv run --offline --locked ruff check configs scripts src tests
uv run --offline --locked mypy
uv run --offline --locked python -m pytest -q
uv run --offline --locked python -m scripts.run_offline_checks
rg -ni 'pageindex|dense_tree' configs scripts src tests demo.ps1 pyproject.toml requirements.txt uv.lock
uv run --offline --locked python -m pytest -q tests/test_release_acceptance.py
```

Prepare the label-free SEC cohort workspaces only after the configured contact
is present and the pinned source hashes are available:

```powershell
uv run --locked python -m scripts.prepare_release_acceptance --cohort development --bundle .local\release-20261220\acceptance\auto-zone-development --acquire --index
uv run --locked python -m scripts.prepare_release_acceptance --cohort final --bundle .local\release-20261220\acceptance\campbells-final-candidate --acquire --index
```

The latest local validation is 681 passed, 3 skipped; Ruff, configured mypy,
and serial offline checks passed. The skips are missing local companion/raw
AAPL/MSFT fixtures. The AutoZone narrative Groq receipt and hash are recorded
in `IMPLEMENTATION_PROGRESS.md`.
