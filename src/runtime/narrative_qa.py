"""Milestone P1: ALCE-verified Open Narrative QA over official SEC filings (10-K, 10-Q, 8-K).

Retrieves structure-preserving FilingEvidenceUnits scoped to the resolved issuer,
filing period, and relevant sections (Item 1A Risk Factors, Item 2/7 MD&A, Item 3 Legal,
Notes, selected 8-K items), supports one bounded second-hop lookup for explicit
cross-references (e.g. 'See Note 10' or 'Item 1A'), and independently verifies every
released claim for verbatim grounding, issuer/cutoff match, clause kind
(risk_disclosure | forward_looking_guidance | observed_event), negation preservation,
and exact figure grounding. Always preserves the original English verbatim span alongside
English or Vietnamese summary explanations.
"""

from __future__ import annotations

import math
import re
from collections import Counter
from collections.abc import Callable, Sequence
from datetime import date
from typing import Any

from src.ingestion.company_facts import normalize_cik
from src.ingestion.sec_client import FilingMetadata, IssuerMatch
from src.ingestion.sec_corpus import discover_filings
from src.ingestion.sec_mda_indexer import FilingEvidenceUnit, index_sec_html_filing
from src.runtime.live_sec_planner import LiveSecPlan, compute_evidence_fingerprint

NARRATIVE_QA_SCHEMA = "filingscope-narrative-qa-v1"

_WORD_RE = re.compile(r"[a-z0-9]{2,}", re.I)
_SENTENCE_SPLIT_RE = re.compile(r"(?<=[.!?])\s+(?=[A-Z0-9“\"(])")
_NUMBER_RE = re.compile(r"(?:\$|USD\s*)?\d+(?:,\d{3})*(?:\.\d+)?(?:\s*(?:%|percent|billion|million|thousand|bps?|basis\s+points?))?", re.I)
_NEGATION_RE = re.compile(r"\b(?:no|not|never|cannot|can't|unable|without|neither|nor|none|materially\s+less)\b", re.I)
_RISK_CLAUSE_RE = re.compile(
    r"\b(?:risk(?:s)?|uncertaint(?:y|ies)|may\s+(?:adversely|negatively|materially)|could\s+(?:adversely|materially|result)|"
    r"subject\s+to|potential(?:ly)?|might|adverse(?:ly)?\s+(?:affect|impact)|volatilit(?:y|ies)|expose(?:d|s)?)\b",
    re.I,
)
_GUIDANCE_CLAUSE_RE = re.compile(
    r"\b(?:forward[- ]looking|expects?|expected|anticipates?|projects?|guidance|outlook|in\s+future\s+periods?|believes?\s+that\s+future)\b",
    re.I,
)
_CROSS_REF_RE = re.compile(
    r"\b(?:see\s+)?(?:Note\s+(\d+)|Item\s+(1A|1B|2|3|7|7A|8)|Exhibit\s+(99\.\d+))\b",
    re.I,
)

_TOPIC_PRIMARY_ANCHORS: dict[str, tuple[str, ...]] = {
    "gross_margin_drivers": ("gross margin", "gross profit"),
    "tariff_risk": ("tariff", "tariffs", "trade measure", "trade restriction", "import dut", "customs dut"),
    "legal_proceedings": ("litigation", "legal proceeding", "lawsuit", "antitrust", "settlement", "investigation"),
    "supply_chain_risk": ("supply chain", "supplier", "manufacturing", "component shortage", "logistics"),
    "risk_factors": ("risk", "uncertainty", "adversely", "material adverse"),
    "management_outlook": ("expect", "outlook", "guidance", "anticipate", "future period"),
    "business_strategy": ("strategy", "strategic", "artificial intelligence", "platform", "growth"),
}

_TOPIC_KEYWORDS: dict[str, tuple[str, ...]] = {
    "gross_margin_drivers": ("gross", "margin", "profit", "cost", "impact", "charges", "revenue"),
    "tariff_risk": (
        "tariff", "tariffs", "trade", "duties", "import", "customs", "retaliatory",
        "export", "revenue", "sales", "margin", "cost", "adversely", "material",
    ),
    "legal_proceedings": (
        "litigation", "legal", "lawsuit", "antitrust", "proceeding", "settlement",
        "regulatory", "investigation", "doj", "commission", "claim",
    ),
    "supply_chain_risk": (
        "supply", "chain", "supplier", "manufacturing", "component", "logistics",
        "disruption", "shortage", "inventory",
    ),
    "risk_factors": (
        "risk", "uncertainty", "adverse", "macroeconomic", "competition", "cybersecurity", "regulatory",
    ),
    "management_outlook": (
        "outlook", "expect", "expects", "guidance", "future", "upcoming", "quarter", "trend",
    ),
    "business_strategy": (
        "strategy", "artificial", "intelligence", "growth", "investment", "product", "services", "platform",
    ),
}

_STOPWORDS = frozenset({
    "what", "did", "does", "say", "about", "the", "and", "for", "with", "from", "that", "this",
    "into", "over", "were", "was", "are", "how", "why", "who", "when", "where", "which",
    "have", "has", "had", "will", "would", "could", "should", "their", "its", "our", "company",
    "disclose", "disclosed", "disclosure", "mention", "mentioned", "report", "reported", "filing",
    "filings", "quarter", "fiscal", "year", "inc", "corp", "corporation", "management",
    "outcome", "proposal", "held", "policy", "policies", "program", "general", "annual",
})
_OPEN_ANCHOR_GENERIC = frozenset({
    "net", "cash", "total", "common", "income", "equity", "assets", "liabilities",
    "shareholder", "shareholders", "stock", "shares", "billion", "million",
})
_BOILERPLATE_SENTENCE_RE = re.compile(
    r"private\s+securities\s+litigation\s+reform\s+act|"
    r"within\s+the\s+meaning\s+of\s+the\s+(?:private\s+securities\s+litigation\s+)?reform\s+act|"
    r"forward[- ]looking\s+statements?\s+(?:are\s+generally\s+identified|within\s+the\s+meaning)|"
    r"safe\s+harbor\s+provisions?|"
    r"financial\s+accounting\s+standards\s+board\s+issued\s+guidance|"
    r"accounting\s+standards\s+update\s+\(asu\)",
    re.I,
)


def _normalize_ws(text: str) -> str:
    return re.sub(r"\s+", " ", text or "").strip()


def _query_terms(
    question: str,
    topic: str | None,
    *,
    narrative_query: str | None = None,
    exclude_tokens: Sequence[str] = (),
) -> list[str]:
    excluded = {t.casefold() for t in exclude_tokens if t}
    source_text = f"{narrative_query} {question}" if narrative_query else question
    base = [
        w.casefold()
        for w in _WORD_RE.findall(source_text)
        if w.casefold() not in _STOPWORDS
        and w.casefold() not in excluded
        and not re.fullmatch(r"(?:q[1-4]|fy\d{4}|20\d{2}|19\d{2})", w, re.I)
    ]
    topic_kw = list(_TOPIC_KEYWORDS.get(topic or "", ()))
    merged = list(dict.fromkeys([*topic_kw, *base]))
    return merged


def _open_topic_anchors(
    question: str,
    topic: str | None,
    *,
    narrative_query: str | None = None,
    exclude_tokens: Sequence[str] = (),
) -> tuple[str, ...]:
    if topic not in {"open_topic", "general_disclosure"}:
        return ()
    excluded = {t.casefold() for t in exclude_tokens if t}
    src = narrative_query or question
    tokens = [
        w.casefold()
        for w in _WORD_RE.findall(src)
        if len(w) >= 3
        and w.casefold() not in _STOPWORDS
        and w.casefold() not in excluded
        and not re.fullmatch(r"(?:q[1-4]|fy\d{4}|20\d{2}|19\d{2})", w, re.I)
    ]
    specific = [t for t in tokens if t not in _OPEN_ANCHOR_GENERIC]
    chosen = specific if specific else tokens
    return tuple(dict.fromkeys(chosen))


def _classify_clause_kind(span: str, unit: FilingEvidenceUnit) -> str:
    """Distinguish risk_disclosure vs forward_looking_guidance vs observed_event."""
    if unit.is_risk_factor or _RISK_CLAUSE_RE.search(span):
        return "risk_disclosure"
    if _GUIDANCE_CLAUSE_RE.search(span):
        return "forward_looking_guidance"
    return "observed_event"


def _has_primary_topic_anchor(
    text: str,
    topic: str | None,
    *,
    open_anchors: Sequence[str] = (),
) -> bool:
    anchors = _TOPIC_PRIMARY_ANCHORS.get(topic or "")
    low = text.casefold()
    if topic == "gross_margin_drivers" and (
        not re.search(r"\b(?:due to|because|attributable|driven|reflect(?:s|ed|ing)|result(?:ed|ing)|impacted|offset|primarily)\b", low)
        or re.search(r"\b(?:could|may|might|expect|would)\b", low)
    ):
        return False
    if anchors:
        return any(a in low for a in anchors)
    if open_anchors:
        toks = set(_WORD_RE.findall(low))
        hits = sum(1 for a in open_anchors if a in toks)
        required = 2 if len(open_anchors) >= 3 else 1
        return hits >= required
    return True


def _score_unit(
    unit: FilingEvidenceUnit,
    terms: Sequence[str],
    idf: dict[str, float],
    *,
    topic: str | None,
    open_anchors: Sequence[str] = (),
) -> float:
    text_low = unit.text.casefold()
    if len(text_low) < 40:
        return 0.0
    if unit.unit_type == "table_group" and (unit.text.count("|") >= 6 or len(unit.text) > 700):
        return 0.0
    if _BOILERPLATE_SENTENCE_RE.search(text_low):
        return 0.0
    if not _has_primary_topic_anchor(text_low, topic, open_anchors=open_anchors):
        return 0.0
    toks = _WORD_RE.findall(text_low)
    if not toks:
        return 0.0
    counts = Counter(toks)
    score = 0.0
    for term in terms:
        tf = counts.get(term, 0)
        if tf > 0:
            score += (1.0 + math.log(1.0 + tf)) * idf.get(term, 1.0)
    if score <= 0.0:
        return 0.0

    # Topic-specific primary keyword boost & section relevance boost
    if topic == "tariff_risk":
        if "tariff" in text_low or "tariffs" in text_low:
            score *= 3.5
        if "trade" in text_low and ("import" in text_low or "duties" in text_low):
            score *= 1.4
        if "forward-looking statements" in text_low and "safe harbor" in text_low:
            score *= 0.25
        if "private securities litigation reform act" in text_low:
            score *= 0.15
    elif topic in {"open_topic", "general_disclosure"}:
        if "private securities litigation reform act" in text_low:
            score *= 0.15
        if open_anchors:
            anchor_hits = sum(1 for a in open_anchors if a in text_low)
            score *= 1.0 + 0.5 * min(anchor_hits, 4)
    if topic in {"tariff_risk", "risk_factors", "supply_chain_risk"} and (unit.is_risk_factor or unit.is_mda):
        score *= 1.35
    if topic == "legal_proceedings" and ("legal" in unit.section_path.casefold() or "item 1" in unit.item.casefold() or "item 3" in unit.item.casefold()):
        score *= 1.4
    if unit.unit_type == "table_group":
        score *= 0.85
    return score


def _extract_best_clauses(
    unit: FilingEvidenceUnit,
    terms: Sequence[str],
    *,
    topic: str | None,
    open_anchors: Sequence[str] = (),
    max_clauses: int = 2,
) -> list[str]:
    """Select verbatim sentence-level spans from `unit.text` that directly answer the topic."""
    clean = _normalize_ws(unit.text)
    if not clean:
        return []
    sentences = [s.strip() for s in _SENTENCE_SPLIT_RE.split(clean) if len(s.strip()) >= 35]
    if not sentences:
        return [clean[:450]] if _has_primary_topic_anchor(clean, topic, open_anchors=open_anchors) else []

    scored: list[tuple[float, int, str]] = []
    for idx, sent in enumerate(sentences):
        low = sent.casefold()
        if _BOILERPLATE_SENTENCE_RE.search(low):
            continue
        if not _has_primary_topic_anchor(low, topic, open_anchors=open_anchors):
            continue
        hits = sum(1.0 for t in terms if t in low)
        if topic == "tariff_risk" and "tariff" in low:
            hits += 4.0
        if topic == "tariff_risk" and any(k in low for k in ("revenue", "net sales", "sales", "gross margin", "cost", "adversely", "impact", "material")):
            hits += 2.0
        if open_anchors:
            hits += 2.0 * sum(1.0 for a in open_anchors if a in low)
        if hits > 0:
            scored.append((hits, -idx, sent))
    scored.sort(reverse=True)
    chosen = [s for _, _, s in scored[:max_clauses]]
    return chosen


def verify_narrative_claims(
    proposed_claims: Sequence[dict[str, Any]],
    *,
    units_by_id: dict[str, FilingEvidenceUnit],
    expected_accessions: set[str],
    cutoff: date,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Independently verify every proposed narrative claim (ALCE-style citation + meaning/clause guard)."""
    verified: list[dict[str, Any]] = []
    rejected: list[dict[str, Any]] = []

    for raw in proposed_claims:
        uid = str(raw.get("unit_id") or "").strip()
        span = str(raw.get("quoted_span_en") or raw.get("quoted_span") or "").strip()
        summary_en = str(raw.get("summary_en") or span).strip()
        claimed_kind = str(raw.get("clause_kind") or "").strip()

        unit = units_by_id.get(uid)
        if unit is None:
            rejected.append({"unit_id": uid, "reason": "unknown_unit_id"})
            continue
        if expected_accessions and unit.accession not in expected_accessions:
            rejected.append({"unit_id": uid, "reason": "accession_not_eligible_for_issuer"})
            continue
        if unit.filing_date and unit.filing_date > cutoff.isoformat():
            rejected.append({"unit_id": uid, "reason": "filing_after_cutoff"})
            continue

        norm_span = _normalize_ws(span)
        norm_unit = _normalize_ws(unit.text)
        if not norm_span or norm_span not in norm_unit:
            rejected.append({"unit_id": uid, "reason": "span_not_verbatim_in_unit"})
            continue

        # Verify every numeric figure mentioned in summary_en appears verbatim in the English span!
        span_nums = {m.group(0).casefold().strip() for m in _NUMBER_RE.finditer(norm_span)}
        sum_nums = {m.group(0).casefold().strip() for m in _NUMBER_RE.finditer(summary_en)}
        ungrounded_nums = [n for n in sum_nums if n and n not in span_nums]
        if ungrounded_nums:
            rejected.append({"unit_id": uid, "reason": "ungrounded_figure_in_narrative_claim", "figures": ungrounded_nums})
            continue

        # Verify negation consistency when summary is distinct from raw span
        span_neg = bool(_NEGATION_RE.search(norm_span))
        sum_neg = bool(_NEGATION_RE.search(summary_en))
        if summary_en != norm_span and span_neg != sum_neg:
            rejected.append({"unit_id": uid, "reason": "negation_polarity_mismatch"})
            continue

        actual_kind = _classify_clause_kind(norm_span, unit)
        if claimed_kind and claimed_kind == "observed_event" and actual_kind in {"risk_disclosure", "forward_looking_guidance"}:
            rejected.append({"unit_id": uid, "reason": "risk_or_guidance_mislabeled_as_observed_event"})
            continue

        verified.append(
            {
                "unit_id": uid,
                "accession": unit.accession,
                "form": unit.form,
                "filing_date": unit.filing_date,
                "report_date": unit.report_date,
                "section_path": unit.section_path,
                "locator": unit.locator_label(),
                "clause_kind": actual_kind,
                "quoted_span_en": norm_span,
                "summary_en": norm_span,
                "summary_vi": None,
                "official_url": unit.official_url,
                "content_sha256": unit.content_sha256,
            }
        )
    return verified, rejected


def _select_target_filings_for_narrative(
    periodic_filings: Sequence[FilingMetadata],
    *,
    plan: LiveSecPlan,
    service: Any = None,
    issuer: IssuerMatch | None = None,
    cutoff: date | None = None,
) -> list[FilingMetadata]:
    """Select the exact target filing(s) matching the requested fiscal period using Company Facts slots."""
    ordered = sorted(periodic_filings, key=lambda f: (f.filing_date, f.report_date), reverse=True)
    if cutoff:
        ordered = [f for f in ordered if f.filing_date <= cutoff.isoformat()]
    if plan.requested_form:
        ordered = [f for f in ordered if f.form_type == plan.requested_form or f.form_type.removesuffix("/A") == plan.requested_form]
    if plan.reporting_basis == "as_originally_reported":
        ordered = [f for f in ordered if not f.form_type.endswith("/A")]
    if not ordered:
        return []
    explicit_specs = [p for p in plan.periods if p.mode == "explicit" and p.year]
    if explicit_specs:
        target = explicit_specs[0]
        want_form = "10-K" if target.quarter in {None, "Q4"} else "10-Q"

        # 1. Resolve exact report_end for the requested fiscal quarter via CompanyFactsResolver + _discover_quarter_slots!
        if service is not None and issuer is not None and cutoff is not None:
            try:
                from src.ingestion.company_facts import CompanyFactsResolver
                from src.runtime.peer_grid import _discover_quarter_slots

                facts_payload, _ = service._load_company_facts(issuer.cik, force_revalidate=False)
                report_dates = {f.accession_number: f.report_date for f in ordered if f.report_date}
                resolver = CompanyFactsResolver(
                    facts_payload,
                    expected_cik=issuer.cik,
                    report_dates=report_dates,
                )
                slots = _discover_quarter_slots(list(ordered), resolver, cutoff=cutoff, history_quarters=24)
                want_q = target.quarter or "Q4"
                matched_end = next((end_iso for q, fy, end_iso in slots if q == want_q and fy == int(target.year)), None)
                if matched_end:
                    exact = [
                        f for f in ordered
                        if f.report_date == matched_end and f.form_type.removesuffix("/A") == want_form
                    ]
                    if exact:
                        return exact[:1]
            except Exception:
                pass

        return []
    return ordered[:1]


def _render_vietnamese_clause_note(claim: dict[str, Any], topic: str | None) -> str:
    kind_vi = {
        "risk_disclosure": "Công bố rủi ro (chưa phải tổn thất thực tế đã ghi nhận)",
        "forward_looking_guidance": "Nhận định/triển vọng hướng tới tương lai",
        "observed_event": "Sự kiện/diễn biến thực tế đã công bố",
    }.get(claim["clause_kind"], "Công bố trong hồ sơ SEC")
    topic_vi = {
        "gross_margin_drivers": "các yếu tố tác động đến biên lợi nhuận gộp",
        "tariff_risk": "rủi ro thuế quan và biện pháp thương mại",
        "legal_proceedings": "kiện tụng và thủ tục pháp lý",
        "supply_chain_risk": "rủi ro chuỗi cung ứng",
        "risk_factors": "yếu tố rủi ro",
        "management_outlook": "triển vọng ban lãnh đạo",
        "business_strategy": "chiến lược kinh doanh",
    }.get(topic or "", "nội dung thuyết minh")
    return (
        f"[{kind_vi}] Hồ sơ {claim['form']} (nộp ngày {claim['filing_date']}, mục {claim['section_path']}) "
        f"nêu về {topic_vi}. Trích dẫn gốc tiếng Anh: “{claim['quoted_span_en']}”."
    )


def answer_narrative_question(
    service: Any,
    *,
    question: str,
    plan: LiveSecPlan,
    issuer: IssuerMatch,
    cutoff: date,
    out_lang: str,
    started_perf: float,
    emit: Callable[[Any], None],
    claim_proposer: Callable[[str, list[FilingEvidenceUnit]], list[dict[str, Any]]] | None = None,
) -> dict[str, Any]:
    """Execute bounded 2-hop ALCE-verified Open Narrative QA on official SEC filings."""
    import time
    from src.runtime.live_sec import PERIODIC_FORMS

    norm_cik = normalize_cik(issuer.cik)
    sub_payload, _sub_rec, hist_tables, _ = service._load_submissions(
        issuer.cik,
        start_date=plan.submission_start,
        force_revalidate=False,
        knowledge_as_of=cutoff,
    )
    periodic_filings = discover_filings(
        sub_payload,
        cik=issuer.cik,
        ticker=issuer.ticker,
        cutoff=cutoff,
        forms=PERIODIC_FORMS | {"8-K"},
        historical_tables=hist_tables,
    )
    target_filings = _select_target_filings_for_narrative(
        periodic_filings,
        plan=plan,
        service=service,
        issuer=issuer,
        cutoff=cutoff,
    )
    if not target_filings:
        return service._abstain_result(
            question=question,
            status="ABSTAIN",
            cutoff=cutoff,
            freshness_outcome="no_eligible_filing_for_narrative",
            reason_codes=("no_eligible_filing_by_cutoff",),
            message_en=f"No eligible SEC filing for {issuer.title} ({issuer.ticker}) was found on or before {cutoff.isoformat()}.",
            message_vi=f"Không tìm thấy hồ sơ SEC hợp lệ của {issuer.title} ({issuer.ticker}) tính đến ngày {cutoff.isoformat()}.",
            elapsed_ms=int((time.perf_counter() - started_perf) * 1000),
            out_lang=out_lang,
            plan=plan.to_canonical_dict(),
        )

    all_units: list[FilingEvidenceUnit] = []
    searched_filings: list[dict[str, Any]] = []
    for fmeta in target_filings:
        try:
            html_bytes, doc_rec, official_url = service._acquire_filing_document(fmeta)
        except Exception:
            continue
        units = index_sec_html_filing(
            html_bytes,
            accession=fmeta.accession_number,
            form=fmeta.form_type,
            filing_date=fmeta.filing_date,
            report_date=fmeta.report_date or "",
            official_url=official_url,
            content_sha256=str(doc_rec.get("sha256") or ""),
        )
        all_units.extend(units)
        searched_filings.append(
            {
                "accession": fmeta.accession_number,
                "form": fmeta.form_type,
                "filing_date": fmeta.filing_date,
                "report_date": fmeta.report_date,
                "official_url": official_url,
                "content_sha256": doc_rec.get("sha256"),
                "units_indexed": len(units),
            }
        )

    if not all_units:
        return service._abstain_result(
            question=question,
            status="ABSTAIN",
            cutoff=cutoff,
            freshness_outcome="narrative_filing_unavailable_in_cache",
            reason_codes=("filing_document_unavailable",),
            message_en=f"Could not load the target SEC filing HTML for {issuer.ticker} on or before {cutoff.isoformat()}.",
            message_vi=f"Không thể tải nội dung hồ sơ SEC mục tiêu của {issuer.ticker} tính đến ngày {cutoff.isoformat()}.",
            elapsed_ms=int((time.perf_counter() - started_perf) * 1000),
            out_lang=out_lang,
            plan=plan.to_canonical_dict(),
        )

    issuer_exclude = [issuer.ticker, *re.findall(r"[A-Za-z0-9]{2,}", issuer.title)]
    terms = _query_terms(
        question,
        plan.topic,
        narrative_query=plan.narrative_query,
        exclude_tokens=issuer_exclude,
    )
    open_anchors = _open_topic_anchors(
        question,
        plan.topic,
        narrative_query=plan.narrative_query,
        exclude_tokens=issuer_exclude,
    )
    n_docs = len(all_units)
    df: Counter[str] = Counter()
    for u in all_units:
        toks = set(_WORD_RE.findall(u.text.casefold()))
        for t in terms:
            if t in toks:
                df[t] += 1
    idf = {t: math.log((n_docs + 1.0) / (df[t] + 1.0)) + 1.0 for t in terms}

    scored = sorted(
        ((_score_unit(u, terms, idf, topic=plan.topic, open_anchors=open_anchors), u) for u in all_units),
        key=lambda item: item[0],
        reverse=True,
    )
    top_hop1 = [u for sc, u in scored[:6] if sc > 0.0]

    # Bounded 2nd hop: if hop-1 text explicitly cites another Note / Item in the same filing, pull top matching units from it.
    second_hop_refs: list[str] = []
    hop2_units: list[FilingEvidenceUnit] = []
    seen_ids = {u.unit_id for u in top_hop1}
    for u in top_hop1[:3]:
        for m in _CROSS_REF_RE.finditer(u.text):
            ref = m.group(0)
            if ref not in second_hop_refs:
                second_hop_refs.append(ref)
    if second_hop_refs:
        ref_lows = [r.casefold().replace("see ", "").strip() for r in second_hop_refs[:3]]
        for u in all_units:
            if u.unit_id in seen_ids:
                continue
            sp_low = u.section_path.casefold()
            if any(rl in sp_low for rl in ref_lows):
                if _score_unit(u, terms, idf, topic=plan.topic, open_anchors=open_anchors) > 0:
                    hop2_units.append(u)
                    seen_ids.add(u.unit_id)
            if len(hop2_units) >= 2:
                break

    selected_units = [*top_hop1[:4], *hop2_units]
    units_by_id = {u.unit_id: u for u in all_units}

    # Propose candidate claims (deterministic verbatim extraction or optional LLM proposer)
    if claim_proposer is not None:
        proposals = claim_proposer(question, selected_units)
    else:
        proposals = []
        for u in selected_units[:3]:
            for clause in _extract_best_clauses(
                u,
                terms,
                topic=plan.topic,
                open_anchors=open_anchors,
                max_clauses=2,
            ):
                kind = _classify_clause_kind(clause, u)
                proposals.append(
                    {
                        "unit_id": u.unit_id,
                        "clause_kind": kind,
                        "quoted_span_en": clause,
                        "summary_en": clause,
                    }
                )

    eligible_accs = {f.accession_number for f in target_filings}
    verified_claims, rejected_claims = verify_narrative_claims(
        proposals,
        units_by_id=units_by_id,
        expected_accessions=eligible_accs,
        cutoff=cutoff,
    )

    # Deduplicate verified claims by quoted span and cap at top 4 concise clauses
    dedup_claims: list[dict[str, Any]] = []
    seen_spans: set[str] = set()
    for cl in verified_claims:
        key = cl["quoted_span_en"].casefold()
        if key not in seen_spans:
            seen_spans.add(key)
            cl["summary_vi"] = cl.get("summary_vi") or _render_vietnamese_clause_note(cl, plan.topic)
            dedup_claims.append(cl)
        if len(dedup_claims) >= 4:
            break

    # Guard quantitative guidance questions so generic "we expect..." prose is never stamped VERIFIED
    if plan.topic == "management_outlook" and re.search(
        r"\b(?:by\s+how\s+many|how\s+much|percentage\s+points?|bps|basis\s+points?|eps\s+growth|raise(?:d)?\s+(?:full[- ]year\s+)?guidance)\b",
        question,
        re.I,
    ):
        quant_guidance_re = re.compile(
            r"(?:guidance|outlook|eps|earnings\s+per\s+share|constant\s+currency|organic\s+revenue)"
            r".{0,120}(?:\d+(?:\.\d+)?\s*(?:%|percent|percentage\s+points?|bps|billion|million)|\$[\d,.]+)|"
            r"(?:\d+(?:\.\d+)?\s*(?:%|percent|percentage\s+points?|bps|billion|million)|\$[\d,.]+)"
            r".{0,120}(?:guidance|outlook|eps|earnings\s+per\s+share|constant\s+currency|organic\s+revenue)",
            re.I,
        )
        dedup_claims = [c for c in dedup_claims if quant_guidance_re.search(c["quoted_span_en"])]

    topic_display = (
        plan.narrative_query
        if plan.topic in {"open_topic", "general_disclosure"} and plan.narrative_query
        else plan.topic
    )
    if not dedup_claims:
        return service._abstain_result(
            question=question,
            status="ABSTAIN",
            cutoff=cutoff,
            freshness_outcome="narrative_topic_not_disclosed_in_searched_filings",
            reason_codes=("narrative_evidence_not_found",),
            message_en=(
                f"Searched {len(searched_filings)} filing(s) for {issuer.ticker} on or before {cutoff.isoformat()}, "
                f"but found no verbatim disclosure supporting topic '{topic_display}'."
            ),
            message_vi=(
                f"Đã rà soát {len(searched_filings)} hồ sơ của {issuer.ticker} tính đến ngày {cutoff.isoformat()}, "
                f"nhưng không tìm thấy đoạn công bố nguyên văn cho chủ đề '{topic_display}'."
            ),
            elapsed_ms=int((time.perf_counter() - started_perf) * 1000),
            out_lang=out_lang,
            extra={"searched_filings": searched_filings, "rejected_claims": rejected_claims},
            plan=plan.to_canonical_dict(),
        )

    # Check if the question asked about revenue/financial impact and whether any dollar/percent impact was quantified
    any_quantified = any(re.search(r"(?:USD\s*|\$)\s*[\d,]+", c["quoted_span_en"], re.I) for c in dedup_claims)
    unanswered_note_en: str | None = None
    unanswered_note_vi: str | None = None
    if plan.topic == "gross_margin_drivers":
        topic_display = "các yếu tố tác động đến biên lợi nhuận gộp" if out_lang == "vi" else "gross margin drivers"
    if plan.topic == "tariff_risk" and not any_quantified:
        unanswered_note_en = "The searched filing describes tariff risks qualitatively and does not quantify a dollar revenue impact."
        unanswered_note_vi = "Hồ sơ được tra cứu mô tả rủi ro thuế quan ở mức định tính và không định lượng con số tác động bằng USD lên doanh thu."

    sources: list[dict[str, Any]] = []
    for idx, cl in enumerate(dedup_claims, start=1):
        sid = f"narr_src_{idx}"
        cl["source_id"] = sid
        sources.append(
            {
                "id": sid,
                "citation": idx,
                "company": issuer.title,
                "ticker": issuer.ticker,
                "cik": norm_cik,
                "accession": cl["accession"],
                "form": cl["form"],
                "filed": cl["filing_date"],
                "report_date": cl["report_date"],
                "locator_type": "narrative_quote",
                "section": cl["section_path"],
                "locator": cl["locator"],
                "quoted_span": cl["quoted_span_en"],
                "clause_kind": cl["clause_kind"],
                "url": cl["official_url"],
                "content_sha256": cl["content_sha256"],
            }
        )

    if out_lang == "vi":
        lines = [
            f"Công bố từ hồ sơ SEC của {issuer.title} ({issuer.ticker}) về chủ đề {topic_display}:"
        ]
        for idx, cl in enumerate(dedup_claims, start=1):
            lines.append(f"[{idx}] {cl['summary_vi']}")
        if unanswered_note_vi:
            lines.append(f"Lưu ý phạm vi chưa có trong hồ sơ: {unanswered_note_vi}")
        answer_text = "\n".join(lines)
    else:
        lines = [
            f"SEC filing disclosure for {issuer.title} ({issuer.ticker}) on {topic_display}:"
        ]
        for idx, cl in enumerate(dedup_claims, start=1):
            lines.append(
                f"[{idx}] ({cl['clause_kind']}, {cl['form']} filed {cl['filing_date']}, {cl['section_path']}): "
                f"\"{cl['quoted_span_en']}\""
            )
        if unanswered_note_en:
            lines.append(f"Unanswered portion: {unanswered_note_en}")
        answer_text = "\n".join(lines)

    plan_dict = plan.to_canonical_dict()
    fp = compute_evidence_fingerprint(
        status="VERIFIED",
        plan=plan_dict,
        answer=answer_text,
        cells=[],
        sources=sources,
        knowledge_as_of=cutoff.isoformat(),
        policy="live_sec_narrative_qa",
        revision_policy=plan.reporting_basis,
    )

    return {
        "schema": NARRATIVE_QA_SCHEMA,
        "status": "VERIFIED",
        "answer": answer_text,
        "language": out_lang,
        "question": question,
        "knowledge_as_of": cutoff.isoformat(),
        "plan": plan_dict,
        "plan_sha256": plan.plan_sha256(),
        "cells": [],
        "narrative_claims": dedup_claims,
        "rejected_claims": rejected_claims,
        "searched_filings": searched_filings,
        "second_hop_references": second_hop_refs,
        "unanswered_portion_en": unanswered_note_en,
        "unanswered_portion_vi": unanswered_note_vi,
        "sources": sources,
        "evidence_fingerprint": fp,
        "verification": {
            "status": "VERIFIED",
            "reason_codes": ("narrative_claims_verbatim_verified", "alce_citation_grounded"),
            "verified_claim_count": len(dedup_claims),
            "rejected_claim_count": len(rejected_claims),
        },
        "telemetry": {
            "wall_time_ms": int((time.perf_counter() - started_perf) * 1000),
            "route": "open_narrative_qa",
            "units_indexed": len(all_units),
            "hop2_units_added": len(hop2_units),
        },
    }
