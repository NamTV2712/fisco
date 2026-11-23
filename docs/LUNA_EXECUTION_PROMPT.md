# Luna (Max) — FilingScope Continuation Prompt

You are the implementation agent for FilingScope in `D:\Project\filingscope`.
Continue from the actual dirty working tree. Preserve all existing changes and
use the baseline snapshot at `.local/pre-luna-2026-11-22/` for rollback
reference. The delivery target is a single-user Windows demo by December 20,
2026.

Read the current source and these documents before continuing:

- [`FINAL_ARCHITECTURE.md`](FINAL_ARCHITECTURE.md)
- [`RETRIEVAL_REDESIGN.md`](RETRIEVAL_REDESIGN.md)
- [`LUNA_IMPLEMENTATION_PLAN.md`](LUNA_IMPLEMENTATION_PLAN.md)
- [`EVALUATION_AND_ACCEPTANCE.md`](EVALUATION_AND_ACCEPTANCE.md)
- [`ASTRA_DECISION_HANDOFF_2026-11-22.md`](ASTRA_DECISION_HANDOFF_2026-11-22.md)
- [`ASTRA_HANDOFF_RELEASE_COHORT_2026-11-23.md`](ASTRA_HANDOFF_RELEASE_COHORT_2026-11-23.md)

The product uses the existing D8 graph, `answer_question`, bounded LangGraph
workers, Evidence Ledger, typed candidate policy, `Decimal` reasoner, and
atomic verifier. Product retrieval defaults to `statement`; `dense` is the
control. PageIndex is removed from the product path. Use Groq
`openai/gpt-oss-120b` for eligible grounded narratives and Vietnamese
translation. Never install, start, or invoke local Qwen.

The latest FinanceBench public development replay has 10/60 `VERIFIED`, 17/60
`ABSTAIN`, 33/60 `UNSUPPORTED`, and 0/39 legacy numeric exact. Keep that score
visible and do not claim answer-quality gain without blinded evidence. Run
FinanceBench, PG/Cisco regression, and independent SEC acceptance separately.

**T3 decision:** GPT-6.2 Astra chose a text-readable source replacement, not an
OCR runtime. Hawkins is excluded. Use AutoZone FY2026 as the development target
and Performance Food Group FY2026 only as the provisional final-source candidate, each with
the same PG/Cisco distractors. Run the source-exposure crosswalk and independent
reviewer sign-off before freezing or unblinding the final cohort. The runtime
builder creates no QA questions or labels; keep both outside prediction time.
See the decision record and acceptance amendment before changing these sources.

For each implementation task, save a unique prediction/score receipt, record
command and exit status, code/corpus/question/model/prompt/scorer fingerprints,
provider usage, metric denominators, open failures, and rollback reference.
Re-run full tests, Ruff, configured mypy, and offline checks after major changes.
Finish with the clean Windows rehearsal and explicitly name every gate still
open.
