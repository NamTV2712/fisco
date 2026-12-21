# Acceptance plan amendment — replace unreadable SEC development PDF

**Subsequent decision.** Campbell’s disclosures entered runtime logic and regression fixtures in commit `549f28e`. The final-source candidate changed to Performance Food Group (CIK `1618673`). AutoZone remained the development source. See the [evaluation protocol](EVALUATION_AND_ACCEPTANCE.md) for the review requirements.

The [Performance Food Group 10-K](https://www.sec.gov/Archives/edgar/data/1618673/000119312526346886/0001193125-26-346886-index.htm) and [annual report](https://www.sec.gov/Archives/edgar/data/1618673/000119312526419157/0001193125-26-419157-index.htm) cover the year ended June 27, 2026. All 96 PDF pages yielded text. The 4,168,742-byte PDF had SHA-256 `c8fbfeef5da14f5a9857eeb13be360faedf77a4cba4177c1c48d4edd5b047d57`.

## Original November 23 decision

**Decision date:** 2026-11-23  
**Scope:** Replace Hawkins as the December development source; do not add OCR.

## Decision and evidence

Hawkins FY2026 ARS was downloaded with the configured contact-bearing SEC
`User-Agent` and matched the pinned hash. The product extractor returned text
on 78 of 80 physical pages, but classified zero financial-statement pages. The
current page cache and verifier do not preserve OCR engine, confidence, and
cell-level provenance. The review therefore recommended a text-readable source for
the December deadline and deferred OCR until that provenance path and Windows
installation are independently validated.

The original La-Z-Boy source was read during parser work and its example values
were published in the handoff. It is removed from the planned final cohort.

## Replacement source candidates

| Role | Issuer / CIK | 10-K accession and period | Linked SEC PDF accession | PDF SHA-256 | Text-presence check |
|---|---|---|---|---|---|
| Development | AutoZone, Inc. / 866787 | `0001104659-26-118791`, FY ended 2026-08-29 | `0001104659-26-119183` | `69f75f72856408327bd27e8e75123539c003c8b3377e3e196cdb19400a3671ef` | 212 pages; 209 nonempty; median 3,574 chars among nonempty pages; all-page p10 1,119 |
| Final candidate | The Campbell's Company / 16732 | `0000016732-26-000026`, FY ended 2026-08-02 | `0001308179-26-000426` | `fe6d0160de2d444fb994d3bc1f7ed52597b95b1f492e1d7139773edc4023bd53` | 108 pages; 107 nonempty; median 3,793 chars among nonempty pages; all-page p10 1,323 |

The SEC PDFs were fetched once each on 2026-11-23. Both hashes match the
downloaded bytes. The `pypdf` checks measured only physical page count and
extracted-text lengths; they did not score retrieval or answer quality. Official
sources: [AutoZone Form 10-K](https://www.sec.gov/Archives/edgar/data/866787/000110465926118791/azo-20260829x10k.htm),
[AutoZone linked annual report PDF](https://www.sec.gov/Archives/edgar/data/866787/000110465926119183/azo-20260829xars.pdf),
[Campbell's Form 10-K](https://www.sec.gov/Archives/edgar/data/16732/000001673226000026/cpb-20260802.htm),
[Campbell's linked annual report PDF](https://www.sec.gov/Archives/edgar/data/16732/000130817926000426/cpb015825-ars.pdf).

Both candidates were absent from the 70-CIK/91-document exposure draft
(`sha256:9a9fb4a7b2fc56d5ed9f02a6b7e349386fed3a70813975128866052e60d5e547`).
That crosswalk is a draft, not a reviewer-verified inventory. Candidate
independence is therefore provisional until aliases, successors, and all
historical sources are reviewed. The planning agent saw public filing metadata
and extraction counts. No Campbell's question, gold label, rendered statement
cell, or prediction was opened or created.

## Updated cohort protocol

- Use AutoZone as the development target and Campbell's as the final-source
  candidate. Each label-free workspace contains its target plus the same frozen
  PG/Cisco FY2026 distractor PDFs and dated Company Facts snapshots.
- Keep QA questions, gold, rubric, reviewer identities, and acceptance judgments
  outside both runtime workspaces. The runtime builder creates none of them.
- Development has 10 intents: 3 numeric lookups, 2 calculations, 2 narrative
  disclosures, and 3 negatives. Author each in EN and VI: 20 rows.
- Final has a separate 10-intent set with the same category allocation and
  bilingual structure: 20 rows. Require reviewer sign-off before making its
  questions available to prediction and keep its gold inaccessible to the
  prediction process.
- Preserve physical PDF page IDs, table row/column/unit/sign evidence, and exact
  operand-level citations. Apply the strict 14 answerable-language / 6 negative
  language rows and 10/10 bilingual-intent gates.
- Score the final once after freezing source hashes, runtime fingerprint,
  retrieval policy, model, prompt, and scorer. If independent reviewer sign-off
  or an eligible source is unavailable, report acceptance as open.

## Runtime preparation

`configs/release_acceptance_2026_sources.json` pins SEC URLs, accession IDs,
hashes, the candidate order, and the provisional roles.
`configs/release_acceptance_2026_exposure.json` contains the exact CIK snapshot
and identifies the underlying inventory as a draft.
`scripts/prepare_release_acceptance.py` builds one cohort at a time, verifies
source hashes, attaches report-PDF provenance, shares PG/Cisco distractors,
acquires Company Facts only with the configured contact, and refuses QA files.
It does not generate questions, labels, judgments, or predictions.

The source-level check does not imply that the statement parser correctly
understands every row or page. For the development cohort, visually review the
statements and narrative pages against extracted text before question authoring.
For the final candidate, an independent reviewer performs that check and writes
the gold package without returning answer content to the prediction process.
