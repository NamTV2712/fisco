# FiSco UI Rebuild Plan

## Scope & Governing Constraints

- **Starting checkpoint:** Current working repository checkout (`e2ea21f` baseline, with frozen evaluation benchmarks from `c97344e`).
- **Final Override — Zero Backend Changes:** No Python source files, HTTP endpoints, response schemas, retrieval/verification pipelines, database configurations, tests, or benchmark artifacts were modified. All redesign goals are achieved cleanly in `frontend/`, compiled into `src/research_ui/`, plus brand assets and Pilot UI harmonization.
- **Section 9 — Desktop-First Scope:** Optimized for desktop and laptop research resolutions (`1280×720`, `1366×768`, `1440×900`, `1536×864`, `1920×1080`, `2560×1440+`). Dedicated mobile layouts and bottom navigation bars are excluded by directive.
- **Section 11 — Modern Stack & Craftsmanship:** React 19, TypeScript 5.8, Vite 6, Tailwind CSS v4, customized `cva` shadcn/ui primitives, Motion, Lucide React, TanStack Table, Apache ECharts, and Mozilla PDF.js.

## Executed Phases

| Phase | Deliverable | Status |
|---|---|---|
| 0 | Repository audit, frozen API snapshot, baseline screenshot capture | Complete |
| 1–2 | "Ledger Meridian" Midnight Blue + Electric Indigo identity, WCAG AA palette, SVG brand marks | Complete |
| 3–4 | React + TypeScript modular architecture, defensive API adapter, TanStack/ECharts/PDF.js components | Complete |
| 5–6 | Desktop 3-pane workspace shell, Command Palette (`Ctrl+K`), Public product website (13 routes) | Complete |
| 7–10 | Research composer with searchable company combobox, 15-state lifecycle & skeletons, Financial Research Note, live PDF.js Evidence Panel | Complete |
| 11–14 | Company Profiles + Statement Explorer, Document Library + 5-stage PDF upload, Compare, Analysis Studio, Watchlists, Library, Alerts, Pilot UI | Complete |
| 15–16 | 3-step optional Onboarding, 8-step synthetic Tutorial, 13 Help Guides, 14 Glossary tooltips, full EN/VI localization & Light/Dark/System themes | Complete |
| 17–20 | Offline Chrome Playwright E2E + A11y + Perf suite, visual screenshot inspection & polish pass, full `docs/ui/` suite, zero-backend-diff verification | Complete |
