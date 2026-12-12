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


def test_signed_literal_assignment_survives_and_remains_grounded():
    from decimal import Decimal

    from src.runtime.evidence_gated_llm_reader import _trace_decimal_steps

    value, steps, literals = _trace_decimal_steps(["cash = 128", "debt = 32", "net = cash - debt"])
    assert value == Decimal("96")
    assert set(literals) == {Decimal("128"), Decimal("32")}
    assert steps[-1].var_deps == ("cash", "debt")
    assert _trace_decimal_steps(["cash = 128", "bad = cash / 0"])[0] is None


def test_statement_votes_and_window_respect_scope_and_row():
    from src.retrieval.operand_coverage import row_context, statement_candidates

    needs = requirements("What are inventories for FY2023?")
    assert {n.key for n in needs} == {"inventories@2023"}
    text = "Consolidated Balance Sheets\nUSD thousands | 2023 | 2022\n" + "Other | 1 | 2\n"*200
    text += "Inventories | (900) | 820\n"
    documents = []
    def page(doc, index):
        documents.append(doc)
        return text
    backend = SimpleNamespace(pdf_pages=SimpleNamespace(statements={"a": [(1, "bs")], "b": [(2, "bs")]}),
                              get_source_page=page)
    assert statement_candidates(backend, ("a",), needs) == [("a", 1)]
    assert documents == ["a"]
    excerpt = row_context(text, needs, 1400, "fallback")
    assert len(excerpt) <= 1400 and "2023 | 2022" in excerpt and "(900) | 820" in excerpt
    assert row_context(text.replace("2023 | 2022", "unknown"), needs, 1400, "fallback") == "fallback"


def test_signed_operand_span_preserves_printed_thousands_separator():
    from decimal import Decimal

    from src.runtime.evidence_gated_llm_reader import _locate_number_span_on_page

    line = "Inventory | 8,451 | 7,303"
    span = _locate_number_span_on_page(line, Decimal("8451"), (0, len(line)))
    assert span and line[slice(*span)] == "8,451"
    assert _locate_number_span_on_page(line, Decimal("-8451"), (0, len(line))) is None


def test_comparative_operand_prefers_requirement_bound_source(monkeypatch):
    from src.generation import grounded_writer

    def observation(key, period, amount, linked):
        return SimpleNamespace(evidence_id=key, requirement_ids=("req",) if linked else (),
                               metric_id="income", fiscal_period=period, period_identity=None,
                               currency="USD", raw_value=amount, original_scale=None, company="Issuer")
    comparison = observation("prior", "FY2018", "410", False)
    original = observation("primary", "FY2018", "410", True)
    current = observation("current", "FY2019", "420", True)
    calculation = SimpleNamespace(input_evidence_ids=("prior", "current", "primary"), metric_id="income",
                                  company="Issuer")
    report = SimpleNamespace(calculations=(calculation,), requirements=SimpleNamespace(metrics=()),
                             revision_policy=None, sources=[SimpleNamespace(records=[comparison, current]),
                                                            SimpleNamespace(records=[original])])
    monkeypatch.setattr(grounded_writer, "calculation_sentence", lambda *args: "result")
    _, text = grounded_writer.DeterministicWriter.calculation_entries(report)[0]
    assert text.count("FY2018") == 1
    assert "FY2018. [Source 2]" in text
    assert "FY2019. [Source 1]" in text
    assert calculation.input_evidence_ids == ("prior", "current", "primary")


def test_rounded_intermediate_needs_own_support_before_ledger_write():
    from decimal import Decimal

    from src.runtime.evidence_gated_llm_reader import _operand_terms, _trace_decimal_steps

    for literal, external in [("0.25", False), ("0.249", True)]:
        result, steps, literals = _trace_decimal_steps(["fraction = 11 / 44", f"pct = {literal} * 100"])
        assert result is not None
        terms, prior = _operand_terms(SimpleNamespace(executed_steps=steps, formula_literals=literals))
        assert Decimal("0.25") in prior
        assert (Decimal(literal) in terms) == external


def test_margin_requires_derived_percentage_and_revenue():
    from src.agent.specialist_graph import _has_uncovered_multipart_clause

    question = "What is the FY2021 depreciation and amortization % margin?"
    assert _has_uncovered_multipart_clause(question, "D&A expense was USD 120 million.")
    assert not _has_uncovered_multipart_clause(question, "The margin was 6.0%.")
    assert {x.metric for x in requirements(question)} >= {"depreciation", "revenue"}


def test_date_range_is_not_a_second_financial_output():
    from src.verification.conclusion_verifier import _detect_multipart_requirements

    assert not _detect_multipart_requirements(
        "Find average assets between FY2020 and FY2021. Round to two decimals."
    )
    assert _detect_multipart_requirements("Show revenue and operating income.")


def test_exact_page_requests_precede_offset_guesses(monkeypatch):
    from src.runtime import evidence_gated_llm_reader as reader

    scope = SimpleNamespace(documents=("a", "b"), allowed_documents=None, pinned_document=None)
    monkeypatch.setattr(reader, "_build_page_entry", lambda r, s, d, i, **kw: (d, i))
    requested = [{"document_id": d, "page_1based": i}
                 for d, i in [("x", 9), ("a", True), ("a", 5), ("b", 12)]]
    result = reader._retrieve_followup_pages(None, scope, target_docs=scope.documents,
                                             follow_up_queries=[], requested_pages=requested,
                                             already_seen=set(), max_new_pages=2)
    assert result == [("a", 4), ("b", 11)]
