"""Targeted behavioral regression tests for refactored financial operation dispatch and plan compilation."""

from __future__ import annotations

from decimal import Decimal
from typing import Any

import pytest

from src.decision.financial_question_plan import (
    FinancialQuestionPlan,
    PresentationContract,
    compile_financial_question_plan,
)
from src.ledger.evidence_ledger import EvidenceLedger
from src.retrieval.financial_cell_index import FinancialCell
from src.runtime import financial_operation_engine as engine
from src.runtime.financial_operation_engine import (
    execute_financial_operation,
    format_decimal_output,
    record_operation_to_ledger,
)


def _cell(
    *,
    cell_id: str,
    metric: str,
    period: str,
    val: str,
    scale: str = "millions",
    currency: str = "USD",
    family: str = "income_statement",
    doc_id: str = "ACME_2024_10K",
    page_0based: int = 10,
    row_label: str = "Line item",
    dimension: str | None = None,
    period_end: str | None = None,
) -> FinancialCell:
    factors = {
        "units": Decimal("1"),
        "thousands": Decimal("1000"),
        "millions": Decimal("1000000"),
        "billions": Decimal("1000000000"),
    }
    dec = Decimal(val)
    raw = f"{row_label} {val}"
    return FinancialCell(
        cell_id=cell_id,
        document_id=doc_id,
        pdf_sha256="a" * 64,
        page_0based=page_0based,
        page_1based=page_0based + 1,
        table_title="Consolidated Financial Statements",
        statement_family=family,  # type: ignore[arg-type]
        row_label=row_label,
        canonical_metric=metric,
        printed_value=val,
        decimal_value=dec,
        currency=currency,
        scale=scale,
        base_amount=dec * factors[scale],
        fiscal_period=period,
        period_end=period_end,
        dimension=dimension,
        header_evidence=f"Consolidated ({period}, in {scale})",
        row_index=1,
        column_index=1,
        raw_span=(0, len(raw)),
        normalized_span=(0, len(raw)),
        raw_row_text=raw,
    )


class _FakeCellIndex:
    def __init__(self, cells: list[FinancialCell]):
        self._cells = list(cells)
        self.pages = None

    def cells_for_document(self, document_id: str) -> list[FinancialCell]:
        return [c for c in self._cells if c.document_id == document_id]

    def lookup(
        self,
        metric: str,
        period: str | None,
        documents: tuple[str, ...],
        *,
        statement_family: str | None = None,
        prefer_attributable: bool = False,
    ) -> list[FinancialCell]:
        allowed = set(documents)
        out = []
        for c in self._cells:
            if c.document_id not in allowed:
                continue
            if c.canonical_metric != metric:
                continue
            if period is not None and c.fiscal_period != period:
                continue
            if statement_family is not None and c.statement_family != statement_family:
                continue
            out.append(c)
        return out


def _plan(
    *,
    operation: str,
    periods: tuple[str, ...],
    opening_periods: tuple[str, ...] = (),
    question: str = "Financial check",
    format_kind: str = "percent",
    decimal_places: int | None = 2,
    scale: str | None = None,
    exclusions: tuple[str, ...] = (),
) -> FinancialQuestionPlan:
    return FinancialQuestionPlan(
        original_question=question,
        normalized_question=question,
        entity_scope=("ACME",),
        entity_names=("Acme Corp",),
        operation=operation,
        periods=periods,
        opening_periods=opening_periods,
        exclusions=exclusions,
        presentation=PresentationContract(
            decimal_places=decimal_places,
            scale=scale,
            currency="USD",
            format_kind=format_kind,  # type: ignore[arg-type]
        ),
    )


def test_dispatch_no_authorized_documents_and_unsupported_operation() -> None:
    idx = _FakeCellIndex([])
    plan = _plan(operation="gross_margin", periods=("FY2024",))

    no_docs = execute_financial_operation(plan, idx, ())  # type: ignore[arg-type]
    assert not no_docs.succeeded
    assert no_docs.failure_reasons == ("no_authorized_documents",)

    unsupported = execute_financial_operation(
        _plan(operation="nonexistent_custom_op", periods=("FY2024",)),
        idx,  # type: ignore[arg-type]
        ("ACME_2024_10K",),
    )
    assert not unsupported.succeeded
    assert unsupported.failure_reasons == ("operation_not_implemented_in_engine:nonexistent_custom_op",)


def test_quarterly_earnings_margin_change_comparative_handoff_and_ledger(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Verify _OpExecContext handoff from segments handler into profitability margin handler."""
    q1_rev = _cell(cell_id="c_q1_rev", metric="revenue", period="Q1 FY2024", val="1000", row_label="Net revenues")
    q1_ni = _cell(cell_id="c_q1_ni", metric="net_income", period="Q1 FY2024", val="150", row_label="Net income")
    q2_rev = _cell(cell_id="c_q2_rev", metric="revenue", period="Q2 FY2024", val="1200", row_label="Net revenues")
    q2_ni = _cell(cell_id="c_q2_ni", metric="net_income", period="Q2 FY2024", val="216", row_label="Net income")
    block = (q1_rev, q1_ni, q2_rev, q2_ni)

    monkeypatch.setattr(
        "src.retrieval.comparative_tables.comparative_cells",
        lambda index, docs, plan: block,
    )

    plan = _plan(
        operation="quarterly_earnings_margin_change",
        periods=("Q1 FY2024", "Q2 FY2024"),
        question="How did Acme Corp quarterly net earnings margin change from Q1 FY2024 to Q2 FY2024?",
        format_kind="percentage_points",
        decimal_places=2,
    )
    res = execute_financial_operation(plan, _FakeCellIndex(list(block)), ("ACME_2024_10K",))  # type: ignore[arg-type]

    assert res.succeeded
    # Q1 margin = 15.00%, Q2 margin = 18.00% -> +3.00 pp
    assert res.terminal_value == Decimal("3")
    assert res.direction == "increase"
    assert len(res.cells) == 4
    assert len({c.cell_id for c in res.cells}) == 4
    assert len(res.nodes) == 3
    assert res.nodes[-1].node_id == res.terminal_node_id
    assert set(res.nodes[-1].depends_on_nodes) == {res.nodes[0].node_id, res.nodes[1].node_id}

    ledger = EvidenceLedger("req-qemc-1")
    answer, verification, citation_ids = record_operation_to_ledger(
        res,
        plan=plan,
        ledger=ledger,
        request_id="req-qemc-1",
    )
    assert answer
    assert citation_ids
    assert verification.disposition.value == "VERIFIED"
    assert len(ledger.snapshot().calculations) == 3


def test_quarterly_earnings_margin_change_missing_and_incomplete_block(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    plan = _plan(
        operation="quarterly_earnings_margin_change",
        periods=("Q1 FY2024", "Q2 FY2024"),
        format_kind="percentage_points",
    )

    # 1. Completely missing comparative block
    monkeypatch.setattr("src.retrieval.comparative_tables.comparative_cells", lambda *_: ())
    missing_res = execute_financial_operation(plan, _FakeCellIndex([]), ("ACME_2024_10K",))  # type: ignore[arg-type]
    assert not missing_res.succeeded
    assert missing_res.failure_reasons == ("missing_comparative_block",)

    # 2. Incomplete comparative block (Q2 net_income missing) must NOT raise KeyError
    partial_block = (
        _cell(cell_id="c1", metric="revenue", period="Q1 FY2024", val="1000"),
        _cell(cell_id="c2", metric="net_income", period="Q1 FY2024", val="150"),
        _cell(cell_id="c3", metric="revenue", period="Q2 FY2024", val="1200"),
    )
    monkeypatch.setattr("src.retrieval.comparative_tables.comparative_cells", lambda *_: partial_block)
    partial_res = execute_financial_operation(plan, _FakeCellIndex(list(partial_block)), ("ACME_2024_10K",))  # type: ignore[arg-type]
    assert not partial_res.succeeded
    assert "missing_net_income_Q2 FY2024" in partial_res.failure_reasons

    # 3. Zero denominator in comparative block
    zero_block = (
        _cell(cell_id="c1", metric="revenue", period="Q1 FY2024", val="0"),
        _cell(cell_id="c2", metric="net_income", period="Q1 FY2024", val="150"),
        _cell(cell_id="c3", metric="revenue", period="Q2 FY2024", val="1200"),
        _cell(cell_id="c4", metric="net_income", period="Q2 FY2024", val="200"),
    )
    monkeypatch.setattr("src.retrieval.comparative_tables.comparative_cells", lambda *_: zero_block)
    zero_res = execute_financial_operation(plan, _FakeCellIndex(list(zero_block)), ("ACME_2024_10K",))  # type: ignore[arg-type]
    assert not zero_res.succeeded
    assert zero_res.failure_reasons == ("zero_denominator_Q1 FY2024",)


def test_liquidity_and_profitability_missing_operands_zero_denom_and_currency_compat() -> None:
    # 1. Currency mismatch on working_capital fails closed via _check_monetary_compatibility
    usd_ca = _cell(
        cell_id="ca_usd",
        metric="current_assets",
        period="FY2024",
        val="500",
        currency="USD",
        family="balance_sheet",
    )
    eur_cl = _cell(
        cell_id="cl_eur",
        metric="current_liabilities",
        period="FY2024",
        val="300",
        currency="EUR",
        family="balance_sheet",
    )
    wc_plan = _plan(operation="working_capital", periods=("FY2024",), format_kind="amount", scale="millions")
    wc_bad = execute_financial_operation(wc_plan, _FakeCellIndex([usd_ca, eur_cl]), ("ACME_2024_10K",))  # type: ignore[arg-type]
    assert not wc_bad.succeeded
    assert any("incompatible_currencies" in r for r in wc_bad.failure_reasons)

    # 2. Mixed scales (millions vs thousands) in the same currency normalize cleanly via base_amount
    usd_cl_k = _cell(
        cell_id="cl_usd_k",
        metric="current_liabilities",
        period="FY2024",
        val="250000",
        scale="thousands",
        currency="USD",
        family="balance_sheet",
    )
    wc_ok = execute_financial_operation(wc_plan, _FakeCellIndex([usd_ca, usd_cl_k]), ("ACME_2024_10K",))  # type: ignore[arg-type]
    assert wc_ok.succeeded
    assert wc_ok.terminal_value == Decimal("250000000")
    assert "$250.00 million" in wc_ok.formatted_result

    # 3. Missing operand on gross_margin
    gm_plan = _plan(operation="gross_margin", periods=("FY2024",), format_kind="percent")
    gm_missing = execute_financial_operation(
        gm_plan,
        _FakeCellIndex([_cell(cell_id="gp", metric="gross_profit", period="FY2024", val="400")]),  # type: ignore[arg-type]
        ("ACME_2024_10K",),
    )
    assert not gm_missing.succeeded
    assert "missing_revenue_FY2024" in gm_missing.failure_reasons

    # 4. Zero COGS denominator on DIO
    dio_plan = _plan(operation="dio", periods=("FY2024",), opening_periods=("FY2023",), format_kind="days")
    dio_cells = [
        _cell(cell_id="cogs0", metric="cost_of_revenue", period="FY2024", val="0", family="income_statement"),
        _cell(cell_id="inv23", metric="net_inventory", period="FY2023", val="100", family="balance_sheet"),
        _cell(cell_id="inv24", metric="net_inventory", period="FY2024", val="120", family="balance_sheet"),
    ]
    dio_zero = execute_financial_operation(dio_plan, _FakeCellIndex(dio_cells), ("ACME_2024_10K",))  # type: ignore[arg-type]
    assert not dio_zero.succeeded
    assert dio_zero.failure_reasons == ("zero_cogs_denominator",)


def test_decimal_rounding_and_segment_none_dimension_guard(monkeypatch: pytest.MonkeyPatch) -> None:
    # Verify ROUND_HALF_UP formatting across percentage, ratio, days, and amount
    pres2 = PresentationContract(decimal_places=2, scale="millions", currency="USD", format_kind="percent")
    assert format_decimal_output(Decimal("12.345"), format_kind="percent", presentation=pres2) == "12.35%"
    assert format_decimal_output(Decimal("1.235"), format_kind="ratio", presentation=pres2) == "1.24"
    assert format_decimal_output(Decimal("45.675"), format_kind="days", presentation=pres2) == "45.68 days"
    assert format_decimal_output(
        Decimal("12550000"),
        format_kind="amount",
        presentation=PresentationContract(decimal_places=None, scale="millions", currency="USD", format_kind="amount"),
    ) == "$12.55 million"

    # Segment growth handler handles cells with dimension=None gracefully via row_label fallback
    seg_block = (
        _cell(cell_id="s1", metric="revenue", period="FY2023", val="100", row_label="Cloud", dimension=None, family="segment_table"),
        _cell(cell_id="s2", metric="revenue", period="FY2024", val="130", row_label="Cloud", dimension=None, family="segment_table"),
        _cell(cell_id="s3", metric="revenue", period="FY2023", val="200", row_label="Hardware", dimension="Hardware", family="segment_table"),
        _cell(cell_id="s4", metric="revenue", period="FY2024", val="220", row_label="Hardware", dimension="Hardware", family="segment_table"),
    )
    monkeypatch.setattr("src.retrieval.comparative_tables.comparative_cells", lambda *_: seg_block)
    seg_plan = _plan(
        operation="segment_revenue_growth",
        periods=("FY2023", "FY2024"),
        format_kind="percent",
    )
    seg_res = execute_financial_operation(seg_plan, _FakeCellIndex(list(seg_block)), ("ACME_2024_10K",))  # type: ignore[arg-type]
    assert seg_res.succeeded
    assert seg_res.winner == "Cloud"
    assert seg_res.terminal_value == Decimal("30")


def test_question_plan_compilers_route_all_families() -> None:
    cases: list[tuple[str, str]] = [
        ("What was Acme's FY2024 free cash flow in USD millions?", "free_cash_flow"),
        ("What was Acme's FY2024 working capital?", "working_capital"),
        ("What was Acme's FY2024 cash conversion cycle?", "cash_conversion_cycle"),
        ("How did Acme's operating margin change from FY2023 to FY2024?", "operating_margin_change"),
        ("What was Acme's FY2024 unadjusted EBITDA margin?", "ebitda_margin"),
        ("What was Acme's FY2024 revenue growth from FY2023?", "revenue_growth"),
    ]
    for question, expected_op in cases:
        plan = compile_financial_question_plan(question)
        assert plan.operation == expected_op, f"{question!r} compiled to {plan.operation!r}, expected {expected_op!r}"

    # Verify engine symbol parity remains exposed
    assert hasattr(engine, "_OpExecContext")
    assert hasattr(engine, "execute_financial_operation")
    assert hasattr(engine, "record_operation_to_ledger")
