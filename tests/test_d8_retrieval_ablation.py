from scripts.run_d8_retrieval_ablation import _merged_pages, _ndcg, _percentile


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
