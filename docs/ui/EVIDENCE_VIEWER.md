# FiSco Document & Evidence Viewer Architecture

Implemented in [PdfEvidenceViewer.tsx](file:///D:/Project/fisco/frontend/src/components/PdfEvidenceViewer.tsx).

## Technical Design (100% Offline & CSP Compliant)

The frozen backend enforces `Content-Security-Policy: default-src 'self'; object-src 'none'; frame-ancestors 'none'; base-uri 'none'`, which prohibits `<iframe>` embedding of `/api/filings/*.pdf` and `/api/vn/pdf/*.pdf`.

FiSco solves this cleanly with **Mozilla PDF.js (`pdfjs-dist`)**:
- `pdfjs-dist/legacy/build/pdf.worker.mjs` is bound directly to `globalThis.pdfjsWorker`, eliminating external CDN or worker URL fetches.
- Local PDFs are fetched same-origin via `fetch()` into a `Uint8Array` and rendered directly onto a high-DPI `<canvas>` (`window.devicePixelRatio`).
- Panel width is desktop-resizable via pointer drag (`380px`–`760px`, default `500px`), preserving the main research note and scroll position.

## Verification & Navigation Capabilities

- **Bidirectional Context:** Displays the supported claim text at the top of the panel alongside the exact cited value, financial period, reporting scope, accounting regime (`VAS-TT200`, `VAS-TT49`, `US-GAAP`), and filing date.
- **Physical Page Navigation & Zoom:** Direct jump to the cited page (`p.75`, `p.151`, etc.), Previous/Next page arrows, zoom controls (`50%`–`225%`), and Previous/Next source switching across multi-source answers.
- **Verified Bounding-Box Overlay:** When verified PDF coordinates (`bbox`, `page_width`, `page_height`) are returned by the backend (e.g., Vietnamese VAS PDFs), draws an aligned Electric Indigo bounding box over the exact source cell on the rendered PDF canvas—recalculating accurately across zoom changes. Never manufactures synthetic bounding boxes when coordinates are absent.
- **Vietnamese Source Cell Crop:** Displays the backend-cropped high-resolution PNG (`/api/vn/crop/*.png`) directly above the full PDF.js page for immediate visual verification.
- **Stale-Evidence Isolation (`UI-32`):** Starting any new query, switching to New Research, or reopening saved research clears and closes the previous Evidence Panel so old filing excerpts can never appear under an unrelated answer.
