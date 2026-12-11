"""Paired RAGAS evaluators and the transport fixture for final qualification."""

from __future__ import annotations

import argparse
import asyncio
import json
import math
import os
import subprocess
from collections import Counter
from functools import lru_cache
from pathlib import Path
from typing import Any

from configs.offline_guard import offline_socket_guard
from src.evaluation.qualification_budget import Completion, CompletionRequest, InferenceUnavailable
from src.evaluation.qualification_receipts import QualificationQuestion, sha256_bytes, write_once, write_rows

METRICS = ("faithfulness", "answer_relevancy", "context_precision", "context_recall")
COMPANY = "Synthetic Energy Co"
DOC = "SYNTHETICENERGY_2024_10K"
LOYALTY = "Synthetic Energy Co expanded the rewards program for repeat customers in FY2024."
CAUSE = "Operating income declined due to lower sales volumes."

FIXTURES = {
    "deterministic": (f"Does {COMPANY} have positive working capital based on FY2024 data?", "VERIFIED"),
    "numeric": (f"What is {COMPANY}'s FY2024 interest coverage ratio (calculation with EBITDAX)?", "VERIFIED"),
    "numeric-missing": (f"What is {COMPANY}'s FY2024 interest coverage ratio (calculation with EBITDAX)?", "PARTIAL"),
    "causal": (f"Why did {COMPANY} consolidated operating income decline in FY2024?", "VERIFIED"),
    "causal-missing": (f"Why did {COMPANY} consolidated operating income decline in FY2024?", "PARTIAL"),
    "denied": (f"What was {COMPANY} total revenue in FY2024?", "ABSTAIN"),
    "baseline-withheld": (f"Why did {COMPANY} consolidated operating income decline in FY2024?", "ABSTAIN"),
}


def prepare_fixture_questions(path: Path) -> str:
    rows = [QualificationQuestion(id=key, suite="dry_run", question=q, issuer=COMPANY,
                                  pinned_document="outside-allowlist" if key == "denied" else None)
            for key, (q, _) in FIXTURES.items()]
    rows.extend(
        QualificationQuestion(
            id=f"fixture-dev60-{i:02d}", suite="financebench_dev60", issuer=COMPANY,
            question=f"What did {COMPANY} disclose about rewards for repeat customers in FY2024? (Fixture {i})",
        )
        for i in range(1, 61)
    )
    return write_rows(path, (row.model_dump(mode="json") for row in rows))


def fixture_labels(roster) -> dict[tuple[str, str], dict[str, Any]]:
    return {
        (q.suite, q.id): {"answer": LOYALTY, "expected": FIXTURES[q.id][1] if q.id in FIXTURES else "VERIFIED"}
        for q in roster
    }


def fixture_graph(item):
    """Construct only the inputs for a real graph and public response."""
    from src.agent.complexity_router import ComplexityRouter
    from src.agent.specialist_graph import SpecialistResearchGraph
    from src.research.corpus_map import CorpusMap

    class FilingPages:
        supports_document_scope = True

        def __init__(self, pages):
            self.pages = pages
            self.chunks = [
                {"text": text, "page_number": page, "document_id": DOC, "doc_name": DOC,
                 "doc_type": "10-K", "filing_type": "10-K", "company": COMPANY, "ticker": "SYNE",
                 "filing_date": "2025-02-20", "source_url": f"https://www.sec.gov/Archives/edgar/data/1/{DOC}.pdf",
                 "reporting_periods": ["2024"], "chunk_id": f"{DOC}:{page}"}
                for page, text in pages.items()
            ]
            self.digest = "sha256:" + sha256_bytes("\n".join(pages.values()).encode("utf-8"))
            self.trusted_statement_documents = frozenset({DOC})
            self.statement_document_ids = self.trusted_statement_documents

        def get(self, doc, page):
            return self.pages.get(page) if doc == DOC else None

        get_source_page = get

        def get_document_sha256(self, doc):
            return self.digest if doc == DOC else None

        def get_page_chunks(self, doc, page):
            return [c for c in self.chunks if c["document_id"] == doc and c["page_number"] == page]

        def retrieve(self, query, *, top_k, document_ids=None):
            return self.chunks[:top_k] if document_ids is None or DOC in document_ids else []

        def retrieve_statement_candidates(self, document_ids, kind, *, top_k):
            return self.retrieve(kind, top_k=top_k, document_ids=document_ids)

    pages = {0: f"FORM 10-K\n{COMPANY}\nFiscal year FY2024"}
    if item.id == "deterministic":
        pages[4] = (
            f"{COMPANY}\nConsolidated Balance Sheets\n(In millions)\nAs of December 31,\n2024 2023\n"
            "Current assets:\nCash and cash equivalents $ 85 $ 116\n"
            "Total current assets 1,250 1,554\nTotal assets $ 27,787 $ 26,075"
        )
        pages[5] = (
            "Consolidated Balance Sheets\n(In millions)\nAs of December 31,\n2024 2023\n"
            "CAPITALIZATION AND LIABILITIES\nCurrent liabilities:\n"
            "Total current liabilities $ 2,811 $ 2,410\nTotal capitalization and liabilities $ 27,787 $ 26,075"
        )
    elif item.id.startswith("numeric"):
        pages[2] = "Non-GAAP Reconciliation ($M)\nMetric | 2024\nEBITDAX | 7,739"
        if item.id == "numeric":
            pages[3] = "Financing costs ($M)\nMetric | 2024\nGross interest expense | 401"
        else:
            pages[3] = "Financing costs ($M)\nMetric | 2024\nNet financing costs | 363"
    elif item.id in {"causal", "causal-missing", "baseline-withheld"}:
        pages[2] = "Consolidated results FY2024\nInsurance costs increased due to higher premiums."
        if item.id == "causal":
            pages[2] += "\n" + CAUSE
        elif item.id == "causal-missing":
            pages[2] += "\nOperating income declined in FY2024."
    else:
        pages[2] = LOYALTY
    backend = FilingPages(pages)
    return SpecialistResearchGraph(router=ComplexityRouter(CorpusMap.from_chunks(backend.chunks)), retriever=backend), backend


def fake_transport(request: CompletionRequest) -> Completion:
    """Return predictable replies at the only outbound provider boundary."""
    if request.role == "generator":
        payload = json.loads(request.user)
        if "rewards for repeat customers" in payload["question"]:
            answer = {"answerable": True, "summary_answer": LOYALTY, "claims": [
                {"statement": LOYALTY, "document_id": DOC, "page_1based": 3, "verbatim_quote": LOYALTY},
            ]}
        else:
            answer = {"answerable": False, "unmet_reason": "The proposed answer lacks sufficient evidence."}
    elif request.role == "shadow_judge":
        answer = {"equivalent": True, "financially_complete": True, "rationale": "synthetic qualification"}
    elif request.role == "ragas_financial":
        if "Faithfulness" in request.system:
            answer = {"statements": [{"statement": LOYALTY, "supported": True, "reason": "fixture"}]}
        elif "Answer Relevancy" in request.system:
            answer = {"noncommittal": False, "generated_questions": ["What rewards were reported?"] * 3}
        elif "Context Precision" in request.system:
            payload = json.loads(request.user)
            count = len(payload.get("contexts") or payload.get("retrieved_contexts") or ())
            answer = {"verdicts": [{"rank": i, "relevant": True} for i in range(1, count + 1)]}
        else:
            answer = {"statements": [{"statement": LOYALTY, "attributed": True}]}
    else:
        prompt = request.user
        if '"noncommittal"' in prompt:
            answer = {"question": "What rewards were reported?", "noncommittal": 0}
        elif '"classifications"' in prompt:
            answer = {"classifications": [{"statement": LOYALTY, "reason": "fixture", "attributed": 1}]}
        elif '"statement_faithfulness_answers"' in prompt:
            answer = {"statement_faithfulness_answers": [{"statement": LOYALTY, "reason": "fixture", "verdict": 1}]}
        elif '"statements"' in prompt and '"verdict"' not in prompt:
            answer = {"statements": [LOYALTY]}
        elif '"statements"' in prompt:
            answer = {"statements": [{"statement": LOYALTY, "reason": "fixture", "verdict": 1}]}
        else:
            answer = {"reason": "fixture", "verdict": 1}
    return Completion(json.dumps(answer), 16, 12)


def _snapshot(rows, labels, prediction_sha):
    snapshots = []
    for row in rows:
        if row["suite"] != "financebench_dev60":
            continue
        ordered_contexts = [excerpt["text"] for round_ in row["generation_context"] for excerpt in round_["filing_excerpts"]]
        snapshots.append({
            "id": row["id"], "user_input": row["question"], "response": row["answer"],
            "reference": labels["financebench_dev60", row["id"]]["answer"],
            "retrieved_contexts": ordered_contexts,
            "context_sha256": sha256_bytes(json.dumps(ordered_contexts, ensure_ascii=False).encode("utf-8")),
            "prediction_sha256": prediction_sha, "status": row["status"], "measurement": row["measurement"],
        })
    if len(snapshots) != 60 or len({row["id"] for row in snapshots}) != 60:
        raise ValueError("the two RAGAS evaluators require the same complete Dev60 snapshot")
    return snapshots


def _metric_summary(rows):
    summary = {}
    for metric in METRICS:
        values = [row[metric] for row in rows if row.get(metric) is not None]
        summary[metric] = {"valid": len(values), "invalid_or_unmeasured": len(rows) - len(values),
                           "mean": round(sum(values) / len(values), 4) if values else None}
    return summary


def _embedder():
    from configs.financebench import P1_EMBEDDING_REVISION
    from src.retrieval.embedder import Embedder

    model = Embedder(device="cpu", revision=P1_EMBEDDING_REVISION)
    return lru_cache(maxsize=512)(model.embed_query)


def _financial_rows(snapshot, budget, *, simulated: bool):
    from src.evaluation.ragas_eval import (
        score_answer_relevancy, score_context_precision, score_context_recall, score_faithfulness,
    )

    embed = _embedder()
    output = []
    for row in snapshot:
        common = {"question": row["user_input"], "llm": budget.callable("ragas_financial", row["id"]),
                  "use_full_snapshot": True}
        contexts = row["retrieved_contexts"]
        response = row["response"]
        reference = row["reference"]
        values, invalid = {}, {}
        operations = {
            "faithfulness": lambda: score_faithfulness(**common, answer=response, contexts=contexts),
            "answer_relevancy": lambda: score_answer_relevancy(**common, answer=response, embed_fn=embed),
            "context_precision": lambda: score_context_precision(**common, contexts=contexts, ground_truth=reference),
            "context_recall": lambda: score_context_recall(**common, contexts=contexts, ground_truth=reference),
        }
        for metric, score in operations.items():
            if row["measurement"] == "UNMEASURED" or not contexts:
                invalid[metric] = "missing_generation_context"
                values[metric] = None
                continue
            try:
                verdict = score()
                invalid_count = verdict.get("invalid_verdict_count", 0)
                if invalid_count or verdict.get("score") is None:
                    invalid[metric] = invalid_count or "invalid_verdict"
                    values[metric] = None
                else:
                    values[metric] = verdict["score"]
            except InferenceUnavailable as error:
                values[metric] = None
                invalid[metric] = str(error)
        output.append({**_identity(row), **values, "invalid": invalid, "simulated": simulated,
                       "model": budget.profiles["ragas_financial"].model})
    return output


def _identity(row):
    return {key: row[key] for key in ("id", "prediction_sha256", "context_sha256")}


def evaluate_locked_snapshot(rows, labels, *, output, prediction_sha, budget, mode, ragas_python):
    snapshot = _snapshot(rows, labels, prediction_sha)
    path = output / "ragas-inputs.jsonl"
    input_sha = write_rows(path, snapshot)
    official_path = output / "ragas-official.jsonl"
    financial_path = output / "ragas-financial.jsonl"
    if mode == "offline":
        unavailable = [{**_identity(r), "measurement": "UNMEASURED", "reason": "hosted_inference_disabled"} for r in snapshot]
        write_rows(official_path, unavailable)
        write_rows(financial_path, unavailable)
        return {"input_sha256": input_sha, "count": 60, "official": "UNMEASURED", "financial": "UNMEASURED",
                "context_rows": sum(bool(r["retrieved_contexts"]) for r in snapshot)}
    simulated = mode == "dry-run"
    shadow_rows = []
    for row in rows:
        if row["status"] not in {"VERIFIED", "PARTIAL"} or (row["suite"] != "finrank_130" and not simulated):
            continue
        evaluation_input = labels[row["suite"], row["id"]]
        payload = {"question": row["question"], "answer": row["answer"],
                   "reference": evaluation_input.get("reference") or evaluation_input.get("answer"),
                   "sources": [s for s in row["sources"] if s.get("citation") is not None]}
        try:
            response, _ = budget.complete(
                "shadow_judge", row["id"],
                'Compare the requested financial conclusion, period, scope, units and evidence. Return JSON with '
                '"equivalent" and "financially_complete" booleans and a "rationale".',
                json.dumps(payload, ensure_ascii=False),
            )
            judged = json.loads(response.content)
            if not all(type(judged.get(key)) is bool for key in ("equivalent", "financially_complete")):
                raise ValueError("invalid judge booleans")
            verdict = {"model_judge_equivalent": judged["equivalent"],
                       "financially_complete": judged["financially_complete"], "rationale": judged.get("rationale")}
        except (InferenceUnavailable, ValueError, AttributeError) as error:
            verdict = {"measurement": "UNMEASURED", "reason": type(error).__name__}
        shadow_rows.append({"id": row["id"], "prediction_sha256": prediction_sha, "simulated": simulated, **verdict})
    write_rows(output / "shadow-judgments.jsonl", shadow_rows)
    if not financial_path.is_file():
        write_rows(financial_path, _financial_rows(snapshot, budget, simulated=simulated))
    if not official_path.is_file():
        if ragas_python is None:
            raise FileNotFoundError("--ragas-python must point to the environment containing ragas==0.4.4")
        config = budget.report()
        subprocess.run([
            str(ragas_python.resolve()), "-m", "scripts.qualification_ragas", "--out", str(output),
            "--input-sha", input_sha, "--mode", config["mode"], "--cap-usd", config["cap_usd"],
            "--profiles", json.dumps({name: {
                "model": values.model, "input_usd_per_million": str(values.input_usd_per_million),
                "output_usd_per_million": str(values.output_usd_per_million),
                "max_output_tokens": values.max_output_tokens, "max_input_tokens": values.max_input_tokens,
            } for name, values in budget.profiles.items()}),
        ], check=True)
    official = [json.loads(line) for line in official_path.read_bytes().splitlines()]
    financial = [json.loads(line) for line in financial_path.read_bytes().splitlines()]
    expected = [_identity(row) for row in snapshot]
    for result in (official, financial):
        if [_identity(row) for row in result] != expected:
            raise ValueError("RAGAS artifacts do not bind to the same prediction/context IDs")
    if simulated and any(_metric_summary(r)[metric]["valid"] != 60
                         for r in (official, financial) for metric in METRICS):
        raise ValueError("the official and financial RAGAS transport fixtures must produce all four valid metrics")
    return {"input_sha256": input_sha, "count": 60, "simulated": simulated, "shadow_judged": len(shadow_rows),
            "official": _metric_summary(official), "financial": _metric_summary(financial),
            "context_rows": sum(bool(r["retrieved_contexts"]) for r in snapshot)}


def _official_rows(snapshot, budget, *, simulated):
    from importlib.metadata import version

    from langchain_core.embeddings import Embeddings
    from langchain_core.outputs import Generation, LLMResult
    from ragas import EvaluationDataset, SingleTurnSample, evaluate
    from ragas.embeddings import LangchainEmbeddingsWrapper
    from ragas.llms import BaseRagasLLM
    from ragas.metrics._answer_relevance import ResponseRelevancy
    from ragas.metrics._context_precision import ContextPrecision
    from ragas.metrics._context_recall import ContextRecall
    from ragas.metrics._faithfulness import Faithfulness
    from ragas.run_config import RunConfig

    if version("ragas") != "0.4.4":
        raise ValueError("official qualification requires ragas==0.4.4")
    embed = _embedder()

    class LocalEmbeddings(Embeddings):
        def embed_documents(self, texts):
            return [embed(t) for t in texts]

        def embed_query(self, text):
            return embed(text)

    class BudgetedRagasLLM(BaseRagasLLM):
        def __init__(self, task):
            super().__init__()
            self.task = task

        def generate_text(self, prompt, n=1, temperature=0, stop=None, callbacks=None):
            return LLMResult(generations=[[
                Generation(text=budget.complete(
                    "ragas_official", f"{self.task}/{idx}", "Return the requested JSON object.",
                    prompt.to_string(), json_object=True,
                )[0].content)
                for idx in range(n)
            ]])

        async def agenerate_text(self, prompt, n=1, temperature=None, stop=None, callbacks=None):
            return await asyncio.to_thread(self.generate_text, prompt, n, temperature, stop, callbacks)

        def is_finished(self, response):
            return True

    embeddings = LangchainEmbeddingsWrapper(LocalEmbeddings())
    for row in snapshot:
        data = _identity(row)
        if row["measurement"] == "UNMEASURED" or not row["retrieved_contexts"]:
            yield {**data, **dict.fromkeys(METRICS), "invalid": dict.fromkeys(METRICS, "missing_generation_context"),
                   "model": budget.profiles["ragas_official"].model, "version": "0.4.4", "simulated": simulated}
            continue
        sample = SingleTurnSample(**{k: row[k] for k in ("user_input", "response", "retrieved_contexts", "reference")})
        result = evaluate(
            EvaluationDataset(samples=[sample]), llm=BudgetedRagasLLM(row["id"]), embeddings=embeddings,
            metrics=[Faithfulness(), ResponseRelevancy(), ContextPrecision(), ContextRecall()],
            run_config=RunConfig(max_retries=1, max_workers=1), show_progress=False, raise_exceptions=False,
        )
        values = result.scores[0]
        clean = {key: float(value) if isinstance(value, (int, float)) and math.isfinite(value) else None
                 for key, value in ((name, values.get(name)) for name in METRICS)}
        yield {**data, **clean, "invalid": {name: "invalid_or_unmeasured" for name, v in clean.items() if v is None},
               "model": budget.profiles["ragas_official"].model, "version": "0.4.4", "simulated": simulated}


def main() -> None:
    from decimal import Decimal

    from src.evaluation.qualification_budget import ModelBudget, SharedProviderBudget, groq_transport

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--input-sha", required=True)
    parser.add_argument("--profiles", required=True)
    parser.add_argument("--cap-usd", type=Decimal, required=True)
    parser.add_argument("--mode", choices=("fake", "hosted"), required=True)
    args = parser.parse_args()
    payload = (args.out / "ragas-inputs.jsonl").read_bytes()
    if sha256_bytes(payload) != args.input_sha:
        raise ValueError("official RAGAS input digest differs")
    snapshot = [json.loads(line) for line in payload.splitlines()]
    if Counter(r["id"] for r in snapshot) != {r["id"]: 1 for r in snapshot} or len(snapshot) != 60:
        raise ValueError("official RAGAS input does not cover the locked 60 IDs")
    profiles = {}
    for role, config in json.loads(args.profiles).items():
        for field in ("input_usd_per_million", "output_usd_per_million"):
            config[field] = Decimal(config[field])
        profiles[role] = ModelBudget(**config)
    simulated = args.mode == "fake"
    budget = SharedProviderBudget(args.out / "provider.sqlite", mode=args.mode, cap_usd=args.cap_usd,
                                  profiles=profiles, transport=fake_transport if simulated else groq_transport)
    if simulated:
        with offline_socket_guard():
            write_rows(args.out / "ragas-official.jsonl", _official_rows(snapshot, budget, simulated=True))
    else:
        if os.getenv("HF_HUB_OFFLINE") != "1":
            raise ValueError("official embedding must use the frozen local model")
        write_rows(args.out / "ragas-official.jsonl", _official_rows(snapshot, budget, simulated=False))


if __name__ == "__main__":
    main()
