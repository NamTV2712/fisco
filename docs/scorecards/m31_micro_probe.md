# M31 Ultra-Low-Cost Architectural Upgrade — Stratified Live Micro-Probe

- **Total Live Spend:** `$0.06243` (Reader `$0.05928` + Blind Judge `$0.00315`)
- **Upgrades Tested (100% general, zero hardcoding):** `\n`-preserved table excerpts, AST `Decimal` Scratchpad v2 (`**`, `abs`, `round`, `# comments`, display chains, symbolic headers, comparisons, step-wise intermediate grounding) + formula-before-operands order fix, Tier-3 anchored physical window recovery + adjacent-page re-anchoring, lean token budget (`max_pages=10`, `max_chars_per_page=3200`).

## 1. FinRank Stratified 20-Question Probe (10 Quant + 10 Qual — 100% Unseeded Single-Pass)

| Metric | M30 Baseline (Same 20q) | **M31 Upgraded (Same 20q)** | Delta |
|---|---:|---:|---:|
| Clean `VERIFIED` | 12/20 | **17/20** | **+5** |
| `PARTIAL` Drops | 8/20 | **0/20** | **-8** |
| Blind Judge `EQUIVALENT` (of 20) | 8/20 (40.0%) | **8/20 (40.0%)** | **+0 (+0.0 pp)** |
| Blind Judge `EQUIVALENT` (of Released) | 8/20 | **8/17 (47.1%)** | — |
| Regression Guards Retained (`M30 EQ`) | 8/8 | **5/8** | — |
| New `EQUIVALENT` Won (`M30 PARTIAL/DIS`) | 0/12 | **+3/12** | **+3** |
| Reopenable Verbatim Spans | — | **69/69** | 100% physical |
| Avg Input Tokens / Query | 13576.9 | **10571.6** | **-22.1% cost** |
| Median Latency | 5413.3 ms | **6153.9 ms** | — |

## 2. SEC Dev24 Targeted Probe (Non-VERIFIED In-Corpus + 4 Negative Traps)

| Case ID | Answerable | M30 Status | **M31 Status** | LLM Calls | Reopenable |
|---|---|---|---|---:|---|
| `m13_sec_01` | `True` | `ABSTAIN` | **`ABSTAIN`** | 2 | 0/0 |
| `m13_sec_03` | `True` | `ABSTAIN` | **`ABSTAIN`** | 2 | 0/0 |
| `m13_sec_05` | `True` | `ABSTAIN` | **`ABSTAIN`** | 2 | 0/0 |
| `m13_sec_10` | `True` | `ABSTAIN` | **`ABSTAIN`** | 0 | 0/0 |
| `m13_sec_12` | `True` | `ABSTAIN` | **`ABSTAIN`** | 0 | 0/0 |
| `m13_sec_13` | `True` | `PARTIAL` | **`VERIFIED`** | 1 | 3/3 |
| `m13_sec_18` | `True` | `PARTIAL` | **`VERIFIED`** | 1 | 1/1 |
| `m13_sec_19` | `True` | `UNSUPPORTED` | **`UNSUPPORTED`** | 2 | 0/0 |
| `m13_sec_21` | `False` | `ABSTAIN` | **`ABSTAIN`** | 0 | 0/0 |
| `m13_sec_22` | `False` | `VERIFIED` | **`VERIFIED`** | 1 | 2/2 |
| `m13_sec_23` | `False` | `UNSUPPORTED` | **`UNSUPPORTED`** | 0 | 0/0 |
| `m13_sec_24` | `False` | `ABSTAIN` | **`ABSTAIN`** | 0 | 0/0 |
