"""M12.1 Structure-preserving SEC HTML filing indexer for MD&A margin-bridge evidence.

Preserves:
- Heading hierarchy (`Part I` vs `Part II`, `Item 2` MD&A vs `Part II Item 2` equity sales,
  `Item 7` MD&A for 10-K, `Item 1A` Risk Factors) so retrieval scopes cleanly to MD&A.
- Period scope headings (`Three Months Ended ...`, `Six Months Ended ...`, `Fiscal Year Ended ...`)
  so quarterly and YTD disclosures are never silently merged.
- Narrative lead-ins grouped with contiguous bullet items across `"partially offset by:"` clauses,
  skipping running page-break footers (e.g., `"The Procter & Gamble Company 21"` or bare page numbers).
- Tables with their preceding caption, column headers, structured rows, and linked footnotes
  (e.g., `(1) Productivity includes overall manufacturing-related costs...`).
"""

from __future__ import annotations

import hashlib
import re
import warnings
from dataclasses import dataclass
from typing import Any

from bs4 import BeautifulSoup, Tag, XMLParsedAsHTMLWarning


INDEXER_VERSION = "mda-indexer-v1"

_WS_RE = re.compile(r"\s+")
_PART_RE = re.compile(r"^\s*PART\s+([IVX]+)\b(.*)$", re.I)
_ITEM_RE = re.compile(r"^\s*ITEM\s+(\d+[A-Z]?)\b[\.\-:\s]*(.*)$", re.I)
_MDA_HEADING_RE = re.compile(
    r"\b(?:management['’]?s\s+discussion\s+and\s+analysis|md&a|results\s+of\s+operations)\b",
    re.I,
)
_RISK_HEADING_RE = re.compile(r"\brisk\s+factors\b", re.I)
_THREE_MONTHS_RE = re.compile(
    r"\b(?:three\s+months\s+ended|first\s+quarter|second\s+quarter|third\s+quarter|fourth\s+quarter|"
    r"for\s+the\s+quarter|quarterly\s+results|q[1-4]\s+fy?\d{2,4})\b",
    re.I,
)
_SIX_MONTHS_RE = re.compile(r"\b(?:six\s+months\s+ended|first\s+half|six[- ]month\s+period|year[- ]to[- ]date|ytd)\b", re.I)
_NINE_MONTHS_RE = re.compile(r"\b(?:nine\s+months\s+ended|nine[- ]month\s+period)\b", re.I)
_TWELVE_MONTHS_RE = re.compile(r"\b(?:twelve\s+months\s+ended|fiscal\s+year\s+ended|year\s+ended)\b", re.I)
_BULLET_PREFIX_RE = re.compile(r"^(?:[•●▪■◦\-–—]|\(\s*[a-z0-9]+\s*\))\s*")
_LEAD_IN_RE = re.compile(r"(?:due\s+to|driven\s+by|offset\s+by|reflecting|follows|summarizes?|following)\s*:\s*$", re.I)
_OFFSET_LEAD_IN_RE = re.compile(r"\b(?:partially\s+offset\s+by|offset\s+by|more\s+than\s+offset\s+by)\s*:\s*$", re.I)
_FOOTNOTE_RE = re.compile(r"^\(\s*(\d{1,2})\s*\)\s+\S")
_PAGE_NUMBER_RE = re.compile(r"^(?:page\s+)?\d{1,4}$", re.I)
_RUNNING_HEADER_RE = re.compile(
    r"^(?:table\s+of\s+contents(?:\s+.{0,180})?|[A-Z][A-Za-z0-9&,.\- ]{3,60}\s+\d{1,3})$",
    re.I,
)
_SUBHEADING_KEYWORDS_RE = re.compile(
    r"^(?:gross\s+margin|operating\s+costs?|operating\s+income|net\s+sales|revenue|product\s+gross\s+margin|"
    r"services\s+gross\s+margin|results\s+of\s+operations|overview|segment\s+results|"
    r"three\s+months\s+ended\b.{0,120}|six\s+months\s+ended\b.{0,120}|nine\s+months\s+ended\b.{0,120}|"
    r"fiscal\s+year\s+ended\b.{0,120}|non-operating\s+expenses.*)$",
    re.I,
)


@dataclass(frozen=True)
class FilingEvidenceUnit:
    """One structure-preserving evidence unit extracted from an official SEC HTML filing."""

    unit_id: str
    unit_type: str  # "table_group" | "narrative_group" | "narrative"
    accession: str
    form: str
    filing_date: str
    report_date: str
    official_url: str
    content_sha256: str
    part: str
    item: str
    section_path: str
    heading_hierarchy: tuple[str, ...]
    period_scope: str  # "three_months" | "six_months" | "nine_months" | "fiscal_year" | "unspecified"
    is_mda: bool
    is_risk_factor: bool
    text: str
    table_index: int | None = None
    caption: str | None = None
    column_headers: tuple[str, ...] = ()
    rows: tuple[dict[str, Any], ...] = ()
    footnotes: tuple[str, ...] = ()
    bullets: tuple[dict[str, Any], ...] = ()
    order_index: int = 0

    def locator_label(self) -> str:
        if self.unit_type == "table_group" and self.table_index is not None:
            return f"{self.section_path} [Table {self.table_index}]"
        return f"{self.section_path} [{self.unit_id}]"

    def to_dict(self) -> dict[str, Any]:
        return {
            "unit_id": self.unit_id,
            "unit_type": self.unit_type,
            "accession": self.accession,
            "form": self.form,
            "filing_date": self.filing_date,
            "report_date": self.report_date,
            "official_url": self.official_url,
            "content_sha256": self.content_sha256,
            "part": self.part,
            "item": self.item,
            "section_path": self.section_path,
            "heading_hierarchy": list(self.heading_hierarchy),
            "period_scope": self.period_scope,
            "is_mda": self.is_mda,
            "is_risk_factor": self.is_risk_factor,
            "text": self.text,
            "table_index": self.table_index,
            "caption": self.caption,
            "column_headers": list(self.column_headers),
            "rows": [dict(r) for r in self.rows],
            "footnotes": list(self.footnotes),
            "bullets": [dict(b) for b in self.bullets],
            "order_index": self.order_index,
        }


def _clean_text(text: str) -> str:
    return _WS_RE.sub(" ", text.replace("\xa0", " ").replace("\u200b", "")).strip()


def _is_running_page_noise(text: str) -> bool:
    t = text.strip()
    if not t:
        return True
    if _PAGE_NUMBER_RE.match(t):
        return True
    if t.casefold().startswith("table of contents") and len(t) <= 220:
        return True
    # Running footer like "The Procter & Gamble Company 21" (1-3 digit page number, never a period heading or year!)
    if len(t) <= 75 and _RUNNING_HEADER_RE.match(t) and not _BULLET_PREFIX_RE.match(t) and not _FOOTNOTE_RE.match(t):
        low = t.casefold()
        if not any(kw in low for kw in ("item ", "part ", "margin", "basis", "sales", "costs", "income", "months", "quarter", "ended", "fiscal", "year")):
            return True
    return False


def _detect_period_scope(text: str, current_scope: str) -> str:
    """Detect explicit period-length scope from headings or lead-in sentences."""
    if _SIX_MONTHS_RE.search(text):
        return "six_months"
    if _NINE_MONTHS_RE.search(text):
        return "nine_months"
    if _THREE_MONTHS_RE.search(text):
        return "three_months"
    if _TWELVE_MONTHS_RE.search(text):
        return "fiscal_year"
    return current_scope


def _is_mda_context(form: str, part: str, item: str, headings: list[str]) -> bool:
    """Determine whether the current location is genuinely MD&A (avoiding Part II Item 2 false positives!)."""
    form_up = form.upper()
    part_up = part.upper()
    item_up = item.upper()
    heading_joined = " ".join(headings)
    if _RISK_HEADING_RE.search(heading_joined) or item_up == "ITEM 1A":
        return False
    if form_up.startswith("10-Q"):
        if item_up == "ITEM 2":
            # In a 10-Q, Part II Item 2 is "Unregistered Sales of Equity Securities", NOT MD&A!
            if "PART II" in part_up:
                return False
            return True
        if _MDA_HEADING_RE.search(heading_joined) and "PART II" not in part_up:
            return True
        return False
    if form_up.startswith("10-K"):
        if item_up == "ITEM 7":
            return True
        if _MDA_HEADING_RE.search(heading_joined) and item_up not in {"ITEM 1A", "ITEM 8"}:
            return True
        return False
    return bool(_MDA_HEADING_RE.search(heading_joined))


def _is_risk_context(item: str, headings: list[str]) -> bool:
    return item.upper() == "ITEM 1A" or bool(_RISK_HEADING_RE.search(" ".join(headings)))


def _extract_table_structure(tbl: Tag) -> tuple[tuple[str, ...], tuple[dict[str, Any], ...]]:
    """Extract normalized column headers and row dicts from an HTML table."""
    raw_rows: list[list[str]] = []
    for tr in tbl.find_all("tr"):
        cells = [_clean_text(c.get_text(" ", strip=True)) for c in tr.find_all(["th", "td"])]
        # Merge adjacent "$", "%", "(", ")" tokens cleanly while preserving meaningful cell slots
        merged: list[str] = []
        for c in cells:
            if not c:
                continue
            if c == "%" and merged:
                merged[-1] = f"{merged[-1]}%"
            elif c == "$" and len(merged) >= 0:
                merged.append("$")
            elif merged and merged[-1] == "$":
                merged[-1] = f"${c}"
            elif c == ")" and merged:
                merged[-1] = f"{merged[-1]})"
            else:
                merged.append(c)
        if merged:
            raw_rows.append(merged)

    if not raw_rows:
        return (), ()

    # Heuristic: leading rows with no data percentages/dollar amounts (or single-column title rows) are headers
    header_rows: list[str] = []
    data_start = 0
    for idx, r in enumerate(raw_rows[:4]):
        joined = " | ".join(r)
        has_data_num = any(re.search(r"^\(?\$?\d[\d,]*(?:\.\d+)?\)?%?$", cell) for cell in r[1:])
        if not has_data_num and idx < 3:
            header_rows.append(joined)
            data_start = idx + 1
        else:
            break

    rows_out: list[dict[str, Any]] = []
    for r_idx, r in enumerate(raw_rows):
        rows_out.append(
            {
                "row_index": r_idx,
                "is_header": r_idx < data_start,
                "label": r[0],
                "cells": r,
                "raw_text": " | ".join(r),
            }
        )
    return tuple(header_rows), tuple(rows_out)


def _flatten_dom_items(soup: BeautifulSoup) -> list[dict[str, Any]]:
    """Walk the SEC HTML document in reading order into flat blocks and tables."""
    for junk in soup.find_all(["script", "style", "noscript"]):
        junk.decompose()
    for hidden in soup.find_all(re.compile(r"hidden$", re.I)):
        hidden.decompose()
    # Remove XBRL hidden header blocks (ix:header / ix:hidden)
    for ix_hdr in soup.find_all(re.compile(r"(?:^|:)(?:header|hidden)$", re.I)):
        ix_hdr.decompose()

    root = soup.body or soup
    items: list[dict[str, Any]] = []
    table_counter = 0

    def _walk(node: Tag) -> None:
        nonlocal table_counter
        name = (node.name or "").lower()
        if name == "table":
            # Check if this table is purely a 1-non-empty-row layout wrapper (very common in Workiva/SEC HTML
            # for bullet items, Item/Part headings like ["Item 2.", "MD&A..."], and footnotes like ["(1)", "Productivity..."]).
            trs = node.find_all("tr")
            non_empty_rows = [
                [c for c in (_clean_text(td.get_text(" ", strip=True)) for td in tr.find_all(["th", "td"])) if c]
                for tr in trs
            ]
            non_empty_rows = [r for r in non_empty_rows if r]
            if len(non_empty_rows) == 1:
                non_empty = non_empty_rows[0]
                if len(non_empty) == 2:
                    left, right = non_empty[0], non_empty[1]
                    if left in {"•", "●", "▪", "-", "–", "—", "*"}:
                        items.append({"kind": "bullet", "text": f"• {right}"})
                        return
                    if re.match(r"^(?:Item\s+\d+[A-Z]?|Part\s+[IVX]+)\.?:?$", left, re.I):
                        items.append({"kind": "heading", "text": f"{left} {right}"})
                        return
                    if re.match(r"^\(\s*\d{1,2}\s*\)$", left):
                        items.append({"kind": "text", "text": f"{left} {right}"})
                        return
                if len(non_empty) == 1 and len(non_empty[0]) >= 2:
                    txt = non_empty[0]
                    if _ITEM_RE.match(txt) or _PART_RE.match(txt):
                        items.append({"kind": "heading", "text": txt})
                    else:
                        kind = "bullet" if _BULLET_PREFIX_RE.match(txt) else "text"
                        items.append({"kind": kind, "text": txt})
                    return
            table_idx = table_counter
            table_counter += 1
            headers, rows = _extract_table_structure(node)
            if rows:
                items.append(
                    {
                        "kind": "table",
                        "table_index": table_idx,
                        "column_headers": headers,
                        "rows": rows,
                    }
                )
            return

        if name in {"h1", "h2", "h3", "h4", "h5", "h6"}:
            txt = _clean_text(node.get_text(" ", strip=True))
            if txt:
                items.append({"kind": "heading", "text": txt})
            return

        if name == "li":
            if node.find("table") is None:
                txt = _clean_text(node.get_text(" ", strip=True))
                if txt:
                    if not _BULLET_PREFIX_RE.match(txt):
                        txt = f"• {txt}"
                    items.append({"kind": "bullet", "text": txt})
                return

        if name == "p":
            if node.find("table") is None:
                txt = _clean_text(node.get_text(" ", strip=True))
                if txt:
                    kind = "bullet" if _BULLET_PREFIX_RE.match(txt) else "text"
                    items.append({"kind": kind, "text": txt})
                return

        if name == "div":
            has_block_child = any(
                isinstance(child, Tag)
                and (child.name or "").lower() in {"p", "div", "table", "h1", "h2", "h3", "h4", "h5", "h6", "ul", "ol", "li"}
                for child in node.children
            )
            if not has_block_child:
                txt = _clean_text(node.get_text(" ", strip=True))
                if txt:
                    kind = "bullet" if _BULLET_PREFIX_RE.match(txt) else "text"
                    items.append({"kind": kind, "text": txt})
                return

        for child in node.children:
            if isinstance(child, Tag):
                _walk(child)

    _walk(root)
    return items


def index_sec_html_filing(
    html_bytes: bytes,
    *,
    accession: str,
    form: str,
    filing_date: str,
    report_date: str,
    official_url: str,
    content_sha256: str | None = None,
) -> tuple[FilingEvidenceUnit, ...]:
    """Parse an official SEC HTML filing into structure-preserving MD&A/table/narrative units."""
    sha = content_sha256 or f"sha256:{hashlib.sha256(html_bytes).hexdigest()}"
    html_text = html_bytes.decode("utf-8", errors="replace")
    with warnings.catch_warnings():
        warnings.filterwarnings("ignore", category=XMLParsedAsHTMLWarning)
        soup = BeautifulSoup(html_text, "lxml")

    items = _flatten_dom_items(soup)
    units: list[FilingEvidenceUnit] = []
    unit_seq = 0

    current_part = "Part I"
    current_item = f"Form {form}"
    current_subheading = ""
    current_period_scope = "unspecified"
    last_caption: str | None = None

    def _headings_now() -> tuple[str, ...]:
        parts = [current_part, current_item]
        if current_subheading and current_subheading not in parts:
            parts.append(current_subheading)
        return tuple(p for p in parts if p)

    def _section_path_now() -> str:
        return " > ".join(_headings_now())

    def _update_section_state(text: str, is_explicit_heading: bool = False) -> bool:
        """Update Part / Item / Subheading / Period Scope state; return True if text was purely a heading."""
        nonlocal current_part, current_item, current_subheading, current_period_scope
        # Do not let long body paragraphs rewrite section headers
        if len(text) > 200 and not is_explicit_heading:
            return False

        m_part = _PART_RE.match(text)
        if m_part and len(text) <= 120:
            current_part = f"Part {m_part.group(1).upper()}"
            current_subheading = ""
            return True

        m_item = _ITEM_RE.match(text)
        if m_item and len(text) <= 180:
            item_num = m_item.group(1).upper()
            item_title = m_item.group(2).strip()
            # Ignore TOC lines ending in a page number like "Item 2. Management's Discussion ... 24"
            if re.search(r"\s\d{1,3}$", item_title) and not is_explicit_heading:
                return False
            current_item = f"Item {item_num}"
            if item_title:
                current_subheading = item_title[:120]
            else:
                current_subheading = ""
            current_period_scope = _detect_period_scope(text, current_period_scope)
            return True

        # Period scope headings like "Three Months Ended October 24, 2026 Compared with ..."
        if len(text) <= 180 and (
            _SUBHEADING_KEYWORDS_RE.match(text)
            or ("three months ended" in text.casefold() and len(text) <= 150)
            or ("six months ended" in text.casefold() and len(text) <= 150)
            or ("nine months ended" in text.casefold() and len(text) <= 150)
            or is_explicit_heading
        ):
            # Ignore if it looks like a full sentence explaining a metric change (has "decreased"/"increased" + numbers)
            if not re.search(r"\b(?:decreased|increased|declined|rose)\s+(?:by\s+)?\d", text, re.I):
                current_subheading = text[:140]
                current_period_scope = _detect_period_scope(text, current_period_scope)
                return True

        return False

    i = 0
    n = len(items)
    while i < n:
        it = items[i]
        kind = it["kind"]

        if kind in {"heading", "text"}:
            txt = it["text"]
            if _is_running_page_noise(txt):
                # Still check if a running header mentions MD&A continuation
                if _MDA_HEADING_RE.search(txt) and not _RISK_HEADING_RE.search(txt):
                    if form.upper().startswith("10-Q") and current_part == "Part I":
                        current_item = "Item 2"
                    elif form.upper().startswith("10-K"):
                        current_item = "Item 7"
                i += 1
                continue

            # Update period scope if text explicitly states "Three Months Ended" or "Six Months Ended" even in a table title
            if _SIX_MONTHS_RE.search(txt) and len(txt) <= 180:
                current_period_scope = "six_months"
            elif _NINE_MONTHS_RE.search(txt) and len(txt) <= 180:
                current_period_scope = "nine_months"
            elif _THREE_MONTHS_RE.search(txt) and len(txt) <= 180 and not _SIX_MONTHS_RE.search(txt):
                current_period_scope = "three_months"

            if _update_section_state(txt, is_explicit_heading=(kind == "heading")):
                last_caption = txt
                i += 1
                continue

            # Check if this paragraph is a lead-in to a bullet group (potentially spanning an offset clause & page break!)
            lookahead = i + 1
            while lookahead < n and items[lookahead]["kind"] == "text" and _is_running_page_noise(items[lookahead]["text"]):
                lookahead += 1

            is_bullet_lead_in = (
                lookahead < n
                and items[lookahead]["kind"] == "bullet"
                and (_LEAD_IN_RE.search(txt) or txt.endswith(":"))
            )
            if is_bullet_lead_in:
                group_lines: list[str] = [txt]
                bullets_out: list[dict[str, Any]] = []
                polarity = "primary"
                j = lookahead
                while j < n:
                    nxt = items[j]
                    if nxt["kind"] == "bullet":
                        btxt = nxt["text"]
                        group_lines.append(btxt)
                        bullets_out.append({"polarity_group": polarity, "text": btxt})
                        j += 1
                        continue
                    if nxt["kind"] == "text":
                        ntxt = nxt["text"]
                        if _is_running_page_noise(ntxt):
                            j += 1
                            continue
                        if _OFFSET_LEAD_IN_RE.search(ntxt):
                            polarity = "offset"
                            group_lines.append(ntxt)
                            j += 1
                            continue
                    break

                unit_seq += 1
                headings = _headings_now()
                # Refine period scope directly from the group's own text ("for the quarter" vs "six months")
                local_scope = _detect_period_scope(txt, current_period_scope)
                units.append(
                    FilingEvidenceUnit(
                        unit_id=f"{accession}:u{unit_seq:04d}",
                        unit_type="narrative_group",
                        accession=accession,
                        form=form,
                        filing_date=filing_date,
                        report_date=report_date,
                        official_url=official_url,
                        content_sha256=sha,
                        part=current_part,
                        item=current_item,
                        section_path=_section_path_now(),
                        heading_hierarchy=headings,
                        period_scope=local_scope,
                        is_mda=_is_mda_context(form, current_part, current_item, list(headings)),
                        is_risk_factor=_is_risk_context(current_item, list(headings)),
                        text="\n".join(group_lines),
                        bullets=tuple(bullets_out),
                        order_index=unit_seq,
                    )
                )
                last_caption = None
                i = j
                continue

            # Regular narrative paragraph
            last_caption = txt if (len(txt) <= 320 and (txt.endswith(":") or "following table" in txt.casefold())) else None
            if len(txt) >= 25:
                unit_seq += 1
                headings = _headings_now()
                local_scope = _detect_period_scope(txt, current_period_scope)
                units.append(
                    FilingEvidenceUnit(
                        unit_id=f"{accession}:u{unit_seq:04d}",
                        unit_type="narrative",
                        accession=accession,
                        form=form,
                        filing_date=filing_date,
                        report_date=report_date,
                        official_url=official_url,
                        content_sha256=sha,
                        part=current_part,
                        item=current_item,
                        section_path=_section_path_now(),
                        heading_hierarchy=headings,
                        period_scope=local_scope,
                        is_mda=_is_mda_context(form, current_part, current_item, list(headings)),
                        is_risk_factor=_is_risk_context(current_item, list(headings)),
                        text=txt,
                        order_index=unit_seq,
                    )
                )
            i += 1
            continue

        if kind == "table":
            # Attach immediately following table footnotes like "(1) Productivity includes..."
            footnotes: list[str] = []
            j = i + 1
            while j < n:
                nxt = items[j]
                if nxt["kind"] in {"text", "bullet"}:
                    ntxt = nxt["text"]
                    if _is_running_page_noise(ntxt):
                        j += 1
                        continue
                    if _FOOTNOTE_RE.match(ntxt):
                        footnotes.append(ntxt)
                        j += 1
                        continue
                break

            rows = it["rows"]
            col_headers = it["column_headers"]
            table_lines: list[str] = []
            if last_caption:
                table_lines.append(last_caption)
            for r in rows:
                table_lines.append(r["raw_text"])
            for fn in footnotes:
                table_lines.append(fn)
            full_table_text = "\n".join(table_lines)

            unit_seq += 1
            headings = _headings_now()
            local_scope = _detect_period_scope(full_table_text, current_period_scope)
            units.append(
                FilingEvidenceUnit(
                    unit_id=f"{accession}:t{it['table_index']:03d}",
                    unit_type="table_group",
                    accession=accession,
                    form=form,
                    filing_date=filing_date,
                    report_date=report_date,
                    official_url=official_url,
                    content_sha256=sha,
                    part=current_part,
                    item=current_item,
                    section_path=_section_path_now(),
                    heading_hierarchy=headings,
                    period_scope=local_scope,
                    is_mda=_is_mda_context(form, current_part, current_item, list(headings)),
                    is_risk_factor=_is_risk_context(current_item, list(headings)),
                    text=full_table_text,
                    table_index=it["table_index"],
                    caption=last_caption,
                    column_headers=col_headers,
                    rows=rows,
                    footnotes=tuple(footnotes),
                    order_index=unit_seq,
                )
            )
            last_caption = None
            i = j
            continue

        # Orphan bullet (no lead-in) — emit as narrative
        if kind == "bullet":
            txt = it["text"]
            if len(txt) >= 15:
                unit_seq += 1
                headings = _headings_now()
                units.append(
                    FilingEvidenceUnit(
                        unit_id=f"{accession}:u{unit_seq:04d}",
                        unit_type="narrative",
                        accession=accession,
                        form=form,
                        filing_date=filing_date,
                        report_date=report_date,
                        official_url=official_url,
                        content_sha256=sha,
                        part=current_part,
                        item=current_item,
                        section_path=_section_path_now(),
                        heading_hierarchy=headings,
                        period_scope=_detect_period_scope(txt, current_period_scope),
                        is_mda=_is_mda_context(form, current_part, current_item, list(headings)),
                        is_risk_factor=_is_risk_context(current_item, list(headings)),
                        text=txt,
                        order_index=unit_seq,
                    )
                )
        i += 1

    return tuple(units)
