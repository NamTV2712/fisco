# M8 | Financial note tables and complete-set calculations

| SEC Dev60 warm replay | Strict | VERIFIED | p50 | p95 |
|---|---:|---:|---:|---:|
| Financial note reader using flat chunks | 25/60 | 40/60 | 21.31 ms | 171.71 ms |
| Same reader using the original PDF layout | 27/60 | 42/60 | 20.21 ms | 177.12 ms |

Both runs used the isolated 60 questions, the same query-vector cache, frozen documents, and M6 grader. The changed input is the financial note reader's page text. The layout arm met the M8 gate and serves by default. Both gains use source rows that reconcile to the reported total.

| New strict pass | Printed operands | Source |
|---|---|---|
| 00407 | Corporate bonds 416,420 / short-term investments 507,726, in thousands of USD | MGM Resorts Q2 FY2023 Form 10-Q, physical PDF page 11 |
| 01936 | Employee costs 81 / restructuring liability 93, in millions of USD | Amcor Q2 FY2023 Form 10-Q, physical PDF page 15 |

The compact answer links every member of each comparison. The calculation trace retains signed printed operands, and the cited records include physical row and column, column label, PDF digest, and a stable cell ID. Missing subtotals, component discrepancies, and ambiguous rankings with tied values are withheld.

```powershell
python -m scripts.financebench_dev_pack replay --mode warm --note-input chunks --out .local/milestones/m8-chunks
python -m scripts.financebench_dev_pack replay --mode warm --note-input layout --out .local/milestones/m8-layout
```
