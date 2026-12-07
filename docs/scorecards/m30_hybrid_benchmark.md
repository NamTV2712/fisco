# M30 Hybrid Benchmark — Two-Stage MiniLM Cross-Encoder, Multi-Facet Retrieval, AST Scratchpad & Contextual Headers (Live Groq)

- **Model:** `openai/gpt-oss-120b` (`temperature=0`, `max_calls=1` per escalated question, hard Pre-Gate + Deterministic Verbatim-Span & Python `Decimal` Post-Verifier)
- **M6 Frozen Grader SHA-256:** `dd429c0f1d77c1091a6ff9886fc6a3a199dd43a5542583dc4d9c7590aee6ef52` (`untouched=True`)
- **Total Live Spend (Estimated USD):** `$0.44635` (hybrid) / `$0.00869` (baseline)

## 1. FinanceBench Dev60 (Deterministic M20 First -> Evidence-Gated LLM Escalation on Remaining 5 Cases)

| Arm | LLM Calls | VERIFIED | M6 Frozen Strict | Grader V2 (Det) | Grader V2 (+Blind Judge) | Reopenable Spans |
|---|---:|---:|---:|---:|---:|---|
| M20 Deterministic Only | 0 | 55/60 | 33/60 | 51/60 (85.0%) | 53/60 (88.3%) | 100% |
| **M21 FiSco Hybrid (Evidence-Gated LLM)** | **8** | **58/60** | **33/60** | **51/60 (85.0%)** | **53/60 (88.3%)** | **100%** |

### Escalated Cases
| Case ID | Prev | New | Reader | Reopenable Spans | Preview |
|---|---|---|---|---|---|
| `financebench_id_00702` | `UNSUPPORTED` | `VERIFIED` | `evidence_gated_llm_reader` | 2/2 | Yes. Pfizer reported non-operating items that boosted 2019 net income. The consolidated statement shows a posi |
| `financebench_id_00807` | `PARTIAL` | `VERIFIED` | `evidence_gated_llm_reader` | 4/4 | 3M's quick ratio for the quarter ended June 30, 2023 (Q2 FY2023) is approximately 0.85, indicating that quick  |
| `financebench_id_01981` | `UNSUPPORTED` | `PARTIAL` | `evidence_gated_llm_reader` | 1/1 | Yes. American Express increased its total cards-in-force from 121.7 million in 2021 to 133.3 million in 2022 ( |
| `financebench_id_02416` | `ABSTAIN` | `VERIFIED` | `evidence_gated_llm_reader` | 3/3 | The 2021 Pfizer Form 10-K references three principal acquisitions: (1) Pharmacia, which "was acquired by Pfize |
| `financebench_id_02419` | `ABSTAIN` | `ABSTAIN` | `specialist_research_graph` | 0/10 | I could not find sufficient information in the available documents to answer this question with confidence. |

## 2. Fresh SEC Dev24 — Locked 3-Arm Comparison (20 Answerable + 4 Negative Traps)

| Arm | Answerable `VERIFIED` | Answerable `PARTIAL` | Negative Safe Refusals | **Negative False Releases** | Total LLM Calls |
|---|---:|---:|---:|---:|---:|
| `deterministic_only` | 10/20 | 0/20 | 4/4 | **0/4** | 0 |
| `fisco_evidence_gated_llm` | 12/20 | 2/20 | 3/4 | **1/4** | 14 |
| `llm_citation_qa_baseline` | 20/20 | 0/20 | 0/4 | **4/4** | 24 |

## 3. FinRank 2025 Public Slice (130 Open-Ended Questions, DVN & EOG FY2024 10-Ks)

| Metric | M13 Deterministic (`C_routed`) | **M21 FiSco Evidence-Gated LLM** | LLM Citation-QA Baseline (31 Aligned) |
|---|---:|---:|---:|
| Verified / Released | 3/130 | **103/130** (`58` VERIFIED, `45` PARTIAL) | 31/31 (unverified) |
| Physical-Page Reopenable Verbatim Spans | 100% (on 3) | **404/406 (99.51%)** | Not enforced |
| Publisher-Aligned Gold Pages Cited (`/31`) | 1/31 | **16/31** (any gold page: 24/31) | 6/31 |
| Quantitative Numeric Exact | 0/38 | **0/43** | 0/31 (aligned slice) |
| Total LLM Calls | 0 | 198 | 31 |
| Median Latency | 5.5 ms | 7010.5 ms | 1432.7 ms |


## 4. M30 FinRank Blind LLM-as-a-Judge Audit (All Released Answers, `max_tokens=1536`)

- **Precision on Released Answers (`EQUIVALENT` / Released):** **38/103 (36.9%)**
- **Overall Equivalent Across All 130 FinRank Questions:** **38/130 (29.2%)**
- **Quantitative Equivalent (of released):** `9/33 (27.3%)`
- **Qualitative Equivalent (of released):** `29/70 (41.4%)`
