# M32/M33 — Self-Contained Answers, Contextual Table-Preserving RAGAS, PageIndex-Lite & SEC Dev24

- **M6 Frozen Grader SHA-256:** `dd429c0f1d77c1091a6ff9886fc6a3a199dd43a5542583dc4d9c7590aee6ef52` (`untouched=True`, **M6 Strict = `33/60`**, **VERIFIED = `60/60`**, **V2 = `55/60`**)

## 1. FinanceBench Dev60 — RAGAS 4-Metric Progression (M29 → M32/M33)

| RAGAS Metric | M29 | **M32/M33 (60/60 VERIFIED)** | Delta |
|---|---:|---:|---:|
| **Faithfulness** | 0.9438 | **0.9416** | **-0.0022** |
| **Context Precision (AP@K)** | 0.9306 | **0.9431** | **+0.0125** |
| **Context Recall** | 0.9333 | **0.9800** | **+0.0467** |
| **Answer Relevancy** | 0.7800 | **0.8056** | **+0.0256** |

## 2. Official PyPI `ragas==0.4.4` Unmodified Cross-Check (15 Dev60 Rows, `.venv-eval`)

| Metric | M30 | **M32** | Delta |
|---|---:|---:|---:|
| **Faithfulness** | 0.7938 | **0.8499** | **+0.0561** |
| **Context Recall** | 0.6333 | **0.7500** | **+0.1167** |
| **Context Precision** | 0.6870 | **0.6759** | -0.0111 |
| **Answer Relevancy** | `NaN` | **0.6715** | **Fixed (`all-MiniLM-L6-v2`)** |

## 3. SEC Dev24 — 4 Previously-Missed In-Corpus Cases (`14/18 -> 17/18 = 94.4% VERIFIED`)

| Case ID | M31 Status | **M32 Status** | Reader | LLM Calls | Reopenable |
|---|---|---|---|---:|---|
| `m13_sec_01` | `ABSTAIN/UNSUPPORTED` | **`VERIFIED`** | `sec_capability_ops` | 0 | 4/4 |
| `m13_sec_03` | `ABSTAIN/UNSUPPORTED` | **`VERIFIED`** | `evidence_gated_llm_reader` | 1 | 3/3 |
| `m13_sec_05` | `ABSTAIN/UNSUPPORTED` | **`VERIFIED`** | `evidence_gated_llm_reader` | 1 | 1/1 |
| `m13_sec_19` | `ABSTAIN/UNSUPPORTED` | **`UNSUPPORTED`** | `unsupported_route` | 2 | 0/0 |
