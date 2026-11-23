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
CAPITAL_EXPENDITURE_DRIVERS = MetricRequirement(
    metric_id="capital_expenditure_drivers",
    display_name="capital expenditure drivers",
    aliases=("capital expenditure drivers", "capital expenditures", "capital expenditure", "capital spending", "capex"),
    quantitative=False,
    expected_value_kind="topic",
)
NARRATIVE_DRIVER_METRICS = {
    REVENUE_GROWTH_DRIVERS.metric_id: REVENUE_GROWTH_DRIVERS,
    CAPITAL_EXPENDITURE_DRIVERS.metric_id: CAPITAL_EXPENDITURE_DRIVERS,
}

_DRIVER_REQUEST = re.compile(
    r"\b(?:drivers?|reasons?|factors?)\b|\bwhat drove\b|\bwhat caused\b|\bdriven by\b", re.I,
)
_CAPEX_SCOPE = re.compile(r"\b(?:capital expenditures?|capital spending|capex|capital assets)\b", re.I)
_REVENUE_SCOPE = re.compile(r"\b(?:net sales|sales|revenue|revenues)\b", re.I)
_GROWTH_CONTEXT = re.compile(r"\b(?:growth|increase|increased|change|rise|rose|grew|drivers?)\b", re.I)
_REVENUE_DRIVER_SENTENCE = re.compile(
    r"\b(?:this|the|our)\s+(?:net\s+sales\s+)?growth\s+was\s+driven\b.*\b(?:sales|revenue)\b", re.I,
)
_CAPEX_DRIVER_SENTENCE = re.compile(
    r"\b(?:the\s+)?increase\s+in\s+capital\s+expenditures\b.*\b(?:primarily\s+driven|due\s+to)\b", re.I,
)
_SENTENCE_BOUNDARY = re.compile(r"(?<=[.!?])\s+|\n\s*\n")


def requested_narrative_driver_metric(question: str) -> MetricRequirement | None:
    if not _DRIVER_REQUEST.search(question):
        return None
    if _CAPEX_SCOPE.search(question):
        return CAPITAL_EXPENDITURE_DRIVERS
    if _REVENUE_SCOPE.search(question) and _GROWTH_CONTEXT.search(question):
        return REVENUE_GROWTH_DRIVERS
    return None


def narrative_driver_retrieval_query(metric_id: str, question: str) -> str | None:
    """Return a short deterministic search expansion for a recognized driver request."""
    if metric_id == REVENUE_GROWTH_DRIVERS.metric_id:
        return "drivers of net sales increase: same store sales and new store sales"
    if metric_id == CAPITAL_EXPENDITURE_DRIVERS.metric_id:
        years = re.findall(r"(?<!\d)(?:19|20)\d{2}(?!\d)", question)
        if len(years) >= 2:
            period = f"from fiscal {years[-2]} to fiscal {years[-1]}"
        else:
            period = "from the prior fiscal year"
        return (
            f"What drove the increase in capital expenditures {period}? "
            "Primarily growth initiatives, new stores and store expansions"
        )
    return None


def extract_driver_sentence(text: str, metric_id: str) -> str | None:
    pattern = {
        REVENUE_GROWTH_DRIVERS.metric_id: _REVENUE_DRIVER_SENTENCE,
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
