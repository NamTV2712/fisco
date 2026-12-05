# FiSco filing evidence replay

This development experiment measures whether a financial answer can be verified from its cited filing, fiscal column and original source text. The US and Vietnamese evaluations use different questions and denominators. The Vietnamese validation issuers have already informed development. The reserved Vietnamese test issuers, the FinanceBench validation and held-out questions, and PFGC are outside this experiment.

The baseline was also executed in fresh interpreters using the complete `src/` and `configs/` trees archived from Git at `52075f6`. All 60 SEC and 24 VN historical answers matched the ablation baseline on response text, disposition and independent verdict with the same inputs. The initial ablation passed 971 pytest cases, with six skipped. The subsequent [serving-path results](#serving-path-results-on-the-same-questions) cover the current working tree.

## SEC

All five arms answer the same 60 frozen FinanceBench development questions. The historical arm restores the reader, graph and specialists from `52075f6` within the offline harness. A–D use the same corrected reader, claim verifier, Decimal arithmetic, encoder and retrieval budget. A and C rank supplemental candidates across the corpus and filter the results. B and D restrict the candidate set before ranking. C and D additionally index statement sections. Comparisons to the historical arm include the verification fixes and do not isolate a retrieval change.

| Configuration | VERIFIED | Independently correct with supporting sources | Wrong or unsupported VERIFIED | Needs review |
|---|---:|---:|---:|---:|
| Historical implementation | 16 | 9 | 6 | 1 |
| A · Global supplemental ranking | 14 | 14 | 0 | 0 |
| B · Filing filter before ranking | 16 | 16 | 0 | 0 |
| C · Global ranking and statement sections | 16 | 16 | 0 | 0 |
| D · Filing filter and statement sections | 16 | 16 | 0 | 0 |

Seven answers gained support against the historical arm, with no losses. These were Amcor 00684, American Express 00720 and 00723, 3M 01226, MGM Resorts 03849, Netflix 04458 and American Water Works 05718. Netflix formerly cited another page, which the grader classified as requiring review. Scoped ranking recovered both American Express answers against A. Adding the section index to B recovered zero additional answers. B stays the SEC default. The reader rejects a Best Buy filing for American Express. Reversing the 3M candidates preserves the −170 bp result and both source columns in physical PDF page 27, chunk `p0026_c000`.

The three processes matched on answer, disposition, arithmetic and cited location. Among the 31 questions that invoked retrieval, B found the gold document for 31 and retrieved 28 of 38 annotated pages in the first five unique pages. The one-sided 95% upper bound for 0 incorrect out of 16 released answers is 17.07%. For the 44 withheld questions, supplying the gold document recovered zero. With verbatim annotated lines available on 38 cases, zero further cases were recovered. Six had no usable exact line match in the frozen extraction. Routing and reader coverage together account for the unresolved cases where an exact-line probe was available.

The separate SEC pilot passed 120/120 English and Vietnamese requests. FinanceBench dev measures independent coverage on broader questions. The older 26/60 figure added releases from different runs and is superseded here by the paired results.

## Vietnam

The new development fixture contains eight questions about management explanations, eight numeric cells and eight traps. Its gold page, document digest, quote or number was frozen before running the comparison. Numeric cases require an exact VND amount, the correct issuer, period, scope and row, plus a locator in the original PDF. The three source PDFs belong to FPT, Vietcombank and Mobile World. An issuer-pinned suite can expose an invalid pin or cutoff but can hide retrieval errors that arise in an unrestricted corpus search.

| Configuration | Supported answers / 16 | Correct refusals / 8 | Incorrect VERIFIED / releases |
|---|---:|---:|---:|
| Historical implementation | 9 | 5 | 10/19 |
| A · Earlier version selection and chunking | 15 | 8 | 1/16 |
| B · Scoped selection and earlier chunking | 15 | 8 | 1/16 |
| C · Earlier selection and section-aware chunking | 16 | 8 | 0/16 |
| D · Scoped selection and section-aware chunking | 16 | 8 | 0/16 |

D answered all eight explanation questions and all eight numeric questions with the correct evidence. It recovered NOTE_01 through NOTE_05, CELL_04 and CELL_05 against the historical arm. It also fixed three false releases on NEG_05, NEG_06 and NEG_08. There were no losses. Against B, D eliminated one unsupported explanation on FPT NOTE_06, where earlier chunking had selected an organizational history passage. That gain covers one issuer. The section boundary is needed for safe citation. The threshold for adding optional retrieval complexity is at least two additional supported answers across two issuers. Neither market qualified for an additional tree or reranker default.

The FPT FY2024 annual report produced 877 narrative chunks on 211 pages with extractable passages. The longest chunk contained exactly 230 words. No page 56 chunk included both Cloud and Made by FPT.

Both markets produced identical release contents for their respective default across cold, warm and reversed-order runs. Warm query p50/p95 measured 16.16/177.80 ms on SEC B and 1.13/19.39 ms on VN D. Cold setup of the Vietnamese section-aware FTS and dense indexes took 74.00 seconds across the three PDFs. D subsequently opened that index in 63.15 ms in the same process. These times include concurrent local test load. On the development suite, 0/16 incorrect releases implies a one-sided 95% upper bound of 17.07%.

The original per-case receipts preserve the response bodies. Offline regrading recognized the Vietnamese fiscal column “Năm nay” relative to the independently pinned FY2024 report, and “Năm trước” as the prior year. This affected only MWG CELL_08 in each arm. The question, expected number, PDF, returned cell and bbox were unchanged. The report records the scoring script digest separately. All six response captures share source SHA-256 `55b8ea2a041f79b49fb0f005d7d448ca924fa57c5ae80382fa9b2c26f2321885`.

The separate 50-case Vietnamese regression passed 50/50. Both HTTP Chat languages passed 30/30 expected outcomes in the previously opened validation set. Of 24 answerable questions, 16 received complete answers and eight received verified numbers with the requested explanation withheld. The other six questions required refusal. Numeric answers matched on 23/23 cases, 24/24 released cases could reopen the source and 43/43 citations supported the claim. Observed release errors were 0/24, with a one-sided 95% upper bound of 11.73%. For eight variance questions in each language, Chat, HTTP variance, MCP and the direct method agreed on both operands, the calculation, sources and component statuses.

Six positive OCR questions reopened their crop and matched the independently annotated physical reference line. All six negative cases withheld the requested passage. The crop check requires a matching text anchor and overlap with an individual OCR box. The 12 questions include rotated scans and a damaged embedded text layer.

## Reproduction

The frozen P1 vectors, PDF page cache, the P1 encoder revision, official Vietnamese PDF hashes and persisted OCR pages are inputs. The experiment uses local models. Use a new output directory for the cold run. Each command launches an independent Python process.

```powershell
foreach ($market in 'sec', 'vn') {
    foreach ($mode in 'cold', 'warm', 'ties') {
        python -m scripts.run_filing_evidence_replay --market $market --mode $mode --out .local/filing-evidence-qualified
        if ($LASTEXITCODE) { throw "Replay failed for $market $mode" }
    }
}
python -m scripts.report_filing_evidence_replay .local/filing-evidence-qualified
python -m scripts.verify_filing_evidence_reference .local/filing-evidence-qualified
python -m scripts.run_vn_validation_30
python -m scripts.run_vn_sec_parity_metrics
python -m scripts.run_pr4_ocr_narrative_eval
python -m scripts.run_pilot_qualification --out .local/structure-sec120.json
```

The replay stores per-case answers, evidence and latency in each market receipt. The cold SEC process starts with an empty query-vector cache and reuses it across arms. The cold Vietnamese process builds FTS and dense indexes from the official PDFs and the pinned OCR pages. The warm process reuses those indexes. The third process reverses candidate order. Marginal timing differences between arms also reflect shared caches and machine load.

Published FinanceBench scores use different protocols. The original GPT‑4‑Turbo retrieval experiment reported 81% incorrect answers or refusals. The LangGraph project's evaluation accepts numeric answers within ±2%, and Mafin describes expert adjudication for ambiguous answers. The score in this report requires exact values and filing evidence on a 60-question development split. [FinanceBench paper](https://arxiv.org/abs/2311.11944) · [LangGraph evaluation](https://github.com/meatballg1210/agentic-rag-financebench) · [Mafin evaluation](https://github.com/VectifyAI/Mafin2.5-FinanceBench)

## Serving-path results on the same questions

The follow-up compares the previous serving defaults above (SEC B and VN D) with the revised readers on identical questions and filings. Both sets of saved answers were scored with the current grader. All six new processes used source SHA-256 `59f5441103a288a05c2b31adcae4d768866be2302224c6cbf5fb236669131d63`. The paired results are development measurements.

### How the historical 22/60 fits

| FinanceBench Dev run | Responses marked VERIFIED | Correct with claim-linked evidence under the follow-up grader |
|---|---:|---:|
| Original pilot report | 22/60 | Unmeasured on that receipt |
| Immediately before the reader change, SEC B | 16/60 | 16/60 |
| Current reader, SEC B | 22/60 | 19/60 |

The pilot's `financebench_dev_grounded_yield` counts responses marked VERIFIED. Its own numeric check matched the final value for 16 of 19 scorable releases. The archived responses omit the chunk identifiers required to rerun today's full evidence check. [Original pilot scorecard](FINAL_PILOT_QUALIFICATION_REPORT.md) · [Metric implementation](../src/evaluation/scorecard.py) · [Original per-case scores](../.local/release-20261220/final-440c074/financebench-dev/statement.score.json)

Matching all 60 question IDs and texts, 18 of the pilot's 22 releases are still released today. Four formerly withheld margin questions are now supported (Amcor 00684, American Express 00720 and 00723, and 3M 01226). Four older releases now abstain on missing or incompatible calculation operands (American Water Works working capital 00070, Pfizer PP&E growth 00302, Nike inventory turnover 04080, and Nike cost of revenue as a share of revenue 04302). The pilot matched the reference working capital and cost-of-revenue percentage. Its other two cases were outside its typed final-value check. Netflix 03282, Amcor 03882, and MGM 04171 have identical answer text in both runs and already failed the pilot's numeric check for the rounding differences shown below. [Archived predictions](../.local/release-20261220/final-440c074/financebench-dev/statement.jsonl) · [Current predictions](../.local/architecture-qualified-20261204/sec-serving-warm.json)

### Reader change on the serving defaults

| Outcome | Before | After |
|---|---:|---:|
| FinanceBench answers matching the reference and supported by their citations | 16/60 | 19/60 |
| SEC releases labeled VERIFIED | 16 | 22 |
| SEC releases disagreeing with the numeric reference | 0/16 | 3/22 |
| SEC releases with a claim linked to a physical table cell | 2 | 17 |
| SEC annotated pages retrieved within the first five unique pages | 28/38 | 28/38 |
| VN development answers supported by the original filing | 16/16 | 16/16 |
| VN development traps correctly refused | 8/8 | 8/8 |
| Checked OCR headings crossed by a chunk | 3/6 | 0/6 |

**SEC.** The statement reader uses the printed registrant, fiscal date and complete row to bind a numeric claim to its original PDF line and year column. For an unnamed Item 8 statement it can establish identity from the Form 10-K cover in the same hash-checked PDF. Conflicting issuers and ambiguous rows prevent release. The grounded gains were Nike FY2019 current assets (USD 16,525 million, PDF page 54), 3M FY2018 net PP&E (USD 8.738 billion, page 58), and Microsoft FY2016 cost of revenue (USD 32,780 million, page 52). All 16 previously grounded answers still pass. The correct filing was retrieved on 31/31 questions that invoked retrieval in both runs.

Three newly released answers reproduce the printed amounts. The frozen references round them to whole USD millions. All three count as mismatches under the existing precision rule and 38/60 questions remain withheld.

| Issuer and fiscal year | PDF page | Answer in USD millions | Reference in USD millions |
|---|---:|---:|---:|
| Netflix FY2017 | 45 | 5,466.312 | 5,466.00 |
| Amcor FY2020 | 50 | 1,615.9 | 1,616.00 |
| MGM Resorts FY2018 | 57 | 302.578 | 303.00 |

**Vietnam.** Scan chunks now split at headings using the geometry of surrounding OCR lines and retain absolute character offsets for the cited boxes. The six checked headings came from HPG, MWG, PNJ and TCB. On the separate 12-case scan diagnostic, all six positive citations reopened a crop containing the gold line and all six traps were refused. Reported units survive old table caches, and the HCM date header now reads `31.12.2024` with its row and column coordinates. All 16 positive development questions also passed when FiSco had to pick the filing without a document pin.

On the previously opened VN validation set, HTTP Chat passed 30/30 expected outcomes in each language. Among the 24 answerable questions, 16 were complete and eight returned supported numbers with a missing explanation marked PARTIAL. The remaining six were expected refusals. Numeric accuracy was 23/23, citation support was 43/43, and Chat, API and MCP matched in 16/16 transport comparisons. Zero incorrect releases among 24 gives a one-sided 95% upper bound of 11.73% for this sample. The separate VN regression passed 50/50 and the SEC bilingual pilot passed 120/120.

**Reproducibility.** Cold, warm and reverse-order runs agreed for all 60 SEC and 24 VN cases on the answer, status, verdict, calculations, values and cited locations. Warm query p50/p95 was 13.11/129.97 ms for SEC and 1.19/37.49 ms for VN on the local machine. These query times exclude index preparation and first-time OCR. Replacing the visible answer with a fabricated assertion while retaining the real payload failed all 30 VN Chat checks in each language. Adding an unsupported 95% operating margin to the SEC applicability answer also failed. The full test suite passed 976 cases with six skipped.

Reproduce the serving measurements with the same cached inputs as the initial ablation. Use a fresh directory so the cold runs start with empty query or narrative indexes.

```powershell
foreach ($market in 'sec', 'vn') {
    foreach ($mode in 'cold', 'warm', 'ties') {
        python -m scripts.run_filing_evidence_replay --market $market --serving-only --mode $mode --out .local/serving-replay-new
        if ($LASTEXITCODE) { throw "Replay failed for $market $mode" }
    }
}
```

The local [paired summary](../.local/architecture-qualified-20261204/paired-summary.json) includes the suite hashes, gains, losses, three numeric discrepancies and the heading checks. The [SEC per-case answers](../.local/architecture-qualified-20261204/sec-serving-warm.json) and [VN per-case answers](../.local/architecture-qualified-20261204/vn-serving-warm.json) contain the source locators. These files are stored in the ignored run directory.
