# M9 | Segment and adjusted-measure notes

| SEC Dev60 warm replay | Strict | VERIFIED | p50 | p95 |
|---|---:|---:|---:|---:|
| M8 layout reader | 27/60 | 42/60 | 20.21 ms | 177.12 ms |
| M9 dimensional notes | 30/60 | 47/60 | 31.62 ms | 211.09 ms |

The M9 arm retained the 27 earlier strict passes and added three. The same frozen dev package, grader, and default offline index were used.

| Dev case | Result and evidence | Frozen judgment |
|---|---|---|
| 00382 | Las Vegas Strip Resorts contributed 89.9% of consolidated adjusted EBITDAR. The FY2022 columns and signed reconciliation rows appear on MGM’s physical page 13. | Correct |
| 00724 | Developed Rest of World had the steepest revenue decline using the three-month columns on Pfizer page 38. The reference inserts an extra article in the region name. | Unjudged |
| 01865 | 3M’s Consumer segment organic sales declined 0.9%. The same page 25 schedule supports a 3.5% decline excluding acquisitions and divestitures while retaining currency effects. | Correct |
| 01912 | MGM China declined 44.4% year over year. The FY table on page 13 and the annual regional highlights on pages 3–4 corroborate the ranking. | Correct |
| 01928 | Amcor reported USD 2,018 million of FY2023 adjusted EBITDA on page 12. The two-step bridge uses attributable net income, the pre-adjustment subtotal, and the signed adjustments. The frozen parser handles `$2,018mn` as an unscaled amount. | Content mismatch |

The parser preserves empty reconciliation cells, distinguishes amounts and percentage columns, and binds repeated fiscal years to their duration and measure. The output links the issuer definition and numeric operands. A conflicting bridge, missing comparison member, or ambiguous column blocks release.

Run with `python -m scripts.run_milestone_replay --milestone M9 --market sec --out .local/milestones/m9-replay`.
