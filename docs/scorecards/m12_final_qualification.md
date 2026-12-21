# M12 | SEC and Vietnam qualification

The isolated SEC development replay reached **31/60 strict**, up from **25/60** at M6. It retained all 25 prior passes. Six new passes cover American Express, Amcor, MGM Resorts, and 3M. The replay used the original 60 questions, PDF bytes, and grader. The archived grader judgments reproduced for all 60 questions.

| Milestone | SEC strict | FiSco VERIFIED | Result |
|---|---:|---:|---|
| M6 | 25/60 | 41/60 | Baseline |
| M7 | 25/60 | 40/60 | Isolated data and corrected source provenance |
| M8 | 27/60 | 42/60 | Parsed physical note columns and reconciled components |
| M9 | 30/60 | 47/60 | Read segment, geographic, and Non-GAAP disclosures |
| M10–M12 | 31/60 | 47/60 | Recovered SEC cover evidence and qualified the release |

The six passes cover short-term investment composition, the makeup of a restructuring liability, regional EBITDAR share, annual regional revenue changes, sales performance excluding M&A, and registered debt securities. The [paired scorecard](m12_qualification.json) records each case’s issuer, verdict, first failing stage, and linked citations.

## Evidence, retrieval, and latency

- The frozen grader recorded **31 passes, 10 unjudged cases, seven content mismatches, and 12 withheld cases**. Six mismatches carried `VERIFIED` status. One mismatch was a partial quick-ratio answer. The source review addressed numerical rounding and reference-format discrepancies separately from citation completeness. [M7 source review](m7_source_integrity.md) · [M9 reconciliation review](m9_dimensional_notes.md)
- The filing review supported all eight newly released answers. This cohort had **0/8 observed unsupported releases**, with a one-sided exact 95% upper bound of **31.2%**. The development review also corroborated the 39 retained releases. Forty-four release receipts identify printed values, spans, or table cells. Three older credit-facility and shareholder-vote answers link physical pages. Their amounts and outcomes were confirmed by reopening those pages.
- Correct filings were retrieved for **53/53 routed questions**, with **38/63 annotated pages** among the first five. On the 47 questions routed in both runs, M6 and M12 each retrieved **38/56** annotated pages. The strict gains followed changes to table reading, scoped calculations, and cover evidence.
- Status, values, and source identities matched across cold, warm, and reversed-order SEC replay for all 60 questions. In the sequential same-workstation timing run, warm p50/p95 were **30.89/240.79 ms** for the M6 runtime and **33.70/251.05 ms** for M12. This is a **4.3% p95 increase**, within the paired 1.25× budget. The archived M6 run recorded 182.24 ms p95. The local PaddleOCR diagnostic for the American Express cover took **38.6 s**. Serving recovered the region using the native text.

## Product regressions

| Suite | Measured result |
|---|---|
| SEC Pilot | 120/120 with 60/60 VI/EN plan parity |
| VN original Validation30 | 30/30 VI and 30/30 EN with 16/16 transport parity |
| VN Dev24 | 16/16 supported answers, 8/8 correct refusals, and 16/16 unpinned |
| VN regression | 50/50 with 55/55 supported citations and 0/44 incorrect or unsupported releases |
| VN scan OCR | 6/6 positive cases and 6/6 refusal traps |
| VN expanded companion disclosures | 3/8 in both languages, all MSN, with 16/16 transport parity and 6/6 PDF links verified |
| Pytest | 1009 passed, six skipped, one combined-corpus integration test deselected |
| Static and interface checks | Compileall, Ruff, configured mypy, tracked-secret scan, and Excel formula parity passed |

The expanded VN cohort has verified explanations from one issuer. The GAS exchange filing links to the annual report. The candidate issuer AGM downloads returned HTTP 403. DGC’s parent-company explanation and BID’s commercial-bank CIR cannot establish the requested consolidated changes. [M11 source results](m11_vn_companions.md)

The combined-corpus integration test reads all 150 raw FinanceBench records, so qualification deselected it. FinanceBench validation and held-out, PFGC, and the six reserved Vietnam issuers remained sealed throughout implementation. These are development results. [Replay guide](../archive/milestones/ROADMAP_REPLAY.md)
