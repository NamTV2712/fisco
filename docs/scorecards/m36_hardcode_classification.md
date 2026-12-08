# M36 — Hardcode Classification, Scope Unification & Cache Isolation

- **Status:** `0` observed hard-scope violations across mandatory 10-case scope & cache matrix (`tests/test_m36_hard_scope_and_cache.py`)
- **Hosted LLM Spend:** `$0.00`

## 1. Hard Scope & Cache Contracts Unified in M36

1. **Unified `FilingScope` (`src/research/filing_scope.py`):**
   - Carries hard allowlist fields: `workspace_id`, `corpus_generation`, `pinned_document`, `explicit_form`, `allowed_documents`, `published_by` (`published_at <= knowledge_as_of`), `entities`, and `documents_by_entity`.
   - Enforces fail-closed checks in `FilingScope.contains(...)`, `ScopedFilingRetriever` (all page/chunk/note/table/statement/metadata methods), Round-1 `_retrieve_candidate_pages`, AND Round-2 `_retrieve_followup_pages` (fixed gap where Round-2 `requested_pages` checked `scope.documents` instead of narrowed/pinned `allowed_docs`).
   - Added `resolve_fiscal_period_window(fye_month, fiscal_year, period_label)` supporting Jun/Sep/Dec FYEs and strictly separating standalone `Q1..Q4` (`duration_months=3, is_ytd=False`) from cumulative `6M/9M/Q2 YTD` (`is_ytd=True`).
   - Added `FilingScope.resolve_multi(...)`, `missing_entities`, and `allocate_per_entity_budget(total_k)` so 2-issuer comparisons allocate per-side retrieval budgets and explicitly surface missing issuers instead of silently filling budget with 1 side.
2. **Permission- and Scope-Aware Cache (`src/runtime/llm_disk_cache.py`, `src/runtime/evidence_gated_llm_reader.py`):**
   - Added `CacheScopeContext` (`workspace_id`, `principal_role`, `corpus_generation`, `knowledge_as_of`, `pinned_document`, `policy_version`, `allowed_documents_sha256`) into `SqliteLLMCache.make_key(...)`.
   - Added pre-lookup `authorize_fn` check in `wrap_with_disk_cache(...)` so permission revocation denies BEFORE any cache hit (`PermissionError`).
   - Keyed `_BM25_DOC_CACHE` and `_SECTION_MAP_CACHE` with document SHA / `corpus_generation` via `_doc_cache_generation_token(...)`.

## 2. Complete Hardcode Classification Inventory

| File & Symbol | Classification | Description | M36 Action |
|---|---|---|---|
| `src/runtime/evidence_gated_llm_reader.py::_FINANCIAL_ACRONYM_EXPANSIONS["yoy"]` | `benchmark_shortcut_removed` | Contained fixed hardcoded years `"year over year 2024 2023 2022"` | **Removed** fixed years → `"year over year prior period comparative change"` |
| `src/runtime/evidence_gated_llm_reader.py::_SEC_TOPIC_SECTION_CUES` (`"grayson"`) | `benchmark_shortcut_removed` | Contained issuer/deal-specific keyword `"grayson"` (FinRank DVN deal) | **Removed** `"grayson"`; kept only general M&A accounting terms (`acquisition`, `merger`, `business combination`) |
| `src/runtime/evidence_gated_llm_reader.py::_FINANCIAL_ACRONYM_EXPANSIONS["retention"]` | `benchmark_shortcut_removed` | Contained Amex-specific wording `"card member retention remained high... cards-in-force"` | **Generalized** → `"retention attrition renewal rate customer active accounts"` |
| `src/runtime/evidence_gated_llm_reader.py::_FINANCIAL_ACRONYM_EXPANSIONS` (remaining keys: `ebitdax`, `fcfe`, `roic`, `ccc`, `rli`, `dd&a`, `sg&a`, `cogs`, etc.) | `accounting_rule` | Standard GAAP / oil-and-gas / financial-statement acronym glossary | **Kept** (domain-general accounting vocabulary) |
| `src/runtime/evidence_gated_llm_reader.py::_AST_MAX_NODES=64`, `_AST_MAX_DEPTH=12`, `max_pages=10`, `max_chars_per_page=3200`, RRF weights | `hyperparameter` | Bounded compute, latency, and token budgets | **Kept** (explicit runtime bounds) |
| `src/decision/company_catalog.py::DEFAULT_COMPANY_ALIASES` | `issuer_alias` | Legal name ↔ ticker ↔ compact SEC folder alias normalization | **Kept** (entity resolution registry) |
| `src/decision/period_value_parser.py`, `src/decision/financial_formulas.py`, `src/decision/capability_registry.py` | `accounting_rule` / `normalization` | Period parsing, sign/scale normalization, GAAP/VAS statement formulas, non-GAAP exclusion bridge gates | **Kept** (domain accounting rules) |
| `src/evaluation/filing_dev.py`, `src/evaluation/replay_comparison.py`, `src/evaluation/visible_vn.py`, `scripts/run_filing_evidence_replay.py` | `eval_policy` (FROZEN) | M6 frozen grader (`dd429c0f...`) | **Untouched** (locked invariant) |
| `src/evaluation/financial_conclusion_scorer.py::_METRIC_TOLERANCES` | `eval_policy` | Locked M35 dual-scorer metric rounding/unit tolerances | **Kept** (versioned eval policy) |

## 3. Mandatory 10-Case Hard-Scope Verification Matrix

| # | Scenario | Test Function (`tests/test_m36_hard_scope_and_cache.py`) | Result |
|---:|---|---|---|
| 1 | Issuer swap | `test_m36_01_issuer_swap_blocks_cross_issuer_chunks` | PASS (`0` violations) |
| 2 | Year shift | `test_m36_02_year_shift_query_expansion_has_no_hardcoded_years` | PASS (`0` violations) |
| 3 | Jun / Sep / Dec FYE | `test_m36_03_fiscal_period_resolution_jun_sep_dec_fye` | PASS (`0` violations) |
| 4 | Standalone Q vs YTD | `test_m36_04_standalone_quarter_vs_ytd_strict_separation` | PASS (`0` violations) |
| 5 | Same value in 2 columns | `test_m36_05_same_value_in_two_columns_preserves_distinct_period_binding` | PASS (`0` violations) |
| 6 | Renamed PDF | `test_m36_06_renamed_pdf_resolves_by_metadata_not_filename` | PASS (`0` violations) |
| 7 | Post-cutoff amendment | `test_m36_07_post_cutoff_amendment_blocked_fail_closed` | PASS (`0` violations) |
| 8 | Pinned PDF when other doc has answer | `test_m36_08_pinned_document_blocks_unpinned_doc_in_round1_and_round2` | PASS (`0` violations) |
| 9 | Cache hit after permission change | `test_m36_09_cache_checks_permission_before_hit_and_isolates_scopes` | PASS (`0` violations) |
| 10 | 2-issuer missing 1 side | `test_m36_10_two_issuer_missing_one_side_never_silently_masks_missing_issuer` | PASS (`0` violations) |
