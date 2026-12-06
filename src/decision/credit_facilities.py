"""Deterministic credit-facility disclosure extraction and arithmetic verification."""

from __future__ import annotations

import re
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation


CREDIT_FACILITY_METRICS = frozenset({
    "credit_facility_increase",
    "credit_facility_capacity",
})

_CREDIT_FACILITY_Q_RE = re.compile(
    r"\b(?:revolving\s+credit\s+(?:agreements?|facilit(?:y|ies))|credit\s+(?:agreements?|facilit(?:y|ies)))\b",
    re.I,
)
_INCREASE_Q_RE = re.compile(r"\b(?:by\s+how\s+much|how\s+much)\b.{0,80}\b(?:increase|increased|raise|raised|expand|expanded)\b", re.I)
_CAPACITY_Q_RE = re.compile(
    r"\b(?:total\s+amount|how\s+much|maximum\s+amount|aggregate\s+(?:borrowing|commitment))\b"
    r".{0,100}\b(?:may\s+borrow|can\s+borrow|borrow\s+under|borrowing\s+capacity|committed\s+capacity)\b",
    re.I,
)
_FIVE_YEAR_RE = re.compile(r"\b(?:five[- ]year|5[- ]year)\b", re.I)
_364_DAY_RE = re.compile(r"\b364[- ]day\b", re.I)

_MONTHS = {
    "january": 1, "february": 2, "march": 3, "april": 4, "may": 5, "june": 6,
    "july": 7, "august": 8, "september": 9, "october": 10, "november": 11, "december": 12,
}
_MONTH_NAMES = (
    "January", "February", "March", "April", "May", "June",
    "July", "August", "September", "October", "November", "December",
)
_DATE_PHRASE_RE = re.compile(
    r"\b(?P<month>January|February|March|April|May|June|July|August|September|October|November|December)"
    r"\s+(?P<day>\d{1,2}),\s+(?P<year>(?:19|20)\d{2})\b",
    re.I,
)
_UNIT_MULT = {
    "thousand": Decimal("1000"),
    "thousands": Decimal("1000"),
    "million": Decimal("1000000"),
    "millions": Decimal("1000000"),
    "billion": Decimal("1000000000"),
    "billions": Decimal("1000000000"),
}

_TERMINATED_RE = re.compile(
    r"\bterminated\s+(?:the\s+|its\s+)?(?:USD|US\$|\$)\s*(?P<num>\d[\d,]*(?:\.\d+)?)\s*(?P<unit>billion|million|thousand)?\s+"
    r"(?P<name>(?:five[- ]year|5[- ]year|364[- ]day)?\s*(?:unsecured\s+)?(?:revolving\s+)?credit\s+(?:agreement|facility))",
    re.I,
)
_ENTERED_RE = re.compile(
    r"\bentered\s+into\s+(?:a\s+)?(?:new\s+)?(?:USD|US\$|\$)\s*(?P<num>\d[\d,]*(?:\.\d+)?)\s*(?P<unit>billion|million|thousand)?\s+"
    r"(?P<name>(?:five[- ]year|5[- ]year|364[- ]day)?\s*(?:unsecured\s+)?(?:revolving\s+)?credit\s+(?:agreement|facility))",
    re.I,
)
_FROM_TO_RE = re.compile(
    r"(?:borrowing\s+capacity|commitments?|credit\s+(?:agreement|facility))[^.;]{0,200}?"
    r"\bfrom\s+(?:USD|US\$|\$)\s*(?P<old_num>\d[\d,]*(?:\.\d+)?)\s*(?P<old_unit>billion|million|thousand)?\s+"
    r"to\s+(?:USD|US\$|\$)\s*(?P<new_num>\d[\d,]*(?:\.\d+)?)\s*(?P<new_unit>billion|million|thousand)?",
    re.I,
)
_OPTIONAL_ACCORDION_RE = re.compile(
    r"\b(?:may\s+(?:also\s*,?\s*upon\s+the\s+agreement|request)|option\s+to\s+increase|accordion|"
    r"up\s+to\s+an\s+additional|incremental\s+(?:commitment|facility))\b",
    re.I,
)
_DRAWN_OR_SUBLIMIT_RE = re.compile(
    r"\b(?:outstanding\s+borrowings?|drawn|borrowed\s+under|swing\s*line\s+subfacility|letters?\s+of\s+credit\s+sublimit)\b",
    re.I,
)


@dataclass(frozen=True)
class CreditFacilityEvent:
    action: str  # "terminated" | "entered"
    facility_term: str  # "five_year" | "364_day" | "revolving"
    facility_name: str
    commitment_usd: Decimal
    currency: str
    effective_date: str | None
    verbatim_span: str = ""


@dataclass(frozen=True)
class CreditFacilityAnswer:
    metric_id: str  # "credit_facility_increase" | "credit_facility_capacity"
    amount_usd: Decimal
    currency: str
    effective_date: str | None
    facility_label: str
    operand_values_usd: tuple[Decimal, ...]
    formula: str
    canonical_sentence: str
    verbatim_span: str = ""


def detect_credit_facility_metric(question: str) -> str | None:
    if not _CREDIT_FACILITY_Q_RE.search(question):
        return None
    if _INCREASE_Q_RE.search(question):
        return "credit_facility_increase"
    if _CAPACITY_Q_RE.search(question):
        return "credit_facility_capacity"
    return None


def requested_facility_term(question: str) -> str | None:
    if _FIVE_YEAR_RE.search(question):
        return "five_year"
    if _364_DAY_RE.search(question):
        return "364_day"
    return None


def extract_effective_date(text: str) -> str | None:
    m = _DATE_PHRASE_RE.search(text)
    if not m:
        return None
    return f"{int(m.group('year')):04d}-{_MONTHS[m.group('month').casefold()]:02d}-{int(m.group('day')):02d}"


def _to_usd(num_str: str, unit: str | None) -> Decimal | None:
    try:
        val = Decimal(num_str.replace(",", ""))
    except InvalidOperation:
        return None
    scaled = val * _UNIT_MULT.get((unit or "").casefold(), Decimal(1))
    return scaled.quantize(Decimal(1)) if scaled == scaled.to_integral_value() else scaled.normalize()


def _term_key(name: str) -> str:
    low = name.casefold()
    if "five" in low or "5" in low:
        return "five_year"
    if "364" in low:
        return "364_day"
    return "revolving"


def _format_usd(amount: Decimal) -> str:
    if amount == amount.to_integral_value():
        return f"USD {int(amount):,}"
    return f"USD {amount:,.2f}"


def _format_date_en(iso: str | None) -> str:
    if not iso:
        return ""
    y, m, d = map(int, iso.split("-"))
    return f"{_MONTH_NAMES[m - 1]} {d}, {y}"


def extract_credit_facility_events(text: str) -> tuple[CreditFacilityEvent, ...]:
    """Extract committed credit-facility termination and entry events, excluding accordions, drawn amounts, and subfacilities."""
    normalized = " ".join(text.replace("\xa0", " ").split())
    sentences = re.split(r"(?<=[.!?])\s+(?=[A-Z])", normalized)
    events: list[CreditFacilityEvent] = []
    seen: set[tuple[str, str, Decimal, str | None]] = set()
    for sentence in sentences:
        if _OPTIONAL_ACCORDION_RE.search(sentence):
            continue
        if _DRAWN_OR_SUBLIMIT_RE.search(sentence) and not (_TERMINATED_RE.search(sentence) or _ENTERED_RE.search(sentence)):
            continue
        eff = extract_effective_date(sentence)
        for action, pattern in (("terminated", _TERMINATED_RE), ("entered", _ENTERED_RE)):
            for match in pattern.finditer(sentence):
                amt = _to_usd(match.group("num"), match.group("unit"))
                if amt is None:
                    continue
                name = " ".join(match.group("name").split())
                term = _term_key(name)
                key = (action, term, amt, eff)
                if key not in seen:
                    seen.add(key)
                    events.append(CreditFacilityEvent(
                        action=action,
                        facility_term=term,
                        facility_name=name,
                        commitment_usd=amt,
                        currency="USD",
                        effective_date=eff,
                        verbatim_span=sentence.strip(),
                    ))
    return tuple(events)


def _contiguous_verbatim_span(normalized: str, spans: tuple[str, ...]) -> str:
    """Return the shortest verbatim slice of normalized text covering all supporting spans."""
    offsets: list[tuple[int, int]] = []
    for raw in spans:
        piece = " ".join(raw.split())
        if not piece:
            continue
        start = normalized.find(piece)
        if start >= 0:
            offsets.append((start, start + len(piece)))
    if not offsets:
        return " ".join(spans[0].split()) if spans else ""
    lo = min(s for s, _ in offsets)
    hi = max(e for _, e in offsets)
    return normalized[lo:hi].strip()


def evaluate_credit_facility_question(
    *,
    question: str,
    company: str,
    text: str,
) -> CreditFacilityAnswer | None:
    """Deterministically evaluate credit_facility_increase or credit_facility_capacity from filing text."""
    metric_id = detect_credit_facility_metric(question)
    if metric_id is None:
        return None
    target_date = extract_effective_date(question)
    target_term = requested_facility_term(question)
    clean_company = company.rstrip(".")
    normalized = " ".join(text.replace("\xa0", " ").split())
    events = extract_credit_facility_events(text)

    if metric_id == "credit_facility_increase":
        # Match terminated + entered events for the requested facility term and date.
        filtered = [
            ev for ev in events
            if (target_term is None or ev.facility_term == target_term)
            and (target_date is None or ev.effective_date == target_date)
        ]
        terminated = [ev for ev in filtered if ev.action == "terminated"]
        entered = [ev for ev in filtered if ev.action == "entered"]
        for ent in entered:
            matching_term = [t for t in terminated if t.facility_term == ent.facility_term]
            if len(matching_term) == 1:
                old = matching_term[0]
                delta = ent.commitment_usd - old.commitment_usd
                date_clause = f" on {_format_date_en(ent.effective_date)}" if ent.effective_date else ""
                sentence = (
                    f"{clean_company} increased its {ent.facility_name}{date_clause} by {_format_usd(delta)} "
                    f"(from {_format_usd(old.commitment_usd)} to {_format_usd(ent.commitment_usd)})."
                )
                return CreditFacilityAnswer(
                    metric_id=metric_id,
                    amount_usd=delta,
                    currency="USD",
                    effective_date=ent.effective_date,
                    facility_label=ent.facility_name,
                    operand_values_usd=(ent.commitment_usd, old.commitment_usd),
                    formula=f"{ent.commitment_usd} - {old.commitment_usd}",
                    canonical_sentence=sentence,
                    verbatim_span=_contiguous_verbatim_span(normalized, (old.verbatim_span, ent.verbatim_span)),
                )

        # Fallback: explicit single-sentence "from $X to $Y" (excluding accordions/sublimits).
        for sentence in re.split(r"(?<=[.!?])\s+(?=[A-Z])", normalized):
            if _OPTIONAL_ACCORDION_RE.search(sentence) or _DRAWN_OR_SUBLIMIT_RE.search(sentence):
                continue
            eff = extract_effective_date(sentence)
            if target_date and eff != target_date:
                continue
            if target_term == "five_year" and not _FIVE_YEAR_RE.search(sentence):
                continue
            if target_term == "364_day" and not _364_DAY_RE.search(sentence):
                continue
            m = _FROM_TO_RE.search(sentence)
            if m:
                old_amt = _to_usd(m.group("old_num"), m.group("old_unit"))
                new_amt = _to_usd(m.group("new_num"), m.group("new_unit"))
                if old_amt is not None and new_amt is not None:
                    delta = new_amt - old_amt
                    label = "five-year credit agreement" if target_term == "five_year" else "revolving credit agreement"
                    date_clause = f" on {_format_date_en(eff)}" if eff else ""
                    canon = (
                        f"{clean_company} increased its {label}{date_clause} by {_format_usd(delta)} "
                        f"(from {_format_usd(old_amt)} to {_format_usd(new_amt)})."
                    )
                    return CreditFacilityAnswer(
                        metric_id=metric_id,
                        amount_usd=delta,
                        currency="USD",
                        effective_date=eff,
                        facility_label=label,
                        operand_values_usd=(new_amt, old_amt),
                        formula=f"{new_amt} - {old_amt}",
                        canonical_sentence=canon,
                        verbatim_span=sentence.strip(),
                    )
        return None

    if metric_id == "credit_facility_capacity":
        # Sum committed capacities of active entered revolving credit facilities (excluding accordions & subfacilities).
        entered = [
            ev for ev in events
            if ev.action == "entered"
            and (target_date is None or ev.effective_date == target_date)
            and (target_term is None or ev.facility_term == target_term)
        ]
        # Deduplicate by facility term; require unique amount per term.
        by_term: dict[str, list[CreditFacilityEvent]] = {}
        for ev in entered:
            by_term.setdefault(ev.facility_term, []).append(ev)
        if not by_term:
            return None
        active: list[CreditFacilityEvent] = []
        for term, group in sorted(by_term.items()):
            amounts = {ev.commitment_usd for ev in group}
            if len(amounts) != 1:
                return None
            active.append(group[0])
        # Plural "agreements" expects multiple facilities when multiple exist, or single when explicitly scoped.
        if re.search(r"\bagreements\b|\bfacilities\b", question, re.I) and target_term is None and len(active) < 2:
            return None
        total = sum((ev.commitment_usd for ev in active), start=Decimal(0))
        eff = target_date or active[0].effective_date
        date_clause = f" as of {_format_date_en(eff)}" if eff else ""
        parts = " + ".join(f"{_format_usd(ev.commitment_usd)} ({ev.facility_name})" for ev in active)
        sentence = (
            f"{clean_company}'s total committed borrowing capacity under its unsecured revolving credit agreements"
            f"{date_clause} was {_format_usd(total)} ({parts})."
        )
        return CreditFacilityAnswer(
            metric_id=metric_id,
            amount_usd=total,
            currency="USD",
            effective_date=eff,
            facility_label="unsecured revolving credit agreements",
            operand_values_usd=tuple(ev.commitment_usd for ev in active),
            formula=" + ".join(str(ev.commitment_usd) for ev in active),
            canonical_sentence=sentence,
            verbatim_span=_contiguous_verbatim_span(normalized, tuple(ev.verbatim_span for ev in active)),
        )

    return None
