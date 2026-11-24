# PG & Cisco FY2026 Live Retrieval Comparison Replay

This GitHub-readable replay was captured directly from the pinned, label-free **Procter & Gamble + Cisco FY2026** runtime generation (`pgcisco-c355de5f-0f4a5ab04ef813bd`, corpus cutoff `2026-09-02`) without a Groq API key and without `.local/` downloads. The full structured receipt is committed at [`docs/demo_comparison_replay.json`](demo_comparison_replay.json).

Each comparison runs the serving baseline (`statement` — statement-aware dense retrieval) and an allowlisted challenger sequentially on the exact same filing generation, question, and budgets.

---

## 1. Rankings changed, verified answer stayed identical (`statement` vs `hybrid_statement_rerank`)

**Question:** *"What geographic segments does Cisco Systems, Inc. disclose in its FY2026 10-K?"*  
**Route:** `RESEARCH` · `COMPOSITE` (both arms invoked retrieval — FTS5 + MiniLM executed)

| Metric | Baseline (`statement`) | Challenger (`hybrid_statement_rerank`) |
|---|---|---|
| Disposition | `VERIFIED` | `VERIFIED` |
| Isolated retrieval time | `146.9 ms` | `1,368.2 ms` (`9.3×`) |
| Top-3 retrieved pages (`CSCO_FY2026_10K`) | `p.56`, `p.50`, `p.58` | `p.6`, `p.115`, `p.56` (**14 rank deltas**) |
| Final answer | Identical | Identical |

**Verified answer (both arms):**
> Cisco Systems, Inc reports three geographic segments: "Americas", "Europe, Middle East, and Africa (EMEA)" and "Asia Pacific, Japan, and China (APJC)". [Source 1]

**Takeaway:** Hybrid FTS5 + MiniLM substantially reordered the top-10 candidate pages (`p.56` moved from `#1` to `#3`, while `p.6` and `p.115` entered the top-2), adding ~1.22 s of CPU reranking latency while producing the exact same grounded answer.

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

**Takeaway:** Even though `operating_income` and `revenue` were found and verified, the required cash-flow `depreciation_and_amortization` operand was missing. Rather than substituting operating income alone (an unverified over-release), the release policy withheld the answer and reported the exact missing operand.

---

## 3. Direct lookup control — retrieval intentionally skipped (`statement` vs `hybrid_statement`)

**Question:** *"What were The Procter & Gamble Company's total assets in FY2026?"*  
**Route:** `FAST` · `DIRECT_XBRL`

| Metric | Baseline (`statement`) | Challenger (`hybrid_statement`) |
|---|---|---|
| Disposition | `VERIFIED` | `VERIFIED` |
| Retrieval invoked | `False` (`0` calls, `0.0 ms`) | `False` (`0` calls, `0.0 ms`) |
| Final answer | `The Procter & Gamble Company reported total assets of USD 126,521,000,000 for FY2026. [Source 2]` | Identical |

**Takeaway:** Plain single-metric SEC lookups bypass dense/FTS5 retrieval via `DIRECT_XBRL`, keeping latency minimal and making skipped retrieval explicit in the comparison view.

---

## 4. Requested exclusions withheld before retrieval (`statement` vs `hybrid_statement`)

**Question:** *"How much was the Real change in Sales for The Procter & Gamble Company in FY2026 vs FY2025, if we exclude the impact of FX movement?"*  
**Route:** `UNSUPPORTED` · `UNSUPPORTED` (`requested_exclusions_not_supported`)  
**Disposition:** `UNSUPPORTED` on both arms (`0` retrieval calls) — prevents releasing unadjusted GAAP net sales as if FX effects had been excluded.

---

## Run this comparison live on Windows

```powershell
.\demo.ps1 -ResearchLab
```

Then open the local URL printed by the server, choose a challenger policy in **Compare against**, and click **Compare retrieval**.
