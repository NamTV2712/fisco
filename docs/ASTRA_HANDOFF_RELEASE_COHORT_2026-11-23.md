# Release cohort decision, 23 November 2026

Astra selected **AutoZone FY2026 for development** and **Performance Food Group FY2026 for final acceptance**. Each workspace contains its target filing and the same PG and Cisco distractors. The final source is selected. Independent QA review and final scoring are open.

## Evidence behind the decision

The archived source amendment records zero classified financial statement pages for the hash-verified Hawkins PDF and exposure of La-Z-Boy statement values during parser development. Commit `549f28e` used Campbell's disclosures in runtime logic and regression fixtures. These observations supersede the earlier handoff recommendation to restore La-Z-Boy. Retain Campbell's and La-Z-Boy for diagnostics. [Original amendment](ACCEPTANCE_PLAN_AMENDMENT_2026-11-23.md)

The selected issuer has CIK `1618673`. Both SEC submissions identify the period ending 27 June 2026. The 10-K accession is `0001193125-26-346886` and the ARS accession is `0001193125-26-419157`. The official PDF has 4,168,742 bytes and SHA-256 `c8fbfeef5da14f5a9857eeb13be360faedf77a4cba4177c1c48d4edd5b047d57`. All 96 physical pages yielded text. Selection used filing metadata and aggregate text lengths. [10-K filing record](https://www.sec.gov/Archives/edgar/data/1618673/000119312526346886/0001193125-26-346886-index.htm) · [ARS filing record](https://www.sec.gov/Archives/edgar/data/1618673/000119312526419157/0001193125-26-419157-index.htm)

The CIK is absent from the 70-issuer exposure draft and the SEC submissions record lists no former names. The original draft digest is `9a9fb4a7b2fc56d5ed9f02a6b7e349386fed3a70813975128866052e60d5e547`. Source screening alone leaves the independent review open.

## Run status and reviewer handoff

The local receipt at `.local/release-20261220/acceptance/pfgc-final-v1/runtime-inputs.json` binds the three PDFs and the dated Company Facts manifest. This source bundle precedes indexing. To reproduce an indexed workspace, use a fresh destination and the pinned Nomic model cache.

The label-free indexed derivative is already available at
`.local/release-20261220/acceptance/pfgc-final-indexed-v1`. Its runtime receipt
records the same source-manifest hash
(`sha256:b52ab2926d31d6b83d6895b4a1ce277b97db9ce6fdc26097ce3a63149557a920`)
and Company Facts hash as the staged source bundle. A load-only smoke passed
against this index. The bundle receipts declare that no QA questions or labels
are included. Do not run an answer prediction or scorer on PFGC until the
independent review and final freeze are complete.

```powershell
uv run --locked python -m scripts.prepare_release_acceptance --cohort final --bundle .local/release-20261220/acceptance/pfgc-final-indexed-v1 --acquire --index
```

The independent reviewer checks the issuer, aliases and predecessors against prior development and evaluation sets, verifies statement readability and prepares 10 bilingual intents (3 lookups, 2 calculations, 2 narrative disclosures, 3 negatives). The reviewer freezes the questions, gold and rubric by hash, signs the exposure and source review, and gives the prediction operator only the label-free question file and freeze receipt. Keep the gold in reviewer custody until predictions close.

Freeze the index, runtime, scorer, prompt and model before one final run with the selected retrieval policy and Groq `openai/gpt-oss-120b`. Score all 20 language rows and 10 paired intents using the existing gates. The older CPB bundle labelled `final` is retired.

## Exposure preflight supplement — 23 November 2026

The original 70-issuer exposure draft did not include the current local
AutoZone development workspace or the FY2026 PG/Cisco regression inventory.
The offline preflight now includes both inventories while keeping PFGC out of
the exposed memberships. It covers **72 issuer CIKs and 94 document IDs** and
records that final-candidate CIK `1618673` is absent from the generated
crosswalk. Two independent output directories reproduced the draft and report
hashes. The artifacts are
`.local/release-20261220/exposure-review-2026-11-23-v2/draft-exposed.jsonl`
(`d8dbd77e1fa2a3e3a679ca27145c7eb37128c71e604f6371664e3ef8a5eebf83`) and
`report.json` (`8c0e8488f9b76580e7f945bb8b0bb1b2c5e4ae863ee2ec675510a933ed47b0d1`).

This is a reproducible **draft**, not reviewer approval. The reviewer still
needs to verify aliases, successors, filing-date ceilings and exposures outside
the recorded datasets, then freeze and sign the 10 bilingual intents, gold and
rubric. No PFGC question, label, prediction or score was read or produced.
