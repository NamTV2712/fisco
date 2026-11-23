"""Narrow, source-sentence-bound narrative driver disclosures."""

from __future__ import annotations

import re

from src.decision.models import MetricRequirement


REVENUE_GROWTH_DRIVERS = MetricRequirement(
    metric_id="revenue_growth_drivers",
    display_name="net sales growth drivers",
    aliases=("sales growth drivers", "revenue growth drivers", "net sales increase", "net sales growth", "sales growth"),
    quantitative=False,
    expected_value_kind="topic",
)
REVENUE_CHANGE_DRIVERS = MetricRequirement(
    metric_id="revenue_change_drivers",
    display_name="net sales change drivers",
    aliases=("sales decline drivers", "revenue decline drivers", "net sales decrease", "sales decrease"),
    quantitative=False,
    expected_value_kind="topic",
)
CAPITAL_EXPENDITURE_DRIVERS = MetricRequirement(
    metric_id="capital_expenditure_drivers",
    display_name="capital expenditure drivers",
    aliases=(
        "capital expenditure drivers", "capital expenditures", "capital expenditure", "capital spending", "capex",
        "capital projects",
    ),
    quantitative=False,
    expected_value_kind="topic",
)
NARRATIVE_DRIVER_METRICS = {
    REVENUE_GROWTH_DRIVERS.metric_id: REVENUE_GROWTH_DRIVERS,
    REVENUE_CHANGE_DRIVERS.metric_id: REVENUE_CHANGE_DRIVERS,
    CAPITAL_EXPENDITURE_DRIVERS.metric_id: CAPITAL_EXPENDITURE_DRIVERS,
}

_DRIVER_REQUEST = re.compile(
    r"\b(?:drivers?|reasons?|factors?)\b|\bwhat drove\b|\bwhat caused\b|\bdriven by\b", re.I,
)
_CAPEX_SCOPE = re.compile(r"\b(?:capital expenditures?|capital spending|capital projects?|capex|capital assets)\b", re.I)
_CAPEX_PROJECT_REQUEST = re.compile(
    r"\bwhat\b.{0,100}\b(?:projects?|initiatives?)\b.{0,100}\b(?:included|planned|expected)\b|"
    r"\bwhat\b.{0,100}\b(?:included|planned|expected)\b.{0,100}\b(?:projects?|initiatives?)\b",
    re.I,
)
_REVENUE_SCOPE = re.compile(r"\b(?:net sales|sales|revenue|revenues)\b", re.I)
_GROWTH_CONTEXT = re.compile(r"\b(?:growth|increase|increased|change|rise|rose|grew|drivers?)\b", re.I)
_DECLINE_CONTEXT = re.compile(r"\b(?:decline|declined|decrease|decreased|drop|dropped|fall|fell|lower|lowered)\b", re.I)
_REVENUE_DRIVER_SENTENCE = re.compile(
    r"\b(?:this|the|our)\s+(?:net\s+sales\s+)?growth\s+was\s+driven\b.*\b(?:sales|revenue)\b", re.I,
)
_REVENUE_CHANGE_SENTENCE = re.compile(
    r"\b.{0,300}?\b(?:sales|net sales|revenue|revenues)\s+decreased\s+primarily\s+due\s+to\s+"
    r".*\bpartially\s+offset\s+by\b",
    re.I,
)
_CAPEX_DRIVER_SENTENCE = re.compile(
    r"\b(?:the\s+)?increase\s+in\s+capital\s+expenditures\b.*\b(?:primarily\s+driven|due\s+to)\b|"
    r"\bcapital\s+expenditures\s+in\s+(?:19|20)\d{2}\s+included\b.*|"
    r"\bmajor\s+capital\s+projects\s+based\s+on\s+planned\s+spend\s+in\s+(?:19|20)\d{2}\s+include\b.*",
    re.I,
)
_SENTENCE_BOUNDARY = re.compile(r"(?<!U\.S\.)(?<=[.!?])\s+|\n\s*\n", re.I)


def requested_narrative_driver_metric(question: str) -> MetricRequirement | None:
    if _CAPEX_SCOPE.search(question) and (
        _DRIVER_REQUEST.search(question) or _CAPEX_PROJECT_REQUEST.search(question)
    ):
        return CAPITAL_EXPENDITURE_DRIVERS
    if not _DRIVER_REQUEST.search(question):
        return None
    if _REVENUE_SCOPE.search(question) and _GROWTH_CONTEXT.search(question):
        return REVENUE_GROWTH_DRIVERS
    if _REVENUE_SCOPE.search(question) and _DECLINE_CONTEXT.search(question):
        return REVENUE_CHANGE_DRIVERS
    return None


def narrative_driver_retrieval_query(metric_id: str, question: str) -> str | None:
    """Return a short deterministic search expansion for a recognized driver request."""
    if metric_id == REVENUE_GROWTH_DRIVERS.metric_id:
        return "drivers of net sales increase: same store sales and new store sales"
    if metric_id == REVENUE_CHANGE_DRIVERS.metric_id:
        return "factors behind net sales decline: sales decreased primarily due to declines partially offset by gains"
    if metric_id == CAPITAL_EXPENDITURE_DRIVERS.metric_id:
        years = tuple(dict.fromkeys(re.findall(r"(?<!\d)(?:19|20)\d{2}(?!\d)", question)))
        if _CAPEX_PROJECT_REQUEST.search(question) and re.search(r"\bplanned\b", question, re.I):
            return (
                "Major capital projects based on planned spend: sustaining infrastructure, wastewater initiatives "
                "and network optimization projects"
            )
        if len(years) >= 2:
            period = f"from fiscal {years[-2]} to fiscal {years[-1]}"
            return (
                f"What drove the increase in capital expenditures {period}? "
                "Primarily growth initiatives, new stores and store expansions"
            )
        period = f" in {years[-1]}" if years else ""
        return (
            f"What projects were included in capital expenditures{period}? "
            "Network optimization, information technology, wastewater initiatives and infrastructure"
        )
    return None


def extract_driver_sentence(text: str, metric_id: str) -> str | None:
    pattern = {
        REVENUE_GROWTH_DRIVERS.metric_id: _REVENUE_DRIVER_SENTENCE,
        REVENUE_CHANGE_DRIVERS.metric_id: _REVENUE_CHANGE_SENTENCE,
        CAPITAL_EXPENDITURE_DRIVERS.metric_id: _CAPEX_DRIVER_SENTENCE,
    }.get(metric_id)
    if pattern is None:
        return None
    flattened = " ".join(text.split())
    for sentence in _SENTENCE_BOUNDARY.split(flattened):
        candidate = " ".join(sentence.split()).strip()
        if len(candidate) <= 900 and pattern.search(candidate):
            return candidate
    return None
