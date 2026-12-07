# M29 Parallel RAGAS 4-Metric Evaluation (Groq + Local BGE + SQLite Disk Cache)

- **Judge LLM:** `openai/gpt-oss-120b` (`temperature=0`, exact RAGAS formulas, `4200`-char citation-centered physical-page windows, derived financial-operand & primary-statement absence support, local BGE `e9b6763023c676ca8431644204f50c2b100d9aab` for Answer Relevancy cosine similarity)
- **Frozen M6 Grader SHA-256:** `dd429c0f1d77c1091a6ff9886fc6a3a199dd43a5542583dc4d9c7590aee6ef52` (`untouched=True`)
- **Total Live Spend (Estimated USD):** `$0.07717` (`308` total calls; **98 cache hits / 210 live calls** via `.local/llm_cache/groq_cache.sqlite`, cap `$0.15`)

## 1. FinanceBench Dev60 (60 Questions — FiSco Hybrid `58/60 VERIFIED`, `55/60 V2`)

| RAGAS Metric | Score | Scope |
|---|---:|---|
| **Faithfulness** | **0.9438** (94.4%) | Released answers (`60/60`) |
| **Answer Relevancy (on released)** | **0.7800** (78.0%) | Released answers (`60/60`) |
| **Answer Relevancy (all 60)** | **0.7800** (78.0%) | All 60 questions (abstain = `0.0`) |
| **Context Precision (AP@K)** | **0.9306** (93.1%) | All 60 questions |
| **Context Recall** | **0.9333** (93.3%) | All 60 questions |

## 2. Fresh SEC Dev24 Head-to-Head (20 Answerable Questions + 4 Negative Traps)

| Arm | RAGAS Faithfulness (released) | RAGAS Answer Relevancy (released) | Answerable Released | Negative False Releases (`/4`) |
|---|---:|---:|---:|---:|
| **FiSco Evidence-Gated Hybrid** | **0.9643** (96.4%) | **0.8533** (85.3%) | 14/20 | **0/3 Pre-Gate (`0` LLM) + 1/4 factual refutation** |
| Unverified LLM Citation-QA Baseline | 0.6167 (61.7%) | 0.6820 (68.2%) | 20/20 | **4/4 (100% false releases)** |

> **Methodological Disclosure:** RAGAS scores are reported strictly in parallel alongside FiSco's deterministic verification gates (`M6_GRADER`, `Grounded Grader V2`, verbatim physical-page `page_text_span`, Python `Decimal` AST verifier, and negative-control refusal audits). RAGAS alone does not catch subtle financial unit/scope traps.
