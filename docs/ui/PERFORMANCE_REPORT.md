# FiSco Frontend Performance Report

Measured offline in Chrome (`1536×864`) against live `scripts.run_local_research` on loopback (`127.0.0.1`), archived in `.local/milestones/fisco-ui-rebuild/performance/perf_metrics.json`.

## Measured Local Metrics

| Metric | Target | Measured |
|---|---|---|
| First Contentful Paint (FCP) | < 2,500 ms | **28–32 ms** |
| DOMContentLoaded | < 500 ms | **180–183 ms** |
| Full page load (`loadEventEnd`) | < 2,500 ms | **180–183 ms** |
| End-to-end Playwright networkidle wall time | < 2,500 ms | **~818–839 ms** |
| CSS bundle (`src/research_ui/research.css`) | Minimal | **37.80 kB** (`7.75 kB` gzip) |
| Combined offline JS (`src/research_ui/research.js`) | Single-file frozen server target | **3,001 kB** (`926.95 kB` gzip) |
| Unhandled browser errors / CSP errors | 0 | **0** |
| Duplicate in-flight submissions | 0 | **0** (`AbortController` + monotonic `reqId`) |

## Bundle Note & Frozen-Server Tradeoff

Because `scripts/run_local_research.py` is strictly frozen and serves only `/`, `/research.css`, and `/research.js`, Vite builds a single offline IIFE bundle (`inlineDynamicImports: true`) that includes the full Mozilla PDF.js renderer + offline PDF.js worker (~2.1 MB uncompressed) and Apache ECharts Canvas renderer (~550 kB uncompressed) alongside React 19 + TanStack Table + Lucide + Motion. On loopback/LAN with zero external CDN requests, FCP renders in ~30 ms and `DOMContentLoaded` completes in ~180 ms. If the backend ever expands static route serving in a future milestone, `vite.config.ts` can switch to ES module code-splitting to lazy-load PDF.js and ECharts chunks on demand.
