"""Primary PostgreSQL 17 (+ pgvector) and fallback Local filing/chunk metadata backends.

Design invariants:
- Primary backend is PostgreSQL 17 (`METADATA_BACKEND=postgres`, `RETRIEVAL_BACKEND=postgres`).
- Raw PDF binaries remain immutable on disk/volume storage referenced by `local_pdf_path` + `content_sha256`.
- Preserves stable IDs, market, issuer, period, reporting scope, filing version/hash,
  publication cutoff (knowledge_as_of), and exact citation page/span/bbox provenance.
- Reversible offline/CI fallback via `METADATA_BACKEND=local` without deleting local files.
"""

from __future__ import annotations

import hashlib
import json
import os
from collections.abc import Iterable, Mapping, Sequence
from pathlib import Path
from typing import Any, Literal, Protocol
from urllib.parse import quote

from pydantic import BaseModel, ConfigDict, Field

from src.enterprise.postgres import PilotStore
from src.retrieval.canonical_json import canonical_json_bytes

Jsonb: Any
try:
    from psycopg.types.json import Jsonb as _PsycopgJsonb

    Jsonb = _PsycopgJsonb
except ModuleNotFoundError:  # Optional enterprise dependency
    Jsonb = None


class FilingMetadataRecord(BaseModel):
    """Canonical filing-level metadata shared by local and PostgreSQL stores."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    filing_id: str = Field(min_length=1)
    market: Literal["US_SEC", "VN_VAS"]
    provider: str = Field(min_length=1)
    issuer_id: str = Field(min_length=1)
    issuer_name: str = Field(min_length=1)
    ticker: str | None = None
    cik: str | None = None
    form_type: str | None = None
    fiscal_period: str | None = None
    period_start: str | None = None
    period_end: str | None = None
    reporting_scope: str = "consolidated"
    filing_version_id: str = Field(min_length=1)
    content_sha256: str = Field(min_length=1)
    published_on: str | None = None
    published_at_precision: str = "date"
    accounting_regime: str | None = None
    assurance_status: str | None = None
    currency: str | None = None
    pdf_pages: int | None = None
    local_pdf_path: str | None = None
    source_url: str | None = None
    metadata: dict[str, Any] = Field(default_factory=dict)


class ChunkMetadataRecord(BaseModel):
    """Canonical chunk/cell/span citation metadata (never stores dense vectors)."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    chunk_id: str = Field(min_length=1)
    filing_id: str = Field(min_length=1)
    market: Literal["US_SEC", "VN_VAS"]
    issuer_id: str = Field(min_length=1)
    fiscal_period: str | None = None
    reporting_scope: str = "consolidated"
    content_sha256: str = Field(min_length=1)
    source_kind: Literal["chunk", "table_cell", "narrative_span"] = "chunk"
    section: str | None = None
    section_path: str = ""
    page_0based: int | None = None
    page_1based: int | None = None
    span_start: int | None = None
    span_end: int | None = None
    bbox: tuple[float, float, float, float] | None = None
    table_id: str | None = None
    line_code: str | None = None
    row_label: str | None = None
    unit_label: str | None = None
    citation_locator: dict[str, Any] = Field(default_factory=dict)
    metadata: dict[str, Any] = Field(default_factory=dict)


class CitationProvenanceRecord(BaseModel):
    """Joined filing + chunk provenance record used for citation reopening parity checks."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    chunk_id: str
    filing_id: str
    market: Literal["US_SEC", "VN_VAS"]
    issuer_id: str
    issuer_name: str
    fiscal_period: str | None
    reporting_scope: str
    filing_version_id: str
    content_sha256: str
    published_on: str | None
    page_0based: int | None
    page_1based: int | None
    span_start: int | None
    span_end: int | None
    bbox: tuple[float, float, float, float] | None
    source_url: str | None
    local_pdf_path: str | None
    citation_locator: dict[str, Any] = Field(default_factory=dict)


class MetadataBackend(Protocol):
    backend_name: str

    def list_filings(
        self,
        *,
        market: str | None = None,
        issuer_id: str | None = None,
        fiscal_period: str | None = None,
        reporting_scope: str | None = None,
        published_by: str | None = None,
    ) -> list[FilingMetadataRecord]: ...

    def get_filing(self, filing_id: str) -> FilingMetadataRecord | None: ...

    def list_chunks(
        self,
        *,
        filing_id: str | None = None,
        market: str | None = None,
        page_1based: int | None = None,
    ) -> list[ChunkMetadataRecord]: ...

    def get_chunk(self, chunk_id: str) -> ChunkMetadataRecord | None: ...

    def get_citation_provenance(self, chunk_id: str) -> CitationProvenanceRecord | None: ...

    def counts(self) -> dict[str, Any]: ...


def _norm_iso_date(value: str | None) -> str | None:
    if not value:
        return None
    text = str(value).strip()
    return text[:10] if len(text) >= 10 else text


def _derive_sec_period(row: dict[str, Any]) -> str | None:
    fp = row.get("fiscal_period")
    if isinstance(fp, str) and fp.strip():
        return fp.strip()
    rps = row.get("reporting_periods")
    if isinstance(rps, list) and rps:
        years = sorted(str(x).strip() for x in rps if str(x).strip())
        if years:
            latest = years[-1]
            return latest if latest.upper().startswith(("FY", "Q")) else f"FY{latest}"
    return None


def _derive_vn_period(event: dict[str, Any]) -> str | None:
    pe = str(event.get("period_end") or "").strip()
    kind = str(event.get("document_kind") or "").casefold()
    year = pe[:4] if len(pe) >= 4 and pe[:4].isdigit() else None
    if not year:
        return None
    if "q1" in kind:
        return f"Q1 FY{year}"
    if "q2" in kind:
        return f"Q2 FY{year}"
    if "q3" in kind:
        return f"Q3 FY{year}"
    if "q4" in kind:
        return f"Q4 FY{year}"
    if "h1" in kind or "semi" in kind:
        return f"H1 FY{year}"
    return f"FY{year}"


def _stable_fallback_sha(seed: str) -> str:
    return hashlib.sha256(seed.encode("utf-8")).hexdigest()


def _parse_bbox(raw: Any) -> tuple[float, float, float, float] | None:
    if isinstance(raw, (list, tuple)) and len(raw) == 4:
        try:
            return (float(raw[0]), float(raw[1]), float(raw[2]), float(raw[3]))
        except (TypeError, ValueError):
            return None
    return None


def _vector_literal(vec: Sequence[float]) -> str:
    return "[" + ",".join(f"{float(v):.8g}" for v in vec) + "]"


def load_sec_texts_and_embeddings(
    sec_chunks_path: Path,
    *,
    embedded_chunks_path: Path | None = None,
) -> tuple[dict[str, str], dict[str, list[float]], str | None]:
    """Load chunk texts and optional 768-d embeddings from local SEC index artifacts (read-only)."""
    texts: dict[str, str] = {}
    if sec_chunks_path.is_file():
        with sec_chunks_path.open("r", encoding="utf-8") as fh:
            for line in fh:
                if not line.strip():
                    continue
                row = json.loads(line)
                cid = str(row.get("chunk_id") or "").strip()
                if cid:
                    texts[cid] = str(row.get("text") or "")

    emb_path = embedded_chunks_path
    if emb_path is None:
        sibling = sec_chunks_path.parent / "embedded_chunks.jsonl"
        if sibling.is_file():
            emb_path = sibling

    embeddings: dict[str, list[float]] = {}
    model_rev: str | None = None
    manifest_path = sec_chunks_path.parent / "embedding_manifest.json"
    if manifest_path.is_file():
        try:
            mf = json.loads(manifest_path.read_text(encoding="utf-8"))
            model_rev = (
                str(
                    mf.get("model_revision")
                    or mf.get("embedding_model_revision")
                    or mf.get("embedding_revision")
                    or ""
                ).strip()
                or None
            )
        except Exception:
            model_rev = None

    if emb_path is not None and emb_path.is_file():
        with emb_path.open("r", encoding="utf-8") as fh:
            for line in fh:
                if not line.strip():
                    continue
                row = json.loads(line)
                cid = str(row.get("chunk_id") or "").strip()
                vec = row.get("embedding")
                if cid and isinstance(vec, list) and vec:
                    embeddings[cid] = [float(x) for x in vec]
    return texts, embeddings, model_rev


def _load_sec_metadata_from_jsonl(
    sec_chunks_path: Path,
    *,
    manifest_hashes: dict[str, str] | None = None,
) -> tuple[list[FilingMetadataRecord], list[ChunkMetadataRecord]]:
    """Read SEC filing & chunk metadata from local JSONL without altering files or loading vectors."""
    if not sec_chunks_path.is_file():
        return [], []

    filings_by_id: dict[str, FilingMetadataRecord] = {}
    max_page_by_filing: dict[str, int] = {}
    chunks: list[ChunkMetadataRecord] = []
    seen_chunks: set[str] = set()
    hash_map = manifest_hashes or {}

    with sec_chunks_path.open("r", encoding="utf-8") as fh:
        for line in fh:
            if not line.strip():
                continue
            row = json.loads(line)
            filing_id = str(row.get("document_id") or row.get("doc_name") or "").strip()
            chunk_id = str(row.get("chunk_id") or "").strip()
            if not filing_id or not chunk_id or chunk_id in seen_chunks:
                continue
            seen_chunks.add(chunk_id)

            page_0 = row.get("page_number")
            page_0_int = int(page_0) if isinstance(page_0, int) and not isinstance(page_0, bool) else None
            page_1_int = (page_0_int + 1) if page_0_int is not None else None
            if page_1_int is not None:
                max_page_by_filing[filing_id] = max(max_page_by_filing.get(filing_id, 0), page_1_int)

            issuer_name = str(row.get("company") or filing_id).strip()
            ticker = str(row.get("ticker")).strip() if row.get("ticker") else None
            cik = str(row.get("cik")).strip() if row.get("cik") else None
            issuer_id = f"US:{(ticker or cik or issuer_name).upper()}"
            period = _derive_sec_period(row)
            scope = str(row.get("reporting_scope") or row.get("scope") or "consolidated").strip()
            accession = str(row.get("accession_number") or "").strip()
            version_id = accession or f"SEC_DOC:{filing_id}"
            content_sha = str(
                row.get("pdf_sha256")
                or row.get("content_sha256")
                or hash_map.get(filing_id)
                or _stable_fallback_sha(f"US_SEC|{filing_id}|{version_id}")
            )
            published_on = _norm_iso_date(row.get("filing_date") or row.get("published_on"))
            source_url = str(row.get("source_url")).strip() if row.get("source_url") else None
            local_pdf_path = str(row.get("pdf_path") or row.get("local_pdf_path") or "").strip() or None

            if filing_id not in filings_by_id:
                filings_by_id[filing_id] = FilingMetadataRecord(
                    filing_id=filing_id,
                    market="US_SEC",
                    provider="sec_edgar",
                    issuer_id=issuer_id,
                    issuer_name=issuer_name,
                    ticker=ticker,
                    cik=cik,
                    form_type=str(row.get("doc_type") or row.get("form_type") or "").strip() or None,
                    fiscal_period=period,
                    period_start=None,
                    period_end=str(row.get("period_end")).strip() if row.get("period_end") else None,
                    reporting_scope=scope,
                    filing_version_id=version_id,
                    content_sha256=content_sha,
                    published_on=published_on,
                    published_at_precision="date" if published_on else "unknown",
                    accounting_regime="US-GAAP",
                    assurance_status="sec_filed",
                    currency="USD",
                    pdf_pages=None,
                    local_pdf_path=local_pdf_path,
                    source_url=source_url,
                    metadata={
                        "dataset_id": row.get("dataset_id"),
                        "reporting_periods": row.get("reporting_periods") or [],
                        "accession_number": accession or None,
                    },
                )

            span = row.get("page_text_span")
            span_start = row.get("span_start")
            span_end = row.get("span_end")
            if isinstance(span, (list, tuple)) and len(span) == 2:
                span_start, span_end = int(span[0]), int(span[1])
            section = str(row.get("section") or "").strip() or None
            section_path = str(row.get("section_path") or section or "").strip()
            table_id = str(row.get("table_id")).strip() if row.get("table_id") else None
            source_kind: Literal["chunk", "table_cell", "narrative_span"] = (
                "table_cell" if table_id or (section and "table" in section.casefold()) else "chunk"
            )
            chunks.append(
                ChunkMetadataRecord(
                    chunk_id=chunk_id,
                    filing_id=filing_id,
                    market="US_SEC",
                    issuer_id=issuer_id,
                    fiscal_period=period,
                    reporting_scope=scope,
                    content_sha256=content_sha,
                    source_kind=source_kind,
                    section=section,
                    section_path=section_path,
                    page_0based=page_0_int,
                    page_1based=page_1_int,
                    span_start=int(span_start) if isinstance(span_start, int) else None,
                    span_end=int(span_end) if isinstance(span_end, int) else None,
                    bbox=None,
                    table_id=table_id,
                    line_code=None,
                    row_label=str(row.get("row_label")).strip() if row.get("row_label") else None,
                    unit_label=str(row.get("unit")).strip() if row.get("unit") else None,
                    citation_locator={
                        "document_id": filing_id,
                        "page_0based": page_0_int,
                        "page_1based": page_1_int,
                        "span_start": int(span_start) if isinstance(span_start, int) else None,
                        "span_end": int(span_end) if isinstance(span_end, int) else None,
                        "content_sha256": content_sha,
                        "source_url": source_url,
                    },
                    metadata={
                        "chunk_index": row.get("chunk_index"),
                        "token_count": row.get("token_count"),
                        "metadata_conflicts": row.get("metadata_conflicts") or [],
                    },
                )
            )

    filings = [
        rec.model_copy(update={"pdf_pages": max_page_by_filing.get(rec.filing_id)})
        for rec in sorted(filings_by_id.values(), key=lambda r: r.filing_id)
    ]
    chunks.sort(key=lambda c: c.chunk_id)
    return filings, chunks


def _load_vn_metadata_from_cache(
    vn_cache_dir: Path, *, source_ids: set[str] | None = None, public_only: bool = False,
) -> tuple[list[FilingMetadataRecord], list[ChunkMetadataRecord]]:
    """Read VN filing & extracted cell/span metadata from `.local/vn-pilot` without modifying files."""
    reg_path = vn_cache_dir / "registry.json"
    if not reg_path.is_file():
        return [], []
    reg = json.loads(reg_path.read_text(encoding="utf-8"))
    events_raw = reg.get("events") or []
    versions_raw = reg.get("versions") or []
    events_list = list(events_raw.values()) if isinstance(events_raw, dict) else list(events_raw)
    versions_list = list(versions_raw.values()) if isinstance(versions_raw, dict) else list(versions_raw)
    events_by_id = {str(e["event_id"]): e for e in events_list if isinstance(e, dict) and e.get("event_id")}

    filings: list[FilingMetadataRecord] = []
    sha_to_filing: dict[str, FilingMetadataRecord] = {}
    for ver in versions_list:
        if not isinstance(ver, dict):
            continue
        source_id = str(ver.get("source_id") or "").strip()
        if not source_id:
            continue
        ev = events_by_id.get(str(ver.get("event_id") or ""), {})
        if source_ids is not None and source_id not in source_ids:
            continue
        if public_only and (not ev or ev.get("owner_workspace") or ev.get("source_type") == "user_upload"):
            continue
        issuer = str(ver.get("issuer") or ev.get("issuer") or source_id).strip()
        issuer_id = str(ev.get("entity_id") or f"VN:{issuer.upper()}").strip()
        scope = str(ev.get("scope") or "consolidated").strip()
        published_on = _norm_iso_date(ev.get("published_on_vn"))
        content_sha = str(ver.get("content_sha256") or _stable_fallback_sha(f"VN_VAS|{source_id}")).strip()
        rec = FilingMetadataRecord(
            filing_id=source_id,
            market="VN_VAS",
            provider=str(ev.get("source_type") or "official_ir").strip(),
            issuer_id=issuer_id,
            issuer_name=issuer,
            ticker=issuer.upper(),
            cik=None,
            form_type=str(ev.get("document_kind") or "").strip() or None,
            fiscal_period=_derive_vn_period(ev),
            period_start=str(ev.get("period_start")).strip() if ev.get("period_start") else None,
            period_end=str(ev.get("period_end")).strip() if ev.get("period_end") else None,
            reporting_scope=scope,
            filing_version_id=str(ver.get("version_id") or f"VN_DOC:{source_id}").strip(),
            content_sha256=content_sha,
            published_on=published_on,
            published_at_precision=str(ev.get("published_at_precision") or "date"),
            accounting_regime=str(ver.get("accounting_regime") or "VAS-TT200").strip(),
            assurance_status=str(ver.get("assurance_status") or "").strip() or None,
            currency="VND",
            pdf_pages=int(ver["pdf_pages"]) if isinstance(ver.get("pdf_pages"), int) else None,
            local_pdf_path=str(ver.get("local_path") or "").strip() or None,
            source_url=str(ver.get("pdf_url") or ev.get("announcement_url") or "").strip() or None,
            metadata={
                "event_id": ver.get("event_id"),
                "venue_at_period_end": ev.get("venue_at_period_end"),
                "filename": ev.get("filename"),
                "signed_on": ev.get("signed_on"),
                "previous_version_id": ver.get("previous_version_id"),
                "relation_type": ver.get("relation_type"),
                "parser_version": ver.get("parser_version"),
                "byte_count": ver.get("byte_count"),
            },
        )
        filings.append(rec)
        sha_to_filing[content_sha] = rec

    chunks: list[ChunkMetadataRecord] = []
    seen_chunks: set[str] = set()
    extracted_dir = vn_cache_dir / "extracted"
    if extracted_dir.is_dir():
        for ex_file in sorted(extracted_dir.glob("*.json")):
            try:
                payload = json.loads(ex_file.read_text(encoding="utf-8"))
            except Exception:
                continue
            doc_sha = str(payload.get("content_sha256") or "").strip()
            filing = sha_to_filing.get(doc_sha)
            if filing is None:
                continue
            for cell in payload.get("cells") or []:
                if not isinstance(cell, dict):
                    continue
                rec_id = str(cell.get("record_id") or "").strip()
                if not rec_id or rec_id in seen_chunks:
                    continue
                seen_chunks.add(rec_id)
                bbox = _parse_bbox(cell.get("bbox"))
                p0 = cell.get("page_index0")
                p1 = cell.get("page_1based")
                p0_int = int(p0) if isinstance(p0, int) and not isinstance(p0, bool) else (int(p1) - 1 if isinstance(p1, int) else None)
                p1_int = int(p1) if isinstance(p1, int) and not isinstance(p1, bool) else (p0_int + 1 if p0_int is not None else None)
                stmt_kind = str(cell.get("statement_kind") or "").strip() or None
                src_kind: Literal["chunk", "table_cell", "narrative_span"] = (
                    "narrative_span" if stmt_kind in {"NARRATIVE", "AUDIT_OPINION"} else "table_cell"
                )
                chunks.append(
                    ChunkMetadataRecord(
                        chunk_id=rec_id,
                        filing_id=filing.filing_id,
                        market="VN_VAS",
                        issuer_id=filing.issuer_id,
                        fiscal_period=str(cell.get("period_label") or filing.fiscal_period or "").strip() or None,
                        reporting_scope=str(cell.get("scope") or filing.reporting_scope).strip(),
                        content_sha256=doc_sha,
                        source_kind=src_kind,
                        section=stmt_kind,
                        section_path=f"{stmt_kind or ''}/{cell.get('line_code') or ''}".strip("/"),
                        page_0based=p0_int,
                        page_1based=p1_int,
                        span_start=None,
                        span_end=None,
                        bbox=bbox,
                        table_id=stmt_kind,
                        line_code=str(cell.get("line_code")).strip() if cell.get("line_code") else None,
                        row_label=str(cell.get("row_label")).strip() if cell.get("row_label") else None,
                        unit_label=str(cell.get("unit_label")).strip() if cell.get("unit_label") else None,
                        citation_locator={
                            "source_id": filing.filing_id,
                            "content_sha256": doc_sha,
                            "page_index0": p0_int,
                            "page_1based": p1_int,
                            "bbox": list(bbox) if bbox is not None else None,
                            "statement_kind": stmt_kind,
                            "line_code": cell.get("line_code"),
                            "table_row": cell.get("table_row"),
                            "table_col": cell.get("table_col"),
                            "extraction_method": cell.get("extraction_method"),
                        },
                        metadata={
                            "raw_text": cell.get("raw_text"),
                            "decimal_value": cell.get("decimal_value"),
                            "unit_multiplier": cell.get("unit_multiplier"),
                            "period_kind": cell.get("period_kind"),
                            "period_end": cell.get("period_end"),
                            "verification_status": cell.get("verification_status"),
                            "confidence": cell.get("confidence"),
                            "checks": cell.get("checks") or [],
                        },
                    )
                )

    filings.sort(key=lambda r: r.filing_id)
    chunks.sort(key=lambda c: c.chunk_id)
    return filings, chunks


class LocalMetadataStore:
    """Read-only metadata store over existing local SEC JSONL and VN pilot cache files."""

    backend_name = "local"

    def __init__(
        self,
        *,
        filings: Sequence[FilingMetadataRecord] = (),
        chunks: Sequence[ChunkMetadataRecord] = (),
    ) -> None:
        self._filings: dict[str, FilingMetadataRecord] = {f.filing_id: f for f in filings}
        self._chunks: dict[str, ChunkMetadataRecord] = {c.chunk_id: c for c in chunks}

    @classmethod
    def from_local_paths(
        cls,
        *,
        sec_chunks_paths: Sequence[Path] = (),
        vn_cache_dir: Path | None = None,
        sec_manifest_hashes: dict[str, str] | None = None,
    ) -> "LocalMetadataStore":
        all_filings: dict[str, FilingMetadataRecord] = {}
        all_chunks: dict[str, ChunkMetadataRecord] = {}
        for sec_path in sec_chunks_paths:
            fs, cs = _load_sec_metadata_from_jsonl(sec_path, manifest_hashes=sec_manifest_hashes)
            for f in fs:
                all_filings.setdefault(f.filing_id, f)
            for c in cs:
                all_chunks.setdefault(c.chunk_id, c)
        if vn_cache_dir is not None:
            fs, cs = _load_vn_metadata_from_cache(vn_cache_dir)
            for f in fs:
                all_filings[f.filing_id] = f
            for c in cs:
                all_chunks[c.chunk_id] = c
        return cls(
            filings=sorted(all_filings.values(), key=lambda r: r.filing_id),
            chunks=sorted(all_chunks.values(), key=lambda c: c.chunk_id),
        )

    def list_filings(
        self,
        *,
        market: str | None = None,
        issuer_id: str | None = None,
        fiscal_period: str | None = None,
        reporting_scope: str | None = None,
        published_by: str | None = None,
    ) -> list[FilingMetadataRecord]:
        cutoff = _norm_iso_date(published_by)
        out: list[FilingMetadataRecord] = []
        for rec in self._filings.values():
            if market and rec.market != market:
                continue
            if issuer_id and rec.issuer_id != issuer_id:
                continue
            if fiscal_period and rec.fiscal_period != fiscal_period:
                continue
            if reporting_scope and rec.reporting_scope != reporting_scope:
                continue
            if cutoff is not None:
                if not rec.published_on or rec.published_on > cutoff:
                    continue
            out.append(rec)
        out.sort(key=lambda r: r.filing_id)
        return out

    def get_filing(self, filing_id: str) -> FilingMetadataRecord | None:
        return self._filings.get(filing_id)

    def list_chunks(
        self,
        *,
        filing_id: str | None = None,
        market: str | None = None,
        page_1based: int | None = None,
    ) -> list[ChunkMetadataRecord]:
        out: list[ChunkMetadataRecord] = []
        for c in self._chunks.values():
            if filing_id and c.filing_id != filing_id:
                continue
            if market and c.market != market:
                continue
            if page_1based is not None and c.page_1based != page_1based:
                continue
            out.append(c)
        out.sort(key=lambda c: c.chunk_id)
        return out

    def get_chunk(self, chunk_id: str) -> ChunkMetadataRecord | None:
        return self._chunks.get(chunk_id)

    def get_citation_provenance(self, chunk_id: str) -> CitationProvenanceRecord | None:
        chunk = self._chunks.get(chunk_id)
        if chunk is None:
            return None
        filing = self._filings.get(chunk.filing_id)
        if filing is None:
            return None
        return CitationProvenanceRecord(
            chunk_id=chunk.chunk_id,
            filing_id=filing.filing_id,
            market=filing.market,
            issuer_id=filing.issuer_id,
            issuer_name=filing.issuer_name,
            fiscal_period=chunk.fiscal_period or filing.fiscal_period,
            reporting_scope=chunk.reporting_scope or filing.reporting_scope,
            filing_version_id=filing.filing_version_id,
            content_sha256=chunk.content_sha256,
            published_on=filing.published_on,
            page_0based=chunk.page_0based,
            page_1based=chunk.page_1based,
            span_start=chunk.span_start,
            span_end=chunk.span_end,
            bbox=chunk.bbox,
            source_url=filing.source_url,
            local_pdf_path=filing.local_pdf_path,
            citation_locator=dict(chunk.citation_locator),
        )

    def counts(self) -> dict[str, Any]:
        filings_by_market: dict[str, int] = {}
        chunks_by_market: dict[str, int] = {}
        for f in self._filings.values():
            filings_by_market[f.market] = filings_by_market.get(f.market, 0) + 1
        for c in self._chunks.values():
            chunks_by_market[c.market] = chunks_by_market.get(c.market, 0) + 1
        return {
            "filings_total": len(self._filings),
            "chunks_total": len(self._chunks),
            "filings_by_market": dict(sorted(filings_by_market.items())),
            "chunks_by_market": dict(sorted(chunks_by_market.items())),
        }


class PostgresMetadataStore:
    """Opt-in PostgreSQL 17 filing & chunk metadata backend reusing PilotStore migrations."""

    backend_name = "postgres"

    def __init__(self, dsn: str, *, workspace: str = "metadata") -> None:
        self.dsn = dsn
        self.workspace = workspace
        self._pilot = PilotStore(dsn)

    def migrate(self) -> None:
        self._pilot.migrate(self.workspace)

    def _conn(self) -> Any:
        return self._pilot.connection()

    def load_vn_extraction(self, cache_key: str) -> dict[str, Any] | None:
        with self._conn() as db:
            row = db.execute(
                "SELECT payload FROM vn_extraction_cache WHERE cache_key = %s", (cache_key,),
            ).fetchone()
        return row["payload"] if row else None

    def save_vn_extractions(self, records: Sequence[dict[str, Any]]) -> None:
        if not records:
            return
        with self._conn() as db, db.cursor() as cur:
            cur.executemany(
                """INSERT INTO vn_extraction_cache(cache_key, content_sha256, payload)
                   VALUES (%s, %s, %s)
                   ON CONFLICT(cache_key) DO UPDATE SET payload=EXCLUDED.payload, updated_at=now()
                   WHERE vn_extraction_cache.payload IS DISTINCT FROM EXCLUDED.payload""",
                [(r["cache_key"], r["content_sha256"], Jsonb(r)) for r in records],
            )

    def has_pgvector(self) -> bool:
        with self._conn() as db:
            row = db.execute(
                "SELECT EXISTS(SELECT 1 FROM pg_extension WHERE extname = 'vector') AS ok"
            ).fetchone()
        return bool(row and row["ok"])

    def upsert_chunks_with_text_and_embeddings(
        self,
        chunks: Iterable[ChunkMetadataRecord],
        *,
        texts_by_chunk_id: Mapping[str, str] | None = None,
        embeddings_by_chunk_id: Mapping[str, Sequence[float]] | None = None,
        embedding_model_revision: str | None = None,
        batch_size: int = 250,
    ) -> dict[str, int]:
        """Idempotently upsert chunk metadata + chunk_text (FTS GIN) + pgvector embeddings."""
        if Jsonb is None:
            raise ModuleNotFoundError("psycopg is required for PostgresMetadataStore.")
        text_map = texts_by_chunk_id or {}
        emb_map = embeddings_by_chunk_id or {}
        pgvec_enabled = self.has_pgvector()

        sql_with_vec = """
            INSERT INTO chunk_metadata (
                chunk_id, filing_id, market, issuer_id, fiscal_period, reporting_scope,
                content_sha256, source_kind, section, section_path,
                page_0based, page_1based, span_start, span_end, bbox_json,
                table_id, line_code, row_label, unit_label,
                citation_locator_json, metadata_json,
                chunk_text, embedding_model_revision, embedding_dim, embedding_json, embedding,
                updated_at
            ) VALUES (
                %s, %s, %s, %s, %s, %s,
                %s, %s, %s, %s,
                %s, %s, %s, %s, %s,
                %s, %s, %s, %s,
                %s, %s,
                %s, %s, %s, %s, %s::vector,
                NOW()
            )
            ON CONFLICT (chunk_id) DO UPDATE SET
                filing_id = EXCLUDED.filing_id,
                market = EXCLUDED.market,
                issuer_id = EXCLUDED.issuer_id,
                fiscal_period = EXCLUDED.fiscal_period,
                reporting_scope = EXCLUDED.reporting_scope,
                content_sha256 = EXCLUDED.content_sha256,
                source_kind = EXCLUDED.source_kind,
                section = EXCLUDED.section,
                section_path = EXCLUDED.section_path,
                page_0based = EXCLUDED.page_0based,
                page_1based = EXCLUDED.page_1based,
                span_start = EXCLUDED.span_start,
                span_end = EXCLUDED.span_end,
                bbox_json = EXCLUDED.bbox_json,
                table_id = EXCLUDED.table_id,
                line_code = EXCLUDED.line_code,
                row_label = EXCLUDED.row_label,
                unit_label = EXCLUDED.unit_label,
                citation_locator_json = EXCLUDED.citation_locator_json,
                metadata_json = EXCLUDED.metadata_json,
                chunk_text = EXCLUDED.chunk_text,
                embedding_model_revision = EXCLUDED.embedding_model_revision,
                embedding_dim = EXCLUDED.embedding_dim,
                embedding_json = EXCLUDED.embedding_json,
                embedding = EXCLUDED.embedding,
                updated_at = NOW()
        """
        sql_no_vec = """
            INSERT INTO chunk_metadata (
                chunk_id, filing_id, market, issuer_id, fiscal_period, reporting_scope,
                content_sha256, source_kind, section, section_path,
                page_0based, page_1based, span_start, span_end, bbox_json,
                table_id, line_code, row_label, unit_label,
                citation_locator_json, metadata_json,
                chunk_text, embedding_model_revision, embedding_dim, embedding_json,
                updated_at
            ) VALUES (
                %s, %s, %s, %s, %s, %s,
                %s, %s, %s, %s,
                %s, %s, %s, %s, %s,
                %s, %s, %s, %s,
                %s, %s,
                %s, %s, %s, %s,
                NOW()
            )
            ON CONFLICT (chunk_id) DO UPDATE SET
                filing_id = EXCLUDED.filing_id,
                market = EXCLUDED.market,
                issuer_id = EXCLUDED.issuer_id,
                fiscal_period = EXCLUDED.fiscal_period,
                reporting_scope = EXCLUDED.reporting_scope,
                content_sha256 = EXCLUDED.content_sha256,
                source_kind = EXCLUDED.source_kind,
                section = EXCLUDED.section,
                section_path = EXCLUDED.section_path,
                page_0based = EXCLUDED.page_0based,
                page_1based = EXCLUDED.page_1based,
                span_start = EXCLUDED.span_start,
                span_end = EXCLUDED.span_end,
                bbox_json = EXCLUDED.bbox_json,
                table_id = EXCLUDED.table_id,
                line_code = EXCLUDED.line_code,
                row_label = EXCLUDED.row_label,
                unit_label = EXCLUDED.unit_label,
                citation_locator_json = EXCLUDED.citation_locator_json,
                metadata_json = EXCLUDED.metadata_json,
                chunk_text = EXCLUDED.chunk_text,
                embedding_model_revision = EXCLUDED.embedding_model_revision,
                embedding_dim = EXCLUDED.embedding_dim,
                embedding_json = EXCLUDED.embedding_json,
                updated_at = NOW()
        """

        total = 0
        embedded_count = 0
        pgvector_rows = 0
        batch: list[tuple[Any, ...]] = []
        with self._pilot.connection() as db:
            with db.cursor() as cur:
                for c in chunks:
                    fallback_txt = " ".join(
                        str(x) for x in (c.row_label, c.metadata.get("raw_text"), c.unit_label) if x
                    )
                    txt = text_map.get(c.chunk_id, fallback_txt)
                    vec = emb_map.get(c.chunk_id)
                    vec_list = [float(x) for x in vec] if vec is not None and len(vec) > 0 else None
                    dim = len(vec_list) if vec_list is not None else None
                    if vec_list is not None:
                        embedded_count += 1
                    vec_lit = _vector_literal(vec_list) if (pgvec_enabled and vec_list is not None and dim == 768) else None
                    if vec_lit is not None:
                        pgvector_rows += 1
                    base_tuple = (
                        c.chunk_id,
                        c.filing_id,
                        c.market,
                        c.issuer_id,
                        c.fiscal_period,
                        c.reporting_scope,
                        c.content_sha256,
                        c.source_kind,
                        c.section,
                        c.section_path,
                        c.page_0based,
                        c.page_1based,
                        c.span_start,
                        c.span_end,
                        Jsonb(list(c.bbox)) if c.bbox is not None else None,
                        c.table_id,
                        c.line_code,
                        c.row_label,
                        c.unit_label,
                        Jsonb(c.citation_locator),
                        Jsonb(c.metadata),
                        txt,
                        embedding_model_revision if vec_list is not None else None,
                        dim,
                        Jsonb(vec_list) if vec_list is not None else None,
                    )
                    batch.append((*base_tuple, vec_lit) if pgvec_enabled else base_tuple)
                    if len(batch) >= batch_size:
                        cur.executemany(sql_with_vec if pgvec_enabled else sql_no_vec, batch)
                        total += len(batch)
                        batch.clear()
                if batch:
                    cur.executemany(sql_with_vec if pgvec_enabled else sql_no_vec, batch)
                    total += len(batch)
        return {
            "chunks_upserted": total,
            "chunks_with_embeddings": embedded_count,
            "pgvector_indexed_rows": pgvector_rows,
            "pgvector_enabled": int(pgvec_enabled),
        }

    def upsert_filings(self, filings: Iterable[FilingMetadataRecord]) -> int:
        if Jsonb is None:
            raise ModuleNotFoundError("psycopg is required for PostgresMetadataStore.")
        count = 0
        sql = """
            INSERT INTO filing_metadata (
                filing_id, market, provider, issuer_id, issuer_name, ticker, cik,
                form_type, fiscal_period, period_start, period_end, reporting_scope,
                filing_version_id, content_sha256, published_on, published_at_precision,
                accounting_regime, assurance_status, currency, pdf_pages,
                local_pdf_path, source_url, metadata_json, updated_at
            ) VALUES (
                %s, %s, %s, %s, %s, %s, %s,
                %s, %s, %s, %s, %s,
                %s, %s, %s, %s,
                %s, %s, %s, %s,
                %s, %s, %s, NOW()
            )
            ON CONFLICT (filing_id) DO UPDATE SET
                market = EXCLUDED.market,
                provider = EXCLUDED.provider,
                issuer_id = EXCLUDED.issuer_id,
                issuer_name = EXCLUDED.issuer_name,
                ticker = EXCLUDED.ticker,
                cik = EXCLUDED.cik,
                form_type = EXCLUDED.form_type,
                fiscal_period = EXCLUDED.fiscal_period,
                period_start = EXCLUDED.period_start,
                period_end = EXCLUDED.period_end,
                reporting_scope = EXCLUDED.reporting_scope,
                filing_version_id = EXCLUDED.filing_version_id,
                content_sha256 = EXCLUDED.content_sha256,
                published_on = EXCLUDED.published_on,
                published_at_precision = EXCLUDED.published_at_precision,
                accounting_regime = EXCLUDED.accounting_regime,
                assurance_status = EXCLUDED.assurance_status,
                currency = EXCLUDED.currency,
                pdf_pages = EXCLUDED.pdf_pages,
                local_pdf_path = EXCLUDED.local_pdf_path,
                source_url = EXCLUDED.source_url,
                metadata_json = EXCLUDED.metadata_json,
                updated_at = NOW()
        """
        rows = [
            (
                f.filing_id,
                f.market,
                f.provider,
                f.issuer_id,
                f.issuer_name,
                f.ticker,
                f.cik,
                f.form_type,
                f.fiscal_period,
                f.period_start,
                f.period_end,
                f.reporting_scope,
                f.filing_version_id,
                f.content_sha256,
                f.published_on,
                f.published_at_precision,
                f.accounting_regime,
                f.assurance_status,
                f.currency,
                f.pdf_pages,
                f.local_pdf_path,
                f.source_url,
                Jsonb(f.metadata),
            )
            for f in filings
        ]
        if not rows:
            return 0
        with self._pilot.connection() as db:
            with db.cursor() as cur:
                cur.executemany(sql, rows)
            count = len(rows)
        return count

    def upsert_chunks(self, chunks: Iterable[ChunkMetadataRecord], *, batch_size: int = 500) -> int:
        if Jsonb is None:
            raise ModuleNotFoundError("psycopg is required for PostgresMetadataStore.")
        sql = """
            INSERT INTO chunk_metadata (
                chunk_id, filing_id, market, issuer_id, fiscal_period, reporting_scope,
                content_sha256, source_kind, section, section_path,
                page_0based, page_1based, span_start, span_end, bbox_json,
                table_id, line_code, row_label, unit_label,
                citation_locator_json, metadata_json, updated_at
            ) VALUES (
                %s, %s, %s, %s, %s, %s,
                %s, %s, %s, %s,
                %s, %s, %s, %s, %s,
                %s, %s, %s, %s,
                %s, %s, NOW()
            )
            ON CONFLICT (chunk_id) DO UPDATE SET
                filing_id = EXCLUDED.filing_id,
                market = EXCLUDED.market,
                issuer_id = EXCLUDED.issuer_id,
                fiscal_period = EXCLUDED.fiscal_period,
                reporting_scope = EXCLUDED.reporting_scope,
                content_sha256 = EXCLUDED.content_sha256,
                source_kind = EXCLUDED.source_kind,
                section = EXCLUDED.section,
                section_path = EXCLUDED.section_path,
                page_0based = EXCLUDED.page_0based,
                page_1based = EXCLUDED.page_1based,
                span_start = EXCLUDED.span_start,
                span_end = EXCLUDED.span_end,
                bbox_json = EXCLUDED.bbox_json,
                table_id = EXCLUDED.table_id,
                line_code = EXCLUDED.line_code,
                row_label = EXCLUDED.row_label,
                unit_label = EXCLUDED.unit_label,
                citation_locator_json = EXCLUDED.citation_locator_json,
                metadata_json = EXCLUDED.metadata_json,
                updated_at = NOW()
        """
        total = 0
        batch: list[tuple[Any, ...]] = []
        with self._pilot.connection() as db:
            with db.cursor() as cur:
                for c in chunks:
                    batch.append(
                        (
                            c.chunk_id,
                            c.filing_id,
                            c.market,
                            c.issuer_id,
                            c.fiscal_period,
                            c.reporting_scope,
                            c.content_sha256,
                            c.source_kind,
                            c.section,
                            c.section_path,
                            c.page_0based,
                            c.page_1based,
                            c.span_start,
                            c.span_end,
                            Jsonb(list(c.bbox)) if c.bbox is not None else None,
                            c.table_id,
                            c.line_code,
                            c.row_label,
                            c.unit_label,
                            Jsonb(c.citation_locator),
                            Jsonb(c.metadata),
                        )
                    )
                    if len(batch) >= batch_size:
                        cur.executemany(sql, batch)
                        total += len(batch)
                        batch.clear()
                if batch:
                    cur.executemany(sql, batch)
                    total += len(batch)
        return total

    @staticmethod
    def _row_to_filing(row: dict[str, Any]) -> FilingMetadataRecord:
        return FilingMetadataRecord(
            filing_id=row["filing_id"],
            market=row["market"],
            provider=row["provider"],
            issuer_id=row["issuer_id"],
            issuer_name=row["issuer_name"],
            ticker=row["ticker"],
            cik=row["cik"],
            form_type=row["form_type"],
            fiscal_period=row["fiscal_period"],
            period_start=row["period_start"],
            period_end=row["period_end"],
            reporting_scope=row["reporting_scope"],
            filing_version_id=row["filing_version_id"],
            content_sha256=row["content_sha256"],
            published_on=row["published_on"],
            published_at_precision=row["published_at_precision"],
            accounting_regime=row["accounting_regime"],
            assurance_status=row["assurance_status"],
            currency=row["currency"],
            pdf_pages=row["pdf_pages"],
            local_pdf_path=row["local_pdf_path"],
            source_url=row["source_url"],
            metadata=dict(row.get("metadata_json") or {}),
        )

    @staticmethod
    def _row_to_chunk(row: dict[str, Any]) -> ChunkMetadataRecord:
        return ChunkMetadataRecord(
            chunk_id=row["chunk_id"],
            filing_id=row["filing_id"],
            market=row["market"],
            issuer_id=row["issuer_id"],
            fiscal_period=row["fiscal_period"],
            reporting_scope=row["reporting_scope"],
            content_sha256=row["content_sha256"],
            source_kind=row["source_kind"],
            section=row["section"],
            section_path=row["section_path"],
            page_0based=row["page_0based"],
            page_1based=row["page_1based"],
            span_start=row["span_start"],
            span_end=row["span_end"],
            bbox=_parse_bbox(row.get("bbox_json")),
            table_id=row["table_id"],
            line_code=row["line_code"],
            row_label=row["row_label"],
            unit_label=row["unit_label"],
            citation_locator=dict(row.get("citation_locator_json") or {}),
            metadata=dict(row.get("metadata_json") or {}),
        )

    def list_filings(
        self,
        *,
        market: str | None = None,
        issuer_id: str | None = None,
        fiscal_period: str | None = None,
        reporting_scope: str | None = None,
        published_by: str | None = None,
    ) -> list[FilingMetadataRecord]:
        clauses: list[str] = []
        params: list[Any] = []
        if market:
            clauses.append("market = %s")
            params.append(market)
        if issuer_id:
            clauses.append("issuer_id = %s")
            params.append(issuer_id)
        if fiscal_period:
            clauses.append("fiscal_period = %s")
            params.append(fiscal_period)
        if reporting_scope:
            clauses.append("reporting_scope = %s")
            params.append(reporting_scope)
        cutoff = _norm_iso_date(published_by)
        if cutoff is not None:
            clauses.append("published_on IS NOT NULL AND published_on <= %s")
            params.append(cutoff)
        where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        with self._conn() as db:
            rows = db.execute(
                f"SELECT * FROM filing_metadata {where} ORDER BY filing_id ASC",
                tuple(params),
            ).fetchall()
        return [self._row_to_filing(r) for r in rows]

    def get_filing(self, filing_id: str) -> FilingMetadataRecord | None:
        with self._conn() as db:
            row = db.execute("SELECT * FROM filing_metadata WHERE filing_id = %s", (filing_id,)).fetchone()
        return self._row_to_filing(row) if row else None

    def list_chunks(
        self,
        *,
        filing_id: str | None = None,
        market: str | None = None,
        page_1based: int | None = None,
    ) -> list[ChunkMetadataRecord]:
        clauses: list[str] = []
        params: list[Any] = []
        if filing_id:
            clauses.append("filing_id = %s")
            params.append(filing_id)
        if market:
            clauses.append("market = %s")
            params.append(market)
        if page_1based is not None:
            clauses.append("page_1based = %s")
            params.append(page_1based)
        where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        with self._conn() as db:
            rows = db.execute(
                f"SELECT * FROM chunk_metadata {where} ORDER BY chunk_id ASC",
                tuple(params),
            ).fetchall()
        return [self._row_to_chunk(r) for r in rows]

    def get_chunk(self, chunk_id: str) -> ChunkMetadataRecord | None:
        with self._conn() as db:
            row = db.execute("SELECT * FROM chunk_metadata WHERE chunk_id = %s", (chunk_id,)).fetchone()
        return self._row_to_chunk(row) if row else None

    def get_citation_provenance(self, chunk_id: str) -> CitationProvenanceRecord | None:
        with self._conn() as db:
            row = db.execute(
                """SELECT c.chunk_id, c.filing_id, f.market, f.issuer_id, f.issuer_name,
                          COALESCE(c.fiscal_period, f.fiscal_period) AS fiscal_period,
                          COALESCE(c.reporting_scope, f.reporting_scope) AS reporting_scope,
                          f.filing_version_id, c.content_sha256, f.published_on,
                          c.page_0based, c.page_1based, c.span_start, c.span_end,
                          c.bbox_json, f.source_url, f.local_pdf_path, c.citation_locator_json
                   FROM chunk_metadata c
                   JOIN filing_metadata f ON f.filing_id = c.filing_id
                   WHERE c.chunk_id = %s""",
                (chunk_id,),
            ).fetchone()
        if row is None:
            return None
        return CitationProvenanceRecord(
            chunk_id=row["chunk_id"],
            filing_id=row["filing_id"],
            market=row["market"],
            issuer_id=row["issuer_id"],
            issuer_name=row["issuer_name"],
            fiscal_period=row["fiscal_period"],
            reporting_scope=row["reporting_scope"],
            filing_version_id=row["filing_version_id"],
            content_sha256=row["content_sha256"],
            published_on=row["published_on"],
            page_0based=row["page_0based"],
            page_1based=row["page_1based"],
            span_start=row["span_start"],
            span_end=row["span_end"],
            bbox=_parse_bbox(row.get("bbox_json")),
            source_url=row["source_url"],
            local_pdf_path=row["local_pdf_path"],
            citation_locator=dict(row.get("citation_locator_json") or {}),
        )

    def counts(self) -> dict[str, Any]:
        with self._conn() as db:
            f_rows = db.execute(
                "SELECT market, COUNT(*) AS cnt FROM filing_metadata GROUP BY market ORDER BY market"
            ).fetchall()
            c_rows = db.execute(
                "SELECT market, COUNT(*) AS cnt FROM chunk_metadata GROUP BY market ORDER BY market"
            ).fetchall()
        f_by_m = {str(r["market"]): int(r["cnt"]) for r in f_rows}
        c_by_m = {str(r["market"]): int(r["cnt"]) for r in c_rows}
        return {
            "filings_total": sum(f_by_m.values()),
            "chunks_total": sum(c_by_m.values()),
            "filings_by_market": f_by_m,
            "chunks_by_market": c_by_m,
        }


def resolve_metadata_postgres_dsn(explicit_dsn: str | None = None) -> str:
    """Resolve opt-in PostgreSQL DSN from explicit arg, METADATA_POSTGRES_DSN, or standard PG* env."""
    if explicit_dsn:
        return explicit_dsn
    for key in ("METADATA_POSTGRES_DSN", "FILINGSCOPE_DATABASE_URL"):
        val = os.getenv(key, "").strip()
        if val:
            return val
    host = os.getenv("PGHOST", "").strip()
    dbname = os.getenv("PGDATABASE", "").strip()
    user = os.getenv("PGUSER", "").strip()
    password = os.getenv("PGPASSWORD", "")
    port = os.getenv("PGPORT", "5432").strip() or "5432"
    if host and dbname and user:
        auth = quote(user, safe="")
        if password:
            auth += ":" + quote(password, safe="")
        if ":" in host and not host.startswith("["):
            host = f"[{host}]"
        return f"postgresql://{auth}@{host}:{port}/{quote(dbname, safe='')}"
    return ""


def build_metadata_store(
    *,
    backend: Literal["postgres", "local"] | None = None,
    dsn: str | None = None,
    sec_chunks_paths: Sequence[Path] = (),
    vn_cache_dir: Path | None = None,
    sec_manifest_hashes: dict[str, str] | None = None,
    workspace: str = "metadata",
) -> LocalMetadataStore | PostgresMetadataStore:
    """Metadata backend selector (defaults to primary `postgres`; reversible to `local`)."""
    selected = (backend or os.getenv("METADATA_BACKEND") or "postgres").strip().lower()
    if selected == "postgres":
        resolved_dsn = resolve_metadata_postgres_dsn(dsn)
        if not resolved_dsn:
            raise ValueError(
                "METADATA_BACKEND=postgres (primary default) requires METADATA_POSTGRES_DSN, "
                "FILINGSCOPE_DATABASE_URL, or PG* env vars — or set METADATA_BACKEND=local for offline file mode."
            )
        return PostgresMetadataStore(resolved_dsn, workspace=workspace)
    if selected != "local":
        raise ValueError(f"Unsupported metadata backend: {selected!r} (expected 'postgres' or 'local').")
    return LocalMetadataStore.from_local_paths(
        sec_chunks_paths=sec_chunks_paths,
        vn_cache_dir=vn_cache_dir,
        sec_manifest_hashes=sec_manifest_hashes,
    )


def sync_vn_cache(store: PostgresMetadataStore, root: Path, *, source_ids: set[str] | None = None) -> dict[str, int]:
    """Refresh public VN filings and searchable cell text without touching SEC vectors."""
    filings, chunks = _load_vn_metadata_from_cache(root, source_ids=source_ids, public_only=True)
    if filings:
        from src.ingestion.vn_table_extractor import compute_extraction_cache_key

        store.upsert_filings(filings)
        docs = []
        for filing in filings:
            key = compute_extraction_cache_key(filing.content_sha256)
            path = root / "extracted" / (key + ".json")
            if not path.is_file():
                continue
            try:
                raw = json.loads(path.read_bytes())
            except (OSError, ValueError):
                continue
            if raw.get("cache_key") == key and raw.get("content_sha256") == filing.content_sha256:
                docs.append(raw)
        store.save_vn_extractions(docs)
    if chunks:
        store.upsert_chunks_with_text_and_embeddings(chunks)
    return {"filings": len(filings), "chunks": len(chunks)}


def backfill_metadata_to_postgres(
    local_store: LocalMetadataStore,
    pg_store: PostgresMetadataStore,
    *,
    ensure_migrated: bool = True,
) -> dict[str, Any]:
    """Idempotently backfill filing and chunk metadata from local store into PostgreSQL."""
    if ensure_migrated:
        pg_store.migrate()
    filings = local_store.list_filings()
    chunks = local_store.list_chunks()
    f_upserted = pg_store.upsert_filings(filings)
    c_upserted = pg_store.upsert_chunks(chunks)
    pg_counts = pg_store.counts()
    return {
        "schema": "fisco-postgres-metadata-backfill-v1",
        "filings_upserted": f_upserted,
        "chunks_upserted": c_upserted,
        "postgres_counts": pg_counts,
    }


def _digest_records(records: Sequence[BaseModel]) -> str:
    payload = [r.model_dump(mode="json") for r in records]
    return hashlib.sha256(canonical_json_bytes(payload)).hexdigest()


def verify_metadata_parity(
    local_store: LocalMetadataStore,
    pg_store: PostgresMetadataStore,
    *,
    sample_chunk_ids: Sequence[str] = (),
    cutoff_dates: Sequence[str] = (),
) -> dict[str, Any]:
    """Verify row counts, lookup parity, cutoff compliance, and citation/provenance parity."""
    local_counts = local_store.counts()
    pg_counts = pg_store.counts()
    counts_match = local_counts == pg_counts

    local_filings = local_store.list_filings()
    pg_filings = pg_store.list_filings()
    filings_digest_match = _digest_records(local_filings) == _digest_records(pg_filings)

    # Check market, issuer, period, scope, and cutoff lookup parity
    lookup_mismatches: list[str] = []
    for market in ("US_SEC", "VN_VAS"):
        lf = local_store.list_filings(market=market)
        pf = pg_store.list_filings(market=market)
        if _digest_records(lf) != _digest_records(pf):
            lookup_mismatches.append(f"market:{market}")
        if lf:
            sample_f = lf[0]
            if _digest_records(
                local_store.list_filings(
                    market=market,
                    issuer_id=sample_f.issuer_id,
                    fiscal_period=sample_f.fiscal_period,
                    reporting_scope=sample_f.reporting_scope,
                )
            ) != _digest_records(
                pg_store.list_filings(
                    market=market,
                    issuer_id=sample_f.issuer_id,
                    fiscal_period=sample_f.fiscal_period,
                    reporting_scope=sample_f.reporting_scope,
                )
            ):
                lookup_mismatches.append(f"scoped_lookup:{sample_f.filing_id}")

    for cutoff in cutoff_dates:
        if _digest_records(local_store.list_filings(published_by=cutoff)) != _digest_records(
            pg_store.list_filings(published_by=cutoff)
        ):
            lookup_mismatches.append(f"cutoff:{cutoff}")

    # Pick representative SEC and VN chunks if caller did not pass explicit sample_chunk_ids
    chosen_ids = list(sample_chunk_ids)
    if not chosen_ids:
        for market in ("US_SEC", "VN_VAS"):
            m_chunks = local_store.list_chunks(market=market)
            chosen_ids.extend(c.chunk_id for c in m_chunks[:5])

    citation_mismatches: list[str] = []
    checked_citations = 0
    for cid in chosen_ids:
        checked_citations += 1
        l_prov = local_store.get_citation_provenance(cid)
        p_prov = pg_store.get_citation_provenance(cid)
        if l_prov is None or p_prov is None or l_prov.model_dump(mode="json") != p_prov.model_dump(mode="json"):
            citation_mismatches.append(cid)

    passed = counts_match and filings_digest_match and not lookup_mismatches and not citation_mismatches and checked_citations > 0
    return {
        "schema": "fisco-postgres-metadata-parity-v1",
        "passed": passed,
        "local_counts": local_counts,
        "postgres_counts": pg_counts,
        "counts_match": counts_match,
        "filings_digest_match": filings_digest_match,
        "lookup_mismatches": lookup_mismatches,
        "checked_citations": checked_citations,
        "citation_mismatches": citation_mismatches,
    }
