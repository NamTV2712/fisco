"""Pure-Python Inline XBRL (ix:nonFraction) + Multi-level Table & Footnote Extractor.

Resolves the two measured extraction bottlenecks without requiring heavy external `arelle` installs:
1. Standalone quarterly operands omitted from SEC Company Facts JSON can be rescued directly from
   filing-level Inline XBRL (`ix:nonFraction`) with full contextRef/unitRef/scale/sign resolution.
2. Multi-row table headers (`colspan`/`rowspan`) and Footnotes (`Note N — ...`) are parsed into
   structured composite column labels, normalized numeric cells, and verbatim source locators.
"""

from __future__ import annotations

import re
import warnings
from dataclasses import dataclass
from datetime import date
from decimal import Decimal, InvalidOperation
from typing import Any

from bs4 import BeautifulSoup, Tag, XMLParsedAsHTMLWarning

from src.ingestion.company_facts import METRIC_CONCEPTS

_NUM_CLEAN_RE = re.compile(r"[,$\s€£¥₫]")
_NOTE_HEADING_RE = re.compile(
    r"^\s*(?:note\s+\d+[\w.]*\s*[-—:.]?\s*[^\n]{2,120}|thuyết\s+minh\s+(?:số\s+)?\d+[^\n]{0,120})",
    re.I,
)
_FOOTNOTE_TOPIC_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("segments", re.compile(r"\b(?:segment|geographic|disaggregat|reportable\s+segments?|bộ\s+phận)\b", re.I)),
    ("debt", re.compile(r"\b(?:debt|borrowings?|credit\s+facilit|senior\s+notes?|maturity|vay\s+và\s+nợ)\b", re.I)),
    ("revenue", re.compile(r"\b(?:revenue|contract\s+balances?|deferred\s+revenue|doanh\s+thu)\b", re.I)),
    ("taxes", re.compile(r"\b(?:income\s+tax|deferred\s+tax|effective\s+tax|thuế\s+thu\s+nhập)\b", re.I)),
    ("leases", re.compile(r"\b(?:lease|operating\s+lease|finance\s+lease|thuê\s+tài\s+sản)\b", re.I)),
    ("commitments", re.compile(r"\b(?:commitments?|contingenc|litigation|legal\s+proceedings?)\b", re.I)),
)


@dataclass(frozen=True)
class InlineXbrlFact:
    concept: str
    metric_id: str | None
    value: Decimal
    unit: str
    start_date: str | None
    end_date: str | None
    instant_date: str | None
    duration_days: int | None
    has_dimensions: bool
    context_ref: str
    raw_text: str
    accession: str | None = None
    content_sha256: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "concept": self.concept,
            "metric_id": self.metric_id,
            "value": str(self.value),
            "unit": self.unit,
            "start_date": self.start_date,
            "end_date": self.end_date,
            "instant_date": self.instant_date,
            "duration_days": self.duration_days,
            "has_dimensions": self.has_dimensions,
            "context_ref": self.context_ref,
            "raw_text": self.raw_text,
            "accession": self.accession,
            "content_sha256": self.content_sha256,
        }


def _concept_to_metric_map() -> dict[str, str]:
    mapping: dict[str, str] = {}
    for metric_id, concepts in METRIC_CONCEPTS.items():
        for concept in concepts:
            mapping[concept.casefold()] = metric_id
    return mapping


def _parse_contexts(soup: BeautifulSoup) -> dict[str, dict[str, Any]]:
    contexts: dict[str, dict[str, Any]] = {}
    for ctx in soup.find_all(re.compile(r"^(?:xbrli:)?context$", re.I)):
        cid = ctx.get("id")
        if not cid:
            continue
        start_tag = ctx.find(re.compile(r"^(?:xbrli:)?startdate$", re.I))
        end_tag = ctx.find(re.compile(r"^(?:xbrli:)?enddate$", re.I))
        inst_tag = ctx.find(re.compile(r"^(?:xbrli:)?instant$", re.I))
        seg_tag = ctx.find(re.compile(r"^(?:xbrli:)?segment$", re.I))
        explicit_dim = ctx.find(re.compile(r"^(?:xbrldi:)?(?:explicitmember|typedmember)$", re.I))
        start_s = start_tag.get_text(strip=True) if start_tag else None
        end_s = end_tag.get_text(strip=True) if end_tag else None
        inst_s = inst_tag.get_text(strip=True) if inst_tag else None
        dur: int | None = None
        if start_s and end_s:
            try:
                dur = (date.fromisoformat(end_s) - date.fromisoformat(start_s)).days
            except ValueError:
                dur = None
        contexts[str(cid)] = {
            "start_date": start_s,
            "end_date": end_s,
            "instant_date": inst_s,
            "duration_days": dur,
            "has_dimensions": bool(explicit_dim is not None or (seg_tag is not None and seg_tag.find(True) is not None)),
        }
    return contexts


def _parse_units(soup: BeautifulSoup) -> dict[str, str]:
    units: dict[str, str] = {}
    for unit_tag in soup.find_all(re.compile(r"^(?:xbrli:)?unit$", re.I)):
        uid = unit_tag.get("id")
        if not uid:
            continue
        measure = unit_tag.find(re.compile(r"^(?:xbrli:)?measure$", re.I))
        if measure:
            raw = measure.get_text(strip=True)
            code = raw.split(":", 1)[-1].upper()
            units[str(uid)] = code
    return units


def extract_ixbrl_facts_from_html(
    html_bytes: bytes | str,
    *,
    accession: str | None = None,
    content_sha256: str | None = None,
    consolidated_only: bool = True,
) -> list[InlineXbrlFact]:
    """Extract normalized Inline XBRL `ix:nonFraction` numeric facts with exact Decimal scaling."""
    with warnings.catch_warnings():
        warnings.filterwarnings("ignore", category=XMLParsedAsHTMLWarning)
        soup = BeautifulSoup(html_bytes, "lxml")

    contexts = _parse_contexts(soup)
    units = _parse_units(soup)
    concept_map = _concept_to_metric_map()
    facts: list[InlineXbrlFact] = []

    for tag in soup.find_all(re.compile(r"^(?:ix:)?nonfraction$", re.I)):
        concept = str(tag.get("name") or "").strip()
        ctx_ref = str(tag.get("contextref") or tag.get("contextRef") or "").strip()
        unit_ref = str(tag.get("unitref") or tag.get("unitRef") or "").strip()
        if not concept or ctx_ref not in contexts:
            continue
        ctx = contexts[ctx_ref]
        if consolidated_only and ctx["has_dimensions"]:
            continue

        raw_txt = tag.get_text(" ", strip=True)
        if not raw_txt or raw_txt in {"-", "—", "–"}:
            continue
        cleaned = _NUM_CLEAN_RE.sub("", raw_txt)
        is_paren_neg = cleaned.startswith("(") and cleaned.endswith(")")
        if is_paren_neg:
            cleaned = cleaned[1:-1]
        try:
            num = Decimal(cleaned)
        except InvalidOperation:
            continue

        scale_attr = tag.get("scale")
        if scale_attr is not None and str(scale_attr).strip():
            try:
                num = num * (Decimal(10) ** int(str(scale_attr).strip()))
            except (ValueError, InvalidOperation):
                pass

        sign_attr = str(tag.get("sign") or "").strip()
        if sign_attr == "-" or is_paren_neg:
            num = -abs(num)

        unit_code = units.get(unit_ref, unit_ref.upper() if unit_ref else "UNKNOWN")
        metric_id = concept_map.get(concept.casefold())
        facts.append(
            InlineXbrlFact(
                concept=concept,
                metric_id=metric_id,
                value=num,
                unit=unit_code,
                start_date=ctx["start_date"],
                end_date=ctx["end_date"],
                instant_date=ctx["instant_date"],
                duration_days=ctx["duration_days"],
                has_dimensions=ctx["has_dimensions"],
                context_ref=ctx_ref,
                raw_text=raw_txt,
                accession=accession,
                content_sha256=content_sha256,
            )
        )
    return facts


def resolve_standalone_quarter_from_ixbrl(
    html_bytes: bytes | str,
    *,
    metric_id: str,
    target_end_date: str,
    currency: str = "USD",
    accession: str | None = None,
    content_sha256: str | None = None,
) -> InlineXbrlFact | None:
    """Rescue a missing standalone quarterly (70-115 day) or instant balance-sheet operand from Inline XBRL."""
    facts = extract_ixbrl_facts_from_html(
        html_bytes,
        accession=accession,
        content_sha256=content_sha256,
        consolidated_only=True,
    )
    matches = [
        f
        for f in facts
        if f.metric_id == metric_id
        and f.unit.upper() == currency.upper()
        and (
            (f.end_date == target_end_date and f.duration_days is not None and 70 <= f.duration_days <= 115)
            or (f.instant_date == target_end_date and f.duration_days is None)
        )
    ]
    if not matches:
        return None
    # If all matching consolidated Inline XBRL tags agree on the value, return cleanly; if conflicting, abstain!
    distinct_vals = {m.value for m in matches}
    if len(distinct_vals) > 1:
        return None
    return matches[0]


def _expand_table_grid(table: Tag) -> list[list[str]]:
    """Expand an HTML table resolving colspan & rowspan into a rectangular text matrix."""
    rows = table.find_all("tr")
    grid: list[list[str]] = []
    spans: dict[tuple[int, int], str] = {}

    for r_idx, tr in enumerate(rows):
        row_cells: list[str] = []
        c_idx = 0
        for cell in tr.find_all(["th", "td"], recursive=False):
            while (r_idx, c_idx) in spans:
                row_cells.append(spans.pop((r_idx, c_idx)))
                c_idx += 1
            text = re.sub(r"\s+", " ", cell.get_text(" ", strip=True)).strip()
            try:
                colspan = max(1, min(20, int(cell.get("colspan") or 1)))
            except ValueError:
                colspan = 1
            try:
                rowspan = max(1, min(20, int(cell.get("rowspan") or 1)))
            except ValueError:
                rowspan = 1
            for cs in range(colspan):
                row_cells.append(text)
                for rs in range(1, rowspan):
                    spans[(r_idx + rs, c_idx + cs)] = text
            c_idx += colspan
        while (r_idx, c_idx) in spans:
            row_cells.append(spans.pop((r_idx, c_idx)))
            c_idx += 1
        if any(v for v in row_cells):
            grid.append(row_cells)
    if not grid:
        return []
    max_cols = max(len(r) for r in grid)
    return [r + [""] * (max_cols - len(r)) for r in grid]


def _is_numeric_cell(text: str) -> bool:
    t = text.strip()
    if not t or t in {"-", "—", "–", "$"}:
        return False
    cleaned = _NUM_CLEAN_RE.sub("", t).strip("()%+")
    if not cleaned:
        return False
    try:
        Decimal(cleaned)
        return True
    except InvalidOperation:
        return False


def extract_multilevel_tables_and_footnotes(
    html_bytes: bytes | str,
    *,
    max_tables: int = 30,
    max_footnotes: int = 40,
) -> dict[str, Any]:
    """Extract multi-level header tables (`colspan`/`rowspan` resolved) and structured Footnotes."""
    with warnings.catch_warnings():
        warnings.filterwarnings("ignore", category=XMLParsedAsHTMLWarning)
        soup = BeautifulSoup(html_bytes, "lxml")

    tables_out: list[dict[str, Any]] = []
    for t_idx, tbl in enumerate(soup.find_all("table")):
        if len(tables_out) >= max_tables:
            break
        grid = _expand_table_grid(tbl)
        if len(grid) < 2 or len(grid[0]) < 2:
            continue
        # Identify leading header rows (rows before the first row with numeric data cells)
        header_end = 0
        for idx, row in enumerate(grid[:4]):
            num_count = sum(1 for cell in row[1:] if _is_numeric_cell(cell))
            if num_count >= 1:
                break
            header_end = idx + 1
        if header_end == 0:
            header_end = 1

        ncols = len(grid[0])
        composite_headers: list[str] = []
        for c in range(ncols):
            parts: list[str] = []
            for r in range(header_end):
                val = grid[r][c].strip()
                if val and (not parts or parts[-1] != val):
                    parts.append(val)
            composite_headers.append(" | ".join(parts) if parts else f"col_{c}")

        data_rows: list[dict[str, Any]] = []
        for r_idx, row in enumerate(grid[header_end:], start=header_end):
            row_label = row[0].strip()
            if not row_label:
                continue
            values = {composite_headers[c]: row[c].strip() for c in range(1, ncols) if row[c].strip()}
            if values:
                data_rows.append({"row_index": r_idx, "label": row_label, "values": values})

        if data_rows:
            tables_out.append(
                {
                    "table_index": t_idx,
                    "headers": composite_headers,
                    "header_row_count": header_end,
                    "rows": data_rows,
                }
            )

    # Extract Footnotes (Note N — Title + following paragraph text)
    footnotes_out: list[dict[str, Any]] = []
    blocks = soup.find_all(["h1", "h2", "h3", "h4", "p", "div"])
    idx = 0
    while idx < len(blocks) and len(footnotes_out) < max_footnotes:
        blk = blocks[idx]
        if blk.find(["h1", "h2", "h3", "h4", "p", "table"]):
            idx += 1
            continue
        txt = re.sub(r"\s+", " ", blk.get_text(" ", strip=True)).strip()
        if _NOTE_HEADING_RE.match(txt) and len(txt) <= 180:
            body_parts: list[str] = []
            j = idx + 1
            while j < len(blocks) and len(body_parts) < 4:
                nxt = blocks[j]
                if nxt.find(["p", "table"]):
                    j += 1
                    continue
                nt = re.sub(r"\s+", " ", nxt.get_text(" ", strip=True)).strip()
                if _NOTE_HEADING_RE.match(nt) and len(nt) <= 180:
                    break
                if len(nt) >= 30:
                    body_parts.append(nt[:400])
                j += 1
            combined = f"{txt} {' '.join(body_parts)}"
            topics = [name for name, pat in _FOOTNOTE_TOPIC_PATTERNS if pat.search(combined)]
            footnotes_out.append(
                {
                    "heading": txt,
                    "topics": topics or ["general"],
                    "excerpt": " ".join(body_parts)[:900],
                }
            )
            idx = j
        else:
            idx += 1

    return {
        "schema": "fisco-multilevel-table-footnote-v1",
        "table_count": len(tables_out),
        "footnote_count": len(footnotes_out),
        "tables": tables_out,
        "footnotes": footnotes_out,
    }
