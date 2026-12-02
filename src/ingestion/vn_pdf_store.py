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
import tempfile
import uuid
from dataclasses import asdict, dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

import requests

VN_TIMEZONE = "Asia/Ho_Chi_Minh"
DEFAULT_VN_MANIFEST_PATH = Path("docs/examples/vn_pilot_sources.csv")
DEFAULT_VN_CACHE_ROOT = Path(".local/vn-pilot")
MAX_PDF_BYTES = 120 * 1024 * 1024  # 120 MB safety ceiling per filing PDF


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

    def to_dict(self) -> dict[str, Any]:
        out = asdict(self)
        out["bbox"] = [float(v) for v in self.bbox] if self.bbox is not None else None
        out["checks"] = list(self.checks)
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


def _default_vn_regime(issuer: str, period_end: str) -> str:
    ticker = issuer.strip().upper()
    if ticker in {"VCB", "TCB", "MBB", "BID", "CTG", "ACB", "VPB", "STB", "HDB", "TPB"}:
        return "VAS-TT49"
    if ticker in {"SSI", "VCI", "VND", "HCM", "SHS", "MBS", "FTS", "BSI"}:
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
    ) -> None:
        self.root = Path(root)
        self.raw_dir = self.root / "raw"
        self.uploads_dir = self.root / "uploads"
        self.meta_path = self.root / "registry.json"
        self.manifest_path = Path(manifest_path)
        self.raw_dir.mkdir(parents=True, exist_ok=True)
        self.uploads_dir.mkdir(parents=True, exist_ok=True)

        self._events: dict[str, VnDisclosureEvent] = {}
        self._versions: dict[str, VnDocumentVersion] = {}
        self._load_manifest_and_registry()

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

    def _save_registry(self) -> None:
        payload = {
            "schema": "fisco-vn-registry-v1",
            "events": [ev.to_dict() for ev in self._events.values()],
            "versions": [ver.to_dict() for ver in self._versions.values()],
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
    ) -> tuple[VnDisclosureEvent, VnDocumentVersion, Path]:
        """Register a user-uploaded PDF (`source_type=user_upload`) with SHA-256 deduplication."""
        from pypdf import PdfReader
        import io

        target, actual_sha = self.store_verified_pdf_bytes(pdf_bytes)
        reader = PdfReader(io.BytesIO(pdf_bytes))
        n_pages = len(reader.pages)

        ticker = issuer.strip().upper()
        source_id = f"UPLOAD_{ticker}_{period_end.replace('-', '')}_{actual_sha[:8]}"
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
        self._events[ev.event_id] = ev
        self._versions[ver.version_id] = ver
        self._save_registry()
        return ev, ver, target
