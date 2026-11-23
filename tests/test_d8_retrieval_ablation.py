import pytest

from scripts.run_d8_retrieval_ablation import (
    _comparison_case_ids,
    _merged_pages,
    _ndcg,
    _percentile,
)


def test_retrieval_ablation_page_merge_interleaves_query_slots_and_deduplicates_pages():
    case = {"tasks": [
        {"candidates": [
            {"document_id": "A", "page_number": 1},
            {"document_id": "A", "page_number": 1},
            {"document_id": "A", "page_number": 2},
        ]},
        {"candidates": [
            {"document_id": "B", "page_number": 3},
            {"document_id": "A", "page_number": 2},
        ]},
    ]}

    assert _merged_pages(case) == [("A", 1), ("B", 3), ("A", 2)]


def test_retrieval_ablation_ndcg_uses_binary_physical_page_relevance():
    ranked = [("A", 1), ("B", 1), ("A", 2)]
    gold = {("B", 1), ("A", 2)}

    assert _ndcg(ranked, gold, 3) == 0.6934264036172708
    assert _ndcg(ranked, gold, 10) < 1.0


def test_retrieval_latency_percentiles_use_nearest_rank_and_exclude_no_call_rows():
    calls = [2.0, 5.0, 8.0, 10.0]

    assert _percentile(calls, 0.50) == 5.0
    assert _percentile(calls, 0.95) == 10.0
    assert _percentile([], 0.95) == 0.0


def test_retrieval_called_population_excludes_questions_without_retrieval():
    baseline = {
        "retrieved": {"retrieval_latency_ms": 10.0},
        "not_routed": {"retrieval_latency_ms": 0.0},
    }
    challenger = {
        "retrieved": {"retrieval_latency_ms": 11.0},
        "not_routed": {"retrieval_latency_ms": 0.0},
    }

    assert _comparison_case_ids(baseline, challenger, "all") == ["not_routed", "retrieved"]
    assert _comparison_case_ids(baseline, challenger, "retrieval_called") == ["retrieved"]


def test_retrieval_called_population_requires_identical_route_execution():
    baseline = {"question": {"retrieval_latency_ms": 10.0}}
    challenger = {"question": {"retrieval_latency_ms": 0.0}}

    with pytest.raises(ValueError, match="different retrieval-called populations"):
        _comparison_case_ids(baseline, challenger, "retrieval_called")
