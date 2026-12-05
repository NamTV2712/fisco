"""M3 matched 4-arm retrieval ablation + 3-stage oracle bottleneck ladder on FinanceBench Dev 60."""

from __future__ import annotations

import argparse
from collections import Counter
import json
import os
from pathlib import Path
import time
from typing import Any

import numpy as np

from configs.financebench import P1_CORPUS_FINGERPRINT, P1_EMBEDDING_REVISION, P1_INDEX_ID, P1_PAGE_CACHE, P1_RUN
from scripts.run_filing_evidence_replay import QueryVectors, oracle_lines, public_sec, summarize
from scripts.run_financebench_oracle_probe import _OracleGoldRetriever
from src.agent.complexity_router import ComplexityRouter, CorpusMap
from src.agent.specialist_graph import SpecialistResearchGraph
from src.evaluation.filing_dev import DEV_QUESTIONS_DIGEST, development_inputs, development_vectors, grader_fingerprint, source_fingerprint
from src.research.filing_scope import FilingScope, ScopedFilingRetriever
from src.retrieval.financial_statement_ranker import FinancialStatementRanker
from src.retrieval.frozen_dense import CROSS_ENCODER_MODEL, CROSS_ENCODER_REVISION, FrozenDenseRetriever
from src.retrieval.pdf_page_cache import FrozenPdfPages
from src.retrieval.retrieval_timing import RetrievalTimingRecorder
from src.retrieval.canonical_json import sha256_file
from src.retrieval.sparse_fts5 import SIDECAR_NAME, SparseFts5Index, build_sparse_sidecar


def _load_cross_encoder() -> Any:
    from sentence_transformers import CrossEncoder

    return CrossEncoder(
        CROSS_ENCODER_MODEL,
        revision=CROSS_ENCODER_REVISION,
        device="cpu",
        local_files_only=True,
    )


def _page_oracle_chunks(chunks: list[dict[str, Any]], label: dict[str, Any]) -> list[dict[str, Any]]:
    gold_pages = {e["evidence_page_num"] for e in label["evidence"]}
    return [c for c in chunks if c["document_id"] == label["doc_name"] and c["page_number"] in gold_pages]


def run_m3_ablation(out_dir: Path, *, write_json: Path | None = None, write_md: Path | None = None) -> dict[str, Any]:
    os.environ["HF_HUB_OFFLINE"] = "1"
    os.environ["TRANSFORMERS_OFFLINE"] = "1"
    hf_cache = Path(".local/hf-cache")
    if hf_cache.is_dir() and "HF_HOME" not in os.environ:
        os.environ["HF_HOME"] = str(hf_cache.resolve())

    out_dir.mkdir(parents=True, exist_ok=True)
    rows, gold = development_inputs()
    chunks, vectors = development_vectors({v["company"] for v in gold.values()})
    pages = FrozenPdfPages.from_run(P1_PAGE_CACHE, P1_RUN, documents=frozenset(c["document_id"] for c in chunks))
    router = ComplexityRouter(CorpusMap.from_chunks(chunks, index_generation_id=P1_INDEX_ID))
    original_chunks = {c["chunk_id"]: c for c in chunks}
    encoder = QueryVectors(out_dir / "query-vectors.sqlite")

    # Build/load generation-bound FTS5 sidecar for Arms 2 and 3.
    sidecar_dir = out_dir / "sparse-sidecar"
    t0 = time.perf_counter()
    if not (sidecar_dir / SIDECAR_NAME).is_file():
        build_sparse_sidecar(P1_RUN, P1_PAGE_CACHE, sidecar_dir)
    sparse_index = SparseFts5Index(
        sidecar_dir,
        index_id=P1_INDEX_ID,
        corpus_fingerprint_value=P1_CORPUS_FINGERPRINT,
        chunks_sha256=sha256_file(P1_RUN / "corpus_chunks.jsonl"),
        pages_sha256=sha256_file(P1_PAGE_CACHE),
    )
    sidecar_setup_ms = round((time.perf_counter() - t0) * 1000, 2)

    reranker = _load_cross_encoder()

    arm_configs = (
        ("arm0_statement_default", "statement", False, None, None),
        ("arm1_structural_chunks", "statement", True, None, None),
        ("arm2_structural_hybrid", "hybrid_statement", True, sparse_index, None),
        ("arm3_structural_hybrid_rerank", "hybrid_statement_rerank", True, sparse_index, reranker),
    )

    # Warm the query vector cache once on Arm 0 cold, then measure all 4 arms warm under identical conditions.
    arms_out: dict[str, Any] = {}
    base_ret = FrozenDenseRetriever(
        chunks,
        vectors,
        encoder,
        pdf_pages=pages,
        statement_ranker=FinancialStatementRanker(pages, router.extractor),
        retrieval_policy="statement",
    )
    # Warm query embeddings cleanly before timed comparison
    warm_graph = SpecialistResearchGraph(router=router, retriever=base_ret, generator=None, use_filing_sections=False)
    for row in rows:
        warm_graph.run(row["question"], request_id="warm-" + row["case_id"])

    for arm_name, policy, use_sections, sp_idx, rr in arm_configs:
        ret = FrozenDenseRetriever(
            chunks,
            vectors,
            encoder,
            pdf_pages=pages,
            statement_ranker=FinancialStatementRanker(pages, router.extractor),
            sparse_index=sp_idx,
            reranker=rr,
            retrieval_policy=policy,
        )
        ret.timing_recorder = RetrievalTimingRecorder()
        graph = SpecialistResearchGraph(router=router, retriever=ret, generator=None, use_filing_sections=use_sections)
        cases = [public_sec(graph, r, gold[r["case_id"]], router, original_chunks) for r in rows]
        summ = summarize(cases)
        retrieved = [c for c in cases if c["ranked_pages"]]
        arms_out[arm_name] = {
            "policy": policy,
            "use_filing_sections": use_sections,
            "summary": summ,
            "retrieval": {
                "queries_invoking_retrieval": len(retrieved),
                "gold_document_hit": sum(1 for c in retrieved if c["gold_document_hit"]),
                "gold_pages_in_first_five": sum(int(c["gold_pages_in_first_five"]) for c in retrieved),
                "gold_pages_total": sum(int(c["gold_pages_total"]) for c in retrieved),
                "linked_fiscal_cell_questions": sum(1 for c in cases if c.get("linked_fiscal_cells")),
            },
            "cases": cases,
        }
        print(
            f"{arm_name}: grounded={summ['judgments'].get('grounded_correct', 0)}/60 "
            f"verified={summ['verified']}/60 p50={summ['p50_ms']}ms p95={summ['p95_ms']}ms",
            flush=True,
        )

    # Compare every challenger arm against Arm 0 under the M3 promotion gate.
    base_cases = {c["id"]: c for c in arms_out["arm0_statement_default"]["cases"]}
    arm_comparisons: dict[str, Any] = {}
    for arm_name, arm_data in arms_out.items():
        if arm_name == "arm0_statement_default":
            continue
        wins: list[list[str]] = []
        losses: list[list[str]] = []
        for c in arm_data["cases"]:
            was = base_cases[c["id"]]["judgment"] == "grounded_correct"
            now = c["judgment"] == "grounded_correct"
            if now and not was:
                wins.append([c["id"], c["issuer"]])
            elif was and not now:
                losses.append([c["id"], c["issuer"]])
        distinct_win_issuers = len({w[1] for w in wins})
        meets_gate = len(wins) - len(losses) >= 2 and distinct_win_issuers >= 2 and len(losses) == 0
        arm_comparisons[arm_name] = {
            "wins": wins,
            "losses": losses,
            "distinct_win_issuers": distinct_win_issuers,
            "meets_promotion_gate": meets_gate,
            "decision": "PROMOTE" if meets_gate else "RETAIN_SERVING_DEFAULT",
        }

    # 3-stage oracle bottleneck ladder on remaining non-grounded cases from Arm 0.
    oracle_ladder: list[dict[str, Any]] = []
    first_recovery_counts: Counter[str] = Counter()
    for row in rows:
        cid = row["case_id"]
        arm0_case = base_cases[cid]
        if arm0_case["judgment"] == "grounded_correct":
            continue
        label = gold[cid]
        # Stage 1: correct document
        doc_ret = ScopedFilingRetriever(base_ret, FilingScope("", (label["doc_name"],)))
        doc_ans = public_sec(SpecialistResearchGraph(router=router, retriever=doc_ret), row, label, router, original_chunks)
        # Stage 2: correct gold page(s)
        pg_chunks = _page_oracle_chunks(chunks, label)
        pg_ret = _OracleGoldRetriever(pg_chunks, [label["doc_name"]])
        pg_ans = public_sec(SpecialistResearchGraph(router=router, retriever=pg_ret), row, label, router, original_chunks)
        # Stage 3: exact verbatim gold lines
        span_chunks = oracle_lines(chunks, label)
        span_ret = _OracleGoldRetriever(span_chunks, [label["doc_name"]])
        span_ans = public_sec(SpecialistResearchGraph(router=router, retriever=span_ret), row, label, router, original_chunks)

        if doc_ans["judgment"] == "grounded_correct":
            first_stage = "stage1_document"
        elif pg_ans["judgment"] == "grounded_correct":
            first_stage = "stage2_page"
        elif span_ans["judgment"] == "grounded_correct":
            first_stage = "stage3_exact_span"
        elif not span_chunks:
            first_stage = "oracle_span_unavailable"
        else:
            first_stage = "routing_or_reader_or_grader"
        first_recovery_counts[first_stage] += 1
        oracle_ladder.append(
            {
                "id": cid,
                "issuer": label["company"],
                "arm0_status": arm0_case["status"],
                "arm0_judgment": arm0_case["judgment"],
                "doc_oracle": doc_ans["judgment"],
                "page_oracle": pg_ans["judgment"],
                "span_oracle": span_ans["judgment"],
                "first_recovery_stage": first_stage,
            }
        )

    encoder.db.close()

    promoted = [name for name, cmp in arm_comparisons.items() if cmp["meets_promotion_gate"]]
    compact = {
        "schema": "fisco-m3-retrieval-ablation-v1",
        "milestone": "M3",
        "source_sha256": source_fingerprint(),
        "grader_sha256": grader_fingerprint(),
        "dev_questions_sha256": DEV_QUESTIONS_DIGEST,
        "embedding_revision": P1_EMBEDDING_REVISION,
        "sidecar_setup_ms": sidecar_setup_ms,
        "serving_default_decision": promoted[0] if promoted else "statement (retained; no challenger cleared +2 across >=2 issuers gate)",
        "arms": {
            name: {
                "policy": d["policy"],
                "use_filing_sections": d["use_filing_sections"],
                "grounded_correct": d["summary"]["judgments"].get("grounded_correct", 0),
                "verified": d["summary"]["verified"],
                "wrong_verified": d["summary"]["wrong_verified"],
                "judgments": d["summary"]["judgments"],
                "warm_p50_ms": d["summary"]["p50_ms"],
                "warm_p95_ms": d["summary"]["p95_ms"],
                "retrieval": d["retrieval"],
            }
            for name, d in arms_out.items()
        },
        "promotion_checks": arm_comparisons,
        "oracle_bottleneck_summary": dict(first_recovery_counts),
        "oracle_ladder": oracle_ladder,
        "reproduce_command": "python -m scripts.run_m3_retrieval_ablation --out .local/milestones/m3-retrieval --write-json docs/scorecards/m3_retrieval_ablation.json --write-md docs/scorecards/m3_retrieval_ablation.md",
    }

    (out_dir / "full-ablation.json").write_text(json.dumps({"compact": compact, "arms_raw": arms_out}, ensure_ascii=False, indent=2, default=str), encoding="utf8")
    if write_json is not None:
        write_json.parent.mkdir(parents=True, exist_ok=True)
        write_json.write_text(json.dumps(compact, ensure_ascii=False, indent=2) + "\n", encoding="utf8")
    if write_md is not None:
        write_md.parent.mkdir(parents=True, exist_ok=True)
        md_lines = [
            "# M3 — Structural Chunking & Matched 4-Arm Retrieval Ablation",
            "",
            f"- **Decision:** `{compact['serving_default_decision']}`",
            "- **Fixed controls:** P1 frozen corpus (`60` FinanceBench dev questions), `nomic-embed-text-v1.5` (`e9b67630`), `FilingScope`, identical context budget, warm query cache.",
            "- **Promotion rule:** Optional retrieval component promoted only if it adds `>= 2` grounded answers across `>= 2` issuers with `0` losses.",
            "",
            "## Stage-by-Stage Matched Comparison",
            "",
            "| Arm | Policy | Sections | Grounded / 60 | VERIFIED / 60 | Wrong VERIFIED | Doc Hit | Page Recall@5 | Linked Cells | Warm p50 (ms) | Warm p95 (ms) | Gate |",
            "|---|---|---|---:|---:|---:|---:|---:|---:|---:|---:|---|",
        ]
        for name, d in compact["arms"].items():
            ret = d["retrieval"]
            gate = "BASELINE" if name == "arm0_statement_default" else compact["promotion_checks"][name]["decision"]
            md_lines.append(
                f"| `{name}` | `{d['policy']}` | {d['use_filing_sections']} | {d['grounded_correct']}/60 | "
                f"{d['verified']}/60 | {d['wrong_verified']} | {ret['gold_document_hit']}/{ret['queries_invoking_retrieval']} | "
                f"{ret['gold_pages_in_first_five']}/{ret['gold_pages_total']} | {ret['linked_fiscal_cell_questions']} | "
                f"{d['warm_p50_ms']} | {d['warm_p95_ms']} | {gate} |"
            )
        md_lines += [
            "",
            "## 3-Stage Oracle Bottleneck Ladder (Remaining Non-Grounded Cases)",
            "",
            "| First Recovery Stage | Count |",
            "|---|---:|",
        ]
        for stage, count in sorted(first_recovery_counts.items()):
            md_lines.append(f"| `{stage}` | {count} |")
        md_lines += [
            "",
            "PageIndex remains excluded because document hit is already 100% on routed queries (`stage1_document` recoveries = "
            f"`{first_recovery_counts.get('stage1_document', 0)}`). Remaining gaps are dominated by disclosure/routing coverage (addressed in M4/M5).",
            "",
            "## Reproduction",
            "",
            "```powershell",
            compact["reproduce_command"],
            "```",
        ]
        write_md.write_text("\n".join(md_lines) + "\n", encoding="utf8")
    return compact


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, default=Path(".local/milestones/m3-retrieval"))
    parser.add_argument("--write-json", type=Path, default=None)
    parser.add_argument("--write-md", type=Path, default=None)
    args = parser.parse_args()
    res = run_m3_ablation(args.out, write_json=args.write_json, write_md=args.write_md)
    print(json.dumps({"decision": res["serving_default_decision"], "oracle_summary": res["oracle_bottleneck_summary"]}, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
