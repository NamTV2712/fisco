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


def _pick_chunk_containing(chunks: Sequence[dict[str, Any]], anchor: str) -> dict[str, Any] | None:
    folded = " ".join(anchor.casefold().split())
    return next(
        (ch for ch in chunks if folded and folded in " ".join(ch.get("text", "").casefold().split())), None,
    )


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
    if not callable(get_page) or not docs:
        return {"status": "ABSTAIN", "stop_category": TraceStopCategory.ELIGIBLE_FILING_MISSING, "reason": "eligible_filing_missing:no_cover_document"}

    for doc in docs:
        for pg in range(3):
            text = get_page(doc, pg)
            if not text:
                continue
            flat = " ".join(text.split())
            low = flat.casefold()
            start = low.find("securities registered pursuant to section 12(b)")
            if start < 0:
                continue
            end = low.find("indicate by check mark", start)
            if end < 0:
                continue  # Incomplete Section 12(b) table -> fail closed!
            table_block = flat[start:end]
            page_chunks = get_chunks(doc, pg) if callable(get_chunks) else []
            ch = _pick_chunk_containing(page_chunks, "securities registered pursuant to section 12(b)")
            if ch is None or not scope.contains(ch):
                continue
            # Extract registered debt rows (Notes due YYYY / Senior Notes / Debentures / Bonds)
            debt_rows = re.findall(
                r"(\d+(?:\.\d+)?%\s+(?:Senior\s+|Guaranteed\s+)?(?:Notes|Debentures|Bonds)\s+due\s+(?:19|20)\d{2}\s+[A-Z0-9./-]{2,12}\s+[A-Za-z .,&]+?(?=\s+\d+(?:\.\d+)?%|\s+Note:|\s*$))",
                table_block,
                re.I,
            )
            if debt_rows:
                items = [re.sub(r"\s+", " ", r).strip(" .") for r in debt_rows]
                joined = "; ".join(items)
                return {
                    "status": "VERIFIED",
                    "operation": "registered_debt_securities",
                    "passages": [_PassageRef(doc, pg, ch, table_block.strip(), "Section 12(b) Registered Securities")],
                    "answer": f"{company_name} lists the following registered debt securities under Section 12(b): {joined}. [Source 1]",
                }
            if re.search(r"\bcommon\s+stock\b", table_block, re.I) and not re.search(r"\b(?:notes\s+due|debentures|bonds)\b", table_block, re.I):
                return {
                    "status": "VERIFIED",
                    "operation": "registered_debt_securities",
                    "passages": [_PassageRef(doc, pg, ch, table_block.strip(), "Section 12(b) Registered Securities")],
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
                    return {
                        "status": "VERIFIED",
                        "operation": "management_guidance_disclosure",
                        "passages": [_PassageRef(doc, pg, ch, quote, "Management Guidance Driver")],
                        "answer": f"Management disclosed: \"{quote}\" [Source 1]",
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
    docs = _select_docs_for_period(scope, fiscal_year=match.fiscal_year, quarter=None, prefer_forms=("10K",))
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

    for doc, pg, rep_chunk in search_list:
        if docs and doc not in docs:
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
        quote = (no_material or yes_material)[0].strip()
        ch = _pick_chunk_containing(page_chunks, quote[:45])
        if ch is None:
            continue
        prefix = "No." if no_material else "Yes."
        return {
            "status": "VERIFIED",
            "operation": "legal_proceedings_disclosure",
            "passages": [_PassageRef(doc, pg, ch, quote, "Item 3. Legal Proceedings")],
            "answer": f"{prefix} Under Item 3 (Legal Proceedings), {company_name} disclosed: \"{quote}\" [Source 1]",
        }
    return {"status": "ABSTAIN", "stop_category": TraceStopCategory.OPERAND_MISSING, "reason": "operand_missing:item3_legal_proceedings_not_found"}


def _read_dividend_policy(
    match: CapabilityMatch,
    retriever: Any,
    scope: FilingScope,
    aliases: tuple[str, ...],
    company_name: str,
) -> dict[str, Any]:
    target = match.periods[0]
    yr = target[2:]
    docs = _select_docs_for_period(scope, fiscal_year=match.fiscal_year, quarter=None, prefer_forms=("10K",))
    query = f"{company_name} Dividend Policy paid dividends common shareholders per share {yr}"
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
    docs = _select_docs_for_period(scope, fiscal_year=match.fiscal_year, quarter=None, prefer_forms=("10K",))
    query = f"{company_name} Note Acquisitions and Divestitures completed acquisition equity interest purchase consideration"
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
        m_note = re.search(r"(Note\s+\d+\s*[-–—]\s*Acquisitions[^.]{0,80}?)\s+(Year\s+ended.{40,420}?\.)", flat, re.I)
        if m_note:
            quote = m_note.group(0)
            # Completeness check: if multiple fiscal years were requested, require all requested years to be covered.
            if len(match.periods) > 1 and not all(p[2:] in quote for p in match.periods):
                continue
            page_chunks = get_chunks(doc, pg) if callable(get_chunks) else [rep_chunk]
            ch = _pick_chunk_containing(page_chunks, m_note.group(1)[:35])
            if ch is not None:
                return {
                    "status": "VERIFIED",
                    "operation": "acquisitions_disclosure",
                    "passages": [_PassageRef(doc, pg, ch, quote, "Acquisitions Note")],
                    "answer": f"{company_name} disclosed in its Acquisitions note: \"{quote}\" [Source 1]",
                }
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
        scope = replace(scope, documents=_select_docs_for_period(
            scope, fiscal_year=match.fiscal_year, quarter=match.quarter, prefer_forms=forms,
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
        body = " ".join((get_page(p.document_id, p.page) or "").split()) if callable(get_page) else ""
        quote = " ".join(p.quoted_span.split())
        offset = body.find(quote) if quote else -1
        if (offset < 0 or not scope.contains(p.chunk)
                or (p.chunk.get("document_id") or p.chunk.get("doc_name")) != p.document_id
                or p.chunk.get("page_number") != p.page):
            break
        chunk_id = p.chunk["chunk_id"] if quote in " ".join(p.chunk["text"].split()) else None
        locations.append(((offset, offset + len(quote)), chunk_id))
    valid = proposal.get("status") == "VERIFIED" and bool(passages) and len(locations) == len(passages)
    status = ResponseDisposition.VERIFIED if valid else ResponseDisposition.ABSTAIN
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
                pdf_sha256=get_sha(p.document_id) if callable(get_sha) else None,
                page_text_span=span,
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
        reason = f"verified:{match.operation_id}"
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
                evidence_ids=tuple(pr.chunk["chunk_id"] for pr in proposal.get("passages", ())) if valid else (),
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
