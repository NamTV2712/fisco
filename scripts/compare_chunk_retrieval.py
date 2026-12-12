"""Offline development-only 2x2 lexical retrieval diagnostic on pinned filings."""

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


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("questions", type=Path)
    parser.add_argument("out", type=Path)
    args = parser.parse_args()
    questions = [q for line in args.questions.read_bytes().splitlines()
                 if (q := json.loads(line))["suite"] == "finrank_130"]
    if len(questions) != 130 or len({row["id"] for row in questions}) != 130:
        raise ValueError("Expected the complete FinRank development roster")
    with offline_socket_guard():
        predictions = {mode: predict(questions, mode == "structured") for mode in ("current", "structured")}
    frozen = json.dumps(predictions, sort_keys=True).encode()
    with args.out.open("xb") as stream:
        stream.write(frozen)
    print("Prediction SHA-256", hashlib.sha256(frozen).hexdigest())
    gold = json.loads(Path("docs/scorecards/m39_baseline_retrieval.json").read_bytes())["rows"]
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
