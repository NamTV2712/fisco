# FiSco Information Architecture

FiSco uses hash routing (`#/...`) to cleanly separate the public product discovery website from the desktop research workspace while keeping full compatibility with the frozen 3-route static server.

```text
FiSco
├── Public Product Website
│   ├── #/                        Landing page & interactive synthetic demo
│   ├── #/architecture            Interactive 8-module system architecture & trace
│   ├── #/how-it-works/us-sec     U.S. SEC EDGAR, XBRL & 10-K/10-Q pipeline
│   ├── #/how-it-works/vietnam    Vietnam VAS PDF/OCR & point-in-time cutoff simulator
│   ├── #/methodology             Deterministic Decimal math & fail-closed verification
│   ├── #/benchmarks              Pinned c97344e Benchmark Center (ECharts + TanStack)
│   ├── #/coverage                Live workspace inventory & capability summary
│   ├── #/examples                12 synthetic financial research examples
│   ├── #/docs                    13 practical user guides
│   ├── #/glossary                15 financial metric definitions & formulas
│   ├── #/about                   Responsible AI principles
│   ├── #/privacy                 Local-first architecture & CSP boundaries
│   └── #/changelog               Release history
│
└── Desktop Research Workspace (3-Pane Shell)
    ├── #/workspace/overview      Resume research & quick actions
    ├── #/workspace/research      Core Composer -> Note -> Calculation -> PDF.js Evidence
    ├── #/workspace/companies     Issuer directory + Company Profile & Statement Explorer
    ├── #/workspace/documents     Filing inventory + 5-stage Vietnamese PDF uploader
    ├── #/workspace/compare       Peer grid comparison & ECharts multi-quarter trends
    ├── #/workspace/analysis      Margin Bridge, Scenarios 5x5, Forecast, Diff, Retrieval Lab
    ├── #/workspace/watchlists    Tracked US & VN issuers
    ├── #/workspace/library       Saved & pinned research (zero-regeneration reopen)
    ├── #/workspace/alerts        On-demand KPI threshold evaluation
    ├── #/workspace/guides        13 guides, 8-step tutorial & onboarding replay
    └── #/workspace/settings      Language, theme & active server capability diagnostics
```

Progressive disclosure keeps engineering internals (retrieval policies, token/call usage) inside the Diagnostics tab and Analysis Studio Retrieval Lab rather than cluttering default research workflows.
