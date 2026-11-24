# Implementation progress

Updated: 2026-11-24<br>
Branch: `main`<br>
Remote: `origin` (`https://github.com/NamTV2712/filingscope.git`)<br>
Deployment: none; explicitly out of scope

## Completed milestones

- M1 connects the P5 pipeline and pins the working Transformers version.
  Vertical slice `9b87e6b5b2d93350058e98d8922aea76fb802a5a`; compatibility
  and audit `3d11f7aa5a3d740e2a7fde709c5b5b4895488bbe`.
- M2 adds retrieval stage diagnostics. Source
  `c0c887df6128e3720d68fac09b2f91adb5f74948`; docs
  `6953d6483b7813628a0df0eb54997f0983681038`.
- M3 adds versioned candidate screening. Source
  `3ac21fed877627bbe93a61a0978b3b12d1a0856b`; docs
  `f5c1acce6d7acbe34f2dd21b079720008e9b3bf2`.
- M4 adds the Corpus Map and planner. Source
  `1192e63c91759c512535eadfe62b2168908b4313`; fingerprint
  `0be938d31cf3a76b5b0baa31023bd4354ce571a3`; docs
  `a7f9eed69061325886e33ceab2e4c42cfc9d5822`.
- M5 adds finite route planning. Source
  `0fffebc0d5d0a6b88532e3c3b0969a9f3246509f`; docs
  `525f3d350cf01e1dd6b44129e6105fb9e8c5e7b5`.
- M6: shared in-memory Evidence Ledger. Source `706af9a86e8090dd7dca86400f007ce395185a55`;
  docs `b26849488a38d77bd638258fd45b97364f3a8285`.
- M7: finite sequential specialist graph and narrow official SEC Company Facts
  path. Source `eb3654113823240d93d043e714647f4b69f22910`; docs
  `81fe0e013a9270b18829d06a62a4952a0ff9b0d0`. Validation: 20 focused tests passed; full
  suite 263 passed, 3 skipped; `compileall` and `git diff --check` passed.
  No live SEC or model-provider calls. Ruff was unavailable in the project
  environment (`uv run ruff` could not find the executable).
- M8 adds bounded parallel filing research. Source
  `2131e3cda186874b5bd1dc17a516454256437b99`. Docs
  `6dc25ffb962760a1c2274c0c8b41642a51dbfff7`. The full suite passed with
  269 tests and 3 skips. Simulated search p50 fell from 250.85 ms to 87.44 ms
  with six calls in each mode. [M8 validation](PARALLEL_RESEARCH.md)
- M9 resolves SEC financial facts by concept, fiscal interval, unit and
  revision. Source `aad24377da2075ccb6e1c4d55106dc480c6309e5`. Docs
  `7e9a287bb615d23d884768f542c8a31e3cb9e6bb`. Eight of
  eight published fixture slots matched. The full suite passed with 303
  tests and 3 skips. [M9 validation](FINANCIAL_FACT_ARCHITECTURE.md)
- M10 benchmarks pypdf, Docling page text and structure-aware chunks on
  five PDFs. Source `1d08a0079aaee5991c5a13e1db6fd6b4365d03ed`. pypdf
  stays the default. The full suite passed with 306 tests and 3 skips.
  Docs `4424427c3e4d82bdcb4b7bf072c2eb67d4745063`.
  [M10 validation and reproduction](DOCUMENT_INTELLIGENCE.md)
- M11 adds atomic claim support and a one-pass correction policy to the
  specialist graph. Source `16e106bf7761aa0115c0ec01cabeb06312f117a1`.
  Docs `74aaed8ddcb6e138fc6042395cadc419b898f17d`.
  The fixed replay matched 16/16 expected release decisions. The full suite
  passed with 332 tests and 3 skips. [M11 validation](ADVANCED_VERIFICATION.md)
- M12 adds a 24-case hard-negative retrieval benchmark with five categories.
  Source `b9d53ed7424d5837386a69c0355543c28a12df33`. Dense stays the baseline.
  Docs `55d23ae4a5a31066969fdd61d7385e5908647aa0`.
  The full suite passed with 335 tests and 3 skips. [M12 validation](HARD_NEGATIVE_RETRIEVAL.md)
- M13 adds candidate screening and compares solo, forced research and smart
  routing. Source `91f3ee5a7cdfb6a4091b4360354bc764cc4b9eb3`. Docs
  `2fb48a4ff140273b7c28de6036034cba7bc1eeca`. The full suite
  passed with 338 tests and 3 skips. [M13 validation](ABLATION_STUDY.md)
- M14 compares parent-page and selective expansion, annual statement
  alignment, and five reranking methods with dense retrieval. Source
  `c3d93459a63c290589cae95715844e743bf7692c`. Docs
  `d1aceadf38b9a18b40c9938a8d61116569af4e0f`. The full suite passed with
  343 tests and 3 skips. [M14 validation](ADVANCED_RETRIEVAL.md)
- M15 adds a loopback-only evidence-first workspace. Source
  `4121d0b8c2f34a7ddb409de4939d5df5b3c101da`. Docs
  `552b297268a33140ef41a6daf5156bbbfb772b9d`. The full suite passed with
  346 tests and 3 skips. [M15 validation](LOCAL_RESEARCH.md)

## M1–M15 closeout

M1–M15 are implemented, validated and pushed. Completion source
`3c55a2bc1393d327fba26a0b7e666cd791907e44` adds the six-decision replay,
ordinal risk-coverage points from M13, configurable route budgets and
provider token accounting. The final regression suite passed with 349
tests and 3 skips. [Specification audit](SPECIFICATION_AUDIT.md)

## Post-M15 checkpoint

Resume from the first phase whose acceptance gate is open. Before new work,
check `git status --short`, `git log -5 --oneline`, the corresponding phase
report and the manifest under the ignored evaluation directory.

| Phase ID | Status | Last validated commit | Completed tasks | Unfinished tasks | Test status | Benchmark status | Acceptance gate | Blocking issues | Exact next action |
|---|---|---|---|---|---|---|---|---|---|
| Q1 | COMPLETE | `556beff7e772c58f85c6834cf1b8c12d42789bcd` on `origin/main` | Freeze baseline, trace M13, execute or document A–G, reproduce stable outcomes and isolate runtime imports | None | 355 passed, 3 skipped after isolation follow-up | Both specialist modes replayed twice on all 24 M13 cases | 38/38 failures attributed | None | Proceed to Q2. [Phase report](POST_M15_FAILURE_ANALYSIS.md) |
| Q2 | COMPLETE | `bb90e3c7a89713558bd267b5bd5e2f97473b50a7` on `origin/main` | Typed period and SEC handoff, column-aware PDF/HTML extraction and paired evaluation | None | 368 passed, 3 skipped | 57/57 newly labeled cells, 9/9 SEC slots, 19/22 retrospective PDF slots | Passed on provisional cohorts | None | Proceed to Q3. [Phase report](POST_M15_FINANCIAL_NORMALIZATION.md) |
| Q3 | COMPLETE | `e4674a4d02ca155ed601f6cc789c5db74d8a45e7` on `origin/main` | Source-aware FAST, bounded fallbacks, direct-fact and M13 paired evaluation, live API smoke | None | 371 passed, 3 skipped | Validation 9/9 exact with 45% of forced tools, M13 14/21 grounded | All four Q3 benchmark gates passed | None | Proceed to Q4. [Phase report](POST_M15_SOURCE_ROUTING.md) |
| Q4 | COMPLETE | `a1856c6052220cbe68f69408b182129a26ef36e3` on `origin/main` | Evidence support and sufficiency, bounded filing assertion parsing, revision verification and paired benchmarks | None | 375 passed, 3 skipped | Validation recovered 4/4 with 6/6 controls, M13 21/21 grounded and 3/3 correct abstentions | Zero unsupported releases on the paired validation and retrospective runs | None | Proceed to Q5. [Phase report](POST_M15_EVIDENCE_POLICY.md) |
| Q5 | COMPLETE | `72c8451b003dbb9b24cb48e77812e0f1cfb3ab0d` on `origin/main` | M12 reproduction, 28 retrieval variants, scoped statement ranking, grounded graph and loopback comparisons | None | 376 passed, 3 skipped | Natural validation 14/17 to 17/17, M13 and direct-fact safety retained | All seven recorded comparison checks passed | None | Proceed to Q6. [Phase report](POST_M15_RETRIEVAL_UTILITY.md) |
| Q6 | COMPLETE | `33073129dc71fbac2cb516e26ca1ec07adce822f` on `origin/main` | Shared approved writer and verifier inputs, prechecked Decimal calculations, provider caps, 3M numeric tokenization and mock verification | Hosted quality not run | 383 passed, 3 skipped | 30/30 grounded, M13 and direct-fact safety retained, six API controls | All nine recorded gates passed | None | Proceed to Q7. [Phase report](POST_M15_GROUNDED_WRITER.md) |
| Q7 | COMPLETE | `9ea4fd3ddd48c5c88ec09a8a9d1c488d53bdc759` on `origin/main` | Four-way replay, scope-aware assignments, verified narrative disclosures and bounded filing retry | General narrative synthesis and population-level effect unverified | 386 passed, 3 skipped | B/C/D tied 12/12 clean comparisons, 2/2 narratives and 21/21 M13. C retained healthy-source slots 10/10 vs B 5/10 under persistent injected outage. | Passed for measured source isolation. Clean grounded accuracy tied. | None | Proceed to Q8. [Phase report](POST_M15_SPECIALIST_ARCHITECTURES.md) |
| Q8 | COMPLETE | `7817975ce6b1b64112747050eefba05a25193598` on `origin/main` | Typed stage traces, nine adversarial fixtures, tracked-secret check, offline GitHub Actions, dataset hygiene and reproducibility | Independent final evaluation and hosted quality remain unmeasured | 399 passed, 3 skipped locally. 398 passed, 4 skipped and 100% fixture verification in [GitHub Actions](https://github.com/NamTV2712/filingscope/actions/runs/43339910663). | 21/21 M13, 14/14 direct, 30/30 source-checked filing questions, 12/12 complex and 2/2 narratives | Q8 engineering gates passed | Reviewer-held independent labels are unavailable | [Final report](POST_M15_FINAL_REPORT.md) and [reproduction guide](POST_M15_REPRODUCIBILITY.md). Run the independent protocol when eligible labels are available. |

## G0 engineering baseline

G0 passed on the worktree over `91367269638e55a7e7c26e2f7f78b18efd16fb33`.
The locked CPU profile and targeted dependency fixes preserve the
two-plane runtime. Windows passed 403 tests with 3 skips. Linux WSL
passed 402 with 4 corpus-related skips. Seven paired offline reports
had identical stable outcomes. The PyPI and OSV audits agreed on a
reduction from 14 distinct advisory findings to 6. The remaining
findings concern the Nomic-compatible Transformers pin.
[G0 report and replay commands](G0_BASELINE.md) ·
[Frozen manifest](G0_BASELINE_MANIFEST.json).

## G1 evaluation foundation

G1 builds on G0 commit `7881b440a4bdd1b7b7a8afa54927d66ad4e7be8c`.
The versioned scorer covers all eight primary metrics with explicit
applicability and seven offline fixture cases. The mock Jev observer
preserved deterministic decisions in 65 policy scenarios. Windows passed
437 tests with 3 skips and Linux WSL passed 436 with 4 skips. All seven
historical regression reports matched on stable outputs.
[G1 report, metric definitions and commands](G1_EVALUATION.md).
The [real-filing claim review](G1_SEC_CLAIM_REVIEW.md) applies the G1
scorer to both frozen document-only pilot runs and reports the scope
error separately from support for the original statement.

## G2 SEC data and benchmark cohorts

G2 passed the data, provenance, reproducibility, leakage and regression
checks. The benchmark labels remain development-exposed and provisional.
The original verified extraction covers 17 SEC filings and 20,723 numeric
observations. The offline manifest
reproduced byte for byte. There were 7,087 exact unique-value Company
Facts pairs and 6/6 exact PDF controls. Pilot/development/validation
contain 32/100/72 provisional lookups with disjoint issuer groups.
Historical architecture, retrieval and writer results reproduced.
A 26-question runtime pilot measured 3/23 grounded exact with PDF
only and 21/23 with either Company Facts only or hybrid. All three
arms confused Tesla segment revenue with consolidated revenue.
The separate mixed benchmark covers all eight planned categories in
32/100/72 cases. Structured lookup matched 187/187 numeric cases and
withheld 8/8 missing-unit controls. Its narrative and revision labels
are author-checked. The matched question-to-answer runtime replay
confirmed 20/187, 37/187 and 37/187 numeric answers with document-only,
Company Facts-only and hybrid. Five document and hybrid answers added
an unrequested prior fiscal year. Independent review remains open.
[Mixed cohorts](G2_SEC_MIXED_COHORTS.md) · [Mixed replay](G2_SEC_MIXED_RUNTIME.md).
[Runtime pilot](G2_RUNTIME_REPLAY.md) · [G2 report](G2_SEC_DATA.md) ·
[Frozen SEC manifest](G2_SEC_CORPUS_MANIFEST.json).
The dimensioned replay resolved 10/10 PDF-transcribed facts and
withheld 50/50 perturbed identities. It keeps the exact filing anchors.
[Dimensioned replay](G2_DIMENSIONED_REPLAY.md).
The selected 8-K replay pinned three earnings-report accessions.
All had zero numeric iXBRL observations. Six financial cells from two
linked HTML exhibits agreed with the corresponding periodic Company
Facts entries. [Current reports](G2_SEC_CURRENT_REPORTS.md).
The optional pinned SEC transform profile recovered 81 numeric
observations and preserved all 20,723 original observation payloads.
Unique exact Company Facts pairs rose to 7,088/7,088. The 204 lookup cases
and six PDF cells matched the baseline. Windows passed 594 tests with
three skips and WSL passed 593 with four.
[SEC transformation replay](G2_SEC_INLINE_TRANSFORMS.md).
The separate revision diagnostic verified 8/8 original and restated
Massimo statement cells and 12/12 bridge cells with exact anchors.
Four signed adjustments reconciled and all 16 mismatched identities
were withheld. Redfin's six tagged annual recast cells matched. Its
nine quarterly cells were verified in HTML and had no tags in the table.
[Revision and recast replay](G2_SEC_REVISIONS.md).
The [SEC narrative track](G2_SEC_NARRATIVE.md) measured six
author-checked questions. All three inventories abstained. The PDF arms
retrieved evidence for five cases including valid alternative pages.

## G3 financial understanding and scoped retrieval

Exact ISO reporting intervals eliminated five prior-year overreleases
in each text-enabled mixed arm. Confirmed numeric outcomes rose from
20 to 26 for document-only and from 37 to 45 for Company Facts-only and
hybrid. [Interval replay](G3_EXPLICIT_INTERVALS.md).
Date-bound quarter/YTD requests now recover 9/26 exact pairs in
Company Facts-only and hybrid. Confirmed numeric cases reached 54/187
in both arms with zero incorrect releases on this cohort.
[Quarter/YTD replay](G3_QUARTER_YTD.md).
Seven exact consolidated metric mappings raised Company Facts-only and
hybrid to 26/26 quarter/YTD pairs and 97/187 confirmed numeric cases.
Both structured arms confirmed all new releases and preserved 8/8
missing-unit abstentions. Document-only stayed at 26/187. The 122 PDF-pilot
outputs and historical architecture outcomes matched. Windows passed 550
tests with three skips and WSL passed 549 with four.
[Financial metric mappings](G3_FINANCIAL_METRIC_MAPPINGS.md).
Accession-bound fiscal year pairs confirmed 32/32 previously withheld
pairs with Company Facts-only and hybrid. Each arm reached 133/187
confirmed numeric outcomes. Document-only reached 28/187 with two
additional operating cash flow lookups. Windows passed 557 tests with
three fixture skips and WSL passed 556 with four.
[Fiscal year pairs](G3_FISCAL_YEAR_PAIRS.md).
Issuer-specific balance-sheet dates raised both structured arms to
16/16 multi-company and 182/187 numeric confirmations. Document-only
confirmed 3/16 multi-company and 30/187 numeric. All arms kept their
prior correct releases and withheld the eight missing-unit controls.
Windows passed 564 tests with three skips and WSL passed 563 with four.
[Balance sheet dates](G3_FILING_INSTANTS.md).
Exact concept and line-item wording resolved the remaining five
numeric questions in Company Facts-only and hybrid. Both confirmed
187/187 with zero incorrect releases and all eight missing-unit
controls withheld. Document-only stayed at 30/187. Windows passed
565 tests with three skips and WSL passed 564 with four.
[Exact concept lookups](G3_EXACT_CONCEPT_LOOKUPS.md).

The accession-scoped balance-sheet reader increased document-only
confirmations from 22/78 to 75/78 balance questions and from 30/187
to 83/187 across numeric categories. Codex checked all 90 released
balance claims and their citations. All three withheld cases involved
an issuer tag whose display row also includes other assets. The two
structured arms still match the frozen tags on 187/187 cases.
[Document balance sheets](G3_DOCUMENT_BALANCE_SHEETS.md).

G3 retains Dense and the current statement ranker. Scoped scoring
matched all 30 top-ten rankings while reducing paired rank p50
from 4.25 ms to 1.16 ms. YoY expansion now preserves YTD and
calendar-year scope. Historical graph, retrieval and writer outcomes
matched, and Windows passed 447 tests with 3 skips.
[G3 report](G3_FINANCIAL_RETRIEVAL.md).

The G3 follow-up caught the Tesla segment scope failure on the same
26 pilot questions. All three tracks now withhold the consolidated
number. The other 25 outcomes and the historical architecture replay
matched. [Reporting scope replay](G3_REPORTING_SCOPE.md).
Accession-bound report dates and statement header parsing subsequently
raised PDF-only grounded exactness from 3/23 to 22/23 and hybrid from
21/23 to 22/23 on the same pilot. The structured-only arm still
withheld Walmart's conflicting revenue tags.
[Statement normalization replay](G3_STATEMENT_NORMALIZATION.md).
The optional accession-bound Inline XBRL path recovered the remaining
Tesla segment case. Hybrid with iXBRL grounded 23/23, compared with
22/23 for hybrid. The other 25 answers and dispositions matched.
Windows passed 499 tests with 3 skips and WSL passed 498 with 4 skips.
[Dimensioned runtime replay](G3_DIMENSIONED_RUNTIME.md).
The SEC pilot ranking ablation improved frozen-locator recall from
22/26 to 25/26. A four-case author review found alternative valid
evidence on several pages. Reviewed recall was 4/5 for Dense and
5/5 for statement ranking. [Ranking report](G3_SEC_RANKING.md).

## G4 orchestration and verification

Same-request requirement reuse reduced measured extractor calls
from 4 to 2 on FAST and 3 to 2 on RESEARCH. The historical graph,
retrieval and writer replays kept their grounded, release and fault
outcomes. Windows passed 451 tests with 3 fixture skips.
[G4 report](G4_AGENT_VERIFICATION.md).
The scoped segment-list path recovered 3/6 narrative answers in both PDF
arms. All three lists and citations matched the disclosed names and pages
in author review. The frozen literal score stayed 0/6. All 104 numeric
outcomes matched the previous replay. [Segment report](G4_SEGMENT_DISCLOSURES.md).
The accession-bound HTML replay recovered all eight business disclosure
questions in both document-enabled arms. Codex source review confirmed
eight of eight claims and their numbered citations in each arm. The
remaining revision question was withheld. All 585 numeric and
missing-unit arm/case outcomes and 122 PDF-pilot outcomes matched.
[Annual business disclosures](G4_ANNUAL_BUSINESS_DISCLOSURES.md).
The amendment follow-up cites Tesla's explanatory note and recovers the
ninth mixed disclosure. Codex reviewed 9/9 claims and citations in
each document-enabled arm. Context Precision@10 was 22/88 and Gold
Evidence Recall@10 was 9/9. The remaining 609 arm/case records match,
apart from timing. [Amendment scope and review](G4_AMENDMENT_SCOPE.md).

## G5 observer and architecture comparison

G5's matched offline and live comparisons are recorded. Offline policy comparisons found zero
critical false accepts. Negative mock observations downgraded 20/60
decisions. The 26-case SEC pilot now has local Qwen 7B closed-book and
long-context comparisons alongside Dense, Adaptive and routed LangGraph.
Adaptive and routed each grounded 22/23. The local experiment is archived.
[G5 report](G5_BASELINE_EXPERIMENT.md) ·
[Matched local baseline report](G5_LOCAL_MODEL_BASELINES.md).
The Groq GPT-OSS 120B closed-book and long-context runs completed all
52 requests. Author review found 0/23 exact closed-book and 22/23
exact with context, including 20/23 with every frozen PDF locator.
[Groq benchmark](G5_GROQ_BASELINES.md).
The offline typed numeric replay reproduced the review counts on
the original model outputs. [Scorer replay](G5_GROQ_SCORER_REPLAY.md).
The Groq relevance comparison attempted 18 SEC candidate pages and
returned 16 valid judgments. It changed zero policy dispositions
and weakened zero of five hard rejections. Groq remains an evaluation
control. [Structured observer comparison](G5_GROQ_OBSERVER.md).
TypeSafe Jev 1.14 returned 18/18 valid observations on the same pages.
On the 14 shared binary predictions, Jev was correct on 10 and Groq
on nine. Neither changed a deterministic policy disposition. G5's
live comparison is measured. [Jev protocol and results](G5_JEV_LIVE_PROTOCOL.md).

## G6 independent evaluation readiness

G6 is **PARTIALLY_COMPLETE / PROVISIONAL_NOT_INDEPENDENT**. The label-free
reviewer handoff and historical risk report were generated. The routed
M13 replay had 0/21 incorrect releases and a Wilson 95% upper bound of
15.46%. The 5% risk claim is inconclusive. Independent prediction and
scoring await an eligible reviewer bundle. [G6 report](G6_EVALUATION_READINESS.md).
The G1 reviewer scoring path now binds semantic judgments to both
frozen arms and exports page rankings for adjudication.
[Primary scoring workflow](G6_PRIMARY_SCORING.md).
The reviewer freeze now accepts machine-readable coverage and
release-risk criteria. Offline fixtures exercise insufficient sample
size, missing judgments and known threshold violations. The historical
report reproduced byte for byte. [Release risk gate](G6_RELEASE_RISK_GATE.md).
The [draft G6 exposure inventory](G6_EXPOSURE_INVENTORY.md) consolidates
70 CIKs and 91 local document IDs for the reviewer to verify. Both
offline runs produced identical inventory and source receipt hashes.
The [G6 prediction receipt](G6_PREDICTION_RECEIPT.md) binds prediction
and freeze hashes to a Git commit the reviewer records before label release.
The public FinRank replay measured 0/130 coverage for both workflows
and reviewed evidence and routing failures. A targeted COST alias fix
removed seven false issuer resolutions. All 612 mixed runtime records
and the historical architecture and fault outputs matched apart from
resource fields. [FinRank review](G6_FINRANK_PUBLIC_REVIEW.md).

## G7 research report

The report binds the G0–G6 evidence, architecture, baseline comparisons,
risk–coverage points and reproducibility instructions. The README and
portfolio statements reflect the verified scope. Independent scoring
retains its documented blocker.
[Research report](G7_RESEARCH_REPORT.md).

G0–G5 and G7 met their development gates, seven of the eight roadmap
milestones. G6 completed the internal review, public replay and
reviewer handoff under the v4 fallback. Its independent run stays
`PARTIALLY_COMPLETE / PROVISIONAL_NOT_INDEPENDENT`. The review records
the denominator and evidence provenance for each result.
[Reviewer protocol](G6_EVALUATION_READINESS.md).

## Offline research demo D0–D8

This work targets the user-authorized local English CPU demo and zero paid API
calls. Each completed milestone is committed and pushed to main, followed by
the backend workflow for that exact SHA. The final gate is 12/16 grounded
Ford/Chevron positives, 8/8 withheld controls and at least two newly supported
original routed FinRank IDs. The transfer cohort is an internal evaluation.

### D0 baseline packaging

Reviewed and published the three corpus/public-runner helpers against their
G6 hashes. Corrected the optional observer environment variable names. Added
`DEMO_REPRODUCTION.md` with setup, artifact preparation and offline commands.
Ran the locked Arelle offline suite (594 passed, three missing-corpus skips),
Ruff, configured mypy and `uv lock --check --offline`. Raw prediction and score
outputs are `data/independent-final/finrank-2025/d0-predictions.json` and
`d0-scores.json`. Their SHA-256 values are respectively
`91502da96bed448ef11a4c941ff167e131b88688caa8986754b3c9153d5d378a` and
`b2d02359cd348866e488707874e3782a3811ae0530c845e37abb15ff113a6d4b`.
Both arms reproduced zero releases, 107 unsupported and 23 abstentions on 130
IDs, with mapped-page recall counts of 6/31 and 5/31. The loopback Apple HTTP
smoke checks FY2024 revenue and FY2030 abstention. Clean-checkout verification
and exact-SHA workflow are recorded at the following milestone.

### D1 full public-cohort diagnosis

D0 commit `54ea2b6` passed the exact-SHA backend workflow
[43821704981](https://github.com/NamTV2712/filingscope/actions/runs/43821704981).
Its detached clean checkout reproduced 594 tests with three corpus skips,
both Apple HTTP cases, and the 130-case public predict/score counts. The clean
replay outputs are `.local/d0-clean/data/d0-clean-{predictions,scores}.json`.

Added a reproducible diagnostic runner, four boundary tests and
`D1_FINRANK_DIAGNOSTICS.md`. Captured 260 stable baseline rows and 62 raw-page
location interventions. Each arm kept 21 unsupported and 10 abstained cases
when all mapped pages were supplied. Native routing rejects 88 metric, 16
period and three advisory requests in each arm. Extractor errors can overlap.
The raw artifact `data/independent-final/finrank-2025/d1-diagnostics-final.json`
has SHA-256 `847d10e4c274af52bac0594223092db1dfacae8a7a76240412eb95e6b6fbe9f6`.
The diagnostic preserves unresolved causes and unavailable adaptive verifier
detail explicitly. Four focused tests and Ruff passed.

### D2 frozen transfer cohort

D1 commit `712d4e8` passed exact-SHA workflow
[43822203627](https://github.com/NamTV2712/filingscope/actions/runs/43822203627).
Prepared source-reviewed Ford/Chevron FY2024 PDFs and a 24-question internal
cohort before runtime edits. Its SHA-256 freeze is
`1ad8829b83d7858dde590e0a30e86e17c6560e46945a54f06008ac334a27950d`.
The label-free baseline used immutable D0 imports while labels were physically
outside the bundle. Each arm released zero answers on 16 answerable cases
and correctly withheld 8/8 controls. Four focused tests and Ruff passed.
`D2_TRANSFER_COHORT.md` records inputs, source hashes and reproduction commands.
`D2_TRANSFER_EXPOSURE.json` supplements the G6 exposure crosswalk. The runner
reports numeric/page agreement separately from post-prediction source review
and binds optional reviews to prediction, freeze, answer and operand cells.

### D3 filing-bound disclosure cells

D2 commit `f858f63` passed exact-SHA backend workflow
[43863397878](https://github.com/NamTV2712/filingscope/actions/runs/43863397878).
Added scoped annual revenue-table reading with subtotal checks across all
year columns, explicit units and conditional cell identity metadata. Both
architectures verified the original Devon commodity split against the filed
oil/gas/NGL rows. The oil answer is USD 9,368 million, with the public label
discrepancy retained. Raw development smoke is
`data/independent-final/finrank-2025/d3-smoke.json`. The targeted parser,
normalization, ledger and ranker tests passed. `D3_FILING_TABLE_CELLS.md`
records the source and method. Exact committed-suite results and CI are
recorded at the next milestone.

### D4 filing disclosure bounds

D3 commit `c5fd530` passed [backend CI](https://github.com/NamTV2712/filingscope/actions/runs/43863754019).
Its clean runtime checkout passed 613 tests with three missing-corpus skips.
The customer-concentration reader retains the relation, fiscal period and
sales basis in evidence. The verifier checks the cited disclosure against the
asserted relation and rejects exact percentages claimed from an upper bound.
On the original FinRank Devon top-customer question, routed research returned
the disclosed upper limit of 10% of FY2024 sales revenue, citing physical PDF
page 56. Raw public smoke results are in
`data/independent-final/finrank-2025/d4-smoke.json`.

### D5 same-period financial percentages

D4 commit `407b6aa` passed [backend CI](https://github.com/NamTV2712/filingscope/actions/runs/44977511027).
The requirement extractor assigns separate numerator and denominator metrics.
Coverage binds both to distinct cells in the same filed table and reporting
interval. The reasoner retains both ledger records and calculates a Decimal
result. The verifier recomputes from the cited cells before release.

The source-bound balance reader recognizes overprinted PDF rows, attached
footnotes and both year-column orders. It stops at total liabilities and
equity to exclude subordinate tables. On Devon's FY2024 disclosure, routed
research returned 29.79% for marketing and midstream revenue divided by
revenue from contracts with customers, using USD 4,743 million and
USD 15,919 million. It withheld the alternative total-revenue request when
the two requested cells could not be bound to that basis. Focused tests
cover a subordinate-table distractor, both cell references, zero denominator,
wrong date, incompatible currency and modified answers.

### D6 shared filing bundle runtime

D5 commit `11d0438` passed [backend CI](https://github.com/NamTV2712/filingscope/actions/runs/44978019097).
Added `--bundle` to the loopback workspace. Benchmark prediction and the
workspace assemble their graph from the same verified filing artifacts. The
loader checks PDF, page, chunk, index, vector and snapshot hashes and pins the
model revision and accession metadata. Document-only bundles work with an
empty Company Facts inventory. The runtime imports no benchmark questions or
labels. Focused tests check shared graph/HTTP output, invalid artifacts and
the independent protocol. Offline startup loaded both real filing bundles.

### D7 browser evidence links

D6 commit `b04ce34` passed [backend CI](https://github.com/NamTV2712/filingscope/actions/runs/44978110334).
The Sources view links to physical PDF pages from the active bundle and
displays accession, cell identity and a separate units declaration when
available. The Calculations view links the two numeric inputs. The customer
disclosure shows its comparator, basis and period. The loopback PDF endpoint
checks the requested document against the bundle and verifies its bytes.

Chromium exercised lookup, percentage, customer bound and evidence gap at
1440×900 and 390×844 with outside DNS disabled and the Python offline socket
guard active. It opened the cited PDF in a new tab at page 56 for all three
released answers. Local browser receipts and screenshots are under
`.local/d7-browser/`. The targeted HTTP suite also checks missing IDs and
changed PDF bytes.

### D8 release check

D7 commit `2b94646` passed [backend CI](https://github.com/NamTV2712/filingscope/actions/runs/44978415699).
The source-review fixes `5919409` and `1fa4074` passed
[backend CI](https://github.com/NamTV2712/filingscope/actions/runs/44978537513)
and [backend CI](https://github.com/NamTV2712/filingscope/actions/runs/44978774976).
The released answers were reviewed against the original PDF cells and notes.
Routed research grounded 16/16 transfer positives, withheld 8/8 controls, and
grounded two new original FinRank IDs on the 130-question slice. The 612 mixed
SEC scores and the historical and pilot comparisons had no outcome changes.
The release report binds the runtime commit, prediction and review digests,
timings and reproduction evidence. [D8 results](D8_OFFLINE_DEMO_RESULTS.md).

## FilingScope v2 checkpoint — 2026-11-22

The current product direction is a practical SEC filing Q&A demo: retrieve
filing evidence, calculate financial values deterministically, cite the source
filing and PDF page, and abstain when the evidence is missing. Groq
`openai/gpt-oss-120b` is the configured hosted model for language assistance;
local Qwen is not part of this path. The product follows the existing D8
specialist-graph and evidence-control architecture, with statement-aware dense
retrieval. PageIndex results are retained as an offline experiment and are not
part of the active demo path.

The legacy components have distinct roles. BM25, dense, lexical, RRF hybrid,
and cross-encoder reranking were compared as retrieval variants; dense remains
the broad retrieval baseline, while statement ranking supports financial
statement questions. Jev and Groq semantic observers were evaluated separately
as candidate relevance signals. The deterministic Python policy remains the
decision authority: Jev changed 0/18 policy outcomes in its live comparison,
so it is not enabled as a runtime gate. Groq GPT-OSS 120B is used for answer
writing or language conversion after the evidence path, not as the source of
financial facts or final release decisions.

### Plan status (M0–M4)

| Milestone | Status | Evidence and remaining gate |
|---|---|---|
| M0 — Inventory and reproduce | **Complete** | Reproduced all 150 FinanceBench IDs and 84/84 PDFs. Dense distinct-physical-page Recall@10 is 0.420 and All Evidence@10 is 0.373. The separate P1 chunk baseline is Recall@10 0.4167 and complete evidence pages 0.3733. |
| M1 — One end-to-end runtime | **Partial** | HTTP and CLI call the shared `answer_question` path. One English numeric case matched across browser/API and CLI and opened the cited PDF page. `demo.ps1` exists and has been syntax-checked; a clean Windows setup and launcher rerun without rebuilding valid assets are not verified yet. |
| M2 — Retrieval and evidence reading | **Partial** | The existing statement-aware dense retriever, SEC Company Facts path, table reader, financial reasoner, and verifier are active. PageIndex-only and fused retrieval were measured as experiments and did not beat dense; the demo now uses `statement`. The four user flows are not yet all verified. |
| M3 — Bilingual user experience | **Partial** | English/Vietnamese selection, Groq GPT-OSS 120B translation, dynamic filing examples, evidence cards, and refusal statuses exist. The latest internal 12-case run did not cover narrative questions and did not test all four flows in both languages. Offline completion of every AI-assisted language path is intentionally not claimed because the user excluded local Qwen. |
| M4 — Locked benchmark and handoff | **Not met** | The historical Groq 120B FinanceBench answer replay returned 69/150 answers and got 4/116 exact numeric answers (3.45%) on the A0 path. The latest internal PG/Cisco replay is 8/8 typed numeric, 2/2 calculations, 8/8 accessions, 8/8 required pages, and 4/4 correct abstentions; legacy all-number exact is 6/8 because valid calculation operands are also counted. This cohort was used during runtime work and is not independent acceptance. The planned independent two-10-K, 40-query bilingual cohort, frozen source review, clean-checkout launcher run, and final reproducible report remain open. |

The eligible status is **M0 complete, M1–M3 partial, M4 not met**. This is
progress toward a local demo release, not a production deployment or a claim
of broad FinanceBench accuracy. The earlier “SEC 120 is a blocker” wording was
wrong: the plan explicitly defers SEC 120, public hosting, training, and
multi-user production after the December demo.

### Current evaluation evidence

- The prior internal PG/Cisco score is
  `.local/acceptance-2026-dense-tree-groq-120b-v6-score.json`. The latest
  replay is documented under the 2026-11-23 checkpoint below and supersedes it
  for current code. Both are internal regression evidence, not independent
  acceptance.
- Older files under `data/acceptance-2026-v2/score-groq-120b*.json` are stale
  runs. They include a 0/8 strict-source result from before the PDF-page source
  fixes. Do not treat those as the latest score; the v6 artifact above is the
  current internal result.
- On the frozen FinanceBench 150 retrieval inputs, dense scored
  0.420/0.373 for Recall@10/All Evidence@10; PageIndex-only scored
  0.187/0.173; dense plus PageIndex scored 0.420/0.360. Company-clustered
  95% intervals for the fused-minus-dense differences include zero. Keep dense
  as the baseline. PageIndex is retained only as a historical experiment and
  is excluded from the product execution path.
- In the 2026-11-22 Groq 120B answer replay, A0 returned 69/150 answers and got
  4/116 exact numeric answers (3.45%); A1 and A2 also got 4/116. The score is
  low and must remain visible in the handoff. Strict gating reduces coverage
  further. See [FinanceBench answer results](BENCHMARK_RESULTS.md) and the
  ignored run artifact under `data/financebench/e2e_runs/`.

### Initial remaining-release checklist — historical

The checklist below predates Astra's AutoZone/PFGC cohort decision and the
later bilingual API runs. Current remaining work is tracked in
[`LUNA_IMPLEMENTATION_PLAN.md`](LUNA_IMPLEMENTATION_PLAN.md). Historical
benchmark outputs remain under `.local/m0-financebench/` and
`.local/m2-financebench/`.

## Implementation update — 2026-11-23, narrative and release checks

- Period-scoped narrative-driver questions now have explicit
  `revenue_growth_drivers` and `capital_expenditure_drivers` requirements.
  Deterministic query expansions retrieve the AutoZone FY2026 driver pages in
  the top ten candidates. Coverage records the exact source sentence, physical
  page, period, and URL. `AtomicClaimVerifier` rejects paraphrases, wrong pages,
  and wrong periods. A paraphrased Groq draft falls back to the deterministic
  source sentence.
- Actual AutoZone development run: sales-growth drivers and capex drivers were
  `VERIFIED` in English and Vietnamese, 4/4 rows. The append-only prediction
  receipt is
  `.local/release-20261220/auto-zone-narrative-groq120b.2026-11-23-r3.jsonl`,
  SHA-256 `31dcbdd6dce38e609146864bedb66e8be832d2dc9264dcefc7761e43f67731ec`.
  It recorded three answer-writer calls and four translation calls. The final
  Vietnamese capex answer used deterministic rendering after its source-bound
  evidence passed verification. This is development evidence, not independent
  acceptance.
- The benchmark Groq timeout is now 10 seconds so the provider can run within
  the 15-second FAST route budget. `ComplexityRouter` classifies driver requests
  as period-scoped single-document disclosures even when the question contains
  a percentage.
- At that checkpoint, offline checks reported **681 passed, 3 skipped**; Ruff passed; configured
  mypy passed. `scripts.run_offline_checks` passed serially and deterministic
  claim/citation evaluation returned 1.0 for disposition and claim-status
  accuracy. A concurrent invocation once hit a Windows loopback
  `ConnectionAbortedError`; the serial rerun passed.
- This checkpoint did not establish broad FinanceBench quality. The last full 60-question
  FinanceBench development candidate remains 0/39 legacy numeric exact. The
  later AutoZone API and PG/Cisco results are recorded below; independent PFGC
  acceptance and the clean-host Windows rehearsal remain open.

## Implementation checkpoint — 2026-11-23

- Working baseline: `main` at `77e170f9d32778adf5b541d24422eba6563f9202`;
  the original dirty tree was snapshotted before edits at
  `.local/pre-luna-2026-11-22/`.
- PageIndex product modules, runtime configuration, CLI flags, UI hooks and
  dedicated tests have been removed. The `statement` path remains the default;
  `dense` is a genuine control without `FinancialStatementRanker`.
- Fixed the Walmart January fiscal-year header regression and OCR-split 3M
  statement titles (`Incom e`, `Shee t`, `Flow s`). The latter restored FY2018
  statement evidence from the already-pinned FinanceBench PDF corpus.
- The FinanceBench `development` replay ran with Groq
  `openai/gpt-oss-120b`. The frozen baseline was 6/60 `VERIFIED`, 12/60
  `ABSTAIN`, 42/60 `UNSUPPORTED`, 0/39 legacy numeric exact and 0.050 final
  source gold-page recall. The latest candidate is 10/60 `VERIFIED`, 17/60
  `ABSTAIN`, 33/60 `UNSUPPORTED`, 0/39 numeric exact and 0.058 source page
  recall. This is a public replay, not a blinded answer-quality judgment; no
  quality improvement is claimed. Prediction and score receipts are in the
  ignored `.local/release-20261220/` directory.
- The UI/API now preserves localized Vietnamese abstentions. Product runtime
  imports Groq translation and shared language detection without importing the
  experimental local-Qwen modules. Qwen setup/evaluation files remain outside
  the launcher and product runtime.
- PDF provenance fields now preserve both 10-K accession/URL and linked PDF
  accession/URL in the independent corpus metadata. SEC acquisition requires
  the configured contact-bearing `SEC_USER_AGENT`.
- La-Z-Boy's SEC PDF was parsed on physical pages 39, 41 and 42 after adding
  bounded support for unambiguous `M/D/YYYY` statement headers. Its examples
  were exposed in the planning handoff, so it is no longer the final cohort.
  Hawkins' 80-page ARS PDF matches its pinned SHA-256 but classifies zero
  financial statement pages. GPT-6.2 Astra decided to replace Hawkins rather
  than add OCR.
- AutoZone FY2026 (CIK 866787) is the development source and Performance Food
  Group FY2026 (CIK 1618673) is the final candidate. Campbell's disclosures
  were used in code and tests, so Campbell's is retired from independent final
  evaluation. Both selected issuers are absent from the 70-issuer exposure
  draft, which still needs reviewer verification.
- Label-free, indexed workspaces are available at
  `.local/release-20261220/acceptance/auto-zone-development-v6` and
  `.local/release-20261220/acceptance/pfgc-final-indexed-v1`. The PFGC PDF
  digest is
  `c8fbfeef5da14f5a9857eeb13be360faedf77a4cba4177c1c48d4edd5b047d57`.
  Their receipts bind source, corpus, index and Company Facts hashes. Neither
  workspace contains QA questions or labels.
- The earlier full-suite status after slash-date and benchmark-fingerprint
  additions was 666 passed, 3 skipped. A fresh post-change run and remaining
  work are recorded below.

## Regression and scorer follow-up — 2026-11-23

- A fresh, label-free PG/Cisco FY2026 replay used `statement`, Groq
  `openai/gpt-oss-120b`, and one prediction worker. Its immutable receipt is
  `.local/release-20261220/regression/pg-cisco-groq120b-2026-11-23-r5.jsonl`,
  SHA-256
  `3d15547c4a5beda5582d4224c501f83320fb4ded47055574f60cb982931b83c1`.
  The separate score is
  `.local/release-20261220/regression/pg-cisco-groq120b-score-2026-11-23-r5.json`.
- Score: **8/8 typed numeric values**, **2/2 calculations** with both operand
  cells, same-period units and formula, **8/8 filing accessions**, **8/8
  required physical pages**, and **4/4 correct abstentions**. Coverage is
  8/12. p50/p95 was 65.636/2,518.965 ms. Groq made six translation calls,
  zero answer-generation calls, and the reported translation estimate was
  $0.00127455. This is a regression cohort, not independent acceptance.
- The legacy all-number exact metric is **6/8** because percentage answers
  include the two correct operands as well as the percentage result. The
  scorer now reports legacy exact, typed numeric value, and calculation
  accuracy separately, and checks calculation input values against labeled
  source rows. It accepts v2 benchmark receipts only after validating each
  answer checksum and the final completion marker; legacy v1 receipts remain
  readable. Labels were exposed only to the separate scoring process.
- The Cisco Vietnamese percentage question had been translated as “how much
  percent of”, which the parser treated as two independent lookups. The
  percentage parser now binds that wording to numerator and denominator, and
  the regression test covers the translated phrasing. Earlier partial runs
  also showed Groq using all 512 translation tokens for reasoning and returning
  no final text. The translator limit is now 2,048 tokens; the complete r5
  run localized the multi-line calculation answer successfully.
- Fresh verification: **690 passed, 3 skipped**; Ruff passed; configured
  mypy passed; `scripts.run_offline_checks` passed with deterministic claim
  and citation accuracy both 1.0. The three skips are missing local
  companion/raw AAPL and MSFT fixtures.
- This does not change the 0/39 legacy numeric exact result on the latest
  60-question FinanceBench development candidate or establish broad quality.
  Independent acceptance, the four bilingual UI flows, clean Windows setup,
  and release rehearsal remain open.
- A fresh post-commit FinanceBench `development` replay used the label-free
  workspace at
  `.local/release-20261220/financebench-groq120b-2026-11-23/`. The prediction
  receipt SHA-256 is
  `ccb43706ea3ab4dc47a80fc310f80e5f6f0948f7e50c001ace33a2a819a34485`; its
  source fingerprint points to commit `ae93a33`. Results were unchanged from
  the prior development candidate: 60/60 complete, 10 `VERIFIED`, 17
  `ABSTAIN`, 33 `UNSUPPORTED`, and **0/39 legacy numeric exact**. Final source
  gold-page recall was 0.0583 and only three cases retrieved all annotated
  evidence pages. There was one Groq answer-writer call and no translation
  calls.
- Failure funnel for the 33 `UNSUPPORTED` cases: 25
  `metric_not_recognized`, six `operation_missing_required_period_scope`, and
  two `percentage_requires_one_entity_and_period`. Each exited before a
  worker search. The ten `VERIFIED` outputs also failed FinanceBench answer
  scoring: two narrative outputs returned adjacent revenue facts instead of
  the requested explanation, and all eight numeric outputs missed the gold
  exact value. Examples include amount answers in base USD when the question
  requested millions/billions, EBITDA answers omitting depreciation and
  amortization, and a dividend outflow with the wrong sign convention. This
  broad-coverage work is paused for an architecture/scope decision; see
  [Astra handoff](ASTRA_HANDOFF_2026-11-23.md).

## Cohort and scoring update — 2026-11-23

- AutoZone development ran 20/20 bilingual questions against the indexed v6
  workspace with `statement` and Groq `openai/gpt-oss-120b`. The immutable
  prediction receipt SHA-256 is
  `cede13d7fdf8f04491d5e1e13abf369c80addad13376ee30c083e677c20efbf0`.
  Runtime dispositions were 14 `VERIFIED`, 2 `ABSTAIN`, and 4
  `UNSUPPORTED`. Groq made four answer calls and 17 translation calls.
- The provisional development scorer reports 10/10 typed numeric values,
  10/10 filing accessions, 14/14 cited evidence pages, 8/10 strict numeric
  answers with correct physical pages, 2/4 calculations, and 6/6 correct
  negative dispositions. Four narrative answers await blinded claim review.
  Exact numeric match is 6/10 under the legacy all-number metric. These are
  development results from implementation-authored labels, not independent
  acceptance.
- The scoring code now handles financial operands stated in thousands and
  leaves narrative correctness pending review rather than counting it as a
  pass or failure. Full verification is 702 passed and 3 skipped; Ruff and
  configured mypy pass.
- T3 source and indexed workspaces are prepared. The reviewer exposure
  crosswalk, frozen PFGC questions/gold/rubric, final scoring and clean Windows
  rehearsal remain open.

## T6 application smoke — 2026-11-23

- The AutoZone loopback API completed eight bilingual development flows:
  financial lookup, percentage calculation with both operands, narrative
  disclosure and unsupported-period abstention. All eight ended with a
  terminal `result`; six positive rows were `VERIFIED` and the two negative
  questions were `ABSTAIN`. The API used Groq `openai/gpt-oss-120b` and the
  `statement` policy. Receipt:
  `.local/release-20261220/regression/auto-zone-http-flow-smoke-2026-11-23.json`,
  SHA-256 `745a3d8674ac07ef4c4c09ce9f33a3fb728a0e608495aa909c03932f6a41a3ae`.
- Static UI and workspace checks returned HTTP 200 for `/`, `/research.css`,
  `/research.js`, and `/api/workspace`. The PDF endpoint returned the pinned
  AutoZone PDF bytes. Corrected probe:
  `.local/release-20261220/regression/auto-zone-http-ui-smoke-2026-11-23-v2.json`,
  SHA-256 `6b4058fcf9600d0b08420629e362ad95bce8c986697867da30ac842cc0323cea`.
  The earlier `contains_app_root: false` was a probe-selector error: the page
  uses `research-form`, not `app`.
- API and CLI dispositions matched 8/8. Answer text was byte-identical for
  6/8; the two Vietnamese differences were minor translation wording and
  whitespace, with numeric content unchanged. This is a parity diagnostic,
  not blinded language-quality review. Receipt:
  `.local/release-20261220/regression/auto-zone-api-cli-parity-2026-11-23.json`,
  SHA-256 `f9c939390cebd3b5f623aa65f2c681166b4d1bfe8e4d1c38d23157635dd459d6`.
- `demo.ps1` started successfully on this Windows worktree and loaded the
  existing PG/Cisco internal regression bundle. `/api/workspace` reported two
  documents and Groq 120B. Receipt:
  `.local/release-20261220/regression/demo-launcher-startup-smoke-2026-11-23.json`,
  SHA-256 `e6679da667404acda81d401cea683e268301b87867af40173802034b6ceb91a6`.
  This verifies a warm local launcher startup only; no browser-driven UI
  interaction or clean-checkout installation was run.
- PFGC remains the selected final candidate, with no final predictions or
  score. Do not run the one-time final Groq prediction until the independent
  reviewer verifies exposure and freezes the 10 bilingual intents, gold and
  rubric. The 70-issuer exposure inventory is still a draft.
- The indexed PFGC final runtime bundle also loaded successfully in
  load-only mode. UI, static assets and workspace endpoints returned HTTP 200;
  the workspace contained PFGC plus the PG/Cisco distractors. No answer request
  was sent, no provider run was enabled, and no question/label/gold/rubric files
  were present. Receipt:
  `.local/release-20261220/regression/pfgc-final-load-only-smoke-2026-11-23.json`,
  SHA-256 `98f822b484dd995f7d09030c96f7db72b743b73569515567ca0a6658a8ba2c89`.

## Implementation commits and current checks — 2026-11-23

- `ccdbff3` binds released claims and operands to filing provenance and checks
  table, page and accession metadata.
- `6189259` shares the bilingual `answer_question` path across the UI/API and
  CLI, adds the Windows launcher, and keeps the SEC runtime Company Facts
  reader outside evaluation imports.
- `1b0dfc9` adds a label-free FinanceBench runtime workspace and typed scoring
  support. `8d764be` pins the pypdf crypto extra required by encrypted PDFs.
- At this code checkpoint, after the launcher ran `uv sync --locked`, the
  full suite passed **699 tests with 6 skips**. The skips are three optional Inline XBRL tests
  without `arelle`, one local same-document corpus fixture, and two raw AAPL /
  MSFT PDF fixtures. Ruff and configured mypy passed. The offline-check script
  passed with deterministic `disposition_accuracy=1.0` and
  `claim_status_accuracy=1.0`.
- No local Qwen model was installed or invoked. Its untracked experiment files,
  the retrieval comparison helper and temporary page images remain outside the
  committed runtime. `main` has no modified tracked files; local commits have
  not been pushed.
- Remaining release gates are reviewer sign-off and frozen PFGC QA, the one
  final Groq answer run and score, browser-driven interaction checks, and a
  clean-host Windows install/restart rehearsal.

## Cisco narrative regression and clean-worktree smoke — 2026-11-23

- The Cisco FY2026 PDF uses “managed on a geographic basis in the following
  three geographic segments” and wraps that sentence across blank lines.
  `filing_disclosures.py` now recognizes the filing's actual wording and keeps
  the complete names. The segment parser joins sentence line-wraps while
  preserving the existing `We operate as` boundary. The UI uses the supported
  Cisco disclosure as its narrative example when Cisco is in the workspace.
- Commits on `main`: `d8dc168` adds geographic disclosures and updates the
  example; `4efd917` matches the actual Cisco filing phrase; `3e98e4a` handles
  PDF line wraps. The Cisco fixture uses the source sentence at zero-based PDF
  page 79. Regression coverage rejects the wrong segment count and injected
  instructions.
- Final verification: **701 passed, 6 skipped**; Ruff and configured mypy
  passed. `scripts.run_offline_checks` passed with deterministic disposition
  and claim-status accuracy both 1.0. The six skips are the three optional
  Inline XBRL tests without `arelle`, one unavailable same-document fixture,
  and two unavailable raw AAPL/MSFT PDFs.
- A detached clean worktree at `3e98e4a` loaded the existing PG/Cisco internal
  bundle and served the UI/API. Static routes and `/api/workspace` returned
  HTTP 200. Three English HTTP regression requests produced the expected
  dispositions: geographic disclosure `VERIFIED` with source page 80 in the
  one-based API, FY2026 total assets `VERIFIED`, and FY2030 total assets
  `ABSTAIN`. Receipt:
  `.local/release-20261220/regression/clean-checkout-pg-cisco-targeted-http-2026-11-23-3e98e4a.json`,
  SHA-256 `401ed21b45a9028446d4f80b938486b2aeb4bcece8d12d8229b8d598d274c8b8`.
  This is an exposed-cohort, provider-disabled smoke, not acceptance scoring.
- A first cold `demo.ps1` run on the clean worktree downloaded and indexed the
  existing starter bundle. The final HTTP smoke reused that index and did not
  call Groq because that detached clean worktree had no exported `GROQ_API_KEY`
  or local `.env`. The main worktree had a configured `.env`; later AutoZone
  and PG/Cisco Groq runs are recorded in the T6 updates below. Results remain
  development or regression evidence, not independent acceptance.
- PFGC final inputs remain untouched by prediction or scoring. The independent
  reviewer must still sign off the exposure audit and freeze 10 bilingual
  intents, gold and rubric before the one-time Groq run. Browser-driven UI
  interaction, clean-host rehearsal, final score and final release decision
  remain open.

## Exposure preflight update — 2026-11-23

- The previous G6 draft omitted the current AutoZone development inventory and
  PG/Cisco FY2026 runtime inventories. `prepare_g6_exposure` now accepts
  additional local label-free inventories, records their hashes and filing
  ceilings, and checks whether a supplied final-candidate CIK is already in
  the exposed memberships. It also tolerates legacy FinRank rows that omit the
  optional PDF provenance fields.
- Two offline runs added the AutoZone development workspace and PG/Cisco
  regression workspace, reproduced the same output, and reported **72 issuer
  CIKs / 94 document IDs**. PFGC CIK `1618673` was absent from the memberships.
  Draft SHA-256:
  `d8dbd77e1fa2a3e3a679ca27145c7eb37128c71e604f6371664e3ef8a5eebf83`;
  report SHA-256:
  `8c0e8488f9b76580e7f945bb8b0bb1b2c5e4ae863ee2ec675510a933ed47b0d1`.
  The crosswalk remains `DRAFT_FOR_REVIEWER_VERIFICATION`.
- Commits: `265cf51` fixes backward-compatible filing inventory loading;
  `e35d005` adds the current local runtime cohorts and final-candidate check.
  The focused exposure tests passed 4/4. Full verification passed **703 tests,
  6 skipped**, Ruff and configured mypy; `scripts.run_offline_checks` passed
  with deterministic disposition and claim-status accuracy both 1.0.
- No PFGC QA questions, gold, rubric, predictions or scores were loaded or
  created. Independent reviewer sign-off, sealed prediction and scoring remain
  the next acceptance steps.

## Local serving boundary and Cisco percentage regression — 2026-11-23

- Audited the actual UI/API entry path. `scripts.run_local_research` uses the
  standard-library `ThreadingHTTPServer`, binds only to `127.0.0.1`, calls the
  synchronous shared `answer_question`, and admits one active research request.
  A second overlapping request returns HTTP 409. No FastAPI app/import or
  declared FastAPI dependency exists in the active runtime. This is a local,
  single-user demo boundary; it is not a production FastAPI deployment.
- The earlier Groq HTTP diagnostic completed **8/8 terminal `result` events**
  but matched the expected status on only **3/8** cases. This measures answer
  outcomes, not provider transport or production serving. The receipt SHA-256 is
  `6bd604fceb8cbb147ecda15a8f2035198fdaa0b3694af6f9e4eee13cd9e4489b`.
  The exploratory run forced `research` mode for every case; its receipt does
  not preserve the per-case mode, so it is not mode-parity evidence.
- Traced the Cisco `FY2026` percentage abstention to missing table identity:
  the two cells were found, but `table_title` was attached only when the query
  named a statement date. `src/agent/specialists.py` now scopes percentage
  operands on instant metrics to an accession-matching SEC filing and preserves
  the consolidated table title. Commit `f1e447d` adds the code and regression
  test. The deterministic Cisco bundle run now returns `VERIFIED`, 5.57%, for
  both `auto` and `research`, with both operands bound to the same accession
  and statement. Receipt SHA-256:
  `e624b439a28f34efa59b33113c89e170c71e36d5ea63eb47f0be8b82312a9256`.
- Serving diagnostic receipt:
  `.local/release-20261220/regression/local-serving-diagnostic-2026-11-23-f1e447d.json`,
  SHA-256 `3b4ba07829e48f6b5e18e7b6d4b387b7706b410e52863b8f8577738e5fde061e`.
- Verification after the fix: **704 passed, 6 skipped**; Ruff, mypy, and
  `scripts.run_offline_checks` passed, with deterministic disposition and claim
  accuracy both 1.0. One initial full-suite run saw an intermittent Windows
  loopback `WinError 10053`; the test passed alone and the subsequent full and
  offline runs passed. Keep this socket flake visible in T6 tracking.
- The diagnostic did not score PFGC or read final QA labels. Independent
  reviewer sign-off and the one-time final prediction remain open.

## NDJSON runtime-timeout handling — 2026-11-23

- The loopback handler previously treated every `TimeoutError` from the
  request body through `answer_question` as a disconnected client, returning
  without a terminal event. It now marks socket-write disconnects separately;
  a timeout or connection error from the research runtime emits the existing
  typed NDJSON `error` event. No provider call is needed for this regression.
- `tests/test_local_research.py::test_runtime_timeout_emits_terminal_ndjson_error`
  injects a runtime `TimeoutError` and asserts exactly one terminal `error`.
  The focused local server suite passed **7/7**.
- Verification after this T6 change: **705 passed, 6 skipped**; Ruff, mypy,
  and `scripts.run_offline_checks` passed. Deterministic disposition and claim
  accuracy remained 1.0. Client-disconnect verification, Windows lifecycle
  checks, and the clean-host rehearsal remain open.

## Sequential local API smoke — 2026-11-23

- Sent 30 sequential English requests through the loopback endpoint against the
  exposed PG/Cisco regression workspace: 10 lookups, 10 percentages, 5
  narrative disclosures, and 5 unsupported-period controls. All **30/30**
  ended with one terminal `result` and the expected status (25 `VERIFIED`,
  5 `ABSTAIN`). There were no provider or translation calls.
- Warm end-to-end HTTP p50/p95 latency in milliseconds: lookup **32.9/80.1**,
  percentage **331.2/380.6**, narrative **230.5/252.2**, unsupported **130.3/136.4**.
  Receipt:
  `.local/release-20261220/regression/local-api-30-request-smoke-2026-11-23-307ce2d.json`,
  SHA-256 `670a1e161971c5b9b2cae812baa842930bb0df9bd08d24b5985de4a3c9fc1aa6`.
- This closes only the sequential local API smoke slice. It is not a FastAPI
  production-load test or independent acceptance. PFGC remained untouched;
  clean-host installation, warm restart, browser interaction, and interrupted
  update/restore remain open.

## AutoZone development r5 and calculation-score correction — 2026-11-23

- Replayed the frozen 20-row AutoZone development set against the indexed v6
  workspace with `statement` and Groq `openai/gpt-oss-120b`. Prediction
  receipt:
  `.local/release-20261220/regression/auto-zone-development-groq120b-2026-11-23-r5.jsonl`,
  SHA-256
  `2295153f358cd6a80cf330f29b57b7313435cfa4691fc3cac7c2d61de66fb9f6`.
  It records 14 `VERIFIED`, two `ABSTAIN`, and four `UNSUPPORTED` outcomes.
- The first score exposed a scorer defect: `_calculation_correct` handled
  same-period `percentage` only, so it marked both correct FY2025-to-FY2026
  growth answers as incorrect. The runtime emits operation `growth`, binds
  prior and current operands separately, and records formula
  `(later - earlier) / earlier * 100`. The scorer now recomputes the Decimal
  result with half-up rounding and verifies each source ID, value, metric or
  row, scale, page, and period. Regression tests cover a correct growth result,
  swapped operands, a wrong period end, and a wrong value.
- Rescoring with the corrected scorer produced
  `.local/release-20261220/regression/auto-zone-development-groq120b-2026-11-23-r5-score-v3.json`,
  SHA-256
  `0598d1e094c4a18e9db39dbc8fc56ed2ec5c919609b3115609614ab293daee38`.
  Results: 14/20 coverage; **10/10 typed numeric**, **10/10 numeric plus
  filing**, **10/10 strict numeric with physical-page citations**, **4/4
  calculations**, **14/14 cited evidence pages**, and **6/6 correct negative
  dispositions**. Legacy all-number exact remains **6/10** because calculation
  answers include their two operand values. Four released narrative answers
  remain pending blinded claim review; they are not included as judged passes.
- Median/p95 latency was 561.85/2,874.423 ms. Groq made four answer-writer and
  17 translation calls; estimated combined cost was $0.00460665. This run used
  the model but did not need a writer call for deterministic financial answers.
  The AutoZone labels were authored during runtime work, remain provisional,
  and do not establish independent acceptance or a product-quality gain.
- Scorer tests passed **10/10**, the full suite passed **707 tests with 6
  skips**, Ruff and configured mypy passed, and `scripts.run_offline_checks`
  passed with deterministic disposition and claim/citation accuracy both
  1.0. The six skips are three optional Inline XBRL tests without `arelle`,
  one missing local same-document corpus, and two missing raw AAPL/MSFT
  fixtures.
- PFGC's indexed label-free runtime derivative is already present at
  `.local/release-20261220/acceptance/pfgc-final-indexed-v1`. Its source and
  Company Facts hashes match the staged `pfgc-final-v1` inputs, and a load-only
  smoke passed. No PFGC questions, labels, predictions, or scores were read or
  produced. The independent review and final QA freeze remain open.

## Client-disconnect recovery — 2026-11-23

- Added `test_progress_disconnect_releases_request_slot`. It injects a socket
  reset at the progress write, confirms the disconnected request stops without
  a terminal write, then sends another request through the same server and
  receives a normal terminal `result`. This covers the client-disconnect path
  separately from runtime timeouts.
- The full suite passed **708 tests with 6 skips**; Ruff and configured mypy
  passed. The T6 client-disconnect check is complete. Lifecycle/rollback,
  clean-host setup, and a browser-driven rehearsal remain open.

## Windows operator runbook — 2026-11-23

- Added `docs/OPERATOR_RUNBOOK.md` and linked it from the README and historical
  local-workspace guide. It records the actual `demo.ps1` starter cohort,
  prerequisites, startup/restart, loopback and one-request limits, typed
  errors, bundle hash recovery and the PFGC reviewer gate.
- It documents current constraints accurately: `demo.ps1` still selects the
  internal PG/Cisco bundle without a bundle-path parameter, and the clean-host
  install, interrupted update/restore and browser-driven acceptance run remain
  open. No runtime behavior changed in this documentation slice.
- The bundle promotion/rollback decision was handed to Astra and is now
  resolved; the implementation and remaining release rehearsal are recorded
  below and in the [lifecycle handoff](ASTRA_HANDOFF_BUNDLE_LIFECYCLE_2026-11-23.md).

## Atomic Windows demo bundle lifecycle — 2026-11-23

- Implemented the resolved lifecycle decision in `src/runtime/demo_bundle.py`
  and the prepare/rollback CLI commands. The supported UI runtime allowlists
  only the exact label-free PG/Cisco FY2026 filings. A renamed PFGC bundle is
  rejected before runtime loading. The publisher copies only the runtime
  files; question, label, score and freeze files remain outside the generation.
- Each immutable generation ID fingerprints both the corpus and its runtime
  payload. This permits a rebuilt index for unchanged filings to receive a new
  generation ID and prevents an older same-corpus index from being silently
  reused. The offline `load_filing_runtime` validation completes before
  activation. A same-volume JSON pointer atomically records current and
  previous generations; cross-process promotion and rollback are serialized.
  The server resolves the pointer once at startup and requires restart after a
  switch.
- `demo.ps1` starts from `.local/filingscope/active.json`, prepares the starter
  runtime generation on first use, and supports `-Rollback`. The operator
  runbook now documents first launch, publish, restart, rollback and the PFGC
  boundary. Historical FinRank/Devon UI instructions are marked as superseded.
- Added 15 lifecycle tests covering the issuer allowlist, QA stripping, receipt
  and payload hashes, renamed final-cohort rejection, path safety, interrupted
  pointer writes, rollback, concurrent publishers, changed-index generations
  staging cleanup, nested QA files and PageIndex paths. Targeted demo/server
  tests passed **24/24**. The full suite passed **724 tests, 6 skipped**. The
  six skips are three optional
  Inline XBRL tests without `arelle`, one unavailable same-document fixture,
  and two unavailable raw AAPL/MSFT PDFs. Ruff and configured mypy passed;
  `scripts.run_offline_checks` passed with disposition and claim-status
  accuracy both **1.0**. PowerShell AST parsing reports `demo.ps1` syntax valid.
- Rebuilt the active pointer against the real PG/Cisco source and loaded the
  new payload-fingerprinted generation through the actual HTTP server. The
  workspace endpoint returned exactly two documents, PG and Cisco, with
  `statement`; no answer request or Groq call was made. Generation:
  `pgcisco-c355de5f-0f4a5ab04ef813bd`; corpus SHA-256
  `5131620ea698e7521b4a537fba927470860de58cf7f84272570613d71360cf23`; runtime
  receipt SHA-256
  `c68f44dd719518543a3c78defd0710dfb60e124b2a1f1f0410e168bf530e0d5b`. The
  previous generation remains available for rollback. No PFGC QA, predictions
  or scores were read or produced.
- Remaining gates: clean-host Windows install/restart and browser-driven
  bilingual flows; independent reviewer sign-off and frozen PFGC QA; the
  one-time final benchmark run. See the [Astra lifecycle resolution](ASTRA_HANDOFF_BUNDLE_LIFECYCLE_2026-11-23.md).

## Clean-checkout rehearsal and Astra decision request — 2026-11-23

- Created a detached worktree at `ed211bf` and ran
  `uv sync --locked --python 3.12`. It created a new venv and installed 94
  packages. With the already cached Nomic model/tokenizer and the existing
  label-free PG/Cisco generation copied into the worktree, `demo.ps1` cold
  start and warm restart succeeded. This is a clean-checkout rehearsal on the
  same Windows host, not a cold-network or clean-host acceptance run.
- `/api/workspace` returned the expected two PG/Cisco documents and
  `statement` policy. `demo.ps1 -Rollback` reactivated the prior generation
  `pgcisco-c355de5ff404a5fd`; the server loaded it. The prepare command
  re-promoted `pgcisco-c355de5f-0f4a5ab04ef813bd`. No answer was sent during
  those startup, restart, rollback, or promotion checks.
- A subsequent live API smoke attempt stopped at the client harness: it did
  not capture a terminal NDJSON event for the first lookup and produced no
  receipt or score. Treat the attempt as inconclusive; do not count a bilingual
  flow. The local server was stopped. No PFGC final question, label, prediction
  or score was used.
- The user clarified that Hybrid Search and Reranker should be prioritized to
  improve accuracy. T5 is now marked **Astra decision requested**, rather than
  simply deferred. The old P1 retrieval-only numbers favor Dense, while the
  planned FTS5 challenger has not been measured on D8 grounded answers. See
  [`ASTRA_REVIEW_REQUEST_HYBRID_AND_FINAL_FREEZE_2026-11-23.md`](ASTRA_REVIEW_REQUEST_HYBRID_AND_FINAL_FREEZE_2026-11-23.md)
  for metrics, the proposed paired experiment, promotion criteria and decision
  questions.
- The independent PFGC gate is separate: reviewer verification of exposure,
  then a hash-frozen set of 10 bilingual intents, gold and rubric, before one
  final prediction run. This review is not complete.

## Astra retrieval decision and D8 Hybrid / Cross-Encoder result — 2026-11-23

- Astra approved the bounded FTS5 challenger while retaining `statement` as
  the runtime default (`7a9ad53`). Commits `dda8306`, `78889a9`, `1824213`,
  and `184340e` add the FTS5 sidecar, Hybrid and Cross-Encoder evaluation
  policies, a label-separated D8 ablation runner, call-level latency reporting,
  and separate `retrieval_called` scoring. Graphify developer tooling was
  added separately in `de97b6d`; it does not enter the product runtime.
- On 60 FinanceBench development questions, 33 were `UNSUPPORTED` and made
  no retrieval calls. The other 27 questions produced 31 retrieval calls.
  On the retrieval-called slice, `statement` led with Recall@10 **0.6852**,
  AllEvidence@10 **0.6667**, MRR **0.5571**, and nDCG@10 **0.5636**. Hybrid
  scored **0.6481 / 0.6296 / 0.5227 / 0.5243**. Hybrid plus the pinned
  MiniLM Cross-Encoder scored **0.6296 / 0.5926 / 0.4639 / 0.4650**.
  All arms had equal Recall@100 **0.9259** on called questions, so the
  experiment found no candidate-recall gain at the measured depth.
- Retrieval-call p95 was **187 ms** for `statement`, **198 ms** for Hybrid,
  and **1,951 ms** for Hybrid plus Cross-Encoder. Ten-thousand-resample
  issuer-cluster paired comparisons found negative MRR and nDCG deltas for
  both Hybrid and Cross-Encoder variants. No arm advanced to validation and
  none was promoted. The Cross-Encoder runs are diagnostic only because the
  plan's additional-gold-candidate precondition was not met.
- This is retrieval-only evidence. The latest separate D8 answer-level
  FinanceBench development receipt remains **0/39 legacy numeric exact** and
  **0/8** among released numeric answers. It has not been rerun per retrieval
  policy. The analysis and artifact hashes are in
  [D8 Hybrid retrieval results](D8_HYBRID_RETRIEVAL_RESULTS_2026-11-23.md).
- The new scorer distinguishes end-to-end retrieval coverage (all 60, where
  unsupported routing counts as no evidence) from ranking quality conditional
  on actual retrieval calls. This distinction is retained for later paired
  evaluations. The scorer tests passed **5/5**, Ruff passed, configured mypy
  passed, and Graphify was refreshed without semantic/model calls.
- The earlier “Astra decision requested” status above is superseded: the
  bounded D8 experiment is complete for development, with `statement`
  retained. Next product-quality work is the route/requirement loss in T4.
  Hybrid and Cross-Encoder validation remains closed unless a new development
  experiment meets its evidence and answer-level promotion gates. PFGC final
  remains sealed pending reviewer freeze of the 10 bilingual intents, gold,
  and rubric. Clean-host Windows acceptance is also still open.

## Astra handoff: Hybrid, reranker, route, and answer failure attribution — 2026-11-23

- Created
  [ASTRA_REVIEW_HYBRID_RERANK_DIAGNOSIS_2026-11-23.md](ASTRA_REVIEW_HYBRID_RERANK_DIAGNOSIS_2026-11-23.md)
  as a complete English decision package. It records source and receipt
  fingerprints, D8 metrics, confidence intervals, case-level examples, and
  explicit decisions requested from Astra.
- JEV is not in the D8 route or retrieval path. The rule-based router produced
  identical decisions for all five arms: FAST 22, RESEARCH 5, UNSUPPORTED 33.
  Those 33 no-call cases reduce absolute coverage but cannot explain pairwise
  Hybrid or reranker differences. Their reason codes were 25
  metric_not_recognized, six operation_missing_required_period_scope, and
  two percentage_requires_one_entity_and_period.
- In the 31 retrieval task calls, statement and statement_rerank retained
  identical candidate sets; hybrid_statement and
  hybrid_statement_rerank did too. The Cross-Encoder changed ordering on
  30/31 calls. It lowered MRR in both comparisons on the 27 called questions.
  For Amcor FY2020 net receivables, the exact balance-sheet page moved from rank
  one to rank five, while its Cross-Encoder score was -3.0096.
- Additional baseline gap: the statement row ranker had at least one
  nonzero-priority candidate in only 15/31 task calls. In the Amcor example,
  the parser recognized the balance sheet but omitted Trade receivables, net
  from parsed rows, so the exact evidence page received priority zero.
- The D8 answer-level Groq 120B receipt remains at 0/39 legacy numeric exact
  and 0/8 among released numeric answers. The handoff details all eight
  VERIFIED failures: five unit/scale or sign defects and three incomplete
  EBITDA operations. No answer-level comparison by retrieval policy has been
  run.
- Evidence and likely explanations are clearly separated in the report. The
  current FTS5 fusion and Cross-Encoder stay evaluation-only; statement
  remains the release default until Astra decides sequencing and a candidate
  passes the paired validation and answer-level gates. PFGC final data remains
  sealed.

## FinanceBench answer-scale and scoring follow-up — 2026-11-23

- Commit `5f782ec` records explicit requested thousand/million/billion scales
  in `QuestionRequirements` and formats deterministic financial facts and
  absolute differences in the requested display scale. A Netflix FY2017 smoke
  now returns `USD 5,466.312 million` from the filing row `5,466,312` in
  thousands. This is one regression smoke, not a quality claim.
- Commit `0f83094` fixes `score-public` comparing one-based public PDF page
  numbers with zero-based FinanceBench gold page indices. The same 60-question
  prediction file changed average final-source page recall from 0.0583 to
  0.2750 and full gold-page coverage from 3/60 to 16/60. The scorer now emits
  schema v2 or later; old v1 page scores are invalid.
- Commit `4eec431` adds `requested_unit_numeric_exact` without changing legacy
  numeric exact. On the fresh FinanceBench development run the legacy metric
  remains 0/39 overall and 0/8 for released numeric answers; requested-unit
  numeric exact is 2/39 and 2/8. The new metric is deterministic and not a
  blinded quality judgment. The Costco FY2021 and Nike FY2019 numeric outputs
  match gold in requested display units; Netflix FY2017 differs from public
  gold by 0.312 million and remains unmatched.
- The fresh run produced 10 `VERIFIED`, 17 `ABSTAIN`, and 33 `UNSUPPORTED`
  cases. Answer coverage is 10/60. It used `statement` and Groq
  `openai/gpt-oss-120b`, with one provider call. No PFGC final questions,
  labels, predictions or scores were accessed.
- The cold smoke exposed an embedding provenance gap: the pinned Nomic
  model/config revision references custom code from `nomic-ai/nomic-bert-2048`,
  but `Embedder` passes `trust_remote_code=True` without a separate
  `code_revision`. The current cache resolved external code commit
  `7710840340a098cfb869c4f65e87cf2b1b70caca`. The first load also downloaded
  about 547 MB of weights. Pinning the code revision and adding its hashes to
  manifests requires a decision on whether the frozen vectors share the same
  historical code.
- Validation after these changes: tracked Python tests **737 passed, 6
  skipped**; `scripts.run_offline_checks` **743 passed, 6 skipped** with
  deterministic claim/citation metrics **1.0 / 1.0**; Ruff and configured
  mypy passed. Graphify was refreshed. A clean-host Windows rehearsal remains
  open.
- The full English decision package is
  [ASTRA_REVIEW_FOLLOWUP_2026-11-23.md](ASTRA_REVIEW_FOLLOWUP_2026-11-23.md).
  The `statement` default remains; Hybrid and Cross-Encoder answer-level arms
  had not yet been evaluated at the time of this entry. The paired post-fix
  answer-level run is recorded below. PFGC remains sealed pending reviewer freeze.

## Post-fix answer-level Hybrid / Cross-Encoder replay — 2026-11-24

- Paired D8 answer-policy runs are complete on the same 60-question
  FinanceBench development split for `dense`, `statement`, `hybrid_statement`,
  `statement_rerank`, and `hybrid_statement_rerank`, using Groq
  `openai/gpt-oss-120b`. The current code revision is `891f4e6` and all five
  receipts share the same source fingerprint, question hash, and runtime
  workspace hash.
- The first answer-level comparison found a verified but nonresponsive answer:
  the question asked for the Pfizer geographic region with the largest
  revenue decline, while four policies returned the consolidated Pfizer
  decline. The verifier checked the extracted numeric requirements but the
  parser had dropped the geographic dimension. Commit `891f4e6` extends the
  existing geographic-scope guard. The shared-runtime smoke now returns
  `UNSUPPORTED` before retrieval with zero provider calls. The geography
  feature itself remains unimplemented.
- After the fix, all policies produce 9 `VERIFIED`, 17 `ABSTAIN`, and 34
  `UNSUPPORTED` cases. Denominator breakdown (verified identical per case across
  all five arms in `paired-answer-policy-analysis-v3.json` and `v4.json`):
  **60 total** (11 clusters), **26 route-eligible** (`route != UNSUPPORTED`, 11
  clusters, including 8 direct-tool-only `DIRECT_TABLE` cases), and **18
  retriever-invoked** (`usage.retrieval_calls > 0`, 8 clusters), making **26
  total retriever calls** and **40 total tool calls**. Legacy numeric exact is
  0/39 for every arm and requested-unit numeric exact is 2/39. Hybrid raises
  final-source gold-page recall from 0.2583 to 0.2917 across all 60 cases
  (0.4167 to 0.5278 on the 18 retriever-invoked cases) and complete page
  coverage from 15 to 17 cases (7 to 9 on invoked cases), but answer coverage
  and numeric exactness do not change.
- Keep `statement` as default and Hybrid/Cross-Encoder evaluation-only pending
  Astra's decision. Full metrics, issuer-cluster intervals, per-case effects,
  prediction/score hashes, and requested decisions are in
  [ASTRA_REVIEW_ANSWER_LEVEL_HYBRID_RERANK_2026-11-24.md](ASTRA_REVIEW_ANSWER_LEVEL_HYBRID_RERANK_2026-11-24.md).
- PFGC final data remains sealed. Reviewer freeze of the 10 bilingual intents,
  independent acceptance, clean-host Windows rehearsal, and four bilingual UI
  flows remain open.

## Retriever-call accounting, per-stage timing, and FTS5 v3 row-label replay — 2026-11-24

- Commit `c56e642` adds benchmark-only `RetrievalTimingRecorder`
  (`src/retrieval/retrieval_timing.py`) attached solely via
  `scripts.bench predict --timing-output` and
  `scripts.run_d8_retrieval_ablation`, plus `filingscope-financebench-public-replay-v4`
  in `scripts/bench.py` separating `all` (60), `route_eligible` (26),
  `retriever_invoked` (18), `retrieval_call_total` (26), and `tool_call_total`
  (40). Focused tests verify zero ordering/score change across all five policies.
- Commit `24c0963` adds chunk-provenanced plain-text tabular row-label
  extraction (`chunk-tabular-v1`) in `src/retrieval/sparse_fts5.py`, enforcing
  strict chunk/page boundaries and excluding TOC/prose/headers. Rebuilding the
  versioned sidecar `sparse-index-v3` (manifest SHA-256
  `154e7479a16df1f45fc1239d3bcdf079c90b1fb9cab769c2b855aeeb73c75678`, SQLite
  SHA-256 `20582a672d8d334faf61732bf95f5afcb616b9677de79dce2007b7367c60cdb1`)
  raised `row_label` coverage from **259/28,849 (0.90%)** to **5,851/28,849
  (20.28%)** (478/498 statement-page chunks = 95.98%) while keeping the fusion
  recipe fixed.
- Unified paired evaluations at `24c0963` (same source fingerprint
  `sha256:ea9307c378219d056c9bdb632ad789defd74946c6f4f6ac62baa8e071e31df39`,
  warmed offline HF cache `.local/hf-cache`, `sparse-index-v3` for hybrid arms):
  - **Retrieval-only ablation (`retrieval_called`: 26 questions, 29 calls, 11 clusters):**
    `hybrid_statement` matched `statement` on Recall@10 (**0.6731**) and
    AllEvidence@10 (**0.6538**), closing the prior v2 gap; MRR/nDCG@10 deltas
    narrowed to -0.0184 / -0.0176 (95% CIs crossing zero). Cross-Encoder arms
    degraded MRR (-0.0941 / -0.0948) and nDCG@10 (-0.0842 / -0.0908) with 95%
    CIs strictly below zero.
  - **Answer-level replay + isolated timing (`paired-answer-arms-20261124-24c0963/`,
    analysis v4 SHA-256 `bbaea66a66d74f8de968e712d86ddcf11f2c097e3fb011f895ab15ea9c0e9148`):**
    All five arms reproduced 9/60 `VERIFIED`, 0/39 legacy numeric exact, 2/39
    requested-unit exact, and identical answer text (1 Groq call per arm for
    `financebench_id_01930`). Isolated retriever-call p50 / p95 (26 calls):
    `dense` 71.2 / 123.7 ms, `statement` **103.0 / 150.7 ms**, `hybrid_statement`
    **135.3 / 196.4 ms** (1.30× `statement` p95; `sparse_search_ms` 30.5 / 45.9
    ms, `dense_search_ms` 1.5 / 3.2 ms), `statement_rerank` **1,209.3 / 1,370.0
    ms** (9.09×; `cross_encoder_ms` 1,120.7 / 1,205.5 ms), and
    `hybrid_statement_rerank` **1,269.1 / 1,427.7 ms** (9.47×). Full-request
    p95 spikes on the 18-case slice reflect external Groq latency on the single
    LLM case rather than retrieval cost.
- **Local-Qwen audit:** Zero product, launcher, server, or `src/` runtime
  references exist. Only archived `scripts/run_g5_local_baselines.py` (shared
  helper dependency of `run_g5_groq_baselines.py`, `rescore_g5_groq_baselines.py`,
  and `tests/test_g5_local_baselines.py`) and the negative import guard in
  `tests/test_local_research.py` remain tracked. No Qwen model was invoked.
- **Validation:** Focused tests **30 passed**, Ruff passed, configured Mypy
  passed, `scripts.run_offline_checks` **745 passed, 6 skipped** with
  deterministic claim/citation accuracy **1.0 / 1.0**; Graphify refreshed with
  `update . --no-cluster` and `cluster-only . --no-label --no-viz` (zero
  semantic/model calls).
- **Policy & gate state:** Retain `statement` as default. PFGC final data
  remains sealed. Full updated tables and hashes are in
  [ASTRA_REVIEW_ANSWER_LEVEL_HYBRID_RERANK_2026-11-24.md](ASTRA_REVIEW_ANSWER_LEVEL_HYBRID_RERANK_2026-11-24.md).

## Milestone 1 & Milestone 2 — Answer correctness, FTS5 optimization, Research Lab, and Adaptive Retrieval Cycle — 2026-11-24

- **M1.1 (`f0e5061`):** Pinned external `nomic-ai/nomic-bert-2048` custom code
  revision `7710840340a098cfb869c4f65e87cf2b1b70caca` alongside Nomic weights
  `e9b6763023c676ca8431644204f50c2b100d9aab` across loader, warmup, index
  building, and manifests. Verified offline warm load and cached file hashes.
- **M1.2 (`13f8b9b`):** Completed development-only diagnosis of all 60
  FinanceBench development cases in
  [M1_DEVELOPMENT_60_CASE_DIAGNOSIS.md](M1_DEVELOPMENT_60_CASE_DIAGNOSIS.md)
  (56/60 failures survived perfect page selection).
- **M1.3 (`2716ee5`):** Implemented `src/decision/financial_formulas.py`
  (`unadjusted_ebitda`, `ebitda_margin`, `ebitda_less_capex`), typed
  `requested_exclusions` & `sign_convention` on `QuestionRequirements`,
  cash-flow D&A provenance gating, fixed the `_COMPONENT_SCOPE` `state` verb
  false positive, and added missing statement/balance-sheet row labels.
  Grounded `VERIFIED` answers on `statement` rose from 4/60 (with 4 incorrect
  releases + 1 sign defect) to **13/60 with 0 incorrect releases and 0 sign
  defects**.
- **M1.4 (`3c7c3ca`):** Pushed proven per-document `[min_rowid, max_rowid]`
  bounds into SQLite FTS5 (`SparseFts5Index`) with thread-local immutable RO
  connections and skipped redundant 28,849-chunk Python `frozenset` scans in
  `FrozenDenseRetriever`. Verified **100% bit-for-bit parity across 120 scoped
  queries (60 dev questions)** with **2.44× p50 / 2.08× p95** single-document
  FTS5 speedup (`22.86 → 9.36 ms` p50, `41.61 → 20.00 ms` p95).
- **M1.5 (`ddd85fa`):** Added `.\demo.ps1 -ResearchLab`, generation-bound
  PG/Cisco lab FTS5 sidecar (`src/runtime/research_lab.py`), sequential
  two-policy comparison API (`POST /api/research/compare`,
  `src/runtime/policy_compare.py`), policy availability metadata on
  `GET /api/workspace`, side-by-side **Compare retrieval** UI, GitHub-readable
  PG/Cisco replay ([DEMO_COMPARISON_REPLAY.md](DEMO_COMPARISON_REPLAY.md)), and
  a 90-second recruiter-facing [README](../README.md).
- **M2.1 (`74a2955`, `c0b50e4`):** Added reusable `working_capital`
  (`current_assets - current_liabilities`, including two-page utility balance
  sheets) and `mean_annual_ratio` (arithmetic mean of annual ratios rounded at
  the end, with explicit year-range validation), lifting grounded `VERIFIED`
  answers on `statement` to **16/60 across 9 issuers (16/16 citation complete,
  0 incorrect releases)**.
- **M2.2 (`e6dd712`):** Added `adaptive` (starts with `statement`; escalates
  once to scoped FTS5 on missing named requirement; reranks up to `8`
  same-priority candidates straddling the `top_k` cutoff with pinned MiniLM)
  and `adaptive_no_rerank` ablation policies.
- **M2.3 & M2.4:** Ran the 7-policy paired FinanceBench development evaluation
  at `c0b50e4` (receipt SHA-256
  `680e99d54155145b72e635c7a3cf292d9b31132f6666a4167a2b5c5a3378ba27`). All seven
  policies produced **16/60 grounded `VERIFIED` answers (0 incorrect
  releases)**. `adaptive_no_rerank` achieved `0.93×` `statement` p95 with
  `AllEv@10` 12/20; `adaptive` matched full `hybrid_statement_rerank`
  (`AllEv@10` 13/20, `AllGoldPages` 22/60) with 84.5% fewer MiniLM pairs
  (`152` vs `980`) and 5.1× lower p95 (`626.1 ms` vs `3,174.0 ms`). Because no
  challenger added `≥2` grounded answers, **`statement` is retained as the
  serving default** and the 45-question validation split remains untouched. Full
  analysis in
  [M2_ADAPTIVE_RETRIEVAL_DECISION_2026-11-24.md](M2_ADAPTIVE_RETRIEVAL_DECISION_2026-11-24.md).
- **Validation & open release gates:** `scripts.run_offline_checks` **766
  passed, 6 skipped** (claim/citation accuracy **1.0 / 1.0**), Ruff clean,
  configured Mypy clean, Graphify refreshed (4,031 nodes, 15,304 edges, 147
  communities). PFGC final data remains sealed; clean-host Windows rehearsal,
  reviewer freeze, and independent final acceptance remain open.
