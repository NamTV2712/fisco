"""An explicit filing allowlist for a single-issuer SEC evidence lookup."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from typing import Any, Mapping, Sequence

from src.decision.company_catalog import DEFAULT_COMPANY_ALIASES, normalize_entity
from src.research.corpus_map import CorpusMap


@dataclass(frozen=True)
class FilingScope:
    entity: str
    documents: tuple[str, ...]
    published_by: date | None = None
    aliases: frozenset[str] = frozenset()

    @classmethod
    def resolve(cls, question: str, corpus: CorpusMap, *, pinned_document: str | None = None,
                published_by: date | None = None) -> FilingScope:
        catalog = corpus.company_catalog
        matches = catalog.identify(question)
        if len(matches) != 1:
            return cls("", (), published_by)
        entity = matches[0].entity_id
        docs = tuple(d.document_id for d in corpus.documents_for_company(entity)
                     if d.company_entity_ids == (entity,)
                     and not {"company", "ticker", "cik"}.intersection(d.metadata_conflicts)
                     and (pinned_document is None or d.document_id == pinned_document)
                     and (published_by is None or len(d.publication_dates) == 1
                          and cls.public_by(d.publication_dates[0], published_by)))
        return cls(entity, docs, published_by, frozenset(normalize_entity(x) for x in catalog.aliases_for(entity)))

    @staticmethod
    def public_by(value, cutoff):
        try:
            return date.fromisoformat(str(value)[:10]) <= cutoff
        except ValueError:
            return False

    def contains(self, chunk: Mapping[str, Any]) -> bool:
        document = chunk.get("document_id") or chunk.get("doc_name")
        if document not in self.documents or chunk.get("doc_name", document) != document:
            return False
        if self.aliases and chunk.get("company") and normalize_entity(chunk["company"]) not in self.aliases:
            return False
        if self.published_by is not None:
            return self.public_by(chunk.get("filing_date") or chunk.get("published_at"), self.published_by)
        return True

    @classmethod
    def from_candidates(cls, question: str, chunks: Sequence[dict[str, Any]]) -> FilingScope:
        # Older frozen exports only carry DOCNAME_YEAR_FORM. Recover an exact
        # catalog name from that format, including compact names such as AMERICANEXPRESS.
        aliases = {normalize_entity(alias).replace(" ", ""): values[0]
                   for values in DEFAULT_COMPANY_ALIASES.values() for alias in values}
        rows = []
        for chunk in chunks:
            doc = str(chunk.get("document_id") or chunk.get("doc_name") or "")
            if not doc:
                continue
            prefix = doc.rsplit("_", 2)[0]
            company = chunk.get("company") or aliases.get(normalize_entity(prefix).replace(" ", ""), prefix)
            rows.append(dict(chunk, document_id=doc, company=company))
        return cls.resolve(question, CorpusMap.from_chunks(rows))


class ScopedFilingRetriever:
    """Apply the request boundary before retrieval and again to returned candidates."""

    supports_document_scope = True

    def __init__(self, retriever, scope: FilingScope):
        self.retriever = retriever
        self.scope = scope

    def __getattr__(self, name):
        return getattr(self.retriever, name)

    def get_source_page(self, document, page_number):
        get = getattr(self.retriever, "get_source_page", None)
        return get(document, page_number) if document in self.scope.documents and callable(get) else None

    def has_issuer_balance_sheet(self, document, page_number, aliases):
        fn = getattr(self.retriever, "has_issuer_balance_sheet", None)
        return bool(document in self.scope.documents and callable(fn) and fn(document, page_number, aliases))

    def has_issuer_statement(self, document, page_number, aliases):
        fn = getattr(self.retriever, "has_issuer_statement", None)
        return bool(document in self.scope.documents and callable(fn) and fn(document, page_number, aliases))

    def get_item8_report_end(self, document, page_number, aliases):
        fn = getattr(self.retriever, "get_item8_report_end", None)
        return fn(document, page_number, aliases) if document in self.scope.documents and callable(fn) else None

    def get_page_chunks(self, document, page_number):
        get = getattr(self.retriever, "get_page_chunks", None)
        if document not in self.scope.documents or not callable(get):
            return []
        return [c for c in get(document, page_number) if self.scope.contains(c)
                and (c.get("document_id") or c.get("doc_name")) == document and c.get("page_number") == page_number]

    def get_note_pages(self, document):
        get = getattr(self.retriever, "get_note_pages", None)
        return get(document) if document in self.scope.documents and callable(get) else ()

    def get_note_tables(self, document, page_number):
        get = getattr(self.retriever, "get_note_tables", None)
        return get(document, page_number) if document in self.scope.documents and callable(get) else ()

    def get_cover_recovery(self, document, page_number):
        get = getattr(self.retriever, "get_cover_recovery", None)
        return get(document, page_number) if document in self.scope.documents and callable(get) else None

    def get_document_metadata(self, document):
        get = getattr(self.retriever, "get_document_metadata", None)
        data = get(document) if document in self.scope.documents and callable(get) else None
        return data if data and self.scope.contains(data) else None

    def retrieve(self, query, *, top_k, document_ids=None, **kwargs):
        docs = self.scope.documents if document_ids is None else tuple(d for d in document_ids if d in self.scope.documents)
        if not docs or not getattr(self.retriever, "supports_document_scope", False):
            return []
        return [c for c in self.retriever.retrieve(query, top_k=top_k, document_ids=docs, **kwargs)
                if self.scope.contains(c) and (c.get("document_id") or c.get("doc_name")) in docs][:top_k]

    def retrieve_statement_candidates(self, document_ids, kind, *, top_k):
        docs = tuple(d for d in document_ids if d in self.scope.documents)
        if not docs or not hasattr(self.retriever, "retrieve_statement_candidates"):
            return []
        return [c for c in self.retriever.retrieve_statement_candidates(docs, kind, top_k=top_k)
                if self.scope.contains(c) and (c.get("document_id") or c.get("doc_name")) in docs][:top_k]
