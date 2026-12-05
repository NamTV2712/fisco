# M7 | Source integrity and M6 evidence erratum

The 60 archived M6 judgments reproduced exactly under the frozen grader. The development package contains 60 cases and 33 PDFs from 11 issuers. Its operator-side provisioner selects question IDs and documents from the pinned snapshot before decoding the selected records. The replay consumes the isolated package.

| Warm development replay | M6 archive | M7 |
|---|---:|---:|
| Frozen grader | 25/60 | 25/60 |
| FiSco VERIFIED | 41/60 | 40/60 |
| Correct filing among retrieved queries | 47/47 | 47/47 |
| Annotated pages in first five | 38/56 | 39/56 |
| p50 / p95 | 16.81 / 182.24 ms | 27.18 / 205.50 ms |

The one withheld release is the old PepsiCo geography answer. FiSco requires an eligible filing and a printed excerpt tied to its actual page. The 3M cover citation now includes all three reported debt instruments. The unchanged grader still records the original reference-format discrepancy.

BIDV?s issuer URL returned a 91-page FY2024 annual report, 14,949,547 bytes. The new download and cached report matched at `6b7b841b9db815df68cc79f029702084d96d38f51b52f8dca3351830caf7a86f`. Page 33 identifies BIDV?s FY2024 operating results and supports the scope review. The correction supersedes the M4 manifest digest. Future mismatches are rejected before indexing.

## Corrected M6 issuer breakdown

| Issuer | Cases | M6 strict | M7 strict | M6 VERIFIED | M7 VERIFIED |
|---|---:|---:|---:|---:|---:|
| 3M | 8 | 3 | 3 | 5 | 5 |
| Amcor | 9 | 2 | 2 | 5 | 5 |
| American Express | 7 | 5 | 5 | 5 | 5 |
| American Water Works | 3 | 3 | 3 | 3 | 3 |
| Costco | 1 | 1 | 1 | 1 | 1 |
| MGM Resorts | 7 | 1 | 1 | 3 | 3 |
| Microsoft | 2 | 1 | 1 | 2 | 2 |
| Netflix | 2 | 1 | 1 | 2 | 2 |
| Nike | 4 | 2 | 2 | 4 | 4 |
| PepsiCo | 11 | 6 | 6 | 10 | 9 |
| Pfizer | 6 | 0 | 0 | 1 | 1 |

## M6 release review

Reviewed the question, rendered answer, claim-linked evidence, and frozen filing pages. The review treats clipped citations and uncovered parts of a question as incomplete. It is a development review by the implementer. M6 grader judgments remain separately reproducible.

| Dev case | Linked source pages, 1-based | Frozen judgment | Evidence review |
|---|---|---|---|
| 00070 | AMERICANWATERWORKS_2022_10K p81, AMERICANWATERWORKS_2022_10K p82 | grounded_correct | supported |
| 00302 | PFIZER_2021_10K p59 | unjudged | supported |
| 00552 | MICROSOFT_2023_10K p60 | content_mismatch | supported. Both years link current and long-term debt. The source amounts imply a decline of $2,544 million versus a rounded $2.5 billion reference. |
| 00684 | AMCOR_2023_10K p50 | grounded_correct | supported |
| 00705 | PEPSICO_2023_8K_dated-2023-05-30 p2 | grounded_correct | supported |
| 00720 | AMERICANEXPRESS_2022_10K p96 | grounded_correct | supported |
| 00723 | AMERICANEXPRESS_2022_10K p96 | grounded_correct | supported |
| 00735 | PEPSICO_2022_10K p26 | unjudged | incomplete. The excerpt ends before the materiality qualifier and the question covers two years. |
| 00799 | AMCOR_2023_10K p52 | grounded_correct | supported |
| 00807 | 3M_2023Q2_10Q p5 | unjudged | incomplete. The 0.96 ratio is supported. The answer leaves the requested liquidity assessment open. |
| 00882 | PEPSICO_2023_8K_dated-2023-05-30 p2 | grounded_correct | supported |
| 00941 | 3M_2023Q2_10Q p1 | content_mismatch | incomplete. The old excerpt stops before MMM31. Coupons are positive in the filing. |
| 01009 | PEPSICO_2022_10K p4, PEPSICO_2022_10K p5 | unjudged | incomplete. The first linked excerpt is forward-looking boilerplate and does not establish the geography list. |
| 01028 | AMERICANEXPRESS_2022_10K p155 | grounded_correct | supported |
| 01148 | AMCOR_2023_10K p5 | unjudged | supported |
| 01163 | NIKE_2023_10K p62 | unjudged | supported. The line printed as Cash provided (used) by operations supplies 5,841. The other two entries are 564 and (7,447). |
| 01226 | 3M_2022_10K p27 | grounded_correct | supported |
| 01254 | MGMRESORTS_2022_10K p32 | unjudged | supported |
| 01351 | AMERICANEXPRESS_2022_10K p44 | grounded_correct | supported |
| 01474 | PEPSICO_2023Q1_EARNINGS p1 | unjudged | supported |
| 01476 | PEPSICO_2023Q1_EARNINGS p1 | unjudged | supported |
| 01482 | PEPSICO_2023_8K_dated-2023-05-05 p4 | grounded_correct | supported |
| 01935 | AMCOR_2022_8K_dated-2022-07-01 p2 | unjudged | incomplete. The full quote exists on the physical page, but the cited child chunk does not contain it. |
| 01964 | AMERICANEXPRESS_2022_10K p98 | grounded_correct | supported |
| 03029 | 3M_2018_10K p60 | grounded_correct | supported |
| 03282 | NETFLIX_2017_10K p45 | content_mismatch | supported. The printed amount converts to $5,466.312 million. The reference uses whole millions. |
| 03531 | NIKE_2019_10K p54 | grounded_correct | supported |
| 03620 | PEPSICO_2022_10K p62, PEPSICO_2022_10K p64 | grounded_correct | supported |
| 03849 | MGMRESORTS_2018_10K p58, MGMRESORTS_2018_10K p60, MGMRESORTS_2020_10K p67, MGMRESORTS_2020_10K p65 | grounded_correct | supported |
| 03882 | AMCOR_2020_10K p50 | content_mismatch | supported. The disclosed net receivable is $1,615.9 million. The reference uses whole millions. |
| 04080 | NIKE_2021_10K p59, NIKE_2021_10K p61 | unjudged | supported |
| 04171 | MGMRESORTS_2018_10K p57 | content_mismatch | supported. The disclosed $302,578 thousand converts to $302.578 million. The reference uses whole millions. |
| 04209 | COSTCO_2021_10K p38 | grounded_correct | supported |
| 04254 | AMERICANWATERWORKS_2021_10K p86, AMERICANWATERWORKS_2021_10K p88 | grounded_correct | supported |
| 04302 | NIKE_2018_10K p46 | grounded_correct | supported |
| 04458 | NETFLIX_2015_10K p42, NETFLIX_2015_10K p40 | grounded_correct | supported |
| 04481 | PEPSICO_2022_10K p64, PEPSICO_2022_10K p62 | grounded_correct | supported |
| 04672 | 3M_2018_10K p58 | grounded_correct | supported |
| 04700 | MICROSOFT_2016_10K p52 | grounded_correct | supported |
| 04980 | PEPSICO_2021_10K p63 | grounded_correct | supported |
| 05718 | AMERICANWATERWORKS_2020_10K p86 | grounded_correct | supported |

36/41 supported, 5/41 incomplete, 0/41 contradicted, and 0/41 unresolved in this review.

The 60-case replay consumed dev-only files. During earlier planning the legacy loader decoded the combined public JSONL before filtering. Only dev results were inspected. No reserved question was evaluated during implementation.

Reproduce with `python -m scripts.financebench_dev_pack verify-archive` and `python -m scripts.run_milestone_replay --milestone M7 --market sec --out .local/milestones/m7-replay`.
