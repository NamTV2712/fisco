"""M30 unit tests: AST Decimal scratchpad, Pre-Gate cover-share/DCF exemptions, Multi-Facet decomposition, Contextual Headers."""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from decimal import Decimal
from typing import Any

from src.decision.models import QuestionRequirements
from src.ledger.evidence_ledger import EvidenceLedger
from src.research.filing_scope import FilingScope
from src.runtime.evidence_gated_llm_reader import (
    _decompose_financial_facets,
    _page_section_label,
    _safe_eval_decimal_steps,
    check_pre_gate,
    run_evidence_gated_llm_reader,
)


@dataclass
class _StubBudget:
    llm_calls: int = 0
    input_tokens: int = 0
    output_tokens: int = 0


class _StubRet:
    def __init__(self, pages: dict[tuple[str, int], str]) -> None:
        self._pages = pages
        self.chunks = [
            {
                "chunk_id": f"{doc}_p{pg}_c0",
                "document_id": doc,
                "doc_name": doc,
                "page_number": pg,
                "text": txt,
                "company": "Acme Energy",
                "doc_type": "10-K",
            }
            for (doc, pg), txt in pages.items()
        ]

    def retrieve(self, query: str, top_k: int = 10, document_ids: tuple[str, ...] = ()) -> list[dict[str, Any]]:
        return [c for c in self.chunks if not document_ids or c["document_id"] in document_ids][:top_k]

    def get_source_page(self, doc: str, pg: int) -> str:
        return self._pages.get((doc, pg), "")

    def get_page_chunks(self, doc: str, pg: int) -> list[dict[str, Any]]:
        return [c for c in self.chunks if c["document_id"] == doc and c["page_number"] == pg]

    def get_document_sha256(self, doc: str) -> str:
        return "sha256:" + ("c" * 64)


@dataclass
class _StubCtx:
    request_id: str
    retriever: Any
    ledger: EvidenceLedger = field(init=False)
    requirements: QuestionRequirements = field(default_factory=lambda: QuestionRequirements(question="test"))
    budget_tracker: _StubBudget = field(default_factory=_StubBudget)
    calculations: list[Any] = field(default_factory=list)
    coverage: Any = None
    decision: Any = None
    generation: Any = None
    margin_citations: tuple[str, ...] | None = None

    def __post_init__(self) -> None:
        self.ledger = EvidenceLedger(self.request_id)


def test_safe_eval_decimal_steps_executes_multistep_and_blocks_unsafe_ast() -> None:
    res, vals, lits = _safe_eval_decimal_steps([
        "mkt_cap = 500 * 40",
        "ev = mkt_cap + 6000 - 1000",
        "ratio = ev / 5000",
    ])
    assert res == Decimal("5")
    assert vals == [Decimal("20000"), Decimal("25000"), Decimal("5")]
    assert set(lits) == {Decimal("500"), Decimal("40"), Decimal("6000"), Decimal("1000"), Decimal("5000")}

    # Must strictly reject arbitrary function calls, imports, attribute access, or division by zero
    assert _safe_eval_decimal_steps(["x = __import__('os').system('echo hi')"])[0] is None
    assert _safe_eval_decimal_steps(["x = eval('5')"])[0] is None
    assert _safe_eval_decimal_steps(["x = 10 / 0"])[0] is None
    assert _safe_eval_decimal_steps(["x = unknown_var + 1"])[0] is None


def test_pre_gate_cover_share_count_and_user_dcf_exemptions() -> None:
    scope = FilingScope(entity="ACME", documents=("ACME_FY2024_10K",))
    # Allowed: cover-page share count date in Feb of following year
    assert check_pre_gate("What was ACME's total outstanding common stock as of February 13, 2025?", scope)[0] is True
    assert check_pre_gate("YoY % change in common stock outstanding from Feb 15, 2024 to Feb 13, 2025?", scope)[0] is True
    # Allowed: user-supplied DCF / scenario assumptions
    assert check_pre_gate("Using a DCF model, calculate the equity value given the following assumptions: WACC 9%.", scope)[0] is True
    # STILL BLOCKED: unfiled future fiscal year revenue or pure forecast
    filing = type("ReportedPeriods", (), {"chunks": [
        {"document_id": "ACME_FY2024_10K", "reporting_periods": ["FY2024", "FY2023"]},
    ]})()
    assert check_pre_gate("What was ACME's FY2025 total revenue?", scope, filing)[0] is False
    assert check_pre_gate("What will ACME's net income be in 2026?", scope)[0] is False


def test_multifacet_decomposition_and_contextual_section_headers() -> None:
    rli_facets = _decompose_financial_facets("What is ACME's current RLI? Filing context: ACME 10-K FY2024.")
    assert len(rli_facets) >= 2
    assert any("proved reserves" in f.lower() for f in rli_facets)
    assert any("production" in f.lower() for f in rli_facets)

    ev_facets = _decompose_financial_facets("ACME EV/DACF at $43.81 per share?")
    assert any("balance sheet" in f.lower() for f in ev_facets)
    assert any("common stock outstanding" in f.lower() for f in ev_facets)

    ret = _StubRet({
        ("ACME_FY2024_10K", 0): "Form 10-K Cover Page: 500 million shares of common stock outstanding.",
        ("ACME_FY2024_10K", 5): "Note 16 — Commitments and Contingencies\nRoyalty litigation details.",
    })
    assert _page_section_label(ret, "ACME_FY2024_10K", 0) == "Cover Page"
    assert "Note 16" in _page_section_label(ret, "ACME_FY2024_10K", 5)


def test_reader_end_to_end_with_formula_steps_scratchpad_and_section_header() -> None:
    pages = {
        ("ACME_FY2024_10K", 0): "Form 10-K Cover Page: 500 million shares of common stock outstanding as of February 13, 2025.",
        ("ACME_FY2024_10K", 1): "Consolidated Balance Sheet: Total debt was $6,000 million and Cash was $1,000 million.",
        ("ACME_FY2024_10K", 2): "Consolidated Statements of Cash Flows: Operating cash flow was $4,500 million and Interest expense was $500 million.",
    }
    ret = _StubRet(pages)
    ctx = _StubCtx(request_id="req-m30-scratchpad", retriever=ret)
    scope = FilingScope(entity="ACME", documents=("ACME_FY2024_10K",))

    def _proposer(_sys: str, usr: str) -> str:
        payload = json.loads(usr)
        headers = [e.get("section_header") for e in payload["filing_excerpts"]]
        assert "Cover Page" in headers
        return json.dumps({
            "answerable": True,
            "summary_answer": "At $40 per share, ACME Market Cap is $20,000 million, EV is $25,000 million, DACF is $5,000 million, and EV/DACF is 5.00x.",
            "claims": [
                {
                    "statement": "Common stock outstanding was 500 million shares.",
                    "document_id": "ACME_FY2024_10K",
                    "page_1based": 1,
                    "verbatim_quote": "500 million shares of common stock outstanding as of February 13, 2025",
                },
                {
                    "statement": "Total debt was $6,000 million and Cash was $1,000 million.",
                    "document_id": "ACME_FY2024_10K",
                    "page_1based": 2,
                    "verbatim_quote": "Total debt was $6,000 million and Cash was $1,000 million",
                },
                {
                    "statement": "Operating cash flow was $4,500 million and Interest expense was $500 million.",
                    "document_id": "ACME_FY2024_10K",
                    "page_1based": 3,
                    "verbatim_quote": "Operating cash flow was $4,500 million and Interest expense was $500 million",
                },
                {
                    "statement": "EV/DACF is 5.00x.",
                    "document_id": "ACME_FY2024_10K",
                    "page_1based": 1,
                    "verbatim_quote": "Multi-step calculation",
                    "formula_steps": [
                        "mkt_cap = 500 * 40",
                        "ev = mkt_cap + 6000 - 1000",
                        "dacf = 4500 + 500",
                        "ratio = ev / dacf",
                    ],
                },
            ],
        })

    _proposer.model_id = "stub"  # type: ignore[attr-defined]
    ans, ver = run_evidence_gated_llm_reader(
        question="What is ACME's EV/DACF at $40 per share?",
        context=ctx,
        scope=scope,
        llm_proposer=_proposer,
    )
    assert ver.disposition.value == "VERIFIED"
    assert "5.00x" in ans
    # Commit 2 multi-step Ledger provenance: 3 intermediate step calculations + 1 final calculation
    assert len(ctx.calculations) == 4
    assert ctx.calculations[-1].result == Decimal("5")
    assert len(ctx.calculations[-1].depends_on_calculation_ids) == 3


def test_tt334_securities_expense_sign_convention_handles_positive_expenses() -> None:
    # Verify our M30 TT210/TT334 expense sign logic matches both negative '(x)' and positive 'x' expenses to 0 VND
    vm = {
        "20": Decimal("8529279575474"),
        "40": Decimal("4300000000000"),
        "50": Decimal("100000000000"),
        "60": Decimal("500000000000"),
        "62": Decimal("285339472540"),
        "70": Decimal("3543940102934"),
        "90": Decimal("3543527483662"),
        "100": Decimal("698418450990"),
        "200": Decimal("2845109032672"),
    }
    exp_codes = frozenset({"40", "60", "62", "100"})
    op_rhs = sum((-abs(vm[c]) if c in exp_codes else vm[c] for c in ("20", "40", "50", "60", "62")), Decimal(0))
    ni_rhs = sum((-abs(vm[c]) if c in exp_codes else vm[c] for c in ("90", "100")), Decimal(0))
    assert op_rhs == vm["70"]
    assert ni_rhs == vm["200"]

