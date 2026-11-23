# Astra decision record — independent SEC PDF extraction

**Status:** Stop the independent-cohort implementation path until the source
extraction decision is made. The existing D8 runtime work can continue without
changing architecture or acceptance criteria.

## Decision needed

The plan pins Hawkins FY2026 as the development filing and La-Z-Boy FY2026 as
the final acceptance filing. Both SEC PDFs were downloaded with the configured
`SEC_USER_AGENT` and match the supplied SHA-256 values. La-Z-Boy is readable by
the current PDF pipeline. Hawkins' financial pages are not: its embedded text
layer decodes as control/glyph codes, so the current product cannot retrieve or
verify its financial statement cells from the selected source.

Choose one path:

1. Approve an offline OCR fallback for pages whose text layer fails a quality
   check. It must preserve original physical page numbers, record OCR engine and
   version in the generation manifest, expose OCR confidence/availability, and
   fail closed for ambiguous financial cells. Validate Windows installation,
   reproducibility, indexing time, and table-cell accuracy before preparing the
   Hawkins development workspace.
2. Replace Hawkins with a development filing whose official SEC PDF has a
   usable text layer. This changes the planned evaluation source and must be
   recorded as an acceptance-plan change before any predictions.
3. Use the SEC 10-K HTML as a development source. This would change the source
   modality and cannot satisfy the current required-PDF-page acceptance gate
   unless a verified HTML-to-physical-PDF page map is added.

**Recommendation:** prefer option 1 if adding a Windows-safe, offline OCR
dependency can be tested by the clean-host deadline. Otherwise choose option 2
explicitly. Do not silently treat the Hawkins PDF as extractable, weaken page
citation checks, or count OCR output as verified without provenance.

## Reproduction evidence

Run from `D:\Project\filingscope`:

```powershell
uv run --offline --locked python -c "from pypdf import PdfReader; from pathlib import Path; p=PdfReader(Path('data/acceptance-2026-v3/filings/HWKN_FY2026_ARS.pdf')); print(len(p.pages)); print(repr((p.pages[10].extract_text() or '')[:240]))"
uv run --offline --locked python -c "from pypdf import PdfReader; from pathlib import Path; from src.decision.statement_columns import statement_period_kind; p=PdfReader(Path('data/acceptance-2026-v3/filings/HWKN_FY2026_ARS.pdf')); print([(i, statement_period_kind(x.extract_text() or '')) for i,x in enumerate(p.pages) if statement_period_kind(x.extract_text() or '')] )"
```

Observed Hawkins PDF: 80 physical pages; pages 6–73 decode mostly to control or
custom-font glyph codes; no statement page is classified. The current
environment has none of `fitz`, `pdfplumber`, `pdfminer`, `pytesseract`,
`pypdfium2`, `easyocr`, or `ocrmypdf`, and no `tesseract`, `pdftotext`,
`mutool`, or `ocrmypdf` executable on PATH.

Official source identity:

- Hawkins 10-K accession `0000046250-26-000018`, filed 2026-05-13; report date
  2026-03-29. [SEC 10-K filing](https://www.sec.gov/Archives/edgar/data/46250/000004625026000018/0000046250-26-000018-index.htm)
- Hawkins linked annual-report PDF accession `0000046250-26-000029`, filed
  2026-06-18. PDF SHA-256:
  `a546b304faf2e4a87d0bb9e8d283dd8fb90d3763a7c9fe33410ed8cd6c2cdb31`.
  [SEC PDF filing record](https://www.sec.gov/Archives/edgar/data/46250/000004625026000029/0000046250-26-000029-index.htm)
- La-Z-Boy 10-K accession `0000057131-26-000019`, filed 2026-06-16; report
  date 2026-04-25. [SEC 10-K filing](https://www.sec.gov/Archives/edgar/data/57131/000005713126000019/0000057131-26-000019-index.htm)
- La-Z-Boy linked annual-report PDF accession `0000057131-26-000027`, filed
  2026-07-15. PDF SHA-256:
  `43426609068a200f35a8a96d3dfffe0625de1b2aba2ebfc9c88ac4721b13df74`.
  [SEC PDF filing record](https://www.sec.gov/Archives/edgar/data/57131/000005713126000027/0000057131-26-000027-index.htm)

La-Z-Boy statements now parse from physical PDF pages 39 (income), 41 (balance
sheet), and 42 (cash flow). Parsed FY2026 values include net sales $2,126,635
thousand, total assets $2,042,335 thousand, net PP&E $356,717 thousand,
accounts payable $101,875 thousand, operating cash flow $204,106 thousand, and
capital expenditures $(76,306) thousand.

## Implementation state to preserve

- Original dirty worktree was snapshotted before edits in
  `.local/pre-luna-2026-11-22/`; original base was
  `77e170f9d32778adf5b541d24422eba6563f9202`.
- PageIndex is removed from active product code/configuration/UI/dependencies;
  historical receipts and old local artifacts remain historical only.
- Release default remains `statement`; `dense` is a real control.
- The Walmart January parser regression and OCR-split 3M statement titles were
  fixed. Product UI/API preserves translated abstentions; product imports Groq
  translation without importing local-Qwen modules. Qwen is not used or started.
- SEC corpus metadata now retains both 10-K report provenance and linked PDF
  provenance. Acquisition requires the configured contact-bearing
  `SEC_USER_AGENT`.
- FinanceBench public `development` replay with Groq
  `openai/gpt-oss-120b`:

| Arm | VERIFIED | ABSTAIN | UNSUPPORTED | Coverage | Numeric exact | Final-source gold-page recall |
|---|---:|---:|---:|---:|---:|---:|
| Frozen D8 baseline | 6/60 | 12/60 | 42/60 | 6/60 (10.0%) | 0/39 | 0.050 |
| Current parser candidate | 10/60 | 17/60 | 33/60 | 10/60 (16.7%) | 0/39 | 0.058 |

Latest candidate artifacts (source fingerprint excludes documentation prose):

- Predictions: `.local/release-20261220/candidate.financebench.development.groq120b-final.jsonl`
- Prediction SHA-256: `sha256:dc94938b6c06ad847d36da6f5e3b6117bd415f8af445225328d1990aaaf1fa68`
- Source fingerprint: `sha256:fb3ede0314d40430b45f41dcf07f3879e40f9f80161532f6fdea76dd4c23bd53`
- Score: `.local/release-20261220/candidate.financebench.development.groq120b-final.score.json`
- Report: `.local/release-20261220/candidate.financebench.development.groq120b-final.md`
- One eligible Groq answer-generation call was used. This public replay is not
  a blinded human judgment and shows no numeric-exact improvement.
- One `VERIFIED` FinanceBench response matches the source cell $8,738 million
  for 3M FY2018 PP&E, while the public gold answer is `$8.70` billion. The raw
  exact scorer marks it wrong; review this label/source precision mismatch
  before making a semantic accuracy claim. Do not alter the benchmark score.

Latest validation: 666 tests passed, 3 skipped; Ruff, configured mypy,
`git diff --check`, and `scripts.run_offline_checks` passed. The three skips
are missing local companion/raw AAPL and MSFT fixtures. Clean Windows launch,
independent acceptance, and all four bilingual UI flows remain open.

## Decision received from GPT-6.2 Astra — 2026-11-23

**Choose option 2: replace Hawkins for the December demo.** Astra reproduced
the unreadable-text failure through the product layout extractor: 80 pages,
78 nonempty, zero classified statement pages. OCR was rejected for the current
deadline because the runtime has no Windows-safe OCR dependency or cell-level
provenance/verification path. Source and plan changes are recorded in
[the acceptance amendment](ACCEPTANCE_PLAN_AMENDMENT_2026-11-23.md).

The handoff also noted that La-Z-Boy source examples had been disclosed in the
plan and this handoff. It is no longer the final evaluation source.

The implementation agent selected AutoZone FY2026 for development and
Campbell's FY2026 as the final-source candidate, using only SEC filing metadata,
the checked draft exposure crosswalk, and PDF text-presence counts. Both CIKs
are absent from the checked 70-issuer draft. Candidate status is provisional:
the exposure crosswalk is not reviewer-verified, and Campbell's questions,
gold, rendered statement cells, and predictions remain uncreated/unread by the
prediction path. An independent reviewer must approve the exposure crosswalk
and final materials before any unblinding.

SEC PDF hashes and text-presence receipts are in
`configs/release_acceptance_2026_sources.json`. No independent QA labels have
been produced, and neither new cohort has been scored. Astra's recommendation
was advisory; the product code change to use these sources was made by the
implementation agent after the recommendation.
