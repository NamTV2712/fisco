# FiSco · Final Product Architecture

**Target:** a single-user Windows demo by December 20, 2026. Continue from the
existing D8 runtime. PageIndex is excluded from the product path. The release
retrieval default remains `statement` (Dense retrieval plus
`FinancialStatementRanker`); raw `dense` is the control.

## Product flows

1. Historical financial lookup with a filing and physical PDF page.
2. Calculation with every operand linked to its own source cell.
3. Narrative disclosure answer grounded in a cited passage.
4. Typed, justified abstention when scope, evidence, units, or verification are
   insufficient.

The demo accepts English and Vietnamese. All user entry points use the shared
`answer_question` path.

```mermaid
flowchart TD
    PDF["SEC filing PDF + dated Company Facts"] --> ING["Validate hashes and filing identities; extract physical pages, chunks and tables"]
    ING --> CORPUS["Frozen filing bundle: Nomic vectors, page cache, SEC snapshot"]
    UI["Windows UI / loopback HTTP / CLI / benchmark"] --> APP["answer_question"]
    APP --> ROUTER["ComplexityRouter + CorpusMap"]
    ROUTER --> FAST["FAST: scoped Dense + statement evidence"]
    ROUTER --> RESEARCH["RESEARCH: bounded filing, table and SEC workers"]
    ROUTER --> STOP["UNSUPPORTED: typed reason"]
    CORPUS --> FAST
    CORPUS --> RESEARCH
    FAST --> LEDGER["Request-scoped Evidence Ledger + sufficiency policy"]
    RESEARCH --> LEDGER
    LEDGER --> REASON["Decimal calculation or approved narrative facts"]
    REASON --> WRITER["Deterministic numeric renderer / grounded Groq writer"]
    WRITER --> VERIFY["Claim, operand, numeric and citation verification"]
    VERIFY --> OUT["Answer, status, evidence links, PDF pages, missing-evidence reasons"]
```

## Runtime decisions

| Area | Release decision |
|---|---|
| Ingestion | Keep `pypdf[crypto]`, immutable chunk IDs, physical zero-based pages, frozen vectors, page cache, and date-bound SEC snapshots. Preserve empty/image-only pages with an unavailable-text status. |
| Dense retrieval | Keep pinned `nomic-ai/nomic-embed-text-v1.5`, `search_document:` / `search_query:` prefixes, exact NumPy cosine search, and the existing `FinancialStatementRanker`. |
| Routing | Keep `ComplexityRouter`, `CorpusMap`, scoped filing/table/SEC workers, task coalescing, and one bounded gap-recovery step. `UNSUPPORTED` exits before generation. |
| Evidence | Keep the request-scoped ledger, typed candidate policy, coverage analysis, `Decimal` reasoner, and atomic claim verifier. Bind every released claim and calculation operand to exact evidence IDs. |
| Narrative disclosures | Route period-scoped driver questions as `SINGLE_DOCUMENT`. Use deterministic query expansions, extract a page-bound filing sentence, and require the released claim to match that sentence. |
| Generation | Use Groq `openai/gpt-oss-120b` for eligible grounded narratives and VI/EN translation. Accept provider prose only when it preserves the approved driver sentence; otherwise use the deterministic renderer. Render financial numbers and formulas deterministically. Local Qwen is not part of runtime or setup. |
| Jev | Evaluation only. Python policy owns release decisions; the TypeSafe Jev observer cannot approve or release evidence. |
| UI/API | One local process, loopback HTTP, current UI and shared `answer_question`. Preserve `/api/workspace`, `POST /api/research` NDJSON, and verified local PDF links. One active request at a time for the December demo. |
| Vector backend | Frozen NumPy for the Windows demo. Keep Qdrant in existing retrieval benchmarks; revisit for multi-process readers, incremental updates, or a missed latency budget. |
| PageIndex | Removed from product code, configuration, UI, and dependencies. Historical evaluation receipts remain historical only. |

## Release state

The complete test suite passes locally (681 passed, 3 skipped). A four-row
AutoZone development smoke run verified English and Vietnamese sales-driver
and capital-expenditure-driver answers, including source pages. A clean Windows
launch, independent final acceptance, and all four product flows in both
languages remain open. FinanceBench answer quality remains a visible
limitation; see [evaluation status](../evaluation/EVALUATION_AND_ACCEPTANCE.md). The November review
recommended replacing the unreadable Hawkins source and deferring OCR. The
AutoZone development / Performance Food Group final-source candidate pair and its open
review gates are recorded in the
[acceptance amendment](../evaluation/ACCEPTANCE_PLAN_AMENDMENT_2026-11-23.md).
