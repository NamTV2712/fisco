# FiSco Financial Presentation Rules

1. **Editorial Research Note Hierarchy:** Every completed result renders as a structured research note—never a chat bubble:
   1. Disposition badge (`Evidence checked`, `Some information is unavailable`, `Insufficient evidence`, etc.) + Company · Period · Document · Cutoff metadata.
   2. Research question heading (`font-editorial`).
   3. Primary KPI Hero (derived calculation result, peer comparison spread, or verified reported figure).
   4. Direct analytical prose with safe `**bold**` parsing and clickable `[Source N]` citations.
   5. Sortable `@tanstack/react-table` verified financial table with right-aligned `tabular-nums`, contextual `<MetricTooltip>` formula definitions, and per-row PDF source buttons (`p.XX`).
   6. Optional Apache ECharts horizontal bar chart when 2+ comparable numeric values exist for the same metric.
   7. Expandable **Calculation & methodology** drawer showing exact backend Python Decimal formulas and per-operand `[Source N]` buttons (the UI never recomputes or fabricates backend results).
   8. Explicit **Evidence limitations** callout for `PARTIAL` / `ABSTAIN` / `UNSUPPORTED` / `REJECTED` responses using plain financial language (never raw internal reason codes or stack traces).
   9. Supporting sources strip, export/action toolbar, and contextual follow-up chips.

2. **Numerical Formatting & Integrity:**
   - All numeric figures enforce `font-variant-numeric: tabular-nums lining-nums`.
   - Raw backend numbers (e.g., `129637000000`) are formatted via `formatLocaleNumber()` without altering sign, currency, or scale.
   - Zero values (`0`) are strictly distinguished from unavailable/missing values (`—`).
   - Hypothetical scenarios and forecasts are always visually separated and explicitly labeled so they never masquerade as reported company results.

3. **Chart Restraint:** Apache ECharts charts use neutral gridlines, flat fills, zero 3D/gradient gimmicks, explicit units, meaningful tooltips, accessible `role="img"` labels, and an accompanying tabular view.
