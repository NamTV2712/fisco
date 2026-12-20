# FiSco Accessibility Audit Report (WCAG 2.2 Level AA)

## Automated DOM & Landmark Audit (12 Routes Verified)

Executed across `/`, `/architecture`, `/benchmarks`, `/docs`, `/glossary`, `/workspace/overview`, `/workspace/research`, `/workspace/companies`, `/workspace/documents`, `/workspace/analysis`, `/workspace/guides`, and `/workspace/settings` via Chrome Playwright (raw JSON archived in `.local/milestones/fisco-ui-rebuild/accessibility/a11y_audit.json`):

- **Single `<h1>` hierarchy:** `12 / 12` routes pass (`h1s == 1`).
- **Semantic Landmarks & Skip Link:** `12 / 12` routes render `<main id="main-content">` and a keyboard-focusable `<a href="#main-content">Skip to content</a>`.
- **Accessible Control Names:** `0` unlabeled buttons across all 12 audited routes (`unlabeledButtons == 0`).
- **Image Alt & Table Headers:** `0` images missing `alt` attributes; `0` tables missing `<th>` column headers.
- **Color Contrast (WCAG 2.2 AA >= 4.5:1):** All 18 Light and Dark foreground/background semantic pairs verified programmatically (`5.71:1`–`17.85:1`); dark-mode solid button fills (`--btn-primary-bg: #4f46e5`, `--btn-accent-bg: #4338ca`) provide `>= 6.29:1` contrast with white text.
- **Non-Color-Only Status Communication:** Disposition badges (`VERIFIED`, `PARTIAL`, `ABSTAIN`, `REJECTED`) pair semantic icons with clear text labels.
- **Keyboard & Dialog Focus:** `Ctrl+K` Command Palette, `Ctrl+/` Shortcuts, `Escape` dismissal, arrow-key palette navigation, and `role="dialog" aria-modal="true"` on all overlays.
- **Vietnamese IME Composition Safety (`UI-33`):** `compositionstart` / `compositionend` and `isComposing` guards prevent accidental submission during Telex/VNI typing.
- **Reduced Motion (`UI-39`):** Verified under `prefers-reduced-motion: reduce`; calm non-shimmer skeletons and short transitions (`<= 160ms`).
