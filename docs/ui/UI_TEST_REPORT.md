# FiSco UI Verification & Test Report

## Automated Test Suites Executed

### 1. Core Desktop & Live Filing E2E Suite (`verify_ui_suite.py`)
- **Result:** **49 / 49 PASSED, 0 FAILED** (`.local/milestones/fisco-ui-rebuild/test-results/e2e_summary.json`)
- Covers: Desktop sweep (`1366×768`, `1536×864`, `1920×1080`, `2560×1440`), Landing EN/VI/Dark + interactive synthetic demo, all 12 public deep-dive routes, ECharts benchmark charts & TanStack tables, live offline US SEC `Cisco FY2026 Total Assets` + live Mozilla PDF.js Page 75 canvas (`444×578`), live US SEC `FY2030` abstention + stale evidence isolation, live Vietnam VAS `FPT FY2024 Net Revenue` + cell crop PNG + PDF.js Page 151 canvas (`444×249`), live Vietnam `VCB vs TCB` comparison + TanStack Table + ECharts horizontal bar chart (`896×135`), all 10 workspace routes, saved research zero-regeneration reopen, `Ctrl+K` Command Palette, `Ctrl+/` Shortcuts, 8-step interactive tutorial, browser refresh persistence, and zero console/page/CSP/HTTP errors.

### 2. Extended Full-Plan, Accessibility & Performance Suite (`verify_full_plan.py`)
- **Result:** **28 / 28 PASSED, 0 FAILED** (`.local/milestones/fisco-ui-rebuild/test-results/full_plan_e2e_summary.json`)
- Covers: All 6 desktop resolutions (`1280×720`, `1366×768`, `1440×900`, `1536×864`, `1920×1080`, `2560×1440`), FCP/DOMContentLoaded performance telemetry, 3-step First-Time Onboarding complete & skip (`UI-02`, `UI-03`), searchable Company Combobox (`UI-06`), Vietnamese IME composition safety (`UI-33`), 12-category dynamic variable Templates, Deterministic Decimal Calculation Drawer (`UI-12`, Cisco cash share `5.57%`), PDF.js 115% zoom (`UI-14`, `UI-38`), Company Profile & 5-tab Statement Explorer, invalid non-PDF upload error recovery (`UI-18`), Watchlist add/remove (`UI-27`), 12-route automated A11y audit, and `prefers-reduced-motion: reduce` (`UI-39`).

### 3. Backend Regression Tests
- `pytest tests/test_local_research.py tests/test_research_security.py -q` → **23 passed in 7.88s**.
- Mobile-specific scenario `UI-30` is intentionally excluded per **Section 9 (Desktop-First Override)**.
