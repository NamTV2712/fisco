# FiSco architecture

[Project overview](../README.md) · [Project structure](#project-structure) · [Execution](#agentic-financial-reasoning) · [Search](#hybrid-retrieval) · [Ingestion](#document-processing) · [Calculation](#financial-calculation-and-verification) · [Interfaces](#interfaces-and-deployment)

## System architecture

![The workspace chooses a frozen SEC, live SEC or Vietnamese filing provider. Each reads its own evidence and checks the result.](assets/excalidraw/system.svg)

The [local server](../scripts/run_local_research.py) accepts `POST /api/research`. A request supplies a question, language and source mode, with optional date or filing constraints. The server streams progress followed by a result or error as newline-delimited JSON. The mode selects the provider. The provider decides which evidence and calculations are available.

| Mode | Execution owner | What can change between requests |
|---|---|---|
| `frozen` | [Application adapter](../src/runtime/application.py) and [specialist graph](../src/agent/specialist_graph.py) | The loaded bundle stays fixed. A new generation requires promotion and restart. |
| `live_sec` | [LiveSecService](../src/runtime/live_sec.py) | New EDGAR filings may be eligible at a later publication cutoff. |
| `vn_filings` | [VietnamVasProvider](../src/runtime/vietnam_provider.py) | A fetched report, revision or selected upload can change the available evidence. |

**Reading the diagrams.** The shared output in this view describes a contract. The providers implement their own checks. LangGraph owns the frozen path. The live and Vietnam providers do not run every question through that graph. All six diagrams have [editable Excalidraw sources](assets/excalidraw/). Open a `.excalidraw` file in Excalidraw and export its matching SVG with the background and fonts included.

## Single-pass and agentic retrieval

![One retrieval followed by generation compared with a financial plan that can check for missing inputs.](assets/excalidraw/comparison.svg)

A one-pass design can answer a self-contained disclosure question. Computing free cash flow requires two inputs. A relevant operating cash flow paragraph alone cannot establish capital spending.

FiSco separates **which inputs are needed** from **how to find them**. A structured answer can finish immediately. A plan can also request evidence from several statements. The dashed arrow represents a conditional extra search where the selected policy supports it. The default PostgreSQL retriever runs one hybrid search per call. [Adaptive local policies](../src/retrieval/frozen_dense.py) can escalate when coverage is incomplete. The [standalone adaptive controller](../src/agent/adaptive_retrieval.py) is a separate bounded evaluation path.

## Agentic financial reasoning

![Frozen SEC LangGraph routes, specialist workers, evidence ledger, conditional reasoning and release decisions.](assets/excalidraw/routing.svg)

### Planning and routing

[FinancialQuestionPlan](../src/decision/financial_question_plan.py) represents the operation, periods, expected outputs and inputs. [FilingScope](../src/research/filing_scope.py) restricts eligible documents. When scope and verified cells suffice, the [operation engine](../src/runtime/financial_operation_engine.py) can answer a supported calculation before the general worker flow.

[ComplexityRouter](../src/agent/complexity_router.py) uses deterministic rules over [requirements](../src/decision/requirement_extractor.py) and filing coverage. Conditional edges in a LangGraph `StateGraph` assign an execution route and a `RouteBudget`. The defaults below are ceilings, not observed usage.

| Route | Graph steps | Retrieval calls | Tool calls | Model calls | Concurrency |
|---|---:|---:|---:|---:|---:|
| `FAST` | 4 | 2 | 3 | 1 | 1 |
| `RESEARCH` | 8 | 6 | 10 | 3 | 3 |
| `UNSUPPORTED` | 2 | 0 | 0 | 0 | 0 |

### Workers and stopping conditions

1. **Direct sources.** A supported lookup can read SEC Company Facts or a statement cell. A complete lookup needs neither ranked passages nor generated prose.
2. **Specialist orchestration.** A second `StateGraph`, [SpecialistResearchGraph](../src/agent/specialist_graph.py), coordinates filing searches, structured data and tables. The supervisor can use LangGraph `Send` to fan out filing tasks with a compatible retriever. Workers reuse evidence within the request.
3. **Coverage and arithmetic.** The evidence analyst looks for required inputs and conflicts. The research route can invoke a financial reasoner. The direct route can proceed to the writer. The [ledger](../src/ledger/evidence_ledger.py) relates evidence records, derived numbers and claims.
4. **Verification.** The [claim verifier](../src/verification/claim_verifier.py) and [response policy](../src/verification/response_policy.py) check citations and calculations. The graph allows at most one arithmetic correction and recheck. The result can be verified, partial, withheld or rejected. An unsupported route stops without tool calls.

**Optional recovery.** The [single-pass offline recovery](../src/runtime/offline_recovery.py) is disabled by default. When enabled, its candidate must pass acceptance checks. A configured [evidence-gated reader](../src/runtime/evidence_gated_llm_reader.py) can propose an answer for eligible unresolved cases. Unsupported claims can still be rejected. These are bounded alternatives to returning an incomplete answer.

**Language models.** The [configured model](../configs/end_to_end.py) is `openai/gpt-oss-120b` via Groq. The [grounded writer](../src/generation/grounded_writer.py) and [translation adapter](../src/generation/groq_translation.py) have different jobs. Translation can consume a model call even when retrieval is skipped. For live SEC and Vietnam, [structured intent fallback](../src/runtime/neuro_symbolic.py) can propose an interpretation when rules are inconclusive. Each provider still has to locate the evidence.

## Hybrid retrieval

![PostgreSQL scope filters, vector and keyword ranking, reciprocal rank fusion, optional cross-encoder and top-k selection.](assets/excalidraw/retrieval.svg)

The [PostgreSQL retriever](../src/retrieval/postgres_retriever.py) accepts document, market, publication and reporting-scope filters. In hybrid mode it queries two indexes over the same chunk identity.

- **Dense.** For 768-dimensional Nomic embeddings, pgvector orders by cosine distance using `<=>`. [Migration 007](../deploy/postgres/007_pgvector_hybrid_retrieval.sql) defines an HNSW index when the extension is available. Without pgvector, the retriever can compute cosine similarity over stored `embedding_json`. Hybrid search can still use keyword matches if there is no query vector.
- **Lexical.** PostgreSQL full-text search uses `websearch_to_tsquery('simple', ...)`, a GIN-indexed `tsvector` and `ts_rank_cd` for ranking. BM25 belongs to the local SQLite FTS5 path.
- **Fusion.** Each list contributes `1 / (60 + rank)` per chunk. A configured cross-encoder rescores up to the first 12 candidates. Lower-ranked candidates stay available if the caller requests more. The caller must still check whether a hit supports the claim.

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

The [provider](../src/runtime/vietnam_provider.py) accepts available catalog reports via `POST /api/vn/fetch`, supports [HOSE discovery](../src/ingestion/vn_hose_client.py) and registers uploads via `POST /api/vn/upload`. [VnPilotCache](../src/ingestion/vn_pdf_store.py) keeps the PDF by content hash and records versions in `.local/vn-pilot/registry.json`. A fact lookup needs an explicit `selected_source_id` for an undated upload. A pin still has to match the issuer and any known publication date must meet the cutoff.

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
| Local workspace | [ThreadingHTTPServer](../scripts/run_local_research.py) serves the UI and local API. Inspect `GET /api/workspace` for configured sources. The live service enables watchlist polling, briefs and SEC peer comparisons. |
| Spreadsheet APIs | `/api/peer-grid.xlsx` requires live SEC. `/api/vn/export-xlsx` uses eligible Vietnam facts. The [exporter](../src/runtime/peer_grid_export.py) compiles supported calculation trees into Excel formulas with operand and source references. Export is a separate request. |
| Optional MCP | [stdio tools](MCP_SERVER.md) expose service operations to external clients. They can invoke the live SEC service independently of the web server. |
| Enterprise pilot | [Starlette application](../src/enterprise/pilot_api.py) served by Uvicorn with OIDC, role checks, audit records and PostgreSQL jobs. [Compose](../deploy/docker-compose.yml) separates the API, database and EDGAR worker. |
| Experiments | [Qdrant](../src/retrieval/vector_store.py) and standalone retrieval experiments remain separate from the default workspace. [Milestone history](MILESTONE_HISTORY.md) records earlier designs. |

The [CI workflow](../.github/workflows/backend.yml) checks code, offline tests, PostgreSQL integration, OCR fixtures, spreadsheet recalculation and container builds. Deployment is separate. Earlier [overview](assets/fisco-architecture-overview-light.svg), [runtime](assets/fisco-runtime-verification-light.svg) and [storage](assets/fisco-storage-migration-light.svg) illustrations are retained as historical references.

## Project structure

| Directory | Contents |
|---|---|
| [`configs/`](../configs/) and [`scripts/`](../scripts/) | Settings, corpus definitions, launchers, import and evaluation commands |
| [`src/ingestion/`](../src/ingestion/), [`src/storage/`](../src/storage/) and [`src/retrieval/`](../src/retrieval/) | Source clients, PDF and HTML readers, metadata stores, indexes and rankers |
| [`src/agent/`](../src/agent/), [`src/decision/`](../src/decision/) and [`src/research/`](../src/research/) | Task budgets, financial plans, filing scope and specialist workers |
| [`src/runtime/`](../src/runtime/), [`src/ledger/`](../src/ledger/) and [`src/verification/`](../src/verification/) | Market-specific execution, calculations, evidence and claim checks |
| [`src/research_ui/`](../src/research_ui/), [`src/mcp/`](../src/mcp/) and [`src/enterprise/`](../src/enterprise/) | Local workspace, MCP tools and opt-in pilot |
| [`deploy/postgres/`](../deploy/postgres/) and [`tests/`](../tests/) | Database migrations and test suites |
