"""Optional official `ragas` library compatibility runner sharing root `.env` cleanly.

Why an isolated `.venv-eval`?
  The official `ragas` PyPI package pins older `langchain-core` / `pydantic` versions that
  can conflict with FiSco's core runtime `.venv` (LangGraph 1.x + Pydantic 2.x).
  This adapter shares the exact same root `.env` (`GROQ_API_KEY`, `GENERATOR_MODEL_ID`)
  with ZERO dependency conflict:

    uv venv .venv-eval
    uv pip install --python .venv-eval ragas langchain-groq langchain-huggingface python-dotenv
    .venv-eval/Scripts/python.exe scripts/run_official_ragas_compat.py --dataset dev60 --limit 15

FiSco's primary zero-conflict RAGAS 4-metric evaluator lives in `src/evaluation/ragas_eval.py`
and `scripts/run_m27_ragas_eval.py` (exact RAGAS formulas + persistent SQLite disk cache).
"""

from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
from typing import Any


ROOT_ENV = Path(".env")
DEFAULT_DEV60_HYBRID = Path(".local/milestones/m21-hybrid/dev60-hybrid-warm.json")
DEFAULT_OUT_JSON = Path(".local/milestones/m28-ragas/official_ragas_check.json")


def load_shared_dotenv(env_path: Path = ROOT_ENV) -> dict[str, str]:
    """Parse root `.env` safely without overriding already-set process environment variables."""
    loaded: dict[str, str] = {}
    if not env_path.is_file():
        return loaded
    for raw_line in env_path.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, val = line.split("=", 1)
        key = key.strip()
        val = val.strip().strip('"').strip("'")
        if key and key not in os.environ:
            os.environ[key] = val
            loaded[key] = val
    return loaded


def export_ragas_rows(
    dev60_path: Path = DEFAULT_DEV60_HYBRID,
    *,
    limit: int | None = None,
) -> list[dict[str, Any]]:
    """Build standard RAGAS EvaluationDataset rows (`user_input`, `response`, `retrieved_contexts`, `reference`)."""
    from scripts.financebench_dev_pack import DEV_PACK, load_dev_questions
    from scripts.run_m27_ragas_eval import _extract_contexts_for_case
    from src.retrieval.pdf_page_cache import FrozenPdfPages

    _, gold = load_dev_questions(DEV_PACK)
    pdf_pages = FrozenPdfPages.from_run(DEV_PACK / "pages.jsonl", DEV_PACK)
    raw = json.loads(dev60_path.read_text(encoding="utf-8"))
    cases = raw["arms"]["B"]["cases"]
    if limit is not None:
        cases = cases[:limit]

    rows: list[dict[str, Any]] = []
    for case in cases:
        cid = case["id"]
        label = gold[cid]
        contexts = _extract_contexts_for_case(case, pdf_pages, max_contexts=5)
        rows.append({
            "id": cid,
            "user_input": label["question"],
            "response": str(case.get("answer") or ""),
            "retrieved_contexts": contexts,
            "reference": str(label["answer"]),
        })
    return rows


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dev60-path", type=Path, default=DEFAULT_DEV60_HYBRID)
    parser.add_argument("--input-rows", type=Path, default=None, help="Pre-exported RAGAS JSON rows (lets .venv-eval run without FiSco runtime deps)")
    parser.add_argument("--limit", type=int, default=15, help="Sample size to keep official ragas API spend low")
    parser.add_argument("--out-json", type=Path, default=DEFAULT_OUT_JSON)
    parser.add_argument("--export-only", action="store_true", help="Export RAGAS JSON dataset without calling official ragas")
    args = parser.parse_args()

    load_shared_dotenv(ROOT_ENV)
    if args.input_rows is not None and args.input_rows.is_file():
        rows = json.loads(args.input_rows.read_text(encoding="utf-8"))["rows"][: args.limit]
    else:
        rows = export_ragas_rows(args.dev60_path, limit=args.limit)
    args.out_json.parent.mkdir(parents=True, exist_ok=True)

    if args.export_only:
        args.out_json.write_text(json.dumps({"rows": rows}, indent=2, ensure_ascii=False), encoding="utf-8")
        print(f"Exported {len(rows)} RAGAS-format rows to {args.out_json}")
        return 0

    try:
        from datasets import Dataset  # type: ignore[import-not-found]
        from langchain_groq import ChatGroq  # type: ignore[import-not-found]
        from langchain_huggingface import HuggingFaceEmbeddings  # type: ignore[import-not-found]
        from ragas import evaluate  # type: ignore[import-not-found]
        from ragas.embeddings import LangchainEmbeddingsWrapper  # type: ignore[import-not-found]
        from ragas.llms import LangchainLLMWrapper  # type: ignore[import-not-found]
        try:
            from ragas.metrics import answer_relevancy, context_precision, context_recall, faithfulness  # type: ignore[import-not-found]
        except ImportError:
            from ragas.metrics import AnswerRelevancy, ContextPrecision, ContextRecall, Faithfulness  # type: ignore[import-not-found]
            faithfulness, answer_relevancy, context_precision, context_recall = Faithfulness(), AnswerRelevancy(), ContextPrecision(), ContextRecall()
    except ImportError as exc:
        print(
            "Official `ragas` package is not installed in this Python environment "
            f"(missing: {exc.name}).\n"
            "To run official `ragas` without conflicting with FiSco's `.venv`, install in an isolated venv:\n"
            "  uv venv .venv-eval\n"
            "  uv pip install --python .venv-eval ragas datasets langchain-groq langchain-huggingface\n"
            "  .venv/Scripts/python.exe scripts/run_official_ragas_compat.py --export-only --limit 15 --out-json .local/milestones/m30-ragas/official_rows.json\n"
            "  .venv-eval/Scripts/python.exe scripts/run_official_ragas_compat.py --input-rows .local/milestones/m30-ragas/official_rows.json --limit 15\n"
            "Or run FiSco's built-in zero-conflict RAGAS 4-metric evaluator directly:\n"
            "  .venv/Scripts/python.exe scripts/run_m27_ragas_eval.py"
        )
        return 2

    api_key = os.environ.get("GROQ_API_KEY", "").strip()
    model_id = os.environ.get("GENERATOR_MODEL_ID", "openai/gpt-oss-120b").strip()
    if not api_key:
        raise RuntimeError("GROQ_API_KEY not found in environment or root .env")

    llm = LangchainLLMWrapper(ChatGroq(api_key=api_key, model=model_id, temperature=0, max_tokens=2048))
    emb = LangchainEmbeddingsWrapper(
        HuggingFaceEmbeddings(model_name="sentence-transformers/all-MiniLM-L6-v2")
    )
    ds = Dataset.from_list([
        {
            "user_input": r["user_input"],
            "response": r["response"],
            "retrieved_contexts": r["retrieved_contexts"],
            "reference": r["reference"],
        }
        for r in rows
    ])
    result = evaluate(
        ds,
        metrics=[faithfulness, answer_relevancy, context_precision, context_recall],
        llm=llm,
        embeddings=emb,
    )
    if hasattr(result, "to_pandas"):
        df = result.to_pandas()
        summary = {
            col: round(float(df[col].dropna().mean()), 4)
            for col in df.columns
            if col in {"faithfulness", "answer_relevancy", "context_precision", "context_recall"}
        }
    elif hasattr(result, "items"):
        summary = {k: float(v) for k, v in dict(result).items()}
    else:
        summary = {"result": str(result)}
    args.out_json.write_text(json.dumps({"ragas_library": "official", "model_id": model_id, "count": len(rows), "summary": summary}, indent=2), encoding="utf-8")
    print(json.dumps(summary, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
