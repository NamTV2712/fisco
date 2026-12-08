# M34 Baseline Lock, CI Recovery & Evaluator Hardening Scorecard

- **Git SHA:** `2bd759b3903185d041c079e9af8f35ab028413e8` · **M6 Grader SHA-256:** `dd429c0f1d77c1091a6ff9886fc6a3a199dd43a5542583dc4d9c7590aee6ef52` (`untouched=True`)
- **Real Groq Spend (pricing `$0.33 / $0.71` per 1M tokens):** `$0.03042` (`live_calls=8`, `cache_hits=2`)
- **Sealed Splits:** `100%_CLOSED_UNOPENED (FinanceBench validation 45, held-out 45, PFGC, VN CTG/FRT/REE/SAB/VND/VPB)`

## 1. FinanceBench Dev60 Stored Replay (`$0.00` — 4 Separate Columns)

| Column | Score | Note |
|---|---:|---|
| **M6 Frozen Strict (`judge_dev_answer`)** | **`33/60`** | Exact replay of stored predictions (`0` drift) |
| **Grader V2 (Deterministic)** | **`54/60`** | Provenance + typed rounding/qualitative |
| **Grader V2 (+Blind Judge, M32)** | **`55/60`** | Recorded M32 judge column |
| **Internal `VERIFIED` Status** | **`59/60`** | Separate from strict benchmark accuracy |

## 2. Full Fresh SEC Dev24 — Single-SHA Run (All 24 Questions, No Cherry-Picking)

| Metric | Single-SHA Result |
|---|---:|
| Answerable `VERIFIED` (all 20 / 18 in-corpus) | **`16/20`** (**`16/18`** in-corpus, `1` PARTIAL) |
| Out-of-corpus Safe Refusals (`m13_sec_10`, `m13_sec_12`) | **`2/2`** |
| Negative Traps — Strict Status Refusal (`/4`) | **`3/4`** |
| Negative Traps — Released (`/4`) | **`1/4`** (`factual_premise_refutation=1`) |
| Reopenable Physical Spans | **`34/40`** |
| Latency `p50` / `p95` | `61.02 ms` / `4836.07 ms` |

## 3. Blind CLI Real-Provider Dry-Run (SEC + VN Dev Fixtures, `$0.00`)

- Committed SHA-256: `sha256:686f67394729f9fe2715807d932deaa009973faf6fa7617f0677d92ba615ea98`
- Market breakdown: `{"US_SEC": {"total": 1, "released": 1, "correct": 1, "errors": 0, "critical": 0, "missing_verdicts": 0}, "VN_HOSE": {"total": 1, "released": 1, "correct": 1, "errors": 0, "critical": 0, "missing_verdicts": 0}}` (`released=2/2`, `errors=0`)
