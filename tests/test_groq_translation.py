from __future__ import annotations

import json
from types import SimpleNamespace

from src.generation.groq_translation import GroqTranslator


class RecordingClient:
    def __init__(self) -> None:
        self.arguments: dict = {}

    class _Completions:
        def __init__(self, outer: "RecordingClient") -> None:
            self.outer = outer

        def create(self, **kwargs):
            self.outer.arguments = kwargs
            protected_text = json.loads(kwargs["messages"][1]["content"])
            return SimpleNamespace(
                choices=[SimpleNamespace(message=SimpleNamespace(content=protected_text))],
                usage=SimpleNamespace(prompt_tokens=10, completion_tokens=10),
            )

    @property
    def chat(self):
        return SimpleNamespace(completions=self._Completions(self))


def test_translation_budget_leaves_room_for_gpt_oss_reasoning_and_final_text() -> None:
    client = RecordingClient()
    translator = GroqTranslator(client=client)
    answer = (
        "Cash was USD 7,218 million for FY2026. [Source 1]\n"
        "Total assets were USD 129,637 million for FY2026. [Source 1]\n"
        "Cash represented 5.57% of total assets for FY2026. [Source 1]"
    )

    assert translator.translate(answer, target_language="vi") == answer
    assert client.arguments["max_tokens"] == 2_048
