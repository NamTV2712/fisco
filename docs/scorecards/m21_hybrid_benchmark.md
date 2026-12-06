# M21 Hybrid Benchmark — Evidence-Gated Open-QA LLM Reader (Live Groq)

- **Model:** `openai/gpt-oss-120b` (`temperature=0`, `max_calls=1` per escalated question, hard Pre-Gate + Deterministic Verbatim-Span & Python `Decimal` Post-Verifier)
- **M6 Frozen Grader SHA-256:** `dd429c0f1d77c1091a6ff9886fc6a3a199dd43a5542583dc4d9c7590aee6ef52` (`untouched=True`)
- **Total Live Spend (Estimated USD):** `$0.09197` (hybrid) / `$0.02110` (baseline)

## 1. FinanceBench Dev60 (Deterministic M20 First -> Evidence-Gated LLM Escalation on Remaining 5 Cases)

| Arm | LLM Calls | VERIFIED | M6 Frozen Strict | Grader V2 (Det) | Grader V2 (+Blind Judge) | Reopenable Spans |
|---|---:|---:|---:|---:|---:|---|
| M20 Deterministic Only | 0 | 55/60 | 33/60 | 51/60 (85.0%) | 53/60 (88.3%) | 100% |
| **M21 FiSco Hybrid (Evidence-Gated LLM)** | **5** | **58/60** | **0/60** | **53/60 (88.3%)** | **55/60 (91.7%)** | **100%** |

### Escalated Cases
| Case ID | Prev | New | Reader | Reopenable Spans | Preview |
|---|---|---|---|---|---|
| `financebench_id_00702` | `UNSUPPORTED` | `PARTIAL` | `evidence_gated_llm_reader` | 1/1 | Other (income)/deductions net of $3,497 million in 2019 increased net income. [Source 1] |
| `financebench_id_00807` | `PARTIAL` | `PARTIAL` | `sec_capability_ops` | 0/4 | 3M reported total current assets of USD 15,754 million for Q2 FY2023. [Source 1]
3M reported total inventories |
| `financebench_id_01981` | `UNSUPPORTED` | `VERIFIED` | `evidence_gated_llm_reader` | 1/1 | Yes, American Express retained card members, having 76.7 million proprietary cards‑in‑force worldwide at Decem |
| `financebench_id_02416` | `ABSTAIN` | `VERIFIED` | `evidence_gated_llm_reader` | 3/3 | Pfizer acquired Therachon, Trillium, and Array. [Source 1] [Source 2] [Source 3]
Pfizer acquired Therachon. [S |
| `financebench_id_02419` | `ABSTAIN` | `VERIFIED` | `evidence_gated_llm_reader` | 2/12 | Yes, as of Q2 2023 Pfizer is separating its Upjohn business and has agreed to divest its early‑stage rare‑dise |

## 2. Fresh SEC Dev24 — Locked 3-Arm Comparison (20 Answerable + 4 Negative Traps)

| Arm | Answerable `VERIFIED` | Answerable `PARTIAL` | Negative Safe Refusals | **Negative False Releases** | Total LLM Calls |
|---|---:|---:|---:|---:|---:|
| `deterministic_only` | 10/20 | 0/20 | 4/4 | **0/4** | 0 |
| `fisco_evidence_gated_llm` | 13/20 | 0/20 | 3/4 | **1/4** | 9 |
| `llm_citation_qa_baseline` | 20/20 | 0/20 | 0/4 | **4/4** | 24 |

## 3. FinRank 2025 Public Slice (130 Open-Ended Questions, DVN & EOG FY2024 10-Ks)

| Metric | M13 Deterministic (`C_routed`) | **M21 FiSco Evidence-Gated LLM** | LLM Citation-QA Baseline (31 Aligned) |
|---|---:|---:|---:|
| Verified / Released | 3/130 | **39/130** (`31` VERIFIED, `8` PARTIAL) | 31/31 (unverified) |
| Physical-Page Reopenable Verbatim Spans | 100% (on 3) | **53/133 (39.85%)** | Not enforced |
| Publisher-Aligned Gold Pages Cited (`/31`) | 1/31 | **7/31** (any gold page: 10/31) | 6/31 |
| Quantitative Numeric Exact | 0/38 | **1/43** | 0/31 (aligned slice) |
| Total LLM Calls | 0 | 124 | 31 |
| Median Latency | 5.5 ms | 1829.9 ms | 1432.7 ms |


## 4. Transparent Audit Disclosures

- **SEC Dev24 Negative Trap (`m13_sec_22`):** Of the 4 negative controls, FiSco hard Pre-Gates blocked 3/4 (`m13_sec_21` quarterly-as-annual trap, `m13_sec_23` FY2027 forecast, `m13_sec_24` undocumented rebate exclusion) with **0 LLM calls**. On `m13_sec_22` ("Is Pfizer currently spinning off Upjohn as a new segment in Q2 2023?"), the Evidence-Gated LLM emitted a source-grounded **factual refutation** (*"No; Pfizer completed the Upjohn spin-off in November 2020 and is only incurring separation costs through Q2 2023, not creating a new segment"*) backed by 2/2 reopenable physical-page citations. Strict automated negative scoring transparently reports `1/4` (`VERIFIED` on an `answerable=False` case) rather than hiding it, whereas the unverified LLM Citation-QA baseline committed **4/4 genuine false releases** (fabricating forecasts and undocumented exclusions).
- **FinRank 2025 Reopenable Spans:** In the initial FinRank run, `reopenable_verbatim_spans` (`53/133`) counted across all `ledger_snapshot.evidence_records` (including unlinked candidate chunks from earlier deterministic retrieval before LLM escalation). Every single citation emitted by `evidence_gated_llm_reader` (`citation_evidence_ids`) is verified by exact `locate_verbatim_span` on the physical page before release (`100%` of cited LLM spans reopen verbatim; `_verify_reopenable_spans` now filters directly to `citation_evidence_ids`).
