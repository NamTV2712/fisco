# FiSco Research Loading States & Execution Lifecycle

Implemented in [WorkspaceResearch.tsx](file:///D:/Project/fisco/frontend/src/features/WorkspaceResearch.tsx) and [App.tsx](file:///D:/Project/fisco/frontend/src/App.tsx).

## 15-State Frontend Lifecycle Model

| Lifecycle State | Trigger / Backend NDJSON Mapping |
|---|---|
| `IDLE` | Empty workspace or cleared via **New research** |
| `VALIDATING` | Submission started / `understanding_question` |
| `RESOLVING_COMPANY` | `identifying_requirements`, issuer resolution |
| `LOCATING_DOCUMENTS` | `checking_sec`, `acquiring_filing` |
| `RETRIEVING_EVIDENCE` | `searching_filings`, `searching_structured_facts`, `additional_retrieval` |
| `READING_DOCUMENTS` | `indexing_filing` |
| `EXTRACTING_FINANCIAL_DATA` | `inspecting_tables`, `checking_coverage`, `missing_evidence` |
| `CALCULATING` | `calculations_verified` |
| `GENERATING` | `finalizing_answer` |
| `VERIFYING` | `checking_claims`, `claim_checks_complete` |
| `COMPLETE` | Final disposition `VERIFIED` |
| `PARTIAL` | Final disposition `PARTIAL` |
| `INSUFFICIENT_EVIDENCE` | Final disposition `ABSTAIN`, `UNSUPPORTED`, or `REJECTED` |
| `CANCELLED` | User clicked **Stop** (`AbortController.abort()`) |
| `ERROR` | Normalized network/server error with preserved question & Retry control |

## Timing, Skeleton & Cancellation Behavior

- **0–500 ms:** Immediate composer read-only lock, Stop button, and stage 1 indicator.
- **0.5 s+:** Calm, non-shimmer answer-area placeholder matching the final KPI + prose geometry (respects `prefers-reduced-motion`).
- **12 s+ / 30 s+:** Calm contextual status message explaining ongoing multi-page table extraction/OCR and clarifying navigation/stop options.
- **Honest Cancellation:** Clicking **Stop** aborts the client fetch stream immediately, increments `reqIdRef` so late chunks can never overwrite newer sessions, and transparently states that a local backend task already started may still finish on the server.
- **PDF Upload Progress:** Distinct 5-step status indicator (`Uploading & validating` → `Reading PDF pages & extracting tables` → `Ready for research`) with inline error alerts for non-PDF or >38 MB files.
