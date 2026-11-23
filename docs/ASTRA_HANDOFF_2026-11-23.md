# Astra handoff — FinanceBench answer quality and release scope

- **Date:** 2026-11-23
- **Project:** `D:\Project\filingscope`, `main`
- **Active product direction:** Existing D8 graph; PageIndex removed from the
runtime; `Dense + FinancialStatementRanker` remains the release default;
Groq `openai/gpt-oss-120b`; no local Qwen.

## Changes and evidence already completed

- `c102163` — grounded financial and narrative answers, fixed the Walmart
  January fiscal-year regression, and added a bounded, source-verbatim
  disclosure flow for revenue and capital-expenditure drivers.
- `ae93a33` — fixed translated “how much percent of” calculation questions,
  increased the Groq translation token budget after observing truncated
  reasoning, and upgraded the acceptance scorer to validate v2 prediction
  checksums/completion plus separate legacy numeric, typed-value, and
  operand-level calculation metrics.
- Full Windows checks after these changes: **690 passed, 3 skipped**; Ruff,
  configured mypy, and serial `scripts.run_offline_checks` passed.
- Fresh PG/Cisco internal regression: **8/8 typed numeric values, 2/2
  calculations, 8/8 accessions, 8/8 required physical pages, 4/4 abstentions**.
  Legacy all-number exact was 6/8 because calculation answers contain valid
  operand values. This cohort is exposed and is not independent acceptance.

## Fresh FinanceBench development replay

Prediction used a label-free runtime directory. The scoring process read the
separate labels only after the prediction receipt was complete.

| Item | Value |
|---|---|
| Dataset / split | FinanceBench Public, frozen development split |
| Cases | 60 total; 39 numeric |
| Corpus/index | 84 PDFs; frozen P1 index `3ea92c895826e46ccf03ee52248771cc83e779e90b1660c390d29f2c4abfd18f` |
| Retrieval / model | `statement` / Groq `openai/gpt-oss-120b` |
| Commit / source fingerprint | `ae93a33` / `sha256:bb6aefa387d184f1709f41030ab8b1524a2bba1280d6000c7ce3479c3d18107b` |
| Receipt SHA-256 | `ccb43706ea3ab4dc47a80fc310f80e5f6f0948f7e50c001ace33a2a819a34485` |
| Result | 10 `VERIFIED`, 17 `ABSTAIN`, 33 `UNSUPPORTED`; **0/39 legacy numeric exact** |
| Retrieval diagnostics | final gold-page recall 0.0583; 3/60 cases had all annotated gold pages present |
| Runtime | p50 5.361 ms, p95 220.396 ms; one answer-writer call; zero translation calls |

The 33 unsupported cases stopped before retrieval: 25 had
`metric_not_recognized`, six had `operation_missing_required_period_scope`,
and two had `percentage_requires_one_entity_and_period`. The ten released
answers also failed the public answer score. Two narrative questions received
adjacent revenue facts rather than the requested explanation. Eight numeric
cases included three unit-scale mismatches, three incomplete EBITDA
calculations, one net-PP&E output-scale mismatch, and one dividend sign
mismatch. Example smallest repros:

- `financebench_id_04254`: asks for unadjusted EBITDA as operating income plus
  D&A; runtime returns operating income only ($1,196M versus the gold $1,832M)
  with `VERIFIED` status.
- `financebench_id_04458`: asks for FY2015 unadjusted EBITDA margin; runtime
  returns operating income only ($305.826M) and no margin.
- `financebench_id_03282`: asks for Netflix current liabilities in USD
  millions; runtime presents a base-USD value (`USD 5,466,312,000`) rather than
  the requested scale.
- `financebench_id_05718`: asks how much American Water Works paid out in
  dividends; runtime carries the cash-flow statement’s negative outflow sign
  into the answer (`USD -389,000,000`) while the benchmark expects a positive
  amount in USD billions.

Useful source locations:

- `src/decision/requirement_extractor.py` — deterministic metric, operation,
  period and unsupported-scope extraction.
- `src/agent/specialist_graph.py` — FAST operation routing and Financial
  Reasoner dispatch.
- `src/agent/specialists.py` — table evidence mapping and calculation inputs.
- `src/generation/grounded_writer.py` — deterministic fact/calc rendering;
  calculation operands preserve statement scale, while standalone answer
  rendering does not consistently honor the requested scale.
- `src/verification/atomic_claim_verifier.py` — current claim-to-evidence
  release gate.
- `src/evaluation/financebench_v2.py` and `scripts/bench.py` — frozen split,
  prediction receipt, and legacy public scoring.

## Decision needed

Should the December release remain the bounded four-flow SEC demo (financial
lookup, cited calculation, supported narrative passage, justified abstention)
with FinanceBench broad-quality results clearly disclosed, or should the team
expand this milestone to cover broader financial ratios, derived metrics,
requested output scales, and narrative disclosure types before acceptance?

**Recommendation:** keep the four-flow demo scope for the December deadline.
Treat the public 60-case replay as an honest diagnostic, preserve the 0/39
result, and focus the remaining work on the independent 40-row bilingual SEC
acceptance suite and clean Windows lifecycle. Any further FinanceBench work
should start with a small development-only change and a paired answer-level
ablation; do not add aliases from validation or held-out questions, weaken the
verifier, or infer success from retrieval/page metrics.
