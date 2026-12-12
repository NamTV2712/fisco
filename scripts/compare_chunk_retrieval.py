"""Offline lexical and hybrid retrieval diagnostics on pinned development filings."""

import argparse
import hashlib
import json
import sqlite3
from collections import Counter
from pathlib import Path

from configs.offline_guard import offline_socket_guard
from scripts.run_m39_offline_abc_replay import _finrank_pages
from src.ingestion.pdf_ingestion import chunk_pdf_pages
from src.retrieval.sparse_fts5 import _fts_query
from src.runtime.evidence_gated_llm_reader import _bm25_tokenize, _decompose_financial_facets


def select_pages(candidates, question, *, coverage, limit=10):
    """Greedily cover distinct question facets, using channel rank to break ties."""
    facets = [set(_bm25_tokenize(q)) for q in _decompose_financial_facets(question)] if coverage else []
    selected = []
    remaining = list(candidates)
    while remaining and len(selected) < limit:
        def matched(row):
            words = set(_bm25_tokenize(row[1]))
            return [facet for facet in facets if facet and len(facet & words) * 2 >= len(facet)]

        best = max(remaining, key=lambda row: len(matched(row))) if facets else remaining[0]
        selected.append(best[0])
        covered = matched(best)
        facets = [f for f in facets if f not in covered]
        remaining = [row for row in remaining if row[0] != best[0]]
    return selected


def predict(questions, structured):
    pages, _ = _finrank_pages()
    results = {}
    for doc in sorted({q["document"] for q in questions}):
        page_rows = [{"page_number": n, "text": pages.get(doc, n)} for n in pages.page_numbers(doc)]
        chunks, _ = chunk_pdf_pages(page_rows, document_metadata={"doc_name": doc, "company": doc},
                                    structured=structured)
        db = sqlite3.connect(":memory:")
        try:
            db.execute("CREATE VIRTUAL TABLE corpus USING fts5(page UNINDEXED, body)")
            db.executemany("INSERT INTO corpus VALUES (?,?)", [(c["page_number"], c["text"]) for c in chunks])
            for row in questions:
                if row["document"] != doc:
                    continue
                query = row["question"].split("Filing context:", 1)[0]
                candidates = db.execute(
                    "SELECT page,body FROM corpus WHERE corpus MATCH ? ORDER BY rank,rowid LIMIT 64",
                    (_fts_query(query),),
                ).fetchall()
                results[row["id"]] = {
                    mode: select_pages(candidates, query, coverage=mode == "coverage")
                    for mode in ("rank", "coverage")
                }
        finally:
            db.close()
    return results


def hybrid_predictions(questions, budget):
    """Compare physical page rankings on one immutable development bundle, without labels."""
    from functools import lru_cache

    import numpy as np

    from scripts.run_m39_offline_abc_replay import FINRANK_BUNDLE
    from src.research.filing_scope import FilingScope, ScopedFilingRetriever
    from src.runtime.evidence_gated_llm_reader import _expand_financial_query, _retrieve_candidate_pages
    from src.runtime.filing_bundle import load_filing_runtime

    runtime = load_filing_runtime(FINRANK_BUNDLE)
    backend = runtime.retriever
    backend.embedder.embed_query = lru_cache(maxsize=256)(backend.embedder.embed_query)
    structured = predict(questions, True)
    arms = {name: {} for name in ("hybrid", "bm25", "dense", "structured", "coverage", "rerank", "followup")}
    for row in questions:
        doc, key, question = row["document"], row["id"], row["question"]
        scope = FilingScope(entity=row["issuer"], documents=(doc,), pinned_document=doc)
        retriever = ScopedFilingRetriever(backend, scope)
        votes = [(doc, pg) for pg in structured[key]["rank"]]
        for mode in ("hybrid", "structured", "coverage", "rerank"):
            trace = {}
            ranked = _retrieve_candidate_pages(
                retriever, scope, question, max_pages=budget, trace=trace,
                structured_hits=votes if mode != "hybrid" else (),
                prioritize_coverage=mode in {"coverage", "rerank"}, use_minilm_rerank=mode == "rerank",
            )
            if any(page["document_id"] != doc for page in ranked):
                raise ValueError("out-of-scope retrieval")
            arms[mode][key] = ([page["page_0based"] for page in ranked]
                               if mode != "rerank" or trace["reranked"] else None)
            if mode == "rerank":
                from src.runtime.evidence_gated_llm_reader import _retrieve_followup_pages

                # Use only the initial excerpts and question to identify missing facets.
                prefix = ranked[:budget - 2]
                seen_words = set(_bm25_tokenize(" ".join(p["excerpt"] for p in prefix)))
                missing = []
                for facet in _decompose_financial_facets(question):
                    tokens = set(_bm25_tokenize(facet))
                    if len(tokens & seen_words) * 2 < len(tokens):
                        missing.append(facet)
                final = [p["page_0based"] for p in prefix]
                if missing:
                    extra = _retrieve_followup_pages(
                        retriever, scope, target_docs=(doc,), follow_up_queries=missing[:1], requested_pages=[],
                        already_seen={(doc, pg) for pg in final}, max_new_pages=2,
                    )
                    final.extend(p["page_0based"] for p in extra)
                final.extend(p["page_0based"] for p in ranked if p["page_0based"] not in final)
                arms["followup"][key] = final[:budget] if trace["reranked"] else None
            if mode == "hybrid":
                arms["bm25"][key] = [p for d, p in trace["bm25"] if d == doc][:budget]
                vec = np.asarray(backend.embedder.embed_query(_expand_financial_query(question)), dtype=np.float32)
                eligible = np.flatnonzero(backend.document_ids == doc)
                order = np.argsort(-(backend.vectors[eligible] @ vec), kind="stable")
                arms["dense"][key] = list(dict.fromkeys(
                    int(backend.chunks[i]["page_number"]) for i in eligible[order]
                    if scope.contains(backend.chunks[i])
                ))[:budget]
    return arms


def summarize_pages(arms, labels, budget=16):
    from math import log2

    output = {}
    for mode, results in arms.items():
        totals = Counter()
        for row in labels:
            if not row["aligned"]:
                continue
            expected = set(row["gold_pages_exact"])
            pages = results[row["id"]]
            if pages is None:
                totals["unmeasured"] += 1
                continue
            if not expected or len(pages) != len(set(pages)):
                raise ValueError("invalid evidence ranking")
            totals["measured"] += 1
            ranks = [i for i, pg in enumerate(pages[:budget], 1) if pg in expected]
            totals["mrr@16"] += 1 / ranks[0] if ranks else 0
            totals["ndcg@16"] += sum(1 / log2(i+1) for i in ranks) / sum(
                1 / log2(i+1) for i in range(1, min(len(expected), budget)+1))
            for k in (k for k in (5, 10, 16) if k <= budget):
                totals[f"any@{k}"] += int(bool(expected.intersection(pages[:k])))
                totals[f"all@{k}"] += int(expected.issubset(pages[:k]))
        if totals["measured"]:
            for metric in ("mrr@16", "ndcg@16"):
                totals[metric] = round(totals[metric] / totals["measured"], 4)
        output[mode] = {k.replace("@16", f"@{budget}"): v for k, v in totals.items()}
    return output


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("questions", type=Path)
    parser.add_argument("out", type=Path)
    parser.add_argument("--hybrid", action="store_true")
    parser.add_argument("--budget", type=int, choices=(10, 16), default=10)
    args = parser.parse_args()
    if args.out.exists():
        raise FileExistsError("Choose a fresh output file to preserve the prior predictions.")
    questions = [q for line in args.questions.read_bytes().splitlines()
                 if (q := json.loads(line))["suite"] == "finrank_130"]
    if len(questions) != 130 or len({row["id"] for row in questions}) != 130:
        raise ValueError("Expected the complete FinRank development roster")
    with offline_socket_guard():
        predictions = hybrid_predictions(questions, args.budget) if args.hybrid else {
            mode: predict(questions, mode == "structured") for mode in ("current", "structured")
        }
    frozen = json.dumps(predictions, sort_keys=True).encode()
    with args.out.open("xb") as stream:
        stream.write(frozen)
    print("Prediction SHA-256", hashlib.sha256(frozen).hexdigest())
    gold = json.loads(Path("docs/scorecards/m39_baseline_retrieval.json").read_bytes())["rows"]
    if args.hybrid:
        print(json.dumps(summarize_pages(predictions, gold, args.budget), indent=2))
        return
    for mode, results in predictions.items():
        for selection in ("rank", "coverage"):
            counts = Counter()
            for row in gold:
                if not row["aligned"]:
                    continue
                expected = set(row["gold_pages_exact"])
                chosen = set(results[row["id"]][selection])
                counts["aligned"] += 1
                counts["all@10"] += int(expected <= chosen)
                counts["any@10"] += int(bool(expected & chosen))
            print(mode, selection, dict(counts))


if __name__ == "__main__":
    main()
