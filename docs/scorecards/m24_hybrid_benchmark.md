# M21 Hybrid Benchmark — Evidence-Gated Open-QA LLM Reader (Live Groq)

- **Model:** `openai/gpt-oss-120b` (`temperature=0`, `max_calls=1` per escalated question, hard Pre-Gate + Deterministic Verbatim-Span & Python `Decimal` Post-Verifier)
- **M6 Frozen Grader SHA-256:** `dd429c0f1d77c1091a6ff9886fc6a3a199dd43a5542583dc4d9c7590aee6ef52` (`untouched=True`)
- **Total Live Spend (Estimated USD):** `$0.15264` (hybrid) / `$0.00865` (baseline)

## 1. FinanceBench Dev60 (Deterministic M20 First -> Evidence-Gated LLM Escalation on Remaining 5 Cases)

| Arm | LLM Calls | VERIFIED | M6 Frozen Strict | Grader V2 (Det) | Grader V2 (+Blind Judge) | Reopenable Spans |
|---|---:|---:|---:|---:|---:|---|
| M20 Deterministic Only | 0 | 55/60 | 33/60 | 51/60 (85.0%) | 53/60 (88.3%) | 100% |
| **M21 FiSco Hybrid (Evidence-Gated LLM)** | **5** | **58/60** | **0/60** | **53/60 (88.3%)** | **55/60 (91.7%)** | **100%** |

### Escalated Cases
| Case ID | Prev | New | Reader | Reopenable Spans | Preview |
|---|---|---|---|---|---|
| `financebench_id_00702` | `UNSUPPORTED` | `VERIFIED` | `evidence_gated_llm_reader` | 1/1 | Yes; in 2019 Pfizer recorded an $8,107 million gain on completion of the Consumer Healthcare JV transaction, a |
| `financebench_id_00807` | `PARTIAL` | `PARTIAL` | `sec_capability_ops` | 0/3 | 3M reported total current assets of USD 15,754 million for Q2 FY2023. [Source 1]
3M reported total inventories |
| `financebench_id_01981` | `UNSUPPORTED` | `UNSUPPORTED` | `unsupported_route` | 0/0 |  |
| `financebench_id_02416` | `ABSTAIN` | `VERIFIED` | `evidence_gated_llm_reader` | 3/3 | Pfizer acquired Therachon, Trillium, and Array as described in the 2021 Form 10‑K. [Source 1] [Source 2] [Sour |
| `financebench_id_02419` | `ABSTAIN` | `VERIFIED` | `evidence_gated_llm_reader` | 2/2 | No. As of Q2 2023 Pfizer is not spinning off any large business segments; the only spin‑off mentioned is the U |

## 2. Fresh SEC Dev24 — Locked 3-Arm Comparison (20 Answerable + 4 Negative Traps)

| Arm | Answerable `VERIFIED` | Answerable `PARTIAL` | Negative Safe Refusals | **Negative False Releases** | Total LLM Calls |
|---|---:|---:|---:|---:|---:|
| `deterministic_only` | 10/20 | 0/20 | 4/4 | **0/4** | 0 |
| `fisco_evidence_gated_llm` | 13/20 | 0/20 | 3/4 | **1/4** | 9 |
| `llm_citation_qa_baseline` | 20/20 | 0/20 | 0/4 | **4/4** | 24 |

## 3. FinRank 2025 Public Slice (130 Open-Ended Questions, DVN & EOG FY2024 10-Ks)

| Metric | M13 Deterministic (`C_routed`) | **M21 FiSco Evidence-Gated LLM** | LLM Citation-QA Baseline (31 Aligned) |
|---|---:|---:|---:|
| Verified / Released | 3/130 | **61/130** (`46` VERIFIED, `15` PARTIAL) | 31/31 (unverified) |
| Physical-Page Reopenable Verbatim Spans | 100% (on 3) | **82/85 (96.47%)** | Not enforced |
| Publisher-Aligned Gold Pages Cited (`/31`) | 1/31 | **8/31** (any gold page: 14/31) | 6/31 |
| Quantitative Numeric Exact | 0/38 | **1/43** | 0/31 (aligned slice) |
| Total LLM Calls | 0 | 124 | 31 |
| Median Latency | 5.5 ms | 2066.9 ms | 1432.7 ms |

