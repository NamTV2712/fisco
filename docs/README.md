# FiSco Documentation Index

FiSco (Financial Scope) is a bilingual (English/Vietnamese) agentic RAG system for U.S. SEC filings and Vietnamese financial statements (VAS). This index maps the public entry points, architecture specifications, evaluation records, and historical research archives.

---

## Getting Started

- [Project Overview & Quick Start](../README.md) — Product summary, worked examples, architecture diagrams, and Docker/local launch commands.
- [Operator Runbook](OPERATOR_RUNBOOK.md) — Docker single-user workspace, authenticated Enterprise Pilot, Windows launcher (`demo.ps1`), PostgreSQL refresh, and troubleshooting.
- [Recorded Retrieval Comparison](DEMO_COMPARISON_REPLAY.md) — Explore recorded SEC execution traces and policy comparisons ([recorded JSON](demo_comparison_replay.json)) without local setup.
- [Historical Local Research Workspace](LOCAL_RESEARCH.md) — Original M15 single-user workspace notes and offline replay setup.

## System Architecture

- [System Architecture](ARCHITECTURE.md) — End-to-end query execution, LangGraph workflows, PostgreSQL 17 hybrid retrieval, document ingestion, calculations, and deployment surfaces.
- [Final Architecture Specification](architecture/FINAL_ARCHITECTURE.md) — Consolidated design specification across research and evidence-control planes.
- [Financial Fact Architecture](architecture/FINANCIAL_FACT_ARCHITECTURE.md) — Structured fact identity, reporting scope, and fiscal period semantics.
- [Architecture Diagrams](assets/excalidraw/) — Editable Excalidraw sources and exported SVGs used in the root documentation.
- [UI Design & Information Architecture](ui/INFORMATION_ARCHITECTURE.md) — Frontend layout, localization ([Localization Guide](ui/LOCALIZATION_GUIDE.md)), and component architecture.

## Agent Orchestration

- [Specialist Research Graph](architecture/SPECIALIST_RESEARCH_GRAPH.md) — LangGraph `StateGraph` supervisor, conditional `Send` fan-out, parallel merge reducer, and stopping rules.
- [Complexity Routing](architecture/COMPLEXITY_ROUTING.md) — `FAST`, `RESEARCH`, and `UNSUPPORTED` route classification and pre-execution resource ceilings.
- [Multi-Agent Architecture](architecture/MULTI_AGENT_ARCHITECTURE.md) & [Parallel Research](architecture/PARALLEL_RESEARCH.md) — Worker specialization, concurrency bounds, and order-independent evidence merging.
- [Corpus-Aware Planning](architecture/CORPUS_AWARE_PLANNING.md) — Compiling financial questions into typed requirement slots and filing-scoped task plans.

## Financial Document Ingestion

- [Document Intelligence](architecture/DOCUMENT_INTELLIGENCE.md) — SEC EDGAR HTML/XBRL parsing, PDF page/table extraction, and provenance tracking.
- [Vietnam Market Pilot Plan](VN_MARKET_PILOT_PLAN.md) — Vietnamese VAS (`TT200`, `TT49`, `TT210`) filing ingestion, versioned publication cutoffs, and local OCR workflow.
- [Worked Examples & Catalog Fixtures](examples/) — Margin-bridge walkthrough, Vietnam pilot source catalog (`vn_pilot_sources.csv`), top-50 issuer catalog, and exported Excel workbooks.

## Retrieval and Reranking

- [Hybrid Retrieval Overview](ARCHITECTURE.md#hybrid-retrieval) — PostgreSQL 17 `pgvector` HNSW cosine search (`nomic-embed-text-v1.5`), GIN full-text search, Reciprocal Rank Fusion (`1 / (60 + rank)`), and optional cross-encoder reranking.
- [Advanced Retrieval](architecture/ADVANCED_RETRIEVAL.md) & [Retrieval Redesign](architecture/RETRIEVAL_REDESIGN.md) — Statement-aware ranking, scoped search pushdown, and adaptive retrieval controls.
- [Retrieval Research](research/RETRIEVAL_RESEARCH.md), [Hard-Negative Retrieval](research/HARD_NEGATIVE_RETRIEVAL.md), [Retrieval Benchmark Results](research/RETRIEVAL_BENCHMARK_RESULTS.md), [Retrieval Diagnostics](research/RETRIEVAL_DIAGNOSTICS_RESULTS.md), and [Retrieval Failure Analysis](research/RETRIEVAL_FAILURE_ANALYSIS.md).

## Numerical Reasoning and Verification

- [Financial Calculation & Verification](ARCHITECTURE.md#financial-calculation-and-verification) — Exact Python `Decimal` arithmetic, sign normalization, and calculation trees.
- [Evidence Ledger](architecture/EVIDENCE_LEDGER.md) — Request-scoped provenance graph linking source chunks/cells to operands, derived values, and claims.
- [Evidence Policy Engine](architecture/EVIDENCE_POLICY_ENGINE.md) — Hard-rejection rules for entity, period, unit, scope, and conflict mismatches.
- [Advanced Verification](architecture/ADVANCED_VERIFICATION.md) — Atomic claim checking, citation support verification, and fail-closed `VERIFIED` / `PARTIAL` / `ABSTAIN` / `UNSUPPORTED` / `REJECTED` release gates.

## Benchmark Results

- [Current Benchmarks](BENCHMARKS.md) — Measured PostgreSQL 17 results on FinanceBench SEC150 (`c3d3e76`, 140/150 Grounded V2) and Vietnam VN80 (`fe8f2e4`, 78/80 rubric), combined 230-query custom RAG evaluation, latency, cost, and limitations.
- [Published Aggregate Scorecards](scorecards/) — Machine-readable JSON and Markdown summaries including [SEC150 PG17 (`c3d3e76`)](scorecards/sec150-postgres-c3d3e76.json) and [PG17 Ablation & RAG Evaluation (`55b8de9`)](scorecards/pg17-ablation-55b8de9.json).
- [Historical P5 Benchmark Results](BENCHMARK_RESULTS.md) & [Failure Analysis](FAILURE_ANALYSIS.md) — Earlier P5 end-to-end baseline results and taxonomy.

## Evaluation Methodology

- [Evaluation & Acceptance Protocol](evaluation/EVALUATION_AND_ACCEPTANCE.md) — Release gates, exposure tracking, and provenance requirements.
- [Dataset Protocol](evaluation/DATASET_PROTOCOL.md) & [Vietnam Split Manifest](VN_EVAL_SPLIT_MANIFEST.json) — Cohort splits, dataset licenses, and sealed test-set isolation (Vietnamese sealed Test30 remains unopened).
- [End-to-End Evaluation Protocol](evaluation/END_TO_END_EVALUATION_PROTOCOL.md) & [General Evaluation Protocol](evaluation/EVALUATION_PROTOCOL.md) — Frozen prediction receipts, decoupled grading, and budgeted execution.
- [Decision Evaluation](evaluation/DECISION_EVALUATION.md), [Decision Calibration](evaluation/DECISION_CALIBRATION.md), [Evidence Policy Evaluation](evaluation/EVIDENCE_POLICY_EVALUATION.md), [Adaptive Retrieval Evaluation](evaluation/ADAPTIVE_RETRIEVAL_EVALUATION.md), and [Verification Evaluation](evaluation/VERIFICATION_EVALUATION.md).
- [Filing Evidence Replay](evaluation/FILING_EVIDENCE_REPLAY.md), [Demo Reproduction](evaluation/DEMO_REPRODUCTION.md), [Final Qualification](evaluation/FINAL_QUALIFICATION.md), and [Final Pilot Qualification Report](evaluation/FINAL_PILOT_QUALIFICATION_REPORT.md).

## Ablation Studies

- [PostgreSQL 17 & Historical Ablation Studies](ABLATION_STUDY.md) — Controlled PostgreSQL 17 ablations (hybrid vs. dense vs. FTS-only, cross-encoder reranking, adaptive vs. fixed routing, verifier bypass, and VN80 retrieval tiers), plus historical P5 A0–A5 and M13 workflow ablations.
- [FinanceBench Oracle Probe Diagnosis](FINANCEBENCH_ORACLE_PROBE_DIAGNOSIS.md) — Diagnostic analysis of retrieval vs. reasoning ceilings.

## AWS Deployment

- [AWS Terraform Deployment Guide](../deploy/aws/README.md) — Single-user workspace architecture on CloudFront, AWS WAF, ALB, private EC2 (`m7i-flex.large`), private RDS PostgreSQL 17 + pgvector, private S3 via VPC Gateway Endpoint, and Secrets Manager.
- [AWS Architecture Diagram](assets/fisco-aws.png) ([Draw.io source](assets/fisco-aws.drawio)).

## MCP Integration

- [FiSco Local SEC MCP Server](MCP_SERVER.md) — Stdio JSON-RPC 2.0 / FastMCP tool definitions (`sec_find_filings`, `sec_search_evidence`, `sec_read_evidence`, `sec_answer_question`, `sec_peer_grid`, `sec_explain_margin_change`), portable client configuration, and CLI/Web/MCP parity checks.

## Operational Guidance

- [Docker Single-User Workspace](OPERATOR_RUNBOOK.md#run-the-docker-workspace) — Local Compose stack, optional OCR override, and environment settings.
- [Authenticated Enterprise Pilot](OPERATOR_RUNBOOK.md#run-the-docker-pilot) — OIDC authentication, RBAC role grants, PostgreSQL job queue, and GHCR release/rollback procedures.
- [Refreshing PostgreSQL & Offline Checks](OPERATOR_RUNBOOK.md#refreshing-postgresql) — Idempotent chunk/embedding backfill CLI and offline regression suite.
- [Pilot Metrics & Delivery Plan](evaluation/PILOT_METRICS_AND_DELIVERY_PLAN.md) & [Acceptance Plan Amendment](evaluation/ACCEPTANCE_PLAN_AMENDMENT_2026-11-23.md).

## Historical Research and Experiments

- [Milestone History](MILESTONE_HISTORY.md) — Chronological index of `P0`–`P5`, `M1`–`M39`, and `G0`–`G7` engineering milestones and legacy CLI commands.
- [G7 Research Report](archive/milestones/G7_RESEARCH_REPORT.md) — Consolidated G0–G7 SEC Inline XBRL, structured/document arm comparisons, and hosted/local model baseline report.
- [Milestone Reports Archive](archive/milestones/) — Complete `G0`–`G7`, `Post-M15`, `D1`–`D8`, and `M1`–`M14` milestone reports and manifests.
- [Experiment Log](archive/experiments/EXPERIMENT_LOG.md) — Chronological experiment records and intermediate findings.
- [Research Agenda](research/RESEARCH_AGENDA.md), [Research Backlog](research/RESEARCH_BACKLOG.md), and [Open-Source Research Survey](research/OPEN_SOURCE_RESEARCH.md).
- [Historical Audits](archive/historical-audits/) — Early [Source Code Audit](archive/historical-audits/SOURCE_CODE_AUDIT.md), [Source Reuse Matrix](archive/historical-audits/SOURCE_REUSE_MATRIX.md), [Current Architecture Audit](archive/historical-audits/CURRENT_ARCHITECTURE_AUDIT.md), and [Specification Audit](archive/historical-audits/SPECIFICATION_AUDIT.md).
- [Scorecard Archive](scorecards/) — Frozen per-milestone evaluation reports (`m0` through `m40`).

---

## Directory Layout

| Directory | Purpose |
|---|---|
| `docs/` | Stable public entry points, this index, and script-referenced manifests |
| `docs/architecture/` | Deep-dive system, routing, retrieval, ledger, and verification specs |
| `docs/evaluation/` | Evaluation protocols, calibration studies, and pilot qualification reports |
| `docs/research/` | Retrieval diagnostics, hard-negative analysis, and open-source research |
| `docs/scorecards/` | Published aggregate JSON and Markdown benchmark scorecards |
| `docs/archive/` | Historical milestone reports (`milestones/`), experiment logs (`experiments/`), and early audits (`historical-audits/`) |
| `docs/examples/` | Worked demos, source catalogs, and audited spreadsheet exports |
| `docs/assets/` | Excalidraw diagrams, AWS architecture graphics, and README posters |
| `docs/ui/` | Frontend information architecture, copy, and localization guides |
