# FiSco Frontend ↔ Frozen Backend API Integration Map

All transport logic is centralized in [api.ts](file:///D:/Project/fisco/frontend/src/lib/api.ts), strictly preserving every frozen endpoint contract in `scripts/run_local_research.py` and `src/enterprise/pilot_api.py`.

| Endpoint | Method | Consumer | Notes & Defensive Normalization |
|---|---|---|---|
| `/api/workspace` | `GET` | `App.tsx`, `Settings`, `Coverage` | Detects `live_sec_enabled`, `vn_enabled`, local SEC `companies`, `documents`, `available_policies` |
| `/api/research` | `POST` (NDJSON) | `App.tsx`, `WorkspaceResearch` | Streams real `progress` stages + final `result`; `AbortController` + monotonic `reqId` prevents stale overwrites; `normalizeResearchResult()` safely defaults omitted VN fields (`coverage`, `calculations`, `attempts`, `scopes`, `usage`) |
| `/api/vn/sources` | `GET` | `App.tsx`, `Documents`, `Companies` | Dynamic Vietnamese filing inventory (replaces hardcoded static dropdowns) |
| `/api/vn/top50` | `GET` | `App.tsx`, `Companies`, `CommandPalette` | Live Vietnamese HOSE Top-50 issuer catalog |
| `/api/vn/upload` | `POST` | `ResearchComposer`, `Documents` | Base64 PDF upload (`<= 38 MB`) with client-side extension/size validation |
| `/api/filings/*.pdf` & `/api/vn/pdf/*.pdf` | `GET` | `PdfEvidenceViewer` | Same-origin `fetch()` → `Uint8Array` → Mozilla PDF.js `<canvas>` (100% CSP `default-src 'self'` compliant) |
| `/api/vn/crop/*.png` | `GET` | `PdfEvidenceViewer` | High-resolution Vietnamese source table cell crop PNG |
| `/api/evidence/read` | `POST` | `PdfEvidenceViewer` | Loads structured SEC HTML section context when Live SEC is enabled |
| `/api/export/one-pager` | `POST` | `WorkspaceResearch`, `Library` | Generates printable Executive One-Pager HTML opened in a new blob tab |
| `/api/peer-grid` & `/api/peer-grid.xlsx` | `POST` | `CompareScreen` | Multi-quarter peer comparison table, ECharts trend series, and Excel export |
| `/api/v1/explain-margin-change` | `POST` | `AnalysisStudioScreen` | Product/gross margin attribution bridge |
| `/api/scenarios` | `POST` | `AnalysisStudioScreen` | Hypothetical revenue/cost stress scenarios & 5×5 heatmap |
| `/api/forecast` | `POST` | `AnalysisStudioScreen` | 80% prediction interval revenue forecast |
| `/api/filing-diff` | `POST` | `AnalysisStudioScreen` | Quarter-over-quarter filing disclosure redline |
| `/api/research/compare` | `POST` | `AnalysisStudioScreen` | Diagnostics-only Retrieval Policy Lab (hidden from default research UI) |
| `/api/alerts/rules/evaluate` | `POST` | `AlertsScreen` | On-demand manual threshold rule evaluation |
