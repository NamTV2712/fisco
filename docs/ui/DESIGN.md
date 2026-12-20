# FiSco — DESIGN.md

Reusable design specification for the FiSco AI Financial Research Platform.

## 1. Visual Identity & Creative Direction
- **Product Character:** Institutional financial research software combining Linear's interface precision, Stripe/Ramp's clear technical storytelling, Koyfin's analytical density, Perplexity's inline source-driven answering, NotebookLM's document grounding, and TINA's calm atmospheric hero showcase.
- **Core Palette:** Neutral alabaster light canvas (`#f8f9fb`), obsidian dark canvas (`#090e1a`), Midnight Obsidian Navy (`#0f1d3d`) for primary actions, Institutional Sapphire (`#1d4ed8` / `#60a5fa`) for active highlights & links, Deep Teal-Emerald (`#176b5b` / `#7be0c0`) for editorial emphasis & verified financial grounding, and Amber (`#92400e` / `#fbbf24`) strictly for partial/abstention disclosures.
- **Typography:**
  - Editorial display headings (Landing & Architecture): Serif (`Cambria` / `Source Serif 4`), tight tracking (`-0.03em`), italic accent for emotional contrast.
  - Workspace UI & financial tables: `Inter` / system sans with `font-variant-numeric: tabular-nums lining-nums` on every financial figure.
  - Formulas, tickers, SHA-256 hashes, MCP tool IDs: `IBM Plex Mono` / monospace.

## 2. Surfaces, Spacing, Radii & Icons
- **4px spacing scale:** `4, 8, 12, 16, 20, 24, 32, 40, 48, 64, 80`.
- **Concentric radii:** Compact controls `6px`; Buttons & inputs `8px`; Cards & structural panels `10–12px`; Modals & floating assistant `14–16px`; Hero showcase stage `20px`.
- **Borders before shadows:** Prefer 1px neutral hairlines (`--border-default`) for resting structure; reserve elevation shadows strictly for floating layers (menus, dialogs, command palette, assistant drawer, hero showcase).
- **Icons:** Single consistent `lucide-react` outline library (`strokeWidth={1.65}`), 16px inline / 18px navigation / 20px controls. Plain icon beside label — avoid wrapping every icon in decorative colored tiles.

## 3. Motion & Interaction Physics
- Grounded in Arc UI motion tokens (`ARC_MOTION`):
  - `spring.smooth` (`0.4s, bounce: 0`) — drawers, panels, accordions, progress states (never overshoots truth).
  - `spring.snappy` (`0.26s, bounce: 0.12`) — tactile button presses, micro-toggles.
  - `spring.morph` (`0.42s, bounce: 0.16`) — gliding `layoutId` tab & sidebar indicators.
- Every continuous animation (progress beams, shimmer text, orbital indicators, parallax) has a `prefers-reduced-motion` fallback.

## 4. Strict Anti-AI-Slop Rules
- **Reject:** Purple/cyan neon gradients across surfaces, floating glowing orbs, ubiquitous glassmorphism, emoji UI icons, generic AI sparkles, fake user counters/testimonials, synthetic market prices, and exposing raw git hashes or internal repo jargon on customer-facing pages.
- **Require:** Real backend-driven financial tables, honest holdout disclosure alongside calibrated accuracy, fail-closed `ABSTAIN` communication, instant PDF.js source reopening, and zero backend modifications for frontend polish.
