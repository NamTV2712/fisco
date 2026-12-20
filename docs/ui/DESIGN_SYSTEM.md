# FiSco Design System — "Ledger Meridian"

## 1. Visual Direction & Scope

- **Design Identity:** Restrained editorial financial research platform combining institutional clarity (Stripe / Linear), analytical precision (Koyfin / AlphaSense), and source-driven verification (Perplexity).
- **Device Scope (Desktop-First):** Engineered for desktop and laptop resolutions (`1366×768`, `1536×864`, `1920×1080`, `2560×1440+`), resizable split panels, dense tabular data, keyboard workflows (`Ctrl+K`, `Ctrl+/`, `Ctrl+Enter`, `Escape`), and side-by-side PDF.js document inspection. Dedicated mobile layouts and mobile bottom bars are intentionally out of scope.
- **Anti-AI-Slop Standards:** No neon gradients, glassmorphism clutter, decorative floating orbs, emoji icons, generic 3-column bento marketing cards inside the workspace, fake user counters, or default unmodified shadcn/ui skins.

## 2. Brand Identity

SVG brand assets are authored in `src/research_ui/assets/brand/` and inline-embedded via `<BrandMark />` in `frontend/src/components/ui/primitives.tsx` for offline CSP compatibility:
- `fisco-mark.svg` — Geometric `F` + filing fold mark recognizable from `16px` to `48px`.
- `fisco-wordmark-light.svg` / `fisco-wordmark-dark.svg` — Horizontal lockups.
- `fisco-monochrome.svg` — Monochrome print/export variant.

## 3. Color Palette (WCAG 2.2 AA Verified)

Defined in `frontend/src/index.css` (and mirrored in `src/research_ui/pilot/pilot.css`):

| Semantic Token | Light Theme | Dark Theme | Role |
|---|---|---|---|
| `--bg-canvas` | `#f6f8fb` | `#0b1020` | Application canvas |
| `--bg-surface` | `#ffffff` | `#11182d` | Primary panels & financial notes |
| `--bg-subtle` | `#eff3f9` | `#17213a` | Secondary fills, table headers, KPI strip |
| `--bg-hover` | `#e7edf6` | `#1d2947` | Interactive hover surface |
| `--ink-primary` | `#0f172a` | `#edf2fa` | Primary headings & figures |
| `--ink-secondary` | `#334155` | `#b8c4dc` | Body copy & secondary labels |
| `--ink-muted` | `#4d5b70` | `#8f9fbc` | Supporting metadata & captions |
| `--border-default` | `#dce3ee` | `#243154` | Hairline structural dividers |
| `--border-strong` | `#c2cddf` | `#364673` | Form controls & elevated borders |
| `--brand-primary` | `#1b2a5e` | `#4f46e5` | Institutional Midnight Navy / Indigo |
| `--brand-accent` | `#4338ca` | `#818cf8` | Active tabs, citation tags, links |
| `--btn-primary-bg` | `#1b2a5e` | `#4f46e5` | Solid primary button fill (`>= 6.29:1` white text) |
| `--btn-accent-bg` | `#4338ca` | `#4338ca` | Solid accent button fill (`>= 7.5:1` white text) |
| `--positive` | `#0f6d48` | `#4ade80` | Verified status & positive variance |
| `--negative` | `#b42318` | `#f87171` | Negative variance & error recovery |
| `--warning` | `#9a5508` | `#fbbf24` | Partial evidence, abstentions, holdout disclosures |

## 4. Typography & Bilingual Diacritics

- **UI Sans (`--font-sans`):** `Inter`, `Segoe UI`, system-ui sans-serif.
- **Editorial Serif (`--font-serif`):** `Cambria`, `Times New Roman`, `Segoe UI`, serif (explicitly avoids Windows `Georgia`, which degrades Vietnamese precomposed diacritics).
- **Technical Mono (`--font-mono`):** `IBM Plex Mono`, `Cascadia Code`, `Consolas`, monospace.
- **Financial Numerals:** All figures, table values, and formula operands enforce `font-variant-numeric: tabular-nums lining-nums`.

## 5. Component & Library Stack

- **Core:** React 19, TypeScript 5.8, Vite 6, Tailwind CSS v4 (`@tailwindcss/vite`).
- **Primitives:** Customized `cva` + `tailwind-merge` components (`Button`, `Badge`, `Panel`, `Input`, `Select`, `HighlightedExcerpt`) in `frontend/src/components/ui/primitives.tsx`.
- **Icons:** `lucide-react` (14px–20px consistent stroke iconography).
- **Motion:** `motion/react` (restrained opacity/translate transitions on dialogs; respects `prefers-reduced-motion`).
- **Financial Tables:** `@tanstack/react-table` (`frontend/src/components/FinancialTable.tsx`) with sorting, filtering, sticky headers, and right-aligned tabular columns.
- **Financial Charts:** `echarts` (`frontend/src/components/FinancialChart.tsx`) tree-shaken (`BarChart`, `LineChart`, `CanvasRenderer`) with Light/Dark theme synchronization and `ResizeObserver`.
- **Document Evidence Viewer:** `pdfjs-dist` (`frontend/src/components/PdfEvidenceViewer.tsx`) rendering real local PDFs from `/api/filings/*.pdf` and `/api/vn/pdf/*.pdf` onto `<canvas>` inside CSP `default-src 'self'` with zoom, page navigation, verified bounding-box overlay, and Vietnamese cell crop previews.
