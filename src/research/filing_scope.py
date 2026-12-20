"""Unified hard filing allowlist, multi-issuer budget, and fiscal-period scope contract (M36)."""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import date
from functools import cached_property
from typing import Any, Mapping, Sequence

from src.decision.company_catalog import DEFAULT_COMPANY_ALIASES, normalize_entity
from src.research.corpus_map import CorpusMap


def _normalize_form(value: str | None) -> str | None:
    if not value:
        return None
    cleaned = re.sub(r"[^A-Z0-9]", "", str(value).upper())
    if cleaned.startswith("10K"):
        return "10K"
    if cleaned.startswith("10Q"):
        return "10Q"
    if cleaned.startswith("8K"):
        return "8K"
    if "EARNINGS" in cleaned:
        return "EARNINGS"
    return cleaned or None


def resolve_fiscal_period_window(
    *,
    fye_month: int,
    fiscal_year: int,
    period_label: str,
) -> dict[str, Any]:
    """Resolve fiscal calendar boundaries for any FYE month (e.g., Jun=6, Sep=9, Dec=12) and separate standalone Q vs YTD.

    Returns a deterministic metadata dict distinguishing:
      - duration_months: 12 (FY), 3 (standalone Q1..Q4), 6 (6M/H1 YTD), 9 (9M YTD)
      - is_ytd: True for 6M/9M YTD, False for standalone Q1..Q4 or FY
      - calendar_end_year / calendar_end_month for the requested fiscal period
    """
    if not (1 <= fye_month <= 12):
        raise ValueError(f"Invalid fye_month: {fye_month}")
    raw = re.sub(r"\s+", " ", (period_label or "").strip().upper())

    if raw in {"FY", f"FY{fiscal_year}", str(fiscal_year), "ANNUAL", "12M"}:
        return {
            "fiscal_year": fiscal_year,
            "fye_month": fye_month,
            "period_kind": "annual",
            "duration_months": 12,
            "is_ytd": False,
            "calendar_end_year": fiscal_year,
            "calendar_end_month": fye_month,
        }

    # Explicit YTD / multi-month cumulative forms: 6M, 9M, H1, Q2 YTD, Q3 YTD
    m_ytd_months = re.search(r"\b(6|9)\s*M\b|\b(SIX|NINE)\s+MONTHS?\b", raw)
    m_ytd_q = re.search(r"\bQ([234])\s*YTD\b|\bYTD\s*Q([234])\b", raw)
    m_half = re.search(r"\bH1\b|\bFIRST\s+HALF\b", raw)
    if m_ytd_months or m_ytd_q or m_half:
        if m_half:
            months = 6
        elif m_ytd_months:
            months = 6 if (m_ytd_months.group(1) == "6" or (m_ytd_months.group(2) or "") == "SIX") else 9
        else:
            q_idx = int(m_ytd_q.group(1) or m_ytd_q.group(2))  # type: ignore[union-attr]
            months = q_idx * 3
        start_month_index = (fiscal_year - 1) * 12 + fye_month  # month after prior FYE
        end_month_index = start_month_index + months
        end_year = (end_month_index - 1) // 12
        end_month = ((end_month_index - 1) % 12) + 1
        return {
            "fiscal_year": fiscal_year,
            "fye_month": fye_month,
            "period_kind": f"ytd_{months}m",
            "duration_months": months,
            "is_ytd": True,
            "calendar_end_year": end_year,
            "calendar_end_month": end_month,
        }

    # Standalone quarter Q1..Q4 (3 months strictly)
    m_q = re.search(r"\bQ([1-4])\b", raw)
    if m_q:
        q_num = int(m_q.group(1))
        start_month_index = (fiscal_year - 1) * 12 + fye_month
        end_month_index = start_month_index + q_num * 3
        end_year = (end_month_index - 1) // 12
        end_month = ((end_month_index - 1) % 12) + 1
        return {
            "fiscal_year": fiscal_year,
            "fye_month": fye_month,
            "period_kind": f"standalone_q{q_num}",
            "duration_months": 3,
            "is_ytd": False,
            "calendar_end_year": end_year,
            "calendar_end_month": end_month,
        }

    raise ValueError(f"Unrecognized fiscal period label: {period_label!r}")


@dataclass(frozen=True)
class FilingScope:
    entity: str
    documents: tuple[str, ...]
    published_by: date | None = None
    aliases: frozenset[str] = frozenset()
    workspace_id: str | None = None
    corpus_generation: str | None = None
    pinned_document: str | None = None
    explicit_form: str | None = None
    allowed_documents: frozenset[str] | None = None
    entities: tuple[str, ...] = ()
    documents_by_entity: tuple[tuple[str, tuple[str, ...]], ...] = ()

    @property
    def missing_entities(self) -> tuple[str, ...]:
        """Entities requested in a multi-issuer scope that have zero in-scope documents."""
        if not self.entities:
            return ()
        doc_map = dict(self.documents_by_entity)
        return tuple(ent for ent in self.entities if not doc_map.get(ent))

    def allocate_per_entity_budget(self, total_k: int) -> dict[str, int]:
        """Divide the limit in request order, including zero slots if the budget is smaller than the roster."""
        target_entities = self.entities or ((self.entity,) if self.entity else ())
        if not target_entities or total_k <= 0:
            return {}
        base, rem = divmod(total_k, len(target_entities))
        return {ent: base + (1 if idx < rem else 0) for idx, ent in enumerate(target_entities)}

    @classmethod
    def _doc_matches_filters(
        cls,
        doc_info: Any,
        *,
        entity: str,
        pinned_document: str | None,
        published_by: date | None,
        explicit_form: str | None,
        allowed_documents: frozenset[str] | None,
    ) -> bool:
        if doc_info.company_entity_ids != (entity,):
            return False
        if {"company", "ticker", "cik"}.intersection(doc_info.metadata_conflicts):
            return False
        if pinned_document is not None and doc_info.document_id != pinned_document:
            return False
        if allowed_documents is not None and doc_info.document_id not in allowed_documents:
            return False
        if published_by is not None:
            if len(doc_info.publication_dates) != 1 or not cls.public_by(doc_info.publication_dates[0], published_by):
                return False
        if explicit_form is not None:
            want_form = _normalize_form(explicit_form)
            raw_forms = tuple(getattr(doc_info, "form_types", ()) or ()) + tuple(getattr(doc_info, "forms", ()) or ())
            doc_forms = {_normalize_form(f) for f in raw_forms if f}
            if want_form and want_form not in doc_forms:
                return False
        return True

    @classmethod
    def resolve(
        cls,
        question: str,
        corpus: CorpusMap,
        *,
        pinned_document: str | None = None,
        published_by: date | None = None,
        workspace_id: str | None = None,
        corpus_generation: str | None = None,
        explicit_form: str | None = None,
        allowed_documents: frozenset[str] | None = None,
        issuer_context: str | None = None,
    ) -> FilingScope:
        catalog = corpus.company_catalog
        matches = catalog.identify(question)
        entity: str | None = None
        if issuer_context and issuer_context.strip():
            ctx_clean = issuer_context.strip()
            ctx_entity = catalog.metadata_entity_id(ctx_clean)
            if not ctx_entity:
                ctx_hits = catalog.identify(ctx_clean)
                if len(ctx_hits) == 1:
                    ctx_entity = ctx_hits[0].entity_id
            if not ctx_entity:
                return cls(
                    "",
                    (),
                    published_by,
                    frozenset(),
                    workspace_id=workspace_id,
                    corpus_generation=corpus_generation,
                    pinned_document=pinned_document,
                    explicit_form=_normalize_form(explicit_form),
                    allowed_documents=allowed_documents,
                )
            if not matches:
                entity = ctx_entity
            elif len(matches) == 1 and (
                matches[0].entity_id == ctx_entity
                or normalize_entity(matches[0].canonical_name) == normalize_entity(ctx_clean)
            ):
                entity = matches[0].entity_id
            else:
                # Contradictory issuer mention vs workspace issuer_context -> fail closed
                return cls(
                    "",
                    (),
                    published_by,
                    frozenset(),
                    workspace_id=workspace_id,
                    corpus_generation=corpus_generation,
                    pinned_document=pinned_document,
                    explicit_form=_normalize_form(explicit_form),
                    allowed_documents=allowed_documents,
                )
        else:
            if len(matches) != 1:
                return cls(
                    "",
                    (),
                    published_by,
                    frozenset(),
                    workspace_id=workspace_id,
                    corpus_generation=corpus_generation,
                    pinned_document=pinned_document,
                    explicit_form=_normalize_form(explicit_form),
                    allowed_documents=allowed_documents,
                )
            entity = matches[0].entity_id
        docs = tuple(
            d.document_id
            for d in corpus.documents_for_company(entity)
            if cls._doc_matches_filters(
                d,
                entity=entity,
                pinned_document=pinned_document,
                published_by=published_by,
                explicit_form=explicit_form,
                allowed_documents=allowed_documents,
            )
        )
        return cls(
            entity=entity,
            documents=docs,
            published_by=published_by,
            aliases=frozenset(normalize_entity(x) for x in catalog.aliases_for(entity)),
            workspace_id=workspace_id,
            corpus_generation=corpus_generation,
            pinned_document=pinned_document,
            explicit_form=_normalize_form(explicit_form),
            allowed_documents=allowed_documents,
            entities=(entity,),
            documents_by_entity=((entity, docs),),
        )

    @classmethod
    def resolve_multi(
        cls,
        question: str,
        corpus: CorpusMap,
        *,
        expected_entities: Sequence[str] | None = None,
        pinned_document: str | None = None,
        published_by: date | None = None,
        workspace_id: str | None = None,
        corpus_generation: str | None = None,
        explicit_form: str | None = None,
        allowed_documents: frozenset[str] | None = None,
    ) -> FilingScope:
        """Resolve a multi-issuer hard allowlist with explicit per-entity document tracking."""
        catalog = corpus.company_catalog
        if expected_entities is not None:
            resolved_ents: list[str] = []
            for raw_ent in expected_entities:
                if not raw_ent:
                    continue
                found = catalog.identify(str(raw_ent))
                resolved_ents.append(found[0].entity_id if len(found) == 1 else str(raw_ent))
            ent_list = tuple(dict.fromkeys(resolved_ents))
        else:
            ent_list = tuple(dict.fromkeys(m.entity_id for m in catalog.identify(question)))
        if not ent_list:
            return cls(
                "",
                (),
                published_by,
                frozenset(),
                workspace_id=workspace_id,
                corpus_generation=corpus_generation,
                pinned_document=pinned_document,
                explicit_form=_normalize_form(explicit_form),
                allowed_documents=allowed_documents,
            )
        all_docs: list[str] = []
        by_ent: list[tuple[str, tuple[str, ...]]] = []
        aliases: set[str] = set()
        for ent in ent_list:
            docs = tuple(
                d.document_id
                for d in corpus.documents_for_company(ent)
                if cls._doc_matches_filters(
                    d,
                    entity=ent,
                    pinned_document=pinned_document,
                    published_by=published_by,
                    explicit_form=explicit_form,
                    allowed_documents=allowed_documents,
                )
            )
            by_ent.append((ent, docs))
            all_docs.extend(docs)
            aliases.update(normalize_entity(x) for x in catalog.aliases_for(ent))
        return cls(
            entity=ent_list[0] if len(ent_list) == 1 else "|".join(ent_list),
            documents=tuple(dict.fromkeys(all_docs)),
            published_by=published_by,
            aliases=frozenset(aliases),
            workspace_id=workspace_id,
            corpus_generation=corpus_generation,
            pinned_document=pinned_document,
            explicit_form=_normalize_form(explicit_form),
            allowed_documents=allowed_documents,
            entities=ent_list,
            documents_by_entity=tuple(by_ent),
        )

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
        if self.pinned_document is not None and document != self.pinned_document:
            return False
        if self.allowed_documents is not None and document not in self.allowed_documents:
            return False
        if self.workspace_id is not None and chunk.get("workspace_id") != self.workspace_id:
            return False
        if self.corpus_generation is not None and chunk.get("corpus_generation") != self.corpus_generation:
            return False
        if self.explicit_form is not None:
            chunk_form = _normalize_form(chunk.get("form") or chunk.get("doc_type"))
            if chunk_form != self.explicit_form:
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
        self.rejection_reasons: set[str] = set()
        self._indexed_metadata: dict[str, Mapping[str, Any]] = {}
        if not callable(getattr(retriever, "get_document_metadata", None)):
            for chunk in getattr(retriever, "chunks", ()):
                document = chunk.get("document_id") or chunk.get("doc_name")
                if document in scope.documents:
                    self._indexed_metadata.setdefault(document, chunk)

    def __getattr__(self, name):
        return getattr(self.retriever, name)

    @cached_property
    def chunks(self):
        """Expose only the request's filings to readers that scan physical pages."""
        fetch = getattr(self.retriever, "get_document_chunks", None)
        if not callable(fetch):
            return self.retriever.chunks
        docs = tuple(d for d in self.scope.documents if self._allowed_doc(d))
        if not docs:
            return ()
        return tuple(ch for ch in fetch(docs) if self.contains(ch))

    def _allowed_doc(self, document: str) -> bool:
        if document not in self.scope.documents:
            return False
        if self.scope.pinned_document is not None and document != self.scope.pinned_document:
            return False
        if self.scope.allowed_documents is not None and document not in self.scope.allowed_documents:
            return False
        if self.scope.workspace_id is not None or self.scope.corpus_generation is not None:
            if self._trusted_source_identity(document) is None:
                self.rejection_reasons.add("missing_scope_metadata")
                return False
        elif self.scope.published_by is not None or self.scope.explicit_form is not None:
            metadata = self._source_metadata(document)
            if not metadata or not self.scope.contains(metadata):
                return False
        return True

    def _source_metadata(self, document: str) -> Mapping[str, Any] | None:
        get = getattr(self.retriever, "get_document_metadata", None)
        return get(document) if callable(get) else self._indexed_metadata.get(document)

    def eligible_documents(self) -> tuple[str, ...]:
        return tuple(document for document in self.scope.documents if self._allowed_doc(document))

    def _trusted_source_identity(self, document: str) -> Mapping[str, Any] | None:
        """Source-store metadata must identify the exact bytes opened by document ID."""
        get_sha = getattr(self.retriever, "get_document_sha256", None)
        get_metadata = getattr(self.retriever, "get_scope_document_manifest", None)
        if not callable(get_metadata):
            get_metadata = getattr(self.retriever, "get_document_metadata", None)
        sha = get_sha(document) if callable(get_sha) else None
        metadata = get_metadata(document) if callable(get_metadata) else None
        if (not sha or not metadata or metadata.get("pdf_sha256") != sha
                or not self.scope.contains(metadata)):
            return None
        return metadata

    def contains(self, chunk: Mapping[str, Any]) -> bool:
        document = chunk.get("document_id") or chunk.get("doc_name")
        if not document or not self._allowed_doc(document):
            return False
        if self.scope.workspace_id is None and self.scope.corpus_generation is None:
            return self.scope.contains(chunk)
        metadata = self._trusted_source_identity(document)
        if metadata is None or chunk.get("pdf_sha256") != metadata["pdf_sha256"]:
            self.rejection_reasons.add("missing_scope_metadata")
            return False
        version = metadata.get("document_version")
        if chunk.get("document_version") != version:
            self.rejection_reasons.add("missing_scope_metadata")
            return False
        hydrated = dict(chunk)
        for field in ("workspace_id", "corpus_generation", "filing_date", "form"):
            if hydrated.get(field) is None and metadata.get(field) is not None:
                hydrated[field] = metadata[field]
        return self.scope.contains(hydrated)

    def get_document_sha256(self, document):
        get = getattr(self.retriever, "get_document_sha256", None)
        return get(document) if self._allowed_doc(document) and callable(get) else None

    def get_source_page(self, document, page_number):
        get = getattr(self.retriever, "get_source_page", None)
        return get(document, page_number) if self._allowed_doc(document) and callable(get) else None

    def has_issuer_balance_sheet(self, document, page_number, aliases):
        fn = getattr(self.retriever, "has_issuer_balance_sheet", None)
        return bool(self._allowed_doc(document) and callable(fn) and fn(document, page_number, aliases))

    def has_issuer_statement(self, document, page_number, aliases):
        fn = getattr(self.retriever, "has_issuer_statement", None)
        return bool(self._allowed_doc(document) and callable(fn) and fn(document, page_number, aliases))

    def get_item8_report_end(self, document, page_number, aliases):
        fn = getattr(self.retriever, "get_item8_report_end", None)
        return fn(document, page_number, aliases) if self._allowed_doc(document) and callable(fn) else None

    def get_page_chunks(self, document, page_number):
        get = getattr(self.retriever, "get_page_chunks", None)
        if not self._allowed_doc(document) or not callable(get):
            return []
        return [c for c in get(document, page_number) if self.contains(c)
                and (c.get("document_id") or c.get("doc_name")) == document and c.get("page_number") == page_number]

    def get_note_pages(self, document):
        get = getattr(self.retriever, "get_note_pages", None)
        return get(document) if self._allowed_doc(document) and callable(get) else ()

    def get_note_tables(self, document, page_number):
        get = getattr(self.retriever, "get_note_tables", None)
        return get(document, page_number) if self._allowed_doc(document) and callable(get) else ()

    def get_cover_recovery(self, document, page_number):
        get = getattr(self.retriever, "get_cover_recovery", None)
        return get(document, page_number) if self._allowed_doc(document) and callable(get) else None

    def get_document_metadata(self, document):
        if self.scope.workspace_id is not None or self.scope.corpus_generation is not None:
            return self._trusted_source_identity(document) if self._allowed_doc(document) else None
        data = self._source_metadata(document) if self._allowed_doc(document) else None
        return data if data and self.scope.contains(data) else None

    def retrieve(self, query, *, top_k, document_ids=None, **kwargs):
        base_docs = tuple(d for d in self.scope.documents if self._allowed_doc(d))
        docs = base_docs if document_ids is None else tuple(d for d in document_ids if d in base_docs)
        if not docs or not getattr(self.retriever, "supports_document_scope", False):
            return []
        # Multi-issuer per-side budget enforcement when >1 entity has documents
        if len(self.scope.entities) > 1:
            doc_map = dict(self.scope.documents_by_entity)
            active = tuple(ent for ent in self.scope.entities if any(d in docs for d in doc_map.get(ent, ())))
            if not active or top_k <= 0:
                return []
            base, extra = divmod(top_k, len(active))
            budgets = {ent: base + int(i < extra) for i, ent in enumerate(active)}
            merged: list[dict[str, Any]] = []
            for ent in active:
                ent_docs = tuple(d for d in doc_map.get(ent, ()) if d in docs)
                ent_k = budgets.get(ent, 0)
                if not ent_docs or ent_k <= 0:
                    continue
                ent_hits = [
                    c for c in self.retriever.retrieve(query, top_k=ent_k, document_ids=ent_docs, **kwargs)
                    if self.contains(c) and (c.get("document_id") or c.get("doc_name")) in ent_docs
                ][:ent_k]
                merged.extend(ent_hits)
            return merged[:top_k]
        return [c for c in self.retriever.retrieve(query, top_k=top_k, document_ids=docs, **kwargs)
                if self.contains(c) and (c.get("document_id") or c.get("doc_name")) in docs][:top_k]

    def retrieve_statement_candidates(self, document_ids, kind, *, top_k):
        docs = tuple(d for d in document_ids if self._allowed_doc(d))
        if not docs or not hasattr(self.retriever, "retrieve_statement_candidates"):
            return []
        return [c for c in self.retriever.retrieve_statement_candidates(docs, kind, top_k=top_k)
                if self.contains(c) and (c.get("document_id") or c.get("doc_name")) in docs][:top_k]
