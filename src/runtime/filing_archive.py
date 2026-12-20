"""Read an optional label-free historical archive through an isolated PostgreSQL graph."""
from copy import copy
from dataclasses import dataclass
from pathlib import Path

from configs.financebench import P1_INDEX_ID
from configs.sec_snapshots import COMPANY_TICKERS, SEC_CUTOFF, SEC_ISSUERS
from src.agent.complexity_router import ComplexityRouter
from src.agent.specialist_graph import SpecialistResearchGraph
from src.research.corpus_map import CorpusMap
from src.retrieval.frozen_artifacts import load_frozen_corpus
from src.retrieval.pdf_page_cache import FrozenPdfPages
from src.runtime.company_facts_replay import CompanyFactsReplay


@dataclass
class FilingArchive:
    graph: SpecialistResearchGraph
    pages: FrozenPdfPages
    documents: dict[str, Path]
    document_hashes: dict[str, str]
    filings: list[dict]
    cutoff: str = SEC_CUTOFF


def load_archive(root: Path, retriever) -> FilingArchive:
    rows = load_frozen_corpus(root / "index")
    catalog = CorpusMap.from_chunks(rows, index_generation_id=P1_INDEX_ID)
    by_id = {f.filing_id: f for f in retriever.store.list_filings(market="US_SEC")
             if f.provider == "filing_archive"}
    if set(by_id) != {doc.document_id for doc in catalog.documents}:
        raise ValueError("Incomplete PostgreSQL filing archive")
    with retriever.store._conn() as db:
        count = db.execute(
            "SELECT count(*) AS n FROM chunk_metadata WHERE filing_id = ANY(%s) "
            "AND embedding IS NOT NULL AND chunk_text IS NOT NULL", (list(by_id),),
        ).fetchone()["n"]
    if count != len(rows):
        raise ValueError("Incomplete PostgreSQL archive index")
    pages = FrozenPdfPages.from_run(root / "pages.jsonl", root)
    hashes = {name: "sha256:" + f.content_sha256 for name, f in by_id.items()}
    if hashes != pages.pdf_sha256:
        raise ValueError("Archive PDF metadata mismatch")
    scoped = copy(retriever)
    scoped.allowed_documents = frozenset(by_id)
    scoped.filing_inventory = None
    scoped.trusted_statement_documents = frozenset()
    scoped.pdf_pages = pages
    scoped._cell_index = None
    graph = SpecialistResearchGraph(
        router=ComplexityRouter(catalog), retriever=scoped,
        sec_client=CompanyFactsReplay(root / "sec", SEC_ISSUERS, latest_filed=SEC_CUTOFF),
        ticker_by_company=COMPANY_TICKERS,
    )
    return FilingArchive(
        graph=graph, pages=pages, document_hashes=hashes,
        documents={name: root / "pdfs" / (name + ".pdf") for name in by_id},
        filings=[{"id": name, "company": f.issuer_name, "form": f.form_type,
                  "period": f.fiscal_period, "url": f.source_url} for name, f in by_id.items()],
    )
