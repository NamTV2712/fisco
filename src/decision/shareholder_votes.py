"""Deterministic shareholder-vote outcome extraction (SEC Form 8-K Item 5.07)."""

from __future__ import annotations

import re
from dataclasses import dataclass


SHAREHOLDER_VOTE_METRIC = "shareholder_vote_outcome"

_VOTE_QUESTION_RE = re.compile(
    r"\b(?:shareholder\s+vote|shareholder\s+proposal|voting\s+results?|outcome\s+of\s+the\s+(?:shareholder\s+)?vote|"
    r"annual\s+meeting|agm)\b",
    re.I,
)
_PROPOSAL_HEADER_RE = re.compile(
    r"\(\s*(?P<num>\d+)\s*\)\s*(?P<desc>The\s+(?:shareholder\s+proposal|shareholders)\b[^:\n]{10,260}?)"
    r"\s+(?:was\s+(?P<outcome_passive>defeated|approved|rejected|adopted|passed)|"
    r"(?P<outcome_active>approved|ratified|rejected|defeated)\b[^:\n]{0,200}?)\s*:",
    re.I,
)
_PROPOSAL_SPLIT_RE = re.compile(r"(?=\(\s*\d+\s*\)\s+The\s+(?:shareholder|shareholders))", re.I)
_COUNT_FOR_RE = re.compile(r"\bFor\s+(\d{1,3}(?:,\d{3})+)\b", re.I)
_COUNT_AGAINST_RE = re.compile(r"\bAgainst\s+(\d{1,3}(?:,\d{3})+)\b", re.I)
_COUNT_ABSTAIN_RE = re.compile(r"\bAbstain\s+(\d{1,3}(?:,\d{3})+)\b", re.I)
_STOPWORDS = frozenset({
    "the", "a", "an", "of", "on", "by", "for", "at", "in", "to", "was", "were", "what", "is",
    "shareholder", "shareholders", "proposal", "regarding", "vote", "outcome", "agm", "held",
    "annual", "meeting", "report", "company", "inc", "may", "june", "april", "march",
})


@dataclass(frozen=True)
class ShareholderProposalOutcome:
    proposal_number: int
    description: str
    outcome: str  # "defeated" | "approved" | "ratified" | "rejected"
    votes_for: int | None
    votes_against: int | None
    votes_abstain: int | None
    verbatim_span: str = ""

    def canonical_sentence(self, company: str) -> str:
        clean_company = company.rstrip(".")
        counts = ""
        if self.votes_for is not None and self.votes_against is not None:
            counts = f" (For {self.votes_for:,}, Against {self.votes_against:,}"
            if self.votes_abstain is not None:
                counts += f", Abstain {self.votes_abstain:,}"
            counts += ")"
        return f"At {clean_company}'s shareholder meeting, {self.description} was {self.outcome}{counts}."


def is_shareholder_vote_question(question: str) -> bool:
    return bool(_VOTE_QUESTION_RE.search(question)) and bool(
        re.search(r"\b(?:outcome|defeated|approved|passed|rejected|result|proposal)\b", question, re.I)
    )


def _normalize_proposal_text(text: str) -> str:
    return " ".join(text.replace("\xa0", " ").split())


def _topic_keywords(text: str, *, company_tokens: set[str] | None = None) -> set[str]:
    ignore = _STOPWORDS | (company_tokens or set())
    tokens = {
        tok for tok in re.findall(r"[a-z0-9]+", text.casefold())
        if len(tok) >= 3 and not tok.isdigit() and tok not in ignore
    }
    return tokens


def extract_shareholder_proposals(text: str) -> tuple[ShareholderProposalOutcome, ...]:
    """Parse numbered SEC Item 5.07 shareholder proposals with explicit outcomes and supporting vote tables."""
    normalized = _normalize_proposal_text(text)
    segments = _PROPOSAL_SPLIT_RE.split(normalized)
    proposals: list[ShareholderProposalOutcome] = []
    for seg in segments:
        m = _PROPOSAL_HEADER_RE.match(seg)
        if not m:
            continue
        num = int(m.group("num"))
        desc = m.group("desc").strip().rstrip(":")
        outcome = (m.group("outcome_passive") or m.group("outcome_active") or "").casefold()
        if outcome in {"passed", "adopted"}:
            outcome = "approved"
        body = seg[m.end():m.end() + 400]
        m_for = _COUNT_FOR_RE.search(body)
        m_against = _COUNT_AGAINST_RE.search(body)
        m_abstain = _COUNT_ABSTAIN_RE.search(body)
        votes_for = int(m_for.group(1).replace(",", "")) if m_for else None
        votes_against = int(m_against.group(1).replace(",", "")) if m_against else None
        votes_abstain = int(m_abstain.group(1).replace(",", "")) if m_abstain else None

        # Verify consistency between explicit outcome and vote table when both are present.
        if votes_for is not None and votes_against is not None:
            if outcome in {"defeated", "rejected"} and votes_for >= votes_against:
                continue
            if outcome in {"approved", "ratified"} and votes_against >= votes_for:
                continue
        elif not outcome:
            continue

        # Clean leading "The " for canonical phrasing
        clean_desc = desc[0].lower() + desc[1:] if desc.startswith("The ") else desc
        span_end = m.end()
        for count_match in (m_for, m_against, m_abstain):
            if count_match is not None:
                span_end = max(span_end, m.end() + count_match.end())
        verbatim_span = seg[:span_end].strip()
        proposals.append(ShareholderProposalOutcome(
            proposal_number=num,
            description=clean_desc,
            outcome=outcome,
            votes_for=votes_for,
            votes_against=votes_against,
            votes_abstain=votes_abstain,
            verbatim_span=verbatim_span,
        ))
    return tuple(proposals)


def match_shareholder_proposal(
    *,
    question: str,
    company: str,
    text: str,
) -> ShareholderProposalOutcome | None:
    """Match one unique shareholder proposal from Item 5.07 text against the question's topic."""
    proposals = extract_shareholder_proposals(text)
    if not proposals:
        return None
    company_tokens = {tok for tok in re.findall(r"[a-z0-9]+", company.casefold()) if len(tok) >= 3}
    q_tokens = _topic_keywords(question, company_tokens=company_tokens)
    if len(q_tokens) < 2:
        return None

    scored: list[tuple[float, int, ShareholderProposalOutcome]] = []
    for prop in proposals:
        p_tokens = _topic_keywords(prop.description, company_tokens=company_tokens)
        if not p_tokens:
            continue
        overlap = len(q_tokens & p_tokens)
        recall = overlap / len(p_tokens)
        if overlap >= 2 and recall >= 0.6:
            scored.append((recall, overlap, prop))

    if not scored:
        return None
    scored.sort(key=lambda item: (item[0], item[1]), reverse=True)
    # Require a uniquely winning proposal match (no ambiguous tie between two proposals).
    if len(scored) > 1 and scored[0][0] == scored[1][0] and scored[0][1] == scored[1][1]:
        return None
    return scored[0][2]


# --- Temporal Negative Control (Spin-off / Separation Costs) ---

_ACTIVE_SPINOFF_Q_RE = re.compile(
    r"\bis\s+.{1,60}\bspinning\s+off\b|\bcurrently\s+spinning\s+off\b",
    re.I,
)
_HISTORICAL_SEPARATION_COST_RE = re.compile(
    r"\b(?:costs?\s+of\s+(?:approximately\s+)?\$[\d,.]+\s*(?:million|billion)\s+in\s+connection\s+with\s+separating|"
    r"completed\s+(?:the\s+)?spin[- ]?off|incurred\s+since\s+inception)\b",
    re.I,
)


def is_historical_spinoff_cost_only(question: str, text: str) -> bool:
    """True when a present-tense spin-off question only finds historical separation-cost text (temporal negative)."""
    if not _ACTIVE_SPINOFF_Q_RE.search(question):
        return False
    return bool(_HISTORICAL_SEPARATION_COST_RE.search(text))
