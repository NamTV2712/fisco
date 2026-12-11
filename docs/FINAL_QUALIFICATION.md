# FiSco product qualification

The candidate serves analyst-assisted research and two-period credit memos. A completed offline qualification supports the decision to fund one measurement run. Deployment, reviewer sign-off, and customer data access have their own approvals.

## Offline commands

Run from the repository root with the locked product Python and the existing public development bundles. Use an output directory under .local for each mode and candidate SHA. Raw run files belong in that directory.

    .venv\Scripts\python.exe -m scripts.qualify_product dry-run --out .local/milestones/final-qualification/<sha>/dry-run --ragas-python .venv-eval/Scripts/python.exe
    .venv\Scripts\python.exe -m scripts.qualify_product offline --out .local/milestones/final-qualification/<sha>/offline

The dry-run uses synthetic filing pages and provider transport responses. It exercises the production graph, recovery verifier, request Ledger, public serializer, shared cost accounting, shadow critic, and both RAGAS implementations. The number under the simulated cap belongs to the transport fixture. Hosted spending is zero in both offline modes.

The official evaluator uses ragas 0.4.4 with the local Nomic embedding revision used by the financial evaluator. A compatible isolated environment uses transformers 4.57.6, sentence-transformers 5.6.0, huggingface-hub 0.36.2, and datasets 5.0.1. The product dependency lock governs the request worker. Both evaluator rows include the prediction hash and ordered excerpt hash. The original prompt rounds, including filing headings and structure, are in the prediction receipt. Deterministic answers without a model context have explicit missing-context rows. Simulated scores measure wiring.

The offline run uses the public Dev60, SEC Dev24, and FinRank 130 development inputs. It records VN Dev24 with locally authorized issuer filings, maintains source and numeric parity across output languages, and reconciles M30 page locators. An archived answer with a complete page locator can still lack a claim-level verbatim receipt. The frozen M6 fingerprint identifies the separate FinanceBench rubric. FinRank numeric matching is a diagnostic. Exact offline agreement and source coverage can earn credit, while a different valid formulation or alternate source requires semantic review.

## Artifacts and resume

| Artifact | Purpose |
|---|---|
| candidate-manifest.json | Git SHA, locked inputs, corpus generations, model IDs, prompt hashes, policy versions, evaluator versions, and environment |
| questions.jsonl | Label-free input to the isolated predictor |
| predictions.jsonl and predictions.sha256 | Immutable public response rows and exact byte hash |
| judgments.jsonl | Evaluation outcomes loaded after the prediction digest check |
| m30-locators.jsonl | Archived locator reconciliation and available verbatim spans |
| vn-dev24.jsonl | Local development coverage and comparable source identities |
| ragas-inputs.jsonl, ragas-official.jsonl, ragas-financial.jsonl | Matched inputs and per-metric validity |
| provider.sqlite | Reservations, billed usage, completed responses, and unresolved requests |
| summary.json | Counts, measured denominators, evaluator coverage, and provider totals |

Repeat the same command with the same output directory to resume. Resume requires matching candidate and arguments. It reuses the completed question journal and completed provider requests. The maximum configured cost of each new request is reserved before transport. An unresolved or ambiguous attempt retains its reservation and blocks delivery of the same request until its outcome is established. Keep the existing provider database for that run.

## Handoff

Publish one offline acceptance report after checks for the exact pushed SHA finish. Include the manifest, dry-run, development outcomes, applicable service and export tests, CI link, one decision, and the proposed cap. Use READY_FOR_ONE_FULL_RUN, BLOCKED_BY_NAMED_TEST, or INCONCLUSIVE according to the acceptance evidence.

An approved full run uses the identical clean candidate SHA and the user-approved all-in cap and model rates. Supply them through the full mode's approved SHA, approved cap, and approved rates arguments. The rates file maps generator, shadow_judge, ragas_official, and ragas_financial to their model and input/output USD per million tokens. Keep the approved run directory for all restarts. The runner reports the actual outcome and any unfinished measurements when the shared budget is exhausted.
