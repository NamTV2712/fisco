"""Atomic SHA-256 Vietnam PDF Cache, Manifest Store, and 4 Canonical Provenance Records.

Implements the Vietnam disclosure data layer specified in `docs/VN_MARKET_PILOT_PLAN.md`:
1. `VnDisclosureEvent`: entity identity, venue at period end (HOSE/HNX/UPCOM/None),
   announcement URL, report kind, consolidation scope, period bounds, signing date,
   published timestamp (`Asia/Ho_Chi_Minh`), first observed timestamp, and source_type.
2. `VnDocumentVersion`: PDF URL, exact SHA-256, byte count, page count, language,
   assurance status (as_filed_quarter / reviewed / audited / unverified_upload),
   accounting regime (VAS-TT200 / VAS-TT99 / VAS-TT49 / VAS-TT210-TT334),
   parent version link, parser version, and OCR config.
3. `VnCellOrSpanRecord`: exact PDF page (`page_index0` + printed `page_1based`),
   page dimensions, rotation, original PDF `bbox`, table row/column, column header,
   VAS line code, row label, raw string, `Decimal` value, unit multiplier, period kind,
   scope, extraction method, and verification checks.
4. `VnQueryAuditRecord`: full reproducible query/result receipt with cutoff, document
   versions used, operands, verification status, OCR/LLM counts, latency, and cost.
"""

from __future__ import annotations

import csv
import hashlib
import json
import os
import re
import shutil
import tempfile
import threading
import uuid
from dataclasses import asdict, dataclass, field
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Any, Callable
from urllib.parse import urlsplit

import requests

VN_TIMEZONE = "Asia/Ho_Chi_Minh"
DEFAULT_VN_MANIFEST_PATH = Path("docs/examples/vn_pilot_sources.csv")
DEFAULT_VN_CACHE_ROOT = Path(".local/vn-pilot")
MAX_PDF_BYTES = 120 * 1024 * 1024  # 120 MB safety ceiling per filing PDF

# Pinned PaddleOCR 3.7.0 CPU models for Vietnamese financial tables (name + core inference file SHA-256).
VN_OCR_MODEL_MANIFEST: dict[str, dict[str, Any]] = {
    "PP-OCRv5_mobile_det": {
        "role": "text_detection",
        "files": {
            "config.json": "7ac1c33f377ba58561f4b89d3180b6add2b7c5c60a4edac90fa4e0ceccdc6665",
            "inference.json": "05feef1acb00aa4cd7362b15f7f501fc4f99d7b1fa73c1c871e0c7b1504b0f5c",
            "inference.pdiparams": "afa1820cb16c1fd0dad589d0f8b389139061c1ef6d68019685fd07be997dda5b",
            "inference.yml": "98069072e1b6b37d727fd9d9f11725faa46d6ea0de012f2ed26caea011c37699",
        },
    },
    "latin_PP-OCRv5_mobile_rec": {
        "role": "text_recognition_vi",
        "files": {
            "config.json": "e0f5ccc44fe86254956f27746058bc4cf88d86145668cecf22ba5dd962483c80",
            "inference.json": "820b2ee8e5072de5156c3d55124c2b03c82ef278d59f453f857c0789bacb4da1",
            "inference.pdiparams": "53cdc8b481a7394bb108f96d0fb3432b0a8f392e22c7d18f06dbb2d42b8b25f9",
            "inference.yml": "0bbe984570f597af3638e50bdf2e8276f3ab26a61966096538b3b0d1849f5c84",
        },
    },
}

VN_OCR_MODEL_FINGERPRINT: str = hashlib.sha256(
    json.dumps(VN_OCR_MODEL_MANIFEST, sort_keys=True).encode("utf-8")
).hexdigest()[:16]


@dataclass(frozen=True)
class VnDisclosureEvent:
    """Canonical record #1: one Vietnam regulatory/IR disclosure event or user upload."""

    event_id: str
    entity_id: str
    issuer: str
    venue_at_period_end: str | None  # "HOSE" | "HNX" | "UPCOM" | None (SME/unlisted)
    announcement_url: str | None
    filename: str
    document_kind: str  # "annual_report" | "q2_financial_statements" | "h1_financial_statements" | ...
    scope: str  # "consolidated" | "parent" | "separate" | "group" | "as_labeled_in_section"
    period_start: str | None
    period_end: str
    signed_on: str | None
    published_on_vn: str | None  # ISO date YYYY-MM-DD in Asia/Ho_Chi_Minh (or None if unverified upload)
    published_at_precision: str = "date"  # "datetime" | "date" | "user_supplied" | "unknown"
    timezone: str = VN_TIMEZONE
    first_observed_at: str = ""
    source_type: str = "official_ir"  # "official_ir" | "ssc_portal" | "hose_portal" | "hnx_portal" | "user_upload"
    owner_workspace: str | None = None
    date_evidence_url: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(frozen=True)
class VnDocumentVersion:
    """Canonical record #2: immutable byte-verified PDF version attached to a disclosure event."""

    version_id: str
    event_id: str
    source_id: str
    issuer: str
    pdf_url: str | None
    content_sha256: str  # 64-char lowercase hex
    byte_count: int
    pdf_pages: int
    language: str = "vi"
    assurance_status: str = "as_filed_quarter"  # "as_filed_quarter" | "reviewed" | "audited" | "annual_report_section_specific" | "unverified_upload"
    accounting_regime: str = "VAS-TT200"  # "VAS-TT200" | "VAS-TT99" | "VAS-TT49" | "VAS-TT210-TT334"
    previous_version_id: str | None = None
    relation_type: str | None = None  # "reviewed_supersedes_quarter" | "audited_supersedes_unaudited" | None
    relation_basis: str | None = None
    parser_version: str = "vn-pdf-parser-v1"
    ocr_config: dict[str, Any] = field(default_factory=dict)
    local_path: str | None = None
    checked_on: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(frozen=True)
class VnCellOrSpanRecord:
    """Canonical record #3: one extracted numeric cell or verbatim span with exact PDF geometry."""

    record_id: str
    content_sha256: str
    page_index0: int
    page_1based: int
    page_width: float | None
    page_height: float | None
    rotation: int
    bbox: tuple[float, float, float, float] | None
    statement_kind: str  # "B01" | "B02" | "B03" | "B09" | "HR" | "AUDIT_OPINION" | "NARRATIVE"
    table_row: int | None
    table_col: int | None
    column_header: str | None
    line_code: str | None
    row_label: str
    raw_text: str
    decimal_value: str | None  # Stringified Decimal for lossless JSON
    unit_multiplier: str  # Stringified Decimal e.g. "1", "1000000", "1000000000"
    unit_label: str  # "VND" | "triệu đồng" | "tỷ đồng" | "người" | "triệu đồng/tháng" | "%" | "pp"
    period_kind: str  # "instant" | "quarter" | "ytd_6m" | "annual" | "point_in_time"
    period_label: str
    scope: str
    extraction_method: str  # "native_pdf_text" | "docling_table" | "paddle_ocr" | "mistral_ocr" | "azure_ocr" | "re_ocr_verified"
    confidence: float = 1.0
    checks: tuple[str, ...] = ()
    period_end: str | None = None
    verification_status: str = "VERIFIED"  # "VERIFIED" | "ABSTAIN" | "UNVERIFIED"
    reocr_checked: bool = False
    reocr_raw_text: str | None = None
    equation_ids: tuple[str, ...] = ()
    model_fingerprint: str | None = None

    def to_dict(self) -> dict[str, Any]:
        out = asdict(self)
        out["bbox"] = [float(v) for v in self.bbox] if self.bbox is not None else None
        out["checks"] = list(self.checks)
        out["equation_ids"] = list(self.equation_ids)
        return out


@dataclass(frozen=True)
class VnQueryAuditRecord:
    """Canonical record #4: reproducible query & answer receipt for audit and replay."""

    query_id: str
    question: str
    market: str
    knowledge_as_of: str
    version_ids: tuple[str, ...]
    status: str
    missing_items: tuple[str, ...]
    ocr_calls: int
    llm_calls: int
    elapsed_ms: int
    estimated_cost_usd: str
    recorded_at: str

    def to_dict(self) -> dict[str, Any]:
        out = asdict(self)
        out["version_ids"] = list(self.version_ids)
        out["missing_items"] = list(self.missing_items)
        return out


def sha256_hex_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def sha256_hex_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def validated_pdf_page_count(pdf_bytes: bytes) -> int:
    """Reject unreadable or empty filings before creating a cache entry."""
    import io

    from pypdf import PdfReader

    if len(pdf_bytes) > MAX_PDF_BYTES or not pdf_bytes.startswith(b"%PDF-"):
        raise ValueError("Invalid PDF size or header")
    try:
        reader = PdfReader(io.BytesIO(pdf_bytes))
        n_pages = len(reader.pages)
    except Exception as exc:
        raise ValueError("PDF could not be read") from exc
    if not n_pages:
        raise ValueError("PDF has no pages")
    return n_pages


def _default_vn_regime(issuer: str, period_end: str) -> str:
    ticker = issuer.strip().upper()
    if ticker in {
        "VCB", "TCB", "MBB", "BID", "CTG", "ACB", "VPB", "STB", "HDB", "TPB",
        "VIB", "SHB", "SSB", "LPB", "EIB", "OCB", "MSB",
    }:
        return "VAS-TT49"
    if ticker in {"SSI", "VCI", "VND", "HCM", "SHS", "MBS", "FTS", "BSI", "VIX"}:
        return "VAS-TT210-TT334"
    try:
        yr = int(period_end[:4])
    except (TypeError, ValueError):
        yr = 2025
    return "VAS-TT99" if yr >= 2026 else "VAS-TT200"


def load_vn_pilot_manifest(
    manifest_path: Path = DEFAULT_VN_MANIFEST_PATH,
) -> tuple[list[VnDisclosureEvent], list[VnDocumentVersion]]:
    """Parse `docs/examples/vn_pilot_sources.csv` into canonical Events and DocumentVersions."""
    events: list[VnDisclosureEvent] = []
    versions: list[VnDocumentVersion] = []
    if not manifest_path.is_file():
        return events, versions

    with manifest_path.open("r", encoding="utf-8-sig", newline="") as fh:
        reader = csv.DictReader(fh)
        for row in reader:
            source_id = (row.get("source_id") or "").strip()
            issuer = (row.get("issuer") or "").strip().upper()
            if not source_id or not issuer:
                continue
            venue = (row.get("venue_at_period_end") or "").strip().upper() or None
            doc_kind = (row.get("document_kind") or "").strip()
            scope = (row.get("scope") or "consolidated").strip()
            period_end = (row.get("period_end") or "").strip()
            filing_stage = (row.get("filing_stage") or "as_filed_quarter").strip()
            published_on_vn = (row.get("published_on_vn") or "").strip() or None
            date_url = (row.get("public_date_evidence_url") or "").strip() or None
            pdf_url = (row.get("pdf_url") or "").strip() or None
            sha = (row.get("content_sha256") or "").strip().lower()
            byte_count = int(row.get("byte_count") or 0)
            pdf_pages = int(row.get("pdf_pages") or 0)
            checked_on = (row.get("checked_on") or "").strip() or None

            filename = Path(urlsplit(pdf_url).path).name if pdf_url else f"{source_id}.pdf"
            if not filename.lower().endswith(".pdf"):
                filename = f"{source_id}.pdf"

            event_id = f"VN_EVT:{source_id}"
            entity_id = f"VN:{issuer}"
            events.append(
                VnDisclosureEvent(
                    event_id=event_id,
                    entity_id=entity_id,
                    issuer=issuer,
                    venue_at_period_end=venue,
                    announcement_url=date_url,
                    filename=filename,
                    document_kind=doc_kind,
                    scope=scope,
                    period_start=None,
                    period_end=period_end,
                    signed_on=None,
                    published_on_vn=published_on_vn,
                    published_at_precision="date" if published_on_vn else "unknown",
                    first_observed_at=checked_on or "",
                    source_type="official_ir",
                    date_evidence_url=date_url,
                )
            )
            versions.append(
                VnDocumentVersion(
                    version_id=f"VN_DOC:{source_id}",
                    event_id=event_id,
                    source_id=source_id,
                    issuer=issuer,
                    pdf_url=pdf_url,
                    content_sha256=sha,
                    byte_count=byte_count,
                    pdf_pages=pdf_pages,
                    language="vi",
                    assurance_status=filing_stage,
                    accounting_regime=_default_vn_regime(issuer, period_end),
                    checked_on=checked_on,
                )
            )

    # Link reviewed/audited versions to prior quarter/unaudited versions for same issuer + period_end + scope
    by_key: dict[tuple[str, str, str], list[tuple[VnDisclosureEvent, VnDocumentVersion]]] = {}
    for ev, ver in zip(events, versions):
        by_key.setdefault((ev.issuer, ev.period_end, ev.scope), []).append((ev, ver))

    linked_versions: list[VnDocumentVersion] = []
    version_map = {v.version_id: v for v in versions}
    for items in by_key.values():
        if len(items) < 2:
            continue
        items.sort(key=lambda pair: (pair[0].published_on_vn or "", pair[1].version_id))
        for prev_pair, cur_pair in zip(items, items[1:]):
            prev_ver = prev_pair[1]
            cur_ver = cur_pair[1]
            rel = (
                "reviewed_supersedes_quarter"
                if cur_ver.assurance_status == "reviewed"
                else "later_version_supersedes_earlier"
            )
            version_map[cur_ver.version_id] = VnDocumentVersion(
                **{
                    **asdict(cur_ver),
                    "previous_version_id": prev_ver.version_id,
                    "relation_type": rel,
                    "relation_basis": f"same issuer ({cur_ver.issuer}), period_end ({cur_pair[0].period_end}), scope ({cur_pair[0].scope})",
                }
            )
    for v in versions:
        linked_versions.append(version_map[v.version_id])
    return events, linked_versions


class VnPilotCache:
    """Atomic SHA-256 content-addressed cache for official Vietnam PDFs and user uploads."""

    def __init__(
        self,
        root: Path = DEFAULT_VN_CACHE_ROOT,
        *,
        manifest_path: Path = DEFAULT_VN_MANIFEST_PATH,
        read_only: bool = False,
    ) -> None:
        self.root = Path(root)
        self.raw_dir = self.root / "raw"
        self.uploads_dir = self.root / "uploads"
        self.extracted_dir = self.root / "extracted"
        self.models_dir = self.root / "models"
        self.debug_dir = self.root / "debug"
        self.meta_path = self.root / "registry.json"
        self.manifest_path = Path(manifest_path)
        self.read_only = read_only
        if not read_only:
            for directory in (self.raw_dir, self.uploads_dir, self.extracted_dir, self.models_dir, self.debug_dir):
                directory.mkdir(parents=True, exist_ok=True)

        self.extraction_reader: Callable[[str], dict[str, Any] | None] | None = None
        self.on_public_change: Callable[[str], None] | None = None
        self._lock_guard = threading.Lock()
        self._extraction_locks: dict[str, threading.Lock] = {}
        self._events: dict[str, VnDisclosureEvent] = {}
        self._versions: dict[str, VnDocumentVersion] = {}
        self._load_manifest_and_registry()

    @classmethod
    def public_view(cls, root: Path, *, read_only: bool = False) -> VnPilotCache:
        """Read only public disclosures in the enterprise research workspace."""
        cache = cls(root, read_only=read_only)
        cache._events = {key: event for key, event in cache._events.items()
                         if event.owner_workspace is None and event.source_type != "user_upload"}
        cache._versions = {key: version for key, version in cache._versions.items()
                           if version.event_id in cache._events}
        return cache

    def _load_manifest_and_registry(self) -> None:
        ev_list, ver_list = load_vn_pilot_manifest(self.manifest_path)
        for ev in ev_list:
            self._events[ev.event_id] = ev
        for ver in ver_list:
            local = self.raw_dir / f"{ver.content_sha256}.pdf"
            if ver.content_sha256 and local.is_file():
                ver = VnDocumentVersion(**{**asdict(ver), "local_path": str(local)})
            self._versions[ver.version_id] = ver

        if self.meta_path.is_file():
            try:
                saved = json.loads(self.meta_path.read_text(encoding="utf-8"))
                for raw_ev in saved.get("events", []):
                    ev = VnDisclosureEvent(**raw_ev)
                    self._events[ev.event_id] = ev
                for raw_ver in saved.get("versions", []):
                    ver = VnDocumentVersion(**raw_ver)
                    self._versions[ver.version_id] = ver
            except (OSError, ValueError, TypeError):
                pass

    def _save_registry(
        self, events: dict[str, VnDisclosureEvent] | None = None,
        versions: dict[str, VnDocumentVersion] | None = None,
    ) -> None:
        payload = {
            "schema": "fisco-vn-registry-v1",
            "events": [ev.to_dict() for ev in (self._events if events is None else events).values()],
            "versions": [ver.to_dict() for ver in (self._versions if versions is None else versions).values()],
        }
        tmp = self.root / f".registry.{uuid.uuid4().hex}.part"
        try:
            tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
            os.replace(tmp, self.meta_path)
        finally:
            if tmp.exists():
                tmp.unlink(missing_ok=True)

    @property
    def events(self) -> list[VnDisclosureEvent]:
        return list(self._events.values())

    @property
    def versions(self) -> list[VnDocumentVersion]:
        return list(self._versions.values())

    def get_event(self, event_id: str) -> VnDisclosureEvent | None:
        return self._events.get(event_id)

    def get_version(self, version_id: str) -> VnDocumentVersion | None:
        return self._versions.get(version_id)

    def get_version_by_source_id(self, source_id: str) -> VnDocumentVersion | None:
        for ver in self._versions.values():
            if ver.source_id == source_id:
                return ver
        return None

    def cached_pdf_path(self, version: VnDocumentVersion) -> Path | None:
        if version.local_path and Path(version.local_path).is_file():
            return Path(version.local_path)
        if version.content_sha256:
            cand = self.raw_dir / f"{version.content_sha256}.pdf"
            if cand.is_file():
                return cand
        return None

    def store_verified_pdf_bytes(
        self,
        pdf_bytes: bytes,
        *,
        expected_sha256: str | None = None,
    ) -> tuple[Path, str]:
        """Atomically write PDF bytes into SHA-256 content-addressed storage and verify digest."""
        if len(pdf_bytes) > MAX_PDF_BYTES:
            raise ValueError(f"PDF exceeds maximum allowed size ({MAX_PDF_BYTES} bytes)")
        if not pdf_bytes.startswith(b"%PDF"):
            raise ValueError("Input bytes do not start with a valid %PDF header")
        actual_sha = sha256_hex_bytes(pdf_bytes)
        if expected_sha256 and actual_sha != expected_sha256.strip().lower():
            raise ValueError(
                f"SHA-256 mismatch: expected {expected_sha256.strip().lower()}, got {actual_sha}"
            )
        target = self.raw_dir / f"{actual_sha}.pdf"
        if target.is_file():
            if sha256_hex_file(target) != actual_sha:
                raise ValueError(f"Corrupted cache file at {target}")
            return target, actual_sha

        part = self.raw_dir / f"{uuid.uuid4().hex}.part"
        try:
            part.write_bytes(pdf_bytes)
            if sha256_hex_file(part) != actual_sha:
                raise ValueError("Partial PDF write failed SHA-256 verification")
            os.replace(part, target)
        finally:
            if part.exists():
                part.unlink(missing_ok=True)
        return target, actual_sha

    def fetch_manifest_pdf(
        self,
        source_id: str,
        *,
        timeout: float = 60.0,
        session: Any | None = None,
    ) -> Path:
        """Download an official manifest PDF atomically and verify exact SHA-256 against CSV."""
        ver = self.get_version_by_source_id(source_id)
        if ver is None:
            raise KeyError(f"Unknown VN manifest source_id: {source_id}")
        existing = self.cached_pdf_path(ver)
        if existing is not None:
            if ver.content_sha256 and sha256_hex_file(existing) != ver.content_sha256:
                raise ValueError(f"Cached PDF hash mismatch for {source_id}")
            return existing
        if not ver.pdf_url:
            raise ValueError(f"No pdf_url configured for {source_id}")

        http = session or requests
        resp = http.get(
            ver.pdf_url,
            timeout=timeout,
            headers={"User-Agent": "FiSco-VN-Pilot/1.0 (+https://github.com/NamTV2712/fisco)"},
        )
        resp.raise_for_status()
        target, actual_sha = self.store_verified_pdf_bytes(
            resp.content,
            expected_sha256=ver.content_sha256 or None,
        )
        updated = VnDocumentVersion(
            **{**asdict(ver), "content_sha256": actual_sha, "byte_count": len(resp.content), "local_path": str(target)}
        )
        with self._lock_guard:
            self._versions[updated.version_id] = updated
            self._save_registry()
        return target

    def register_user_upload(
        self,
        pdf_bytes: bytes,
        *,
        filename: str,
        issuer: str,
        period_end: str,
        scope: str = "consolidated",
        document_kind: str = "financial_statements",
        accounting_regime: str | None = None,
        venue: str | None = None,
        published_on_vn: str | None = None,
        owner_workspace: str = "default",
        persist_metadata: Callable[[VnDisclosureEvent, VnDocumentVersion], None] | None = None,
    ) -> tuple[VnDisclosureEvent, VnDocumentVersion, Path]:
        """Register a user-uploaded PDF (`source_type=user_upload`) with SHA-256 deduplication."""
        ticker = issuer.strip().upper()
        if not re.fullmatch(r"[A-Z0-9][A-Z0-9._-]{0,63}", ticker):
            raise ValueError("Invalid issuer ticker")
        if scope not in {"consolidated", "parent"}:
            raise ValueError("Expected consolidated or parent scope")
        for value in (period_end, published_on_vn):
            if value is not None and date.fromisoformat(value).isoformat() != value:
                raise ValueError("Expected an ISO date (YYYY-MM-DD)")
        if published_on_vn and published_on_vn < period_end:
            raise ValueError("Publication predates the reporting period end")
        n_pages = validated_pdf_page_count(pdf_bytes)
        actual_sha = sha256_hex_bytes(pdf_bytes)
        target = self.raw_dir / f"{actual_sha}.pdf"
        source_id = f"UPLOAD_{ticker}_{period_end.replace('-', '')}_{scope}_{actual_sha[:16]}"
        event_id = f"VN_EVT:{source_id}"
        version_id = f"VN_DOC:{source_id}"
        now_iso = datetime.now(UTC).isoformat()

        ev = VnDisclosureEvent(
            event_id=event_id,
            entity_id=f"VN:{ticker}",
            issuer=ticker,
            venue_at_period_end=venue.strip().upper() if venue else None,
            announcement_url=None,
            filename=Path(filename).name or f"{source_id}.pdf",
            document_kind=document_kind,
            scope=scope,
            period_start=None,
            period_end=period_end,
            signed_on=None,
            published_on_vn=published_on_vn,
            published_at_precision="user_supplied" if published_on_vn else "unknown",
            first_observed_at=now_iso,
            source_type="user_upload",
            owner_workspace=owner_workspace,
        )
        ver = VnDocumentVersion(
            version_id=version_id,
            event_id=event_id,
            source_id=source_id,
            issuer=ticker,
            pdf_url=None,
            content_sha256=actual_sha,
            byte_count=len(pdf_bytes),
            pdf_pages=n_pages,
            language="vi",
            assurance_status="unverified_upload",
            accounting_regime=accounting_regime or _default_vn_regime(ticker, period_end),
            local_path=str(target),
            checked_on=now_iso[:10],
        )
        with self._lock_guard:
            existed = target.exists()
            self.store_verified_pdf_bytes(pdf_bytes, expected_sha256=actual_sha)
            # Publish only after both stores accept the upload. Preserve earlier
            # registrations and shared content if a duplicate upload fails.
            events = {**self._events, ev.event_id: ev}
            versions = {**self._versions, ver.version_id: ver}
            try:
                self._save_registry(events, versions)
                if persist_metadata:
                    persist_metadata(ev, ver)
            except Exception:
                self._save_registry()
                if not existed and not any(v.content_sha256 == actual_sha for v in self._versions.values()):
                    target.unlink(missing_ok=True)
                raise
            self._events, self._versions = events, versions
        return ev, ver, target

    def register_official_version(
        self,
        event: VnDisclosureEvent,
        version: VnDocumentVersion,
    ) -> None:
        """Persist a verified official filing event + version (e.g. on-demand HOSE PDF) atomically."""
        with self._lock_guard:
            self._events[event.event_id] = event
            self._versions[version.version_id] = version
            self._save_registry()
        if self.on_public_change and event.source_type != "user_upload" and not event.owner_workspace:
            self.on_public_change(version.source_id)

    def extraction_lock(self, cache_key: str) -> threading.Lock:
        """Return a per-document lock so concurrent requests share a single extraction pass."""
        with self._lock_guard:
            lock = self._extraction_locks.get(cache_key)
            if lock is None:
                lock = threading.Lock()
                self._extraction_locks[cache_key] = lock
            return lock

    def load_extracted_cache(self, cache_key: str) -> dict[str, Any] | None:
        if self.extraction_reader:
            result = self.extraction_reader(cache_key)
            if result is not None:
                return result
        path = self.extracted_dir / f"{cache_key}.json"
        if not path.is_file():
            return None
        try:
            return json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return None

    def save_extracted_cache(self, cache_key: str, payload: dict[str, Any]) -> Path:
        target = self.extracted_dir / f"{cache_key}.json"
        tmp = self.extracted_dir / f".{cache_key}.{uuid.uuid4().hex}.part"
        try:
            tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
            os.replace(tmp, target)
        finally:
            if tmp.exists():
                tmp.unlink(missing_ok=True)
        if self.on_public_change:
            for version in self.versions:
                if version.content_sha256 == payload.get("content_sha256"):
                    event = self.get_event(version.event_id)
                    if event and event.source_type != "user_upload" and not event.owner_workspace:
                        self.on_public_change(version.source_id)
        return target


def verify_vn_ocr_models(
    models_root: Path,
    *,
    fallback_paddlex_dir: Path | None = None,
) -> dict[str, dict[str, Any]]:
    """Verify SHA-256 of pinned PaddleOCR detection & Vietnamese recognition models offline.

    Checks `models_root/<model_name>` first; if absent and `fallback_paddlex_dir` has verified
    files, returns them without network access. Raises `FileNotFoundError` or `ValueError` on
    any missing or corrupted model file.
    """
    verified: dict[str, dict[str, Any]] = {}
    paddlex_default = fallback_paddlex_dir or (Path.home() / ".paddlex" / "official_models")

    for model_name, spec in VN_OCR_MODEL_MANIFEST.items():
        candidate_dirs = [models_root / model_name, paddlex_default / model_name]
        chosen_dir: Path | None = None
        last_missing: list[str] = []
        for cand in candidate_dirs:
            if not cand.is_dir():
                last_missing.append(f"{model_name} (dir not found: {cand})")
                continue
            missing_files = [fn for fn in spec["files"] if not (cand / fn).is_file()]
            if not missing_files:
                chosen_dir = cand
                break
            last_missing.append(f"{model_name} missing files {missing_files} in {cand}")

        if chosen_dir is None:
            raise FileNotFoundError(
                f"Required Vietnam OCR model '{model_name}' not found locally ({'; '.join(last_missing)}). "
                "Run `uv run --locked --extra vn-ocr python -m scripts.run_vn_qualification --mode all --prepare` first."
            )

        file_hashes: dict[str, str] = {}
        for fn, expected_sha in spec["files"].items():
            actual_sha = sha256_hex_file(chosen_dir / fn)
            if actual_sha != expected_sha:
                raise ValueError(
                    f"OCR model SHA-256 mismatch for {model_name}/{fn}: expected {expected_sha}, got {actual_sha}"
                )
            file_hashes[fn] = actual_sha
        verified[model_name] = {
            "role": spec["role"],
            "model_dir": str(chosen_dir),
            "files": file_hashes,
        }
    return verified


def prepare_vn_pilot_assets(
    cache: VnPilotCache,
    *,
    models_root: Path | None = None,
    download: bool = True,
) -> dict[str, Any]:
    """Verify (and optionally download with `--prepare`) all official VN PDFs and OCR models."""
    m_root = Path(models_root) if models_root is not None else cache.models_dir
    m_root.mkdir(parents=True, exist_ok=True)

    pdf_receipts: dict[str, dict[str, Any]] = {}
    for ver in cache.versions:
        ev = cache.get_event(ver.event_id)
        if ev is not None and ev.source_type == "user_upload":
            continue
        existing = cache.cached_pdf_path(ver)
        if existing is None:
            if not download:
                raise FileNotFoundError(
                    f"Official Vietnam PDF '{ver.source_id}' ({ver.content_sha256[:12]}) is not in cache {cache.raw_dir}. "
                    "Run with `--prepare` to download and verify official PDFs."
                )
            existing = cache.fetch_manifest_pdf(ver.source_id)
        else:
            actual = sha256_hex_file(existing)
            if ver.content_sha256 and actual != ver.content_sha256:
                raise ValueError(
                    f"Cached PDF SHA-256 mismatch for {ver.source_id}: expected {ver.content_sha256}, got {actual}"
                )
        pdf_receipts[ver.source_id] = {
            "version_id": ver.version_id,
            "path": str(existing),
            "sha256": ver.content_sha256,
            "bytes": existing.stat().st_size,
        }

    # Verify or prepare OCR models
    try:
        model_receipts = verify_vn_ocr_models(m_root)
    except FileNotFoundError:
        if not download:
            raise
        # Download official models via PaddleOCR once, then copy core files into cache.models_dir
        os.environ.setdefault("FLAGS_use_mkldnn", "0")
        from paddleocr import PaddleOCR

        PaddleOCR(
            text_detection_model_name="PP-OCRv5_mobile_det",
            text_recognition_model_name="latin_PP-OCRv5_mobile_rec",
            use_doc_orientation_classify=False,
            use_doc_unwarping=False,
            use_textline_orientation=False,
            device="cpu",
            enable_mkldnn=False,
        )
        model_receipts = verify_vn_ocr_models(m_root)

    # Mirror verified model files into cache.models_dir so the cache directory is self-contained
    for model_name, info in model_receipts.items():
        src_dir = Path(info["model_dir"])
        dst_dir = m_root / model_name
        if src_dir.resolve() != dst_dir.resolve():
            dst_dir.mkdir(parents=True, exist_ok=True)
            for fn in VN_OCR_MODEL_MANIFEST[model_name]["files"]:
                target_file = dst_dir / fn
                if not target_file.is_file() or sha256_hex_file(target_file) != VN_OCR_MODEL_MANIFEST[model_name]["files"][fn]:
                    shutil.copy2(src_dir / fn, target_file)
            info["model_dir"] = str(dst_dir)

    # Final strict verification against cache.models_dir alone
    verified_models = verify_vn_ocr_models(m_root, fallback_paddlex_dir=m_root)
    return {
        "schema": "fisco-vn-assets-receipt-v1",
        "cache_root": str(cache.root),
        "model_fingerprint": VN_OCR_MODEL_FINGERPRINT,
        "pdfs": pdf_receipts,
        "models": verified_models,
    }
