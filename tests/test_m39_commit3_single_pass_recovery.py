"""Commit 3 Paired Counterfactual Tests:
Single-pass offline recovery across all 5 recovery families (quantitative first, then qualitative),
verifying zero hardcoding, max 1 pass, strict FilingScope isolation, and 0 hosted calls.
"""

from __future__ import annotations

import hashlib
import json
from contextlib import closing
from datetime import date
from decimal import Decimal
from http.client import HTTPConnection
from threading import Thread
from types import SimpleNamespace
from typing import Any

import pytest

from configs.offline_guard import offline_socket_guard
from scripts.run_local_research import LocalResearchServer
from src.agent.complexity_router import ComplexityRouter
from src.agent.specialist_graph import SpecialistResearchGraph
from src.research.corpus_map import CorpusMap
from src.research.filing_scope import FilingScope, ScopedFilingRetriever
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
        ("SYN_2024_10K", 10): "Consolidated Cash Flows ($M)\nMetric | 2024\nCapital expenditures | 3,645",
        ("SYN_2024_10K", 20): "Production Summary (MMBoe)\nMetric | 2024\nTotal consolidated production | 270",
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
            "All production was sold.\nAnnual Production Volumes (MMBoe) & Reserves\n"
            "Region | 2024\n"
            "United States | 333\n"
            "Trinidad | 55.7\n"
            "Total consolidated production | 388.7\n"
            "Total net proved reserves | 4,748\n"
            "United States proved reserves | 4,000"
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

    # Both operands follow the same reporting scope.
    assert consol_prod.status == "VERIFIED"
    assert "8.19%" in consol_prod.answer and "388.7" in consol_prod.answer
    assert us_prod.status == "VERIFIED"
    assert "8.33%" in us_prod.answer and "333" in us_prod.answer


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

        flows = {
            ("SYN_2024_10K", 3): (
                "Consolidated statements of cash flows ($M) | 2024\n"
                "Inventories | 97\nAccounts receivable | 88\nAccounts payable | (33)"
            )
        }
        for inputs in (flows, flows | pages_ccc_full, pages_ccc_full | flows):
            result = run_single_pass_offline_recovery(
                question="What is the current CCC?", scope=scope, retriever=_ScopedStubRetriever(inputs),
            )
            assert all(value not in result.answer for value in ("$97M", "$88M", "$-33M"))
            if len(inputs) == 1:
                assert result.status != "VERIFIED"
            else:
                assert result.status == "VERIFIED" and "$500M" in result.answer

        comparative = {
            ("SYN_2024_10K", 7): (
                "Consolidated balance sheets ($M)\nAt June 30  2023  2024\n"
                "Inventories  400  500\nAccounts receivable, net  700  800\nAccounts payable  $ 120  $ 130"
            )
        }
        reported = run_single_pass_offline_recovery(
            question="Current CCC FY2024?", scope=scope, retriever=_ScopedStubRetriever(flows | comparative),
        )
        assert reported.status == "PARTIAL"
        assert all(v in reported.answer for v in ("$500M", "$800M", "$130M", "revenue", "cogs"))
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
    assert ic_net_only.status == "PARTIAL" and "missing_gross_interest_expense" in ic_net_only.answer
    assert not ic_net_only.calculations
    assert ic_user_net.status == "VERIFIED" and "21.32x" in ic_user_net.answer and "requested net" in ic_user_net.answer

    # 3-way CCC controls
    assert ccc_exact.status == "VERIFIED" and len(ccc_exact.calculations) == 4
    ccc = ccc_exact.calculations[-1]
    assert len(ccc.input_evidence_ids) == 5
    assert set(ccc.depends_on_calculation_ids) == {c.calculation_id for c in ccc_exact.calculations[:-1]}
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


def _recovery_graph(retriever):
    return SpecialistResearchGraph(
        router=ComplexityRouter(CorpusMap.from_chunks(retriever.chunks)),
        retriever=retriever, enable_offline_recovery=True,
    )


@pytest.mark.parametrize("headcount_row", ["", "Employee headcount | 100 | 125 | 150"])
@pytest.mark.parametrize("reverse", [False, True])
def test_headcount_is_bound_through_product_graph(headcount_row, reverse):
    rows = ["Revenue | 20 | 23 | 30", headcount_row]
    if reverse:
        rows.reverse()
    doc = "renamed-filing"
    ret = _ScopedStubRetriever({(doc, 7): "Consolidated financial results ($M)\nMetric | 2022 | 2023 | 2024\n"
                               + "\n".join(rows)})
    result = _recovery_graph(ret).run(
        "What was Synthetic Energy Co's employee headcount YoY growth from FY2022 to FY2024?",
    )
    if headcount_row:
        assert result.status == "VERIFIED"
        assert "25.00%" in result.answer and "20.00%" in result.answer
        assert {c.result for c in result.calculations} == {Decimal(25), Decimal(20)}
        assert all(term.unit == "people" for c in result.calculations for term in c.input_terms if term.evidence_id)
    else:
        assert result.status in {"ABSTAIN", "UNSUPPORTED"}
        assert "25.00%" not in result.answer


@pytest.mark.parametrize(("source", "expected"), [
    ("Insurance costs increased due to higher premiums.", None),
    ("Insurance costs increased due to higher premiums. Operating income declined due to lower sales volumes.",
     "Operating income declined due to lower sales volumes."),
    ("Operating income declined due to lower sales volumes. Insurance costs increased due to higher premiums.",
     "Operating income declined due to lower sales volumes."),
    ("Operating income declined in FY2023 due to lower sales volumes.", None),
    ("The United States segment operating income declined due to lower sales volumes.", None),
])
def test_causal_span_is_checked_against_requested_metric(source, expected):
    doc = "annual-report"
    body = "Consolidated results FY2024\n" + source
    ret = _ScopedStubRetriever({(doc, 2): body})
    result = _recovery_graph(ret).run("Why did Synthetic Energy Co consolidated operating income decline in FY2024?")
    if expected is None:
        assert result.status in {"ABSTAIN", "PARTIAL", "UNSUPPORTED"}
        assert not result.citation_evidence_ids
    else:
        assert result.status == "VERIFIED" and expected in result.answer
        record = next(e for e in result.ledger_snapshot.evidence_records if e.evidence_id in result.citation_evidence_ids)
        start, end = record.page_text_span
        assert body[start:end] == expected


def test_vietnamese_causal_binding_with_english_equivalent():
    doc = "audited-annual-results"
    scope = FilingScope("SYN", (doc,))
    pairs = (
        ("Why did consolidated operating income decline in FY2025?",
         "Consolidated results FY2025\nOperating income declined due to lower sales volumes."),
        ("Vì sao lợi nhuận hoạt động hợp nhất giảm trong FY2025?",
         "Kết quả hợp nhất FY2025\nLợi nhuận hoạt động giảm do sản lượng bán thấp hơn."),
    )
    for question, body in pairs:
        result = run_single_pass_offline_recovery(question=question, scope=scope, retriever=_ScopedStubRetriever({(doc, 0): body}))
        assert result.status == "VERIFIED"
        assert body.splitlines()[1] in result.answer


@pytest.mark.parametrize(("first", "last", "year", "days"), [
    ("2019-07-01", "2020-06-30", 2020, 366),
    ("2027-09-26", "2028-09-30", 2028, 371),
    ("2025-01-01", "2025-12-31", 2025, 365),
])
def test_daily_volume_uses_verified_fiscal_interval(first, last, year, days):
    doc = "renamed-report"
    retriever = _ScopedStubRetriever({
        (doc, 1): f"Consolidated Cash Flows ($M)\nMetric | {year}\nCapital expenditures | 2,024",
        (doc, 2): f"Production volumes (MBoe/d)\nMetric | {year}\nTotal consolidated production | 500",
    })
    for chunk in retriever.chunks:
        chunk.update(period_start=first, period_end=last, fiscal_year=year)
    result = run_single_pass_offline_recovery(
        question=f"CapEx-to-total-production ($/boe) for FY{year}?",
        scope=FilingScope("SYN", (doc,)), retriever=retriever,
    )
    assert result.status == "VERIFIED"
    assert result.calculations[0].formula_constants == (str(days), "1000")
    assert "2024" in result.calculations[0].normalized_inputs


def test_unbound_columns_and_proxy_prohibition():
    doc = "renamed-report"
    scope = FilingScope("SYN", (doc,))
    question = "What was total revenue in FY2024?"
    unbound = _ScopedStubRetriever({(doc, 0): "Consolidated ($M)\nTotal revenues | 2,024 | 900"})
    for header, row in [("2024 | 2023", "2,024 | 900"), ("2023 | 2024", "900 | 2,024")]:
        bound = _ScopedStubRetriever({(doc, 0): f"Consolidated ($M)\nMetric | {header}\nTotal revenues | {row}"})
        result = run_single_pass_offline_recovery(question=question, scope=scope, retriever=bound)
        assert result.status == "VERIFIED" and "$2024 million" in result.answer
    assert not run_single_pass_offline_recovery(question=question, scope=scope, retriever=unbound).recovered
    assert plan_output_requirements("CCC using the OpEx proxy?").proxy_allowed
    assert not plan_output_requirements("Calculate CCC without using any proxy.").proxy_allowed


def test_authorized_bytes_and_generation_required_before_source_reads():
    doc = "reused-document-id"
    body = "Consolidated Results ($M)\nMetric | 2024\nTotal revenues | 100"
    retriever = _ScopedStubRetriever({(doc, 0): body})
    scope = FilingScope("SYN", (doc,), workspace_id="one", corpus_generation="revision-1")
    sha = retriever.get_document_sha256(doc)
    manifest = dict(document_id=doc, workspace_id="one", corpus_generation="revision-1",
                    document_version=1, pdf_sha256=sha)
    retriever.get_scope_document_manifest = lambda _: manifest
    retriever.chunks[0].update(document_version=1, pdf_sha256=sha)
    guarded = ScopedFilingRetriever(retriever, scope)
    assert guarded.get_source_page(doc, 0) == body
    assert guarded.contains(retriever.chunks[0])
    for field, wrong in [("workspace_id", "two"), ("corpus_generation", "revision-2"), ("pdf_sha256", "different")]:
        original = manifest[field]
        manifest[field] = wrong
        assert guarded.get_source_page(doc, 0) is None
        denied = _recovery_graph(retriever).run(
            "What was Synthetic Energy Co total revenue in FY2024?", filing_scope=scope,
        )
        assert denied.recovery_passes == 0 and not denied.citation_evidence_ids
        manifest[field] = original
    retriever.chunks[0].pop("pdf_sha256")
    assert not guarded.contains(retriever.chunks[0]) and "missing_scope_metadata" in guarded.rejection_reasons


def test_pin_cutoff_and_policy_restrict_actual_recovery_calls():
    doc, amendment = "original", "amended"
    pages = {
        (doc, 0): "Consolidated ($M)\nMetric | 2024\nEBITDAX | 500",
        (amendment, 0): "Consolidated ($M)\nMetric | 2024\nEBITDAX | 700\nGross interest expense | 50",
    }
    ret = _ScopedStubRetriever(pages)
    next(c for c in ret.chunks if c["document_id"] == amendment)["filing_date"] = "2025-05-01"
    graph = _recovery_graph(ret)
    question = "What is Synthetic Energy Co interest coverage using EBITDAX in FY2024?"
    assert graph.run(question).status == "VERIFIED"
    for restrictions in ({"pinned_document": doc}, {"published_by": date(2025, 3, 1)}):
        result = graph.run(question, **restrictions)
        assert result.status != "VERIFIED"
        assert result.recovery_passes <= 1
        assert not any(e.document_id == amendment for e in result.ledger_snapshot.evidence_records)
    for restricted_question in ("Predict future Synthetic Energy Co interest coverage in FY2028?",
                                "What is PFGC interest coverage?",
                                "Compute Synthetic Energy Co annual revenue using only Q2 figures."):
        result = graph.run(restricted_question)
        assert not result.citation_evidence_ids and result.recovery_passes == 0


def test_recovery_api_reopens_two_sources_from_request_ledger(tmp_path):
    doc = "report"
    pages = {
        (doc, 1): "Non-GAAP Reconciliation ($M)\nMetric | 2024\nEBITDAX | 7,739",
        (doc, 2): "Consolidated Notes ($M)\nMetric | 2024\nInterest expense | 401",
    }
    pdf = tmp_path / "report.pdf"
    body = b"%PDF-1.4\nsynthetic ledger test"
    pdf.write_bytes(body)
    sha = "sha256:" + hashlib.sha256(body).hexdigest()
    ret = _ScopedStubRetriever(pages)
    ret.get_document_sha256 = lambda _: sha
    graph = _recovery_graph(ret)
    q = "What is Synthetic Energy Co's FY2024 interest coverage ratio (calculation with EBITDAX)?"
    result = graph.run(q)
    calc, = result.calculations
    assert calc.result == Decimal("19.30")
    assert set(calc.input_evidence_ids) == set(result.citation_evidence_ids)
    assert result.verification.supported_claim_count == len(result.verification.claims)
    assert {c.claim_id for c in result.verification.claims} <= {c.claim_id for c in result.ledger_snapshot.claims}
    bundle = SimpleNamespace(graph=graph, documents={doc: pdf}, document_hashes={doc: sha})
    with LocalResearchServer(0, graph, filing_runtime=bundle) as server:
        thread = Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            with closing(HTTPConnection("127.0.0.1", server.server_port, timeout=8)) as connection:
                connection.request("POST", "/api/research", json.dumps({"question": q}),
                                   {"Content-Type": "application/json"})
                response = connection.getresponse()
                assert response.status == 200
                public = [json.loads(line) for line in response][-1]["result"]
                assert public["status"] == "VERIFIED"
                public_sources = [s for s in public["sources"] if s["citation"] is not None]
                assert {s["page"] for s in public_sources} == {2, 3}
                assert all(s["pdf_sha256"] == sha for s in public_sources)
                for source in public_sources:
                    start, end = source["page_text_span"]
                    assert pages[(doc, source["page"] - 1)][start:end] == source["value"]
                connection.request("GET", "/api/filings/report.pdf")
                reopened = connection.getresponse()
                assert reopened.status == 200 and reopened.read() == body
        finally:
            server.shutdown()
            thread.join(timeout=5)


def test_average_ccc_respects_requested_denominators_and_period():
    body = ("Consolidated balance sheet & income statement ($M) | 2025 | 2024\n"
            "Inventories | 120 | 80\nAccounts receivable | 110 | 90\nAccounts payable | 40 | 60\n"
            "Credit sales | 1000 | 900\nCost of sales | 500 | 450\nPurchases | 250 | 245\nRevenue | 1220 | 1200")

    def answer(text, question="CCC FY2025 using average balances, credit sales and purchases?"):
        return run_single_pass_offline_recovery(
            question=question, scope=FilingScope(entity="Corp", documents=("filing",)),
            retriever=_ScopedStubRetriever({("filing", 1): text}),
        )

    complete = answer(body)
    assert complete.status == "VERIFIED", complete.answer
    assert complete.calculations[-1].result == Decimal("36.50")
    assert len(complete.calculations[-1].input_terms) == 11
    for label in ("Credit sales", "Purchases", "Cost of sales", "2024"):
        incomplete = answer(body.replace(label, "unavailable"))
        assert incomplete.status != "VERIFIED" and not incomplete.calculations
    assert not answer(body, "CCC using 360 days FY2025?").calculations


def test_interest_coverage_respects_requested_numerator():
    body = ("Consolidated income statement ($M) | 2025\nOperating income | 30\n"
            "EBIT | 40\nEBITDA | 50\nInterest expense, net | 4\nGross interest expense | 5")
    for metric, expected in (("EBIT", 8), ("EBITDA", 10)):
        res = run_single_pass_offline_recovery(
            question=f"Interest coverage using {metric} FY2025?", scope=FilingScope(entity="Test", documents=("d",)),
            retriever=_ScopedStubRetriever({("d", 0): body}),
        )
        assert res.status == "VERIFIED" and res.calculations[-1].result == expected


def test_operand_selection_deduplicates_and_tracks_unresolved_period_and_basis():
    from src.retrieval.operand_coverage import requirements, select_evidence

    required = requirements("Interest coverage using EBIT FY2025 and FY2024?")
    assert len(required) == 4

    def page(n, body):
        return dict(document_id="d", page_0based=n, excerpt=body)

    earnings = page(2, "Consolidated income statement ($M) | 2025 | 2024\nEBIT | 40 | 35")
    gross = page(3, "Consolidated financing ($M) | 2025\nGross interest expense | 5")
    net = page(1, "Consolidated financing ($M) | 2025\nInterest expense, net | 4")
    ranked, missing = select_evidence(required, [net, earnings, earnings, gross], 2)
    assert ranked == [earnings, gross]
    assert [r.key for r in missing] == ["gross_interest@2024"]
    assert missing[0].query.startswith("consolidated 2024 gross interest expense")
    for text in ("Segment income ($M) | 2024\nInterest expense | 5",
                 "Consolidated finance ($M) | 2025\nInterest expense | 5",
                 "Consolidated finance (VND) | 2024\nInterest expense | 5"):
        assert select_evidence(missing, [page(4, text)], 2)[1] == missing
    assert not requirements("EBIT interest coverage Q1 FY2025?")
    assert not requirements("US segment interest coverage FY2025?")


def test_new_followup_cannot_evict_supported_inputs_or_promote_unbound_repeats():
    from src.retrieval.operand_coverage import merge_followup, requirements

    required = requirements("Interest coverage using EBIT FY2025?")
    def page(n, row):
        return dict(document_id="a", page_0based=n, excerpt="Consolidated results ($M) | 2025\n" + row)

    base = [page(1, "EBIT | 40"), page(2, "Revenue | 200")]
    untouched, missing = merge_followup(required, base, [page(3, "Interest expense, net | 4")], 2)
    assert untouched == base and len(missing) == 1
    gross = page(4, "Gross interest expense | 5")
    improved, missing = merge_followup(required, base, [gross, gross], 2)
    assert improved == [base[0], gross] and not missing


def test_compact_pdf_money_rows_require_matching_headers_and_all_columns():
    import re

    from src.runtime.offline_recovery import RecoveryPage, _find_table_value_on_pages

    def read(row, headings="December 31, 2024 December 31, 2023"):
        body = f"Consolidated balance sheets (in millions)\n{headings}\n{row}"
        page = RecoveryPage("doc", 5, body, "sha", {})
        return _find_table_value_on_pages(
            [page], row_pattern=re.compile("Total current assets"), target_year="2023", label="current_assets",
        )

    value = read("Total current assets $ 2,024 $ (300)")
    assert value.value == -300 and value.column == 1
    assert value.full_page_text[slice(*value.page_span)] == value.verbatim_quote
    assert read("Total current assets 300 400", "June 30, 2023 June 30, 2024").value == 300
    assert read("Total current assets 300 400", "June 30, 2023 December 31, 2024") is None
    for row in ("Total current assets 300", "Total current assets 400 300 50",
                "Total current assets 400 300%", "Total current assets 400 300 USD thousands",
                "Total current assets segment 100 200"):
        assert read(row) is None


def test_bilingual_requirements_and_passage_cues_are_separate():
    from src.retrieval.operand_coverage import passage_queries, requirements

    assert requirements("Bien loi nhuan gop FY2021") == requirements("Gross margin FY2021")
    assert requirements("Tong tai san FY2021") == requirements("Total assets FY2021")
    assert not requirements("Legal proceedings and litigation risks?")
    assert passage_queries("Vi sao loi nhuan giam?")[0].endswith("results of operations drivers")
    assert not passage_queries("Total assets? Filing context: litigation")
    assert len(passage_queries("Why did hedging risk affect dividends?")) == 2


def test_route_audit_distinguishes_offline_gaps_from_capability(tmp_path):
    from scripts.qualify_product import _audit_routes

    row = dict(suite="finrank_130", route="UNSUPPORTED", id="a", question="Asset risk?",
               status="UNSUPPORTED", inference_unavailable=True,
               execution_trace={"executed_reader": "unsupported_route",
                                "first_unmet_requirement": "metric_not_recognized"})
    recovered = dict(row, id="b", status="PARTIAL")
    denied = dict(row, id="c", inference_unavailable=False,
                  execution_trace={"executed_reader": "source_policy",
                                   "first_unmet_requirement": "predictive_or_advisory_request_unsupported"})
    outcome = _audit_routes([row, recovered, denied], tmp_path)
    assert outcome["outcomes"] == {"inference_unavailable": 1, "released": 1, "capability_restriction": 1}
    assert outcome == _audit_routes([row, recovered, denied], tmp_path)
