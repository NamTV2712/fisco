# FiSco architecture

[Project overview](../README.md) · [Project structure](#project-structure) · [Execution](#end-to-end-query-execution) · [Recovery](#adaptive-retrieval-and-evidence-recovery) · [Search](#hybrid-retrieval) · [Ingestion](#document-processing) · [Calculation](#financial-calculation-and-verification) · [Interfaces](#interfaces-and-deployment)

## System architecture

FiSco exposes two FastAPI applications through Uvicorn. The diagram shows the [single-user workspace](../compose.yaml) with a pinned SEC bundle. The [pilot stack](../deploy/docker-compose.yml) runs the authenticated job API and a separate worker. Both Compose projects include the same [PostgreSQL service definition](../deploy/compose.postgres.yml) with project-specific volumes.

![The workspace chooses a frozen SEC, live SEC or Vietnamese filing provider. Each reads its own evidence and checks the result.](assets/excalidraw/system.svg)

The [demo API](../scripts/run_local_research.py) selects a provider using `source_mode`. A publication cutoff limits what was knowable on a given date. The reporting period identifies the figures being compared. An FY2024 statement filed in 2025 can satisfy a FY2024 question only after it became public.

| Mode | Execution owner | What can change between requests |
|---|---|---|
| `frozen` | [Application adapter](../src/runtime/application.py) and [specialist graph](../src/agent/specialist_graph.py) | The loaded bundle stays fixed. A new generation requires promotion and restart. |
| `live_sec` | [LiveSecService](../src/runtime/live_sec.py) | New EDGAR filings may be eligible at a later publication cutoff. |
| `vn_filings` | [VietnamVasProvider](../src/runtime/vietnam_provider.py) | A fetched report, revision or selected upload can change the available evidence. |

Each provider owns its checks. Only frozen SEC uses the two LangGraph workflows below. [Edit the eight Excalidraw sources](assets/excalidraw/) and export each SVG with background and fonts included.

## End-to-end query execution

![Local FastAPI source selection, frozen SEC routing and early answers, conditional search, reasoning, verification and release.](assets/excalidraw/query-execution.svg)

[Edit diagram 7](assets/excalidraw/query-execution.excalidraw) · [Request and abbreviated NDJSON response](../README.md#quick-start)

| Interface | Request | How the caller gets the result |
|---|---|---|
| [Docker pilot](../src/enterprise/pilot_api.py) | `POST /api/v1/workspaces/{workspace}/research/query` with a session, matching Origin, permission to run the job and an `Idempotency-Key` | HTTP 202 with `job_id` and `status`. Poll `GET /api/v1/workspaces/{workspace}/jobs/{job_id}`. The [worker](../src/enterprise/pilot_worker.py) sends `US_SEC` to live SEC and `VN_HOSE` to Vietnam. |
| [Single-user demo](../scripts/run_local_research.py) | `POST /api/research` with a [validated question](../src/local_api.py) and optional `source_mode` | The client reads NDJSON progress events and a terminal `result` or `error`. The synchronous research worker runs outside the event loop. An overlapping research request or policy comparison gets HTTP 409. |

The [workspace assistant](../src/runtime/workspace_assistant.py) selects a read-only action at `POST /api/assistant`. It searches the [bilingual guides and glossary](../src/research_ui/help.json), looks up filings in the catalog or enabled official sources, or returns a research request. The web client carries the issuer, period, reporting scope and metric between turns and submits research to the same `/api/research` stream. Only that result supplies the verification status and evidence. Hosted explanations share the writer budget. They do not count as verified financial results.

The pilot queues jobs in PostgreSQL so work can outlast an HTTP request. The demo keeps one in-memory research slot and sends progress as it happens. Its optional `selected_source_id` pins a frozen document, a Vietnam report version or a live SEC accession. Live SEC requires one issuer, one metric and one explicit fiscal period for a pinned lookup. [API contract tests](../tests/test_fastapi_contracts.py) check the stream, overlap handling and pilot access boundary.

**Reading the paths.** Live SEC resolves the issuer and eligible accessions before checking facts or disclosures. Vietnam selects the report version and reporting basis before using a table, note or passage. Both return their own verification records. The rest of diagram 7 follows frozen SEC. Dashed search is conditional. A direct hit can reach the evidence analyst without scoring passages.

## Single-pass and agentic retrieval

![One retrieval followed by generation compared with a financial plan that can check for missing inputs.](assets/excalidraw/comparison.svg)

A passage can support a disclosure answer on its own. Free cash flow needs both operating cash flow and capital expenditure. The dashed retry is conditional on the execution policy. One call to the PostgreSQL retriever performs one search. A worker can issue another call when a required table is missing.

## Agentic financial reasoning

![The routing graph selects a path. The specialist graph dispatches filing tasks, merges evidence, checks tables and verifies the written result.](assets/excalidraw/routing.svg)

[Edit diagram 4](assets/excalidraw/routing.excalidraw) · [Router tests](../tests/test_complexity_router.py) · [Worker and merge tests](../tests/test_specialist_graph.py)

### Planning and routing

**Graph 1 · [ComplexityRouter](../src/agent/complexity_router.py).** After optional [translation](../src/runtime/application.py), `classify_request` extracts [financial requirements](../src/decision/requirement_extractor.py) and checks source availability. A conditional edge selects `fast_path`, `research_path` or `unsupported_path`. The first two build a bounded task plan. The third returns reason codes without a plan. Explicit research mode can promote a FAST decision to RESEARCH.

**Between graphs.** The [runner](../src/agent/specialist_graph.py) compiles a [FinancialQuestionPlan](../src/decision/financial_question_plan.py) for the operation, periods, operands and expected outputs. It applies [filing constraints](../src/research/filing_scope.py) and opens a request [EvidenceLedger](../src/ledger/evidence_ledger.py) before readers run. A source restriction can stop execution. An eligible operation or disclosure reader can answer early, even for some requests the initial router marked unsupported.

**Graph 2 · [SpecialistResearchGraph](../src/agent/specialist_graph.py).** If dispatch is still needed, a conditional entry edge selects direct sources, a filing worker, the supervisor or the unsupported terminal node. LangGraph schedules these transitions and combines parallel results. FiSco implements the financial rules, search policies, calculations and release checks.

### Route budgets

The [configured ceilings](../src/agent/complexity_router.py) bound work before it starts. Actual use varies. The router and specialist runner check their own step traces separately. A parallel filing stage can contain several worker calls. Translation and optional post-decision readers have separate controls.

| Route | Graph steps | Retrieval calls | Tool calls | Model calls | Concurrency |
|---|---:|---:|---:|---:|---:|
| `FAST` | 4 | 2 | 3 | 1 | 1 |
| `RESEARCH` | 8 | 6 | 10 | 3 | 3 |
| `UNSUPPORTED` | 2 | 0 | 0 | 0 | 0 |

### Workers and stopping conditions

1. **FAST.** `direct_sources` checks Company Facts or statement cells. Missing coverage can still trigger a filing search. Other FAST tasks start at `filing_worker`. Both paths reach `evidence_analyst`.
2. **RESEARCH.** The supervisor groups queries by normalized text and filing scope. For a concurrency-safe retriever, it emits a LangGraph `Send` to `parallel_filing_worker` for each assignment. With no assignments it proceeds to structured data. A retriever without concurrency support uses one serial filing worker.
3. **Merge and inspect.** `structured_data_worker` first merges available filing results, then checks structured financial facts. `table_worker` inspects matching rows and can spend remaining budget on [follow-up searches](#before-the-first-decision). Both stages precede the analyst.
4. **Reason and write.** The analyst checks coverage and conflicts. RESEARCH continues to `financial_reasoner`. FAST can calculate selected operations inside the analyst node and then proceeds directly to `report_writer`. The writer receives approved inputs.
5. **Verify.** The [claim verifier](../src/verification/claim_verifier.py) checks sources and calculations. The [response policy](../src/verification/response_policy.py) allows at most one budgeted arithmetic correction and recheck. [Public serialization](../src/local_research.py) withholds rejected drafts.

### What travels through the graph

The graph state carries the route, plan, assignment IDs, worker results, evidence IDs, trace, draft and verification status. The [request runtime](../src/agent/specialists.py) holds the ledger, retrieved chunks, cache and budget counters. The ledger links source records to operands, derived values and claims.

Concurrent workers return a task result and a ledger snapshot. The reducer groups receipts by assignment ID and rejects conflicting writes. The structured worker merges successful snapshots in sorted order, excluding workers that disagree on a chunk's identity or text. This makes the evidence independent of completion order. A [six-task fixture](../tests/test_specialist_graph.py) demonstrates the distinction between **six assignments** and **at most three simultaneous filing workers**.

## Adaptive retrieval and evidence recovery

![Frozen SEC ranking policies, limited worker retries, optional reader and offline recovery checks, and a separate adaptive evaluation loop.](assets/excalidraw/evidence-recovery.svg)

[Edit diagram 8](assets/excalidraw/evidence-recovery.excalidraw)

### Before the first decision

| Mechanism | Trigger and stopping rule |
|---|---|
| Filing search | [Workers](../src/agent/specialists.py) group normalized queries by filing scope and cache hits by query, scope and top-k. A cache hit avoids another retrieval charge. The default FAST and RESEARCH budgets allow two and six retrieval calls respectively. |
| Reranking | One [PostgreSQL call](../src/retrieval/postgres_retriever.py) can rerank existing candidates. The default launcher selects `statement` and supplies no cross-encoder. A configured reranker needs at least two candidates. |
| Local adaptive ranking | The [file-backed policies](../src/retrieval/frozen_dense.py) start with statement candidates. A coverage gap can trigger one scoped FTS5 expansion. MiniLM can rescore competing candidates across the cutoff when the gap remains, up to eight pairs in `adaptive` or four in `adaptive_v2`. V2 skips escalation without typed requirements. The `_no_rerank` variants skip MiniLM. |
| Follow-up search | On RESEARCH, the table stage can retry filing tasks marked after an `OSError`. It can issue a table-specific query for an eligible task lacking a matching table. Both consume remaining budget. The [coverage analyzer](../src/decision/evidence_coverage.py) checks entity, metric, period, units and conflicting values. The specialist analyst passes **zero** remaining retrieval attempts to the decision layer. |

The separate [adaptive evaluation controller](../src/agent/adaptive_retrieval.py) explicitly targets missing or conflicting requirements. It skips duplicate query signatures, merges new candidates and reassesses coverage. Progress means an answer is possible, fewer missing or conflicted requirements, or fewer operation gaps. It stops on success, unsupported input, retrieval error, no usable new query, no progress or a resource limit. A new chunk alone does not establish progress. Defaults are three rounds, six queries, 16,000 evidence tokens and 30 seconds. These limits belong to that controller.

### After the first decision

The [bundle loader](../src/runtime/filing_bundle.py) leaves the graph's LLM fallback and offline recovery switches off. Providing a Groq key for the writer does not activate them. In a configured [specialist run](../src/agent/specialist_graph.py), each stage evaluates the current result independently, in this order.

1. **Evidence-gated reader.** Eligible `ABSTAIN`, `PARTIAL`, `UNSUPPORTED` or incomplete multipart answers may enter the [reader](../src/runtime/evidence_gated_llm_reader.py). It checks scope, eligible pages and proposer availability before inference. A supplied budget tracker checks spend before each call. Policies R0, R6 and R7 permit at most two rounds, others one. A second round can repair a claim against existing evidence or request targeted pages. A page search with no new pages stops that branch. Claims, values, calculations and citation support are checked in an isolated ledger. Only a winning `VERIFIED` or `PARTIAL` candidate replaces the earlier answer. A separate optional refinement can review an at-risk verified answer when fallback was not selected.
2. **Single-pass offline recovery.** The [offline reader](../src/runtime/offline_recovery.py) can run even if the hosted reader was skipped. It requires eligible scoped documents, an allowed gap and a result still unresolved or missing a clause. Source-policy blocks bypass recovery. Acceptance requires a checked snapshot with claims and additional support. The merge protects previous supported claims, rebuilds citations where needed and can limit a multipart answer to `PARTIAL`. A failed attempt leaves the existing result in place.

**Other model calls.** The [configured Groq model](../configs/end_to_end.py) is `openai/gpt-oss-120b`. The [grounded writer](../src/generation/grounded_writer.py) drafts prose from approved evidence before claim verification. The [translator](../src/generation/groq_translation.py) can translate a question or result even when ranked search is skipped. For live SEC and Vietnam, [intent fallback](../src/runtime/neuro_symbolic.py) can propose a structured interpretation of an ambiguous question. Each provider still has to establish the facts.

## Hybrid retrieval

![PostgreSQL scope filters, vector and keyword ranking, reciprocal rank fusion, optional cross-encoder and top-k selection.](assets/excalidraw/retrieval.svg)

The [PostgreSQL retriever](../src/retrieval/postgres_retriever.py) accepts document, market, publication cutoff and reporting-scope filters. Filing workers pass eligible document IDs where supported. The plan and evidence checks still need to match fiscal periods and units to the right rows. Hybrid search uses a shared chunk ID to combine the two rankings.

- **Dense.** For 768-dimensional Nomic embeddings, pgvector orders by cosine distance using `<=>`. [Migration 007](../deploy/postgres/007_pgvector_hybrid_retrieval.sql) defines an HNSW index when the extension is available. Without pgvector, the retriever can compute cosine similarity over stored `embedding_json`. Hybrid search can still use keyword matches if there is no query vector.
- **Lexical.** PostgreSQL full-text search uses `websearch_to_tsquery('simple', ...)`, a GIN-indexed `tsvector` and `ts_rank_cd` for ranking. BM25 belongs to the local SQLite FTS5 path.
- **Fusion.** Each list contributes `1 / (60 + rank)` per chunk. With multiple candidates, a configured cross-encoder rescores up to the first 12. Lower-ranked candidates stay available if the caller requests more. The caller must still check whether a hit supports the claim.

`POST /api/metadata/search` exposes `dense`, `fts` and `hybrid` diagnostics when the PostgreSQL retriever is enabled. For a file-backed comparison, run `.\demo.ps1 -ResearchLab -LocalOnly`. The [comparison service](../src/runtime/policy_compare.py) needs a frozen dense retriever. It runs two policies sequentially via `POST /api/research/compare`. The default local statement policy can prioritize matching statement pages. Other policies use a verified SQLite FTS5 sidecar, adaptive escalation or MiniLM reranking. [Replay results](DEMO_COMPARISON_REPLAY.md) show why a changed ranking need not change the answer.

## Document processing

![Frozen PDFs and Company Facts, live EDGAR accessions, and versioned Vietnam PDFs follow different ingestion and storage paths.](assets/excalidraw/ingestion.svg)

### Frozen SEC

[Acquisition](../scripts/prepare_acceptance_2026.py) checks pinned PDFs against SHA-256 and captures Company Facts through the bundle cutoff. The [index builder](../scripts/prepare_independent_corpus.py) writes physical pages, chunks, embeddings and manifests. [Promotion](../src/runtime/demo_bundle.py) validates a generation without loading questions or labels and atomically updates `.local/filingscope/active.json`.

On startup, the [bundle loader](../src/runtime/filing_bundle.py) validates the PDFs and index artifacts. It combines validated chunk metadata with cover and statement evidence. This matters when an annual report cover omits the SEC form. The [cell index](../src/retrieval/financial_cell_index.py) binds labels to fiscal columns and can retry ambiguous layouts with PDFium. The bundle remains necessary when PostgreSQL serves ranked passages.

### Live SEC

[LiveSecService](../src/runtime/live_sec.py) resolves a ticker or company to a CIK and [plans the request](../src/runtime/live_sec_planner.py). EDGAR submissions establish the filing accession, form and publication date. Supported requests include 10-K, 10-Q, 8-K and amendments. Event search checks full-text candidates against submissions. [SourceCache](../src/ingestion/sec_corpus.py) keeps the downloaded bytes and hash receipts in `.local/filingscope/live-sec/`.

For metrics, the service checks Company Facts against the selected period and accession, then identifies an [HTML cell or XBRL locator](../src/ingestion/sec_html_live.py). For disclosures, the [narrative reader](../src/runtime/narrative_qa.py) ranks HTML evidence and verifies quoted clauses. The publication cutoff controls eligibility independently of the reporting period. In the [Cisco replay](DEMO_COMPARISON_REPLAY.md), changing the cutoff from September 2 to November 24, 2026 made a November 17 filing eligible without changing the frozen bundle.

### Vietnam

The [provider](../src/runtime/vietnam_provider.py) accepts available catalog reports via `POST /api/vn/fetch`, supports [HOSE discovery](../src/ingestion/vn_hose_client.py) and registers uploads via `POST /api/vn/upload`. [VnPilotCache](../src/ingestion/vn_pdf_store.py) keeps the PDF by content hash and records versions in `.local/vn-pilot/registry.json`. Uploads require a valid `period_end` and accept `consolidated` or `parent` scope. A fact lookup needs an explicit `selected_source_id` for an undated upload. A pin still has to match the issuer and any known publication date must meet the cutoff.

For a direct Vietnamese lookup, FiSco can check several reported metrics in one period or one metric across several periods. It links each supported cell to a citation and identifies missing inputs in a `PARTIAL` response. With no supported cells it abstains. The provider does not perform currency conversion.

- The [table extractor](../src/ingestion/vn_table_extractor.py) reads native text and coordinates first. Scanned pages can use PaddleOCR with the optional package and verified model assets. Numeric conversion accounts for local separators, scale and row identity.
- Statement and [note table](../src/ingestion/vn_note_table_parser.py) readers preserve source pages. A consolidated statement and a parent-only statement are different scopes. A standalone quarter and a year-to-date period may share the same end date.
- [Narrative search](../src/ingestion/vn_narrative_index.py) uses local SQLite FTS5/BM25 and optional cached multilingual E5 embeddings. It can fuse ranks and rerank candidates. A quotation must match the source. Page and bounding-box information support reopening a PDF or cell crop where available.

### Storage and refresh

[Settings](../configs/settings.py) default both `METADATA_BACKEND` and `RETRIEVAL_BACKEND` to `postgres`. A missing database connection does not automatically enable local mode. Choose `-LocalOnly` explicitly for file-backed operation.

The [startup routine](../scripts/run_local_research.py) migrates the schema and can [import](../src/storage/metadata_store.py) SEC chunks and vectors plus available Vietnam filing and cell records when `chunk_metadata` is empty. Use `--no-auto-backfill` to disable that step. Once rows exist, use the [backfill command](OPERATOR_RUNBOOK.md#refreshing-postgresql) to import a changed bundle or later extractions. Raw PDFs remain on disk. A Vietnam upload can register metadata directly while PDF extraction and narrative retrieval continue to use the local cache.

## Financial calculation and verification

![Cisco free cash flow from operating cash and a signed capital outflow, with period, unit and citation checks.](assets/excalidraw/calculation.svg)

For [Cisco's FY2026 10-K](https://www.sec.gov/Archives/edgar/data/858877/000085887726000132/csco-20260725.htm), the frozen document is `CSCO_FY2026_10K`, accession `0000858877-26-000132`. The annual report PDF uses physical page 78, indexed internally as 77. The cash flow statement lists 2026, 2025 and 2024 side by side. The FY2026 column is the year ended July 25, 2026.

The operation plan requires operating cash flow and capital expenditure from that period. The [engine](../src/runtime/financial_operation_engine.py) reads the two cells, converts amounts to base units and evaluates `operating_cash_flow - abs(capital_expenditures)`. Its calculation node retains both cell IDs and the formula. The direct operation path records the operation and checks the cited answer. Missing a required cell prevents this calculation from succeeding.

The definition matters. An issuer-defined measure may differ from the standard formula. Even a correctly reopened source cannot establish that every interpretation is appropriate. [Worked examples](../README.md#worked-examples) and [benchmark caveats](BENCHMARKS.md) illustrate the distinction.

## Interfaces and deployment

| Surface | Availability and boundaries |
|---|---|
| Local workspace | [FastAPI](../scripts/run_local_research.py) on host loopback or a [Compose loopback port](OPERATOR_RUNBOOK.md#run-the-docker-workspace) serves the UI and local API. Inspect `GET /api/workspace` for configured sources. The live service enables watchlist polling, briefs and SEC peer comparisons. |
| Spreadsheet APIs | `/api/peer-grid.xlsx` requires live SEC. `/api/vn/export-xlsx` uses eligible Vietnam facts. The [exporter](../src/runtime/peer_grid_export.py) compiles supported calculation trees into Excel formulas with operand and source references. Export is a separate request. |
| Optional MCP | [stdio tools](MCP_SERVER.md) expose service operations to external clients. They can invoke the live SEC service independently of the web server. |
| Enterprise pilot | [FastAPI application](../src/enterprise/pilot_api.py) served by Uvicorn with OIDC, role checks, audit records and PostgreSQL jobs. [Compose](../deploy/docker-compose.yml) separates the API, database and EDGAR worker. |
| Experiments | [Qdrant](../src/retrieval/vector_store.py) and standalone retrieval experiments remain separate from the default workspace. [Milestone history](MILESTONE_HISTORY.md) records earlier designs. |

The [CI workflow](../.github/workflows/backend.yml) checks code, offline tests, PostgreSQL integration, OCR fixtures, spreadsheet recalculation and container builds. Deployment is separate. Earlier [overview](assets/fisco-architecture-overview-light.svg), [runtime](assets/fisco-runtime-verification-light.svg) and [storage](assets/fisco-storage-migration-light.svg) illustrations are retained as historical references.

### Run the Docker pilot

The [operator runbook](OPERATOR_RUNBOOK.md#run-the-docker-pilot) covers Compose configuration, the OIDC callback, readiness and role assignment.

## Project structure

| Directory | Contents |
|---|---|
| [`configs/`](../configs/) and [`scripts/`](../scripts/) | Settings, corpus definitions, launchers, import and evaluation commands |
| [`src/ingestion/`](../src/ingestion/), [`src/storage/`](../src/storage/) and [`src/retrieval/`](../src/retrieval/) | Source clients, PDF and HTML readers, metadata stores, indexes and rankers |
| [`src/agent/`](../src/agent/), [`src/decision/`](../src/decision/) and [`src/research/`](../src/research/) | Task budgets, financial plans, filing scope and specialist workers |
| [`src/runtime/`](../src/runtime/), [`src/ledger/`](../src/ledger/) and [`src/verification/`](../src/verification/) | Market-specific execution, calculations, evidence and claim checks |
| [`src/research_ui/`](../src/research_ui/), [`src/mcp/`](../src/mcp/) and [`src/enterprise/`](../src/enterprise/) | Local workspace, MCP tools and opt-in pilot |
| [`deploy/postgres/`](../deploy/postgres/) and [`tests/`](../tests/) | Database migrations and test suites |
