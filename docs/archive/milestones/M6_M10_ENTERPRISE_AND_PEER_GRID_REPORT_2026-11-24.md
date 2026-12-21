# FilingScope M6–M10 Implementation, Live SEC Acceptance & Enterprise Architecture Report (2026-11-24)

**Status:** M6 (verification/planner/fact binding/official MCP SDK parity), M7 (8-quarter peer grid + standalone YTD derivation + XLSX export), M8 (watchlists, dual-event `8-K`+`10-Q` monitor, idempotent alerts, scoped MD&A 4-arm RAG, approval-gated weekly briefs), M9 (OIDC/RBAC, durable SQLite/PostgreSQL job queue, single EDGAR acquisition owner, verified backup/restore, Linux Docker Compose), and M10 (pre-registered coverage/chaos/load measurement harness) are implemented and verified.  
**Sealed data & protocol status:** Performance Food Group (**PFGC**, CIK `0001618673`) remains strictly blocked across pinned UI, Live SEC, MCP, peer grid, watchlists, and M10 exposure registers. The 45-question FinanceBench validation split remains untouched (`statement` retained as serving default).

---

## 1. M6 — Verification Planner, Strict Fact Binding, Evidence-vs-Telemetry Separation & Official MCP SDK Parity

- **Typed Bilingual Multi-Issuer / Explicit-Period Planner (`src/runtime/live_sec_planner.py`):**
  - Produces canonical language-independent plans over `(entities, metrics, periods, operation, requested_currency, reporting_basis, knowledge_as_of)` — English and Vietnamese paraphrases hash to the exact same `plan_sha256`.
  - Routes explicit periods strictly to `CompanyFactsResolver.resolve()` + standalone-quarter YTD derivation; reserves `resolve_latest()` strictly for latest-value requests.
  - Verifies at both **cell level** (`verified` / `missing` / `incomparable` with typed reason) and **question level** (releases `VERIFIED` only when every required entity, operand, and unit is verified; preserves partial verified cells for grid display).
- **Strict Fact-to-HTML-Cell Binding (`src/ingestion/sec_html_live.py`, `src/runtime/sec_fact_engine.py`):**
  - Removed the loose HTML block fallback (`html_blocks[0]`).
  - Matches accession, XBRL concept, context period, unit, and normalized value via Inline XBRL (`<ix:nonFraction>`) or scale-verified HTML table rows/columns (`locator_type = "html_table_cell"`). When only Company Facts can be established, emits explicit `locator_type = "xbrl_fact"` (`binding_method = "xbrl_company_facts_only"`).
- **Evidence vs Telemetry Separation (`src/ingestion/sec_corpus.py`, `src/runtime/live_sec.py`):**
  - Computes stable `evidence_fingerprint` (`sha256:...`) over `(status, plan, answer, cells, sources minus volatile checked_at, source_hashes, knowledge_as_of, policy, revision_policy)`.
  - Stores `wall_time_ms`, `checked_at`, `network_checks`, `cache_events`, and truthful `freshness_label` (`fresh_from_sec`, `revalidated_live_sec`, `served_from_cache`, `offline_cache_replay`) separately under `telemetry`.
- **Official Python MCP SDK + Real CLI Subprocess Parity (`pyproject.toml`, `uv.lock`, `scripts/live_sec_cli.py`, `scripts/verify_live_sec_parity.py`):**
  - Locked `mcp==1.12.4` under `[project.optional-dependencies] mcp` and `openpyxl==3.1.5` in `uv.lock`.
  - Verified byte-identical parity on real SEC Cisco `0000858877-26-000185` across **App HTTP (`/api/research`)**, **Real CLI subprocess (`scripts.live_sec_cli`)**, and **Official MCP SDK (`mcp.ClientSession` + `stdio_client` -> `FastMCP`, no `--no-sdk`)** with zero Groq API key:
    - `evidence_fingerprint`: `sha256:f65993ee90253eeb653a0b5611a39c8eb06142966a528acc0e9f896a6a1ff5a9`
    - `evidence_locator`: `html_table_cell` (`inline_xbrl_cell`, `us-gaap:Assets`, `table_index=8`, `table_row=17`, `table_column=2`, `row_label="TOTAL ASSETS"`)
    - `source_sha256`: `sha256:184dbb1f0f1506bff480577eae32d55d06f35e2c10e5771ec1b08977786b0bd6`

### Live SEC M6 Acceptance Probe (2026-11-24)
- **Question:** *"Compare Cisco and PepsiCo revenue and operating margin for Q2 FY2025"* (`knowledge_as_of = 2026-11-24`)
- **Result:** `VERIFIED` (`4` cells), `comparability_flags = ['non_coterminous_fiscal_calendar', 'unequal_quarter_length']`, `ranking_suppressed = true`:
  - `CSCO revenue` (`2024-10-27..2025-01-25`, `91d`): **`USD 13,991 million`**
  - `CSCO operating_margin` (`2024-10-27..2025-01-25`, `91d`): **`22.25%`**
  - `PEP revenue` (`2025-03-23..2025-06-14`, `84d`): **`USD 22,726 million`**
  - `PEP operating_margin` (`2025-03-23..2025-06-14`, `84d`): **`7.87%`**
  - `evidence_fingerprint`: `sha256:4719dade825ec417c54ca8fbd30ea43536fea855f09ab5688437c63a669f99fa`

---

## 2. M7 — Eight-Quarter Peer Grid, Standalone Quarter Derivation & XLSX Export

- **8 Initial KPIs (`src/runtime/peer_grid.py`):** `revenue`, `cost_of_revenue`, `operating_income`, `operating_cash_flow`, `total_assets`, `gross_margin`, `operating_margin`, `yoy_revenue_growth` (12 quarters fetched -> 8 quarters displayed with YoY growth and YoY margin changes in `pp`).
- **Standalone Quarters & Comparability:** Native exact intervals preferred; derives Q2, Q3, and Q4 additive flows from consecutive fiscal YTDs with matching issuer, scope, currency, fiscal start, and taxonomy while preserving both operand citations/accessions. Flags 52/53-week years, unequal quarter lengths, non-coterminous calendars, and currency mismatches while suppressing misleading rankings.
- **Amendments & Filing-Level Fallback:** Supports `as_originally_reported` and `latest_known_by_cutoff`; unrelated disclosure amendments leave financial cells on their valid source accession; filing-level HTML table fallback records `concept_mapping_version` and emits `ambiguous_issuer_concept_mapping` on ambiguity.
- **Live SEC M7 Acceptance Case (PepsiCo FY2024 Q2 Standalone Operating Cash Flow):**
  - Derived standalone **Q2 FY2024 (`2024-03-24..2024-06-15`, `84d`, `12_week_quarter`)**: `1,315,000,000 - (-1,041,000,000)` = **`USD 2,356 million`** (`derived = true`, `derivation_method = "ytd_difference"`).
  - Downloadable example workbook exported directly from live SEC EDGAR filings: [`docs/examples/pepsico_q2_fy2024_ocf_grid.xlsx`](../../examples/pepsico_q2_fy2024_ocf_grid.xlsx) (contains `Peer Grid`, `Operands`, and `Provenance` tabs with exact numeric value `2356.0`, live Excel formula `=Operands!F...-Operands!F...`, units `USD millions`, and both source accessions `0000077476-24-000042` and `0000077476-24-000017`).

---

## 3. M8 — Watchlists, Dual-Event Monitor, Idempotent Alerts, MD&A 4-Arm RAG & Weekly Briefs

- **Watchlists & Deduplicated 15-Minute Monitor (`src/runtime/watchlist_monitor.py`):** Saves peer groups by CIK, enforces PFGC exclusion, deduplicates overlapping watchlists by CIK, tracks `acceptance_time`, `first_observed_at`, `ingestion_completed_at`, and `published_at`, and links `8-K` Item `2.02` earnings releases with subsequent `10-Q`/`10-K` filings for the same reporting period.
- **Live SEC M8 Acceptance Probe (Cisco Nov 12 `8-K` + Nov 17 `10-Q`):**
  - `period = 2026-10-24` (`dual_source_period = true`): linked `8-K` (`0000858877-26-000170`, filed `2026-11-12`, `earnings_release_8k`) + `10-Q` (`0000858877-26-000185`, filed `2026-11-17`, `authoritative_periodic_filing`).
  - `period = 2026-07-25` (`dual_source_period = true`): linked `8-K` (`0000858877-26-000106`, filed `2026-08-12`) + `10-K` (`0000858877-26-000132`, filed `2026-09-02`).
- **Idempotent Change Alerts (`src/runtime/change_alerts.py`):** Supports `new_earnings_filing`, `kpi_threshold_crossed`, and `published_value_changed` with linked revisions; verified **100 duplicate deliveries -> 1 visible alert**.
- **Scoped MD&A Driver RAG + 4-Arm Replay (`src/runtime/mda_driver_rag.py`):** Evaluates `statement`, `hybrid_statement`, `hybrid_statement_rerank`, and `reviewer_selected` on fixed budget/corpus/verifier; publishes exact Decimal `pp` arithmetic and withholds unverified drivers (`driver_not_verified_in_filing`).
- **Weekly Brief Workflow (`src/runtime/weekly_brief.py`):** Sentence-level evidence links, automatic financial-claim recheck on analyst edits (blocking hallucinated edits), specific-revision reviewer approval, viewer-only access to approved revisions, plus print-ready HTML and source-linked XLSX exports.

---

## 4. M9–M10 — Self-Hosted Enterprise Pilot & Pre-Registered Measurement Harness

- **M9 Enterprise Architecture (`src/enterprise/`, `deploy/`):**
  - `auth_rbac.py`: OIDC Core ID-token validation (`iss`, `aud`, `exp`, `sub`, signature) + server-side workspace RBAC (`viewer`, `analyst`, `reviewer`, `administrator`) + administrator-only `hosted_models_enabled`.
  - `job_queue.py`: Durable SQLite WAL queue mirroring `deploy/postgres/001_enterprise_schema.sql` (`FOR UPDATE SKIP LOCKED`), idempotency keys, crash lease reclaim, cross-process `SingleAcquisitionOwner` (2 req/s fair-access lock + accession deduplication), and OpenTelemetry-aligned `ExecutionTrace`.
  - `backup_restore.py`: SHA-256-verified backup and fresh-host restore verification opening every approved brief and checking every cited source blob.
  - `deploy/docker-compose.yml` + `deploy/Dockerfile`: Linux multi-container pilot (`postgres:17-alpine`, `api`, dedicated `edgar-worker`, shared `sec_volume`) while preserving Windows `.\demo.ps1`.
- **M10 Measurement Harness (`src/evaluation/m10_harness.py`):**
  - Exposure register enforcing dev/eval/PFGC separation and distinct `script_generated_reference` vs `independently_reviewed_answer` labels.
  - Coverage & stratified 300-cell audit sampler (`direct`, `derived`, `missing`, `incomparable` + both denominators).
  - Simulated freshness/recovery chaos suite (labeled `monitoring_mode: "simulated_arrival"`): verified 100 duplicate deliveries -> 1 visible alert, interrupted worker job reclaim, and 100% fresh-host restore of approved briefs & cited blobs.
  - Concurrent warm load harness separating warm grid p50/p95 (`< 2s` gate), evidence opening, and brief generation latencies.

---

## 5. Remaining Operational & Human Gates (Explicitly Open)
1. **Live 25-issuer × 8-quarter × 8-KPI (`1,600`-cell) production replay & 300-cell independent human audit** (plus 120-task frozen enterprise AI evaluation & 20-user 30-minute declared-host load run).
2. **Practitioner productivity study** (3–5 FP&A/IR analysts with counterbalanced SEC+Excel vs FilingScope tasks; analyst time savings remain unmeasured until run).
3. **Existing demo/acceptance gates:** clean-host Windows `.\demo.ps1` rehearsal and independent human reviewer sign-off prior to opening sealed PFGC.
