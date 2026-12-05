"""M1 regression and invariance tests for statement operands, continuation headers, and compound formulas."""

from __future__ import annotations

from datetime import date
from decimal import Decimal

from src.decision.financial_formulas import (
    build_operand_matrix,
    compute_formula,
    compute_inventory_turnover,
    compute_mean_annual_ratio,
)
from src.decision.models import EvidenceFact, OperationRequirement
from src.decision.statement_columns import (
    continuation_statement_text,
    issuer_names_balance_sheet,
    issuer_names_statement,
    parse_statement_columns,
)
from src.ingestion.period_identity import PeriodIdentity, PeriodKind


def _fact(
    metric_id: str,
    period: str,
    amount: str,
    *,
    entity_id: str = "ACME_CORP",
    scale: str = "millions",
    currency: str = "USD",
    kind: PeriodKind = PeriodKind.DURATION,
) -> EvidenceFact:
    year = int(period.removeprefix("FY"))
    val = Decimal(amount)
    exp = {"unit": 0, "thousands": 3, "millions": 6, "billions": 9}[scale]
    base = val.scaleb(exp)
    return EvidenceFact(
        evidence_id=f"ev-{metric_id}-{period}",
        entity_id=entity_id,
        metric_id=metric_id,
        period=period,
        period_identity=PeriodIdentity.from_label(period, kind=kind, end=date(year, 12, 31), filing_fiscal_year=year),
        numeric_value=format(base, "f"),
        value=f"{currency} {base:,f}",
        raw_value=amount,
        currency=currency,
        scale="unit",
        original_scale=scale,
        value_kind="amount",
        document_id=f"{entity_id}_{year}_10K",
        page_number=10,
        table_row=1,
        table_column=0,
    )


def test_operand_matrix_declares_all_required_slots_before_retrieval() -> None:
    wc = build_operand_matrix(
        entity_id="BETA_UTIL",
        operation=OperationRequirement(operation="working_capital", metric_id="working_capital"),
        periods=("FY2024",),
    )
    assert [(s.metric_id, s.period, s.statement_family) for s in wc] == [
        ("current_assets", "FY2024", "balance_sheet"),
        ("current_liabilities", "FY2024", "balance_sheet"),
    ]

    turn = build_operand_matrix(
        entity_id="GAMMA_RETAIL",
        operation=OperationRequirement(
            operation="inventory_turnover",
            metric_id="inventory_turnover",
            numerator_metric_id="cost_of_revenue",
            denominator_metric_id="net_inventory",
        ),
        periods=("FY2024",),
    )
    assert [(s.metric_id, s.period, s.statement_family) for s in turn] == [
        ("cost_of_revenue", "FY2024", "income_statement"),
        ("net_inventory", "FY2023", "balance_sheet"),
        ("net_inventory", "FY2024", "balance_sheet"),
    ]

    mar = build_operand_matrix(
        entity_id="DELTA_MFG",
        operation=OperationRequirement(
            operation="mean_annual_ratio",
            metric_id="mean_annual_ratio",
            numerator_metric_id="cost_of_revenue",
            denominator_metric_id="revenue",
        ),
        periods=("FY2022", "FY2023", "FY2024"),
    )
    assert len(mar) == 6
    assert [(s.metric_id, s.period) for s in mar] == [
        ("cost_of_revenue", "FY2022"),
        ("revenue", "FY2022"),
        ("cost_of_revenue", "FY2023"),
        ("revenue", "FY2023"),
        ("cost_of_revenue", "FY2024"),
        ("revenue", "FY2024"),
    ]


def test_issuer_names_statement_handles_above_below_and_subsidiary_companies_while_rejecting_subs() -> None:
    above_bs = (
        "Table of Contents\n"
        "River Utility Company, Inc. and Subsidiary Companies\n"
        "Consolidated Balance Sheets\n"
        "December 31, 2024 2023\n"
    )
    below_bs = (
        "Consolidated Balance Sheets\n"
        "Helios Pharma Inc. and Subsidiary Companies\n"
        "As of December 31, 2024 and 2023\n"
    )
    income_stmt = (
        "Table of Contents\n"
        "ORION ATHLETICS, INC.\n"
        "CONSOLIDATED STATEMENTS OF INCOME\n"
        "Year Ended May 31, 2024 2023 2022\n"
    )
    assert issuer_names_balance_sheet(above_bs, ("River Utility",))
    assert issuer_names_balance_sheet(below_bs, ("Helios Pharma",))
    assert issuer_names_statement(income_stmt, ("Orion Athletics",))
    # Negative controls: wrong issuer, bank subsidiary, guarantor group, parent company only
    assert not issuer_names_balance_sheet(above_bs, ("Helios Pharma",))
    assert not issuer_names_balance_sheet(
        "River Utility Bank Subsidiary\nConsolidated Balance Sheets\nDecember 31, 2024 2023\n",
        ("River Utility",),
    )
    assert not issuer_names_statement(
        "Parent Company Only\nOrion Athletics, Inc.\nConsolidated Statements of Income\n",
        ("Orion Athletics",),
    )
    assert not issuer_names_statement(
        "Guarantor Subsidiaries\nOrion Athletics, Inc.\nConsolidated Statements of Income\n",
        ("Orion Athletics",),
    )


def test_continuation_statement_text_carries_header_only_when_identity_and_layout_match() -> None:
    page1 = (
        "River Utility Company, Inc. and Subsidiary Companies\n"
        "Consolidated Balance Sheets\n"
        "(In millions)\n"
        "December 31, 2024 December 31, 2023\n"
        "Assets\n"
        "Current assets:\n"
        "Cash and cash equivalents $ 100 $ 90\n"
        "Total current assets 500 450\n"
        "Total assets $ 2,000 $ 1,900\n"
    )
    page2_good = (
        "Consolidated Balance Sheets (Continued)\n"
        "Liabilities and Shareholders' Equity\n"
        "Current liabilities:\n"
        "Accounts payable 120 110\n"
        "Total current liabilities 700 600\n"
    )
    merged = continuation_statement_text(page1, page2_good, form="10-K", fiscal_year=2024)
    assert merged is not None
    parsed = parse_statement_columns(merged, form="10-K", fiscal_year=2024, exact_balance_sheet=True)
    liab = {v.period: v.amount for v in parsed.values if v.metric_id == "current_liabilities"}
    assert liab == {"FY2024": Decimal("700"), "FY2023": Decimal("600")}

    # Negative controls: wrong column count, different statement family, guarantor scope
    page2_three_cols = (
        "Consolidated Balance Sheets (Continued)\n"
        "Liabilities\n"
        "Total current liabilities 700 600 500\n"
    )
    assert continuation_statement_text(page1, page2_three_cols, form="10-K", fiscal_year=2024) is None

    page2_income = (
        "Consolidated Statements of Income\n"
        "Revenues 1,000 900\n"
    )
    assert continuation_statement_text(page1, page2_income, form="10-K", fiscal_year=2024) is None

    page2_guarantor = (
        "Guarantor Subsidiaries\n"
        "Liabilities\n"
        "Total current liabilities 700 600\n"
    )
    assert continuation_statement_text(page1, page2_guarantor, form="10-K", fiscal_year=2024) is None


def test_swapped_columns_preserve_exact_fiscal_period_ownership() -> None:
    desc_table = (
        "Northstar Goods, Inc.\n"
        "Consolidated Balance Sheets\n"
        "(In millions)\n"
        "December 31, 2024 December 31, 2023\n"
        "Current assets:\n"
        "Inventories $ 400 $ 300\n"
        "Total current assets 900 800\n"
        "Total assets $ 2,000 $ 1,800\n"
        "Liabilities\n"
        "Total current liabilities 500 450\n"
    )
    asc_table = (
        "Northstar Goods, Inc.\n"
        "Consolidated Balance Sheets\n"
        "(In millions)\n"
        "December 31, 2023 December 31, 2024\n"
        "Current assets:\n"
        "Inventories $ 300 $ 400\n"
        "Total current assets 800 900\n"
        "Total assets $ 1,800 $ 2,000\n"
        "Liabilities\n"
        "Total current liabilities 450 500\n"
    )
    p_desc = parse_statement_columns(desc_table, form="10-K", fiscal_year=2024, exact_balance_sheet=True)
    p_asc = parse_statement_columns(asc_table, form="10-K", fiscal_year=2024, exact_balance_sheet=True)
    inv_desc = {v.period: v.amount for v in p_desc.values if v.metric_id == "net_inventory"}
    inv_asc = {v.period: v.amount for v in p_asc.values if v.metric_id == "net_inventory"}
    assert inv_desc == inv_asc == {"FY2024": Decimal("400"), "FY2023": Decimal("300")}


def test_mean_annual_ratio_distinguishes_mean_of_ratios_from_ratio_of_sums_and_blocks_zero_denominator() -> None:
    # Year 1: 10 / 100 = 10%, Year 2: 90 / 200 = 45%.
    # Mean of yearly ratios = (10% + 45%) / 2 = 27.5%; ratio of sums = 100 / 300 = 33.33%.
    mar_op = OperationRequirement(
        operation="mean_annual_ratio",
        metric_id="mean_annual_ratio",
        numerator_metric_id="cost_of_revenue",
        denominator_metric_id="revenue",
        operand_metric_ids=("cost_of_revenue", "revenue"),
    )
    pairs = (
        ("FY2023", _fact("cost_of_revenue", "FY2023", "10"), _fact("revenue", "FY2023", "100")),
        ("FY2024", _fact("cost_of_revenue", "FY2024", "90"), _fact("revenue", "FY2024", "200")),
    )
    comp = compute_mean_annual_ratio(mar_op, pairs)
    assert comp is not None
    assert comp.result == Decimal("27.50")

    # Zero denominator must fail closed (return None).
    zero_rev = (
        ("FY2023", _fact("cost_of_revenue", "FY2023", "10"), _fact("revenue", "FY2023", "0")),
        ("FY2024", _fact("cost_of_revenue", "FY2024", "90"), _fact("revenue", "FY2024", "200")),
    )
    assert compute_mean_annual_ratio(mar_op, zero_rev) is None

    # Inventory turnover zero average inventory must fail closed (return None).
    inv_op = OperationRequirement(
        operation="inventory_turnover",
        metric_id="inventory_turnover",
        numerator_metric_id="cost_of_revenue",
        denominator_metric_id="net_inventory",
        operand_metric_ids=("cost_of_revenue", "net_inventory"),
    )
    cogs = _fact("cost_of_revenue", "FY2024", "500")
    inv0_a = _fact("net_inventory", "FY2023", "0", kind=PeriodKind.INSTANT)
    inv0_b = _fact("net_inventory", "FY2024", "0", kind=PeriodKind.INSTANT)
    assert compute_inventory_turnover(inv_op, (cogs, inv0_a, inv0_b)) is None

    # Working capital on another issuer & year
    ca = _fact("current_assets", "FY2024", "150", entity_id="BETA_UTIL", kind=PeriodKind.INSTANT)
    cl = _fact("current_liabilities", "FY2024", "400", entity_id="BETA_UTIL", kind=PeriodKind.INSTANT)
    wc_op = OperationRequirement(
        operation="working_capital",
        metric_id="working_capital",
        operand_metric_ids=("current_assets", "current_liabilities"),
    )
    wc = compute_formula(wc_op, {"current_assets": ca, "current_liabilities": cl})
    assert wc is not None and wc.result == Decimal("-250000000")
