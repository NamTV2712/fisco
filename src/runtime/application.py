"""Shared question entry point used by the local UI and evaluation tools."""

from __future__ import annotations

import re
from collections.abc import Callable
from datetime import date
from typing import Literal, Protocol, cast

from src.agent.research_progress import ResearchProgress
from src.agent.specialist_graph import SpecialistExecution, SpecialistResearchGraph
from src.agent.stage_trace import StageTrace
from src.generation.answer_generator import is_fallback_answer
from src.generation.translation_common import is_vietnamese


class _QuestionGraph(Protocol):
    def run(
        self,
        question: str,
        *,
        force_research: bool = False,
        on_progress: Callable[[ResearchProgress], None] | None = None,
        on_stage_trace: Callable[[StageTrace], None] | None = None,
        pinned_document: str | None = None,
        published_by: date | None = None,
        issuer_context: str | None = None,
    ) -> SpecialistExecution: ...


class _RuntimeWithGraph(Protocol):
    @property
    def graph(self) -> _QuestionGraph: ...


class _QuestionTranslator(Protocol):
    def translate(self, text: str, *, target_language: Literal["en", "vi"]) -> str: ...


_VIETNAMESE_DATE = re.compile(
    r"\b(?:(?:tại|vào)\s+|tính\s+đến\s+)?ngày\s+(\d{1,2})\s+tháng\s+(\d{1,2})\s+năm\s+((?:19|20)\d{2})\b",
    re.IGNORECASE,
)
_MONTH_NAMES = (
    "January", "February", "March", "April", "May", "June",
    "July", "August", "September", "October", "November", "December",
)


def _normalize_vietnamese_dates(question: str) -> str:
    """Convert explicit Vietnamese calendar dates to the parser's English form."""
    def replace(match: re.Match[str]) -> str:
        day, month, year = map(int, match.groups())
        try:
            date(year, month, day)
        except ValueError:
            return match.group(0)
        return f"as of {_MONTH_NAMES[month - 1]} {day}, {year}"

    return _VIETNAMESE_DATE.sub(replace, question)


class LocalTranslationUnavailableError(RuntimeError):
    """The request needs Vietnamese translation but no translator is configured."""


def _financial_tokens(text: str):
    """Guard numeric identities after localization, including signed percentages."""
    import re
    from collections import Counter

    from decimal import Decimal

    scales = {"million": 10**6, "tri\u1ec7u": 10**6, "billion": 10**9, "t\u1ef7": 10**9,
              "thousand": 1000, "ngh\u00ecn": 1000}
    tokens = Counter()
    for match in re.finditer(r"([+-]?\d+(?:[.,]\d+)*)\s*(%|million\b|billion\b|thousand\b|tri\u1ec7u\b|t\u1ef7\b|ngh\u00ecn\b)?",
                             text.replace("\u2212", "-").casefold()):
        amount, scale = match.groups()
        if re.fullmatch(r"[+-]?\d{1,3}(?:,\d{3})+", amount):
            amount = amount.replace(",", "")
        if amount.count(".") + amount.count(",") > 1:
            tokens[amount, scale] += 1
        else:
            tokens[Decimal(amount.replace(",", ".")) * scales.get(scale, 1), scale == "%"] += 1
    return tokens


def answer_question(
    runtime: _RuntimeWithGraph | _QuestionGraph,
    question: str,
    *,
    language: str = "auto",
    mode: str = "auto",
    translator: _QuestionTranslator | None = None,
    pinned_document: str | None = None,
    published_by: date | None = None,
    issuer_context: str | None = None,
    on_progress: Callable[[ResearchProgress], None] | None = None,
    on_stage_trace: Callable[[StageTrace], None] | None = None,
    request_id: str | None = None,
) -> SpecialistExecution:
    """Run one question through the filing graph owned by a runtime or graph.

    Accepting either a loaded runtime or a graph keeps offline evaluation and
    the existing loopback application on the same request path.
    """
    if language not in {"auto", "vi", "en"}:
        raise ValueError("language must be auto, vi, or en")
    if mode not in {"auto", "research"}:
        raise ValueError("mode must be auto or research")
    graph: _QuestionGraph
    if isinstance(runtime, SpecialistResearchGraph):
        graph = runtime
    else:
        graph = cast(_QuestionGraph, getattr(runtime, "graph", runtime))
    input_is_vietnamese = is_vietnamese(question)
    output_language = ("vi" if input_is_vietnamese else "en") if language == "auto" else language
    graph_question = question
    if input_is_vietnamese:
        if translator is None:
            raise LocalTranslationUnavailableError(
                "Vietnamese questions need a configured translator; start the Groq demo with .\\demo.ps1."
            )
        graph_question = translator.translate(_normalize_vietnamese_dates(question), target_language="en")

    inventory = getattr(runtime, "filing_inventory", None)
    if inventory:
        from src.decision.company_catalog import expand_frozen_aliases

        graph_question = expand_frozen_aliases(
            graph_question, ((r.company, r.ticker) for r in inventory.values() if r.ticker),
        )

    bounds = {}
    if pinned_document is not None:
        bounds["pinned_document"] = pinned_document
    if published_by is not None:
        bounds["published_by"] = published_by
    if issuer_context is not None:
        bounds["issuer_context"] = issuer_context
    if request_id is not None:
        bounds["request_id"] = request_id
    execution = graph.run(
        graph_question,
        force_research=mode == "research",
        on_progress=on_progress,
        on_stage_trace=on_stage_trace,
        **bounds,
    )
    # Lightweight graph doubles are used by integration tests. Production graph
    # runs always return SpecialistExecution and follow the localization path.
    if not isinstance(execution, SpecialistExecution):
        return execution

    localized_answer = execution.answer
    if output_language == "vi":
        if execution.status not in {"VERIFIED", "PARTIAL"} or is_fallback_answer(execution.answer):
            localized_answer = "Tài liệu hiện có chưa cung cấp đủ bằng chứng để trả lời câu hỏi này một cách tin cậy."
        elif translator is None:
            raise LocalTranslationUnavailableError(
                "Vietnamese answers need a configured translator; start the Groq demo with .\\demo.ps1."
            )
        else:
            localized_answer = translator.translate(execution.answer, target_language="vi")
            if _financial_tokens(execution.answer) != _financial_tokens(localized_answer):
                raise LocalTranslationUnavailableError("Translation changed financial values or citation numbers.")

    generation = execution.generation
    if generation is not None and localized_answer != execution.answer:
        generation = generation.model_copy(update={"answer": localized_answer})
    return execution.model_copy(update={"question": question, "answer": localized_answer, "generation": generation})
