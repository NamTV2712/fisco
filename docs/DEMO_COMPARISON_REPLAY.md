# Procter & Gamble and Cisco FY2026 retrieval replay

This is a historical comparison of file-backed policies. It predates the PostgreSQL default and changes to the statement parser. In particular, the recorded EBITDA abstention below belongs to that run. The updated loader and parser can resolve the FY2026 cash flow input on the same bundle. See the [current execution paths](ARCHITECTURE.md).

The [recorded comparison](demo_comparison_replay.json) used the pinned, label-free Procter & Gamble and Cisco FY2026 generation (`pgcisco-c355de5f-0f4a5ab04ef813bd`, recorded cutoff `2026-11-22`). The capture ran without a Groq API key. The current Windows launcher requires one, including in local storage mode.

Each comparison runs the serving baseline (`statement` — statement-aware dense retrieval) and an allowlisted challenger sequentially on the exact same filing generation, question, and budgets.

---

## 1. Rankings changed, verified answer stayed identical (`statement` vs `hybrid_statement_rerank`)

**Question:** *"What geographic segments does Cisco Systems, Inc. disclose in its FY2026 10-K?"*  
**Route:** `RESEARCH` · `COMPOSITE` (two searches per arm, FTS5 and MiniLM on the challenger)

| Metric | Baseline (`statement`) | Challenger (`hybrid_statement_rerank`) |
|---|---|---|
| Disposition | `VERIFIED` | `VERIFIED` |
| Isolated retrieval time | `146.9 ms` | `1,368.2 ms` (`9.3×`) |
| Top-3 retrieved pages (`CSCO_FY2026_10K`) | `p.56`, `p.50`, `p.58` | `p.6`, `p.115`, `p.56` (**14 rank deltas**) |
| Final answer | Identical | Identical |

**Verified answer (both arms):**
> Cisco Systems, Inc reports three geographic segments: "Americas", "Europe, Middle East, and Africa (EMEA)" and "Asia Pacific, Japan, and China (APJC)". [Source 1]

In `cases.csco_geo_segments`, the supervisor dispatched a parallel filing worker. The structured worker found no fact and the table search returned no matching table. The analyst and reasoner passed the available evidence to the writer and verifier. The released claim cites **PDF page 80**, a different location from the first ranked page. Request wall times were 178.457 ms and 1,400.274 ms. The extra retrieval time includes both lexical search and reranking.

---

## 2. Verifier & coverage caught a missing operand (`statement` vs `hybrid_statement_rerank`)

**Question:** *"What was The Procter & Gamble Company's FY2026 unadjusted EBITDA % margin using operating income and D&A from the cash flow statement?"*  
**Route:** `RESEARCH` · `COMPOSITE` (both arms invoked retrieval — 13 page rank deltas)

| Metric | Baseline (`statement`) | Challenger (`hybrid_statement_rerank`) |
|---|---|---|
| Disposition | `ABSTAIN` | `ABSTAIN` |
| Isolated retrieval time | `881.9 ms` | `9,143.5 ms` (`10.4×`) |
| Top-3 retrieved pages (`PG_FY2026_10K`) | `p.38`, `p.37`, `p.61` | `p.52`, `p.61`, `p.57` (**13 rank deltas**) |
| Operand coverage | `operating_income`: `FOUND` · `revenue`: `FOUND` · `depreciation_and_amortization`: `MISSING` (`metric_mismatch`) | Identical |

**Released text (both arms):**
> I could not find sufficient information in the available documents to answer this question with confidence.

The release policy withheld the margin because the retrieved figures did not establish cash-flow depreciation and amortization.

---

## 3. Direct lookup control — retrieval intentionally skipped (`statement` vs `hybrid_statement`)

**Question:** *"What were The Procter & Gamble Company's total assets in FY2026?"*  
**Route:** `FAST` · `DIRECT_XBRL`

| Metric | Baseline (`statement`) | Challenger (`hybrid_statement`) |
|---|---|---|
| Disposition | `VERIFIED` | `VERIFIED` |
| Retrieval invoked | `False` (`0` calls, `0.0 ms`) | `False` (`0` calls, `0.0 ms`) |
| Final answer | `The Procter & Gamble Company reported total assets of USD 126,521,000,000 for FY2026. [Source 2]` | Identical |

In `cases.pg_assets_direct`, the direct node checked Company Facts and a statement table. The evidence analyst, writer and claim verifier ran without a ranked search. Citation 2 is the `Assets` fact dated June 30, 2026, accession `0000080424-26-000103`. Request wall times were 24.621 ms and 22.701 ms. Zero retrieval time applies only to the skipped search.

---

## 4. Requested exclusions withheld before retrieval (`statement` vs `hybrid_statement`)

**Question:** *"How much was the Real change in Sales for The Procter & Gamble Company in FY2026 vs FY2025, if we exclude the impact of FX movement?"*  
**Route:** `UNSUPPORTED` · `UNSUPPORTED` (`requested_exclusions_not_supported`)  
**Disposition:** `UNSUPPORTED` on both arms (`0` retrieval calls) — prevents releasing unadjusted GAAP net sales as if FX effects had been excluded.

---

## 5. Automatic Live SEC Discovery & Point-in-Time Freshness (`.\demo.ps1 -LiveSEC`)

Recorded directly from official SEC EDGAR APIs on **2026-11-24** (`scripts/verify_live_sec_parity.py` & `LiveSecService`, zero Groq API key required, replayed offline byte-identically from `SourceCache`):

### 5a. Cisco Systems latest reported total assets — September 2 cutoff vs November 24 live SEC
**Question (EN / VI):** *"What were Cisco's latest reported total assets?"* / *"Tổng tài sản báo cáo gần nhất của Cisco là bao nhiêu?"*

| Mode / Cutoff | Disposition | Official SEC Filing Selected | Verified Result | Source SHA-256 (prefix) |
|---|---|---|---|---|
| **Pinned bundle / `knowledge_as_of = 2026-09-02`** | `VERIFIED` | `10-K` filed `2026-09-02` (`0000858877-26-000132`) | **USD 129,637 million** (as of July 25, 2026) | `sha256:cd590eef023d...` |
| **Live SEC / `knowledge_as_of = 2026-11-24`** | `VERIFIED` | `10-Q` filed `2026-11-17` (`0000858877-26-000185`) | **USD 129,458 million** (as of October 24, 2026) | `sha256:184dbb1f0f15...` |

**Takeaway:** Using the September 2 cutoff as a reference, Live SEC automatically discovers Cisco's November 17 `10-Q`, verifies `USD 129,458 million` with explicit SEC HTML/XBRL provenance, and produces identical results across the Web UI (`/api/research`), CLI, and local stdio MCP server (`docs/MCP_SERVER.md`). Setting `knowledge_as_of = 2026-09-02` cleanly reverts to the September `10-K` (`USD 129,637 million`) with zero look-ahead leakage.

### 5b. PepsiCo May 26, 2023 `8-K` credit facility increase + cutoff exclusion guard
**Question:** *"By how much did PepsiCo increase its unsecured five-year revolving credit agreement on May 26, 2023?"*

| Cutoff (`knowledge_as_of`) | Disposition | Official SEC Filing Selected | Verified Result / Freshness Outcome |
|---|---|---|---|
| `2026-11-24` | `VERIFIED` | `8-K` filed `2023-05-30`, Item 8.01 (`0001104659-23-066134`) | **USD 400 million** (`$4,200M` new − `$3,800M` terminated; `sha256:c0b3f04bd02b...`) |
| `2023-05-26` | `ABSTAIN` | `null` | `freshness_outcome: no_filing_on_or_before_cutoff` (excludes filing dated `2023-05-30`) |

---

## Run live on Windows

```powershell
# Side-by-side retrieval comparison on pinned PG & Cisco FY2026 bundle
.\demo.ps1 -ResearchLab -LocalOnly

# After stopping the previous server, enable supported filings and amendments
.\demo.ps1 -LiveSEC

# Verify App == CLI == Local MCP parity (zero Groq API key)
.venv\Scripts\python.exe -m scripts.verify_live_sec_parity --knowledge-as-of 2026-11-24
```

Then open the local URL printed by the server, choose a challenger policy in **Compare against** or toggle **Source mode** (`Pinned bundle` / `Live SEC EDGAR`) and **Knowledge as-of** date.
