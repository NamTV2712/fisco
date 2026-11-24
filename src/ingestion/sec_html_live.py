"""Official SEC HTML filing parser with explicit HTML locators (no false PDF page numbers)."""

from __future__ import annotations

import re
import warnings
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
from typing import Iterable

from bs4 import BeautifulSoup, Tag, XMLParsedAsHTMLWarning


_WS_RE = re.compile(r"\s+")
_ITEM_HEADING_RE = re.compile(r"^(?:Item\s+\d+(?:\.\d+)?\b.{0,120}|Note\s+\d+\b.{0,120}|Part\s+[IVX]+\b.{0,80})", re.I)
_STATEMENT_HEADING_RE = re.compile(
    r"^(?:Condensed\s+|Unaudited\s+)?(?:Consolidated\s+)?(?:Statements?\s+of\s+.{3,80}|Balance\s+Sheets?)$",
    re.I,
)
_MONTHS = {
    "january": 1, "february": 2, "march": 3, "april": 4, "may": 5, "june": 6,
    "july": 7, "august": 8, "september": 9, "october": 10, "november": 11, "december": 12,
}
_MONEY_UNIT_MULT = {
    "thousand": Decimal("1000"),
    "thousands": Decimal("1000"),
    "million": Decimal("1000000"),
    "millions": Decimal("1000000"),
    "billion": Decimal("1000000000"),
    "billions": Decimal("1000000000"),
}


@dataclass(frozen=True)
class HtmlEvidenceBlock:
    """One verified block or table row from an official SEC HTML filing."""

    block_id: str
    locator_type: str  # "html_block" | "html_table_row"
    accession: str
    form: str
    filing_date: str
    report_date: str
    official_url: str
    content_sha256: str
    checked_at: str
    section_heading: str
    text: str
    quoted_span: str
    table_row: int | None = None
    table_column: int | None = None
    row_label: str | None = None
    cells: tuple[str, ...] = ()

    def to_citation_dict(self) -> dict:
        return {
            "locator_type": self.locator_type,
            "block_id": self.block_id,
            "accession": self.accession,
            "form": self.form,
            "filing_date": self.filing_date,
            "report_date": self.report_date,
            "section": self.section_heading,
            "quoted_span": self.quoted_span,
            "table_row": self.table_row,
            "table_column": self.table_column,
            "row_label": self.row_label,
            "url": self.official_url,
            "content_sha256": self.content_sha256,
            "checked_at": self.checked_at,
            # Explicitly None for HTML filings so UI never mislabels HTML blocks as PDF pages.
            "page": None,
        }


def _clean_text(text: str) -> str:
    return _WS_RE.sub(" ", text.replace("\xa0", " ")).strip()


def parse_sec_html_blocks(
    html_bytes: bytes,
    *,
    accession: str,
    form: str,
    filing_date: str,
    report_date: str,
    official_url: str,
    content_sha256: str,
    checked_at: str,
    max_blocks: int = 1200,
) -> tuple[HtmlEvidenceBlock, ...]:
    """Parse an official SEC HTML filing or exhibit into explicit section-located blocks and tables."""
    html_text = html_bytes.decode("utf-8", errors="replace")
    with warnings.catch_warnings():
        warnings.filterwarnings("ignore", category=XMLParsedAsHTMLWarning)
        soup = BeautifulSoup(html_text, "lxml")
    for junk in soup.find_all(["script", "style", "noscript"]):
        junk.decompose()
    for hidden in soup.find_all(re.compile(r"hidden$", re.I)):
        hidden.decompose()

    root = soup.body or soup
    section_heading = f"Form {form}"
    blocks: list[HtmlEvidenceBlock] = []
    block_idx = 0
    seen_texts: set[str] = set()

    def _emit(
        *,
        locator_type: str,
        text: str,
        table_row: int | None = None,
        table_column: int | None = None,
        row_label: str | None = None,
        cells: tuple[str, ...] = (),
    ) -> None:
        nonlocal block_idx
        if not text or len(blocks) >= max_blocks:
            return
        dedupe_key = f"{locator_type}:{section_heading}:{text[:200]}"
        if dedupe_key in seen_texts:
            return
        seen_texts.add(dedupe_key)
        block_idx += 1
        blocks.append(
            HtmlEvidenceBlock(
                block_id=f"{accession}:b{block_idx:04d}",
                locator_type=locator_type,
                accession=accession,
                form=form,
                filing_date=filing_date,
                report_date=report_date,
                official_url=official_url,
                content_sha256=content_sha256,
                checked_at=checked_at,
                section_heading=section_heading,
                text=text,
                quoted_span=text[:480],
                table_row=table_row,
                table_column=table_column,
                row_label=row_label,
                cells=cells,
            )
        )

    def _walk(node: Tag) -> None:
        nonlocal section_heading
        if len(blocks) >= max_blocks:
            return
        name = (node.name or "").lower()
        if name == "table":
            rows = node.find_all("tr")
            for row_idx, tr in enumerate(rows):
                raw_cells = [_clean_text(td.get_text(" ", strip=True)) for td in tr.find_all(["th", "td"])]
                non_empty = tuple(c for c in raw_cells if c and c not in {"$", "(", ")", "—", "-"})
                if not non_empty:
                    continue
                joined = " | ".join(non_empty)
                if _ITEM_HEADING_RE.match(joined) and len(joined) <= 140:
                    section_heading = joined
                _emit(
                    locator_type="html_table_row",
                    text=joined,
                    table_row=row_idx,
                    table_column=0,
                    row_label=non_empty[0][:120],
                    cells=non_empty,
                )
            return

        if name in {"h1", "h2", "h3", "h4", "h5", "h6"}:
            heading = _clean_text(node.get_text(" ", strip=True))
            if 3 <= len(heading) <= 180:
                section_heading = heading
                _emit(locator_type="html_block", text=heading)
            return

        if name in {"p", "li"}:
            # Skip paragraphs containing nested tables (handled when walking children).
            if node.find("table") is None:
                text = _clean_text(node.get_text(" ", strip=True))
                if text:
                    if (_ITEM_HEADING_RE.match(text) or _STATEMENT_HEADING_RE.match(text)) and len(text) <= 160:
                        section_heading = text
                    _emit(locator_type="html_block", text=text)
                return

        if name == "div":
            has_block_child = any(
                isinstance(child, Tag) and (child.name or "").lower() in {"p", "div", "table", "h1", "h2", "h3", "h4", "ul", "ol"}
                for child in node.children
            )
            if not has_block_child:
                text = _clean_text(node.get_text(" ", strip=True))
                if text:
                    if (_ITEM_HEADING_RE.match(text) or _STATEMENT_HEADING_RE.match(text)) and len(text) <= 160:
                        section_heading = text
                    _emit(locator_type="html_block", text=text)
                return

        for child in node.children:
            if isinstance(child, Tag):
                _walk(child)

    _walk(root)
    return tuple(blocks)


def search_html_blocks(
    blocks: Iterable[HtmlEvidenceBlock],
    query: str,
    *,
    max_blocks: int = 8,
) -> tuple[HtmlEvidenceBlock, ...]:
    """Deterministically rank HTML blocks by query term overlap for inspection and MCP reads."""
    terms = [t for t in re.findall(r"[a-z0-9]+", query.casefold()) if len(t) >= 3]
    if not terms:
        return tuple(list(blocks)[:max_blocks])
    scored: list[tuple[int, int, HtmlEvidenceBlock]] = []
    for idx, block in enumerate(blocks):
        haystack = f"{block.section_heading} {block.text}".casefold()
        hits = sum(1 for term in set(terms) if term in haystack)
        if hits > 0:
            scored.append((hits, -idx, block))
    scored.sort(key=lambda item: (item[0], item[1]), reverse=True)
    return tuple(item[2] for item in scored[:max_blocks])


# --- Deterministic Credit-Facility Extraction (8-K Item 8.01 / 1.01 & 10-K/10-Q Notes) ---

@dataclass(frozen=True)
class CreditFacilityChangeEvidence:
    facility_name: str
    effective_date: str | None
    old_commitment_usd: Decimal
    new_commitment_usd: Decimal
    increase_usd: Decimal
    currency: str
    old_raw: str
    new_raw: str
    source_block: HtmlEvidenceBlock
    optional_accordion_excluded: bool = False


_AMOUNT_TOKEN = r"(?:USD|US\$|\$)\s*(?P<num>\d[\d,]*(?:\.\d+)?)\s*(?P<unit>billion|million|thousand)?"
_FROM_TO_COMMITMENT_RE = re.compile(
    r"(?:borrowing\s+capacity|commitments?|aggregate\s+(?:principal\s+)?(?:borrowing\s+)?commitments?|"
    r"maximum\s+(?:aggregate\s+)?borrowing\s+(?:capacity|amount)|revolving\s+credit\s+(?:facility|agreement)|"
    r"credit\s+facility|credit\s+agreement)"
    r"[^.;]{0,220}?"
    r"\bfrom\s+(?:USD|US\$|\$)\s*(?P<old_num>\d[\d,]*(?:\.\d+)?)\s*(?P<old_unit>billion|million|thousand)?\s+"
    r"to\s+(?:USD|US\$|\$)\s*(?P<new_num>\d[\d,]*(?:\.\d+)?)\s*(?P<new_unit>billion|million|thousand)?",
    re.I,
)
_INCREASE_NEW_OLD_RE = re.compile(
    r"(?:new|amended|five[- ]year|364[- ]day|revolving)\s+(?:unsecured\s+)?(?:revolving\s+)?credit\s+(?:agreement|facility)"
    r"[^.;]{0,180}?(?:of|up\s+to|providing\s+for|for)\s+(?:USD|US\$|\$)\s*(?P<new_num>\d[\d,]*(?:\.\d+)?)\s*(?P<new_unit>billion|million|thousand)?"
    r"[^.;]{0,260}?(?:replac(?:ed|ing)|supersed(?:ed|ing)|prior|previous|former|existing)[^.;]{0,120}?"
    r"(?:USD|US\$|\$)\s*(?P<old_num>\d[\d,]*(?:\.\d+)?)\s*(?P<old_unit>billion|million|thousand)?",
    re.I,
)
_OPTIONAL_ACCORDION_RE = re.compile(
    r"\b(?:may\s+request|option\s+to\s+increase|accordion|subject\s+to\s+(?:certain\s+)?conditions|"
    r"up\s+to\s+an\s+additional|incremental\s+(?:commitment|facility))\b",
    re.I,
)
_DRAWN_OR_SUBLIMIT_RE = re.compile(
    r"\b(?:drawn|borrowed|borrowings?\s+outstanding|letters?\s+of\s+credit|swingline|sublimit|subfacility)\b",
    re.I,
)
_DATE_PHRASE_RE = re.compile(
    r"\b(?P<month>January|February|March|April|May|June|July|August|September|October|November|December)"
    r"\s+(?P<day>\d{1,2}),\s+(?P<year>(?:19|20)\d{2})\b",
    re.I,
)


def _to_usd(num_str: str, unit: str | None) -> Decimal | None:
    try:
        val = Decimal(num_str.replace(",", ""))
    except InvalidOperation:
        return None
    mult = _MONEY_UNIT_MULT.get((unit or "").casefold(), Decimal(1))
    scaled = val * mult
    if scaled == scaled.to_integral_value():
        return scaled.quantize(Decimal(1))
    return scaled.normalize()


def _normalize_date_phrase(text: str) -> str | None:
    match = _DATE_PHRASE_RE.search(text)
    if not match:
        return None
    month = _MONTHS[match.group("month").casefold()]
    day = int(match.group("day"))
    year = int(match.group("year"))
    return f"{year:04d}-{month:02d}-{day:02d}"


def _sentence_is_accordion_or_sublimit(sentence: str) -> bool:
    return bool(_OPTIONAL_ACCORDION_RE.search(sentence) or _DRAWN_OR_SUBLIMIT_RE.search(sentence))


_TERMINATED_FACILITY_RE = re.compile(
    r"\bterminated\s+(?:the\s+|its\s+)?(?:USD|US\$|\$)\s*(?P<num>\d[\d,]*(?:\.\d+)?)\s*(?P<unit>billion|million|thousand)?\s+"
    r"(?P<name>(?:five[- ]year|5[- ]year|364[- ]day)\s+(?:unsecured\s+)?(?:revolving\s+)?credit\s+(?:agreement|facility))",
    re.I,
)
_ENTERED_FACILITY_RE = re.compile(
    r"\bentered\s+into\s+(?:a\s+)?(?:new\s+)?(?:USD|US\$|\$)\s*(?P<num>\d[\d,]*(?:\.\d+)?)\s*(?P<unit>billion|million|thousand)?\s+"
    r"(?P<name>(?:five[- ]year|5[- ]year|364[- ]day)\s+(?:unsecured\s+)?(?:revolving\s+)?credit\s+(?:agreement|facility))",
    re.I,
)


def _facility_term_key(name: str) -> str:
    low = name.casefold()
    if "five" in low or "5" in low:
        return "five_year"
    if "364" in low:
        return "364_day"
    return "revolving"


def extract_credit_facility_change(
    blocks: Iterable[HtmlEvidenceBlock],
    *,
    target_date: str | None = None,
    facility_qualifier: str | None = None,
) -> CreditFacilityChangeEvidence | None:
    """Extract committed credit-facility increase (new - old) across single or paired paragraphs, excluding accordions/drawn/subfacilities."""
    qualifier_re = re.compile(facility_qualifier, re.I) if facility_qualifier else None
    block_list = list(blocks)

    # Pass 1: Paired terminated + entered paragraphs (standard SEC 8-K Item 8.01 format, e.g. PepsiCo May 30, 2023).
    terminated_by_term: dict[str, tuple[Decimal, str, str, str | None, HtmlEvidenceBlock]] = {}
    entered_by_term: dict[str, tuple[Decimal, str, str, str | None, HtmlEvidenceBlock, bool]] = {}

    for block in block_list:
        text = block.text
        if "credit" not in text.casefold():
            continue
        if qualifier_re and not qualifier_re.search(text):
            continue
        dates_in_block = {
            f"{int(m.group('year')):04d}-{_MONTHS[m.group('month').casefold()]:02d}-{int(m.group('day')):02d}"
            for m in _DATE_PHRASE_RE.finditer(text)
        }
        if target_date and target_date not in dates_in_block:
            continue
        eff = target_date or _normalize_date_phrase(text)
        sentences = re.split(r"(?<=[.!?])\s+(?=[A-Z])", text)
        accordion_seen = any(_OPTIONAL_ACCORDION_RE.search(s) for s in sentences)
        # Inspect first/non-accordion sentence for primary commitment entry/termination.
        for sentence in sentences:
            if _OPTIONAL_ACCORDION_RE.search(sentence):
                continue
            tm = _TERMINATED_FACILITY_RE.search(sentence)
            if tm:
                amt = _to_usd(tm.group("num"), tm.group("unit"))
                if amt is not None:
                    term = _facility_term_key(tm.group("name"))
                    raw = f"USD {tm.group('num')} {tm.group('unit') or ''}".strip()
                    terminated_by_term.setdefault(term, (amt, raw, tm.group("name"), eff, block))
            em = _ENTERED_FACILITY_RE.search(sentence)
            if em:
                amt = _to_usd(em.group("num"), em.group("unit"))
                if amt is not None:
                    term = _facility_term_key(em.group("name"))
                    raw = f"USD {em.group('num')} {em.group('unit') or ''}".strip()
                    entered_by_term.setdefault(term, (amt, raw, em.group("name"), eff, block, accordion_seen))

    for term, (new_usd, new_raw, fac_name, eff, new_block, acc_seen) in entered_by_term.items():
        if term in terminated_by_term:
            old_usd, old_raw, _, old_eff, _ = terminated_by_term[term]
            return CreditFacilityChangeEvidence(
                facility_name=fac_name,
                effective_date=eff or old_eff,
                old_commitment_usd=old_usd,
                new_commitment_usd=new_usd,
                increase_usd=new_usd - old_usd,
                currency="USD",
                old_raw=old_raw,
                new_raw=new_raw,
                source_block=new_block,
                optional_accordion_excluded=acc_seen,
            )

    # Pass 2: Single-paragraph "from $X to $Y" or "new $Y replacing prior $X" phrasing.
    for block in block_list:
        text = block.text
        if "credit" not in text.casefold():
            continue
        if qualifier_re and not qualifier_re.search(text):
            continue
        sentences = re.split(r"(?<=[.!?])\s+(?=[A-Z])", text)
        block_date = _normalize_date_phrase(text)
        if target_date and block_date and block_date != target_date:
            if target_date not in {
                f"{int(m.group('year')):04d}-{_MONTHS[m.group('month').casefold()]:02d}-{int(m.group('day')):02d}"
                for m in _DATE_PHRASE_RE.finditer(text)
            }:
                continue
        elif target_date and block_date is None:
            continue

        accordion_seen = any(_OPTIONAL_ACCORDION_RE.search(s) for s in sentences)

        for sentence in sentences:
            if _sentence_is_accordion_or_sublimit(sentence):
                continue
            m = _FROM_TO_COMMITMENT_RE.search(sentence)
            if not m:
                continue
            old_usd = _to_usd(m.group("old_num"), m.group("old_unit"))
            new_usd = _to_usd(m.group("new_num"), m.group("new_unit"))
            if old_usd is None or new_usd is None:
                continue
            fac_match = re.search(
                r"(five[- ]year\s+(?:unsecured\s+)?(?:revolving\s+)?credit\s+(?:agreement|facility)|"
                r"364[- ]day\s+(?:unsecured\s+)?(?:revolving\s+)?credit\s+(?:agreement|facility)|"
                r"revolving\s+credit\s+(?:agreement|facility))",
                text,
                re.I,
            )
            facility_name = fac_match.group(1) if fac_match else "Credit Facility"
            return CreditFacilityChangeEvidence(
                facility_name=facility_name,
                effective_date=target_date or block_date,
                old_commitment_usd=old_usd,
                new_commitment_usd=new_usd,
                increase_usd=new_usd - old_usd,
                currency="USD",
                old_raw=f"USD {m.group('old_num')} {m.group('old_unit') or ''}".strip(),
                new_raw=f"USD {m.group('new_num')} {m.group('new_unit') or ''}".strip(),
                source_block=block,
                optional_accordion_excluded=accordion_seen,
            )

        non_accordion = " ".join(s for s in sentences if not _sentence_is_accordion_or_sublimit(s))
        m2 = _INCREASE_NEW_OLD_RE.search(non_accordion)
        if m2:
            old_usd = _to_usd(m2.group("old_num"), m2.group("old_unit"))
            new_usd = _to_usd(m2.group("new_num"), m2.group("new_unit"))
            if old_usd is not None and new_usd is not None:
                fac_match = re.search(
                    r"(five[- ]year\s+(?:unsecured\s+)?(?:revolving\s+)?credit\s+(?:agreement|facility)|"
                    r"364[- ]day\s+(?:unsecured\s+)?(?:revolving\s+)?credit\s+(?:agreement|facility)|"
                    r"revolving\s+credit\s+(?:agreement|facility))",
                    non_accordion,
                    re.I,
                )
                facility_name = fac_match.group(1) if fac_match else "Credit Facility"
                return CreditFacilityChangeEvidence(
                    facility_name=facility_name,
                    effective_date=target_date or block_date,
                    old_commitment_usd=old_usd,
                    new_commitment_usd=new_usd,
                    increase_usd=new_usd - old_usd,
                    currency="USD",
                    old_raw=f"USD {m2.group('old_num')} {m2.group('old_unit') or ''}".strip(),
                    new_raw=f"USD {m2.group('new_num')} {m2.group('new_unit') or ''}".strip(),
                    source_block=block,
                    optional_accordion_excluded=accordion_seen,
                )

    return None
