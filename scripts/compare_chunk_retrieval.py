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


def structured_index(folder, runtime, documents):
    """Build an isolated development generation. Both channels use exactly the same table groups."""
    import numpy as np

    embedder = runtime.retriever.embedder
    pages = runtime.pages
    generation = {
        "model": embedder.model_name, "revision": embedder.model_revision,
        "code": embedder.code_revision, "index": runtime.corpus.index_id,
        "chunker": hashlib.sha256(Path("src/ingestion/pdf_ingestion.py").read_bytes()).hexdigest(),
        "documents": sorted(documents),
    }
    folder.mkdir(parents=True, exist_ok=True)
    for doc in sorted(documents):
        rows = [{"page_number": pg, "text": pages.get(doc, pg)} for pg in pages.page_numbers(doc)]
        chunks, _ = chunk_pdf_pages(rows, document_metadata={"doc_name": doc, "company": doc}, structured=True)
        if not chunks:
            raise ValueError("No source chunks")
        bodies = [c["text"] for c in chunks]
        signature = hashlib.sha256(json.dumps([generation, chunks], sort_keys=True).encode()).hexdigest()
        location = folder / signature
        location.mkdir(exist_ok=True)
        db_path = location / "chunks.sqlite"
        vec_path = location / "vectors.npy"
        manifest = location / "manifest.json"
        if not manifest.exists():
            with sqlite3.connect(db_path) as db:
                db.execute("DROP TABLE IF EXISTS passages")
                db.execute("CREATE VIRTUAL TABLE passages USING fts5(body)")
                db.executemany("INSERT INTO passages(body) VALUES (?)", [(text,) for text in bodies])
            db.close()
            batches = []
            print("Indexing", doc, len(bodies), flush=True)
            for offset in range(0, len(bodies), 16):
                checkpoint = location / f"{offset}.npy"
                if not checkpoint.exists():
                    batch = np.asarray(embedder.embed_documents(
                        bodies[offset:offset+16], batch_size=4, show_progress_bar=False,
                    ), dtype=np.float32)
                    with checkpoint.with_suffix(".tmp").open("wb") as handle:
                        np.save(handle, batch, allow_pickle=False)
                    checkpoint.with_suffix(".tmp").replace(checkpoint)
                batches.append(np.load(checkpoint, allow_pickle=False))
            vectors = np.concatenate(batches)
            norms = np.linalg.norm(vectors, axis=1, keepdims=True)
            if len(vectors) != len(bodies) or not np.isfinite(norms).all() or (norms == 0).any():
                raise ValueError("Invalid structured embedding generation")
            np.save(vec_path, vectors / norms, allow_pickle=False)
            manifest.write_text(json.dumps({
                **generation, "signature": signature, "count": len(bodies),
                "hashes": {file.name: hashlib.sha256(file.read_bytes()).hexdigest() for file in (db_path, vec_path)},
            }), encoding="utf8")
        receipt = json.loads(manifest.read_bytes())
        if receipt["signature"] != signature or any(
            receipt["hashes"][file.name] != hashlib.sha256(file.read_bytes()).hexdigest() for file in (db_path, vec_path)
        ):
            raise ValueError("Structured index digest mismatch")
        yield doc, chunks, db_path, np.load(vec_path, allow_pickle=False)


def operand_experiment(questions, budget, folder):
    """Pair the current scoped reader with structured dense + FTS and a bounded operand search."""
    import time
    from functools import lru_cache

    import numpy as np

    from scripts.run_m39_offline_abc_replay import FINRANK_BUNDLE
    from src.research.filing_scope import FilingScope, ScopedFilingRetriever
    from src.retrieval.operand_coverage import merge_followup, requirements, select_evidence
    from src.runtime.evidence_gated_llm_reader import (
        _build_page_entry, _expand_financial_query, _retrieve_candidate_pages, _retrieve_followup_pages,
    )
    from src.runtime.filing_bundle import load_filing_runtime

    runtime = load_filing_runtime(FINRANK_BUNDLE)
    backend = runtime.retriever
    backend.embedder.embed_query = lru_cache(maxsize=512)(backend.embedder.embed_query)
    arms = {mode: {} for mode in ("hybrid", "dual_index", "operand_rerank", "targeted", "adaptive")}
    trace = {}
    for doc, chunks, path, matrix in structured_index(folder, runtime, {q["document"] for q in questions}):
        db = sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True)
        try:
            for row in questions:
                if row["document"] != doc:
                    continue
                key, query = row["id"], row["question"]
                scope = FilingScope(entity=row["issuer"], documents=(doc,), pinned_document=doc)
                retriever = ScopedFilingRetriever(backend, scope)
                need = requirements(query)
                start = time.perf_counter()
                base = _retrieve_candidate_pages(retriever, scope, query, max_pages=budget)
                split = time.perf_counter()
                expanded = _expand_financial_query(query)
                vec = np.asarray(backend.embedder.embed_query(expanded), dtype=np.float32)
                dense = np.argsort(-(matrix @ vec), kind="stable")[:64]
                sparse = [i-1 for (i,) in db.execute(
                    "SELECT rowid FROM passages WHERE passages MATCH ? ORDER BY rank,rowid LIMIT 64",
                    (_fts_query(expanded),),
                )]
                entries = {p["page_0based"]: p for p in base}
                scores = Counter({pg: 1 / (15 + i) for i, pg in enumerate(entries, 1)})
                for channel in (dense, sparse):
                    seen = set()
                    for pos in channel:
                        chunk = chunks[pos]
                        page = chunk["page_number"]
                        if page in seen:
                            continue
                        seen.add(page)
                        if page not in entries:
                            entry = _build_page_entry(retriever, scope, doc, page)
                            if not entry:
                                continue
                            entries[page] = entry
                        scores[page] += 0.5 / (15 + len(seen))
                        if len(seen) >= budget:
                            break
                pool = [entries[pg] for pg, _ in scores.most_common()]
                selected, missing = select_evidence(need, pool, budget)
                ranked_at = time.perf_counter()
                follow = []
                if missing:
                    follow = _retrieve_followup_pages(
                        retriever, scope, target_docs=(doc,), follow_up_queries=[m.query for m in missing[:2]],
                        requested_pages=[], already_seen={(doc, pg) for pg in entries}, max_new_pages=min(4, len(missing)*2),
                    )
                final, remaining = merge_followup(need, selected, follow, budget)
                # A second index must supply new evidence before displacing the original reader ranking.
                adaptive, _ = merge_followup(need, base, final, budget)
                finished = time.perf_counter()
                missing_by_arm = {}
                for name, pages in (("hybrid", base), ("dual_index", pool[:budget]),
                                    ("operand_rerank", selected), ("targeted", final), ("adaptive", adaptive)):
                    if any(p["document_id"] != doc for p in pages):
                        raise ValueError("Document outside pinned scope")
                    arms[name][key] = [p["page_0based"] for p in pages]
                    missing_by_arm[name] = [m.key for m in select_evidence(need, pages, budget)[1]]
                trace[key] = {
                    "issuer": row["issuer"], "generation": path.parent.name,
                    "required": [r.key for r in need], "missing": missing_by_arm,
                    "queries": [m.query for m in missing[:2]], "extra_pages": len(follow),
                    "remaining": [m.key for m in remaining],
                    "baseline_ms": (split-start)*1000, "additional_ms": (ranked_at-split)*1000,
                    "followup_ms": (finished-ranked_at)*1000,
                }
        finally:
            db.close()
    return arms, trace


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
    parser.add_argument("--build-structured", action="store_true")
    parser.add_argument("--structured-index", type=Path)
    parser.add_argument("--budget", type=int, choices=(10, 16), default=10)
    args = parser.parse_args()
    if args.structured_index and args.build_structured:
        parser.error("Choose either --structured-index or --build-structured")
    if args.out.exists() and not args.build_structured:
        raise FileExistsError("Choose a fresh output file to preserve the prior predictions.")
    questions = [q for line in args.questions.read_bytes().splitlines()
                 if (q := json.loads(line))["suite"] == "finrank_130"]
    if len(questions) != 130 or len({row["id"] for row in questions}) != 130:
        raise ValueError("Expected the complete FinRank development roster")
    with offline_socket_guard():
        if args.build_structured:
            from scripts.run_m39_offline_abc_replay import FINRANK_BUNDLE
            from src.runtime.filing_bundle import load_filing_runtime

            runtime = load_filing_runtime(FINRANK_BUNDLE)
            for doc, chunks, _, _ in structured_index(args.out, runtime, {q["document"] for q in questions}):
                print(doc, len(chunks), flush=True)
            return
        if args.structured_index:
            predictions, trace = operand_experiment(questions, args.budget, args.structured_index)
            with args.out.with_suffix(".trace.json").open("x", encoding="utf8") as stream:
                json.dump(trace, stream, sort_keys=True)
        else:
            predictions = hybrid_predictions(questions, args.budget) if args.hybrid else {
                mode: predict(questions, mode == "structured") for mode in ("current", "structured")
            }
    frozen = json.dumps(predictions, sort_keys=True).encode()
    with args.out.open("xb") as stream:
        stream.write(frozen)
    print("Prediction SHA-256", hashlib.sha256(frozen).hexdigest())
    gold = json.loads(Path("docs/scorecards/m39_baseline_retrieval.json").read_bytes())["rows"]
    if args.hybrid or args.structured_index:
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
