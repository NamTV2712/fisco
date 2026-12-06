"""Published Vietnam companion disclosures with independent scope and byte identity."""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from datetime import date
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit


DEFAULT_COMPANION_MANIFEST = Path(__file__).resolve().parents[2] / "docs/examples/vn_companion_disclosures.json"
_ROLES = frozenset({"annual_report", "management_explanation", "management_report", "consolidated_assessment"})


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

    def local_path(self, root: Path) -> Path:
        primary = root / "expanded" / self.filename
        return primary if primary.is_file() else root / "raw" / f"{self.sha256}.pdf"

    def as_candidate(self, root: Path) -> dict[str, Any]:
        return {
            "doc_id": self.source_id, "ticker": self.ticker, "market": self.market, "period": self.period,
            "scope": self.scope, "published_date": self.published.isoformat(), "source_role": self.source_role,
            "official_url": self.official_url, "local_path": str(self.local_path(root)), "content_sha256": self.sha256,
        }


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
        if (identity in result or not re.fullmatch(r"[A-Za-z0-9:_-]+", identity)
                or not re.fullmatch(r"[A-Za-z0-9_.-]+\.pdf", filename)
                or not re.fullmatch(r"[0-9a-f]{64}", digest)
                or row["source_role"] not in _ROLES
                or row["scope"] not in {"consolidated", "parent", "separate"}
                or url.scheme != "https" or not url.hostname or url.username or url.password):
            raise ValueError(f"Invalid companion metadata for {identity}")
        result[identity] = VnCompanionDisclosure(
            identity, row["ticker"], row["market"], row["period"], row["scope"], date.fromisoformat(row["published_date"]),
            row["source_role"], row["official_url"], digest, filename,
        )
    return result
