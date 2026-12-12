from types import SimpleNamespace

from src.retrieval.operand_coverage import requirements
from src.runtime.evidence_gated_llm_reader import _narrow_scope_documents


def test_balance_dates_are_not_income_periods():
    needs = requirements("FY2021 return on assets defined as income / average assets FY2020 and FY2021")
    assert {n.key for n in needs} == {"net_income@2021", "total_assets@2020", "total_assets@2021"}
    needs = requirements("FY23 inventory turnover defined as COGS / average inventory")
    assert {n.key for n in needs} == {"cogs@2023", "inventories@2022", "inventories@2023"}


def test_scope_honors_explicit_form_and_preserves_comparatives():
    scope = SimpleNamespace(documents=("a", "b", "c"), pinned_document=None,
                            allowed_documents=None, explicit_form=None)
    docs = {"a": {"doc_type": "10-K"}, "b": {"doc_type": "10-Q", "fiscal_year": 2021, "fiscal_quarter": 2},
            "c": {"doc_type": "10-Q", "fiscal_year": 2022, "fiscal_quarter": 2}}
    backend = SimpleNamespace(get_document_metadata=docs.get)
    for query, expected in [("Use the 10-K", ("a",)), ("Q2 FY2022", ("c",)),
                            ("10-Q Q2 FY2021 vs Q2 FY2022", ("b", "c"))]:
        assert _narrow_scope_documents(scope, query, backend) == expected


def test_direction_uses_underlying_amounts_and_ignores_threshold_questions():
    from decimal import Decimal

    from src.generation.grounded_writer import calculation_sentence

    calc = SimpleNamespace(operation="growth", result=Decimal("0.00"), metric_id="revenue",
                           normalized_inputs=("1000000", "1000001"), fiscal_period="FY1 to FY2", company="Example")
    for question, expected in (("Did revenue grow?", "Yes, "), ("Did revenue fall?", "No, "),
                               ("Did revenue increase by 10%?", "Example")):
        req = SimpleNamespace(question=question, metrics=[])
        assert calculation_sentence(calc, [1, 2], None, req).startswith(expected)


def test_sparse_unicode_tokenization_matches_full_normalization():
    from src.ingestion.vn_pdf_parser import strip_vietnamese_diacritics
    from src.runtime.evidence_gated_llm_reader import _bm25_tokenize

    text = "Revenue " * 600 + "Gi\u00e1 b\u00e1n \u0110\u1ed3ng e\u0301quity \u2014 \u20ac"
    assert _bm25_tokenize(text) == _bm25_tokenize(strip_vietnamese_diacritics(text))
