"""Bounded random access to physical pages from a frozen PDF extraction."""

from __future__ import annotations

import hashlib
import json
import re
from collections import defaultdict
from functools import lru_cache
from pathlib import Path

from src.decision.filing_tables import MonetaryDeclaration, monetary_declarations
from src.decision.statement_columns import statement_period_kind
from src.ingestion.financial_note_tables import FinancialNoteTable, note_table_page, read_note_tables
from src.ingestion.period_identity import PeriodKind
from src.ingestion.segment_note_tables import read_segment_note_tables, segment_note_page
from src.retrieval.frozen_page_recovery import RecoveredCover, recover_cover, recover_full_page_text


class FrozenPdfPages:
    def __init__(
        self, path: Path, *, expected_sha256: str, documents: frozenset[str] | None = None,
        pdf_sha256: dict[str, str] | None = None,
        pdf_directory: Path | None = None,
    ):
        self.path = path
        self.pdf_sha256 = {doc: value for doc, value in (pdf_sha256 or {}).items()
                           if documents is None or doc in documents}
        self.pdf_directory = pdf_directory
        self._locations: dict[tuple[str, int], tuple[int, int, bytes]] = {}
        page_numbers: dict[str, list[int]] = defaultdict(list)
        statements: dict[str, list[tuple[int, PeriodKind]]] = defaultdict(list)
        declarations: dict[str, list[MonetaryDeclaration]] = defaultdict(list)
        notes: dict[str, list[int]] = defaultdict(list)
        sha256 = hashlib.sha256()
        offset = 0
        with path.open("rb") as stream:
            for line in stream:
                sha256.update(line)
                if documents is not None:
                    name = re.search(rb'"doc_name"\s*:\s*("[^"]+")', line)
                    if name is None or json.loads(name[1]) not in documents:
                        offset += len(line)
                        continue
                row = json.loads(line)
                key = row["doc_name"], row["page_number"]
                if key in self._locations:
                    raise ValueError(f"Duplicate extracted physical page: {key}")
                self._locations[key] = offset, len(line), hashlib.sha256(line).digest()
                page_numbers[key[0]].append(key[1])
                if (kind := statement_period_kind(row["text"])) is not None:
                    statements[key[0]].append((key[1], kind))
                declarations[key[0]].extend(monetary_declarations(row["text"], key[1]))
                if note_table_page(row["text"]) or segment_note_page(row["text"]):
                    notes[key[0]].append(key[1])
                offset += len(line)
        if f"sha256:{sha256.hexdigest()}" != expected_sha256:
            raise ValueError("PDF page cache differs from the pinned extraction")
        self.statements = {doc: tuple(sorted(pages)) for doc, pages in statements.items()}
        self._page_numbers = {doc: tuple(sorted(pages)) for doc, pages in page_numbers.items()}
        self.note_pages = {doc: tuple(sorted(pages)) for doc, pages in notes.items()}
        self._monetary_declarations = {
            document: min(items, key=lambda item: item.page)
            for document, items in declarations.items()
            if len({(item.currency, item.scale) for item in items}) == 1
        }
        self._cached_read = lru_cache(maxsize=64)(self._read_page)
        self._cached_notes = lru_cache(maxsize=128)(self._read_note_tables)
        self._cached_cover = lru_cache(maxsize=24)(self._recover_cover)
        self._cached_full_page = lru_cache(maxsize=64)(self._recover_full_page)

    @classmethod
    def from_run(cls, path: Path, run_directory: Path, *, documents: frozenset[str] | None = None) -> FrozenPdfPages:
        manifest = json.loads((run_directory / "run_manifest.json").read_text(encoding="utf-8"))
        return cls(path, expected_sha256=manifest["extracted_page_cache_sha256"], documents=documents,
                   pdf_sha256=manifest.get("pdf_sha256"), pdf_directory=run_directory / "pdfs")

    def monetary_declaration(self, document: str) -> MonetaryDeclaration | None:
        return self._monetary_declarations.get(document)

    def get(self, document: str, page_number: int) -> str | None:
        key = document, page_number
        return self._cached_read(key) if key in self._locations else None

    def page_numbers(self, document: str) -> tuple[int, ...]:
        """Return the zero-based physical pages available for one document."""
        return self._page_numbers.get(document, ())

    def note_tables(self, document: str, page_number: int) -> tuple[FinancialNoteTable, ...]:
        return self._cached_notes(document, page_number)

    def _read_note_tables(self, document: str, page_number: int) -> tuple[FinancialNoteTable, ...]:
        text = self.get(document, page_number) or ""
        return read_note_tables(document, page_number, text) + read_segment_note_tables(document, page_number, text)

    def cover_recovery(self, document: str, page_number: int) -> RecoveredCover | None:
        return self._cached_cover(document, page_number)

    def _recover_cover(self, document: str, page_number: int) -> RecoveredCover | None:
        digest = self.pdf_sha256.get(document)
        if self.pdf_directory is None or not digest or not re.fullmatch(r"[A-Za-z0-9_.-]+", document):
            return None
        return recover_cover(self.pdf_directory / f"{document}.pdf", page_number, digest)

    def recover_page_text(self, document: str, page_number: int) -> RecoveredCover | None:
        return self._cached_full_page(document, page_number)

    def _recover_full_page(self, document: str, page_number: int) -> RecoveredCover | None:
        digest = self.pdf_sha256.get(document)
        if self.pdf_directory is None or not digest or not re.fullmatch(r"[A-Za-z0-9_.-]+", document):
            return None
        return recover_full_page_text(self.pdf_directory / f"{document}.pdf", page_number, digest)

    def _read_page(self, key: tuple[str, int]) -> str:
        offset, length, expected = self._locations[key]
        with self.path.open("rb") as stream:
            stream.seek(offset)
            line = stream.read(length)
        if hashlib.sha256(line).digest() != expected:
            raise ValueError("Extracted page changed after index validation")
        return json.loads(line)["text"]
