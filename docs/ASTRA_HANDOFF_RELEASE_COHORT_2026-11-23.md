# Astra handoff — release acceptance cohort decision

Date: 2026-11-23  
Branch: `main`  
HEAD: `549f28e` (`feat: support filing narrative disclosures`)

## Decision needed before final acceptance work

The approved execution blueprint in the user request names **Hawkins FY2026 as development** and **La-Z-Boy FY2026 as sealed final acceptance**. The current implementation instead hardcodes **AutoZone as development** and **The Campbell's Company (CPB) as `final_candidate`** in `configs/release_acceptance_2026_sources.json` and `scripts/prepare_release_acceptance.py`.

CPB cannot currently support an independent acceptance claim: its PDF was visually inspected at several pages, its sales-decline and capital-project facts were used to add runtime support and tests, and a CPB runtime workspace was built. Keep CPB as development/regression material only. Do not generate or score a final prediction run from the CPB bundle.

**Recommended decision:** honor the approved cohort mapping: Hawkins for development and La-Z-Boy for final acceptance. Confirm the source hashes and independently review the complete exposure crosswalk before freezing either cohort. The blueprint lists:

- Hawkins: CIK `46250`; 10-K accession `0000046250-26-000018`; ARS accession `0000046250-26-000029`; pinned PDF SHA-256 `a546b304faf2e4a87d0bb9e8d283dd8fb90d3763a7c9fe33410ed8cd6c2cdb31`.
- La-Z-Boy: CIK `57131`; 10-K accession `0000057131-26-000019`; ARS accession `0000057131-26-000027`; pinned PDF SHA-256 `43426609068a200f35a8a96d3dfffe0625de1b2aba2ebfc9c88ac4721b13df74`.

Both CIKs are absent from the checked 70-issuer exposure draft, but that draft is explicitly **not reviewer-verified**. The release preparation code rejects neither an unreviewed status nor the cohort mismatch; it only pins the current draft digest and current AZO/CPB choices. Astra should decide whether to update the source manifest/preparation script to the approved Hawkins/La-Z-Boy mapping and define who signs off the exposure crosswalk before predictions.

## Verified work in this run

- Added period-scoped narrative support for revenue decline drivers and capital-project disclosures, alongside existing growth-driver support.
- Answers are extracted as source-verbatim sentences and remain bound to filing evidence and physical PDF pages. Added a sentence-boundary exception for `U.S.` after the CPB disclosure revealed a false split.
- Tests: `uv run --offline --locked python -m pytest -q` — **700 passed, 3 skipped**.
- `uv run --offline --locked ruff check configs scripts src tests` — passed.
- `uv run --offline --locked mypy` — passed on the configured five source files.
- Commits on `main` from the active work: `48e9c59` and `549f28e`. The larger prior chain is `c102163`, `ae93a33`, and `8ab36f7`.
- No final acceptance prediction was started. The CPB runtime bundle is label-free, but its receipt records exposure review as draft and not reviewer-verified.
- No local Qwen inference was run.

## Current evidence and repository state

- Current candidate manifest: `configs/release_acceptance_2026_sources.json` declares AutoZone development and CPB final candidate.
- The current preparation code: `scripts/prepare_release_acceptance.py` hardcodes those roles.
- Prepared CPB bundle: `.local/release-20261220/acceptance/campbells-final-v1`; target `CPB_FY2026_10K`; corpus SHA-256 `54ebd6e4b4d877b9e051f6c18f679c19e1f38ec114374918bf158a0e10b14eb6`; index manifest SHA-256 `46cb799cd9331a90e34b413520177636251f223ac7f6f07805143109a1bb9002`; QA questions and labels are absent.
- Exposure snapshot: `configs/release_acceptance_2026_exposure.json`; 70 issuers / 91 documents; source digest `9a9fb4a7b2fc56d5ed9f02a6b7e349386fed3a70813975128866052e60d5e547`; status is `draft, not reviewer-verified`.
- `rg -ni 'pageindex|dense_tree' configs scripts src tests demo.ps1 pyproject.toml requirements.txt uv.lock README.md` returned no matches in the current working files.
- The working tree still has unrelated tracked modifications and untracked files from earlier work. Preserve them; do not reset or bulk-revert. It includes files named `configs/local_model.py`, `src/generation/local_model_process.py`, and `src/generation/local_translator.py`; those have not been run or committed in this work, and the product instruction remains **no local Qwen**. Review their active imports before any release commit.

## Smallest next action after Astra's decision

1. Reconcile the source manifest and cohort builder with the approved development/final issuers; verify the two official PDFs against the pinned SHA-256 values.
2. Obtain a reviewer-verified exposure crosswalk and freeze the source, accession, cutoff, questions, labels and rubric before final prediction.
3. Keep QA inputs outside the runtime workspace and prediction process. Run sealed final acceptance once, then report every case and gate without changing the cohort after seeing results.

Until those decisions and checks are complete, describe the Windows demo and development results separately from independent acceptance; the final acceptance gate remains open.
