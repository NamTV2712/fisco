"""Structure-preserving chunk augmentation (section, header path, period, scale, row labels, coordinates)."""

from __future__ import annotations

import re
from typing import Any


_SECTION_RE = re.compile(
    r"(?:Item\s+\d+[A-Z]?\.?\s+[^\n]{3,80}|Note\s+\d+\s*[—–-]\s*[^\n]{3,80}|"
    r"Consolidated\s+Statements?\s+of\s+(?:Income|Operations|Earnings|Cash\s+Flows|Financial\s+Position)|"
    r"Consolidated\s+Balance\s+Sheets?|Reconciliation\s+of\s+[^\n]{5,90})",
    re.I,
)
_SCALE_RE = re.compile(r"\(\s*(?:in\s+)?(?:\$\s*)?(thousands|millions|billions)\b", re.I)
_YEAR_RE = re.compile(r"\b((?:19|20)\d{2})\b")
_FOOTNOTE_RE = re.compile(r"^\s*\(\d+\)\s+.{15,160}", re.M)


def build_structure_preserving_chunks(
    chunks: list[dict[str, Any]],
    pages: dict[tuple[str, int], str],
) -> list[dict[str, Any]]:
    """Return a structure-preserving copy of chunks retaining exact coordinates while attaching table/note metadata."""
    enriched: list[dict[str, Any]] = []
    page_meta_cache: dict[tuple[str, int], dict[str, Any]] = {}
    for ch in chunks:
        doc = ch.get("document_id") or ch.get("doc_name") or ""
        pg = ch.get("page_number")
        key = (doc, pg) if isinstance(doc, str) and isinstance(pg, int) else None
        meta = page_meta_cache.get(key) if key is not None else None
        if meta is None and key is not None:
            physical = pages.get(key, "")
            sec_m = _SECTION_RE.search(physical)
            scale_m = _SCALE_RE.search(physical)
            years = sorted(set(_YEAR_RE.findall(physical[:900])))[-4:]
            fn_m = _FOOTNOTE_RE.search(physical)
            meta = {
                "section_header": " ".join(sec_m.group(0).split())[:96] if sec_m else None,
                "scale": scale_m.group(1).casefold() if scale_m else None,
                "periods": tuple(f"FY{y}" for y in years),
                "adjacent_footnote": " ".join(fn_m.group(0).split())[:140] if fn_m else None,
                "source_coordinates": {"document_id": doc, "page_number": pg},
            }
            page_meta_cache[key] = meta
        row = dict(ch)
        if meta is not None:
            row["structure_metadata"] = meta
            if meta["section_header"] and not row.get("section_path"):
                row["section_path"] = meta["section_header"]
            header_prefix_parts = [p for p in (meta["section_header"], f"scale:{meta['scale']}" if meta["scale"] else None, ",".join(meta["periods"])) if p]
            row["structure_header"] = " | ".join(header_prefix_parts)
        enriched.append(row)
    return enriched


def structure_rerank_score(query: str, chunk: dict[str, Any]) -> float:
    """Lightweight lexical bonus over structure metadata without mutating base dense similarity."""
    meta = chunk.get("structure_metadata") or {}
    if not meta:
        return 0.0
    q_tokens = {tok for tok in re.findall(r"[a-z0-9]{3,}", query.casefold())}
    if not q_tokens:
        return 0.0
    header_text = " ".join(
        str(x) for x in (meta.get("section_header") or "", " ".join(meta.get("periods") or ()), meta.get("adjacent_footnote") or "")
    ).casefold()
    h_tokens = {tok for tok in re.findall(r"[a-z0-9]{3,}", header_text)}
    overlap = len(q_tokens & h_tokens)
    return min(0.18, 0.045 * overlap)
