from __future__ import annotations

from src.agent.specialist_graph import SpecialistResearchGraph
from src.runtime.application import answer_question


class _Graph:
    def __init__(self):
        self.call = None

    def run(self, question, **kwargs):
        self.call = (question, kwargs)
        return "result"


def test_answer_question_uses_the_graph_owned_by_a_runtime():
    graph = _Graph()
    callbacks = (lambda _stage: None, lambda _trace: None)

    result = answer_question(
        type("Runtime", (), {"graph": graph})(),
        "Question",
        language="vi",
        mode="research",
        on_progress=callbacks[0],
        on_stage_trace=callbacks[1],
    )

    assert result == "result"
    assert graph.call == (
        "Question",
        {
            "force_research": True,
            "on_progress": callbacks[0],
            "on_stage_trace": callbacks[1],
        },
    )


def test_answer_question_accepts_a_graph_directly():
    graph = _Graph()

    result = answer_question(graph, "Question")

    assert result == "result"
    assert graph.call == (
        "Question",
        {"force_research": False, "on_progress": None, "on_stage_trace": None},
    )


class _Translator:
    def __init__(self):
        self.calls = []

    def translate(self, text, *, target_language):
        self.calls.append((text, target_language))
        if target_language == "en":
            return "What was Ford revenue in FY2024?"
        return "Doanh thu của Ford trong FY2024 là 180 tỷ USD. [Source 1]"


def test_vietnamese_input_is_translated_before_retrieval():
    baseline = SpecialistResearchGraph().run("What stock should I buy?")

    class Graph:
        def __init__(self):
            self.question = None

        def run(self, question, **_kwargs):
            self.question = question
            return baseline

    graph = Graph()
    translator = _Translator()
    question = "Doanh thu của Ford trong FY2024 là bao nhiêu?"
    result = answer_question(graph, question, translator=translator)

    assert graph.question == "What was Ford revenue in FY2024?"
    assert result.question == question
    assert result.answer.startswith("Tài liệu hiện có")
    assert translator.calls == [(question, "en")]


def test_vietnamese_calendar_date_is_normalized_before_translation():
    baseline = SpecialistResearchGraph().run("What stock should I buy?")

    class Graph:
        def __init__(self):
            self.question = None

        def run(self, question, **_kwargs):
            self.question = question
            return baseline

    graph = Graph()
    translator = _Translator()
    question = (
        "Tại ngày 25 tháng 7 năm 2026, tiền và tương đương tiền chiếm bao nhiêu phần trăm "
        "tổng tài sản của Cisco Systems, Inc.?"
    )
    answer_question(graph, question, translator=translator)

    assert translator.calls == [(
        "as of July 25, 2026, tiền và tương đương tiền chiếm bao nhiêu phần trăm "
        "tổng tài sản của Cisco Systems, Inc.?",
        "en",
    )]


def test_verified_answer_can_be_translated_after_release():
    baseline = SpecialistResearchGraph().run("What stock should I buy?")
    verified = baseline.model_copy(update={
        "status": "VERIFIED",
        "answer": "Ford revenue was $180,000,000,000 in FY2024. [Source 1]",
    })

    class Graph:
        def run(self, question, **_kwargs):
            return verified

    translator = _Translator()
    result = answer_question(Graph(), "What was Ford revenue in FY2024?", language="vi", translator=translator)

    assert result.answer == "Doanh thu của Ford trong FY2024 là 180 tỷ USD. [Source 1]"
    assert translator.calls == [(verified.answer, "vi")]
