# FilingScope — Evaluation and Acceptance

## Separate evaluation cohorts

| Dataset | Purpose | Independence note |
|---|---|---|
| FinanceBench Public | Frozen public replay; 150 questions with 60 development, 45 validation, 45 held-out; search all 84 pinned PDFs. | Public held-out has appeared in historical reports. Do not describe it as independent acceptance. Keep CC BY-NC files outside the starter demo bundle. |
| PG/Cisco FY2026 | Permanent 12-question regression for values, filing identity, PDF pages and abstention. | The cohort was used during runtime development. Regression evidence only. Add strict cell-level scoring where multiple operands share one page. |
| AutoZone FY2026 | Development source candidate: 10 intents, English and Vietnamese variants. | Official PDF hash and physical text presence verified; statement-cell review and questions/gold remain open. |
| Performance Food Group FY2026 | Final-source candidate: 10 intents, English and Vietnamese variants. | Official PDF hash and physical text presence verified. Its source metadata and extraction counts were seen by the planning agent; QA questions/gold remain unopened and require independent authoring, review and sign-off. |

For each independent filing, freeze 10 intents: three numeric lookups, two
calculations, two narrative disclosures, and three negatives. Create equivalent
English and Vietnamese questions: 20 rows per issuer and 40 total. The final
Performance Food Group set must contain 14 answerable language rows and 6 negative language
rows, representing 10 bilingual intents. Keep its gold and rubric outside the
prediction runtime and require reviewer sign-off before unblinding. AutoZone is
development; Performance Food Group remains a candidate until the exposure crosswalk and
final source review are signed off. See [the source-plan amendment](ASTRA_HANDOFF_RELEASE_COHORT_2026-11-23.md).

## Metrics

### Retrieval

Report document hit rate, physical-page Recall@5/10, AllEvidence@10, MRR@10,
nDCG@5/10, candidate recall@50/100, required-slot completeness, and retrieval
latency. Preserve both historical top-chunk and unique-page protocols.

### Answer and citation quality

Report legacy numeric exact over every eligible case, typed numeric accuracy,
calculation accuracy, grounded answer accuracy, coverage, correct abstention,
unsupported releases, and citation precision/completeness. Calculations require
the operation, units, period, value, and every operand. Narrative answers
require support for every material claim. Missing judgments do not count as
passes. Report retrieval, answer, citation, latency, and cost separately.

### Failure attribution

On development only, compare natural retrieval with gold-document and gold-page
diagnostic contexts while keeping writer/verifier fixed. Trace the first
demonstrated failure through route, candidate pool, rank, table cell/passage,
policy, calculation, generation, and verification. Record `UNDETERMINED` when
the evidence does not isolate a cause. Blind-review alternative citations.

## Current public replay evidence

Groq `openai/gpt-oss-120b`, frozen PDF-only FinanceBench `statement` workspace:

| Arm | Cases | VERIFIED | ABSTAIN | UNSUPPORTED | Coverage | Legacy numeric exact | Final-source gold-page recall |
|---|---:|---:|---:|---:|---:|---:|---:|
| Frozen D8 baseline | 60 | 6 | 12 | 42 | 6/60 (10.0%) | 0/39 | 0.050 |
| Current candidate | 60 | 10 | 17 | 33 | 10/60 (16.7%) | 0/39 | 0.058 |

Latest candidate artifact:
`.local/release-20261220/candidate.financebench.development.groq120b-final.jsonl`;
prediction SHA-256
`sha256:dc94938b6c06ad847d36da6f5e3b6117bd415f8af445225328d1990aaaf1fa68`.
The candidate used one answer-generation call. The replay is not a blinded
human answer-quality judgment; no broad quality improvement is claimed.

Historical full FinanceBench Groq replay remains **69/150 answers and 4/116
numeric exact**. Publish all 150 held-out/public predictions and all 116
numeric outcomes regardless of score. Mark
`PUBLIC_QUALITY_GAIN_UNVERIFIED` unless grounded answer accuracy improves on the
fixed held-out split with a positive paired 95% interval and numeric exact does
not regress.

## Independent release gates

- Challenger promotion on 45 validation questions: at least two additional
  fully grounded answers from two issuers, no increase in incorrect releases,
  no AllEvidence@10 drop, and warm retrieval p95 no more than 1.25x `statement`.
- Sealed final: 14/14 answerable language rows with correct claims, values and
  sources; 6/6 negatives with correct disposition/reason; 10/10 bilingual
  intents; zero unsupported released claims. Report the one-filing sample size.
- Operations: full offline checks, explain each skip, clean Windows cold launch
  and warm restart, and 30 mixed requests with no crashes, silent stream ends,
  invalid links, or corrupt checkpoints. Warm deterministic English lookup
  p95 <2s; live bilingual p95 <30s on the recorded host.
- A Windows demo can pass its functional gate while carrying a visible
  `PUBLIC_QUALITY_GAIN_UNVERIFIED` limitation. General financial-QA production
  readiness is a separate decision.

Release blockers include a broken financial regression, exposed final gold,
an unsupported released financial claim, missing operand/citation, mismatched
artifact hash, incomplete acceptance, or failed clean Windows launch.
