"""M21 unit tests (100% offline): Evidence-Gated Open-QA LLM Reader pre/post verification & counterfactuals."""

from __future__ import annotations

import json
from decimal import Decimal
from typing import Any

from src.agent.complexity_router import ComplexityRouter
from src.agent.specialist_graph import SpecialistResearchGraph
from src.research.corpus_map import CorpusMap
from src.runtime.evidence_gated_llm_reader import (
    LLMBudgetTracker,
    _safe_eval_decimal,
    check_pre_gate,
    locate_verbatim_span,
)
from src.research.filing_scope import FilingScope


class _StubPageRetriever:
    supports_document_scope = True

    def __init__(self, pages: dict[tuple[str, int], str], company_by_doc: dict[str, str]):
        self._pages = pages
        self.chunks = [
            {
                "chunk_id": f"{doc}:p{pg}:c0",
                "document_id": doc,
                "doc_name": doc,
                "page_number": pg,
                "text": txt,
                "company": company_by_doc[doc],
                "doc_type": "10-K",
                "source_url": f"https://www.sec.gov/Archives/{doc}.pdf",
            }
            for (doc, pg), txt in pages.items()
        ]

    def retrieve(self, query: str, *, top_k: int = 10, document_ids: tuple[str, ...] = ()) -> list[dict[str, Any]]:
        allowed = set(document_ids)
        return [c for c in self.chunks if not allowed or c["document_id"] in allowed][:top_k]

    def get_source_page(self, doc: str, page: int) -> str | None:
        return self._pages.get((doc, page))

    def get_page_chunks(self, doc: str, page: int) -> list[dict[str, Any]]:
        return [c for c in self.chunks if c["document_id"] == doc and c["page_number"] == page]

    def get_document_sha256(self, doc: str) -> str:
        return "sha256:" + ("a" * 64)


def _make_graph(pages: dict[tuple[str, int], str], company: str, doc_id: str, proposer: Any, budget: LLMBudgetTracker | None = None) -> SpecialistResearchGraph:
    ret = _StubPageRetriever(pages, {doc_id: company})
    router = ComplexityRouter(CorpusMap.from_chunks(ret.chunks))
    return SpecialistResearchGraph(
        router=router,
        retriever=ret,
        enable_llm_fallback=True,
        llm_proposer=proposer,
        llm_budget_tracker=budget,
    )


def test_safe_eval_decimal_and_verbatim_locator() -> None:
    assert _safe_eval_decimal("(500 - 400) / 400 * 100") == Decimal("25")
    assert _safe_eval_decimal("__import__('os').system('echo x')") is None
    assert _safe_eval_decimal("10 / 0") is None

    page = "During FY2023, Acme Corp\u2019s card member retention rate remained strong at 98.2% across all regions."
    found = locate_verbatim_span(page, "Acme Corp's card member retention rate remained strong at 98.2%")
    assert found is not None
    span, slice_text = found
    assert page[span[0]:span[1]] == slice_text
    assert "98.2%" in slice_text

    # M24: Handle Groq Unicode non-breaking hyphen (\u2011), narrow no-break space (\u202f), and pypdf table spaces
    table_page = "Long-term debt, net $ 14,738 million at 2.93 % effective interest rate for cards-in-force."
    q_groq = "Long\u2011term debt, net $14,738\u202fmillion at 2.93% effective interest rate for cards\u2011in\u2011force"
    found2 = locate_verbatim_span(table_page, q_groq)
    assert found2 is not None
    span2, slice2 = found2
    assert table_page[span2[0]:span2[1]] == slice2
    assert "14,738" in slice2 and "2.93 %" in slice2


def test_pre_gates_block_with_zero_llm_calls() -> None:
    calls = {"n": 0}

    def _fail_if_called(sys_p: str, usr_p: str) -> str:
        calls["n"] += 1
        return "{}"

    pages = {
        ("ACME_2023_10K", 0): "FORM 10-K\nAcme Corp",
        ("ACME_2023_10K", 12): "Acme Corp reported revenue of $500 million in FY2023 and $400 million in FY2022.",
    }
    graph = _make_graph(pages, "Acme Corp", "ACME_2023_10K", _fail_if_called)
    for chunk in graph.retriever.chunks:
        chunk["reporting_periods"] = ["FY2023"]

    # 1. Forecast blocked (0 LLM calls)
    r_fc = graph.run("What will Acme Corp revenue be in FY2028?")
    assert r_fc.status in {"UNSUPPORTED", "ABSTAIN"}
    assert calls["n"] == 0

    # 2. Sealed issuer PFGC blocked (0 LLM calls)
    ok_pfgc, _, reason_pfgc = check_pre_gate("What was PFGC revenue in FY2023?", FilingScope("PFGC", ("PFGC_2023_10K",)))
    assert not ok_pfgc and reason_pfgc == "policy_blocked:reserved_sealed_issuer"

    # 3. Cross-scope trap blocked (0 LLM calls)
    r_trap = graph.run("Compute Acme Corp annual revenue using only quarterly Q2 figures.")
    assert r_trap.status in {"UNSUPPORTED", "ABSTAIN"}
    assert calls["n"] == 0

    # 4. Unfiled future fiscal year blocked (0 LLM calls)
    r_future = graph.run("What was Acme Corp customer retention rate in FY2026?")
    assert r_future.status in {"UNSUPPORTED", "ABSTAIN"}
    assert calls["n"] == 0


def test_evidence_gated_verified_with_decimal_calc_and_counterfactual_withdrawal() -> None:
    quote = "In FY2023, Acme Corp recognized a joint venture gain of $500 million versus $400 million in FY2022."
    pages = {
        ("ACME_2023_10K", 0): "FORM 10-K\nAcme Corp",
        ("ACME_2023_10K", 14): f"Note 9 - Joint Ventures. {quote} Management attributed this to partner divestitures.",
    }

    def _good_proposer(sys_p: str, usr_p: str) -> str:
        return json.dumps({
            "answerable": True,
            "unmet_reason": None,
            "summary_answer": "Acme Corp's joint venture gain increased by 25% from $400 million to $500 million.",
            "claims": [{
                "statement": "Acme Corp's joint venture gain increased by 25% from $400 million in FY2022 to $500 million in FY2023.",
                "document_id": "ACME_2023_10K",
                "page_1based": 15,
                "verbatim_quote": quote,
                "operands": [
                    {"label": "jv_gain_2023", "value": "500", "unit": "USD million"},
                    {"label": "jv_gain_2022", "value": "400", "unit": "USD million"},
                ],
                "formula": "(500 - 400) / 400 * 100",
            }],
        })

    budget = LLMBudgetTracker(max_usd=Decimal("0.10"))
    graph = _make_graph(pages, "Acme Corp", "ACME_2023_10K", _good_proposer, budget=budget)
    res = graph.run("How much did Acme Corp's joint venture gain increase in FY2023?")
    assert res.status == "VERIFIED"
    assert res.execution_trace is not None
    assert res.execution_trace.executed_reader == "evidence_gated_llm_reader"
    assert res.usage.llm_calls == 1
    assert len(res.calculations) == 1
    assert res.calculations[0].result == Decimal("25")
    cited_evs = [r for r in res.ledger_snapshot.evidence_records if r.evidence_id in set(res.citation_evidence_ids)]
    assert len(cited_evs) >= 1
    ev = cited_evs[0]
    assert ev.page == 15 and ev.page_text_span is not None
    page_body = " ".join(pages[("ACME_2023_10K", 14)].split())
    assert page_body[ev.page_text_span[0]:ev.page_text_span[1]] == quote

    # ALCE Counterfactual: remove supporting sentence from physical page -> MUST withdraw claim!
    cf_pages = {
        ("ACME_2023_10K", 0): "FORM 10-K\nAcme Corp",
        ("ACME_2023_10K", 14): "Note 9 - Joint Ventures. Management discussed general partnership structure.",
    }
    cf_graph = _make_graph(cf_pages, "Acme Corp", "ACME_2023_10K", _good_proposer)
    cf_res = cf_graph.run("How much did Acme Corp's joint venture gain increase in FY2023?")
    assert cf_res.status in {"UNSUPPORTED", "ABSTAIN"}


def test_post_verifier_rejects_hallucinated_quote_and_wrong_math_and_smuggled_summary() -> None:
    quote = "In FY2023, Acme Corp recognized a joint venture gain of $500 million versus $400 million in FY2022."
    pages = {
        ("ACME_2023_10K", 0): "FORM 10-K\nAcme Corp",
        ("ACME_2023_10K", 14): f"Note 9 - Joint Ventures. {quote}",
    }

    # 1. Hallucinated quote rejected
    def _hallucinating_quote(sys_p: str, usr_p: str) -> str:
        return json.dumps({
            "answerable": True,
            "summary_answer": "Gain was $900 million.",
            "claims": [{
                "statement": "Gain was $900 million.",
                "document_id": "ACME_2023_10K",
                "page_1based": 15,
                "verbatim_quote": "Acme Corp recognized a fabricated gain of $900 million in FY2023.",
            }],
        })

    res_hq = _make_graph(pages, "Acme Corp", "ACME_2023_10K", _hallucinating_quote).run(
        "What was Acme Corp's joint venture gain in FY2023?"
    )
    assert res_hq.status in {"UNSUPPORTED", "ABSTAIN"}

    # 2. Wrong LLM arithmetic rejected by Python Decimal verifier
    def _wrong_math(sys_p: str, usr_p: str) -> str:
        return json.dumps({
            "answerable": True,
            "summary_answer": "Growth was 75%.",
            "claims": [{
                "statement": "Growth was 75%.",
                "document_id": "ACME_2023_10K",
                "page_1based": 15,
                "verbatim_quote": quote,
                "operands": [{"label": "a", "value": "500"}, {"label": "b", "value": "400"}],
                "formula": "(500 - 400) / 400 * 100",
            }],
        })

    res_math = _make_graph(pages, "Acme Corp", "ACME_2023_10K", _wrong_math).run(
        "What percentage did Acme Corp's joint venture gain grow in FY2023?"
    )
    assert res_math.status in {"UNSUPPORTED", "ABSTAIN"}

    # 3. Budget exhausted -> 0 LLM calls
    called = {"n": 0}

    def _budget_probe(sys_p: str, usr_p: str) -> str:
        called["n"] += 1
        return "{}"

    res_b = _make_graph(
        pages, "Acme Corp", "ACME_2023_10K", _budget_probe, budget=LLMBudgetTracker(max_usd=Decimal("0"))
    ).run("What was Acme Corp's joint venture gain in FY2023?")
    assert res_b.status in {"UNSUPPORTED", "ABSTAIN"}
    assert called["n"] == 0


def test_two_round_toc_guided_followup_and_ellipsis_span() -> None:
    note_quote = "In FY2023, Acme Corp completed the Alpha separation and recorded a non-operating gain of $310 million."
    pages = {
        ("ACME_2023_10K", 0): "FORM 10-K\nAcme Corp\nTable of Contents\nItem 1. Business ... 3\nItem 7. MD&A ... 20\nItem 8. Financial Statements ... 40\nNote 14 - Subsidiary Separation ... 42",
        ("ACME_2023_10K", 4): "Item 1. General overview of Acme Corp operations across global manufacturing sites.",
        ("ACME_2023_10K", 41): f"Note 14 - Subsidiary Separation. {note_quote} Tax impacts were immaterial.",
    }
    calls = {"n": 0}

    def _two_round_proposer(sys_p: str, usr_p: str) -> str:
        calls["n"] += 1
        payload = json.loads(usr_p)
        if payload.get("retrieval_round") == 1:
            assert "filing_toc" in payload
            return json.dumps({
                "answerable": False,
                "unmet_reason": "Note 14 Subsidiary Separation is not in Round-1 excerpts",
                "follow_up_queries": ["Note 14 Subsidiary Separation non-operating gain"],
                "requested_pages": [{"document_id": "ACME_2023_10K", "page_1based": 42}],
                "claims": [],
            })
        return json.dumps({
            "answerable": True,
            "summary_answer": "Acme Corp recorded a $310 million non-operating gain from the Alpha separation.",
            "claims": [{
                "statement": "Acme Corp recorded a $310 million non-operating gain from the Alpha separation.",
                "document_id": "ACME_2023_10K",
                "page_1based": 42,
                "verbatim_quote": "In FY2023, Acme Corp completed the Alpha separation ... recorded a non-operating gain of $310 million",
            }],
        })

    # Stub retriever returns only page 4 in Round 1 and omits page 41 from chunks so BM25 cannot see it until Round 2 TOC page request!
    class _Round1MissRetriever(_StubPageRetriever):
        def __init__(self, all_pages: dict[tuple[str, int], str], company_by_doc: dict[str, str]):
            super().__init__(all_pages, company_by_doc)
            self._all_chunks = list(self.chunks)
            self.chunks = [c for c in self._all_chunks if c["page_number"] != 41]

        def retrieve(self, query: str, *, top_k: int = 10, document_ids: tuple[str, ...] = ()) -> list[dict[str, Any]]:
            return [c for c in self.chunks if c["page_number"] == 4][:top_k]

        def get_page_chunks(self, doc: str, page: int) -> list[dict[str, Any]]:
            return [c for c in self._all_chunks if c["document_id"] == doc and c["page_number"] == page]

    ret = _Round1MissRetriever(pages, {"ACME_2023_10K": "Acme Corp"})
    router = ComplexityRouter(CorpusMap.from_chunks(ret._all_chunks))
    graph = SpecialistResearchGraph(router=router, retriever=ret, enable_llm_fallback=True, llm_proposer=_two_round_proposer)
    res = graph.run("What unusual one-time profit did Acme Corp book in FY2023?")
    assert res.status == "VERIFIED"
    assert calls["n"] == 2
    assert res.usage.llm_calls == 2
    assert "$310 million" in res.answer
    cited_evs = [r for r in res.ledger_snapshot.evidence_records if r.evidence_id in set(res.citation_evidence_ids)]
    assert cited_evs and cited_evs[0].page == 42 and cited_evs[0].page_text_span is not None



def test_hybrid_respects_pins_and_excludes_injected_structural_hits():
    from src.runtime.evidence_gated_llm_reader import _retrieve_candidate_pages, _retrieve_followup_pages

    class IgnoringBackend(_StubPageRetriever):
        def retrieve(self, query, **kwargs):
            return self.chunks

        def get_source_page(self, doc, page):
            assert doc == "allowed"
            return super().get_source_page(doc, page)

    retriever = IgnoringBackend({("other", 1): "Revenue 900", ("allowed", 0): "Revenue 500"},
                                {"other": "Corp", "allowed": "Corp"})
    scope = FilingScope(entity="Corp", documents=("other", "allowed"), allowed_documents=frozenset({"allowed"}))
    trace = {}
    pages = _retrieve_candidate_pages(retriever, scope, "Revenue", structured_hits=[("other", 1), ("allowed", 0)],
                                      trace=trace, prioritize_coverage=True)
    assert [p["document_id"] for p in pages] == ["allowed"]
    assert trace["structured"] == trace["dense"] == [("allowed", 0)]
    assert not _retrieve_followup_pages(retriever, scope, target_docs=("other",), follow_up_queries=["Revenue"],
                                        requested_pages=[], already_seen=set())


def test_multi_entity_explicit_document_scope_preserves_budget():
    from src.research.filing_scope import ScopedFilingRetriever

    backend = _StubPageRetriever({("a", 0): "X", ("a", 1): "Y", ("b", 0): "Z"}, {"a": "A", "b": "B"})
    scope = FilingScope(entity="A", documents=("a", "b"), entities=("A", "B"),
                        documents_by_entity=(("A", ("a",)), ("B", ("b",))))
    scoped = ScopedFilingRetriever(backend, scope)
    assert sum(scope.allocate_per_entity_budget(1).values()) == 1
    assert [c["document_id"] for c in scoped.retrieve("X", top_k=2, document_ids=("a", "b"))] == ["a", "b"]
    assert len(scoped.retrieve("X", top_k=2, document_ids=("a",))) == 2


def test_retrieval_metrics_keep_unmeasured_and_distinguish_complete_support():
    from scripts.compare_chunk_retrieval import summarize_pages

    labels = [{"id": "one", "aligned": True, "gold_pages_exact": [2, 6]}]
    results = summarize_pages({"a": {"one": [2]}, "b": {"one": None}}, labels, 10)
    assert results["a"]["any@10"] == 1 and results["a"]["all@10"] == 0
    assert results["a"]["mrr@10"] == 1 and results["a"]["ndcg@10"] < 1
    assert results["b"] == {"unmeasured": 1}


def test_hybrid_excerpt_matches_table_anchor_after_formatting_and_bounds_header():
    from src.runtime.evidence_gated_llm_reader import _format_page_excerpt_preserving_newlines as excerpt

    header = "Balance sheet\nUSD million\nFY2024   FY2023\nAssets"
    body = "\nOther items   1   2" * 60 + "\nInventory   127   98"
    result = excerpt(header + body, "Inventory 127 98", 180)
    assert "FY2024 | FY2023" in result and "Inventory | 127 | 98" in result
    assert len(result) <= 180
    for limit in (0, 20, 80, 100):
        assert len(excerpt("Long title " * 60 + body, "Inventory 127 98", limit)) <= limit


def test_cross_language_hints_and_energy_context_do_not_rewrite_source():
    from src.runtime.evidence_gated_llm_reader import _bm25_tokenize, _expand_financial_query

    query = "Doanh thu v\u00e0 l\u1ee3i nhu\u1eadn sau thu\u1ebf"
    expanded = _expand_financial_query(query)
    assert expanded.startswith(query) and "revenue" in expanded and "net income" in expanded
    assert _bm25_tokenize(query) == _bm25_tokenize("doanh thu va loi nhuan sau thue")
    assert "barrels" not in _expand_financial_query("Factory production volume")
    assert "barrels" in _expand_financial_query("Oil production volume")


def test_reader_targets_only_missing_financial_input_and_retains_bound_page(monkeypatch):
    from types import SimpleNamespace

    from src.runtime import evidence_gated_llm_reader as reader

    scope = FilingScope(entity="Corp", documents=("doc",), pinned_document="doc")
    retriever = _StubPageRetriever({("doc", 0): "Summary"}, {"doc": "Corp"})
    history, requests = [], []

    def entry(n, body):
        return dict(document_id="doc", page_0based=n, page_1based=n+1, section_header="Financials", excerpt=body)

    def follow(*args, **kwargs):
        requests.append(kwargs)
        return [entry(4, "Consolidated financing ($M) | 2025\nInterest expense | 15")]

    def propose(system, user):
        history.append(json.loads(user))
        return json.dumps({"answerable": False, "claims": []})

    monkeypatch.setattr(reader, "_retrieve_candidate_pages", lambda *a, **kw: [
        entry(0, "General information"), entry(1, "Consolidated results ($M) | 2025\nEBIT | 30"),
    ])
    monkeypatch.setattr(reader, "_retrieve_followup_pages", follow)
    monkeypatch.setattr(reader, "_abstain_result", lambda **kw: kw["reason"])
    result = reader.run_evidence_gated_llm_reader(
        question="Interest coverage using EBIT in FY2025?", context=SimpleNamespace(
            retriever=retriever, budget_tracker=SimpleNamespace(llm_calls=0, input_tokens=0, output_tokens=0),
        ),
        scope=scope, llm_proposer=propose, max_pages=2,
    )
    assert result.startswith("unanswerable:")
    assert len(requests) == 1 and requests[0]["target_docs"] == ("doc",)
    assert len(requests[0]["follow_up_queries"]) == 1
    assert "2025 gross interest expense" in requests[0]["follow_up_queries"][0]
    assert history[0]["retrieval_hints"]["not_bound_in_visible_table"] == ["gross_interest@2025"]
    assert history[1]["retrieval_hints"]["not_bound_in_visible_table"] == []
    assert sorted(p["page_1based"] for p in history[1]["filing_excerpts"]) == [2, 5]


def test_derived_request_cannot_be_completed_with_raw_inputs():
    from types import SimpleNamespace

    from src.runtime.evidence_gated_llm_reader import _missing_derived_output

    question = "Calculate interest coverage using EBIT."
    row = SimpleNamespace(statement="EBIT was 24 million.", calc_result=None, calc_unit="USD")
    assert _missing_derived_output(question, [row])
    assert not _missing_derived_output(question, [row, SimpleNamespace(statement="Interest coverage was 2.4x.")])


def test_derived_result_must_cover_every_requested_margin():
    from types import SimpleNamespace

    from src.runtime.evidence_gated_llm_reader import _missing_derived_output

    gross = SimpleNamespace(statement="Gross profit margin was 32%.")
    net = SimpleNamespace(statement="Net margin was 8%.")
    question = "Calculate gross profit margin and net margin."
    assert _missing_derived_output(question, [gross])
    assert not _missing_derived_output(question, [gross, net])
    assert not _missing_derived_output("Bien loi nhuan rong?", [net])
    assert not _missing_derived_output("Explain the net margin decline.", [])
