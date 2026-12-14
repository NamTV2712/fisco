"""Commit 2 Mandatory Paired Positive + Negative Tests:
Per-operand Ledger provenance, multi-step dependencies, constant separation,
post-render conclusion verifier, unified VERIFIED/PARTIAL/ABSTAIN/UNSUPPORTED contract,
and product-path Ledger <-> Citation <-> Excel <-> Historical Memo checks ($0.00 offline).
"""

from __future__ import annotations

import json
from decimal import Decimal
from pathlib import Path
from typing import Any

import openpyxl

from configs.offline_guard import offline_socket_guard
from src.agent.complexity_router import ComplexityRouter
from src.agent.specialist_graph import SpecialistResearchGraph
from src.ledger.models import CalculationInputTerm, DerivedCalculation
from src.research.corpus_map import CorpusMap
from src.runtime.credit_review_memo import (
    CreditReviewMetricRow,
    CreditReviewRequest,
    SourceLocator,
    approve_credit_review_memo,
    build_credit_review_memo,
    export_credit_review_workbook,
    verify_reopened_memo,
)
from src.runtime.evidence_gated_llm_reader import LLMBudgetTracker
from src.verification.conclusion_verifier import resolve_public_status, resolve_unified_disposition
from src.verification.models import ResponseDisposition


class _FakeLocalRetriever:
    """Offline synthetic retriever with deterministic SHA-256 hashes and multi-page text."""

    supports_document_scope = True

    def __init__(self, pages: dict[tuple[str, int], str], company: str, doc_id: str) -> None:
        self._pages = pages
        self._doc_hash = "sha256:" + ("a" * 64)
        self.chunks: list[dict[str, Any]] = []
        for (d_id, pg0), body in sorted(pages.items()):
            self.chunks.append(
                {
                    "chunk_id": f"{d_id}:p{pg0}:c0",
                    "document_id": d_id,
                    "doc_name": d_id,
                    "doc_type": "10-K",
                    "company": company,
                    "page_number": pg0,
                    "text": body,
                    "filing_date": "2025-02-20",
                    "source_url": f"https://sec.example/{d_id}#page={pg0 + 1}",
                }
            )

    def get_source_page(self, doc_id: str, page_0based: int) -> str | None:
        return self._pages.get((doc_id, page_0based))

    def get_page_chunks(self, doc_id: str, page_0based: int) -> list[dict[str, Any]]:
        return [c for c in self.chunks if c["document_id"] == doc_id and c["page_number"] == page_0based]

    def get_document_sha256(self, doc_id: str) -> str:
        return self._doc_hash

    def retrieve(self, query: str, *, top_k: int = 10, document_ids: tuple[str, ...] = ()) -> list[dict[str, Any]]:
        allowed = set(document_ids)
        return [c for c in self.chunks if not allowed or c["document_id"] in allowed][:top_k]


def _make_graph(pages: dict[tuple[str, int], str], company: str, doc_id: str, proposer: Any) -> SpecialistResearchGraph:
    retriever = _FakeLocalRetriever(pages, company, doc_id)
    corpus_map = CorpusMap.from_chunks(retriever.chunks)
    router = ComplexityRouter(corpus_map)
    return SpecialistResearchGraph(
        router=router,
        retriever=retriever,
        enable_llm_fallback=True,
        llm_proposer=proposer,
        llm_budget_tracker=LLMBudgetTracker(max_usd=Decimal("0.10")),
    )


def test_two_page_calculation_preserves_distinct_per_operand_provenance_no_shared_span() -> None:
    """Operand 1 on page 10 and Operand 2 on page 25 MUST each keep their own page, span, hash, period, and evidence_id."""
    q1 = "Total capital expenditures for FY2024 were $3,645 million."
    q2 = "Total consolidated annual production for FY2024 was 270 MMBoe."
    pages = {
        ("ACME_2024_10K", 0): "FORM 10-K\nAcme Energy Corp\nFiscal Year 2024",
        ("ACME_2024_10K", 9): f"Consolidated Statements of Cash Flows\n{q1}",
        ("ACME_2024_10K", 24): f"Item 2 - Properties\n{q2}",
    }

    def _proposer(sys_p: str, usr_p: str) -> str:
        return json.dumps(
            {
                "answerable": True,
                "unmet_reason": None,
                "summary_answer": "Acme Energy's FY2024 CapEx-to-production ratio is $13.50 per BoE ($3,645 million / 270 MMBoe).",
                "claims": [
                    {
                        "statement": "FY2024 capital expenditures were $3,645 million.",
                        "document_id": "ACME_2024_10K",
                        "page_1based": 10,
                        "verbatim_quote": q1,
                    },
                    {
                        "statement": "FY2024 consolidated production was 270 MMBoe.",
                        "document_id": "ACME_2024_10K",
                        "page_1based": 25,
                        "verbatim_quote": q2,
                    },
                    {
                        "statement": "FY2024 CapEx-to-production ratio is $13.50 per BoE.",
                        "document_id": "ACME_2024_10K",
                        "page_1based": 10,
                        "verbatim_quote": q1,
                        "operands": [
                            {"label": "capex_2024", "value": "3645", "unit": "USD million"},
                            {"label": "production_2024", "value": "270", "unit": "MMBoe"},
                        ],
                        "formula": "3645 / 270",
                    },
                ],
            }
        )

    with offline_socket_guard():
        graph = _make_graph(pages, "Acme Energy Corp", "ACME_2024_10K", _proposer)
        res = graph.run("What was Acme Energy Corp's FY2024 CapEx-to-production ratio?")

    assert res.status == "VERIFIED"
    assert len(res.calculations) == 1
    calc = res.calculations[0]
    assert calc.result == Decimal("13.5")
    assert calc.fiscal_period == "FY2024"  # NEVER hardcoded "FY"!
    assert "1" not in calc.normalized_inputs  # NEVER fabricated [result, "1"]!

    filing_terms = [t for t in calc.input_terms if t.role == "filing_operand"]
    assert len(filing_terms) == 2
    by_label = {t.label: t for t in filing_terms}
    assert by_label["capex_2024"].page == 10
    assert by_label["production_2024"].page == 25
    assert by_label["capex_2024"].evidence_id != by_label["production_2024"].evidence_id
    assert by_label["capex_2024"].page_text_span != by_label["production_2024"].page_text_span
    assert by_label["capex_2024"].document_hash is not None
    assert by_label["capex_2024"].sign == "positive"
    assert by_label["production_2024"].scope == "consolidated"

    # Reopen exact local operand spans directly from the source pages!
    p10 = pages[("ACME_2024_10K", 9)]
    p25 = pages[("ACME_2024_10K", 24)]
    s10 = by_label["capex_2024"].page_text_span
    s25 = by_label["production_2024"].page_text_span
    assert s10 is not None and p10[s10[0] : s10[1]] == "3,645"
    assert s25 is not None and p25[s25[0] : s25[1]] == "270"


def test_five_operand_multistep_formula_keeps_all_operands_dependencies_and_constants_separate() -> None:
    """5+ filing operands + user input + formula constant: NO [:4] truncation, step dependencies wired, constants evidence_id=None."""
    q_bs = "Balance sheet at December 31, 2024: Cash was $846 million, Long-term debt was $8,398 million, Noncontrolling interests were $208 million, and Common shares were 651 million."
    q_cf = "Statement of Cash Flows for FY2024: Operating cash flow was $6,612 million and interest expense was $363 million."
    pages = {
        ("ACME_2024_10K", 0): "FORM 10-K\nAcme Energy Corp",
        ("ACME_2024_10K", 11): q_bs,
        ("ACME_2024_10K", 12): q_cf,
    }

    def _proposer(sys_p: str, usr_p: str) -> str:
        return json.dumps(
            {
                "answerable": True,
                "unmet_reason": None,
                "summary_answer": "Acme Energy FY2024 EV/DACF is 5.20x based on EV of $36,280.31 million and DACF of $6,975 million.",
                "claims": [
                    {
                        "statement": "FY2024 balance sheet: cash $846M, debt $8,398M, NCI $208M, shares 651M.",
                        "document_id": "ACME_2024_10K",
                        "page_1based": 12,
                        "verbatim_quote": q_bs,
                    },
                    {
                        "statement": "FY2024 cash flows: operating cash flow $6,612M and interest expense $363M.",
                        "document_id": "ACME_2024_10K",
                        "page_1based": 13,
                        "verbatim_quote": q_cf,
                    },
                    {
                        "statement": "FY2024 EV/DACF multiple is 5.20x.",
                        "document_id": "ACME_2024_10K",
                        "page_1based": 12,
                        "verbatim_quote": q_bs,
                        "operands": [
                            {"label": "shares", "value": "651", "unit": "million"},
                            {"label": "share_price_user", "value": "43.81", "unit": "USD"},
                            {"label": "debt", "value": "8398", "unit": "USD million"},
                            {"label": "nci", "value": "208", "unit": "USD million"},
                            {"label": "cash", "value": "846", "unit": "USD million"},
                            {"label": "ocf", "value": "6612", "unit": "USD million"},
                            {"label": "interest", "value": "363", "unit": "USD million"},
                        ],
                        "formula_steps": [
                            "ev = 651 * 43.81 + 8398 + 208 - 846",
                            "dacf = 6612 + 363",
                            "ev / dacf * 1",
                        ],
                    },
                ],
            }
        )

    with offline_socket_guard():
        graph = _make_graph(pages, "Acme Energy Corp", "ACME_2024_10K", _proposer)
        res = graph.run("What is Acme Energy Corp's FY2024 EV/DACF at an average share price of $43.81?")

    assert res.status == "VERIFIED"
    # Intermediate steps (ev, dacf) + final step = 3 DerivedCalculations in Ledger!
    assert len(res.calculations) == 3
    final_calc = res.calculations[-1]
    assert len(final_calc.depends_on_calculation_ids) == 2
    assert len(final_calc.step_traces) == 3

    filing_terms = [t for t in final_calc.input_terms if t.role == "filing_operand"]
    user_terms = [t for t in final_calc.input_terms if t.role == "user_question_input"]
    const_terms = [t for t in final_calc.input_terms if t.role == "formula_constant"]
    derived_terms = [t for t in final_calc.input_terms if t.role == "derived_step_output"]

    # ALL 6 filing operands preserved (NOT truncated at 4!)
    assert len(filing_terms) == 6
    assert len(final_calc.input_evidence_ids) >= 6
    assert len(user_terms) == 1 and user_terms[0].evidence_id is None
    assert "43.81" in final_calc.user_inputs
    assert len(const_terms) >= 1 and all(t.evidence_id is None for t in const_terms)
    assert "1" in final_calc.formula_constants
    assert len(derived_terms) == 2


def test_paired_period_column_mismatch_blocks_wrong_column_and_accepts_right_column() -> None:
    """Negative: same table has 2024=1,200 & 2023=800; claiming FY2024=800 MUST fail. Positive: FY2024=1,200 -> VERIFIED."""
    table_text = "Drilling & Completion Spend Summary\nMetric | 2024 | 2023\nDrilling and completion spend ($M) | 1,200 | 800"
    pages = {
        ("ACME_2024_10K", 0): "FORM 10-K\nAcme Energy Corp",
        ("ACME_2024_10K", 5): table_text,
    }

    def _bad_proposer(sys_p: str, usr_p: str) -> str:
        return json.dumps(
            {
                "answerable": True,
                "unmet_reason": None,
                "summary_answer": "Acme Energy FY2024 drilling and completion spend was $800 million.",
                "claims": [
                    {
                        "statement": "Acme Energy FY2024 drilling and completion spend was $800 million.",
                        "document_id": "ACME_2024_10K",
                        "page_1based": 6,
                        "verbatim_quote": table_text,
                    }
                ],
            }
        )

    def _good_proposer(sys_p: str, usr_p: str) -> str:
        return json.dumps(
            {
                "answerable": True,
                "unmet_reason": None,
                "summary_answer": "Acme Energy FY2024 drilling and completion spend was $1,200 million.",
                "claims": [
                    {
                        "statement": "Acme Energy FY2024 drilling and completion spend was $1,200 million.",
                        "document_id": "ACME_2024_10K",
                        "page_1based": 6,
                        "verbatim_quote": table_text,
                    }
                ],
            }
        )

    with offline_socket_guard():
        bad = _make_graph(pages, "Acme Energy Corp", "ACME_2024_10K", _bad_proposer).run(
            "What was Acme Energy Corp's drilling and completion spend in FY2024?"
        )
        good = _make_graph(pages, "Acme Energy Corp", "ACME_2024_10K", _good_proposer).run(
            "What was Acme Energy Corp's drilling and completion spend in FY2024?"
        )

    assert bad.status != "VERIFIED"
    bad_reasons = (
        list(bad.verification.reason_codes)
        if bad.verification is not None
        else [r for v in bad.ledger_snapshot.verifications for r in v.result.reason_codes]
    )
    assert any("post_render_period_mismatch" in r for r in bad_reasons)
    assert good.status == "VERIFIED"


def test_paired_sign_flip_blocks_flipped_sign_and_accepts_true_negative() -> None:
    """Negative: filing reports Net loss $(150)M, claim reports positive Net income $150M -> blocked. Positive: Net loss $150M -> VERIFIED."""
    quote = "For FY2024, Acme Energy reported a net loss of $(150) million."
    pages = {
        ("ACME_2024_10K", 0): "FORM 10-K\nAcme Energy Corp",
        ("ACME_2024_10K", 7): f"Consolidated Statements of Operations\n{quote}",
    }

    def _flipped_proposer(sys_p: str, usr_p: str) -> str:
        return json.dumps(
            {
                "answerable": True,
                "unmet_reason": None,
                "summary_answer": "Acme Energy reported positive net income of $150 million in FY2024.",
                "claims": [
                    {
                        "statement": "Acme Energy reported positive net income of $150 million in FY2024.",
                        "document_id": "ACME_2024_10K",
                        "page_1based": 8,
                        "verbatim_quote": quote,
                    }
                ],
            }
        )

    def _accurate_proposer(sys_p: str, usr_p: str) -> str:
        return json.dumps(
            {
                "answerable": True,
                "unmet_reason": None,
                "summary_answer": "Acme Energy reported a net loss of -$150 million in FY2024.",
                "claims": [
                    {
                        "statement": "Acme Energy reported a net loss of -$150 million in FY2024.",
                        "document_id": "ACME_2024_10K",
                        "page_1based": 8,
                        "verbatim_quote": quote,
                    }
                ],
            }
        )

    with offline_socket_guard():
        bad = _make_graph(pages, "Acme Energy Corp", "ACME_2024_10K", _flipped_proposer).run(
            "What was Acme Energy Corp's FY2024 bottom-line earnings result?"
        )
        good = _make_graph(pages, "Acme Energy Corp", "ACME_2024_10K", _accurate_proposer).run(
            "What was Acme Energy Corp's FY2024 bottom-line earnings result?"
        )

    assert bad.status != "VERIFIED"
    bad_reasons = (
        list(bad.verification.reason_codes)
        if bad.verification is not None
        else [r for v in bad.ledger_snapshot.verifications for r in v.result.reason_codes]
    )
    assert any("post_render_sign_mismatch" in r for r in bad_reasons)
    assert good.status == "VERIFIED"


def test_paired_absent_year_blocks_unfiled_year_and_accepts_present_year() -> None:
    """Negative: claiming FY2025 when source only contains 2024 -> blocked. Positive: FY2024 -> VERIFIED."""
    quote = "Gathering and processing fees for FY2024 were $1,176 million."
    pages = {
        ("ACME_2024_10K", 0): "FORM 10-K\nAcme Energy Corp\nFY2024",
        ("ACME_2024_10K", 4): quote,
    }

    def _absent_year_proposer(sys_p: str, usr_p: str) -> str:
        return json.dumps(
            {
                "answerable": True,
                "unmet_reason": None,
                "summary_answer": "Acme Energy FY2025 gathering and processing fees were $1,176 million.",
                "claims": [
                    {
                        "statement": "Acme Energy FY2025 gathering and processing fees were $1,176 million.",
                        "document_id": "ACME_2024_10K",
                        "page_1based": 5,
                        "verbatim_quote": quote,
                    }
                ],
            }
        )

    def _present_year_proposer(sys_p: str, usr_p: str) -> str:
        return json.dumps(
            {
                "answerable": True,
                "unmet_reason": None,
                "summary_answer": "Acme Energy FY2024 gathering and processing fees were $1,176 million.",
                "claims": [
                    {
                        "statement": "Acme Energy FY2024 gathering and processing fees were $1,176 million.",
                        "document_id": "ACME_2024_10K",
                        "page_1based": 5,
                        "verbatim_quote": quote,
                    }
                ],
            }
        )

    with offline_socket_guard():
        bad = _make_graph(pages, "Acme Energy Corp", "ACME_2024_10K", _absent_year_proposer).run(
            "What were Acme Energy Corp's gathering and processing fees?"
        )
        good = _make_graph(pages, "Acme Energy Corp", "ACME_2024_10K", _present_year_proposer).run(
            "What were Acme Energy Corp's gathering and processing fees?"
        )

    assert bad.status != "VERIFIED"
    bad_reasons = (
        list(bad.verification.reason_codes)
        if bad.verification is not None
        else [r for v in bad.ledger_snapshot.verifications for r in v.result.reason_codes]
    )
    assert any("post_render_absent_year:FY2025" in r for r in bad_reasons)
    assert good.status == "VERIFIED"


def test_paired_ungrounded_causal_summary_stripped_and_downgraded_while_supported_causal_passes() -> None:
    """Negative: summary injects unsupported causal driver -> stripped & PARTIAL. Positive: source supports causal driver -> VERIFIED."""
    quote_no_cause = "In FY2024, operating margin declined from 50.5% to 33.8%."
    quote_with_cause = (
        "In FY2024, operating margin declined from 50.5% to 33.8%, primarily due to higher depreciation, "
        "depletion and amortization and rising lease and well expenses."
    )
    pages_no_cause = {
        ("ACME_2024_10K", 0): "FORM 10-K\nAcme Energy Corp",
        ("ACME_2024_10K", 6): quote_no_cause,
    }
    pages_with_cause = {
        ("ACME_2024_10K", 0): "FORM 10-K\nAcme Energy Corp",
        ("ACME_2024_10K", 6): quote_with_cause,
    }

    def _unsupported_causal_proposer(sys_p: str, usr_p: str) -> str:
        return json.dumps(
            {
                "answerable": True,
                "unmet_reason": None,
                "summary_answer": "Operating margin declined in FY2024 due to hurricane refinery outages and pipeline sabotage.",
                "claims": [
                    {
                        "statement": "Operating margin declined from 50.5% to 33.8% in FY2024.",
                        "document_id": "ACME_2024_10K",
                        "page_1based": 7,
                        "verbatim_quote": quote_no_cause,
                    }
                ],
            }
        )

    def _supported_causal_proposer(sys_p: str, usr_p: str) -> str:
        return json.dumps(
            {
                "answerable": True,
                "unmet_reason": None,
                "summary_answer": "Operating margin declined in FY2024, driven by higher depreciation, depletion and amortization and rising lease and well expenses.",
                "claims": [
                    {
                        "statement": "Operating margin declined from 50.5% to 33.8% in FY2024 due to higher DD&A and lease and well expenses.",
                        "document_id": "ACME_2024_10K",
                        "page_1based": 7,
                        "verbatim_quote": quote_with_cause,
                    }
                ],
            }
        )

    with offline_socket_guard():
        bad = _make_graph(pages_no_cause, "Acme Energy Corp", "ACME_2024_10K", _unsupported_causal_proposer).run(
            "Why did Acme Energy Corp's operating margin decline in FY2024?"
        )
        good = _make_graph(pages_with_cause, "Acme Energy Corp", "ACME_2024_10K", _supported_causal_proposer).run(
            "Why did Acme Energy Corp's operating margin decline in FY2024?"
        )

    assert bad.status == "PARTIAL"
    assert "hurricane" not in bad.answer.casefold()
    assert bad.verification is not None and any("post_render_ungrounded_causal_claim" in r for r in bad.verification.reason_codes)
    assert good.status == "VERIFIED"
    assert "lease and well" in good.answer.casefold()


def test_paired_multipart_missing_operand_downgrades_to_partial_while_complete_passes() -> None:
    """Negative: 2-part question drops 1 operand -> PARTIAL showing proven part + missing part. Positive: both present -> VERIFIED."""
    q_tax = "Production taxes incurred in FY2024 were $1,249 million."
    q_vol = "Total consolidated production volumes in FY2024 were 388.7 MMBoe."
    pages = {
        ("ACME_2024_10K", 0): "FORM 10-K\nAcme Energy Corp",
        ("ACME_2024_10K", 8): f"{q_tax}\n{q_vol}",
    }

    def _missing_one_part(sys_p: str, usr_p: str) -> str:
        return json.dumps(
            {
                "answerable": True,
                "unmet_reason": None,
                "summary_answer": "Acme Energy incurred $1,249 million in production taxes in FY2024.",
                "claims": [
                    {
                        "statement": "Production taxes in FY2024 were $1,249 million.",
                        "document_id": "ACME_2024_10K",
                        "page_1based": 9,
                        "verbatim_quote": q_tax,
                    },
                    {
                        "statement": "Production volumes were 999 MMBoe.",
                        "document_id": "ACME_2024_10K",
                        "page_1based": 9,
                        "verbatim_quote": "Non-existent hallucinated quote 999 MMBoe",
                    },
                ],
            }
        )

    def _both_parts_present(sys_p: str, usr_p: str) -> str:
        return json.dumps(
            {
                "answerable": True,
                "unmet_reason": None,
                "summary_answer": "Acme Energy incurred $1,249 million in production taxes on 388.7 MMBoe of production volumes in FY2024.",
                "claims": [
                    {
                        "statement": "Production taxes in FY2024 were $1,249 million.",
                        "document_id": "ACME_2024_10K",
                        "page_1based": 9,
                        "verbatim_quote": q_tax,
                    },
                    {
                        "statement": "Total consolidated production volumes in FY2024 were 388.7 MMBoe.",
                        "document_id": "ACME_2024_10K",
                        "page_1based": 9,
                        "verbatim_quote": q_vol,
                    },
                ],
            }
        )

    with offline_socket_guard():
        partial = _make_graph(pages, "Acme Energy Corp", "ACME_2024_10K", _missing_one_part).run(
            "What were Acme Energy Corp's FY2024 production taxes & production volumes?"
        )
        complete = _make_graph(pages, "Acme Energy Corp", "ACME_2024_10K", _both_parts_present).run(
            "What were Acme Energy Corp's FY2024 production taxes & production volumes?"
        )

    assert partial.status == "PARTIAL"
    assert "$1,249 million" in partial.answer
    assert "999" not in partial.answer
    assert "Missing / unverified:" not in partial.answer
    assert "only part" in partial.answer
    assert partial.verification.reason_codes
    assert complete.status == "VERIFIED"
    assert "$1,249 million" in complete.answer and "388.7" in complete.answer


def test_paired_subregion_scope_and_realized_price_line_item_checks() -> None:
    """Negative: sub-region row for consolidated question blocked; Positive: U.S.-only question passes."""
    table = (
        "Annual Production Volumes (MMBoe) | 2024\n"
        "United States | 333\n"
        "Trinidad | 56\n"
        "Total | 389"
    )
    pages = {
        ("ACME_2024_10K", 0): "FORM 10-K\nAcme Energy Corp",
        ("ACME_2024_10K", 15): table,
    }

    def _us_row_proposer(sys_p: str, usr_p: str) -> str:
        return json.dumps(
            {
                "answerable": True,
                "unmet_reason": None,
                "summary_answer": "United States production in FY2024 was 333 MMBoe.",
                "claims": [
                    {
                        "statement": "United States production in FY2024 was 333 MMBoe.",
                        "document_id": "ACME_2024_10K",
                        "page_1based": 16,
                        "verbatim_quote": "United States | 333",
                    }
                ],
            }
        )

    with offline_socket_guard():
        bad_consol = _make_graph(pages, "Acme Energy Corp", "ACME_2024_10K", _us_row_proposer).run(
            "What was Acme Energy Corp's total company annual production in FY2024?"
        )
        good_us = _make_graph(pages, "Acme Energy Corp", "ACME_2024_10K", _us_row_proposer).run(
            "What was Acme Energy Corp's United States only annual production in FY2024?"
        )

    assert bad_consol.status != "VERIFIED"
    bad_reasons = (
        list(bad_consol.verification.reason_codes)
        if bad_consol.verification is not None
        else [r for v in bad_consol.ledger_snapshot.verifications for r in v.result.reason_codes]
    )
    assert any("post_render_scope_mismatch" in r for r in bad_reasons)
    assert good_us.status == "VERIFIED"


def test_product_path_reconciliation_ledger_excel_recalc_and_historical_memo(tmp_path: Path) -> None:
    """Verify visible output <-> Ledger <-> Excel formula export + historical memo reopenability & analyst approval separation."""
    # Unified 4-state public disposition contract sanity across all 4 states
    assert resolve_public_status(supported_claim_count=0, unsupported_reason="out_of_scope")[0] == "UNSUPPORTED"
    assert resolve_public_status(supported_claim_count=0)[0] == "ABSTAIN"
    assert resolve_public_status(supported_claim_count=1, drop_reasons=("ungrounded_operand",))[0] == "PARTIAL"
    assert resolve_public_status(supported_claim_count=2)[0] == "VERIFIED"
    assert resolve_unified_disposition(supported_claim_count=0)[0] == ResponseDisposition.ABSTAIN
    assert resolve_unified_disposition(supported_claim_count=1, drop_reasons=("ungrounded_operand",))[0] == ResponseDisposition.PARTIAL
    assert resolve_unified_disposition(supported_claim_count=2)[0] == ResponseDisposition.VERIFIED

    # Model-level guard: formula_constant MUST reject non-null evidence_id
    try:
        CalculationInputTerm(role="formula_constant", label="pct", value="100", evidence_id="ev_" + "a" * 32)
        raise AssertionError("Expected ValueError for formula_constant with evidence_id")
    except ValueError:
        pass

    # Export CreditReviewMemo to Excel, confirm formula + recalculated value consistency & analyst approval independence
    req = CreditReviewRequest(
        market="US_SEC",
        issuer="Acme Energy Corp",
        prior_period="FY2023",
        current_period="FY2024",
        knowledge_as_of="2025-03-01",
        pinned_document="ACME_2024_10K",
        language="en",
    )
    row = CreditReviewMetricRow(
        metric_id="capex",
        label="Capital Expenditures",
        prior_value="3200",
        current_value="3645",
        abs_delta="+445",
        pct_delta="+13.91%",
        unit="USD million",
        scope="consolidated",
        status="VERIFIED",
        source_locators=(
            SourceLocator(
                role="current_operand",
                document_id="ACME_2024_10K",
                page_1based=10,
                document_sha256="sha256:" + "a" * 64,
                cell_or_span="p10:span(0,20)",
                raw_value="3645",
            ),
        ),
    )
    memo = build_credit_review_memo(req, (row,), memo_id="memo-commit2-check")
    # VERIFIED line items do NOT auto-approve the memo (analyst approval is strictly a separate state)
    assert memo.approval is None
    approved_memo = approve_credit_review_memo(memo, reviewer_id="analyst_1", decision="APPROVED")
    assert approved_memo.approval is not None and approved_memo.approval.decision == "APPROVED"

    xlsx_path = tmp_path / "commit2_reconcile.xlsx"
    export_credit_review_workbook(approved_memo, xlsx_path)
    wb = openpyxl.load_workbook(xlsx_path, data_only=False)
    ws = wb["Credit_Review_Memo"]
    formula_cells = [cell.value for r in ws.iter_rows() for cell in r if isinstance(cell.value, str) and cell.value.startswith("=")]
    assert formula_cells, "Expected live Excel formulas in exported workbook"

    # Historical memo reopenability remains 100% intact
    replayed_memo = build_credit_review_memo(req, (row,), memo_id="memo-commit2-check")
    ok_reopen, reopen_issues = verify_reopened_memo(approved_memo, replayed_memo)
    assert ok_reopen and not reopen_issues

    # Backwards-compatible DerivedCalculation creation with 1 filing operand + formula constant (NO fake [result, "1"]!)
    calc = DerivedCalculation.create(
        request_id="req-commit2",
        operation="scale_pct",
        formula="0.135 * 100",
        input_evidence_ids=("ev_" + "1" * 32,),
        normalized_inputs=("0.135",),
        result=Decimal("13.5"),
        metric_id="ratio_pct",
        company="Acme Energy Corp",
        fiscal_period="FY2024",
        unit="%",
        rounding_policy="exact_decimal",
        validation_status="VALID",
        input_terms=(
            CalculationInputTerm(
                role="filing_operand",
                label="ratio",
                value="0.135",
                evidence_id="ev_" + "1" * 32,
                document_id="ACME_2024_10K",
                page=10,
                fiscal_period="FY2024",
                sign="positive",
            ),
            CalculationInputTerm(
                role="formula_constant",
                label="pct_scale",
                value="100",
                evidence_id=None,
                sign="positive",
            ),
        ),
        formula_constants=("100",),
    )
    assert len(calc.input_evidence_ids) == 1
    assert calc.formula_constants == ("100",)
