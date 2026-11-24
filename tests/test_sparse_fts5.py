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


def test_tabular_row_labels_enforce_chunk_provenance_and_never_leak_across_chunks(tmp_path: Path):
    index_dir = tmp_path / "dense-index"
    index_dir.mkdir()
    stmt_chunk_1 = (
        "Consolidated Balance Sheets\n"
        "As of December 31, 2020 and 2019 (in millions)\n"
        "Trade receivables, net   $ 1,234   $ 1,100\n"
        "Operating profit (a)(b)   2,400   2,100\n"
        "Other (expense) income, net   (50)   (40)\n"
    )
    stmt_chunk_2 = (
        "Retained earnings   8,500   7,200\n"
        "Total shareholders equity   12,805   11,392\n"
    )
    prose_chunk = (
        "Trade receivables, net increased in 2020 compared with 2019 due to stronger shipments.\n"
        "Years ended December 31, 2020 2019\n"
    )
    note_table_chunk = (
        "Segment revenues\n"
        "Aeronautics   26,266   23,693\n"
        "Missiles and Fire Control   11,257   10,131\n"
        "Space   11,888   10,967\n"
    )
    toc_chunk = (
        "Table of Contents\n"
        "Item 1. Business 2 3\n"
        "Item 7. Management discussion 12 14\n"
        "Item 8. Financial statements 20 22\n"
    )
    chunks = [
        {"chunk_id": "toc", "document_id": "DOC1", "doc_name": "DOC1", "doc_type": "10k",
         "reporting_periods": ["2020"], "page_number": 0, "chunk_index": 0, "section": "document", "text": toc_chunk},
        {"chunk_id": "stmt-top", "document_id": "DOC1", "doc_name": "DOC1", "doc_type": "10k",
         "reporting_periods": ["2020"], "page_number": 10, "chunk_index": 0, "section": "document", "text": stmt_chunk_1},
        {"chunk_id": "stmt-bottom", "document_id": "DOC1", "doc_name": "DOC1", "doc_type": "10k",
         "reporting_periods": ["2020"], "page_number": 10, "chunk_index": 1, "section": "document", "text": stmt_chunk_2},
        {"chunk_id": "prose", "document_id": "DOC1", "doc_name": "DOC1", "doc_type": "10k",
         "reporting_periods": ["2020"], "page_number": 15, "chunk_index": 0, "section": "document", "text": prose_chunk},
        {"chunk_id": "note-table", "document_id": "DOC1", "doc_name": "DOC1", "doc_type": "10k",
         "reporting_periods": ["2020"], "page_number": 22, "chunk_index": 0, "section": "document", "text": note_table_chunk},
    ]
    chunks_sha = _write_jsonl(index_dir / "corpus_chunks.jsonl", chunks)
    fingerprint = corpus_fingerprint(chunks)
    (index_dir / "index_manifest.json").write_text(json.dumps({
        "index_id": "row-provenance-index", "corpus_fingerprint": fingerprint, "point_count": len(chunks),
    }), encoding="utf-8")
    pages_path = tmp_path / "pages.jsonl"
    pages_sha = _write_jsonl(pages_path, [
        {"doc_name": "DOC1", "page_number": 0, "text": toc_chunk},
        {"doc_name": "DOC1", "page_number": 10, "text": stmt_chunk_1 + "\n" + stmt_chunk_2},
        {"doc_name": "DOC1", "page_number": 15, "text": prose_chunk},
        {"doc_name": "DOC1", "page_number": 22, "text": note_table_chunk},
    ])
    output_dir = tmp_path / "sparse-index"
    manifest = build_sparse_sidecar(index_dir, pages_path, output_dir)
    sparse = SparseFts5Index(
        output_dir, index_id="row-provenance-index", corpus_fingerprint_value=fingerprint,
        chunks_sha256=chunks_sha, pages_sha256=pages_sha,
    )
    assert manifest["row_label_extractor_version"] == "chunk-tabular-v1"
    with sqlite3.connect(sparse.database.as_uri() + "?mode=ro&immutable=1", uri=True) as connection:
        row_labels = dict(connection.execute(
            "SELECT chunk_meta.chunk_id, search.row_label FROM search JOIN chunk_meta ON chunk_meta.rowid = search.rowid",
        ))
    assert row_labels["toc"] == ""
    assert row_labels["prose"] == ""
    assert "Trade receivables, net" in row_labels["stmt-top"]
    assert "Operating profit" in row_labels["stmt-top"]
    assert "(a)(b)" not in row_labels["stmt-top"]
    assert "Other (expense) income, net" in row_labels["stmt-top"]
    # Strict chunk boundary: labels from stmt-top must not leak into stmt-bottom on the same page.
    assert "Trade receivables, net" not in row_labels["stmt-bottom"]
    assert "Retained earnings" in row_labels["stmt-bottom"]
    assert "Total shareholders equity" in row_labels["stmt-bottom"]
    assert "Aeronautics" in row_labels["note-table"]
    assert "Missiles and Fire Control" in row_labels["note-table"]
    assert "Space" in row_labels["note-table"]
    # BM25 row_label weighting ranks the balance-sheet chunk ahead of prose mentioning the same phrase.
    hits = sparse.search("Trade receivables net", document_ids=("DOC1",), top_k=3)
    assert hits[0]["chunk_id"] == "stmt-top"


def test_sparse_rowid_range_pushdown_matches_unoptimized_for_contiguous_noncontiguous_and_multidoc(tmp_path: Path):
    index_dir = tmp_path / "dense-index"
    index_dir.mkdir()
    # DOC_CONTIG is contiguous (rowids 1..2), DOC_SPLIT is non-contiguous (rowids 3 and 5), DOC_MID is contiguous (rowid 4).
    chunks = [
        {"chunk_id": "c-1", "document_id": "DOC_CONTIG", "doc_name": "DOC_CONTIG", "page_number": 0, "chunk_index": 0,
         "section": "document", "text": "Operating income and revenue increased sharply."},
        {"chunk_id": "c-2", "document_id": "DOC_CONTIG", "doc_name": "DOC_CONTIG", "page_number": 1, "chunk_index": 0,
         "section": "document", "text": "Operating income margin remained stable."},
        {"chunk_id": "s-1", "document_id": "DOC_SPLIT", "doc_name": "DOC_SPLIT", "page_number": 0, "chunk_index": 0,
         "section": "document", "text": "Operating income and revenue declined."},
        {"chunk_id": "m-1", "document_id": "DOC_MID", "doc_name": "DOC_MID", "page_number": 0, "chunk_index": 0,
         "section": "document", "text": "Operating income and revenue were flat."},
        {"chunk_id": "s-2", "document_id": "DOC_SPLIT", "doc_name": "DOC_SPLIT", "page_number": 1, "chunk_index": 0,
         "section": "document", "text": "Operating income recovered in the fourth quarter."},
    ]
    chunks_sha = _write_jsonl(index_dir / "corpus_chunks.jsonl", chunks)
    fingerprint = corpus_fingerprint(chunks)
    (index_dir / "index_manifest.json").write_text(json.dumps({
        "index_id": "range-index", "corpus_fingerprint": fingerprint, "point_count": len(chunks),
    }), encoding="utf-8")
    pages_path = tmp_path / "pages.jsonl"
    pages_sha = _write_jsonl(pages_path, [
        {"doc_name": c["doc_name"], "page_number": c["page_number"], "text": c["text"]} for c in chunks
    ])
    output_dir = tmp_path / "sparse-index"
    build_sparse_sidecar(index_dir, pages_path, output_dir)
    sparse = SparseFts5Index(
        output_dir, index_id="range-index", corpus_fingerprint_value=fingerprint,
        chunks_sha256=chunks_sha, pages_sha256=pages_sha,
    )
    assert sparse._contiguous_ranges == {"DOC_CONTIG": (1, 2), "DOC_MID": (4, 4)}
    assert "DOC_SPLIT" not in sparse._contiguous_ranges

    def baseline_search(query: str, doc_ids: tuple[str, ...], eligible: frozenset[str] | None = None, top_k: int = 10):
        with sqlite3.connect(sparse.database.as_uri() + "?mode=ro&immutable=1", uri=True) as conn:
            conn.row_factory = sqlite3.Row
            from src.retrieval.sparse_fts5 import _fts_query

            match = _fts_query(query)
            placeholders = ",".join("?" for _ in doc_ids)
            sql = (
                "SELECT meta.chunk_id, meta.document_id, bm25(search, 3.0, 2.0, 1.0) AS score "
                "FROM search JOIN chunk_meta AS meta ON meta.rowid = search.rowid "
                f"WHERE search MATCH ? AND meta.document_id IN ({placeholders}) "
                "ORDER BY score ASC, meta.chunk_id ASC"
            )
            out = []
            for row in conn.execute(sql, [match, *doc_ids]):
                if eligible is not None and row["chunk_id"] not in eligible:
                    continue
                out.append(dict(row))
                if len(out) == top_k:
                    break
            return out

    for scope in (
        ("DOC_CONTIG",),
        ("DOC_CONTIG", "DOC_MID"),
        ("DOC_SPLIT",),
        ("DOC_CONTIG", "DOC_SPLIT"),
        ("DOC_UNKNOWN",),
        ("DOC_CONTIG", "DOC_UNKNOWN"),
    ):
        assert sparse.search("operating income revenue", document_ids=scope, top_k=5) == baseline_search(
            "operating income revenue", scope, top_k=5,
        )
    # Eligible filter still applied BEFORE top_k limit.
    assert sparse.search(
        "operating income", document_ids=("DOC_CONTIG",), eligible_chunk_ids=frozenset({"c-2"}), top_k=1,
    ) == baseline_search(
        "operating income", ("DOC_CONTIG",), eligible=frozenset({"c-2"}), top_k=1,
    )
