# M28 Hybrid Benchmark — Section/Note 10-K Retrieval, Multi-Part Escalation & Comprehensive Synthesis (Live Groq)

- **Model:** `openai/gpt-oss-120b` (`temperature=0`, `max_calls=1` per escalated question, hard Pre-Gate + Deterministic Verbatim-Span & Python `Decimal` Post-Verifier)
- **M6 Frozen Grader SHA-256:** `dd429c0f1d77c1091a6ff9886fc6a3a199dd43a5542583dc4d9c7590aee6ef52` (`untouched=True`)
- **Total Live Spend (Estimated USD):** `$0.24904` (hybrid) / `$0.00869` (baseline)

## 1. FinanceBench Dev60 (Deterministic M20 First -> Evidence-Gated LLM Escalation on Remaining 5 Cases)

| Arm | LLM Calls | VERIFIED | M6 Frozen Strict | Grader V2 (Det) | Grader V2 (+Blind Judge) | Reopenable Spans |
|---|---:|---:|---:|---:|---:|---|
| M20 Deterministic Only | 0 | 55/60 | 33/60 | 51/60 (85.0%) | 53/60 (88.3%) | 100% |
| **M21 FiSco Hybrid (Evidence-Gated LLM)** | **5** | **58/60** | **33/60** | **51/60 (85.0%)** | **53/60 (88.3%)** | **100%** |

### Escalated Cases
| Case ID | Prev | New | Reader | Reopenable Spans | Preview |
|---|---|---|---|---|---|
| `financebench_id_00702` | `NON_VERIFIED` | `VERIFIED` | `evidence_gated_llm_reader` | 100% | Yes. In 2019 Pfizer recorded higher equity-method income from its Consumer Healthcare joint venture, a non-ope |
| `financebench_id_00807` | `NON_VERIFIED` | `VERIFIED` | `evidence_gated_llm_reader` | 100% | 3M's quick ratio for Q2 FY2023 is about 0.85, which is below 1.0 and suggests its short-term liquidity is not  |
| `financebench_id_01981` | `NON_VERIFIED` | `UNSUPPORTED` | `evidence_gated_llm_reader` | 100% |  |
| `financebench_id_02416` | `NON_VERIFIED` | `PARTIAL` | `evidence_gated_llm_reader` | 100% | Pfizer acquired Array, a commercial stage biopharmaceutical company, on July 30, 2019. [Source 1]
Pfizer acqui |
| `financebench_id_02419` | `NON_VERIFIED` | `VERIFIED` | `evidence_gated_llm_reader` | 100% | No, as of Q2 2023 Pfizer is not spinning off any large business segments; it operates two segments (Biopharma  |

## 2. Fresh SEC Dev24 — Locked 3-Arm Comparison (20 Answerable + 4 Negative Traps)

| Arm | Answerable `VERIFIED` | Answerable `PARTIAL` | Negative Safe Refusals | **Negative False Releases** | Total LLM Calls |
|---|---:|---:|---:|---:|---:|
| `deterministic_only` | 10/20 | 0/20 | 4/4 | **0/4** | 0 |
| `fisco_evidence_gated_llm` | 14/20 | 0/20 | 3/4 | **1/4** | 13 |
| `llm_citation_qa_baseline` | 20/20 | 0/20 | 0/4 | **4/4** | 24 |

## 3. FinRank 2025 Public Slice (130 Open-Ended Questions, DVN & EOG FY2024 10-Ks)

| Metric | M13 Deterministic (`C_routed`) | **M21 FiSco Evidence-Gated LLM** | LLM Citation-QA Baseline (31 Aligned) |
|---|---:|---:|---:|
| Verified / Released | 3/130 | **99/130** (`57` VERIFIED, `42` PARTIAL) | 31/31 (unverified) |
| Physical-Page Reopenable Verbatim Spans | 100% (on 3) | **341/343 (99.42%)** | Not enforced |
| Publisher-Aligned Gold Pages Cited (`/31`) | 1/31 | **17/31** (any gold page: 24/31) | 6/31 |
| Quantitative Numeric Exact | 0/38 | **1/43** | 0/31 (aligned slice) |
| Total LLM Calls | 0 | 165 | 31 |
| Median Latency | 5.5 ms | 3787.3 ms | 1432.7 ms |


## 4. M28 FinRank Blind LLM-as-a-Judge Audit (All Released Answers)

- **Precision on Released Answers (`EQUIVALENT` / Released):** **46/99 (46.5%)**
- **Overall Equivalent Across All 130 FinRank Questions:** **46/130 (35.4%)**
- **Quantitative Equivalent (of released):** `8/29 (27.6%)`
- **Qualitative Equivalent (of released):** `38/70 (54.3%)`
