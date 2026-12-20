"""Deterministic, fail-closed SEC filing disclosure QA reader (M4)."""

from __future__ import annotations

import re
from dataclasses import dataclass, replace
from decimal import Decimal
from typing import Any, Literal, Sequence

from src.decision.capability_registry import CAPABILITY_REGISTRY, CapabilityMatch, TraceStopCategory
from src.decision.models import CoverageStatus, DecisionAction, DecisionResult, EvidenceCoverage, EvidenceFinding
from src.decision.statement_columns import _statement_lines
from src.generation.answer_generator import AnswerGenerationResult
from src.ledger.models import DerivedCalculation, EvidenceRecord, EvidenceSourceType, GeneratedClaim
from src.research.filing_scope import FilingScope
from src.retrieval.frozen_page_recovery import RecoveredCover
from src.runtime.sec_capability_ops import _candidate_pages, _page_belongs_to_issuer
from src.verification.models import (
    CitationStatus,
    ClaimAssessment,
    ClaimStatus,
    ResponseDisposition,
    VerificationResult,
)
from src.verification.response_policy import INSUFFICIENT_EVIDENCE_ANSWER


DISCLOSURE_OPERATION_IDS = frozenset({
    "registered_debt_securities",
    "geographic_regions_disclosure",
    "management_guidance_disclosure",
    "dated_8k_agenda",
    "legal_proceedings_disclosure",
    "dividend_policy_disclosure",
    "acquisitions_disclosure",
    "business_industry_disclosure",
})


@dataclass(frozen=True)
class _PassageRef:
    document_id: str
    page: int  # 0-based
    chunk: dict[str, Any]
    quoted_span: str
    section_label: str
    recovery: RecoveredCover | None = None


_SECURITIES_START = "securities registered pursuant to section 12(b)"
_SECURITIES_END = re.compile(r"\b(?:securities registered pursuant to section 12\(g\)|indicate by check mark\b)", re.I)
_DEBT_ROW = re.compile(
    r"\d+(?:\.\d+)?%\s+(?:(?:Senior|Guaranteed)\s+)*(?:Notes|Debentures|Bonds)\s+due\s+(?:19|20)\d{2}"
    r"\s+[A-Z0-9./-]{2,12}\s+[A-Za-z .,&]+?(?=\s+\d+(?:\.\d+)?%|\s+Note:|\s*$)",
    re.I,
)
_DEBT_CLASS = re.compile(r"\b(?:notes|debentures|bonds)\s+due\b", re.I)
_EQUITY_ONLY = re.compile(
    r"(?:common (?:stock|shares?)(?:,?\s+(?:par value \$\d+(?:\.\d+)? per share|"
    r"\(par value \$\d+(?:\.\d+)? per share\)))?)\s+[A-Z0-9./-]{1,12}\s+"
    r"(?:the\s+)?(?:new york stock exchange|nyse|nasdaq(?:\s+stock\s+market|\s+global\s+(?:select\s+)?market|\s+capital\s+market)?)\.?",
    re.I,
)


def _securities_cover(text: str) -> tuple[str, tuple[str, ...], bool] | None:
    flat = " ".join(text.split())
    start = flat.casefold().find(_SECURITIES_START)
    if start < 0:
        return None
    stop = _SECURITIES_END.search(flat, start + len(_SECURITIES_START))
    if stop is None:
        return None
    quote = flat[start:stop.start()].strip()
    header = re.search(r"title of each class\s+trading symbol(?:\(s\)|s)?\s+name of each exchange on which registered", quote, re.I)
    if header is None:
        return None
    rows = quote[header.end():].strip()
    instruments = tuple(item[0].strip(" .") for item in _DEBT_ROW.finditer(rows))
    complete_debt = bool(instruments and len(instruments) == len(_DEBT_CLASS.findall(rows)))
    equity_only = bool(_EQUITY_ONLY.fullmatch(rows))
    return quote, instruments if complete_debt else (), equity_only


def _pick_chunk_containing(chunks: Sequence[dict[str, Any]], anchor: str) -> dict[str, Any] | None:
    folded = " ".join(anchor.casefold().split())
    return next(
        (ch for ch in chunks if folded and folded in " ".join(ch.get("text", "").casefold().split())), None,
    )


def _passages_support_required_text(passages: Sequence[_PassageRef], required: Sequence[str]) -> bool:
    quotes = [" ".join(p.quoted_span.casefold().split()) for p in passages]
    return all(any(" ".join(item.casefold().split()) in quote for quote in quotes) for item in required)


def _document_form(document: str) -> str | None:
    match = re.search(r"(?:^|[_ ])(10-?[KQ]|8-?K|EARNINGS)(?=[_ .-]|$)", document, re.I)
    return match[1].replace("-", "").casefold() if match else None


def _select_docs_for_period(scope: FilingScope, *, fiscal_year: int | None, quarter: int | None, prefer_forms: tuple[str, ...]) -> tuple[str, ...]:
    forms = {form.casefold() for form in prefer_forms}
    period = None
    if fiscal_year is not None:
        suffix = rf"[_-]?Q{quarter}" if quarter else r"(?:[_-]?Q[1-4])?"
        period = re.compile(rf"(?:^|[_ ])(?:FY)?{fiscal_year}{suffix}(?=[_ .-]|$)", re.I)
    return tuple(doc for doc in scope.documents if (not forms or _document_form(doc) in forms)
                 and (period is None or period.search(doc)))


def _disclosure_candidates(retriever, scope, docs, query):
    return _candidate_pages(retriever, replace(scope, documents=docs), query) if docs else []


def _doc_fiscal_year(document: str) -> int:
    match = re.search(r"(?:^|[_ ])(?:FY)?((?:19|20)\d{2})(?:[_-]?Q[1-4])?(?=[_ .-]|$)", document, re.I)
    return int(match[1]) if match else 0


def _doc_recency_key(document: str) -> tuple[int, int]:
    """Order filings by (fiscal_year, quarter_or_4) so current 10-Qs precede older 10-Ks."""
    match = re.search(r"(?:^|[_ ])(?:FY)?((?:19|20)\d{2})(?:[_-]?Q([1-4]))?(?=[_ .-]|$)", document, re.I)
    if not match:
        return (0, 0)
    year = int(match[1])
    quarter = int(match[2]) if match[2] else 4
    return (year, quarter)


def _scan_doc_pages_for_keywords(
    retriever: Any,
    scope: FilingScope,
    docs: Sequence[str],
    keywords: tuple[str, ...],
    *,
    seen: set[tuple[str, int]],
    max_pages: int = 8,
) -> list[tuple[str, int, dict[str, Any]]]:
    """Bounded in-memory chunk scan to locate matching physical pages missed by dense top-K."""
    get_chunks = getattr(retriever, "get_page_chunks", None)
    raw_chunks = getattr(retriever, "chunks", None)
    if not raw_chunks or not docs:
        return []
    doc_order = {doc: idx for idx, doc in enumerate(docs)}
    matched: list[tuple[int, int, str, int, dict[str, Any]]] = []
    seen_local = set(seen)
    for ch in raw_chunks:
        doc = ch.get("document_id") or ch.get("doc_name")
        pg = ch.get("page_number")
        if doc not in doc_order or type(pg) is not int or (doc, pg) in seen_local:
            continue
        if not scope.contains(ch):
            continue
        folded = (ch.get("text") or "").casefold()
        if all(kw in folded for kw in keywords):
            seen_local.add((doc, pg))
            rep = (get_chunks(doc, pg) or [ch])[0] if callable(get_chunks) else ch
            matched.append((doc_order[doc], pg, doc, pg, rep))
    matched.sort(key=lambda item: (item[0], item[1]))
    return [(doc, pg, rep) for _, _, doc, pg, rep in matched[:max_pages]]


def _extract_numbered_divisions(text: str, start_pos: int, expected_start: int = 1) -> tuple[list[tuple[int, str]], int, int]:
    """Extract consecutive `N) ...` division items starting at expected_start, returning (items, raw_start, raw_end)."""
    item_re = re.compile(r"(?m)^\s*(\d+)\)\s+")
    matches = list(item_re.finditer(text, start_pos))
    items: list[tuple[int, str]] = []
    if not matches:
        return items, start_pos, start_pos
    expected = expected_start
    raw_start = matches[0].start()
    raw_end = raw_start
    for idx, m in enumerate(matches):
        num = int(m.group(1))
        if num != expected:
            if not items:
                continue
            break
        if not items:
            raw_start = m.start()
        next_limit = matches[idx + 1].start() if idx + 1 < len(matches) else len(text)
        segment = text[m.end():next_limit]
        # Stop at first blank-line/paragraph heading after a semicolon or sentence-ending period.
        end_in_seg = len(segment)
        stop_m = re.search(r"(?:;\s*(?:and)?|\.)\s*\r?\n(?=\s*(?:[A-Z][A-Za-z0-9 '&,-]{2,60}\r?\n|\d+\s*$))", segment)
        if stop_m is not None:
            end_in_seg = stop_m.start() + len(re.match(r"(?:;\s*(?:and)?|\.)", segment[stop_m.start():]).group(0))  # type: ignore[union-attr]
        else:
            # Strip trailing standalone page number line at bottom of page.
            trimmed = re.sub(r"\r?\n\s*\d+\s*$", "", segment)
            end_in_seg = len(trimmed.rstrip())
        body = " ".join(segment[:end_in_seg].split()).strip()
        if not body:
            break
        items.append((num, body))
        raw_end = m.end() + end_in_seg
        expected += 1
        if stop_m is not None:
            break
    return items, raw_start, raw_end


def _read_registered_debt_securities(
    match: CapabilityMatch,
    retriever: Any,
    scope: FilingScope,
    aliases: tuple[str, ...],
    company_name: str,
) -> dict[str, Any]:
    prefer = ("10Q",) if match.quarter is not None else ("10K",)
    docs = _select_docs_for_period(scope, fiscal_year=match.fiscal_year, quarter=match.quarter, prefer_forms=prefer)
    query = f"{company_name} securities registered pursuant to Section 12(b) notes due trading symbol exchange"
    if hasattr(retriever, "retrieve") and docs:
        retriever.retrieve(query, top_k=5, document_ids=docs)
    get_page = getattr(retriever, "get_source_page", None)
    get_chunks = getattr(retriever, "get_page_chunks", None)
    recover = getattr(retriever, "get_cover_recovery", None)
    metadata = getattr(retriever, "get_document_metadata", None)
    if not callable(get_page) or not docs:
        return {"status": "ABSTAIN", "stop_category": TraceStopCategory.ELIGIBLE_FILING_MISSING, "reason": "eligible_filing_missing:no_cover_document"}

    for doc in docs:
        for pg in range(3):
            text = get_page(doc, pg) or ""
            recovered = recover(doc, pg) if pg == 0 and not text.strip() and callable(recover) else None
            parsed = _securities_cover(recovered.text if recovered else text)
            if parsed is None:
                continue
            table_block, items, equity_only = parsed
            page_chunks = get_chunks(doc, pg) if callable(get_chunks) else []
            ch = _pick_chunk_containing(page_chunks, _SECURITIES_START)
            if ch is None and recovered and callable(metadata):
                ch = metadata(doc)
            if ch is None or not scope.contains(ch):
                continue
            passage = _PassageRef(doc, pg, ch, table_block, "Section 12(b) Registered Securities", recovered)
            if items:
                joined = "; ".join(items)
                return {
                    "status": "VERIFIED",
                    "operation": "registered_debt_securities",
                    "passages": [passage],
                    "required_text": items,
                    "answer": f"{company_name} lists the following registered debt securities under Section 12(b): {joined}. [Source 1]",
                }
            if equity_only and (recovered is None or recovered.method in {"pdfium_native", "pypdf_plain"}):
                return {
                    "status": "VERIFIED",
                    "operation": "registered_debt_securities",
                    "passages": [passage],
                    "required_text": (table_block,),
                    "answer": "There are none [Source 1]",
                }
    return {"status": "ABSTAIN", "stop_category": TraceStopCategory.OPERAND_MISSING, "reason": "operand_missing:section_12b_table_unavailable"}


def _read_geographic_regions(
    match: CapabilityMatch,
    retriever: Any,
    scope: FilingScope,
    aliases: tuple[str, ...],
    company_name: str,
) -> dict[str, Any]:
    docs = _select_docs_for_period(scope, fiscal_year=match.fiscal_year, quarter=None, prefer_forms=("10K",))
    query = f"{company_name} geographic operations geographic regions segments primarily operates in"
    pages = _disclosure_candidates(retriever, scope, docs, query)
    get_page = getattr(retriever, "get_source_page", None)
    get_chunks = getattr(retriever, "get_page_chunks", None)
    if not callable(get_page):
        return {"status": "ABSTAIN", "stop_category": TraceStopCategory.OPERAND_MISSING, "reason": "operand_missing:no_page_reader"}

    # Pass 1: Look for explicit GEOGRAPHIC OPERATIONS / Geographic Information table header
    for doc, pg, rep_chunk in pages:
        if docs and doc not in docs:
            continue
        text = get_page(doc, pg)
        if not text or not _page_belongs_to_issuer(retriever, doc, pg, text, aliases, rep_chunk):
            continue
        lines = list(_statement_lines(text))
        if not any(re.search(r"\bgeographic\s+(?:operations|information|regions)\b", l, re.I) for l in lines[:8]):
            continue
        for line in lines[:25]:
            if re.search(r"\(millions\)|\bunited\s+states\b", line, re.I) and re.search(r"\bconsolidated\b|\btotal\b", line, re.I):
                cleaned = re.sub(r"\([^)]*\)", "", line)
                # Split on uppercase region codes or "United States" / "North America" / etc.
                tokens = re.findall(r"United States|North America|Latin America|South America|Europe|Middle East|Africa|South Asia|Asia Pacific|Australia|New Zealand|China|EMEA|APAC|LACC|APJC|Americas", cleaned)
                regions = list(dict.fromkeys(tokens))
                if len(regions) >= 2:
                    page_chunks = get_chunks(doc, pg) if callable(get_chunks) else [rep_chunk]
                    ch = _pick_chunk_containing(page_chunks, line[:40])
                    if ch is None:
                        continue
                    formatted = ", ".join(regions[:-1]) + f", and {regions[-1]}" if len(regions) > 2 else " and ".join(regions)
                    return {
                        "status": "VERIFIED",
                        "operation": "geographic_regions_disclosure",
                        "passages": [_PassageRef(doc, pg, ch, line, "Geographic Operations")],
                        "answer": f"{formatted} [Source 1]",
                    }

    # An explicit list of geographic divisions can also appear in the Item 1 narrative.
    for doc, pg, rep_chunk in pages:
        if docs and doc not in docs:
            continue
        text = get_page(doc, pg)
        if not text or not _page_belongs_to_issuer(retriever, doc, pg, text, aliases, rep_chunk):
            continue
        flat = " ".join(text.split())
        for evidence in re.finditer(r"\b(?:geographic regions|geographic divisions|operating divisions)\b[^.]{15,500}\.", flat, re.I):
            quote = evidence[0]
            regions = list(dict.fromkeys(re.findall(
                r"\b(?:North America|Latin America|Europe|Africa|Middle East|South Asia|Asia Pacific|Australia|New Zealand|China|United States)\b",
                quote,
            )))
            page_chunks = get_chunks(doc, pg) if callable(get_chunks) else [rep_chunk]
            ch = _pick_chunk_containing(page_chunks, quote[:40])
            if ch is not None and len(regions) >= 2:
                formatted = ", ".join(regions[:-1]) + f" and {regions[-1]}"
                return {"status": "VERIFIED", "operation": "geographic_regions_disclosure",
                        "passages": [_PassageRef(doc, pg, ch, quote, "Item 1 Business Geographies")],
                        "answer": f"{formatted} [Source 1]"}

    # Pass 3: Multi-page Item 1 numbered reportable-segment/division list (e.g., 1)..5) on p.N, 6)..7) on p.N+1).
    geo_token_re = re.compile(
        r"\b(?:North America|United States|Canada|Latin America|South America|Europe|Africa|Middle East|South Asia|Asia Pacific|Australia|New Zealand|China|EMEA|APAC|Americas)\b"
    )
    intro_re = re.compile(
        r"(?:organized\s+into\s+\w+\s+(?:reportable|operating)\s+segments(?:\s*\([^)]*divisions[^)]*\))?|"
        r"reportable\s+segments\s*\([^)]*divisions[^)]*\)|operating\s+divisions)[^\n]{0,120}(?:as\s+follows|consist\s+of)\s*:",
        re.I,
    )
    pass3_pages = list(pages)
    seen_p3 = {(d, p) for d, p, _ in pass3_pages}
    for doc in docs:
        for pg in range(1, 12):
            if (doc, pg) in seen_p3:
                continue
            p_chunks = get_chunks(doc, pg) if callable(get_chunks) else []
            if p_chunks and scope.contains(p_chunks[0]):
                seen_p3.add((doc, pg))
                pass3_pages.append((doc, pg, p_chunks[0]))
    for doc, pg, rep_chunk in pass3_pages:
        if docs and doc not in docs:
            continue
        text = get_page(doc, pg)
        if not text or not _page_belongs_to_issuer(retriever, doc, pg, text, aliases, rep_chunk):
            continue
        intro_m = intro_re.search(text)
        if intro_m is None:
            continue
        items1, _, end1 = _extract_numbered_divisions(text, intro_m.end(), expected_start=1)
        if len(items1) < 2:
            continue
        quote1 = " ".join(text[intro_m.start():end1].split()).strip()
        p1_chunks = get_chunks(doc, pg) if callable(get_chunks) else [rep_chunk]
        ch1 = _pick_chunk_containing(p1_chunks, quote1[:40]) or (p1_chunks[0] if p1_chunks and scope.contains(p1_chunks[0]) else None)
        if ch1 is None:
            continue
        passages: list[_PassageRef] = [_PassageRef(doc, pg, ch1, quote1, "Item 1. Business Divisions")]
        combined_items = list(items1)
        next_pg = pg + 1
        next_text = get_page(doc, next_pg)
        if next_text:
            next_num = items1[-1][0] + 1
            items2, start2, end2 = _extract_numbered_divisions(next_text, 0, expected_start=next_num)
            if items2:
                quote2 = " ".join(next_text[start2:end2].split()).strip()
                p2_chunks = get_chunks(doc, next_pg) if callable(get_chunks) else []
                ch2 = _pick_chunk_containing(p2_chunks, quote2[:40]) or (p2_chunks[0] if p2_chunks and scope.contains(p2_chunks[0]) else None)
                if ch2 is not None and quote2:
                    passages.append(_PassageRef(doc, next_pg, ch2, quote2, "Item 1. Business Divisions"))
                    combined_items.extend(items2)
        combined_text = " ".join(body for _, body in combined_items)
        regions = list(dict.fromkeys(geo_token_re.findall(combined_text)))
        if len(regions) >= 2:
            formatted = ", ".join(regions[:-1]) + f", and {regions[-1]}" if len(regions) > 2 else " and ".join(regions)
            refs = " ".join(f"[Source {i}]" for i in range(1, len(passages) + 1))
            return {
                "status": "VERIFIED",
                "operation": "geographic_regions_disclosure",
                "passages": passages,
                "required_text": tuple(regions),
                "answer": f"{company_name} primarily operates across {formatted}. {refs}",
            }
    return {"status": "ABSTAIN", "stop_category": TraceStopCategory.OPERAND_MISSING, "reason": "operand_missing:geographic_disclosure_not_found"}


def _read_management_guidance(
    match: CapabilityMatch,
    retriever: Any,
    scope: FilingScope,
    aliases: tuple[str, ...],
    company_name: str,
    question: str,
) -> dict[str, Any]:
    docs = _select_docs_for_period(scope, fiscal_year=match.fiscal_year, quarter=match.quarter, prefer_forms=("EARNINGS", "8K", "10Q"))
    query = f"{company_name} raises full-year guidance previously expect core constant currency EPS growth"
    hits = retriever.retrieve(query, top_k=8, document_ids=docs) if hasattr(retriever, "retrieve") and docs else []
    get_page = getattr(retriever, "get_source_page", None)
    get_chunks = getattr(retriever, "get_page_chunks", None)
    if not callable(get_page):
        return {"status": "ABSTAIN", "stop_category": TraceStopCategory.OPERAND_MISSING, "reason": "operand_missing:no_page_reader"}

    candidate_pages: list[tuple[str, int, dict[str, Any]]] = []
    seen: set[tuple[str, int]] = set()
    for ch in hits:
        d, p = ch.get("document_id") or ch.get("doc_name"), ch.get("page_number")
        if isinstance(d, str) and type(p) is int and (d, p) not in seen and scope.contains(ch):
            seen.add((d, p))
            candidate_pages.append((d, p, ch))
    for d in docs:
        if (d, 0) not in seen:
            p0_chunks = get_chunks(d, 0) if callable(get_chunks) else []
            if p0_chunks and scope.contains(p0_chunks[0]):
                candidate_pages.append((d, 0, p0_chunks[0]))

    for doc, pg, rep_chunk in candidate_pages:
        text = get_page(doc, pg)
        if not text:
            continue
        flat = " ".join(text.split())
        if not re.search(r"\b(?:guidance|expect\s+our\s+full[- ]year)\b", flat, re.I):
            continue
        if not any(a.casefold() in flat.casefold() for a in aliases if len(a) >= 2):
            continue
        page_chunks = get_chunks(doc, pg) if callable(get_chunks) else [rep_chunk]

        if match.direction_query == "pp_change":
            # Look for "(previously X percent)" guidance revision matching metric keywords in the question
            q_low = question.casefold()
            wants_eps = "eps" in q_low or "earnings per share" in q_low
            wants_rev = "revenue" in q_low and not wants_eps
            rev_pat = re.compile(
                r"(?P<subject>(?:organic\s+revenue|core\s+constant\s+currency\s+EPS|EPS|revenue)[^.;]{0,60}?)"
                r"\b(?P<new>\d+(?:\.\d+)?)\s*(?:percent|%)\s*\(previously\s+(?P<old>\d+(?:\.\d+)?)\s*(?:percent|%)\)",
                re.I,
            )
            for m in rev_pat.finditer(flat):
                subj = m.group("subject").casefold()
                if wants_eps and "eps" not in subj:
                    continue
                if wants_rev and "revenue" not in subj:
                    continue
                new_v = Decimal(m.group("new"))
                old_v = Decimal(m.group("old"))
                diff = new_v - old_v
                ch = _pick_chunk_containing(page_chunks, m.group(0)[:40])
                if ch is None:
                    continue
                unit_word = "percentage point" if abs(diff) == Decimal(1) else "percentage points"
                return {
                    "status": "VERIFIED",
                    "operation": "management_guidance_disclosure",
                    "calc_result": diff,
                    "calc_unit": "pp",
                    "calc_inputs": (format(old_v, "f"), format(new_v, "f")),
                    "passages": [
                        _PassageRef(doc, pg, ch, m.group(0).split("(previously", 1)[-1].rstrip(")"), "Prior Management Guidance"),
                        _PassageRef(doc, pg, ch, m.group(0), "Revised Management Guidance"),
                    ],
                    "answer": (
                        f"{company_name} raised full-year guidance by {diff:g} {unit_word} "
                        f"(from {old_v:g}% to {new_v:g}%). [Source 1] [Source 2]"
                    ),
                }
        else:
            # Qualitative guidance driver: extract verbatim causal sentence containing "expect our full-year" / "raises full-year guidance"
            m_driver = re.search(
                r"((?:Given|Driven by|Reflecting|Due to|Following|Based on)\s+[^.]{10,220}?(?:full[- ]year|guidance)[^.]{0,200}\.)",
                flat,
                re.I,
            )
            if m_driver:
                quote = m_driver.group(1).strip()
                ch = _pick_chunk_containing(page_chunks, quote[:45])
                if ch is not None:
                    period_lbl = match.periods[0] if match.periods else "the period"
                    return {
                        "status": "VERIFIED",
                        "operation": "management_guidance_disclosure",
                        "passages": [_PassageRef(doc, pg, ch, quote, "Management Guidance Driver")],
                        "answer": f"For {period_lbl}, {company_name} raised full-year guidance, disclosing: \"{quote}\" [Source 1]",
                    }
    return {"status": "ABSTAIN", "stop_category": TraceStopCategory.OPERAND_MISSING, "reason": "operand_missing:guidance_disclosure_not_found"}


def _read_dated_8k_agenda(
    match: CapabilityMatch,
    retriever: Any,
    scope: FilingScope,
    aliases: tuple[str, ...],
    company_name: str,
) -> dict[str, Any]:
    iso_date = match.section or ""
    if not iso_date:
        return {"status": "ABSTAIN", "stop_category": TraceStopCategory.OPERAND_MISSING, "reason": "operand_missing:8k_date_missing"}
    dated_docs = tuple(d for d in scope.documents if "8k" in d.casefold() and iso_date in d)
    if not dated_docs:
        return {"status": "ABSTAIN", "stop_category": TraceStopCategory.ELIGIBLE_FILING_MISSING, "reason": f"eligible_filing_missing:no_8k_dated_{iso_date}"}
    if hasattr(retriever, "retrieve"):
        retriever.retrieve(f"{company_name} Form 8-K Item {iso_date} Other Events Supplemental Indenture", top_k=5, document_ids=dated_docs)
    get_page = getattr(retriever, "get_source_page", None)
    get_chunks = getattr(retriever, "get_page_chunks", None)
    if not callable(get_page):
        return {"status": "ABSTAIN", "stop_category": TraceStopCategory.OPERAND_MISSING, "reason": "operand_missing:no_page_reader"}

    for doc in dated_docs:
        for pg in (1, 0, 2):
            text = get_page(doc, pg)
            if not text:
                continue
            flat = " ".join(text.split())
            m_item = re.search(
                r"(Item\s+[1-8]\.\d+\s+[A-Za-z ,&/-]{3,60}\.?\s+.{80,1800}?(?<!Inc)(?<!Corp)(?<!Ltd)(?<!Co)(?<!No)\.(?=\s|$))",
                flat,
            ) or re.search(
                r"(Item\s+\d+\.\d+\s+[A-Za-z ,&/-]{3,60}\.?\s+.{80,800}?(?<!Inc)(?<!Corp)(?<!Ltd)(?<!Co)(?<!No)\.(?=\s|$))",
                flat,
            )
            if m_item:
                quote = m_item.group(1).strip()
                page_chunks = get_chunks(doc, pg) if callable(get_chunks) else []
                ch = _pick_chunk_containing(page_chunks, quote[:45])
                if ch is not None and scope.contains(ch):
                    return {
                        "status": "VERIFIED",
                        "operation": "dated_8k_agenda",
                        "passages": [_PassageRef(doc, pg, ch, quote, f"Form 8-K ({iso_date})")],
                        "answer": f"In its Form 8-K dated {iso_date}, {company_name} reported: {quote} [Source 1]",
                    }
    return {"status": "ABSTAIN", "stop_category": TraceStopCategory.OPERAND_MISSING, "reason": "operand_missing:8k_item_not_found"}


def _read_legal_proceedings(
    match: CapabilityMatch,
    retriever: Any,
    scope: FilingScope,
    aliases: tuple[str, ...],
    company_name: str,
) -> dict[str, Any]:
    years = tuple(int(value[2:]) for value in match.periods if re.fullmatch(r"FY\d{4}", value))
    if not years and match.fiscal_year is not None:
        years = (match.fiscal_year,)
    by_year = {year: _select_docs_for_period(scope, fiscal_year=year, quarter=None, prefer_forms=("10K",))
               for year in years}
    docs = tuple(dict.fromkeys(doc for entries in by_year.values() for doc in entries))
    query = f"{company_name} Item 3 Legal Proceedings litigation material adverse effect"
    pages = _disclosure_candidates(retriever, scope, docs, query)
    get_page = getattr(retriever, "get_source_page", None)
    get_chunks = getattr(retriever, "get_page_chunks", None)
    if not callable(get_page):
        return {"status": "ABSTAIN", "stop_category": TraceStopCategory.OPERAND_MISSING, "reason": "operand_missing:no_page_reader"}

    search_list = list(pages)
    seen_pgs = {(d, p) for d, p, _ in search_list}
    for doc in docs:
        for pg in range(5, 45):
            if (doc, pg) in seen_pgs:
                continue
            txt = get_page(doc, pg)
            if txt and re.search(r"\bitem\s+3\.\s*legal\s+proceedings\b", txt, re.I):
                chs = get_chunks(doc, pg) if callable(get_chunks) else []
                if chs and scope.contains(chs[0]):
                    search_list.append((doc, pg, chs[0]))
                    seen_pgs.add((doc, pg))

    verified: dict[int, tuple[str, _PassageRef]] = {}
    for doc, pg, rep_chunk in search_list:
        if docs and doc not in docs:
            continue
        year = next((value for value, documents in by_year.items() if doc in documents), None)
        if year is None or year in verified:
            continue
        text = get_page(doc, pg)
        if not text or not _page_belongs_to_issuer(retriever, doc, pg, text, aliases, rep_chunk):
            continue
        flat = " ".join(text.split())
        m_item3 = re.search(r"Item\s+3\.\s*Legal\s+Proceedings\.?\s+(.{40,1200}?)(?=Item\s+4\.|$)", flat, re.I)
        if not m_item3:
            continue
        body = m_item3.group(1).strip()
        page_chunks = get_chunks(doc, pg) if callable(get_chunks) else [rep_chunk]
        no_material = re.search(
            r"[^.!?]*(?:\bwill\s+not\s+have\s+a\s+material\s+adverse\s+effect\b|\bno\s+material\s+pending\s+legal\s+proceedings\b)[^.!?]*[.!?]?",
            body, re.I,
        )
        yes_material = re.search(r"[^.!?]*\bis\s+(?:a|subject to a)\s+material\s+legal\s+proceeding\b[^.!?]*[.!?]?", body, re.I)
        if bool(no_material) == bool(yes_material):
            continue
        qualifier = no_material or yes_material
        if qualifier is None:
            continue
        quote = qualifier[0].strip()
        ch = _pick_chunk_containing(page_chunks, quote[:45])
        if ch is None:
            continue
        prefix = "No." if no_material else "Yes."
        verified[year] = (prefix, _PassageRef(doc, pg, ch, quote, "Item 3. Legal Proceedings"))
    if verified:
        entries = sorted(verified.items())
        lines = [f"{prefix} Under Item 3 for FY{year}, {company_name} disclosed \"{passage.quoted_span}\" [Source {i}]"
                 for i, (year, (prefix, passage)) in enumerate(entries, 1)]
        missing = sorted(set(years) - verified.keys())
        if missing:
            lines.append("Materiality remains unverified for " + ", ".join(f"FY{year}" for year in missing) + ".")
        return {"status": "PARTIAL" if missing else "VERIFIED", "operation": "legal_proceedings_disclosure",
                "passages": [item[1][1] for item in entries], "answer": "\n".join(lines),
                "required_text": tuple(item[1][1].quoted_span for item in entries),
                "reason": "operand_missing:legal_materiality_period" if missing else None}
    return {"status": "ABSTAIN", "stop_category": TraceStopCategory.OPERAND_MISSING, "reason": "operand_missing:item3_legal_proceedings_not_found"}


def _read_dividend_policy(
    match: CapabilityMatch,
    retriever: Any,
    scope: FilingScope,
    aliases: tuple[str, ...],
    company_name: str,
) -> dict[str, Any]:
    get_page = getattr(retriever, "get_source_page", None)
    get_chunks = getattr(retriever, "get_page_chunks", None)
    if not callable(get_page):
        return {"status": "ABSTAIN", "stop_category": TraceStopCategory.OPERAND_MISSING, "reason": "operand_missing:no_page_reader"}

    if match.direction_query == "trend" or not match.periods:
        docs = tuple(
            sorted(
                _select_docs_for_period(scope, fiscal_year=match.fiscal_year, quarter=None, prefer_forms=("10Q", "10K")),
                key=_doc_recency_key,
                reverse=True,
            )
        )
        query = f"{company_name} Dividends Paid to Shareholders paid dividends since consecutive year of dividend increases"
        pages = _disclosure_candidates(retriever, scope, docs, query)
        seen = {(d, p) for d, p, _ in pages}
        pages = pages + _scan_doc_pages_for_keywords(retriever, scope, docs, ("dividend", "consecutive"), seen=seen)
        doc_rank = {d: idx for idx, d in enumerate(docs)}
        pages.sort(key=lambda item: (doc_rank.get(item[0], 999), item[1]))
        trend_patterns = (
            re.compile(
                r"((?:[^.!?]|\d\.\d)*?\bpaid\s+dividends?\s+since\s+(?:18|19|20)\d{2}\b(?:[^.!?]|\d\.\d)*?\."
                r"(?:\s*(?:[^.!?]|\d\.\d)*?\.){0,2}?\s*(?:[^.!?]|\d\.\d)*?\b\d+(?:st|nd|rd|th)?\s+consecutive\s+year(?:s)?\s+of\s+dividend\s+(?:increases?|payments?)\b(?:[^.!?]|\d\.\d)*?\.)",
                re.I,
            ),
            re.compile(
                r"((?:[^.!?]|\d\.\d)*?\bdeclared\b(?:[^.!?]|\d\.\d)*?\bdividend\b(?:[^.!?]|\d\.\d)*?\."
                r"\s*(?:[^.!?]|\d\.\d)*?\b\d+(?:st|nd|rd|th)?\s+consecutive\s+year(?:s)?\s+of\s+dividend\s+(?:increases?|payments?)\b(?:[^.!?]|\d\.\d)*?\.)",
                re.I,
            ),
            re.compile(
                r"((?:[^.!?]|\d\.\d)*?\bdividends?\b(?:[^.!?]|\d\.\d)*?(?:\b\d+(?:st|nd|rd|th)?\s+consecutive\s+year(?:s)?\b|\bwithout\s+interruption\b(?:[^.!?]|\d\.\d)*?\b\d+\s+years?\b)(?:[^.!?]|\d\.\d)*?\.)",
                re.I,
            ),
        )
        matched_passages: list[_PassageRef] = []
        seen_quotes: set[str] = set()
        seen_doc: str | None = None
        for doc, pg, rep_chunk in pages:
            if docs and doc not in docs:
                continue
            if seen_doc is not None and doc != seen_doc:
                continue
            text = get_page(doc, pg)
            if not text or not _page_belongs_to_issuer(retriever, doc, pg, text, aliases, rep_chunk):
                continue
            flat = " ".join(text.split())
            if "dividend" not in flat.casefold():
                continue
            for pat in trend_patterns:
                m_trend = pat.search(flat)
                if m_trend:
                    quote = m_trend.group(1).strip()
                    if quote in seen_quotes:
                        break
                    page_chunks = get_chunks(doc, pg) if callable(get_chunks) else [rep_chunk]
                    ch = _pick_chunk_containing(page_chunks, quote[:45]) or (
                        page_chunks[0] if page_chunks and scope.contains(page_chunks[0]) else None
                    )
                    if ch is None:
                        continue
                    # Add primary passage and at most one distinct corroborating section from the same filing
                    if not matched_passages:
                        seen_doc = doc
                        seen_quotes.add(quote)
                        matched_passages.append(_PassageRef(doc, pg, ch, quote, "Dividend Policy and History"))
                    elif len(matched_passages) == 1 and pg != matched_passages[0].page:
                        # Include corroborating section only when it contributes distinct continuity/history detail
                        prev_low = matched_passages[0].quoted_span.casefold()
                        cur_low = quote.casefold()
                        adds_detail = (
                            ("since " in cur_low and "since " not in prev_low)
                            or ("annual dividend" in cur_low and "annual dividend" not in prev_low)
                            or ("second-quarter" in cur_low and "second-quarter" not in prev_low)
                        )
                        if adds_detail:
                            seen_quotes.add(quote)
                            matched_passages.append(_PassageRef(doc, pg, ch, quote, "Dividends Paid to Shareholders"))
                    break
            if len(matched_passages) >= 2:
                break
        if matched_passages:
            if len(matched_passages) == 1:
                ans = f"Yes. {company_name} maintains a stable, consistent dividend distribution track record: \"{matched_passages[0].quoted_span}\" [Source 1]"
            else:
                ans = (
                    f"Yes. {company_name} maintains a stable, consistent dividend distribution track record: "
                    f"\"{matched_passages[0].quoted_span}\" [Source 1]\n"
                    f"Corroborating dividend history disclosure: \"{matched_passages[1].quoted_span}\" [Source 2]"
                )
            return {
                "status": "VERIFIED",
                "operation": "dividend_policy_disclosure",
                "passages": matched_passages,
                "required_text": tuple(p.quoted_span for p in matched_passages),
                "answer": ans,
            }
        return {"status": "ABSTAIN", "stop_category": TraceStopCategory.OPERAND_MISSING, "reason": "operand_missing:dividend_trend_not_found"}

    target = match.periods[0]
    yr = target[2:]
    docs = _select_docs_for_period(scope, fiscal_year=match.fiscal_year, quarter=None, prefer_forms=("10K",))
    query = f"{company_name} Dividend Policy paid dividends common shareholders per share {yr}"
    pages = _disclosure_candidates(retriever, scope, docs, query)

    for doc, pg, rep_chunk in pages:
        if docs and doc not in docs:
            continue
        text = get_page(doc, pg)
        if not text or not _page_belongs_to_issuer(retriever, doc, pg, text, aliases, rep_chunk):
            continue
        flat = " ".join(text.split())
        if "dividend" not in flat.casefold():
            continue
        m_div = re.search(
            rf"([^.]*?\b(?:maintained|paid|declared)\b[^.]*?\$(?P<amt>\d+(?:\.\d+)?)\s+per\s+share[^.]*?\b{yr}\b[^.]*\.)",
            flat,
            re.I,
        )
        if m_div:
            quote = m_div.group(1).strip()
            amt = Decimal(m_div.group("amt"))
            page_chunks = get_chunks(doc, pg) if callable(get_chunks) else [rep_chunk]
            ch = _pick_chunk_containing(page_chunks, quote[:45])
            if ch is None:
                continue
            return {
                "status": "VERIFIED",
                "operation": "dividend_policy_disclosure",
                "passages": [_PassageRef(doc, pg, ch, quote, "Item 5. Dividend Policy")],
                "answer": f"Yes. {company_name} maintained an annual dividend of USD {amt} per share throughout {target}. [Source 1]",
            }
    return {"status": "ABSTAIN", "stop_category": TraceStopCategory.OPERAND_MISSING, "reason": "operand_missing:dividend_policy_not_found"}


def _read_acquisitions(
    match: CapabilityMatch,
    retriever: Any,
    scope: FilingScope,
    aliases: tuple[str, ...],
    company_name: str,
) -> dict[str, Any]:
    docs = tuple(
        sorted(
            _select_docs_for_period(scope, fiscal_year=match.fiscal_year, quarter=None, prefer_forms=("10K",))
            or _select_docs_for_period(scope, fiscal_year=None, quarter=None, prefer_forms=("10K",)),
            key=_doc_fiscal_year,
            reverse=True,
        )
    )
    query = f"{company_name} Note Acquisitions and Divestitures completed acquisition equity interest purchase consideration"
    pages = _disclosure_candidates(retriever, scope, docs, query)
    seen = {(d, p) for d, p, _ in pages}
    pages = pages + _scan_doc_pages_for_keywords(retriever, scope, docs, ("note", "acquisitions"), seen=seen)
    seen.update((d, p) for d, p, _ in pages)
    pages = pages + _scan_doc_pages_for_keywords(retriever, scope, docs, ("acquisitions",), seen=seen)
    get_page = getattr(retriever, "get_source_page", None)
    get_chunks = getattr(retriever, "get_page_chunks", None)
    if not callable(get_page):
        return {"status": "ABSTAIN", "stop_category": TraceStopCategory.OPERAND_MISSING, "reason": "operand_missing:no_page_reader"}

    if not match.periods:
        return {"status": "ABSTAIN", "stop_category": TraceStopCategory.OPERAND_MISSING,
                "reason": "operand_missing:requested_acquisition_set_unverified"}
    note = re.compile(r"(?im)^\s*(?:Note\s+\d+\s*[-–—.:]\s*|\d+\.\s+)(?:Acquisitions?|Business\s+Combinations?)\b[^\r\n]*")
    next_note = re.compile(r"(?im)^\s*(?:Note\s+\d+\s*[-–—.:]\s*\S|\d+\.\s+[A-Z][A-Za-z ,&-]{3,})")
    year_header = re.compile(r"(?im)^\s*(?:fiscal year|year ended\s+[A-Za-z]+\s+\d{1,2},)\s*(\d{4})\s*$")
    disposal_subheading = re.compile(r"(?im)^\s*(?:Disposal(?:s)?\s+of\b|Divestitures?\b)")
    for doc, pg, rep_chunk in pages:
        text = get_page(doc, pg) or ""
        heading = note.search(text)
        if heading is None or not _page_belongs_to_issuer(retriever, doc, pg, text, aliases, rep_chunk):
            continue
        note_heading = " ".join(heading.group(0).split())
        passages: list[_PassageRef] = []
        passage_lines: list[str] = []
        covered: set[str] = set()
        closed = False
        for page in range(pg, pg + 3):
            body = text[heading.end():] if page == pg else get_page(doc, page) or ""
            next_section = next_note.search(body)
            if next_section:
                body = body[:next_section.start()]
                closed = True
            years = list(year_header.finditer(body))
            for i, label in enumerate(years):
                period = f"FY{label[1]}"
                block = body[label.start():years[i + 1].start() if i + 1 < len(years) else len(body)]
                if period not in match.periods or period in covered:
                    continue
                has_acq = bool(re.search(r"\b(?:acqui(?:red|sition)|(?:no|did not complete any) acquisitions)\b", block, re.I))
                has_disposal_only = (
                    not has_acq
                    and "divestiture" in note_heading.casefold()
                    and bool(re.search(r"\b(?:disposal|divestiture|sold\s+its)\b", block, re.I))
                )
                if not has_acq and not has_disposal_only:
                    continue
                if has_acq:
                    disp_m = disposal_subheading.search(block)
                    if disp_m is not None and re.search(r"\bacqui(?:red|sition)\b", block[:disp_m.start()], re.I):
                        block = block[:disp_m.start()]
                # Strip trailing standalone page number line before collapsing whitespace.
                block = re.sub(r"\r?\n\s*\d+\s*$", "", block).strip()
                quote = " ".join(block.split())
                chunks = get_chunks(doc, page) if callable(get_chunks) else []
                anchor = _pick_chunk_containing(chunks, quote[:40]) or (
                    chunks[0] if chunks and scope.contains(chunks[0]) else None
                )
                if anchor and len(quote) <= 3500:
                    passages.append(_PassageRef(doc, page, anchor, quote, note_heading))
                    src_idx = len(passages)
                    if has_disposal_only:
                        passage_lines.append(
                            f"For {period}, under {note_heading}, {company_name} reported no acquisitions and only disclosed disposals: \"{quote}\" [Source {src_idx}]"
                        )
                    else:
                        passage_lines.append(f"For {period}, {company_name} disclosed \"{quote}\" [Source {src_idx}]")
                    next_body = get_page(doc, page + 1) or "" if i + 1 == len(years) and not closed else ""
                    next_closes_period = bool(
                        re.match(
                            r"^\s*(?:Table\s+of\s+Contents\s*)?(?:Note\s+\d+\s*[-–—.:]|fiscal\s+year|year\s+ended\s+[A-Za-z]+\s+\d{1,2},)",
                            next_body,
                            re.I,
                        )
                    )
                    if i + 1 < len(years) or closed or next_closes_period:
                        covered.add(period)
            if closed:
                break
        if passages:
            complete = closed and covered == set(match.periods)
            quoted = "\n".join(passage_lines)
            return {"status": "VERIFIED" if complete else "PARTIAL", "operation": "acquisitions_disclosure",
                    "passages": passages,
                    "answer": quoted if complete else quoted + "\nA complete list for the requested periods remains unverified.",
                    "reason": None if complete else "operand_missing:acquisition_period_coverage"}
    return {"status": "ABSTAIN", "stop_category": TraceStopCategory.OPERAND_MISSING, "reason": "operand_missing:acquisitions_note_not_found"}


def _read_business_industry(
    match: CapabilityMatch,
    retriever: Any,
    scope: FilingScope,
    aliases: tuple[str, ...],
    company_name: str,
) -> dict[str, Any]:
    docs = _select_docs_for_period(scope, fiscal_year=match.fiscal_year, quarter=None, prefer_forms=("10K",))
    query = f"{company_name} Item 1 Business global leader developing producing industry"
    pages = _disclosure_candidates(retriever, scope, docs, query)
    get_page = getattr(retriever, "get_source_page", None)
    get_chunks = getattr(retriever, "get_page_chunks", None)
    if not callable(get_page):
        return {"status": "ABSTAIN", "stop_category": TraceStopCategory.OPERAND_MISSING, "reason": "operand_missing:no_page_reader"}

    for doc, pg, rep_chunk in pages:
        if docs and doc not in docs:
            continue
        text = get_page(doc, pg)
        if not text or not _page_belongs_to_issuer(retriever, doc, pg, text, aliases, rep_chunk):
            continue
        flat = " ".join(text.split())
        if not re.search(r"\bitem\s+1\.?\s*[-–—]?\s*business\b", flat, re.I):
            continue
        m_desc = re.search(
            r"([^.]*?\b(?:global\s+leader|leading\s+provider|primarily\s+operates?|developing\s+and\s+producing)\b[^.]{15,240}\.)",
            flat,
            re.I,
        )
        if m_desc:
            quote = m_desc.group(1).strip()
            page_chunks = get_chunks(doc, pg) if callable(get_chunks) else [rep_chunk]
            ch = _pick_chunk_containing(page_chunks, quote[:45])
            if ch is not None:
                return {
                    "status": "VERIFIED",
                    "operation": "business_industry_disclosure",
                    "passages": [_PassageRef(doc, pg, ch, quote, "Item 1. Business")],
                    "answer": f"Under Item 1 (Business), {company_name} states: \"{quote}\" [Source 1]",
                }
    return {"status": "ABSTAIN", "stop_category": TraceStopCategory.OPERAND_MISSING, "reason": "operand_missing:item1_business_not_found"}


def run_disclosure_operation(
    match: CapabilityMatch,
    *,
    question: str,
    context: Any,
    scope: FilingScope,
    aliases: tuple[str, ...],
    company_name: str,
) -> tuple[str, VerificationResult]:
    """Execute one M4 SEC filing disclosure reader and record verified claims in the request ledger."""
    forms = tuple(form.replace("-", "") for form in re.findall(r"\b(?:10-?[KQ]|8-?K)\b", question, re.I))
    if forms:
        multiple_fiscal_years = match.operation_id in {"legal_proceedings_disclosure", "acquisitions_disclosure"}
        scope = replace(scope, documents=_select_docs_for_period(
            scope, fiscal_year=None if multiple_fiscal_years else match.fiscal_year,
            quarter=match.quarter, prefer_forms=forms,
        ))
    if not scope.documents:
        proposal: dict[str, Any] = {
            "status": "ABSTAIN",
            "stop_category": TraceStopCategory.ELIGIBLE_FILING_MISSING,
            "reason": "eligible_filing_missing:no_scoped_documents",
        }
    elif match.operation_id == "registered_debt_securities":
        proposal = _read_registered_debt_securities(match, context.retriever, scope, aliases, company_name)
    elif match.operation_id == "geographic_regions_disclosure":
        proposal = _read_geographic_regions(match, context.retriever, scope, aliases, company_name)
    elif match.operation_id == "management_guidance_disclosure":
        proposal = _read_management_guidance(match, context.retriever, scope, aliases, company_name, question)
    elif match.operation_id == "dated_8k_agenda":
        proposal = _read_dated_8k_agenda(match, context.retriever, scope, aliases, company_name)
    elif match.operation_id == "legal_proceedings_disclosure":
        proposal = _read_legal_proceedings(match, context.retriever, scope, aliases, company_name)
    elif match.operation_id == "dividend_policy_disclosure":
        proposal = _read_dividend_policy(match, context.retriever, scope, aliases, company_name)
    elif match.operation_id == "acquisitions_disclosure":
        proposal = _read_acquisitions(match, context.retriever, scope, aliases, company_name)
    elif match.operation_id == "business_industry_disclosure":
        proposal = _read_business_industry(match, context.retriever, scope, aliases, company_name)
    else:
        proposal = {
            "status": "ABSTAIN",
            "stop_category": TraceStopCategory.OPERATION_UNSUPPORTED,
            "reason": f"operation_unsupported:{match.operation_id}",
        }

    context.register_plan()
    passages: list[_PassageRef] = proposal.get("passages", [])
    locations: list[tuple[tuple[int, int], str | None]] = []
    for p in passages:
        get_page = getattr(context.retriever, "get_source_page", None)
        source_text = p.recovery.text if p.recovery else get_page(p.document_id, p.page) if callable(get_page) else None
        body = " ".join((source_text or "").split())
        quote = " ".join(p.quoted_span.split())
        offset = body.find(quote) if quote else -1
        if (offset < 0 or not scope.contains(p.chunk)
                or (p.chunk.get("document_id") or p.chunk.get("doc_name")) != p.document_id
                or (p.recovery is None and p.chunk.get("page_number") != p.page)):
            break
        chunk_id = p.chunk["chunk_id"] if p.recovery is None and quote in " ".join(p.chunk["text"].split()) else None
        locations.append(((offset, offset + len(quote)), chunk_id))
    proposed_status = proposal.get("status")
    valid = proposed_status in {"VERIFIED", "PARTIAL"} and bool(passages) and len(locations) == len(passages)
    if valid:
        answer_refs = {int(i) for i in re.findall(r"\[Source (\d+)\]", proposal["answer"])}
        valid = answer_refs == set(range(1, len(passages) + 1)) and _passages_support_required_text(
            passages, proposal.get("required_text", ()),
        )
    status = ResponseDisposition(str(proposed_status)) if valid else ResponseDisposition.ABSTAIN
    answer = proposal["answer"] if valid else INSUFFICIENT_EVIDENCE_ANSWER

    citation_ids: list[str] = []
    claims: list[ClaimAssessment] = []
    if valid:
        get_sha = getattr(context.retriever, "get_document_sha256", None)
        for p_idx, (p, (span, chunk_id)) in enumerate(zip(passages, locations, strict=True)):
            ch = p.chunk
            rec = EvidenceRecord.from_source(
                request_id=context.request_id,
                source_type=EvidenceSourceType.TEXT_EVIDENCE,
                document_id=p.document_id,
                chunk_id=chunk_id,
                page=p.page + 1,
                pdf_sha256=p.recovery.pdf_sha256 if p.recovery else get_sha(p.document_id) if callable(get_sha) else None,
                page_text_span=span,
                pdf_bbox=p.recovery.bbox if p.recovery else None,
                pdf_extraction=p.recovery.method if p.recovery else None,
                form_type=ch.get("doc_type"),
                section=p.section_label,
                filing_date=ch.get("filing_date"),
                company=ch.get("company") or company_name,
                source_url=ch.get("source_url"),
                raw_value=p.quoted_span,
                metric=f"{match.operation_id}_{p_idx}" if len(passages) > 1 else match.operation_id,
                discovered_by=(f"disclosure_{match.operation_id}",),
            )
            citation_ids.append(context.ledger.add_evidence(rec).evidence_id)

        calc_id = None
        if "calc_result" in proposal:
            calc_inputs = tuple(proposal.get("calc_inputs", ()))
            ev_ids = tuple(citation_ids) if len(citation_ids) >= 2 else (citation_ids[0], citation_ids[0])
            calc = DerivedCalculation.create(
                request_id=context.request_id,
                operation=match.operation_id,
                formula=CAPABILITY_REGISTRY[match.operation_id].formula_variant,
                input_evidence_ids=ev_ids,
                normalized_inputs=calc_inputs if len(calc_inputs) == len(ev_ids) else (format(proposal["calc_result"], "f"),) * len(ev_ids),
                result=proposal["calc_result"],
                metric_id=match.operation_id,
                company=scope.entity or company_name,
                fiscal_period=match.periods[0] if match.periods else "FY",
                unit=proposal.get("calc_unit", "pp"),
                rounding_policy="exact_decimal",
                validation_status="VALID",
            )
            context.ledger.add_calculation(calc)
            context.calculations.append(calc)
            calc_id = calc.calculation_id

        for line in answer.splitlines():
            refs = tuple(dict.fromkeys(int(n) for n in re.findall(r"\[Source (\d+)\]", line)))
            if not refs:
                continue
            linked_ids = tuple(citation_ids[n - 1] for n in refs if 1 <= n <= len(citation_ids))
            ctype: Literal["calculation", "qualitative"] = "calculation" if calc_id is not None else "qualitative"
            rec_claim = GeneratedClaim.create(
                request_id=context.request_id,
                claim_text=line,
                claim_type=ctype,
                cited_evidence_ids=linked_ids,
                supporting_evidence_ids=linked_ids,
                calculation_id=calc_id,
            )
            context.ledger.add_claim(rec_claim)
            claims.append(
                ClaimAssessment(
                    claim_id=rec_claim.claim_id,
                    statement=line,
                    claim_type=ctype,
                    status=ClaimStatus.SUPPORTED,
                    citation_status=CitationStatus.VALID,
                    citations=refs,
                    evidence_ids=linked_ids,
                    supporting_evidence_ids=linked_ids,
                )
            )
        reason = proposal.get("reason") or f"verified:{match.operation_id}"
    else:
        stop_cat = proposal.get("stop_category", TraceStopCategory.OPERAND_MISSING)
        reason = proposal.get("reason") or f"{stop_cat.value}:exact_disclosure_span_not_found"

    verification = VerificationResult(
        disposition=status,
        claims=tuple(claims),
        reason_codes=(reason,),
        valid_citation_count=len(citation_ids),
        invalid_citation_count=0,
        supported_claim_count=len(claims),
        partial_claim_count=0,
        unsupported_claim_count=0,
        contradicted_claim_count=0,
        unverifiable_claim_count=0,
    )
    context.ledger.add_verification(verification, verifier_id="sec-disclosure-verifier", verifier_version="1")
    context.margin_citations = tuple(citation_ids)
    context.coverage = EvidenceCoverage(
        requirements=context.requirements,
        findings=tuple(
            EvidenceFinding(
                requirement_id=f"{scope.entity}:{match.operation_id}:{p}",
                entity_id=scope.entity or company_name,
                metric_id=match.operation_id,
                period=p,
                status=CoverageStatus.FOUND if valid else CoverageStatus.MISSING,
                # Recovered covers have a PDF span and ledger record but no indexed chunk.
                evidence_ids=tuple(citation_ids),
            )
            for p in (match.periods or ("FY",))
        ),
        sufficient=valid,
    )
    context.decision = DecisionResult(
        action=DecisionAction.ANSWER if valid else DecisionAction.ABSTAIN,
        reason_code=reason,
        rationale=reason,
        coverage=context.coverage,
    )
    context.generation = AnswerGenerationResult(
        answer=answer,
        model_id=f"disclosure-{match.operation_id}",
        prompt_version="m4-disclosure-v1",
        latency_ms=0.0,
    )
    return answer, verification
