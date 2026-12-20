# FiSco Component Library

All UI components are implemented in TypeScript under `frontend/src/components/` and styled exclusively with FiSco design tokens.

| Component | Source | Purpose & Key Capabilities |
|---|---|---|
| `BrandMark` | [primitives.tsx](file:///D:/Project/fisco/frontend/src/components/ui/primitives.tsx) | Inline SVG geometric F + filing fold mark (16–48px, theme-aware) |
| `Button` | [primitives.tsx](file:///D:/Project/fisco/frontend/src/components/ui/primitives.tsx) | `cva` variants (`primary`, `accent`, `secondary`, `ghost`, `danger`) and sizes (`sm`, `md`, `lg`, `icon`) |
| `Badge` | [primitives.tsx](file:///D:/Project/fisco/frontend/src/components/ui/primitives.tsx) | Restrained semantic badges (`neutral`, `brand`, `positive`, `warning`, `negative`) |
| `Panel` | [primitives.tsx](file:///D:/Project/fisco/frontend/src/components/ui/primitives.tsx) | Hairline-bordered surface container without generic drop-shadow overload |
| `HighlightedExcerpt` | [primitives.tsx](file:///D:/Project/fisco/frontend/src/components/ui/primitives.tsx) | Pure React `<mark>` citation excerpt highlighter (zero `dangerouslySetInnerHTML`) |
| `MetricTooltip` | [primitives.tsx](file:///D:/Project/fisco/frontend/src/components/ui/primitives.tsx) | Contextual financial glossary hover/focus popover linked to 14 standard formulas |
| `FinancialTable` | [FinancialTable.tsx](file:///D:/Project/fisco/frontend/src/components/FinancialTable.tsx) | `@tanstack/react-table` sortable/filterable financial table with sticky headers & `tabular-nums` |
| `HorizontalComparisonChart` / `BenchmarkBarChart` / `PeerTrendEChart` | [FinancialChart.tsx](file:///D:/Project/fisco/frontend/src/components/FinancialChart.tsx) | Tree-shaken Apache ECharts Canvas visualizations with Light/Dark sync & `ResizeObserver` |
| `PdfEvidenceViewer` | [PdfEvidenceViewer.tsx](file:///D:/Project/fisco/frontend/src/components/PdfEvidenceViewer.tsx) | Resizable side panel running offline Mozilla PDF.js `<canvas>`, zoom, page stepping, bbox overlay, VN cell crops |
| `CommandPaletteModal` | [Overlays.tsx](file:///D:/Project/fisco/frontend/src/components/Overlays.tsx) | `Ctrl/Cmd+K` global navigation, company lookup, saved history & actions |
| `OnboardingModal` | [Overlays.tsx](file:///D:/Project/fisco/frontend/src/components/Overlays.tsx) | 3-step optional first-time setup (Language/Market, Starting Task, Interactive Source Demo) |
| `TemplatesModal` | [Overlays.tsx](file:///D:/Project/fisco/frontend/src/components/Overlays.tsx) | 12-category research template library with live `[company]` and `[period]` substitution |
| `InteractiveTutorialModal` | [Overlays.tsx](file:///D:/Project/fisco/frontend/src/components/Overlays.tsx) | 8-step synthetic financial research walkthrough (`$0` API cost) |
| `KeyboardShortcutsModal` & `FeedbackModal` | [Overlays.tsx](file:///D:/Project/fisco/frontend/src/components/Overlays.tsx) | `Ctrl+/` shortcut reference and local-only clipboard issue reporter |
