# FiSco margin-change pilot

An FP&A or IR analyst can open a peer grid, choose a quarter, trace the change in gross or operating margin to a filing, and export the approved explanation. The grid and its workbook share a typed calculation tree. The explanation records the contributions management quantified, qualitative drivers and any unexplained residual.

## Public filing replay

[90-second Cisco walkthrough](../../examples/margin-bridge/cisco-walkthrough.mp4) · [Recalculated Cisco workbook](../../examples/margin-bridge/cisco-product.xlsx) · [P&G quarterly walkthrough](../../examples/margin-bridge/pg-quarter.md)

| Filing and scope | Observed change | What the explanation releases |
| --- | ---: | --- |
| Cisco product gross margin, Q1 FY2027 | 64.5% → 61.8%, **−270 bp** | Productivity −190, pricing +260, product mix −420, amortization +60 and other +20 bp. The filing reports a separate −180 bp consolidated change. [Cisco 10-Q](https://www.sec.gov/Archives/edgar/data/858877/000085887726000185/csco-20261024.htm) |
| P&G consolidated gross margin, quarter ended December 31, 2025 | 52.4% → 51.2%, **−120 bp** | The quarter's six adverse items total −340 bp. Manufacturing productivity and pricing add +220 bp. The six-month comparison covers a different interval. [P&G 10-Q](https://www.sec.gov/Archives/edgar/data/80424/000008042426000011/pg-20251231.htm) |
| Cisco services gross margin, Q1 FY2027 | 68.4% → 70.9%, **+250 bp** | Management cited support-services productivity and cost efficiencies. Its disclosure gives no basis-point allocation. [Cisco 10-Q](https://www.sec.gov/Archives/edgar/data/858877/000085887726000185/csco-20261024.htm) |

The three controls match across the loopback HTTP endpoint, official MCP SDK, English and Vietnamese, approved brief and workbook. The [machine-readable replay](../../examples/margin-bridge/replay.json) records the accessions, filing hashes and evidence fingerprints. The two Cisco scopes use the same filing.

The disclosure path indexes MD&A headings, table rows, bullets and footnotes. It offers a lexical baseline, pinned Nomic plus FTS5/BM25, and the same hybrid retrieval with up to four pinned MiniLM comparisons. The verifier binds evidence to issuer, period, metric, segment, basis and direction. Both Nomic and MiniLM executed in the three-case development trial. The arms matched the expected answers on all three controls. The sample is used for development, and lexical remains the disclosure default. `statement` remains the general frozen-bundle default.

## Engineering scorecard

| Check | Local result |
| --- | --- |
| Workbook arithmetic on the eight-quarter PepsiCo control | 64 cell formulas and 16 YoY margin-change formulas matched the API in both Excel and headless LibreOffice. Q4 FY2024 operating margin displayed as 8.10%. LibreOffice also matched all seven formulas across the three margin-bridge workbooks. |
| Frozen SEC replay at `0422b04` | **1,406/1,600 requested cells released (87.875%)** across 25 issuers. The run returned 655 direct and 751 derived cells and withheld 194 for missing evidence. The COGS concept mapping recovered 168 cells from the same cached sources. Independent correctness and reference-answerable coverage are pending. [Coverage receipt](../../examples/margin-bridge/coverage.json) · [Frozen cohort](../../examples/margin-bridge/cohort.json) |
| Independent audit sample | 300 cells selected before independent judgments. The weighted sample contains 75 cash-flow cases, 72 fiscal-calendar cases, 78 derived Q4 cases and 75 standard cases. This primary basis cohort contains no amendment-selected cells. |
| Authenticated local HTTP load | **2,400/2,400 completed**, 0 failed and 0 dropped. The 30-minute run used 20 dedicated test identities and real sessions, a 24-logical-CPU Windows host and a disposable PostgreSQL 17 instance. Warm five-peer grid p50/p95/p99 were **123.61/170.85/183.43 ms**. [Load receipt](../../examples/margin-bridge/http-load.json) |
| Brief jobs under that load | 120 completed, p95 691.79 ms end-to-end and p95 138.10 ms in the queue. The measured warm workload made zero SEC acquisitions or hosted model calls. |
| Pilot persistence | The Chrome journey used a local OIDC test provider and real PostgreSQL. The restore test reopened the same approved revision and verified all seven referenced SEC blobs in a new database and filing volume. A fresh Linux API process reported ready on the restored database. |
| Verification | 816 passed and 9 skipped in the offline suite. Three browser/PostgreSQL checks passed in a separate integration run. The deterministic claim and disposition fixtures scored 1.0 each. |

The coverage run replayed a prior live acquisition of public filings. The load receipt describes warm loopback requests, and the pilot acceptance documents the local environment used. Customer usage and analyst time saved remain unmeasured.

## Run the review workflow

For local Windows use, configure `SEC_USER_AGENT`, run `.\demo.ps1 -LiveSEC`, and select **Live SEC EDGAR**. In the question box, enter `Why did Cisco product gross margin fall in Q1 FY2027?`, set the knowledge cutoff to `2026-11-24` and select **Explain margin change**. Choose the product-mix bar to highlight its row, then open the filing link. **Download workbook** pins the explanation's evidence fingerprint. The **Margin evidence** selector exposes the retrieval challengers.

```powershell
python -m scripts.verify_m12_margin_bridge --cache .local/filingscope/margin-replay --output .local/m12-replay --acquire --measure-models --require-libreoffice
```

For a Linux pilot, use PostgreSQL 17, an HTTPS reverse proxy and an OIDC confidential client. Register `<public-origin>/auth/callback` as the redirect URI. The project can run as two native Python processes or from [the Compose configuration](../../../deploy/docker-compose.yml).

| Configuration | Use |
| --- | --- |
| `DATABASE_URL` or `PGHOST`, `PGDATABASE`, `PGUSER`, `PGPASSWORD` | Application PostgreSQL connection and its backup client |
| `FILINGSCOPE_PUBLIC_ORIGIN`, `FILINGSCOPE_SESSION_SECRET`, `FILINGSCOPE_WORKSPACE`, `FILINGSCOPE_LIVE_SEC_DIR` | HTTPS public URL, random session secret, workspace ID and persistent filing volume |
| `OIDC_ISSUER`, `OIDC_CLIENT_ID`, `OIDC_CLIENT_SECRET` | Organization's identity provider configuration |
| `SEC_USER_AGENT` | Organization and real contact email for EDGAR access |

```bash
uv sync --locked --extra enterprise
uv run --no-sync python -m scripts.run_enterprise_pilot migrate
uv run --no-sync python -m scripts.run_enterprise_pilot grant ANALYST_SUB analyst
uv run --no-sync python -m scripts.run_enterprise_pilot grant REVIEWER_SUB reviewer
uv run --no-sync python -m scripts.run_enterprise_pilot grant VIEWER_SUB viewer
uv run --no-sync python -m scripts.run_enterprise_pilot serve
# In a second service, with the same database and filing volume
uv run --no-sync python -m scripts.run_enterprise_pilot worker
```

An analyst saves a watchlist, checks for filings, refreshes the grid and requests a margin explanation. An edit creates a new brief revision. A reviewer approves that specific revision. A viewer can open and export the active approved revision while a new draft is under review. Install the PostgreSQL client tools for backup and restore. Run `python -m scripts.run_enterprise_pilot backup <new-backup-directory>` against the source database. Configure an empty target database and filing volume, then run `python -m scripts.run_enterprise_pilot restore <backup-directory>` and sign in again.

## Evaluation protocol

The automated follow-up cross-checked the frozen 300-cell sample and ran 120 SEC tasks plus 20 bilingual pairs. The report records the exact denominators, source checks and retrieval policy measurements. [M14 automated SEC evaluation](M14_AUTOMATED_SEC_EVALUATION.md)

`scripts.run_m14_peer_replay` freezes a 25-issuer cohort, two fiscal years and eight KPIs. The evaluation cutoff is March 31, 2026. It emits one prediction for every requested cell, including missing and incomparable cells, and a separate 300-cell stratified audit sample with known selection probabilities.

`scripts.evaluate_m14 predict` accepts a separately prepared `filingscope-m14-task-suite-v1` JSON freeze. Supply disjoint canonical development and evaluation CIKs, a benchmark ID, and tasks with `id`, `category`, `question`, `issuer_ciks`, `cluster_cik`, and `knowledge_as_of`. Disclosure tasks also supply `margin_request`. The 20 bilingual rows provide `id`, `en`, `vi`, `issuer_ciks`, and `knowledge_as_of`. Keep reference evidence and scoring outside the prediction input. An optional oracle file pins its evidence IDs to the suite hash. `score-audit` and `score-tasks` require separately prepared reviewer judgments pinned to the audit or prediction hash. Cell release correctness uses released cells as its denominator. Coverage uses independently answerable cells as its denominator.

For the load protocol, use `scripts.rehearse_m14_http_load` against a disposable PostgreSQL instance or `scripts.run_m14_http_load` against an authenticated pilot with 20 dedicated sessions. The harness schedules 2,400 business actions in 30 minutes and records completed, failed and dropped actions, per-operation percentiles and worker queue timing. Keep session material outside the repository.

For live freshness, preregister a UTC quarter-hour start and CIK cohort using `scripts.observe_m14_freshness freeze`. Run the live pilot worker against those watchlists throughout the 14-day window. `scripts.observe_m14_freshness report` reports observed polling slots and acceptance-to-observation and observation-to-alert delays. SEC acceptance time is a reported timestamp. The monitor observes availability during polling.

## Release gates that require independent access

- Independent review of the 300 sampled cells and the frozen 120-task suite, including the 20 additional bilingual pairs.
- The 14-day live observation window and the counterbalanced 3–5-practitioner SEC-plus-Excel study.
- Clean-host Windows rehearsal and a clean Linux pilot rehearsal with the organization's identity provider and HTTPS proxy.
- Independent acceptance sign-off before any use of PFGC. The 45 FinanceBench validation questions and the PFGC acceptance data remain sealed.
