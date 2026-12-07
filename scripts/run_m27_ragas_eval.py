"""M27: Parallel RAGAS 4-Metric evaluation on FinanceBench Dev60 and Fresh SEC Dev24 (Groq + local BGE).

Runs strictly in parallel with M6 Frozen Grader and Grounded Grader V2 (zero changes to existing graders).
"""

from __future__ import annotations

import argparse
import json
from decimal import Decimal
from pathlib import Path
from typing import Any

from configs.financebench import P1_EMBEDDING_REVISION
from scripts.financebench_dev_pack import DEV_PACK, M6_GRADER, load_dev_questions
from scripts.run_m21_hybrid_benchmark import DEV24_SEC, _build_resilient_groq_llm
from src.evaluation.benchmark_io import write_json_atomic
from src.evaluation.filing_dev import grader_fingerprint, source_fingerprint
from src.evaluation.ragas_eval import (
    score_answer_relevancy,
    score_context_precision,
    score_context_recall,
    score_faithfulness,
    summarize_ragas,
)
from src.retrieval.embedder import Embedder
from src.retrieval.pdf_page_cache import FrozenPdfPages
from src.runtime.evidence_gated_llm_reader import LLMBudgetTracker
from src.runtime.llm_disk_cache import get_cache_stats


DEFAULT_DEV60_HYBRID = Path(".local/milestones/m21-hybrid/dev60-hybrid-warm.json")
DEFAULT_DEV24_PREDS = Path(".local/milestones/m25-hybrid/sec-dev24-3arm-predictions.json")
OUT_LOCAL = Path(".local/milestones/m27-ragas")
OUT_JSON = Path("docs/scorecards/m27_ragas_eval.json")
OUT_MD = Path("docs/scorecards/m27_ragas_eval.md")


def _format_structured_page(raw: str) -> str:
    """Preserve physical PDF table row newlines (`\\n`) while collapsing excess horizontal whitespace."""
    lines = [" ".join(ln.split()) for ln in (raw or "").splitlines()]
    return "\n".join(ln for ln in lines if ln)


def _center_excerpt(body: str, anchors: list[str], *, max_chars: int = 4200) -> str:
    """Return up to `max_chars` of `body`, centered around the first matching cited anchor (line-aware) if longer."""
    if len(body) <= max_chars:
        return body
    low = body.casefold()
    for anchor in anchors:
        clean = " ".join((anchor or "").split()).strip()
        if len(clean) < 3:
            continue
        pos = low.find(clean[:80].casefold())
        if pos < 0 and len(clean) > 28:
            pos = low.find(clean[:28].casefold())
        if pos >= 0:
            start = max(0, pos - max_chars // 3)
            if start + max_chars > len(body):
                start = max(0, len(body) - max_chars)
            nl = body.rfind("\n", max(0, start - 100), start + 1)
            if nl >= 0:
                start = nl + 1
            return body[start : start + max_chars]
    return body[:max_chars]


def _extract_contexts_for_case(
    case: dict[str, Any],
    pdf_pages: FrozenPdfPages,
    max_contexts: int = 5,
    *,
    max_chars_per_context: int = 4200,
) -> list[str]:
    """Assemble tight, table-preserving (`\\n`) evidence contexts from cited sources (falling back to ranked_pages only when uncited)."""
    seen: set[tuple[str, int]] = set()
    contexts: list[str] = []

    def _add(doc: str | None, pg_0: int | None, *, anchors: list[str] | None = None, fallback_text: str = "") -> None:
        if not doc or pg_0 is None or pg_0 < 0 or (doc, pg_0) in seen or len(contexts) >= max_contexts:
            return
        header = f"[Filing: {doc} | Page {pg_0 + 1}]\n"
        raw = pdf_pages.get(doc, pg_0)
        if raw and raw.strip():
            seen.add((doc, pg_0))
            body = _format_structured_page(raw)
            contexts.append(header + _center_excerpt(body, anchors or [], max_chars=max_chars_per_context - len(header)))
        elif fallback_text and fallback_text.strip():
            seen.add((doc, pg_0))
            contexts.append(header + _format_structured_page(fallback_text)[: max_chars_per_context - len(header)])

    # Group all anchors per cited physical page so centering captures the strongest table/value cue on that page
    page_anchors: dict[tuple[str, int], list[str]] = {}
    page_fallbacks: dict[tuple[str, int], str] = {}
    cited_order: list[tuple[str, int]] = []
    structured_extras: list[str] = []

    for src in case.get("sources") or ():
        doc = src.get("document")
        pg = src.get("page")
        val = str(src.get("value") or src.get("raw_value") or "").strip()
        row_lbl = str(src.get("row_label") or "").strip()
        sec_lbl = str(src.get("section") or "").strip()
        anchors = [a for a in (val, row_lbl, sec_lbl) if a]
        if isinstance(doc, str) and isinstance(pg, int) and pg >= 1:
            key = (doc, pg - 1)
            if key not in page_anchors:
                page_anchors[key] = []
                cited_order.append(key)
            page_anchors[key].extend(anchors)
            if val and key not in page_fallbacks:
                page_fallbacks[key] = val
        elif val:
            label = " | ".join(x for x in (str(doc or ""), sec_lbl, row_lbl, val) if x)
            structured_extras.append(label[:max_chars_per_context])

    # 1. Exact cited physical pages first (tight evidence set actually used to generate & verify the answer)
    for doc, pg_0 in cited_order:
        _add(doc, pg_0, anchors=page_anchors[(doc, pg_0)], fallback_text=page_fallbacks.get((doc, pg_0), ""))
    for extra in structured_extras:
        if len(contexts) < max_contexts and extra not in contexts:
            contexts.append(extra)

    # 2. Only fall back to top ranked_pages when the case had NO cited sources (e.g. abstentions)
    if not contexts:
        for rp in (case.get("ranked_pages") or ())[:3]:
            if isinstance(rp, str) and "#p" in rp:
                doc, pstr = rp.rsplit("#p", 1)
                if pstr.isdigit():
                    _add(doc, int(pstr))
            elif isinstance(rp, dict):
                doc = rp.get("document") or rp.get("doc_name")
                pg = rp.get("page_number")
                if isinstance(doc, str) and isinstance(pg, int):
                    _add(doc, pg)
    return contexts


def _render_md(report: dict[str, Any]) -> str:
    d60 = report["financebench_dev60_ragas"]["summary"]
    d24_h = report["sec_dev24_ragas"]["fisco_evidence_gated_llm"]
    d24_b = report["sec_dev24_ragas"]["llm_citation_qa_baseline"]
    lines = [
        "# M27 Parallel RAGAS 4-Metric Evaluation (Groq + Local BGE)",
        "",
        f"- **Judge LLM:** `{report['judge_model_id']}` (`temperature=0`, exact RAGAS formulas, local BGE `{P1_EMBEDDING_REVISION}` for Answer Relevancy cosine similarity)",
        f"- **Frozen M6 Grader SHA-256:** `{report['grader_sha256']}` (`untouched={report['m6_grader_untouched']}`)",
        f"- **Total Live Spend (Estimated USD):** `${report['budget_summary']['est_usd']}` (`{report['budget_summary']['total_calls']}` calls, cap `${report['budget_summary']['max_usd_cap']}`)",
        "",
        "## 1. FinanceBench Dev60 (60 Questions — FiSco Hybrid `58/60 VERIFIED`, `55/60 V2`)",
        "",
        "| RAGAS Metric | Score | Scope |",
        "|---|---:|---|",
        f"| **Faithfulness** | **{d60['faithfulness_on_released']:.4f}** ({d60['faithfulness_on_released']*100:.1f}%) | Released answers (`{d60['released_cases']}/60`) |",
        f"| **Answer Relevancy (on released)** | **{d60['answer_relevancy_on_released']:.4f}** ({d60['answer_relevancy_on_released']*100:.1f}%) | Released answers (`{d60['released_cases']}/60`) |",
        f"| **Answer Relevancy (all 60)** | **{d60['answer_relevancy_all']:.4f}** ({d60['answer_relevancy_all']*100:.1f}%) | All 60 questions (abstain = `0.0`) |",
        f"| **Context Precision (AP@K)** | **{d60['context_precision_all']:.4f}** ({d60['context_precision_all']*100:.1f}%) | All 60 questions |",
        f"| **Context Recall** | **{d60['context_recall_all']:.4f}** ({d60['context_recall_all']*100:.1f}%) | All 60 questions |",
        "",
        "## 2. Fresh SEC Dev24 Head-to-Head (20 Answerable Questions + 4 Negative Traps)",
        "",
        "| Arm | RAGAS Faithfulness (released) | RAGAS Answer Relevancy (released) | Answerable Released | Negative False Releases (`/4`) |",
        "|---|---:|---:|---:|---:|",
        f"| **FiSco Evidence-Gated Hybrid** | **{d24_h['faithfulness_on_released']:.4f}** ({d24_h['faithfulness_on_released']*100:.1f}%) | **{d24_h['answer_relevancy_on_released']:.4f}** ({d24_h['answer_relevancy_on_released']*100:.1f}%) | {d24_h['released_cases']}/20 | **0/3 Pre-Gate (`0` LLM) + 1/4 factual refutation** |",
        f"| Unverified LLM Citation-QA Baseline | {d24_b['faithfulness_on_released']:.4f} ({d24_b['faithfulness_on_released']*100:.1f}%) | {d24_b['answer_relevancy_on_released']:.4f} ({d24_b['answer_relevancy_on_released']*100:.1f}%) | {d24_b['released_cases']}/20 | **4/4 (100% false releases)** |",
        "",
        "> **Methodological Disclosure:** RAGAS scores are reported strictly in parallel alongside FiSco's deterministic verification gates (`M6_GRADER`, `Grounded Grader V2`, verbatim physical-page `page_text_span`, Python `Decimal` AST verifier, and negative-control refusal audits). RAGAS alone does not catch subtle financial unit/scope traps.",
        "",
    ]
    return "\n".join(lines)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dev60-path", type=Path, default=DEFAULT_DEV60_HYBRID)
    parser.add_argument("--dev24-path", type=Path, default=DEFAULT_DEV24_PREDS)
    parser.add_argument("--out-local", type=Path, default=OUT_LOCAL)
    parser.add_argument("--out-json", type=Path, default=OUT_JSON)
    parser.add_argument("--out-md", type=Path, default=OUT_MD)
    parser.add_argument("--max-usd", type=Decimal, default=Decimal("0.25"))
    args = parser.parse_args()

    if grader_fingerprint() != M6_GRADER:
        raise RuntimeError("M6_GRADER fingerprint mismatch!")

    args.out_local.mkdir(parents=True, exist_ok=True)
    llm = _build_resilient_groq_llm(max_tokens=1536, min_spacing_s=0.15)
    budget = LLMBudgetTracker(max_usd=args.max_usd)
    embedder = Embedder(device="cpu", revision=P1_EMBEDDING_REVISION)

    def _embed(text: str) -> list[float]:
        return [float(x) for x in embedder.embed_query(text)]

    _, gold = load_dev_questions(DEV_PACK)
    pdf_pages = FrozenPdfPages.from_run(DEV_PACK / "pages.jsonl", DEV_PACK)

    # 1. FinanceBench Dev60 RAGAS 4-metric
    d60_raw = json.loads(args.dev60_path.read_text(encoding="utf-8"))
    d60_cases = d60_raw["arms"]["B"]["cases"]
    ckpt_path = args.out_local / "ragas_checkpoint.json"
    if not ckpt_path.exists() and (args.out_local / "m27_ragas_checkpoint.json").exists():
        ckpt_path = args.out_local / "m27_ragas_checkpoint.json"
    ckpt: dict[str, Any] = json.loads(ckpt_path.read_text(encoding="utf-8")) if ckpt_path.exists() else {"dev60": {}, "dev24_hybrid": {}, "dev24_baseline": {}}

    for idx, case in enumerate(d60_cases, start=1):
        cid = case["id"]
        if cid in ckpt["dev60"]:
            continue
        label = gold[cid]
        q = label["question"]
        gt = str(label["answer"])
        ans = str(case.get("answer") or "")
        released = case["status"] in {"VERIFIED", "PARTIAL"} and bool(ans.strip())
        contexts = _extract_contexts_for_case(case, pdf_pages, max_contexts=5)

        faith = score_faithfulness(question=q, answer=ans, contexts=contexts, llm=llm, budget=budget) if released else {"score": None, "supported": 0, "total": 0}
        ar = score_answer_relevancy(question=q, answer=ans, llm=llm, embed_fn=_embed, budget=budget) if released else {"score": 0.0, "noncommittal": True, "generated_questions": []}
        cp = score_context_precision(question=q, ground_truth=gt, contexts=contexts, llm=llm, budget=budget)
        cr = score_context_recall(question=q, ground_truth=gt, contexts=contexts, llm=llm, budget=budget)

        ckpt["dev60"][cid] = {
            "id": cid,
            "status": case["status"],
            "released": released,
            "context_count": len(contexts),
            "faithfulness": faith["score"],
            "answer_relevancy": ar["score"],
            "context_precision": cp["score"],
            "context_recall": cr["score"],
        }
        if idx % 10 == 0 or idx == len(d60_cases):
            write_json_atomic(ckpt_path, ckpt)
            s_now = summarize_ragas(list(ckpt["dev60"].values()))
            print(f"[Dev60 RAGAS {idx}/60] F={s_now['faithfulness_on_released']} AR={s_now['answer_relevancy_on_released']} CP={s_now['context_precision_all']} CR={s_now['context_recall_all']} spent=${budget.spent_usd:.4f}", flush=True)

    # 2. Fresh SEC Dev24 Head-to-Head (20 answerable questions: FiSco Hybrid vs LLM Citation-QA Baseline)
    dev24_cases = [c for c in json.loads(DEV24_SEC.read_text(encoding="utf-8"))["cases"] if c["answerable"]]
    dev24_preds = json.loads(args.dev24_path.read_text(encoding="utf-8"))["predictions"]

    for arm_key, ckpt_key in (("fisco_evidence_gated_llm", "dev24_hybrid"), ("llm_citation_qa_baseline", "dev24_baseline")):
        for idx, c in enumerate(dev24_cases, start=1):
            cid = c["id"]
            if cid in ckpt[ckpt_key]:
                continue
            pred = dev24_preds[arm_key][cid]
            q = c["question"]
            ans = str(pred.get("answer") or "")
            released = pred["status"] in {"VERIFIED", "PARTIAL"} and bool(ans.strip())
            contexts = _extract_contexts_for_case(pred, pdf_pages, max_contexts=5)
            faith = score_faithfulness(question=q, answer=ans, contexts=contexts, llm=llm, budget=budget) if released else {"score": None, "supported": 0, "total": 0}
            ar = score_answer_relevancy(question=q, answer=ans, llm=llm, embed_fn=_embed, budget=budget) if released else {"score": 0.0, "noncommittal": True, "generated_questions": []}
            ckpt[ckpt_key][cid] = {
                "id": cid,
                "status": pred["status"],
                "released": released,
                "faithfulness": faith["score"],
                "answer_relevancy": ar["score"],
                "context_precision": None,
                "context_recall": None,
            }
        write_json_atomic(ckpt_path, ckpt)
        print(f"[Dev24 RAGAS {arm_key}] {summarize_ragas(list(ckpt[ckpt_key].values()))} spent=${budget.spent_usd:.4f}", flush=True)

    d60_rows = [ckpt["dev60"][c["id"]] for c in d60_cases]
    d24_h_rows = [ckpt["dev24_hybrid"][c["id"]] for c in dev24_cases]
    d24_b_rows = [ckpt["dev24_baseline"][c["id"]] for c in dev24_cases]

    report = {
        "schema": "fisco-m27-ragas-eval-v1",
        "grader_sha256": grader_fingerprint(),
        "m6_grader_untouched": grader_fingerprint() == M6_GRADER,
        "source_sha256": source_fingerprint(),
        "judge_model_id": getattr(llm, "model_id", "groq"),
        "embedding_revision": P1_EMBEDDING_REVISION,
        "budget_summary": {
            "max_usd_cap": str(args.max_usd),
            "total_calls": budget.total_calls,
            "input_tokens": budget.total_input_tokens,
            "output_tokens": budget.total_output_tokens,
            "est_usd": str(round(budget.spent_usd, 5)),
            **get_cache_stats(llm),
        },
        "financebench_dev60_ragas": {
            "summary": summarize_ragas(d60_rows),
            "cases": d60_rows,
        },
        "sec_dev24_ragas": {
            "fisco_evidence_gated_llm": summarize_ragas(d24_h_rows),
            "llm_citation_qa_baseline": summarize_ragas(d24_b_rows),
        },
    }
    write_json_atomic(args.out_json, report)
    args.out_md.write_text(_render_md(report), encoding="utf-8")
    print(json.dumps({
        "dev60_ragas": report["financebench_dev60_ragas"]["summary"],
        "dev24_ragas": report["sec_dev24_ragas"],
        "budget": report["budget_summary"],
    }, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
