"""Targeted behavioral regression tests for refactored evidence reader, VN provider, Live SEC, and graph helper submodules."""

from __future__ import annotations

import json
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from src.agent import specialist_graph_helpers as sg_helpers
from src.decision.models import QuestionRequirements
from src.ledger.evidence_ledger import EvidenceLedger
from src.research.filing_scope import FilingScope
from src.runtime import evidence_gated_llm_reader as reader
from src.runtime import evidence_reader_math as reader_math
from src.runtime import evidence_reader_retrieval as reader_retrieval
from src.runtime import evidence_reader_verifier as reader_verifier
from src.runtime import live_sec
from src.runtime import vn_provider_answers
from src.runtime import vn_provider_parsing
from src.runtime.market_provider import NormalizedFact, NormalizedIssuer, SourceLocator
from src.runtime.vietnam_provider import VietnamVasProvider


class _MiniRetriever:
    supports_document_scope = True

    def __init__(self, pages: dict[tuple[str, int], str], company: str = "Acme Corp"):
        self._pages = pages
        self.chunks = [
            {
                "chunk_id": f"{doc}:p{pg}:c0",
                "document_id": doc,
                "doc_name": doc,
                "page_number": pg,
                "text": txt,
                "company": company,
                "doc_type": "10-K",
                "fiscal_year": "2024",
                "reporting_periods": ["FY2024"],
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
        return "sha256:" + ("b" * 64)


def test_evidence_reader_math_tracing_and_safety_guards() -> None:
    # Python Decimal round() uses round-half-to-even (12.345 -> 12.34)
    assert reader_math._safe_eval_decimal("abs(-1410) + round(12.345, 2)") == Decimal("1422.34")
    assert reader_math._safe_eval_decimal("min(10, 4) + max(2, 9)") == Decimal("13")
    assert reader_math._safe_eval_decimal("10 / 0") is None
    assert reader_math._safe_eval_decimal("2 ** 100") is None
    assert reader_math._safe_eval_decimal("__import__('os').getcwd()") is None

    res, steps, literals = reader_math._trace_decimal_steps([
        "ocf = 14177",
        "capex = 1410",
        "fcf = ocf - capex",
    ])
    assert res == Decimal("12767")
    assert len(steps) == 3
    assert steps[-1].var_deps == ("ocf", "capex")
    assert Decimal("14177") in literals and Decimal("1410") in literals

    # Division by zero in a multi-step scratchpad fails closed
    bad_res, bad_steps, _ = reader_math._trace_decimal_steps(["a = 100", "b = 0", "r = a / b"])
    assert bad_res is None
    assert bad_steps == []


def test_evidence_reader_verifier_filters_ungrounded_and_accepts_grounded_claims() -> None:
    doc = "ACME_2024_10K"
    page_text = (
        "Consolidated Statements of Cash Flows (in millions)\n"
        "Operating cash flow was $1,200 million and capital expenditures were $300 million in FY2024."
    )
    ret = _MiniRetriever({(doc, 4): page_text})
    scope = FilingScope("Acme Corp", (doc,))
    page_entry = reader_retrieval._build_page_entry(ret, scope, doc, 4)
    assert page_entry is not None
    page_lookup = {(doc, 5): page_entry}

    proposals = [
        # Valid factual claim grounded verbatim
        {
            "statement": "Operating cash flow was $1,200 million and capital expenditures were $300 million in FY2024.",
            "document_id": doc,
            "page_1based": 5,
            "verbatim_quote": "Operating cash flow was $1,200 million and capital expenditures were $300 million in FY2024.",
        },
        # Valid calculated claim derived from grounded literals
        {
            "statement": "Free cash flow was $900 million in FY2024.",
            "document_id": doc,
            "page_1based": 5,
            "verbatim_quote": "Operating cash flow was $1,200 million and capital expenditures were $300 million in FY2024.",
            "formula_steps": ["ocf = 1200", "capex = 300", "fcf = ocf - capex"],
        },
        # Invalid: ungrounded literal 9999 not on page
        {
            "statement": "Adjusted figure was $9,999 million.",
            "document_id": doc,
            "page_1based": 5,
            "verbatim_quote": "Operating cash flow was $1,200 million and capital expenditures were $300 million in FY2024.",
            "formula": "9999 - 0",
        },
        # Invalid: fabricated quote not on page
        {
            "statement": "Management guided revenue of $5,000 million.",
            "document_id": doc,
            "page_1based": 5,
            "verbatim_quote": "Management explicitly guided FY2025 revenue of $5,000 million.",
        },
    ]

    verified, drops, _ = reader_verifier._verify_proposed_claims(
        raw_claims=proposals,
        question="What was Acme Corp's FY2024 free cash flow?",
        scope=scope,
        page_lookup=page_lookup,
        retriever=ret,
    )
    assert len(verified) == 2
    assert "ungrounded_formula_literal" in drops
    assert "hallucinated_or_non_verbatim_quote" in drops


def test_evidence_reader_followup_retrieval_honors_monkeypatch_hook(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    doc = "ACME_2024_10K"
    ret = _MiniRetriever({
        (doc, 0): "FORM 10-K\nTable of Contents\nNote 12 Debt ... 5",
        (doc, 4): "Note 12 Debt: Long-term debt totaled $2,500 million as of FY2024.",
    })
    scope = FilingScope("Acme Corp", (doc,))
    seen_calls: list[tuple[str, int]] = []
    orig_builder = reader_retrieval._build_page_entry

    def _spy_builder(r: Any, s: FilingScope, d: str, p0: int, **kw: Any) -> dict[str, Any] | None:
        seen_calls.append((d, p0))
        return orig_builder(r, s, d, p0, **kw)

    monkeypatch.setattr(reader, "_build_page_entry", _spy_builder)
    entries = reader._retrieve_followup_pages(
        ret,
        scope,
        target_docs=(doc,),
        follow_up_queries=["Note 12 Debt long-term debt"],
        requested_pages=[{"document_id": doc, "page_1based": 5}],
        already_seen={(doc, 0)},
        max_new_pages=3,
    )
    assert len(entries) == 1
    assert (doc, 4) in seen_calls


class _MiniReaderContext:
    def __init__(self, retriever: Any, request_id: str, question: str) -> None:
        self.retriever = retriever
        self.request_id = request_id
        self.ledger = EvidenceLedger(request_id)
        self.requirements = QuestionRequirements(question=question)
        self.coverage = None
        self.decision = None
        self.generation = None
        self.verification = None
        self.source_chunks: dict[str, dict[str, Any]] = {}
        self.calculations: list[Any] = []
        self.evidence_id_by_chunk_id: dict[str, str] = {}
        self.preferred_evidence_by_chunk_id: dict[str, str] = {}
        self.rejected_chunk_ids: set[str] = set()
        self.stage_recorder = None
        self.budget_tracker = SimpleNamespace(
            retrieval_calls=0,
            llm_calls=0,
            input_tokens=0,
            output_tokens=0,
            estimated_cost=0.0,
        )


def test_evidence_reader_e2e_ledger_and_refinement_abstain_guards() -> None:
    doc = "ACME_2024_10K"
    page_text = "Acme Corp reported FY2024 revenue of $800 million and operating income of $200 million."
    ret = _MiniRetriever({(doc, 2): page_text})
    scope = FilingScope("Acme Corp", (doc,))
    q = "What was Acme Corp's FY2024 operating margin?"

    def _good_proposer(sys_p: str, usr_p: str) -> str:
        return json.dumps({
            "answerable": True,
            "unmet_reason": None,
            "summary_answer": "Acme Corp's FY2024 operating margin was 25.00%.",
            "claims": [
                {
                    "statement": "Acme Corp reported FY2024 revenue of $800 million and operating income of $200 million.",
                    "document_id": doc,
                    "page_1based": 3,
                    "verbatim_quote": page_text,
                },
                {
                    "statement": "Acme Corp's FY2024 operating margin was 25.00%.",
                    "document_id": doc,
                    "page_1based": 3,
                    "verbatim_quote": page_text,
                    "formula_steps": ["opinc = 200", "rev = 800", "margin = opinc / rev * 100"],
                },
            ],
        })

    ctx = _MiniReaderContext(ret, "req-reader-1", q)
    budget = reader.LLMBudgetTracker(max_usd=Decimal("1.0"))
    answer, verification = reader.run_evidence_gated_llm_reader(
        question=q,
        context=ctx,
        scope=scope,
        llm_proposer=_good_proposer,
        company_name="Acme Corp",
        budget_tracker=budget,
    )
    assert "25" in answer
    assert verification.disposition.value == "VERIFIED"
    assert budget.total_calls == 1
    assert len(ctx.calculations) == 3
    assert ctx.calculations[-1].result == Decimal("25.00")
    assert len(ctx.calculations[-1].depends_on_calculation_ids) == 2

    # Refinement with exhausted budget fails closed with zero LLM calls
    exhausted = reader.LLMBudgetTracker(max_usd=Decimal("0.0"))
    called = {"n": 0}

    def _never_called(sys_p: str, usr_p: str) -> str:
        called["n"] += 1
        return "{}"

    ref_ctx = _MiniReaderContext(ret, "req-ref-1", q)
    _, ref_ver, ref_meta = reader.run_evidence_grounded_refinement(
        question=q,
        context=ref_ctx,
        scope=scope,
        plan=None,
        candidate_answer="Prior partial draft",
        candidate_verification=None,
        risk_signals=("missing_operands",),
        llm_proposer=_never_called,
        company_name="Acme Corp",
        budget_tracker=exhausted,
    )
    assert ref_ver.disposition.value == "ABSTAIN"
    assert called["n"] == 0
    assert ref_meta.get("llm_calls", 0) == 0


def test_vn_provider_parsing_and_answers_none_locator_and_zero_denom(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # 1. Pure parsing helpers
    assert vn_provider_parsing._extract_vn_requested_period("Doanh thu thuần năm 2024 của FPT là bao nhiêu?") == "FY2024"
    assert vn_provider_parsing._extract_vn_requested_period("LNST quý 2 năm 2024 của VNM?") == "Q2 FY2024"
    assert vn_provider_parsing._extract_vn_requested_scope("Báo cáo tài chính công ty mẹ năm 2024") == "parent"
    assert vn_provider_parsing._extract_vn_requested_scope("Báo cáo hợp nhất năm 2024") == "consolidated"
    cutoffs = vn_provider_parsing._extract_two_comparison_cutoffs("So sánh tại mốc 2024-07-28 với 2024-08-20")
    assert cutoffs == ("2024-07-28", "2024-08-20")
    assert "triệu đồng" in vn_provider_parsing._format_vnd_display(Decimal("1250000000000"), out_lang="vi")

    # 2. Advisory brief handles facts with locator=None cleanly without AttributeError
    provider = VietnamVasProvider(root=tmp_path)
    issuer = NormalizedIssuer(
        issuer_id="VN_HOSE:TEST",
        market="VN_HOSE",
        provider=provider.provider_id,
        ticker="TEST",
        name="CTCP Thử Nghiệm",
        native_id="TEST",
        default_currency="VND",
        accounting_regime="VAS-TT200",
    )
    fact_no_locator = NormalizedFact(
        fact_id="f1",
        issuer_id=issuer.issuer_id,
        filing_id="filing-1",
        market="VN_HOSE",
        provider=provider.provider_id,
        metric_id="revenue",
        fiscal_period="FY2024",
        period_start="2024-01-01",
        period_end="2024-12-31",
        reporting_scope="consolidated",
        accounting_basis="VAS-TT200",
        value=Decimal("1000"),
        currency="VND",
        scale=1_000_000,
        filing_date="2025-03-31",
        form_type="BCTC_NAM",
        locator=None,
    )
    loc = SourceLocator(
        locator_type="pdf_table_cell",
        filing_id="filing-1",
        page=5,
        quoted_span="Doanh thu thuần 0",
        row_label="Doanh thu thuần",
    )
    fact_zero_rev = NormalizedFact(
        fact_id="f_rev0",
        issuer_id=issuer.issuer_id,
        filing_id="filing-1",
        market="VN_HOSE",
        provider=provider.provider_id,
        metric_id="revenue",
        fiscal_period="FY2024",
        period_start="2024-01-01",
        period_end="2024-12-31",
        reporting_scope="consolidated",
        accounting_basis="VAS-TT200",
        value=Decimal("0"),
        currency="VND",
        scale=1_000_000,
        filing_date="2025-03-31",
        form_type="BCTC_NAM",
        locator=loc,
    )
    fact_ni = NormalizedFact(
        fact_id="f_ni",
        issuer_id=issuer.issuer_id,
        filing_id="filing-1",
        market="VN_HOSE",
        provider=provider.provider_id,
        metric_id="net_income",
        fiscal_period="FY2024",
        period_start="2024-01-01",
        period_end="2024-12-31",
        reporting_scope="consolidated",
        accounting_basis="VAS-TT200",
        value=Decimal("100"),
        currency="VND",
        scale=1_000_000,
        filing_date="2025-03-31",
        form_type="BCTC_NAM",
        locator=loc,
    )

    monkeypatch.setattr(provider, "retrieve_financial_facts", lambda *a, **kw: [fact_no_locator])
    monkeypatch.setattr(provider, "_fact_to_source", lambda f, iss, citation: {"id": f"s{citation}", "citation": citation})
    adv = vn_provider_answers.answer_vn_advisory_brief(
        provider,
        issuer=issuer,
        req_period="FY2024",
        req_scope="consolidated",
        cutoff_iso="2025-12-31",
        pinned_ver=None,
        out_lang="vi",
        started=0.0,
    )
    assert adv["status"] == "UNSUPPORTED"
    assert "revenue" in adv["answer"]

    # 3. Zero denominator in answer_vn_derived_ratio abstains cleanly
    monkeypatch.setattr(provider, "retrieve_financial_facts", lambda *a, **kw: [fact_ni, fact_zero_rev])
    ratio_zero = vn_provider_answers.answer_vn_derived_ratio(
        provider,
        issuer=issuer,
        matched_metric="net_margin",
        req_period="FY2024",
        req_scope="consolidated",
        cutoff_iso="2025-12-31",
        pinned_ver=None,
        out_lang="vi",
        started=0.0,
    )
    assert ratio_zero["status"] == "ABSTAIN"
    assert "zero_denominator" in ratio_zero["verification"]["reason_codes"]


def test_specialist_graph_helpers_and_live_sec_service_exports(tmp_path: Path) -> None:
    # 1. Specialist graph pure helpers
    clauses = sg_helpers._output_clauses("What were Acme's FY2024 revenue and operating margin?")
    assert len(clauses) == 2
    assert sg_helpers._has_uncovered_multipart_clause(
        "What were Acme's FY2024 revenue and dividends?",
        "Acme's FY2024 revenue was $500 million.",
    )
    assert sg_helpers._missing_percentage_margin(
        "What was Acme's FY2024 % margin?",
        "Acme's operating income was $100 million.",
    )
    assert not sg_helpers._missing_percentage_margin(
        "What was Acme's FY2024 % margin?",
        "Acme's operating margin was 20.0%.",
    )
    assert sg_helpers._sanitize_trace_token("FAST / route:ok! ") == "FAST_/_route:ok"
    assert sg_helpers._execution_status("UNSUPPORTED", None) == "UNSUPPORTED"
    assert sg_helpers._execution_status("VERIFIED", None) == "ABSTAIN"

    # 2. LiveSecService preserves watchlist_monitor and all refactored delegate methods
    svc = live_sec.LiveSecService(root=tmp_path, client=None)
    monitor = svc.watchlist_monitor(poll_interval_seconds=900)
    assert monitor is not None
    for method_name in (
        "_resolve_single_metric_operand",
        "_resolve_cell_plan",
        "_execute_metric_plan",
        "_render_verified_cells_answer",
        "_answer_credit_facility_question",
        "explain_margin_change",
        "watchlist_monitor",
    ):
        assert callable(getattr(svc, method_name, None)), f"Missing LiveSecService.{method_name}"
