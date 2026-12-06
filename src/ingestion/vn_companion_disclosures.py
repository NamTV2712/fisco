"""Published Vietnam companion disclosures with independent scope and byte identity."""

from __future__ import annotations

import hashlib
import json
import re
from dataclasses import dataclass
from datetime import date
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit


DEFAULT_COMPANION_MANIFEST = Path(__file__).resolve().parents[2] / "docs/examples/vn_companion_disclosures.json"
_ROLES = frozenset({"annual_report", "management_explanation", "management_report", "consolidated_assessment"})
_ACQUISITION_OUTCOMES = frozenset({
    "acquired_hash_verified",
    "unavailable_link_notice",
    "unavailable_http_403",
    "unavailable_missing_pdf",
})


@dataclass(frozen=True)
class VnCompanionDisclosure:
    source_id: str
    ticker: str
    market: str
    period: str
    scope: str
    published: date
    source_role: str
    official_url: str
    sha256: str
    filename: str
    acquisition_outcome: str = "acquired_hash_verified"
    acquisition_note: str = ""

    def local_path(self, root: Path) -> Path:
        primary = root / "expanded" / self.filename
        return primary if primary.is_file() else root / "raw" / f"{self.sha256}.pdf"

    def as_candidate(self, root: Path) -> dict[str, Any]:
        return {
            "doc_id": self.source_id, "ticker": self.ticker, "market": self.market, "period": self.period,
            "scope": self.scope, "published_date": self.published.isoformat(), "source_role": self.source_role,
            "official_url": self.official_url, "local_path": str(self.local_path(root)), "content_sha256": self.sha256,
            "acquisition_outcome": self.acquisition_outcome,
        }


@dataclass(frozen=True)
class VnUnavailableCompanion:
    source_id: str
    ticker: str
    market: str
    period: str
    scope: str
    published: date | None
    source_role: str
    official_url: str
    acquisition_outcome: str
    document_sha256: str | None = None
    note: str = ""


def verify_companion_integrity_and_invalidation(
    doc: VnCompanionDisclosure,
    pdf_path: Path,
    *,
    cached_derived_sha256: str | None = None,
) -> tuple[bool, str]:
    """Verify exact byte SHA-256 integrity and invalidate derived caches on version changes or tampering."""
    if not pdf_path.is_file():
        return False, "missing_local_pdf"
    actual = hashlib.sha256(pdf_path.read_bytes()).hexdigest()
    if actual != doc.sha256:
        return False, "document_sha256_mismatch_invalidated"
    if cached_derived_sha256 is not None and cached_derived_sha256.removeprefix("sha256:") != actual:
        return False, "derived_cache_invalidated_new_version"
    return True, "integrity_verified"


def load_companion_disclosures(path: Path | None) -> dict[str, VnCompanionDisclosure]:
    if path is None or not path.is_file():
        return {}
    payload = json.loads(path.read_bytes())
    if payload.get("schema") != "fisco-vn-companion-disclosures-v1":
        raise ValueError("Unrecognized Vietnam companion manifest")
    result = {}
    for row in payload["documents"]:
        identity = str(row["source_id"])
        filename = str(row["filename"])
        digest = str(row["sha256"]).removeprefix("sha256:")
        url = urlsplit(row["official_url"])
        outcome = str(row.get("acquisition_outcome", "acquired_hash_verified"))
        if (identity in result or not re.fullmatch(r"[A-Za-z0-9:_-]+", identity)
                or not re.fullmatch(r"[A-Za-z0-9_.-]+\.pdf", filename)
                or not re.fullmatch(r"[0-9a-f]{64}", digest)
                or row["source_role"] not in _ROLES
                or row["scope"] not in {"consolidated", "parent", "separate"}
                or outcome not in _ACQUISITION_OUTCOMES
                or url.scheme != "https" or not url.hostname or url.username or url.password):
            raise ValueError(f"Invalid companion metadata for {identity}")
        result[identity] = VnCompanionDisclosure(
            identity, row["ticker"], row["market"], row["period"], row["scope"], date.fromisoformat(row["published_date"]),
            row["source_role"], row["official_url"], digest, filename,
            acquisition_outcome=outcome,
            acquisition_note=str(row.get("acquisition_note", "")),
        )
    return result


def load_unavailable_companions(path: Path | None) -> tuple[VnUnavailableCompanion, ...]:
    if path is None or not path.is_file():
        return ()
    payload = json.loads(path.read_bytes())
    rows: list[VnUnavailableCompanion] = []
    for row in payload.get("unavailable_sources", ()):
        outcome = str(row["acquisition_outcome"])
        if outcome not in _ACQUISITION_OUTCOMES:
            raise ValueError(f"Invalid acquisition outcome: {outcome}")
        pub_raw = row.get("published_date")
        rows.append(VnUnavailableCompanion(
            source_id=str(row["source_id"]),
            ticker=str(row["ticker"]),
            market=str(row["market"]),
            period=str(row["period"]),
            scope=str(row["scope"]),
            published=date.fromisoformat(pub_raw) if pub_raw else None,
            source_role=str(row["source_role"]),
            official_url=str(row["official_url"]),
            acquisition_outcome=outcome,
            document_sha256=None,
            note=str(row.get("acquisition_note", "")),
        ))
    return tuple(rows)
