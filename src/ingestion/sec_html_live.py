"""Official SEC HTML filing parser with explicit HTML locators (no false PDF page numbers)."""

from __future__ import annotations

import re
import warnings
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
from functools import lru_cache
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


def parse_filing_html(document: str | bytes) -> BeautifulSoup:
    """SEC inline XBRL can declare XML while using HTML tables and links."""
    with warnings.catch_warnings():
        warnings.filterwarnings("ignore", category=XMLParsedAsHTMLWarning)
        return BeautifulSoup(document, "lxml")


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
    soup = parse_filing_html(html_text)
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


# --- Strict Fact-to-HTML-Cell Binding (M6.3: No Loose HTML Block Fallback) ---

@dataclass(frozen=True)
class FactHtmlCellLocator:
    """Verified HTML table cell bound strictly to an XBRL/financial fact."""

    locator_type: str  # "html_table_cell"
    accession: str
    form: str
    filing_date: str
    report_date: str
    official_url: str
    content_sha256: str
    section_heading: str
    table_index: int
    table_row: int
    table_column: int
    row_label: str
    column_header: str
    cell_text: str
    quoted_span: str
    xbrl_concept: str
    context_period: str
    unit: str
    normalized_value: str
    scale_multiplier: int
    binding_method: str  # "inline_xbrl_cell" | "verified_table_cell"


_TABLE_SCALE_PATTERNS: tuple[tuple[re.Pattern[str], int], ...] = (
    (re.compile(r"\bin\s+billions\b", re.I), 1_000_000_000),
    (re.compile(r"\bin\s+millions\b", re.I), 1_000_000),
    (re.compile(r"\bin\s+thousands\b", re.I), 1_000),
)
_CELL_NUMBER_RE = re.compile(r"^\s*\$?\s*(?P<neg>\()?\s*(?P<num>-?\d[\d,]*(?:\.\d+)?)\s*(?P<neg_close>\))?\s*$")

_METRIC_ROW_ALIASES: dict[str, tuple[str, ...]] = {
    "total_assets": ("total assets",),
    "total_liabilities": ("total liabilities",),
    "cash_and_equivalents": ("cash and cash equivalents", "cash and equivalents"),
    "current_assets": ("total current assets", "current assets"),
    "current_liabilities": ("total current liabilities", "current liabilities"),
    "stockholders_equity": (
        "total stockholders' equity",
        "total shareholders' equity",
        "total equity",
        "stockholders' equity",
        "shareholders' equity",
    ),
    "revenue": (
        "total revenue",
        "total revenues",
        "net revenue",
        "net revenues",
        "net sales",
        "revenue",
        "revenues",
    ),
    "cost_of_revenue": (
        "total cost of sales",
        "total cost of revenue",
        "cost of sales",
        "cost of revenue",
        "cost of goods sold",
        "cost of products sold",
    ),
    "gross_profit": ("gross margin", "gross profit"),
    "operating_income": (
        "operating income",
        "income from operations",
        "operating profit",
    ),
    "net_income": ("net income", "net earnings", "net income attributable to"),
    "operating_cash_flow": (
        "net cash provided by operating activities",
        "net cash provided by (used in) operating activities",
        "net cash used in operating activities",
        "cash flows from operating activities",
        "operating cash flow",
    ),
    "capital_expenditures": (
        "capital spending",
        "capital expenditures",
        "additions to property, plant and equipment",
        "acquisition of property and equipment",
        "purchases of property and equipment",
    ),
}

_MONTH_ABBR = {
    1: ("january", "jan"),
    2: ("february", "feb"),
    3: ("march", "mar"),
    4: ("april", "apr"),
    5: ("may",),
    6: ("june", "jun"),
    7: ("july", "jul"),
    8: ("august", "aug"),
    9: ("september", "sep", "sept"),
    10: ("october", "oct"),
    11: ("november", "nov"),
    12: ("december", "dec"),
}


def _detect_table_scale(text: str) -> int:
    for pat, mult in _TABLE_SCALE_PATTERNS:
        if pat.search(text):
            return mult
    return 1


def _parse_cell_decimal(text: str) -> Decimal | None:
    cleaned = _clean_text(text).replace("USD", "").replace("US$", "").strip()
    m = _CELL_NUMBER_RE.match(cleaned)
    if not m:
        return None
    if bool(m.group("neg")) != bool(m.group("neg_close")):
        return None
    try:
        val = Decimal(m.group("num").replace(",", ""))
    except InvalidOperation:
        return None
    if m.group("neg"):
        val = -abs(val)
    return val


def _values_match_at_scale(cell_val: Decimal, normalized_value: Decimal, scale: int) -> bool:
    scaled = cell_val * Decimal(scale)
    if scaled == normalized_value:
        return True
    tolerance = Decimal(scale) / Decimal(2) if scale > 1 else Decimal("0.01")
    return abs(scaled - normalized_value) <= tolerance


def _header_matches_period(header_text: str, period_start: str | None, period_end: str) -> bool:
    low = _clean_text(header_text).casefold()
    if not low:
        return False
    if period_end in low:
        return True
    try:
        end_y, end_m, end_d = (int(p) for p in period_end.split("-"))
    except ValueError:
        return False
    month_tokens = _MONTH_ABBR.get(end_m, ())
    has_year = str(end_y) in low
    has_month = any(re.search(rf"\b{tok}\.?\b", low) for tok in month_tokens)
    has_day = bool(re.search(rf"\b0?{end_d}\b", low))
    if has_year and has_month and has_day:
        return True
    if has_year and not any(
        re.search(rf"\b{tok}\.?\b", low)
        for m_num, toks in _MONTH_ABBR.items()
        if m_num != end_m
        for tok in toks
    ):
        if period_start is not None:
            try:
                from datetime import date as _dt_date
                sy, sm, sd = (int(p) for p in period_start.split("-"))
                days = (_dt_date(end_y, end_m, end_d) - _dt_date(sy, sm, sd)).days + 1
                if days >= 330 and re.search(rf"\b(?:fy\s*)?{end_y}\b", low):
                    return True
            except ValueError:
                pass
        if has_month:
            return True
    return False


def _row_label_matches_metric(row_label: str, metric_id: str, metric_label: str) -> bool:
    norm = re.sub(r"[^a-z0-9'\s]+", " ", _clean_text(row_label).casefold()).strip()
    norm = _WS_RE.sub(" ", norm)
    if not norm:
        return False
    aliases = list(_METRIC_ROW_ALIASES.get(metric_id, ()))
    ml_norm = re.sub(r"[^a-z0-9'\s]+", " ", metric_label.casefold()).strip()
    if ml_norm and ml_norm not in aliases:
        aliases.append(ml_norm)
    for alias in aliases:
        alias_norm = _WS_RE.sub(" ", re.sub(r"[^a-z0-9'\s]+", " ", alias.casefold()).strip())
        if norm == alias_norm or norm.startswith(alias_norm + " "):
            return True
    return False


def _parse_ixbrl_contexts_and_units(soup: BeautifulSoup) -> tuple[dict[str, tuple[str | None, str]], dict[str, str]]:
    contexts: dict[str, tuple[str | None, str]] = {}
    for ctx in soup.find_all(re.compile(r"(?:^|:)context$", re.I)):
        cid = ctx.get("id")
        if not cid:
            continue
        if ctx.find(re.compile(r"(?:^|:)(?:segment|explicitMember|typedMember)$", re.I)) is not None:
            continue
        inst = ctx.find(re.compile(r"(?:^|:)instant$", re.I))
        if inst is not None:
            end_txt = _clean_text(inst.get_text())
            if re.fullmatch(r"\d{4}-\d{2}-\d{2}", end_txt):
                contexts[str(cid)] = (None, end_txt)
                continue
        start_el = ctx.find(re.compile(r"(?:^|:)startDate$", re.I))
        end_el = ctx.find(re.compile(r"(?:^|:)endDate$", re.I))
        if start_el is not None and end_el is not None:
            s_txt = _clean_text(start_el.get_text())
            e_txt = _clean_text(end_el.get_text())
            if re.fullmatch(r"\d{4}-\d{2}-\d{2}", s_txt) and re.fullmatch(r"\d{4}-\d{2}-\d{2}", e_txt):
                contexts[str(cid)] = (s_txt, e_txt)
    units: dict[str, str] = {}
    for u in soup.find_all(re.compile(r"(?:^|:)unit$", re.I)):
        uid = u.get("id")
        if not uid:
            continue
        measure = u.find(re.compile(r"(?:^|:)measure$", re.I))
        if measure is not None:
            m_txt = _clean_text(measure.get_text()).upper().removeprefix("ISO4217:")
            units[str(uid)] = m_txt
    return contexts, units


def _find_preceding_heading(table_tag: Tag, *, default: str) -> str:
    prev = table_tag.find_previous(["h1", "h2", "h3", "h4", "p", "div"])
    checked = 0
    while prev is not None and checked < 12:
        checked += 1
        txt = _clean_text(prev.get_text(" ", strip=True))
        if 3 <= len(txt) <= 180 and (
            prev.name in {"h1", "h2", "h3", "h4"}
            or _STATEMENT_HEADING_RE.match(txt)
            or _ITEM_HEADING_RE.match(txt)
            or re.search(r"\b(?:in\s+millions|in\s+thousands|in\s+billions)\b", txt, re.I)
        ):
            return txt
        prev = prev.find_previous(["h1", "h2", "h3", "h4", "p", "div"])
    return default


@lru_cache(maxsize=14)
def _fact_binding_index(html_bytes: bytes):
    """Build a read-only index reused by every fact binding for these exact bytes."""
    soup = parse_filing_html(html_bytes.decode("utf-8", errors="replace"))
    contexts, units = _parse_ixbrl_contexts_and_units(soup)
    for junk in soup.find_all(["script", "style", "noscript"]):
        junk.decompose()
    tables = soup.find_all("table")
    by_concept: dict[str, list[Tag]] = {}
    for tag in soup.find_all(re.compile(r"(?:^|:)nonfraction$", re.I)):
        by_concept.setdefault(str(tag.get("name") or "").casefold().strip(), []).append(tag)
    return contexts, units, tables, {id(table): i for i, table in enumerate(tables)}, by_concept


def bind_fact_to_html_cell(
    html_bytes: bytes,
    *,
    accession: str,
    form: str,
    filing_date: str,
    report_date: str,
    official_url: str,
    content_sha256: str,
    xbrl_concept: str,
    metric_id: str,
    metric_label: str,
    period_start: str | None,
    period_end: str,
    unit: str,
    normalized_value: Decimal,
) -> FactHtmlCellLocator | None:
    """Strictly bind a verified XBRL fact to its exact HTML table row & column, or return None.

    Never attaches an unverified or loosely matching HTML block.
    """
    contexts, units, tables, table_to_idx, by_concept = _fact_binding_index(html_bytes)

    context_period = f"{period_start}..{period_end}" if period_start else period_end
    target_unit = unit.strip().upper().removeprefix("ISO4217:")
    concept_cf = xbrl_concept.strip().casefold()

    # Pass 1: Strict Inline XBRL <ix:nonFraction> match inside an HTML table cell.
    ix_matches: list[FactHtmlCellLocator] = []
    for ix in by_concept.get(concept_cf, ()):
        ctx_ref = str(ix.get("contextref") or ix.get("contextRef") or "")
        unit_ref = str(ix.get("unitref") or ix.get("unitRef") or "")
        if contexts.get(ctx_ref) != (period_start, period_end) or units.get(unit_ref) != target_unit:
            continue
        raw_num = _parse_cell_decimal(ix.get_text(" ", strip=True))
        if raw_num is None:
            continue
        if str(ix.get("sign") or "").strip() == "-":
            raw_num = -abs(raw_num)
        try:
            scale_pow = int(ix.get("scale") or 0)
        except ValueError:
            scale_pow = 0
        scale_mult = int(Decimal(10) ** scale_pow) if scale_pow >= 0 else 1
        scaled_val = raw_num * (Decimal(10) ** scale_pow)
        if scaled_val != normalized_value:
            continue
        td = ix.find_parent(["td", "th"])
        tr = td.find_parent("tr") if td is not None else None
        tbl = tr.find_parent("table") if tr is not None else None
        if td is None or tr is None or tbl is None:
            continue
        t_idx = table_to_idx.get(id(tbl), 0)
        trs = tbl.find_all("tr")
        r_idx = next((i for i, row in enumerate(trs) if row is tr), 0)
        tds = tr.find_all(["th", "td"])
        c_idx = next((i for i, cell in enumerate(tds) if cell is td), 0)
        row_label = _clean_text(tds[0].get_text(" ", strip=True)) if tds else metric_label
        col_header = ""
        if trs:
            hdr_cells = trs[0].find_all(["th", "td"])
            if c_idx < len(hdr_cells):
                col_header = _clean_text(hdr_cells[c_idx].get_text(" ", strip=True))
        sec_heading = _find_preceding_heading(tbl, default=f"Form {form}")
        cell_text = _clean_text(td.get_text(" ", strip=True))
        ix_matches.append(
            FactHtmlCellLocator(
                locator_type="html_table_cell",
                accession=accession,
                form=form,
                filing_date=filing_date,
                report_date=report_date,
                official_url=official_url,
                content_sha256=content_sha256,
                section_heading=sec_heading,
                table_index=t_idx,
                table_row=r_idx,
                table_column=c_idx,
                row_label=row_label[:140],
                column_header=col_header[:140],
                cell_text=cell_text,
                quoted_span=f"{row_label} | {col_header}: {cell_text}"[:480],
                xbrl_concept=xbrl_concept,
                context_period=context_period,
                unit=target_unit,
                normalized_value=str(normalized_value),
                scale_multiplier=scale_mult,
                binding_method="inline_xbrl_cell",
            )
        )
    if ix_matches:
        return ix_matches[0]

    # Pass 2: Strict HTML table cell match (row label + column period header + scale-verified value).
    table_matches: list[FactHtmlCellLocator] = []
    for t_idx, tbl in enumerate(tables):
        trs = tbl.find_all("tr")
        if len(trs) < 2:
            continue
        sec_heading = _find_preceding_heading(tbl, default=f"Form {form}")
        header_rows_text: list[str] = []
        col_headers: dict[int, str] = {}
        data_start = 0
        for r_idx, tr in enumerate(trs[:4]):
            cells = tr.find_all(["th", "td"])
            texts = [_clean_text(c.get_text(" ", strip=True)) for c in cells]
            row_joined = " ".join(t for t in texts if t)
            has_th = any(c.name == "th" for c in cells)
            looks_header = has_th or bool(
                re.search(r"\b(?:19|20)\d{2}\b|in\s+(?:millions|thousands|billions)|months\s+ended|weeks\s+ended|as\s+of", row_joined, re.I)
            )
            if looks_header and not _row_label_matches_metric(texts[0] if texts else "", metric_id, metric_label):
                header_rows_text.append(row_joined)
                col_pos = 0
                for cell, txt in zip(cells, texts, strict=True):
                    try:
                        span = max(1, int(cell.get("colspan") or 1))
                    except ValueError:
                        span = 1
                    for offset in range(span):
                        if txt:
                            prev = col_headers.get(col_pos + offset, "")
                            col_headers[col_pos + offset] = f"{prev} {txt}".strip()
                    col_pos += span
                data_start = r_idx + 1
            else:
                break

        scale_context = f"{sec_heading} {' '.join(header_rows_text)}"
        scale = _detect_table_scale(scale_context)

        for r_idx in range(data_start, len(trs)):
            cells = trs[r_idx].find_all(["th", "td"])
            if len(cells) < 2:
                continue
            row_label = _clean_text(cells[0].get_text(" ", strip=True))
            if not _row_label_matches_metric(row_label, metric_id, metric_label):
                continue
            col_pos = 0
            for raw_col_idx, cell in enumerate(cells):
                try:
                    span = max(1, int(cell.get("colspan") or 1))
                except ValueError:
                    span = 1
                if raw_col_idx == 0:
                    col_pos += span
                    continue
                cell_text = _clean_text(cell.get_text(" ", strip=True))
                cell_dec = _parse_cell_decimal(cell_text)
                if cell_dec is None:
                    col_pos += span
                    continue
                col_hdr = col_headers.get(col_pos, "") or col_headers.get(raw_col_idx, "")
                if not _header_matches_period(col_hdr, period_start, period_end):
                    col_pos += span
                    continue
                if _values_match_at_scale(cell_dec, normalized_value, scale):
                    table_matches.append(
                        FactHtmlCellLocator(
                            locator_type="html_table_cell",
                            accession=accession,
                            form=form,
                            filing_date=filing_date,
                            report_date=report_date,
                            official_url=official_url,
                            content_sha256=content_sha256,
                            section_heading=sec_heading,
                            table_index=t_idx,
                            table_row=r_idx,
                            table_column=raw_col_idx,
                            row_label=row_label[:140],
                            column_header=col_hdr[:140],
                            cell_text=cell_text,
                            quoted_span=f"{row_label} | {col_hdr}: {cell_text}"[:480],
                            xbrl_concept=xbrl_concept,
                            context_period=context_period,
                            unit=target_unit,
                            normalized_value=str(normalized_value),
                            scale_multiplier=scale,
                            binding_method="verified_table_cell",
                        )
                    )
                col_pos += span

    if len(table_matches) == 1:
        return table_matches[0]
    if len(table_matches) > 1 and len({m.cell_text for m in table_matches}) == 1:
        return table_matches[0]
    return None
