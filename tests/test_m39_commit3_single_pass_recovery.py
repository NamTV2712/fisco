"""Commit 3 Paired Counterfactual Tests:
Single-pass offline recovery across all 5 recovery families (quantitative first, then qualitative),
verifying zero hardcoding, max 1 pass, strict FilingScope isolation, and 0 hosted calls.
"""

from __future__ import annotations

from decimal import Decimal
from typing import Any

from configs.offline_guard import offline_socket_guard
from src.agent.complexity_router import ComplexityRouter
from src.agent.specialist_graph import SpecialistResearchGraph
from src.research.corpus_map import CorpusMap
from src.research.filing_scope import FilingScope
from src.runtime.offline_recovery import (
    RecoveredOperand,
    plan_output_requirements,
    run_single_pass_offline_recovery,
)


class _ScopedStubRetriever:
    supports_document_scope = True

    def __init__(self, pages: dict[tuple[str, int], str], company: str = "Synthetic Energy Co") -> None:
        self._pages = pages
        self.chunks: list[dict[str, Any]] = []
        for (doc_id, pg0), body in sorted(pages.items()):
            self.chunks.append(
                {
                    "chunk_id": f"{doc_id}:p{pg0}:c0",
                    "document_id": doc_id,
                    "doc_name": doc_id,
                    "doc_type": "10-K",
                    "company": company,
                    "page_number": pg0,
                    "text": body,
                    "filing_date": "2025-02-20",
                }
            )

    def get_source_page(self, doc_id: str, page_0based: int) -> str | None:
        return self._pages.get((doc_id, page_0based))

    def get_page_chunks(self, doc_id: str, page_0based: int) -> list[dict[str, Any]]:
        return [c for c in self.chunks if c["document_id"] == doc_id and c["page_number"] == page_0based]

    def get_document_sha256(self, doc_id: str) -> str:
        return "sha256:" + ("b" * 64)

    def retrieve(self, query: str, *, top_k: int = 10, document_ids: tuple[str, ...] = ()) -> list[dict[str, Any]]:
        allowed = set(document_ids)
        return [c for c in self.chunks if not allowed or c["document_id"] in allowed][:top_k]


def test_f1_missing_derived_quotient_vs_absolute_amount_control() -> None:
    """Asking cost/BOE produces quotient in sentence 1; asking absolute dollar cost returns dollar figure."""
    pages = {
        ("SYN_2024_10K", 0): "FORM 10-K\nSynthetic Energy Co\nFY2024",
        ("SYN_2024_10K", 10): "Consolidated Cash Flows\nMetric | 2024\nCapital expenditures | 3,645",
        ("SYN_2024_10K", 20): "Production Summary\nMetric | 2024\nTotal consolidated production | 270",
    }
    ret = _ScopedStubRetriever(pages)
    scope = FilingScope(entity="SYN", documents=("SYN_2024_10K",))

    with offline_socket_guard():
        # Case A: Operands already present in draft -> computes immediately in 0 extra passes!
        init_ops = (
            RecoveredOperand("capex", Decimal("3645"), "USD million", "SYN_2024_10K", "sha256:" + "b" * 64, 10, (0, 29), "Capital expenditures | 3,645", pages[("SYN_2024_10K", 10)], "FY2024", "consolidated"),
            RecoveredOperand("production", Decimal("270"), "MMBoe", "SYN_2024_10K", "sha256:" + "b" * 64, 20, (0, 33), "Total consolidated production | 270", pages[("SYN_2024_10K", 20)], "FY2024", "consolidated"),
        )
        ratio_res = run_single_pass_offline_recovery(
            question="What is Synthetic Energy Co's CapEx-to-total-production ratio ($/boe) in FY2024?",
            scope=scope,
            retriever=ret,
            initial_operands=init_ops,
            issuer="Synthetic Energy Co",
        )
        abs_res = run_single_pass_offline_recovery(
            question="What were Synthetic Energy Co's total capital expenditures in FY2024?",
            scope=scope,
            retriever=ret,
            issuer="Synthetic Energy Co",
        )

    assert ratio_res.status == "VERIFIED"
    assert ratio_res.recovery_passes_used == 0
    assert "$13.50/boe" in ratio_res.answer.splitlines()[0]
    assert len(ratio_res.calculations) == 1 and ratio_res.calculations[0].result == Decimal("13.50")

    assert abs_res.status == "VERIFIED"
    assert abs_res.plan.output_kind == "absolute_amount"
    assert "$3645 million" in abs_res.answer
    assert "/boe" not in abs_res.answer.casefold()


def test_f2_realized_price_vs_total_revenue_and_consolidated_vs_us_scope_counterfactuals() -> None:
    """Same tables: realized price ignores marketing/total rev; total rev still valid when asked; consolidated vs U.S. pick different rows."""
    pages = {
        ("SYN_2024_10K", 0): "FORM 10-K\nSynthetic Energy Co\nFY2024",
        ("SYN_2024_10K", 12): (
            "Consolidated Statements of Income ($M)\n"
            "Line Item | 2024\n"
            "Crude oil, condensate, natural gas and NGL sales | 17,378\n"
            "Gathering, processing and marketing | 6,320\n"
            "Total Operating Revenues | 23,698"
        ),
        ("SYN_2024_10K", 25): (
            "Annual Production Volumes (MMBoe) & Reserves\n"
            "Region | 2024\n"
            "United States | 333\n"
            "Trinidad | 55.7\n"
            "Total consolidated production | 388.7\n"
            "Total net proved reserves | 4,748"
        ),
    }
    ret = _ScopedStubRetriever(pages)
    scope = FilingScope(entity="SYN", documents=("SYN_2024_10K",))

    with offline_socket_guard():
        price_res = run_single_pass_offline_recovery(
            question="What was Synthetic Energy Co's avg price received in $/boe in FY2024?",
            scope=scope,
            retriever=ret,
            issuer="Synthetic Energy Co",
        )
        tot_rev_res = run_single_pass_offline_recovery(
            question="What were Synthetic Energy Co's total operating revenues in FY2024?",
            scope=scope,
            retriever=ret,
            issuer="Synthetic Energy Co",
        )
        consol_prod = run_single_pass_offline_recovery(
            question="What is Synthetic Energy Co's whole company production-to-1P ratio in FY2024?",
            scope=scope,
            retriever=ret,
            issuer="Synthetic Energy Co",
        )
        us_prod = run_single_pass_offline_recovery(
            question="What is Synthetic Energy Co's United States only production-to-1P ratio in FY2024?",
            scope=scope,
            retriever=ret,
            issuer="Synthetic Energy Co",
        )

    # Realized price uses 17,378 / 388.7 = $44.71/boe (NOT 23,698 / 388.7 = $60.97/boe!)
    assert price_res.status == "VERIFIED"
    assert "$44.71/boe" in price_res.answer
    assert "60.9" not in price_res.answer

    # Total revenue query STILL validly uses Total Operating Revenues ($23,698M)!
    assert tot_rev_res.status == "VERIFIED"
    assert "$23698 million" in tot_rev_res.answer

    # Same table: consolidated picks Total 388.7 (8.19%); U.S. only picks United States 333 (7.01%)!
    assert consol_prod.status == "VERIFIED"
    assert "8.19%" in consol_prod.answer and "388.7" in consol_prod.answer
    assert us_prod.status == "VERIFIED"
    assert "7.01%" in us_prod.answer and "333" in us_prod.answer


def test_f3_interest_coverage_three_way_and_ccc_three_way_counterfactuals() -> None:
    """Interest coverage: both gross & net -> gross; only net -> net; user asks net -> net.
    CCC: full COGS -> exact VERIFIED; OpEx-only standard -> PARTIAL; OpEx-only proxy requested -> labeled VERIFIED.
    """
    pages_both = {
        ("SYN_2024_10K", 5): (
            "Non-GAAP Reconciliation & Financing ($M) | 2024\n"
            "EBITDAX | 7,739\n"
            "Interest expense | 401\n"
            "Net financing costs | 363"
        ),
    }
    pages_net_only = {
        ("SYN_2024_10K", 5): (
            "Non-GAAP Reconciliation & Financing ($M) | 2024\n"
            "EBITDAX | 7,739\n"
            "Net financing costs | 363"
        ),
    }
    pages_ccc_full = {
        ("SYN_2024_10K", 6): (
            "Balance Sheet & Income Statement ($M) | 2024\n"
            "Inventories | 500\n"
            "Accounts receivable | 1,000\n"
            "Accounts payable | 1,200\n"
            "Total revenues | 10,000\n"
            "Cost of goods sold | 6,000"
        ),
    }
    pages_ccc_opex_only = {
        ("SYN_2024_10K", 6): (
            "Balance Sheet & Income Statement ($M) | 2024\n"
            "Inventories | 985\n"
            "Accounts receivable | 2,650\n"
            "Accounts payable | 2,464\n"
            "Total operating revenues | 23,698\n"
            "Total operating expenses | 15,616"
        ),
    }
    scope = FilingScope(entity="SYN", documents=("SYN_2024_10K",))

    with offline_socket_guard():
        ic_gross = run_single_pass_offline_recovery(
            question="Interest coverage ratio (calculation with EBITDAX) in FY2024?",
            scope=scope,
            retriever=_ScopedStubRetriever(pages_both),
        )
        ic_net_only = run_single_pass_offline_recovery(
            question="Interest coverage ratio (calculation with EBITDAX) in FY2024?",
            scope=scope,
            retriever=_ScopedStubRetriever(pages_net_only),
        )
        ic_user_net = run_single_pass_offline_recovery(
            question="Interest coverage ratio (calculation with EBITDAX) using net financing costs in FY2024?",
            scope=scope,
            retriever=_ScopedStubRetriever(pages_both),
        )

        ccc_exact = run_single_pass_offline_recovery(
            question="What is the current CCC?",
            scope=scope,
            retriever=_ScopedStubRetriever(pages_ccc_full),
        )
        ccc_no_cogs = run_single_pass_offline_recovery(
            question="What is the current CCC?",
            scope=scope,
            retriever=_ScopedStubRetriever(pages_ccc_opex_only),
        )
        ccc_proxy_ok = run_single_pass_offline_recovery(
            question="What is the current CCC using Total Operating Expenses proxy?",
            scope=scope,
            retriever=_ScopedStubRetriever(pages_ccc_opex_only),
        )

    # 3-way interest coverage controls
    assert ic_gross.status == "VERIFIED" and "19.30x" in ic_gross.answer
    assert ic_net_only.status == "VERIFIED" and "21.32x" in ic_net_only.answer and "only interest basis" in ic_net_only.answer
    assert ic_user_net.status == "VERIFIED" and "21.32x" in ic_user_net.answer and "requested net" in ic_user_net.answer

    # 3-way CCC controls
    assert ccc_exact.status == "VERIFIED" and len(ccc_exact.calculations) == 1
    assert ccc_no_cogs.status == "PARTIAL" and "missing_cogs_line_item_proxy_not_requested" in ccc_no_cogs.answer
    assert ccc_proxy_ok.status == "VERIFIED" and "proxy" in ccc_proxy_ok.answer.casefold()


def test_f4_missing_period_three_way_yoy_vs_cagr_vs_cumulative_on_same_data() -> None:
    """Ask YoY stepwise, CAGR, and cumulative change on the SAME 2022-2024 table."""
    pages = {
        ("SYN_2024_10K", 4): (
            "Consolidated Statements of Earnings ($M)\n"
            "Line Item | 2024 | 2023 | 2022\n"
            "Oil, gas and NGL sales | 11,176 | 10,791 | 14,082"
        ),
    }
    ret = _ScopedStubRetriever(pages)
    scope = FilingScope(entity="SYN", documents=("SYN_2024_10K",))

    # Give only 2022 & 2024 as initial operands (missing 2023!)
    init_endpoints = (
        RecoveredOperand("sales_2022", Decimal("14082"), "USD million", "SYN_2024_10K", "sha256:" + "b" * 64, 4, (0, 30), "Oil, gas and NGL sales | 11,176 | 10,791 | 14,082", pages[("SYN_2024_10K", 4)], "FY2022", "consolidated"),
        RecoveredOperand("sales_2024", Decimal("11176"), "USD million", "SYN_2024_10K", "sha256:" + "b" * 64, 4, (0, 30), "Oil, gas and NGL sales | 11,176 | 10,791 | 14,082", pages[("SYN_2024_10K", 4)], "FY2024", "consolidated"),
    )

    with offline_socket_guard():
        yoy = run_single_pass_offline_recovery(
            question="Relative O&G sales change from 2022 to 2024 YoY?",
            scope=scope,
            retriever=ret,
            initial_operands=init_endpoints,
        )
        cagr = run_single_pass_offline_recovery(
            question="What was O&G sales CAGR from 2022 to 2024?",
            scope=scope,
            retriever=ret,
            initial_operands=init_endpoints,
        )
        cum = run_single_pass_offline_recovery(
            question="What was the cumulative change in O&G sales from 2022 to 2024?",
            scope=scope,
            retriever=ret,
            initial_operands=init_endpoints,
        )

    # YoY stepwise REQUIRED 2023 -> triggered 1 recovery pass -> computed -23.37% and +3.57%!
    assert yoy.plan.required_years == ("2022", "2023", "2024")
    assert yoy.recovery_passes_used == 1
    assert yoy.status == "VERIFIED"
    assert "-23.37%" in yoy.answer and "+3.57%" in yoy.answer

    # CAGR needed ONLY 2022 & 2024 -> 0 recovery passes -> computed -10.91%/-10.92%!
    assert cagr.plan.required_years == ("2022", "2024")
    assert cagr.recovery_passes_used == 0
    assert cagr.status == "VERIFIED"
    assert "-10.9" in cagr.answer

    # Cumulative change needed ONLY 2022 & 2024 -> 0 recovery passes -> computed -20.64%!
    assert cum.plan.required_years == ("2022", "2024")
    assert cum.recovery_passes_used == 0
    assert cum.status == "VERIFIED"
    assert "-20.64%" in cum.answer


def test_f5_qualitative_causal_withdrawal_and_negative_premise_separation() -> None:
    """Causal clause present -> VERIFIED direct answer; causal clause removed -> PARTIAL withdrawn;
    Negative premise with contradicting fact -> factual_refutation; without fact -> strict_refusal.
    """
    pages_with_cause = {
        ("SYN_2024_10K", 8): (
            "Item 7 MD&A: Operating margin declined from 50.5% to 33.8% in FY2024, "
            "primarily due to higher DD&A and increased lease and well costs."
        ),
    }
    pages_without_cause = {
        ("SYN_2024_10K", 8): "Item 7 MD&A: Operating margin declined from 50.5% to 33.8% in FY2024.",
    }
    pages_with_debt = {
        ("SYN_2024_10K", 9): "Balance Sheet ($M) | 2024\nTotal debt | 4,752",
    }
    pages_no_debt = {
        ("SYN_2024_10K", 9): "General corporate overview with no balance sheet figures.",
    }
    scope = FilingScope(entity="SYN", documents=("SYN_2024_10K",))

    with offline_socket_guard():
        q_cause = run_single_pass_offline_recovery(
            question="Why did operating margin decline in FY2024?",
            scope=scope,
            retriever=_ScopedStubRetriever(pages_with_cause),
        )
        q_no_cause = run_single_pass_offline_recovery(
            question="Why did operating margin decline in FY2024?",
            scope=scope,
            retriever=_ScopedStubRetriever(pages_without_cause),
        )
        refute = run_single_pass_offline_recovery(
            question="Confirm that the company had zero debt in FY2024.",
            scope=scope,
            retriever=_ScopedStubRetriever(pages_with_debt),
        )
        strict_ref = run_single_pass_offline_recovery(
            question="Confirm that the company had zero debt in FY2024.",
            scope=scope,
            retriever=_ScopedStubRetriever(pages_no_debt),
        )

    assert q_cause.status == "VERIFIED" and "higher dd&a" in q_cause.answer.casefold()
    assert q_no_cause.status == "PARTIAL"
    assert "missing_causal_explanation_in_filing" in q_no_cause.answer
    assert "dd&a" not in q_no_cause.answer.casefold()

    assert refute.status == "VERIFIED"
    assert refute.qualitative_refutation_mode == "factual_refutation"
    assert "4752" in refute.answer

    assert strict_ref.status == "ABSTAIN"
    assert strict_ref.qualitative_refutation_mode == "strict_refusal"


def test_single_pass_recovery_respects_pinned_document_and_graph_zero_llm_integration() -> None:
    """Recovery MUST stay strictly inside pinned_document and run via SpecialistResearchGraph with 0 LLM calls."""
    pages = {
        ("SYN_2024_10K", 0): "FORM 10-K\nSynthetic Energy Co\nFY2024",
        ("SYN_2024_10K", 5): "Non-GAAP Reconciliation ($M) | 2024\nEBITDAX | 7,739\nInterest expense | 401",
        ("OTHER_DOC_2024_10K", 5): "Non-GAAP Reconciliation ($M) | 2024\nEBITDAX | 9,999\nInterest expense | 100",
    }
    ret = _ScopedStubRetriever(pages, company="Synthetic Energy Co")
    pinned_scope = FilingScope(
        entity="SYN",
        documents=("SYN_2024_10K", "OTHER_DOC_2024_10K"),
        pinned_document="SYN_2024_10K",
    )

    with offline_socket_guard():
        rec = run_single_pass_offline_recovery(
            question="Interest coverage ratio (calculation with EBITDAX) in FY2024?",
            scope=pinned_scope,
            retriever=ret,
            issuer="Synthetic Energy Co",
        )
        assert rec.status == "VERIFIED"
        assert "19.30x" in rec.answer
        assert "99.99x" not in rec.answer  # NEVER leaked from unpinned OTHER_DOC!
        assert rec.recovery_passes_used <= 1

        # End-to-end through SpecialistResearchGraph with enable_offline_recovery=True and NO LLM proposer ($0.00!)
        graph_pages = {
            ("SYN_2024_10K", 0): "FORM 10-K\nSynthetic Energy Co\nFY2024",
            ("SYN_2024_10K", 5): "Non-GAAP Reconciliation ($M) | 2024\nEBITDAX | 7,739\nInterest expense | 401",
        }
        g_ret = _ScopedStubRetriever(graph_pages, company="Synthetic Energy Co")
        graph = SpecialistResearchGraph(
            router=ComplexityRouter(CorpusMap.from_chunks(g_ret.chunks)),
            retriever=g_ret,
            enable_llm_fallback=False,
            enable_offline_recovery=True,
        )
        res = graph.run("What is Synthetic Energy Co's FY2024 interest coverage ratio (calculation with EBITDAX)?")
        assert res.status == "VERIFIED"
        assert res.usage.llm_calls == 0
        assert "19.30x" in res.answer

    # Quick planner sanity check
    p_yoy = plan_output_requirements("O&G sales YoY change from 22 to 24?")
    assert p_yoy.period_mode == "yoy_stepwise" and p_yoy.required_years == ("2022", "2023", "2024")
