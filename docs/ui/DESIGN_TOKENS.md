# FiSco Design Tokens

All tokens are defined as CSS custom properties in [index.css](file:///D:/Project/fisco/frontend/src/index.css) and mirrored for Enterprise Pilot in [pilot.css](file:///D:/Project/fisco/src/research_ui/pilot/pilot.css).

## Color Tokens (Light / Dark) — Obsidian Navy, Deep Teal-Emerald & Institutional Sapphire

| Token | Light | Dark | Contrast / Usage |
|---|---|---|---|
| `--bg-canvas` | `#f8f9fb` | `#090e1a` | Page canvas |
| `--bg-surface` | `#ffffff` | `#0f1628` | Cards, panels, research note |
| `--bg-subtle` | `#f1f4f9` | `#151f36` | Table headers, KPI block, code |
| `--bg-elevated` | `#ffffff` | `#141e35` | Modals, command palette, tooltips, mini assistant |
| `--ink-primary` | `#0b1324` | `#f1f5f9` | >= 14:1 on surface |
| `--ink-secondary` | `#334155` | `#cbd5e1` | >= 7.5:1 on surface |
| `--ink-muted` | `#475569` | `#94a3b8` | >= 5.7:1 on surface |
| `--border-default` | `#dfe5ef` | `#1e2d4a` | Structural dividers |
| `--border-strong` | `#c4cfdf` | `#314468` | Inputs, focus boundaries |
| `--brand-primary` | `#0f1d3d` | `#1d4ed8` | Primary institutional navy / sapphire identity |
| `--brand-accent` | `#1d4ed8` | `#60a5fa` | Links, active tabs, verified highlights |
| `--hero-italic-accent` | `#176b5b` | `#7be0c0` | Editorial italic highlight & deep teal-mint accent |
| `--btn-primary-bg` | `#0f1d3d` | `#1d4ed8` | Primary CTA fill (`#ffffff` text >= 7.2:1) |
| `--btn-accent-bg` | `#1d4ed8` | `#1d4ed8` | Accent CTA fill (`#ffffff` text >= 6.8:1) |
| `--positive` | `#0d6e4c` | `#34d399` | Verified status & positive delta |
| `--negative` | `#b42318` | `#f87171` | Negative delta & errors |
| `--warning` | `#92400e` | `#fbbf24` | Partial / Abstain / Holdout & loop notices |

## Atmospheric Stage & Motion Tokens

- **Atmospheric Stage (`.fisco-tina-stage`):** Deep Obsidian-Teal (`#0d181b -> #090e16`) with diffused Deep Teal (`rgba(23,107,91,0.44)`), Institutional Sapphire (`rgba(29,78,216,0.24)`), Warm Gold-Amber whisper (`rgba(222,162,102,0.20)`), masked 24px architectural dot-grid, and rim-lit elevated cards (`inset 0 1px 0 rgba(255,255,255,0.09)`).
- **Arc-Inspired Motion (`ARC_MOTION`):** `spring.smooth` (`0.4s, bounce: 0`) for panels/drawers/progress, `spring.snappy` (`0.26s, bounce: 0.12`) for button/micro feedback, `spring.morph` (`0.42s, bounce: 0.16`) for gliding `layoutId` tab indicators, plus calm `TextShimmer` and sweeping `.fisco-progress-beam` for long-running OCR / EDGAR queries (all honoring `prefers-reduced-motion`).

## Typography, Spacing & Radius Tokens

- **Fonts:** `--font-sans` (`Inter`, `Segoe UI`), `--font-serif` (`Cambria`, `Times New Roman`), `--font-mono` (`IBM Plex Mono`, `Cascadia Mono`, `Consolas`).
- **Spacing scale:** 4px base grid (`4, 8, 12, 16, 20, 24, 32, 40, 48, 64, 80`).
- **Layout dimensions:** Sidebar `244px` expanded / `64px` collapsed; Top bar `56px`; Evidence panel `400px–680px` resizable (default `500px`).
- **Concentric border radii:** Compact controls `6px`; Buttons/Inputs `8px`; Structural panels `10–12px`; Modals/Assistant `14–16px`; Showcase stage `20px`.
