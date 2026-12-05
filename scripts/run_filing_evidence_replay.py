"""Development-only filing scope and chunking replay. Run cold, warm, then ties in separate processes."""

import argparse
from collections import Counter
from contextlib import nullcontext
from functools import lru_cache
import hashlib
import json
from pathlib import Path
import re
import shutil
import sqlite3
import subprocess
import sys
import time
import types
from unittest.mock import patch

import numpy as np

from configs.financebench import P1_EMBEDDING_REVISION, P1_INDEX_ID, P1_PAGE_CACHE, P1_RUN
from scripts.run_financebench_oracle_probe import _OracleGoldRetriever
from src.agent.complexity_router import ComplexityRouter, CorpusMap
from src.agent.specialist_graph import SpecialistResearchGraph
from src.evaluation.filing_dev import DEV_QUESTIONS_DIGEST, development_inputs, development_vectors, judge_dev_answer, source_fingerprint
from src.evaluation.visible_vn import visible_vn_answer_matches
from src.ingestion import vn_narrative_index
from src.ingestion.vn_pdf_store import VnPilotCache
from src.local_research import public_result
from src.research.filing_scope import FilingScope, ScopedFilingRetriever
from src.retrieval.embedder import Embedder
from src.retrieval.financial_statement_ranker import FinancialStatementRanker
from src.retrieval.frozen_dense import FrozenDenseRetriever
from src.retrieval.pdf_page_cache import FrozenPdfPages
from src.retrieval.retrieval_timing import RetrievalTimingRecorder
from src.runtime.vietnam_provider import VietnamVasProvider


BASE = "52075f6"
DEV24 = Path("tests/fixtures/vn_filing_evidence_dev24.json")
DEV24_HASH = "67c861577db7cce644a62aa108aaca9a0b362b28ea108c2a8366c4ebd286700c"
DEFAULT_OUT = Path(".local/filing-evidence-replay")


@lru_cache
def historical(name):
    """Load the pinned source into a private module; imports are swapped only inside an offline arm."""
    source = subprocess.check_output(["git", "show", f"{BASE}:{name.replace('.', '/')}.py"])
    private = "fisco_baseline_" + name.replace(".", "_")
    module = types.ModuleType(private)
    module.__file__ = f"{BASE}/{name}"
    sys.modules[private] = module
    exec(compile(source, module.__file__, "exec"), module.__dict__)
    return module


def measured(fn):
    start = time.perf_counter()
    result = fn()
    return result, round((time.perf_counter()-start)*1000, 2)


class QueryVectors:
    """A run-local cold/warm SQLite cache for the same frozen query encoder in every arm."""
    def __init__(self, path):
        self.db = sqlite3.connect(path, check_same_thread=False)
        self.db.execute("create table if not exists vectors(q text primary key, v blob not null)")
        self.model = Embedder(device="cpu", revision=P1_EMBEDDING_REVISION)

    def embed_query(self, query):
        key = P1_EMBEDDING_REVISION + "\0" + query
        match = self.db.execute("select v from vectors where q=?", (key,)).fetchone()
        if match:
            return np.frombuffer(match[0], dtype=np.float32)
        vec = np.asarray(self.model.embed_query(query), dtype=np.float32)
        with self.db:
            self.db.execute("insert or ignore into vectors values(?, ?)", (key, vec.tobytes()))
        return vec


def summarize(cases):
    verdicts = Counter(r["judgment"] for r in cases)
    released = [r for r in cases if r["status"] == "VERIFIED"]
    incorrect = sum(r["judgment"] in {"content_mismatch", "unsupported_source", "wrong_release"} for r in released)
    reviewed = sum(r["judgment"] in {"grounded_correct", "content_mismatch", "unsupported_source", "wrong_release"} for r in released)
    latencies = [r["ms"] for r in cases]
    return dict(total=len(cases), verified=len(released), judgments=dict(verdicts), wrong_verified=incorrect,
                reviewed_verified=reviewed, upper95_if_zero=round(1-0.05**(1/reviewed), 4) if reviewed and not incorrect else None,
                p50_ms=round(float(np.percentile(latencies,50)),2), p95_ms=round(float(np.percentile(latencies,95)),2))


def public_sec(graph, row, label, router, original_chunks):
    recorder = getattr(graph.retriever, "timing_recorder", None)
    if recorder:
        recorder.drain()
    res, ms = measured(lambda: graph.run(row["question"], request_id="dev-"+row["case_id"]))
    data = public_result(res)
    claims = (data.get("verification") or {}).get("claims", [])
    proof = {eid for c in claims for eid in c["source_ids"]}
    sources = data["sources"]
    scale = router.extractor.extract(row["question"]).requested_scale
    ranked = []
    for call in recorder.drain() if recorder else ():
        for hit in call["candidates"][:5]:
            location = [hit["document_id"], hit["page_number"]]
            if location not in ranked:
                ranked.append(location)
    gold_pages = {(e["doc_name"],e["evidence_page_num"]) for e in label["evidence"]}
    linked = [s for s in sources if s["id"] in proof]
    return dict(id=row["case_id"], issuer=label["company"], question=row["question"], status=res.status, ms=ms,
                judgment=judge_dev_answer(label, data, requested_scale=scale, source_chunks=original_chunks),
                answer=data["answer"], sources=sources,
                ranked_pages=ranked, gold_document_hit=any(d==label["doc_name"] for d,p in ranked),
                gold_pages_in_first_five=sum(p in set(map(tuple,ranked[:5])) for p in gold_pages),
                gold_pages_total=len(gold_pages),
                linked_fiscal_cells=[(s["document"],s["page"],s["row_label"],s["table_column"],s["period"],s["value"])
                                    for s in linked if s.get("table_column") is not None],
                claims=claims, calculations=data.get("calculations", []))


def oracle_lines(chunks, label):
    """Restrict original chunks to verbatim lines occurring in an annotated passage. Preserve adjacent column headers."""
    clean = lambda s: re.sub(r"\s+", " ", s.casefold()).strip()
    by_page = {p: " ".join(clean(e["evidence_text"]) for e in label["evidence"] if e["evidence_page_num"] == p)
               for p in {e["evidence_page_num"] for e in label["evidence"]}}
    output = []
    for c in chunks:
        if c["document_id"] != label["doc_name"] or c["page_number"] not in by_page:
            continue
        passage = by_page[c["page_number"]]
        lines = c["text"].splitlines()
        found = [i for i,s in enumerate(lines) if len(clean(s)) >= 5 and clean(s) in passage]
        if found:
            # Blank other lines to keep native zero-based source line indices valid.
            output.append(dict(c, text="\n".join(s if i in found else "" for i,s in enumerate(lines))))
    return output


class LegacySupplementalRanking(ScopedFilingRetriever):
    """Replay global supplemental ranking, with the same final issuer gate as the new ranking."""
    def retrieve(self, query, *, top_k, document_ids=None, **kwargs):
        if document_ids is not None:
            return super().retrieve(query, top_k=top_k, document_ids=document_ids, **kwargs)
        return [c for c in self.retriever.retrieve(query, top_k=top_k) if self.scope.contains(c)]


def run_sec(mode, directory, *, serving_only=False):
    rows, gold = development_inputs()
    started = time.perf_counter()
    chunks, vectors = development_vectors({v["company"] for v in gold.values()})
    if mode == "ties":
        chunks, vectors = chunks[::-1], vectors[::-1]
    pages = FrozenPdfPages.from_run(P1_PAGE_CACHE, P1_RUN, documents=frozenset(c["document_id"] for c in chunks))
    router = ComplexityRouter(CorpusMap.from_chunks(chunks, index_generation_id=P1_INDEX_ID))
    original_chunks = {c["chunk_id"]:c for c in chunks}
    encoder = QueryVectors(directory / "query-vectors.sqlite")
    ret = FrozenDenseRetriever(chunks, vectors, encoder, pdf_pages=pages,
                               statement_ranker=FinancialStatementRanker(pages, router.extractor))
    ret.timing_recorder = RetrievalTimingRecorder()
    init_ms = round((time.perf_counter()-started)*1000, 2)
    arms = {}
    for arm in (("B",) if serving_only else ("historical", "A", "B", "C", "D")):
        if arm == "historical":
            module = "src.runtime.sec_frozen_variance"
            ctx = patch.dict(sys.modules, {module: historical(module), "src.agent.specialists": historical("src.agent.specialists")})
            with ctx:
                archived_graph = historical("src.agent.specialist_graph")
            sys.modules[archived_graph.__name__] = archived_graph
            cls = archived_graph.SpecialistResearchGraph
            kwargs = {}
        else:
            cls = SpecialistResearchGraph
            ctx = (patch("src.agent.specialist_graph.ScopedFilingRetriever", LegacySupplementalRanking)
                   if arm in ("A","C") else nullcontext())
            kwargs = dict(use_filing_sections=arm in ("C","D"))
        with ctx:
            graph, build_ms = measured(lambda: cls(router=router, retriever=ret, generator=None, **kwargs))
            results = [public_sec(graph, r, gold[r["case_id"]], router, original_chunks) for r in rows]
        arms[arm] = dict(summary=summarize(results), index_setup_ms=build_ms, cases=results)
    oracles = []
    if mode == "cold" and not serving_only:
        for row, result in zip(rows, arms["D"]["cases"], strict=True):
            if result["judgment"] == "grounded_correct":
                continue
            label = gold[row["case_id"]]
            scoped = ScopedFilingRetriever(ret, FilingScope("", (label["doc_name"],)))
            exact = oracle_lines(chunks, label)
            line_search = _OracleGoldRetriever(exact, [label["doc_name"]])
            doc_ans, line_ans = [public_sec(SpecialistResearchGraph(router=router, retriever=r),row,label,router,original_chunks)
                                 for r in (scoped, line_search)]
            oracles.append(dict(id=result["id"], document=doc_ans["judgment"], exact_span=line_ans["judgment"],
                                exact_chunks=len(exact), document_status=doc_ans["status"], span_status=line_ans["status"]))
    encoder.db.close()
    return dict(data_sha256=DEV_QUESTIONS_DIGEST, model=P1_EMBEDDING_REVISION, index_setup_ms=init_ms, arms=arms, oracles=oracles)


def fold(text):
    return " ".join(str(text or "").casefold().split())


def fiscal_column_matches(header, case):
    title = fold(header)
    year = case["year"]
    printed_years = re.findall(r"\b(?:19|20)\d{2}\b", title)
    if printed_years:
        return set(printed_years) == {str(year)}
    # The frozen source identifier was assigned from the official disclosure.
    filing_year = re.search(r"(?:^|_)FY((?:19|20)\d{2})(?:_|$)", case["source_id"])
    offsets = {"năm nay": 0, "năm trước": 1, "current year": 0, "prior year": 1}
    return bool(filing_year and title in offsets and int(filing_year[1]) - offsets[title] == year)


def grade_vn(case, result):
    status = result.get("status")
    if case["kind"] == "trap":
        if status == "ABSTAIN":
            return "correct_refusal" if visible_vn_answer_matches(case, result) else "wrong_release"
        return "wrong_release" if status in {"PARTIAL","VERIFIED"} else "withheld"
    if status not in {"PARTIAL","VERIFIED"}:
        return "withheld"
    if not visible_vn_answer_matches(case, result):
        return "content_mismatch"
    eligible = [s for s in result.get("sources", []) if s.get("ticker")==case["issuer"] and s.get("page")==case["page"]
                and str(s.get("content_sha256", "")).removeprefix("sha256:")==case["sha256"]]
    if case["kind"] == "explanation":
        return "grounded_correct" if any(fold(case["quote"]) in fold(s.get("quoted_span")) for s in eligible) else "unsupported_source"
    for c in result.get("cells", []):
        if (c.get("value")==case["value"] and c.get("unit")==case["unit"] and c.get("fiscal_period")==f"FY{case['year']}"
                and any(s.get("scope")==case["scope"] and fold(case["row"]) in fold(s.get("row_label") or s.get("quoted_span"))
                        and s.get("bbox") and fiscal_column_matches(s.get("locator", {}).get("column_header"), case)
                        and s.get("locator", {}).get("cell_text") for s in eligible)):
            return "grounded_correct"
    return "content_mismatch"


def run_vn(mode, directory, *, serving_only=False):
    if hashlib.sha256(DEV24.read_bytes()).hexdigest() != DEV24_HASH:
        raise ValueError("Unexpected VN development suite")
    cases = json.loads(DEV24.read_bytes())["cases"]
    cache = VnPilotCache()
    original_root = cache.root
    cache.root = directory / "vn-index"
    if mode == "cold" and cache.root.exists():
        raise ValueError("Cold VN replay needs a fresh index directory")
    cache.root.mkdir(parents=True, exist_ok=True)
    versions = {}
    for case in cases:
        sid = case["source_id"]
        if sid in versions:
            continue
        ver = cache.get_version_by_source_id(sid)
        pdf = cache.cached_pdf_path(ver) if ver else None
        if not pdf or hashlib.sha256(pdf.read_bytes()).hexdigest() != case["sha256"]:
            raise ValueError(f"Missing or changed development PDF: {sid}")
        versions[sid] = (pdf, ver.content_sha256)
        previous = original_root / "ocr_pages" / ver.content_sha256[:24]
        if mode == "cold" and previous.is_dir():
            shutil.copytree(previous, cache.root / "ocr_pages" / previous.name)
    old_provider = historical("src.runtime.vietnam_provider").VietnamVasProvider
    name = "src.ingestion.vn_narrative_index"
    arms = {}
    class LegacyVersionSelection(VietnamVasProvider):
        _eligible_cached_versions = old_provider._eligible_cached_versions

    for key in (("D",) if serving_only else ("historical", "A", "B", "C", "D")):
        cls = old_provider if key == "historical" else (LegacyVersionSelection if key in ("A","C") else VietnamVasProvider)
        module = vn_narrative_index if key in ("C","D") else historical(name)
        dense = module.ensure_vn_dense_index
        def reverse_candidates(*args, **kwargs):
            vectors, ids = dense(*args, **kwargs)
            return vectors[::-1], ids[::-1]
        order = patch.object(module, "ensure_vn_dense_index", reverse_candidates) if mode=="ties" else nullcontext()
        with patch.dict(sys.modules, {name: module}), order:
            provider = cls(cache=cache, auto_fetch_hose=False, auto_fetch_top50=False, use_narrative_reranker=False)
            def prepare_indexes():
                embedder = module.get_default_vn_embedder(local_files_only=True)
                if embedder is None:
                    raise RuntimeError("VN replay requires the cached multilingual embedding model")
                for pdf, sha in versions.values():
                    _, chunks = module.ensure_vn_fts_index(pdf, cache=cache, content_sha256=sha)
                    if chunks:
                        module.ensure_vn_dense_index(chunks, cache=cache, content_sha256=sha, embedder=embedder)
            _, setup_ms = measured(prepare_indexes)
            results = []
            for case in cases:
                out, ms = measured(lambda: provider.answer_question(case["question"], selected_source_id=case["source_id"],
                                                                   knowledge_as_of=case["cutoff"], language="vi"))
                results.append(dict(id=case["id"], issuer=case["issuer"], question=case["question"], kind=case["kind"],
                                    judgment=grade_vn(case,out), status=out["status"], ms=ms, answer=out["answer"],
                                    cells=out.get("cells",[]), sources=out.get("sources",[])))
        arms[key] = dict(summary=summarize(results), index_setup_ms=setup_ms, cases=results)
        print(f"{mode} VN {key} {arms[key]['summary']['judgments']}", flush=True)
    oracles = []
    if mode == "cold" and not serving_only:
        from src.retrieval.vn_causal_passage import find_causal_passage
        for case, row in zip(cases, arms["D"]["cases"], strict=True):
            if row["judgment"] in {"grounded_correct", "correct_refusal"}:
                continue
            pdf, sha = versions[case["source_id"]]
            params = dict(knowledge_as_of=case["cutoff"], selected_source_id=case["source_id"], language="vi")
            if case["kind"] == "explanation":
                _, chunks = vn_narrative_index.ensure_vn_fts_index(pdf,cache=cache,content_sha256=sha)
                ids = [c.chunk_id for c in chunks if c.page_1based == case["page"] and fold(case["quote"]) in fold(c.text_orig)]
                with patch("src.retrieval.vn_causal_passage.find_causal_passage",
                           side_effect=lambda *a, **kw: find_causal_passage(*a, **kw, candidate_chunk_ids=ids)):
                    out = provider.answer_question(case["question"], **params)
                count = len(ids)
            elif case["kind"] == "table":
                fetch = provider.retrieve_financial_facts
                def on_row(*args, **kwargs):
                    return [f for f in fetch(*args, **kwargs) if f.locator.page==case["page"]
                            and fold(case["row"]) in fold(f.locator.row_label)]
                with patch.object(provider, "retrieve_financial_facts", side_effect=on_row):
                    out = provider.answer_question(case["question"], **params)
                count = len(out.get("cells", []))
            else:
                continue
            oracles.append(dict(id=case["id"], document=row["judgment"], exact_span=grade_vn(case,out), available=count))
    return dict(data_sha256=DEV24_HASH, arms=arms, oracles=oracles)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--mode", choices=("cold","warm","ties"), required=True)
    parser.add_argument("--market", choices=("sec","vn"), required=True)
    parser.add_argument("--out", type=Path, default=DEFAULT_OUT)
    parser.add_argument("--serving-only", action="store_true", help="Replay just the default policy on the same frozen questions.")
    args = parser.parse_args()
    args.out.mkdir(exist_ok=True, parents=True)
    if args.market=="sec" and args.mode=="cold" and (args.out/"query-vectors.sqlite").exists():
        parser.error("Cold replay needs a fresh --out directory")
    run_market = run_sec if args.market == "sec" else run_vn
    result = run_market(args.mode, args.out, serving_only=args.serving_only)
    result.update(mode=args.mode, market=args.market, source_sha256=source_fingerprint(), baseline=BASE)
    suffix = "serving-" if args.serving_only else ""
    path = args.out / f"{args.market}-{suffix}{args.mode}.json"
    path.write_text(json.dumps(result, ensure_ascii=False, indent=2, default=str), encoding="utf8")
    print(path, {k:v["summary"] for k,v in result["arms"].items()}, flush=True)


if __name__ == "__main__":
    main()
