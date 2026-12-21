# M14 automated SEC evaluation

The November 28, 2026 run checks the FilingScope code at `05f3a5e` against public SEC filings. The frozen peer-grid audit uses 300 rows from the 25-company replay. The question suite uses 12 other issuers, 120 English tasks and 20 English–Vietnamese pairs. The suite pins 60 primary filings and freezes questions and references as separate files before prediction. The sealed FinanceBench validation and PFGC inputs remain outside this run. [Machine-readable summary](../../examples/margin-bridge/automated-evaluation.json) · [SEC EDGAR data specification](https://www.sec.gov/search-filings/edgar-application-programming-interfaces)

## Grid and structured question results

| Check | Result | How it is scored |
| --- | ---: | --- |
| Frozen grid audit | **282/282 released cells matched** | Exact USD values, matching units and fiscal intervals, and ratios within `1e-12`. Every linked citation also matched a public SEC Company Facts row and the SHA-256 of the named primary filing. |
| Unresolved grid rows | **18/300** | All 18 were withheld in the original grid. The automated reference could not establish a unique comparable value for those rows. |
| Explicit-period questions | **36/36** | Every requested cell matches the SEC-derived value, period, unit and source. |
| Two-company comparisons | **36/36** | The same checks hold for both requested companies. This score covers the result cells. |
| Expected withholding | **24/24** | 12 questions ask for a quarter one day before it ended. The other 12 ask for a metric outside the supported contract. Each response returned the expected status and reason. |
| English–Vietnamese numeric agreement | **20/20** | Both languages returned the expected values, units and fiscal-period labels. |
| English–Vietnamese evidence agreement | **17/20** | This adds the cited accession, filing digest, locator type, disposition and reason codes. In three cases the wording “theo báo cáo gốc” selected the latest available filing while the English wording selected the original disclosure. |

The reference resolver reads the SEC submissions directory and Company Facts JSON, chooses the original filing for the fiscal period, and independently derives standalone quarters and ratios with Decimal. For the weighted 300-cell sample, the approximate 95% interval for the confirmed share of released cells is **97.23%–100%**. This automated cross-check covers structured facts, filing identity and digests. Independent reviewers can inspect the actual disclosures and adjudicate the 18 unresolved rows.

## How the routes work

The question planner sends structured KPI requests to the SEC fact resolver and cutoff checks. FilingScope resolves the issuer and fiscal period, performs the arithmetic and returns each cell with the provenance of its operands.

The operating-margin explanation route selects a filing, indexes its MD&A paragraphs, bullets and tables, and filters candidates by scope. The lexical policy ranks with SQLite FTS5 BM25. The hybrid policy adds pinned Nomic embeddings and fuses the lexical and dense ranks. Its reranking variant then applies pinned MiniLM to up to four candidates. A verifier controls which changes and driver claims are released. [Retrieval implementation](../../../src/runtime/mda_driver_rag.py) · [Margin verifier](../../../src/runtime/margin_bridge.py)

## Hybrid and reranking result

The same 24 consolidated GAAP operating-margin questions ran through all three policies with the pinned local models. Nomic `nomic-embed-text-v1.5` embeds both the query and the filing units for cosine ranking. The MiniLM `ms-marco-MiniLM-L-6-v2` cross-encoder assigns a candidate relevance score to each selected query–passage pair. The score for an explanation checks its reporting scope, the two reported margin endpoints within their displayed precision, the basis-point delta and the linked filing. [Pinned model revisions](../../../src/retrieval/model_revisions.py) · [Embedding wrapper](../../../src/retrieval/embedder.py)

| Policy | Numeric bridge and citation matched | Abstained | Observed retrieval p95 |
| --- | ---: | ---: | ---: |
| Lexical BM25 | 0/24 | 24/24 | 2 ms |
| Nomic + BM25 | 0/24 | 24/24 | 20,062 ms |
| Nomic + BM25 + bounded MiniLM | 0/24 | 24/24 | 421 ms |

Both hybrid arms changed the selected evidence set relative to lexical on 24/24 cases. MiniLM ran on 22/24 and scored 88 pairs, at most four per case. All three policies abstained throughout this broader operating-margin suite. These scores measure verified answer yield. Passage-level relevance and the support for management's explanation require separate judgments.

The p95 values measure the retrieval stage in the order shown, on a 24-logical-CPU Windows host with two configured compute threads. The first Nomic stage computed embeddings for each filing. The next arm reused them from the same process, so the p95 values describe their respective cache states. [Machine-readable summary](../../examples/margin-bridge/automated-evaluation.json)

## Reproduce the evaluation

These PowerShell commands use the cached sources and the prior frozen peer-grid replay. Run with `--acquire` for a fresh SEC fetch of the public task suite. SEC can update company metadata, so retain the pinned raw files to reproduce the exact reference hashes. The SHA-256 recorded in the previous coverage receipt identifies the frozen 300-row sample.

```powershell
python -m scripts.audit_m14_auto --replay .local/release-20261220/m14-committed-replay --cache .local/filingscope/m14-sec --output .local/release-20261220/m14-automatic-v2/audit.json
$env:HF_HOME = (Resolve-Path -LiteralPath '.local/hf-cache').Path
$env:HF_HUB_OFFLINE = '1'
$env:TRANSFORMERS_OFFLINE = '1'
$env:OMP_NUM_THREADS = '2'
$env:OPENBLAS_NUM_THREADS = '2'
python -m scripts.evaluate_m14_auto --cache .local/filingscope/m14-auto-public --replay .local/release-20261220/m14-committed-replay --output .local/release-20261220/m14-automatic-models
```

The per-row audit retains the exact values, reference operands, source accessions and unresolved reasons. The task run retains the prompts, reference scope and hashes, model decisions, per-task scores and retrieval timings. Evidence agreement uses identical citation metadata as emitted by the system. A human reviewer can separately assess the semantic support for each management explanation.
