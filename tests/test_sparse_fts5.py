from __future__ import annotations

import json
import sqlite3
from pathlib import Path

import pytest

from src.retrieval.canonical_json import sha256_file
from src.retrieval.frozen_artifacts import corpus_fingerprint
from src.retrieval.sparse_fts5 import SparseFts5Index, build_sparse_sidecar


def _write_jsonl(path: Path, rows: list[dict]) -> str:
    path.write_text("".join(json.dumps(row) + "\n" for row in rows), encoding="utf-8")
    return sha256_file(path)


@pytest.fixture
def frozen_index(tmp_path: Path) -> tuple[Path, Path, str, str, str]:
    index_dir = tmp_path / "dense-index"
    output_dir = tmp_path / "sparse-index"
    index_dir.mkdir()
    chunks = [
        {"chunk_id": "a-1", "document_id": "A", "doc_name": "A", "page_number": 0,
         "section": "document", "text": "Revenue and operating income increased.", "token_count": 6},
        {"chunk_id": "b-1", "document_id": "B", "doc_name": "B", "page_number": 0,
         "section": "document", "text": "Revenue declined and costs increased.", "token_count": 6},
        {"chunk_id": "c-1", "document_id": "C", "doc_name": "C", "page_number": 0,
         "section": "document", "text": "Total assets increased; net property plant equipment, accounts receivable, and cost of goods sold were disclosed.", "token_count": 15},
    ]
    chunks_sha = _write_jsonl(index_dir / "corpus_chunks.jsonl", chunks)
    fingerprint = corpus_fingerprint(chunks)
    (index_dir / "index_manifest.json").write_text(json.dumps({
        "index_id": "fixture-index", "corpus_fingerprint": fingerprint, "point_count": len(chunks),
    }), encoding="utf-8")
    pages_path = tmp_path / "pages.jsonl"
    pages_sha = _write_jsonl(pages_path, [
        {"doc_name": item["doc_name"], "page_number": 0, "text": item["text"]} for item in chunks
    ])
    return index_dir, pages_path, fingerprint, chunks_sha, pages_sha


def test_sparse_sidecar_is_bound_to_the_dense_corpus_and_filters_before_limit(frozen_index):
    index_dir, pages_path, fingerprint, chunks_sha, pages_sha = frozen_index
    manifest = build_sparse_sidecar(index_dir, pages_path, index_dir.parent / "sparse-index")
    sparse = SparseFts5Index(
        index_dir.parent / "sparse-index", index_id="fixture-index", corpus_fingerprint_value=fingerprint,
        chunks_sha256=chunks_sha, pages_sha256=pages_sha,
    )

    assert manifest["chunk_count"] == 3
    assert sparse.search("revenue", document_ids=("A", "B"), top_k=2)[0]["chunk_id"] == "a-1"
    assert sparse.search("revenue", eligible_chunk_ids=frozenset({"b-1"}), top_k=1)[0]["chunk_id"] == "b-1"
    assert sparse.search("operating", document_ids=("C",), top_k=1) == []
    assert sparse.search("!!!", top_k=1) == []
    assert sparse.search("net PP&E", top_k=1)[0]["chunk_id"] == "c-1"
    assert sparse.search("net AR", top_k=1)[0]["chunk_id"] == "c-1"
    assert sparse.search("COGS", top_k=1)[0]["chunk_id"] == "c-1"


def test_sparse_headings_inherit_within_a_section_and_skip_table_of_contents(tmp_path: Path):
    index_dir = tmp_path / "dense-index"
    index_dir.mkdir()
    chunks = [
        {"chunk_id": "toc", "document_id": "A", "doc_name": "A", "page_number": 0, "chunk_index": 0,
         "section": "document", "text": "Table of Contents\nItem 1. Business 2\nItem 7. Management discussion 12\nItem 8. Financial statements 20"},
        {"chunk_id": "section", "document_id": "A", "doc_name": "A", "page_number": 1, "chunk_index": 0,
         "section": "document", "text": "Item 7. Management Discussion and Analysis of Financial Condition and Results of Operations\nCash increased."},
        {"chunk_id": "continuation", "document_id": "A", "doc_name": "A", "page_number": 2, "chunk_index": 0,
         "section": "document", "text": "Cash increased because operating results improved."},
    ]
    chunks_sha = _write_jsonl(index_dir / "corpus_chunks.jsonl", chunks)
    fingerprint = corpus_fingerprint(chunks)
    (index_dir / "index_manifest.json").write_text(json.dumps({
        "index_id": "heading-index", "corpus_fingerprint": fingerprint, "point_count": len(chunks),
    }), encoding="utf-8")
    pages_path = tmp_path / "pages.jsonl"
    pages_sha = _write_jsonl(pages_path, [
        {"doc_name": "A", "page_number": 0,
         "text": "Table of Contents\nItem 1. Business 2\nItem 7. Management discussion 12\nItem 8. Financial statements 20"},
        {"doc_name": "A", "page_number": 1,
         "text": "Item 7. Management Discussion and Analysis of Financial Condition and Results of Operations\nCash increased."},
        {"doc_name": "A", "page_number": 2, "text": "Cash increased because operating results improved."},
    ])
    output_dir = tmp_path / "sparse-index"

    build_sparse_sidecar(index_dir, pages_path, output_dir)
    sparse = SparseFts5Index(
        output_dir, index_id="heading-index", corpus_fingerprint_value=fingerprint,
        chunks_sha256=chunks_sha, pages_sha256=pages_sha,
    )

    assert {row["chunk_id"] for row in sparse.search("management analysis", top_k=5)} == {
        "toc", "section", "continuation",
    }
    with sqlite3.connect(sparse.database.as_uri() + "?mode=ro&immutable=1", uri=True) as connection:
        headings = dict(connection.execute(
            "SELECT chunk_meta.chunk_id, search.heading FROM search JOIN chunk_meta ON chunk_meta.rowid = search.rowid",
        ))
    assert headings["toc"] == ""
    assert "Management Discussion" in headings["section"]
    assert headings["continuation"] == headings["section"]


def test_sparse_sidecar_rejects_modified_or_mismatched_generation(frozen_index):
    index_dir, pages_path, fingerprint, chunks_sha, pages_sha = frozen_index
    output_dir = index_dir.parent / "sparse-index"
    build_sparse_sidecar(index_dir, pages_path, output_dir)
    manifest_path = output_dir / "sparse-fts5.json"
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    manifest["index_id"] = "other-index"
    manifest_path.write_text(json.dumps(manifest), encoding="utf-8")
    with pytest.raises(ValueError, match="does not match"):
        SparseFts5Index(
            output_dir, index_id="fixture-index", corpus_fingerprint_value=fingerprint,
            chunks_sha256=chunks_sha, pages_sha256=pages_sha,
        )

\n