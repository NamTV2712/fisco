from scripts.run_d8_retrieval_ablation import _merged_pages, _ndcg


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
