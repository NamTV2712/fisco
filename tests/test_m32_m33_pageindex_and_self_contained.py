"""M32/M33 tests: PageIndex-Lite zero-cost tree navigation, Focus-First synthesis,
self-contained SEC answers, divided-by interest-coverage routing, and contextual RAGAS headers.
"""

from __future__ import annotations

from scripts.run_m27_ragas_eval import _extract_contexts_for_case
from src.decision.capability_registry import detect_capability_operation
from src.runtime.evidence_gated_llm_reader import (
    _SYSTEM_PROMPT,
    _build_pageindex_lite_tree,
    _get_doc_section_note_map,
)


class _FakeTreeRetriever:
    def __init__(self, doc: str, pages: dict[int, str]) -> None:
        self._doc = doc
        self._pages = pages
        self.pdf_pages = self

    def page_numbers(self, doc: str) -> tuple[int, ...]:
        return tuple(sorted(self._pages.keys())) if doc == self._doc else ()

    def get_source_page(self, doc: str, pg: int) -> str | None:
        return self._pages.get(pg) if doc == self._doc else None


def test_pageindex_lite_zero_cost_tree_indexes_items_notes_and_tables() -> None:
    doc = "ACME_FY2024_10K"
    ret = _FakeTreeRetriever(
        doc,
        {
            0: "FORM 10-K ACME CORP. Common stock outstanding as of Feb 1, 2025: 500 million shares.",
            4: "ITEM 1. Business Overview\nACME explores oil and gas.",
            43: "Non-GAAP Financial Measures\nEBITDAX reconciliation table 2024 2023",
            55: "Consolidated Statements of Earnings\n(in millions)",
            80: "NOTE 16 - Commitments and Contingencies\nRoyalty litigation accrual $70 million.",
            101: "Supplemental Information on Oil and Gas Producing Activities\nProved Reserves Summary",
        },
    )
    spans = _get_doc_section_note_map(ret, doc)
    titles = [t for _, _, t, _ in spans]
    assert any("Item 1" in t for t in titles)
    assert any("[Table] Non-GAAP Financial Measures" in t for t in titles)
    assert any("[Table] Consolidated Statements of Earnings" in t for t in titles)
    assert any("Note 16" in t for t in titles)

    trees = _build_pageindex_lite_tree(ret, (doc,))
    assert len(trees) == 1
    entries = trees[0]["physical_page_tree"]
    assert entries[0].startswith("p1: Cover Page")
    # Exact 1-based physical page numbers (0-based 43 -> p44, 0-based 80 -> p81)
    assert any(e.startswith("p44-") or e.startswith("p44:") for e in entries)
    assert any(e.startswith("p81-") or e.startswith("p81:") for e in entries)
    assert "document_structure_tree" in _SYSTEM_PROMPT
    assert "FOCUS-FIRST CONCISE SYNTHESIS" in _SYSTEM_PROMPT


def test_adjusted_ebit_divided_by_interest_expense_routes_to_interest_coverage() -> None:
    m = detect_capability_operation("What was MGM Resorts' FY2022 adjusted EBIT divided by annual interest expense?")
    assert m is not None
    assert m.operation_id == "user_defined_ratio"
    assert m.section == "interest_coverage"


class _FakePdfPages:
    def __init__(self, pages: dict[tuple[str, int], str]) -> None:
        self._pages = pages

    def get(self, doc: str, pg: int) -> str | None:
        return self._pages.get((doc, pg))


def test_ragas_context_builder_adds_contextual_header_preserves_newlines_and_omits_noise() -> None:
    pdf_pages = _FakePdfPages({
        ("AMCOR_2023Q2_10Q", 14): "Note 7 Restructuring\nEmployee Costs   87.1%\nTotal   100.0%",
        ("AMCOR_2023Q2_10Q", 2): "Irrelevant Cover Page Noise",
    })
    case = {
        "sources": [{"document": "AMCOR_2023Q2_10Q", "page": 15, "row_label": "Employee Costs", "value": "87.1%"}],
        "ranked_pages": ["AMCOR_2023Q2_10Q#p2"],
    }
    ctxs = _extract_contexts_for_case(case, pdf_pages, max_contexts=5)  # type: ignore[arg-type]
    # Tight: ONLY the exact cited page (no noisy ranked_pages padding!)
    assert len(ctxs) == 1
    assert ctxs[0].startswith("[Filing: AMCOR_2023Q2_10Q | Page 15]\n")
    # Preserves table row newlines
    assert "Employee Costs 87.1%\nTotal 100.0%" in ctxs[0]
