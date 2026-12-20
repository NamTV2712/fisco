"""Import verified, label-free historical filing text and vectors into PostgreSQL."""
import argparse
import hashlib
import json
from pathlib import Path
import re

from configs.financebench import P1_EMBEDDING_REVISION
from configs.sec_snapshots import COMPANY_TICKERS, SEC_ISSUERS
from src.retrieval.frozen_artifacts import load_frozen_corpus, load_frozen_vectors
from src.storage.metadata_store import LocalMetadataStore, PostgresMetadataStore, resolve_metadata_postgres_dsn


def import_archive(root: Path, store: PostgresMetadataStore) -> None:
    index = root / "index"
    rows = load_frozen_corpus(index)
    vectors = load_frozen_vectors(index, rows)
    hashes = json.loads((root / "pdfs.json").read_text(encoding="utf-8"))
    if set(hashes) != {row["document_id"] for row in rows}:
        raise ValueError("PDF inventory differs from the pinned index")
    for name, digest in hashes.items():
        path = root / "pdfs" / (name + ".pdf")
        if hashlib.sha256(path.read_bytes()).hexdigest() != digest:
            raise ValueError(f"PDF mismatch for {name}")
    if not store.has_pgvector() or vectors.shape[1] != 768:
        raise ValueError("The archive requires pgvector and 768-dimensional embeddings")
    seed = LocalMetadataStore.from_local_paths(
        sec_chunks_paths=(index / "corpus_chunks.jsonl",), sec_manifest_hashes=hashes,
    )
    filings = []
    periods = {}
    for filing in seed.list_filings():
        # Only 10-Ks and explicitly dated quarters carry a fiscal period.
        match = re.search(r"_(\d{4})(Q[1-4])?_", filing.filing_id)
        period = None
        if match and (match[2] or filing.form_type == "10k"):
            period = (match[2] + " " if match[2] else "") + "FY" + match[1]
        periods[filing.filing_id] = period
        ticker = COMPANY_TICKERS.get(filing.issuer_name.casefold())
        cik = SEC_ISSUERS.get(ticker) if ticker else None
        filings.append(filing.model_copy(update={
            "provider": "filing_archive", "ticker": ticker, "cik": str(cik) if cik else None,
            "fiscal_period": period, "assurance_status": None, "accounting_regime": None,
            "local_pdf_path": str(root / "pdfs" / (filing.filing_id + ".pdf")),
        }))
    chunks = {chunk.chunk_id: chunk for chunk in seed.list_chunks()}
    if len(chunks) != len(rows):
        raise ValueError("Archive chunk identity mismatch")
    store.upsert_filings(filings)
    for start in range(0, len(rows), 500):
        batch = rows[start:start+500]
        docs = [chunks[row["chunk_id"]] for row in batch]
        stats = store.upsert_chunks_with_text_and_embeddings(
            [doc.model_copy(update={"fiscal_period": periods[doc.filing_id]}) for doc in docs],
            texts_by_chunk_id={row["chunk_id"]: row["text"] for row in batch},
            embeddings_by_chunk_id={row["chunk_id"]: vectors[start+i] for i, row in enumerate(batch)},
            embedding_model_revision=P1_EMBEDDING_REVISION,
        )
        if stats["pgvector_indexed_rows"] != len(batch):
            raise RuntimeError("Incomplete embedding import")
        print(f"Indexed {start+len(batch)}/{len(rows)}", flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, default=Path(".local/filingscope/archive"))
    import_archive(parser.parse_args().root, PostgresMetadataStore(resolve_metadata_postgres_dsn()))
