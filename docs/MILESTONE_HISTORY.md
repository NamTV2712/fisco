# FiSco Milestone & Evaluation History

This document preserves the historical engineering milestones (`P0`–`P5`, `M1`–`M39`, `G0`–`G7`), retrieval research commands, and legacy workspace notes moved from the main landing page. See the [latest pinned evaluation results](BENCHMARKS.md) for current scores.

---

## Historical Evaluation Roadmap

| Phase | Scope | Status |
|---|---|---|
| P0 | Source audit, migration, independent retrieval smoke | Complete ([Source Audit](archive/historical-audits/SOURCE_CODE_AUDIT.md), [Reuse Matrix](archive/historical-audits/SOURCE_REUSE_MATRIX.md)) |
| P1 | FinanceBench acquisition, corpus coverage, retrieval baselines | Complete ([Dataset Protocol](evaluation/DATASET_PROTOCOL.md), [Retrieval Results](research/RETRIEVAL_BENCHMARK_RESULTS.md)) |
| P2 | Evidence requirements, coverage analysis, answer/retrieve/abstain | Complete ([Architecture](ARCHITECTURE.md), [Decision Evaluation](evaluation/DECISION_EVALUATION.md)) |
| P3 | Bounded adaptive retrieval for explicit evidence gaps | Complete ([Adaptive Retrieval](evaluation/ADAPTIVE_RETRIEVAL_EVALUATION.md)) |
| P4 | Claim, citation, contradiction, and numerical verification | Complete ([Verification Evaluation](evaluation/VERIFICATION_EVALUATION.md)) |
| P5 | Controlled A0–A5 benchmark and failure analysis | Complete ([End-to-End Protocol](evaluation/END_TO_END_EVALUATION_PROTOCOL.md), [Benchmark Results](BENCHMARK_RESULTS.md)) |
| M1 | End-to-end retrieval, decision, adaptive retrieval, generation, and verification baseline | Complete ([M1 Diagnosis](archive/milestones/M1_DEVELOPMENT_60_CASE_DIAGNOSIS.md)) |
| M2 | Retrieval stage diagnostics (7-policy paired evaluation; `statement` retained) | Complete ([M2 Decision](archive/milestones/M2_ADAPTIVE_RETRIEVAL_DECISION_2026-11-24.md)) |
| M3–M5 | Candidate Evidence Policy Engine, Complexity Router, and Live SEC evaluation | Complete ([M5 Evaluation Report](archive/milestones/M5_EVALUATION_AND_LIVE_SEC_REPORT_2026-11-24.md)) |
| M6–M10 | Shared Evidence Ledger, Peer Grid, Watchlist, and Enterprise Pilot | Complete ([M6–M10 Report](archive/milestones/M6_M10_ENTERPRISE_AND_PEER_GRID_REPORT_2026-11-24.md), [M6 Scorecard](scorecards/m6_final_qualification.md)) |
| M11–M14 | Margin bridge, PDF table intelligence, hard-negative retrieval, solo/specialist ablations | Complete ([M11–M14 Report](archive/milestones/M11_M14_PILOT_AND_MARGIN_BRIDGE.md), [M12 Qualification](scorecards/m12_final_qualification.md)) |
| M15–M18 | Local research workspace, auditable credit-review workbooks, locked comparison | Complete ([Local Research](LOCAL_RESEARCH.md), [M17 Demo](scorecards/m17_credit_review_demo.md), [M18 Scorecard](scorecards/m18_final_qualification.md)) |
| M19–M23 | Grounded Grader V2, Evidence-Gated Open-QA LLM Reader, VN expanded audit | Complete ([M21](scorecards/m21_hybrid_benchmark.md), [M22](scorecards/m22_vn_expanded_audit.md), [M23](scorecards/m23_final_report.md)) |
| M24–M34 | FinRank 130 Open-QA, PageIndex-Lite, RAGAS 4-metric audit, M34 baseline & CI | Complete ([M30](scorecards/m30_hybrid_benchmark.md), [M32 RAGAS](scorecards/m32_ragas_eval.md), [M34 Baseline](scorecards/m34_baseline_and_ci.md)) |
| M35–M39 | FinRank forensics, M37 ablations, M38 operational drill, M39 retrieval baseline | Complete ([M35](scorecards/m35_finrank_forensics.md), [M37](scorecards/m37_ablations.md), [M38](scorecards/m38_pilot_candidate_handoff.md), [M39](scorecards/m39_baseline_retrieval.md)) |
| G0–G7 | SEC iXBRL cohorts, Groq observer baselines, primary scoring, and research report | Complete ([G0](archive/milestones/G0_BASELINE.md), [G2 Inline](archive/milestones/G2_SEC_INLINE_TRANSFORMS.md), [G7 Report](archive/milestones/G7_RESEARCH_REPORT.md)) |

---

## Historical Benchmark Highlights

- **P1–P5 Retrieval & E2E Foundation:** Evaluated the 150-case FinanceBench sample across BM25, dense Qdrant (`nomic-embed-text-v1.5`), hybrid RRF, and MiniLM cross-encoder reranking. Dense retrieval led at P1 (`Recall@10 = 0.4167`), while M1.4's scoped FTS5 `rowid` pushdown achieved **2.44× p50 / 2.08× p95** single-document speedup (`22.86 → 9.36 ms` p50).
- **M3–M5 (`5d1570f`):** Reached **22/22** genuinely grounded `VERIFIED` releases across 10 issuers (`0` incorrect releases). `adaptive_v2_no_rerank` cut FTS5 calls by 75% and `adaptive_v2` cut MiniLM pairs by 95%, while retaining `statement` as the serving default.
- **M6–M18 (`33/60` M6 Strict):** Progressed from `25/60` (M6) → `31/60` (M12) → `33/60` strict / `52/60` `VERIFIED` (M18), with `52/52` reopenable spans/cells and warm p95 `250.08 ms`.
- **M19–M34 (Grounded V2 & RAGAS Cross-Check):** Introduced Grounded V2 and the Evidence-Gated Open-QA LLM Reader (`openai/gpt-oss-120b`), reaching `54/60` deterministic V2 / `55/60` V2 with blind judge on Dev60 (`M34`), `103/130` unseeded FinRank releases (`M30`), and `18/18` grounded + `6/6` safe refusals on VN Dev24 at `$0.00` LLM cost.
- **Live PG & Cisco FY2026 Demo:** See [DEMO_COMPARISON_REPLAY.md](DEMO_COMPARISON_REPLAY.md) for the recorded retrieval comparison, [Cisco Margin Bridge Walkthrough](examples/margin-bridge/cisco-walkthrough.mp4), and [M11–M14 Pilot Report](archive/milestones/M11_M14_PILOT_AND_MARGIN_BRIDGE.md).

---

## Legacy CLI & Ingestion Commands

### SEC EDGAR Ingestion & Indexing

```powershell
# Configure SEC_USER_AGENT in .env before running live SEC downloads
python -m scripts.download_filings
python -m scripts.chunk_filings
python -m scripts.add_table_chunks
python -m scripts.embed_chunks --generation-id <new-generation-id>
# Set EMBEDDING_GENERATION_PATH to the completed generation in .env
python -m scripts.index_chunks
```

### FinanceBench Retrieval & P5 E2E Commands

```powershell
# P1 retrieval presets (BM25, dense, hybrid RRF, hybrid + rerank)
python -m scripts.download_financebench
python -m scripts.run_financebench_retrieval

# P5 end-to-end preflight (no API calls) and budgeted provider run
python -m scripts.run_end_to_end_benchmark
python -m scripts.run_end_to_end_benchmark --provider-run --max-provider-calls <count> --max-cost-usd <usd-cap>
```

### Offline Retrieval Comparison & Qualification

```powershell
$env:HF_HUB_OFFLINE = "1"
$env:TRANSFORMERS_OFFLINE = "1"
.venv/Scripts/python.exe -m scripts.compare_chunk_retrieval <questions.jsonl> <out.json> --hybrid --budget 10
.venv/Scripts/python.exe -m scripts.qualify_product offline --out <out_dir>
```

For Windows UI setup, PostgreSQL 17 Docker rehearsal (`scripts.test_postgres17 --browser`), and troubleshooting, see [OPERATOR_RUNBOOK.md](OPERATOR_RUNBOOK.md) and [LOCAL_RESEARCH.md](LOCAL_RESEARCH.md).
