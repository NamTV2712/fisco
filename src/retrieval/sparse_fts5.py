"""Build and query a corpus-bound SQLite FTS5 sidecar."""

from __future__ import annotations

import json
import os
import re
import sqlite3
import tempfile
import threading
from pathlib import Path
from typing import Any

from src.decision.statement_columns import parse_statement_columns, statement_period_kind, statement_report_date
from src.evaluation.benchmark_io import write_json_atomic
from src.retrieval.canonical_json import sha256_file
from src.retrieval.frozen_artifacts import corpus_fingerprint
from src.retrieval.pdf_page_cache import FrozenPdfPages
from src.retrieval.structured_lookup import _iter_markdown_rows


SPARSE_SCHEMA = "filingscope-fts5-sidecar-v1"
SIDECAR_NAME = "sparse-fts5.sqlite"
MANIFEST_NAME = "sparse-fts5.json"
_QUERY_TOKEN = re.compile(r"[^\W_]+", re.UNICODE)
_ITEM_HEADING = re.compile(r"^\s*item\s+\d+[a-z]?(?:[.:]|\s)+.{2,160}$", re.I)
_STATEMENT_HEADING = re.compile(
    r"^(?:(?:condensed |consolidated )?(?:statements? of (?:income|earnings|operations|financial position|cash flows)"
    r"|balance sheets?|income statements))$",
    re.I,
)
_GENERIC_SECTIONS = {"", "document", "section", "unknown"}
_TABULAR_CELL = (
    r"(?:[$€£]\s*)?(?:\(\s*(?:[$€£]\s*)?(?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d+)?%?\s*\)"
    r"|-?(?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d+)?%?|[—–-])"
)
_TABULAR_ROW = re.compile(
    rf"^\s*([A-Za-z][A-Za-z0-9 ,.&/'()\-:;%+]{{1,95}}?)\s+((?:{_TABULAR_CELL}\s+){{1,8}}{_TABULAR_CELL})\s*$"
)
_TRAILING_FOOTNOTE_REF = re.compile(r"(?:\s*\([a-z0-9]{1,2}\))+$", re.I)
_YEAR_CELL = re.compile(r"^(?:19|20)\d{2}$")
_NON_ROW_PREFIX = re.compile(
    r"^(?:item\s+\d|part\s+[ivx]+\b|table of contents|page\b|note\s+\d|"
    r"for the|years? ended|three months|six months|nine months|twelve months|as of|"
    r"january|february|march|april|may|june|july|august|september|october|november|december|"
    r"in (?:millions|thousands|billions)|fiscal|unaudited|audited)\b",
    re.I,
)
ROW_LABEL_EXTRACTOR_VERSION = "chunk-tabular-v1"


def _chunk_heading(chunk: dict[str, Any]) -> str:
    section = chunk.get("section")
    if isinstance(section, str) and section.casefold() not in _GENERIC_SECTIONS:
        return section[:200].strip()
    for line in chunk.get("text", "").splitlines():
        candidate = line.strip().lstrip("#").strip()
        if not candidate:
            continue
        if _ITEM_HEADING.fullmatch(candidate) or _STATEMENT_HEADING.fullmatch(candidate):
            return candidate[:200]
    return ""


def _statement_rows_by_page(
    chunks: list[dict[str, Any]], pages: FrozenPdfPages,
) -> dict[tuple[str, int], tuple[str, ...]]:
    page_metadata: dict[tuple[str, int], dict[str, Any]] = {}
    for chunk in chunks:
        key = chunk["doc_name"], chunk["page_number"]
        page_metadata.setdefault(key, chunk)

    row_labels: dict[tuple[str, int], tuple[str, ...]] = {}
    for key, chunk in page_metadata.items():
        text = pages.get(*key)
        if not text:
            continue
        form = chunk.get("doc_type")
        periods = chunk.get("reporting_periods")
        if not isinstance(form, str) or not isinstance(periods, (list, tuple)) or not periods:
            continue
        try:
            fiscal_year = int(str(periods[0]))
        except ValueError:
            continue
        quarter_match = re.search(r"(?:19|20)\d{2}Q([1-4])(?:_|$)", chunk["doc_name"], re.I)
        quarter = int(quarter_match[1]) if quarter_match else None
        if statement_period_kind(text) is None:
            continue
        parsed = parse_statement_columns(
            text,
            form=form,
            fiscal_year=fiscal_year,
            quarter=quarter,
            confirmed_period_end=statement_report_date(chunk),
        )
        if not parsed.recognized:
            continue
        rows = tuple(dict.fromkeys(
            _clean_tabular_label(value.row_label or value.row)
            for value in parsed.values
            if (value.row_label or value.row).strip()
        ))
        rows = tuple(item for item in rows if item)
        if rows:
            row_labels[key] = rows
    return row_labels


def _clean_tabular_label(raw: str) -> str:
    collapsed = " ".join(raw.split())
    matched = _TABULAR_ROW.fullmatch(collapsed)
    candidate = matched.group(1) if matched else collapsed
    candidate = _TRAILING_FOOTNOTE_REF.sub("", candidate).strip(" .:-–—")
    return candidate


def _extract_chunk_tabular_labels(body: str, *, on_statement_page: bool) -> list[str]:
    """Extract tabular row labels strictly from lines physically inside one chunk."""
    found: list[str] = []
    for raw_line in body.splitlines():
        line = " ".join(raw_line.split())
        if len(line) < 6 or len(line) > 200:
            continue
        match = _TABULAR_ROW.fullmatch(line)
        if match is None:
            continue
        raw_label, cells_text = match.group(1), match.group(2)
        label = _TRAILING_FOOTNOTE_REF.sub("", raw_label).strip(" .:-–—")
        if len(label) < 3 or len(label) > 95:
            continue
        if _NON_ROW_PREFIX.match(label):
            continue
        if sum(char.isalpha() for char in label) < 3:
            continue
        if ". " in label or len(label.split()) > 14:
            continue
        numeric_cells = [
            token.strip("$€£(),%")
            for token in cells_text.split()
            if any(char.isdigit() for char in token)
        ]
        if not numeric_cells or all(_YEAR_CELL.fullmatch(token) for token in numeric_cells):
            continue
        found.append(label)
    unique = list(dict.fromkeys(found))
    min_rows = 1 if on_statement_page else 2
    return unique if len(unique) >= min_rows else []


def _is_contents_page(text: str) -> bool:
    item_lines = [line for line in text.splitlines() if _ITEM_HEADING.fullmatch(line.strip())]
    normalized = text.casefold()
    return len(item_lines) >= 3 and ("table of contents" in normalized or "index to the form" in normalized)


def _inherited_headings(chunks: list[dict[str, Any]], pages: FrozenPdfPages) -> list[str]:
    headings = [""] * len(chunks)
    ordered = sorted(
        range(len(chunks)),
        key=lambda index: (
            str(chunks[index].get("doc_name", "")),
            chunks[index].get("page_number") if type(chunks[index].get("page_number")) is int else 0,
            chunks[index].get("chunk_index") if type(chunks[index].get("chunk_index")) is int else index,
            index,
        ),
    )
    current_by_document: dict[str, str] = {}
    contents_by_page: dict[tuple[str, int], bool] = {}
    for index in ordered:
        chunk = chunks[index]
        document = chunk.get("doc_name")
        page = chunk.get("page_number")
        if not isinstance(document, str) or type(page) is not int:
            raise ValueError("Every indexed chunk must have a document name and physical page number")
        key = document, page
        if key not in contents_by_page:
            contents_by_page[key] = _is_contents_page(pages.get(document, page) or "")
        current = current_by_document.get(document, "")
        if not contents_by_page[key]:
            explicit = _chunk_heading(chunk)
            if explicit:
                current = explicit
                current_by_document[document] = explicit
        headings[index] = current
    return headings


def _metadata_fields(
    chunks: list[dict[str, Any]], row_labels_by_page: dict[tuple[str, int], tuple[str, ...]],
    pages: FrozenPdfPages,
) -> list[tuple[str, str, str, str, str]]:
    rows = []
    inherited = _inherited_headings(chunks, pages)
    statement_pages = {
        (document, page) for document, page_kinds in pages.statements.items() for page, _ in page_kinds
    }
    contents_by_page: dict[tuple[str, int], bool] = {}
    for index, chunk in enumerate(chunks):
        body = str(chunk.get("text", ""))
        key = chunk["doc_name"], chunk["page_number"]
        if key not in contents_by_page:
            contents_by_page[key] = _is_contents_page(pages.get(*key) or "")
        headings = [inherited[index]]
        headings.extend(
            line.strip().lstrip("#").strip()[:200]
            for line in body.splitlines()
            if line.strip().startswith("###")
        )
        labels = [label for label, _ in _iter_markdown_rows(body)]
        if not contents_by_page[key]:
            labels.extend(_extract_chunk_tabular_labels(body, on_statement_page=key in statement_pages))
        normalized_body = " ".join(body.split()).casefold()
        for label in row_labels_by_page.get(key, ()):
            if " ".join(label.split()).casefold() in normalized_body:
                labels.append(label)
        row_label = "\n".join(dict.fromkeys(item for item in labels if item.strip()))
        heading = "\n".join(dict.fromkeys(item for item in headings if item.strip()))
        rows.append((chunk["chunk_id"], chunk["document_id"], row_label, heading, body))
    return rows


def build_sparse_sidecar(index_dir: Path, pages_path: Path, output_dir: Path) -> dict[str, Any]:
    """Build a new sidecar without changing the frozen dense index."""
    index_dir, pages_path, output_dir = index_dir.resolve(), pages_path.resolve(), output_dir.resolve()
    index_manifest = json.loads((index_dir / "index_manifest.json").read_bytes())
    chunks_path = index_dir / "corpus_chunks.jsonl"
    with chunks_path.open("r", encoding="utf-8") as stream:
        chunks = [json.loads(line) for line in stream if line.strip()]
    if len(chunks) != index_manifest["point_count"] or corpus_fingerprint(chunks) != index_manifest["corpus_fingerprint"]:
        raise ValueError("Sparse sidecar inputs do not match the frozen dense index")
    pages_hash = sha256_file(pages_path)
    page_manifest = json.loads((index_dir / "run_manifest.json").read_bytes()) if (index_dir / "run_manifest.json").is_file() else None
    if page_manifest is not None and page_manifest.get("extracted_page_cache_sha256") != pages_hash:
        raise ValueError("Sparse sidecar page cache differs from the frozen retrieval run")
    expected_page_hash = pages_hash
    pages = FrozenPdfPages(pages_path, expected_sha256=expected_page_hash)
    rows = _metadata_fields(chunks, _statement_rows_by_page(chunks, pages), pages)
    output_dir.mkdir(parents=True, exist_ok=True)
    target = output_dir / SIDECAR_NAME
    output_dir_resolved = output_dir.resolve()
    fd, temporary_name = tempfile.mkstemp(prefix=".sparse-fts5-", suffix=".sqlite", dir=output_dir_resolved)
    os.close(fd)
    temporary = Path(temporary_name)
    try:
        connection = sqlite3.connect(temporary)
        try:
            with connection:
                try:
                    connection.execute(
                        "CREATE VIRTUAL TABLE search USING fts5(row_label, heading, body, "
                        "tokenize='unicode61 remove_diacritics 2')",
                    )
                except sqlite3.OperationalError as error:
                    raise RuntimeError("The active SQLite runtime does not provide FTS5") from error
                connection.execute(
                    "CREATE TABLE chunk_meta (rowid INTEGER PRIMARY KEY, chunk_id TEXT UNIQUE NOT NULL, "
                    "document_id TEXT NOT NULL)",
                )
                connection.executemany(
                    "INSERT INTO search(rowid,row_label,heading,body) VALUES (?,?,?,?)",
                    ((position, row_label, heading, body)
                     for position, (_, _, row_label, heading, body) in enumerate(rows, start=1)),
                )
                connection.executemany(
                    "INSERT INTO chunk_meta(rowid,chunk_id,document_id) VALUES (?,?,?)",
                    ((position, chunk_id, document_id)
                     for position, (chunk_id, document_id, _, _, _) in enumerate(rows, start=1)),
                )
                connection.execute("CREATE INDEX chunk_meta_document ON chunk_meta(document_id)")
                connection.execute("CREATE TABLE metadata (key TEXT PRIMARY KEY, value TEXT NOT NULL)")
                connection.executemany(
                    "INSERT INTO metadata(key,value) VALUES (?,?)",
                    (("schema", SPARSE_SCHEMA), ("index_id", index_manifest["index_id"]),
                     ("corpus_fingerprint", index_manifest["corpus_fingerprint"]),
                     ("chunks_sha256", sha256_file(chunks_path)), ("pages_sha256", pages_hash)),
                )
        finally:
            connection.close()
        os.replace(temporary, target)
    finally:
        if temporary.exists():
            temporary.unlink()

    label_count = sum(bool(row[2]) for row in rows)
    heading_count = sum(bool(row[3]) for row in rows)
    manifest = {
        "schema": SPARSE_SCHEMA,
        "row_label_extractor_version": ROW_LABEL_EXTRACTOR_VERSION,
        "index_id": index_manifest["index_id"],
        "corpus_fingerprint": index_manifest["corpus_fingerprint"],
        "chunks_sha256": sha256_file(chunks_path),
        "pages_sha256": pages_hash,
        "sqlite_sha256": sha256_file(target),
        "chunk_count": len(rows),
        "row_label_chunk_count": label_count,
        "heading_chunk_count": heading_count,
        "row_label_fill_rate": label_count / len(rows) if rows else 0.0,
        "heading_fill_rate": heading_count / len(rows) if rows else 0.0,
    }
    write_json_atomic(output_dir / MANIFEST_NAME, manifest)
    return manifest


def _fts_query(query: str) -> str:
    tokens = list(dict.fromkeys(token.casefold() for token in _QUERY_TOKEN.findall(query)))[:64]
    normalized = re.sub(r"[^a-z0-9]+", " ", query.casefold()).strip()
    aliases: list[str] = []
    if re.search(r"\bnet\s+(?:pp\s*e|ppe)\b", normalized):
        aliases.extend(("property plant equipment",))
    if re.search(r"\bnet\s+ar\b", normalized):
        aliases.extend(("accounts receivable", "receivables net"))
    if re.search(r"\bcogs\b", normalized):
        aliases.append("cost of goods sold")
    tokens.extend(token for alias in aliases for token in _QUERY_TOKEN.findall(alias))
    tokens = list(dict.fromkeys(tokens))
    return " OR ".join(f'"{token}"' for token in tokens)


class SparseFts5Index:
    """Read-only FTS5 search that validates all source-generation fingerprints."""

    def __init__(
        self,
        directory: Path,
        *,
        index_id: str,
        corpus_fingerprint_value: str,
        chunks_sha256: str,
        pages_sha256: str,
        manifest_sha256: str | None = None,
    ):
        directory = directory.resolve()
        database = directory / SIDECAR_NAME
        manifest_path = directory / MANIFEST_NAME
        if manifest_sha256 is not None and sha256_file(manifest_path) != manifest_sha256:
            raise ValueError("Sparse sidecar manifest hash mismatch")
        manifest = json.loads(manifest_path.read_bytes())
        expected = {
            "schema": SPARSE_SCHEMA,
            "index_id": index_id,
            "corpus_fingerprint": corpus_fingerprint_value,
            "chunks_sha256": chunks_sha256,
            "pages_sha256": pages_sha256,
            "sqlite_sha256": sha256_file(database),
        }
        if any(manifest.get(key) != value for key, value in expected.items()):
            raise ValueError("Sparse sidecar does not match the frozen corpus, pages, or index")
        self.database = database
        self.manifest_sha256 = sha256_file(manifest_path)
        self.manifest = manifest
        self._uri = self.database.as_uri() + "?mode=ro&immutable=1"
        self._local = threading.local()
        self._known_documents: frozenset[str]
        self._document_bounds: dict[str, tuple[int, int]]
        self._contiguous_ranges: dict[str, tuple[int, int]]
        self._known_documents, self._document_bounds, self._contiguous_ranges = self._load_document_ranges()

    def _connection(self) -> sqlite3.Connection:
        conn = getattr(self._local, "connection", None)
        if conn is None:
            conn = sqlite3.connect(self._uri, uri=True)
            conn.row_factory = sqlite3.Row
            self._local.connection = conn
        return conn

    def _load_document_ranges(self) -> tuple[frozenset[str], dict[str, tuple[int, int]], dict[str, tuple[int, int]]]:
        conn = self._connection()
        known: set[str] = set()
        bounds: dict[str, tuple[int, int]] = {}
        contiguous: dict[str, tuple[int, int]] = {}
        rows = conn.execute(
            "SELECT document_id, MIN(rowid) AS lo, MAX(rowid) AS hi, COUNT(*) AS cnt "
            "FROM chunk_meta GROUP BY document_id",
        )
        for row in rows:
            doc_id = str(row["document_id"])
            lo, hi, cnt = int(row["lo"]), int(row["hi"]), int(row["cnt"])
            known.add(doc_id)
            bounds[doc_id] = (lo, hi)
            if hi - lo + 1 == cnt:
                contiguous[doc_id] = (lo, hi)
        return frozenset(known), bounds, contiguous

    def search(
        self,
        query: str,
        *,
        document_ids: tuple[str, ...] = (),
        eligible_chunk_ids: frozenset[str] | None = None,
        top_k: int = 20,
    ) -> list[dict[str, Any]]:
        if top_k < 1:
            raise ValueError("top_k must be positive")
        match = _fts_query(query)
        if not match:
            return []
        unique_docs = tuple(dict.fromkeys(document_ids))
        if unique_docs:
            present_docs = tuple(doc for doc in unique_docs if doc in self._known_documents)
            if not present_docs:
                return []
        else:
            present_docs = ()

        conn = self._connection()
        if present_docs:
            # Always bound FTS5 posting-list traversal to the tightest proven
            # [min_rowid, max_rowid] span covering the requested documents,
            # while retaining exact meta.document_id filtering in SQLite.
            lo = min(self._document_bounds[doc][0] for doc in present_docs)
            hi = max(self._document_bounds[doc][1] for doc in present_docs)
            if len(present_docs) == 1:
                query_sql = (
                    "SELECT meta.chunk_id, meta.document_id, bm25(search, 3.0, 2.0, 1.0) AS score "
                    "FROM search JOIN chunk_meta AS meta ON meta.rowid = search.rowid "
                    "WHERE search MATCH ? AND search.rowid BETWEEN ? AND ? AND meta.document_id = ? "
                    "ORDER BY score ASC, meta.chunk_id ASC"
                )
                parameters: list[Any] = [match, lo, hi, present_docs[0]]
            else:
                placeholders = ",".join("?" for _ in present_docs)
                query_sql = (
                    "SELECT meta.chunk_id, meta.document_id, bm25(search, 3.0, 2.0, 1.0) AS score "
                    "FROM search JOIN chunk_meta AS meta ON meta.rowid = search.rowid "
                    f"WHERE search MATCH ? AND search.rowid BETWEEN ? AND ? AND meta.document_id IN ({placeholders}) "
                    "ORDER BY score ASC, meta.chunk_id ASC"
                )
                parameters = [match, lo, hi, *present_docs]
        else:
            parameters = [match]
            query_sql = (
                "SELECT meta.chunk_id, meta.document_id, bm25(search, 3.0, 2.0, 1.0) AS score "
                "FROM search JOIN chunk_meta AS meta ON meta.rowid = search.rowid "
                "WHERE search MATCH ? ORDER BY score ASC, meta.chunk_id ASC"
            )

        found: list[dict[str, Any]] = []
        for row in conn.execute(query_sql, parameters):
            if eligible_chunk_ids is not None and row["chunk_id"] not in eligible_chunk_ids:
                continue
            found.append(dict(row))
            if len(found) == top_k:
                break
        return found
