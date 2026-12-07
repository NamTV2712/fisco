"""M28 unit tests: SQLite LLM disk cache, 10-K Section/Note boost, multi-part escalation guard, RAGAS context centering."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from scripts.run_m27_ragas_eval import _extract_contexts_for_case
from scripts.run_official_ragas_compat import load_shared_dotenv
from src.agent.specialist_graph import _clause_coverage_count, _has_uncovered_multipart_clause
from src.runtime.evidence_gated_llm_reader import _get_doc_section_note_map, _section_note_boost_pages
from src.runtime.llm_disk_cache import SqliteLLMCache, get_cache_stats, wrap_with_disk_cache


class _FakePages:
    def __init__(self, data: dict[tuple[str, int], str]) -> None:
        self._data = data

    def get(self, doc: str, pg: int) -> str:
        return self._data.get((doc, pg), "")

    def page_numbers(self, doc: str) -> list[int]:
        return sorted(pg for d, pg in self._data if d == doc)


class _FakeRetriever:
    def __init__(self, pages: _FakePages) -> None:
        self.pdf_pages = pages

    def get_source_page(self, doc: str, pg: int) -> str:
        return self.pdf_pages.get(doc, pg)


def test_sqlite_llm_disk_cache_hits_and_persists(tmp_path: Path) -> None:
    db = tmp_path / "cache.sqlite"
    calls = {"n": 0}

    def _base_llm(sys_p: str, usr_p: str) -> str:
        calls["n"] += 1
        return f'{{"ok": true, "n": {calls["n"]}}}'

    _base_llm.model_id = "test-model-1"  # type: ignore[attr-defined]
    cached = wrap_with_disk_cache(_base_llm, cache_path=db)

    r1 = cached("sys", "usr-1")
    r2 = cached("sys", "usr-1")
    r3 = cached("sys", "usr-2")
    assert r1 == r2 == '{"ok": true, "n": 1}'
    assert r3 == '{"ok": true, "n": 2}'
    assert calls["n"] == 2
    assert get_cache_stats(cached) == {"cache_hits": 1, "cache_misses": 2}

    # Reopen from disk — still a cache hit with 0 new underlying calls
    store2 = SqliteLLMCache(db)
    cached2 = wrap_with_disk_cache(_base_llm, cache=store2)
    assert cached2("sys", "usr-1") == r1
    assert calls["n"] == 2
    store2.close()


def test_section_note_structure_map_boosts_matching_10k_notes() -> None:
    pages = _FakePages({
        ("ACME_2024_10K", 0): "Table of Contents\nItem 1. Business\nItem 1A. Risk Factors\nItem 3. Legal Proceedings\nItem 7. MD&A\nItem 8. Financial Statements",
        ("ACME_2024_10K", 20): "Item 1. Business\nGeneral overview of operations and product lines.",
        ("ACME_2024_10K", 50): "Note 7 — Derivative Financial Instruments\nWe use commodity swaps and collars to hedge oil price risk.",
        ("ACME_2024_10K", 51): "Fair value of derivative hedge contracts totaled $42 million.",
        ("ACME_2024_10K", 70): "Note 16 — Commitments and Contingencies\nThe company is subject to royalty litigation and environmental lawsuits.",
        ("ACME_2024_10K", 71): "Pending legal proceedings involve $18 million in accrued litigation reserves.",
    })
    ret = _FakeRetriever(pages)
    spans = _get_doc_section_note_map(ret, "ACME_2024_10K")
    titles = [t for _, _, t, _ in spans]
    assert any("Note 7" in t for t in titles)
    assert any("Note 16" in t for t in titles)

    lit_boost = _section_note_boost_pages(ret, ("ACME_2024_10K",), "major litigation and royalty lawsuits", {("ACME_2024_10K", 70): 5.0})
    assert ("ACME_2024_10K", 70) in lit_boost[:3]

    hedge_boost = _section_note_boost_pages(ret, ("ACME_2024_10K",), "commodity derivative hedging swaps", {("ACME_2024_10K", 50): 5.0})
    assert ("ACME_2024_10K", 50) in hedge_boost[:3]


def test_multipart_query_escalation_guard_general_and_safe() -> None:
    q_multi = "EOGs 24 avg asking price (in $/Bbls) & total dividend payout? Filing context: EOG, 10-K FY2024."
    ans_partial = "Total common stock dividends paid in FY2024 were $2,115 million [Source 1]."
    ans_full = "Average realized crude oil price was $77.45 per barrel and total dividend payout was $2,115 million [Source 1]."

    assert _has_uncovered_multipart_clause(q_multi, ans_partial) is True
    assert _has_uncovered_multipart_clause(q_multi, ans_full) is False
    assert _clause_coverage_count(q_multi, ans_full) > _clause_coverage_count(q_multi, ans_partial)

    # Compound financial phrases must NOT falsely trigger multi-part escalation
    assert _has_uncovered_multipart_clause(
        "What was FY2024 property, plant and equipment and oil and gas revenue?",
        "FY2024 revenue was $15 billion.",
    ) is False
    assert _has_uncovered_multipart_clause(
        "What is the FY2024 selling, general and administrative expense?",
        "SG&A expense was $320 million.",
    ) is False


def test_ragas_context_extraction_centers_on_cited_value_and_recovers_cover() -> None:
    long_page = ("Filler header text. " * 220) + "Operating margin for PepsiCo Europe was 14.8% in FY2022. " + ("Trailing footer. " * 60)
    assert len(long_page) > 4500
    fake_pages: Any = _FakePages({
        ("PEP_2022_10K", 40): long_page,
        ("AMCOR_2023_10K", 0): "",  # Simulate empty pypdf page where RecoveredCover text lives in src["value"]
    })

    case_long = {
        "sources": [{"document": "PEP_2022_10K", "page": 41, "value": "Operating margin for PepsiCo Europe was 14.8%"}],
        "ranked_pages": [],
    }
    ctxs_long = _extract_contexts_for_case(case_long, fake_pages, max_contexts=5)
    assert len(ctxs_long) == 1
    assert "14.8%" in ctxs_long[0]

    case_cover = {
        "sources": [{"document": "AMCOR_2023_10K", "page": 1, "value": "Indicate by check mark whether the registrant is a large accelerated filer: Yes"}],
        "ranked_pages": [],
    }
    ctxs_cover = _extract_contexts_for_case(case_cover, fake_pages, max_contexts=5)
    assert len(ctxs_cover) == 1
    assert "large accelerated filer" in ctxs_cover[0]


def test_shared_dotenv_loader_does_not_override_existing_env(tmp_path: Path, monkeypatch: Any) -> None:
    env_file = tmp_path / ".env"
    env_file.write_text('GROQ_API_KEY="from_file"\nNEW_SHARED_KEY=hello_world\n', encoding="utf-8")
    monkeypatch.setenv("GROQ_API_KEY", "already_set")
    monkeypatch.delenv("NEW_SHARED_KEY", raising=False)
    loaded = load_shared_dotenv(env_file)
    assert loaded == {"NEW_SHARED_KEY": "hello_world"}
