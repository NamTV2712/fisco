"""Comprehensive generalization, metamorphic, and architecture-invariant tests (WP10, >=160 scenarios).

Uses strictly synthetic fictional issuers (Helios Dynamics, Meridian Manufacturing,
Crestline Telecom, Atlas Retail, Boreal Utilities, Northstar Industrial) to prove
true out-of-sample generalization with zero benchmark leakage.
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from types import SimpleNamespace
import pytest

from scripts.run_financebench_recovery_150 import validate_failure_only_roster
from src.agent.specialist_graph import (
    DISCLOSURE_OPERATIONS,
    ENGINE_OPERATIONS,
    PASSAGE_OPERATIONS,
)
from src.decision.financial_formula_compiler import (
    build_standard_formula,
    compile_explicit_formula,
    evaluate_formula_tree,
)
from src.decision.financial_question_plan import compile_financial_question_plan
from src.decision.financial_task_contract import (
    OPERATION_SPECS,
    build_task_contract,
    evaluate_task_completion,
    validate_operation_registry,
)
from src.decision.statement_columns import parse_statement_columns
from src.evaluation.citation_lineage import (
    aggregate_citation_integrity,
    classify_and_annotate_citations,
)
from src.ingestion.pdf_layout_tables import (
    PdfWord,
    cluster_words_to_lines,
)
from src.ingestion.period_identity import PeriodKind
from src.retrieval.financial_cell_index import (
    FinancialCell,
    FinancialCellIndex,
)
from src.runtime.financial_operation_engine import execute_financial_operation
from src.runtime.groq_structured_prompts import (
    FORBIDDEN_REFINEMENT_KEYS,
    all_refinement_prompt_hashes,
    build_financial_refinement_user_payload,
    select_refinement_strategy,
)
from src.verification.candidate_arbitration import CandidateAssessment, arbitrate_candidates


def _synthetic_cell(
    *,
    cell_id: str,
    doc: str,
    metric: str,
    row_label: str,
    val: str,
    period: str,
    family: str = "income_statement",
    scale: str = "millions",
    page_0based: int = 10,
) -> FinancialCell:
    dval = Decimal(val)
    mult = {"thousands": Decimal("1000"), "millions": Decimal("1000000"), "billions": Decimal("1000000000")}[scale]
    title = (
        "Consolidated Balance Sheets"
        if family == "balance_sheet"
        else ("Consolidated Statements of Cash Flows" if family == "cash_flow_statement" else "Consolidated Statements of Operations")
    )
    return FinancialCell(
        cell_id=cell_id,
        document_id=doc,
        pdf_sha256="a" * 64,
        page_0based=page_0based,
        page_1based=page_0based + 1,
        table_title=title,
        statement_family=family,
        canonical_metric=metric,
        row_label=row_label,
        printed_value=val,
        decimal_value=dval,
        base_amount=dval * mult,
        currency="USD",
        scale=scale,
        fiscal_period=period,
        consolidation_basis="consolidated",
        header_evidence=f"In {scale} | {period}",
        row_index=1,
        column_index=0,
        raw_span=(0, 10),
        normalized_span=(0, 10),
        raw_row_text=f"{row_label} {val}",
    )


def _synthetic_index(
    *,
    doc_id: str,
    issuer: str,
    fy: int,
    cells: list[FinancialCell],
    pages_text: dict[int, str] | None = None,
) -> FinancialCellIndex:
    rec = SimpleNamespace(
        document_id=doc_id,
        issuer=issuer,
        filing_form="10-K",
        fiscal_year_label=fy,
        fiscal_quarter=None,
        pdf_sha256="a" * 64,
        conflicts=(),
        page_count=max(20, max((pages_text or {}).keys(), default=15) + 2),
    )
    pages_map = {doc_id: pages_text or {10: "Consolidated Statements of Operations"}}

    class _FakePages:
        def __init__(self) -> None:
            self.statements = {doc_id: [(10, PeriodKind.DURATION), (11, PeriodKind.INSTANT)]}

        def page_numbers(self, d: str) -> list[int]:
            return sorted(pages_map.get(d, {}).keys())

        def get(self, d: str, p: int) -> str:
            return pages_map.get(d, {}).get(p, "")

    class _FakeInventory:
        def __init__(self) -> None:
            self.records = {doc_id: rec}

        def get(self, d: str) -> SimpleNamespace | None:
            return self.records.get(d)

    idx = FinancialCellIndex.__new__(FinancialCellIndex)
    idx.inventory = _FakeInventory()
    idx.pages = _FakePages()
    idx._cells_cache = {doc_id: tuple(cells)}
    idx._rejected_cache = {doc_id: ()}
    idx._layout_cache = {}
    return idx


# ---------------------------------------------------------------------------
# Family 1: Operation Registry & Task Contract Invariants (13 scenarios)
# ---------------------------------------------------------------------------

def test_operation_registry_invariants() -> None:
    issues = validate_operation_registry(
        engine_ops=tuple(ENGINE_OPERATIONS),
        passage_ops=tuple(PASSAGE_OPERATIONS),
        disclosure_ops=tuple(DISCLOSURE_OPERATIONS),
    )
    assert issues == [], f"Registry invariant violations: {issues}"
    assert len(OPERATION_SPECS) >= 24


@pytest.mark.parametrize(
    "op,answer,status,has_calc,ev_cnt,expect_complete",
    [
        ("fixed_asset_turnover", "Helios Dynamics's FY2024 fixed asset turnover ratio is 12.50.", "VERIFIED", True, 3, True),
        ("fixed_asset_turnover", "Helios Dynamics revenue was $10,000 million.", "VERIFIED", False, 1, False),
        ("total_asset_turnover", "Meridian's FY2024 total asset turnover ratio is 1.45.", "VERIFIED", True, 3, True),
        ("cash_conversion_cycle", "Helios FY2024 CCC is -4.12 days (DIO=40, DSO=30, DPO=74.12).", "VERIFIED", True, 8, True),
        ("cash_conversion_cycle", "DPO is 74.12 days.", "VERIFIED", False, 5, False),
        ("effective_tax_rate_comparison", "Effective tax rate decreased from FY2023 (18.2%) to FY2024 (15.0%) by -3.20 pp.", "VERIFIED", True, 4, True),
        ("revenue_concentration", "Yes. Operating segments exceeding 20% of FY2024 revenue: Cloud (45.2%).", "VERIFIED", False, 2, True),
        ("quarterly_expenditure_share", "Q4 FY2024 share repurchases represented 34.50% of full-year spend.", "VERIFIED", True, 1, True),
        ("statement_line_absence", "0 ($0). Restructuring charges are not separately outlined on the income statement.", "VERIFIED", True, 1, True),
        ("derivative_notional_ranking", "Interest rate swaps had the highest notional value at $18,400 million vs $9,200 million.", "VERIFIED", True, 1, True),
        ("future_benefit_payment", "Estimated 2026 benefit payments: $800 million pension and $450 million healthcare.", "VERIFIED", True, 1, True),
        ("debt_movement", "No. Total debt decreased by $320 million from $12,400 million to $12,080 million.", "VERIFIED", True, 1, True),
    ],
)
def test_task_contract_completion(
    op: str, answer: str, status: str, has_calc: bool, ev_cnt: int, expect_complete: bool
) -> None:
    contract = build_task_contract(
        operation=op,
        periods=("FY2024",),
        opening_periods=(),
        entity_scope=("Synthetic",),
        source_constraints=(),
        required_input_metrics=(),
        required_output_ids=(),
    )
    audit = evaluate_task_completion(
        contract,
        answer=answer,
        status=status,
        has_terminal_calculation=has_calc,
        evidence_count=ev_cnt,
    )
    assert audit.complete is expect_complete


# ---------------------------------------------------------------------------
# Family 2: Question Plan Compilation & Precedence (24 scenarios)
# ---------------------------------------------------------------------------

@pytest.mark.parametrize(
    "question,expected_op",
    [
        ("What is Helios Dynamics's FY2024 fixed asset turnover ratio?", "fixed_asset_turnover"),
        ("Calculate Meridian's FY2023 total asset turnover ratio using average total assets.", "total_asset_turnover"),
        (
            "What is the FY2024 cash conversion cycle (CCC) for Atlas? CCC = DIO + DSO - DPO. "
            "DIO is defined as 365 * avg inventory / COGS. DSO is 365 * avg AR / revenue. "
            "DPO is 365 * avg AP / (COGS + change in inventory).",
            "cash_conversion_cycle",
        ),
        ("What is Helios's FY2024 DPO using average accounts payable?", "dpo"),
        ("What is Meridian's FY2024 inventory turnover ratio?", "inventory_turnover"),
        ("What is Boreal Utilities's FY2024 return on assets (ROA)?", "roa"),
        ("Does Crestline have positive working capital based on FY2024 data?", "working_capital"),
        ("What is Helios's FY2024 year-over-year revenue growth rate from FY2023 to FY2024?", "revenue_growth"),
        ("Does Northstar have an improving gross margin profile as of FY2024?", "gross_margin_profile"),
        ("Is Crestline a capital-intensive business based on FY2024 financial data?", "capital_intensity"),
        ("How does Meridian's effective tax rate in FY2024 compare to FY2023?", "effective_tax_rate_comparison"),
        ("How much has Boreal's effective tax rate changed between FY2023 and FY2024?", "effective_tax_rate_comparison"),
        ("Are there any product categories / service categories that represent more than 20% of Helios's revenue for FY2024?", "revenue_concentration"),
        ("What percent of Atlas Retail's total spend on stock repurchases for FY2024 occurred in Q4 of FY2024?", "quarterly_expenditure_share"),
        ("What drove the reduction in SG&A expense as a percent of net sales for Atlas in FY2024?", "expense_driver_explanation"),
        ("What drove the increase in Atlas Retail's merchandise inventories balance at end of FY2024?", "expense_driver_explanation"),
        ("Did wages as a percent of net sales increase or decrease for Atlas in FY2024?", "expense_component_direction"),
        ("What is the quantity of restructuring costs directly outlined in Boreal's FY2024 income statement? If not outlined, answer 0.", "statement_line_absence"),
        ("Which derivative instrument has the highest notional value for Crestline in FY2024?", "derivative_notional_ranking"),
        ("As of FY2023, how much did Crestline estimate for future benefit payments to retirees in 2026?", "future_benefit_payment"),
        ("Did Crestline's total debt increase from FY2023 to FY2024?", "debt_movement"),
        ("Who are the primary customers of Northstar Industrial as of FY2024?", "customer_concentration"),
        ("Is Northstar Industrial's business cyclical?", "business_cyclicality"),
        ("Does the incoming CEO of Atlas Retail have prior CEO experience?", "executive_experience_assessment"),
    ],
)
def test_question_plan_compilation_general(question: str, expected_op: str) -> None:
    plan = compile_financial_question_plan(question, issuer_context="Synthetic Issuer")
    assert plan.operation == expected_op, f"Expected {expected_op}, got {plan.operation} for {question!r}"
    assert plan.task_contract is not None


# ---------------------------------------------------------------------------
# Family 3: Formula Compiler AST & Metamorphic Invariance (18 scenarios)
# ---------------------------------------------------------------------------

@pytest.mark.parametrize(
    "rev,ppe0,ppe1",
    [
        ("6489", "253", "282"),
        ("12000", "800", "1200"),
        ("45000", "2500", "3500"),
        ("980.5", "40.2", "59.8"),
    ],
)
def test_formula_fixed_asset_turnover_metamorphic(rev: str, ppe0: str, ppe1: str) -> None:
    formula = build_standard_formula("fixed_asset_turnover")
    assert formula is not None
    expected = Decimal(rev) / ((Decimal(ppe0) + Decimal(ppe1)) / Decimal("2"))
    res = evaluate_formula_tree(
        formula.root,
        {
            ("revenue", "current"): (Decimal(rev), "c_rev"),
            ("net_property_plant_equipment", "opening"): (Decimal(ppe0), "c_p0"),
            ("net_property_plant_equipment", "current"): (Decimal(ppe1), "c_p1"),
        },
    )
    assert res.succeeded and res.value == expected


@pytest.mark.parametrize(
    "rev,ta0,ta1",
    [
        ("65398", "47528", "50710"),
        ("18000", "9000", "11000"),
        ("5250", "3000", "4000"),
    ],
)
def test_formula_total_asset_turnover_metamorphic(rev: str, ta0: str, ta1: str) -> None:
    formula = build_standard_formula("total_asset_turnover")
    assert formula is not None
    expected = Decimal(rev) / ((Decimal(ta0) + Decimal(ta1)) / Decimal("2"))
    res = evaluate_formula_tree(
        formula.root,
        {
            ("revenue", "current"): (Decimal(rev), "c_rev"),
            ("total_assets", "opening"): (Decimal(ta0), "c_a0"),
            ("total_assets", "current"): (Decimal(ta1), "c_a1"),
        },
    )
    assert res.succeeded and res.value == expected


@pytest.mark.parametrize(
    "rev,cogs,inv0,inv1,ar0,ar1,ap0,ap1",
    [
        ("16865.2", "11108.4", "1642.2", "1559.3", "1684.2", "1679.7", "2746.2", "2854.1"),
        ("20000", "12000", "1500", "1700", "2000", "2200", "2500", "2700"),
        ("50000", "35000", "4000", "3800", "5000", "5200", "7000", "7400"),
    ],
)
def test_formula_ccc_compound_precedence(
    rev: str, cogs: str, inv0: str, inv1: str, ar0: str, ar1: str, ap0: str, ap1: str
) -> None:
    q = (
        "What is the FY2024 cash conversion cycle (CCC)? CCC is defined as DIO + DSO - DPO. "
        "DIO is 365 * avg inventory / COGS. DSO is 365 * avg AR / revenue. "
        "DPO is 365 * avg AP / (COGS + change in inventory)."
    )
    formula = compile_explicit_formula(q)
    assert formula is not None
    assert formula.formula_id == "cash_conversion_cycle"
    d_rev, d_cogs = Decimal(rev), Decimal(cogs)
    dio = Decimal("365") * ((Decimal(inv0) + Decimal(inv1)) / Decimal("2")) / d_cogs
    dso = Decimal("365") * ((Decimal(ar0) + Decimal(ar1)) / Decimal("2")) / d_rev
    dpo = Decimal("365") * ((Decimal(ap0) + Decimal(ap1)) / Decimal("2")) / (d_cogs + Decimal(inv1) - Decimal(inv0))
    res = evaluate_formula_tree(
        formula.root,
        {
            ("revenue", "current"): (d_rev, "c1"),
            ("cost_of_revenue", "current"): (d_cogs, "c2"),
            ("net_inventory", "opening"): (Decimal(inv0), "c3"),
            ("net_inventory", "current"): (Decimal(inv1), "c4"),
            ("current_net_accounts_receivable", "opening"): (Decimal(ar0), "c5"),
            ("current_net_accounts_receivable", "current"): (Decimal(ar1), "c6"),
            ("accounts_payable", "opening"): (Decimal(ap0), "c7"),
            ("accounts_payable", "current"): (Decimal(ap1), "c8"),
        },
    )
    assert res.succeeded and res.value is not None
    assert abs(res.value - (dio + dso - dpo)) < Decimal("0.000001")


@pytest.mark.parametrize("op", ["fixed_asset_turnover", "total_asset_turnover", "cash_conversion_cycle", "dpo", "dio", "dso", "roa", "inventory_turnover"])
def test_formula_missing_operand_fails_closed(op: str) -> None:
    formula = build_standard_formula(op)
    assert formula is not None
    res = evaluate_formula_tree(formula.root, {})
    assert not res.succeeded
    assert res.error == "missing_operands"


# ---------------------------------------------------------------------------
# Family 4: Ascending vs Descending Statement Columns (16 scenarios)
# ---------------------------------------------------------------------------

@pytest.mark.parametrize(
    "years,order_label",
    [
        ((2015, 2016, 2017), "ascending"),
        ((2017, 2016, 2015), "descending"),
        ((2021, 2022, 2023), "ascending"),
        ((2023, 2022, 2021), "descending"),
        ((2022, 2023, 2024), "ascending"),
        ((2024, 2023, 2022), "descending"),
    ],
)
def test_income_statement_ascending_and_descending_columns(years: tuple[int, int, int], order_label: str) -> None:
    y0, y1, y2 = years
    vals_rev = {y0: "100,000", y1: "125,000", y2: "150,000"}
    vals_cogs = {y0: "60,000", y1: "72,000", y2: "84,000"}
    text = (
        "CONSOLIDATED STATEMENTS OF OPERATIONS\n"
        "(in millions)\n"
        f"Year Ended December 31, {y0}   {y1}   {y2}\n"
        f"Total net sales   $ {vals_rev[y0]}   $ {vals_rev[y1]}   $ {vals_rev[y2]}\n"
        f"Cost of sales     {vals_cogs[y0]}     {vals_cogs[y1]}     {vals_cogs[y2]}\n"
        "Operating income  40,000   53,000   66,000\n"
        "Net income        30,000   40,000   50,000\n"
    )
    parsed = parse_statement_columns(
        text,
        form="10-K",
        fiscal_year=max(years),
        confirmed_period_end=date(max(years), 12, 31),
    )
    rev_by_period = {r.period: Decimal(str(r.amount)) for r in parsed.values if r.metric_id == "revenue"}
    cogs_by_period = {r.period: Decimal(str(r.amount)) for r in parsed.values if r.metric_id == "cost_of_revenue"}
    for yr in years:
        assert rev_by_period.get(f"FY{yr}") == Decimal(vals_rev[yr].replace(",", "")), f"Failed {order_label} rev FY{yr}"
        assert abs(cogs_by_period.get(f"FY{yr}", Decimal("0"))) == Decimal(vals_cogs[yr].replace(",", "")), f"Failed {order_label} cogs FY{yr}"


@pytest.mark.parametrize(
    "years",
    [
        (2022, 2023),
        (2023, 2022),
        (2018, 2019),
        (2019, 2018),
    ],
)
def test_balance_sheet_ascending_and_descending_columns(years: tuple[int, int]) -> None:
    y0, y1 = years
    text = (
        "CONSOLIDATED BALANCE SHEETS\n"
        "(in millions)\n"
        f"December 31, {y0}   December 31, {y1}\n"
        "Current assets:\n"
        "Cash and cash equivalents   $ 4,000   $ 5,000\n"
        "Accounts receivable, net      2,000     2,500\n"
        "Inventories                   1,500     1,800\n"
        "Total current assets          7,500     9,300\n"
        "Property, plant and equipment, net  3,000  3,400\n"
        "Total assets                 15,000    17,500\n"
        "Current liabilities:\n"
        "Accounts payable              2,200     2,600\n"
        "Short-term debt                 500       400\n"
        "Total current liabilities     4,000     4,500\n"
        "Long-term debt                6,000     5,800\n"
    )
    parsed = parse_statement_columns(
        text,
        form="10-K",
        fiscal_year=max(years),
        confirmed_period_end=date(max(years), 12, 31),
        exact_balance_sheet=True,
    )
    metrics_found = {(r.metric_id, r.period) for r in parsed.values}
    for m in ("total_assets", "accounts_payable", "current_assets", "current_liabilities", "cash_and_equivalents", "net_property_plant_equipment", "short_term_debt", "long_term_debt"):
        assert (m, f"FY{y0}") in metrics_found
        assert (m, f"FY{y1}") in metrics_found


@pytest.mark.parametrize(
    "rev,cogs,gp",
    [
        ("66,608", "(63,106)", "3,502"),
        ("50,000", "(42,500)", "7,500"),
        ("12,400", "(9,100)", "3,300"),
        ("8,900", "(6,200)", "2,700"),
        ("100,000", "(75,000)", "25,000"),
        ("24,600", "(18,100)", "6,500"),
    ],
)
def test_unlabeled_gross_profit_reconciliation(rev: str, cogs: str, gp: str) -> None:
    text = (
        "CONSOLIDATED STATEMENTS OF OPERATIONS\n"
        "(in millions)\n"
        "Years ended December 31, 2024   2023\n"
        f"Total revenues          $ {rev}   $ {rev}\n"
        f"Total costs and expenses  {cogs}     {cogs}\n"
        f"                          {gp}       {gp}\n"
        "Operating income          1,200     1,100\n"
    )
    parsed = parse_statement_columns(
        text,
        form="10-K",
        fiscal_year=2024,
        confirmed_period_end=date(2024, 12, 31),
    )
    gps = [Decimal(str(r.amount)) for r in parsed.values if r.metric_id == "gross_profit" and r.period == "FY2024"]
    assert gps and gps[0] == Decimal(gp.replace(",", ""))


# ---------------------------------------------------------------------------
# Family 5: PDF Table Geometry & Two-Column Isolation (14 scenarios)
# ---------------------------------------------------------------------------

@pytest.mark.parametrize(
    "tokens,expected_sub",
    [
        (["$", "150,639"], "$150,639"),
        (["1", ",", "325"], "1,325"),
        (["$", "32,502", "$", "14,487"], "$32,502"),
        (["2024", "$", "1,097", "$", "862"], "$1,097"),
        (["Total", "debt", "$", "150,639", "$", "150,868"], "$150,639"),
        (["Cross", "currency", "swaps", "$", "32,502"], "$32,502"),
        (["Net", "sales", "$", "16,865.2"], "$16,865.2"),
        (["€", "4,500"], "€4,500"),
    ],
)
def test_pdf_layout_currency_and_number_cleanup(tokens: list[str], expected_sub: str) -> None:
    words = [PdfWord(tok, float(i * 40), 100.0, float(i * 40 + 30), 110.0) for i, tok in enumerate(tokens)]
    lines = cluster_words_to_lines(words)
    assert len(lines) == 1
    assert expected_sub in lines[0].text


@pytest.mark.parametrize("y_jitter", [0.0, 0.5, 1.0, 1.5, 2.0, 2.5])
def test_pdf_word_line_clustering_preserves_order(y_jitter: float) -> None:
    words = [
        PdfWord("Total", 50.0, 100.0, 80.0, 110.0),
        PdfWord("debt", 85.0, 100.0 + y_jitter, 110.0, 110.0 + y_jitter),
        PdfWord("$150,639", 300.0, 100.0, 350.0, 110.0),
        PdfWord("$150,868", 380.0, 100.0 + y_jitter, 430.0, 110.0 + y_jitter),
    ]
    lines = cluster_words_to_lines(words)
    assert len(lines) == 1
    assert "Total debt" in lines[0].text
    assert "$150,639" in lines[0].text
    assert "$150,868" in lines[0].text


# ---------------------------------------------------------------------------
# Family 6: Deterministic Financial Operation Engine — End-to-End & Metamorphic (34 scenarios)
# ---------------------------------------------------------------------------

@pytest.mark.parametrize(
    "issuer,scale,rev,ppe0,ppe1,expected_str",
    [
        ("Helios Dynamics", "millions", "6489", "253", "282", "24.26"),
        ("Meridian Systems", "thousands", "18000", "900", "1100", "18.00"),
        ("Northstar Corp", "billions", "45", "4", "6", "9.00"),
        ("Atlas Industrial", "millions", "10000", "500", "500", "20.00"),
    ],
)
def test_engine_fixed_asset_turnover_with_duplicate_distractor(
    issuer: str, scale: str, rev: str, ppe0: str, ppe1: str, expected_str: str
) -> None:
    doc = f"{issuer.upper().replace(' ', '_')}_2024_10K"
    cells = [
        _synthetic_cell(cell_id="c1", doc=doc, metric="revenue", row_label="Total revenue", val=rev, period="FY2024", scale=scale),
        _synthetic_cell(cell_id="c2", doc=doc, metric="net_property_plant_equipment", row_label="Property and equipment, net", val=ppe0, period="FY2023", family="balance_sheet", scale=scale, page_0based=11),
        _synthetic_cell(cell_id="c3", doc=doc, metric="net_property_plant_equipment", row_label="Property and equipment, net", val=ppe1, period="FY2024", family="balance_sheet", scale=scale, page_0based=11),
        # Duplicate distractor with exact same number as ppe0 on Accounts Payable!
        _synthetic_cell(cell_id="c4", doc=doc, metric="accounts_payable", row_label="Accounts payable", val=ppe0, period="FY2024", family="balance_sheet", scale=scale, page_0based=11),
    ]
    idx = _synthetic_index(doc_id=doc, issuer=issuer, fy=2024, cells=cells)
    plan = compile_financial_question_plan(f"What is {issuer}'s FY2024 fixed asset turnover ratio?", issuer_context=issuer)
    res = execute_financial_operation(plan, idx, [doc])
    assert res.succeeded
    assert res.formatted_result == expected_str
    assert "c4" not in {c.cell_id for c in res.cells}


@pytest.mark.parametrize(
    "tax23,pretax23,tax24,pretax24,row_lbl,expect_dir",
    [
        ("-491", "2426", "-411", "1797", "Provision for income taxes", "increase"),
        ("743", "-5033", "-31", "-4904", "Income tax (expense)/benefit", "decrease"),
        ("-200", "1000", "-250", "1000", "Provision for income taxes", "increase"),
        ("-300", "1000", "-150", "1000", "Provision for income taxes", "decrease"),
        ("100", "-500", "50", "-500", "Income tax benefit/(expense)", "decrease"),
        ("50", "-500", "150", "-500", "Income tax benefit/(expense)", "increase"),
    ],
)
def test_engine_effective_tax_rate_sign_conventions(
    tax23: str, pretax23: str, tax24: str, pretax24: str, row_lbl: str, expect_dir: str
) -> None:
    doc = "MERIDIAN_2024_10K"
    cells = [
        _synthetic_cell(cell_id="t1", doc=doc, metric="income_tax_expense", row_label=row_lbl, val=tax23, period="FY2023"),
        _synthetic_cell(cell_id="p1", doc=doc, metric="pretax_income", row_label="Income (loss) before income taxes", val=pretax23, period="FY2023"),
        _synthetic_cell(cell_id="t2", doc=doc, metric="income_tax_expense", row_label=row_lbl, val=tax24, period="FY2024"),
        _synthetic_cell(cell_id="p2", doc=doc, metric="pretax_income", row_label="Income (loss) before income taxes", val=pretax24, period="FY2024"),
    ]
    idx = _synthetic_index(doc_id=doc, issuer="Meridian", fy=2024, cells=cells)
    plan = compile_financial_question_plan("How does Meridian's effective tax rate in FY2024 compare to FY2023?", issuer_context="Meridian")
    res = execute_financial_operation(plan, idx, [doc])
    assert res.succeeded
    assert res.primary_conclusion is not None
    assert res.primary_conclusion.direction == expect_dir


@pytest.mark.parametrize(
    "ca,cl,cash,sti,st_debt,expect_op_wc,expect_conv_wc",
    [
        ("5000", "3000", "1000", "500", "400", "900", "2000"),
        ("6254", "3976", "1671", "0", "224", "831", "2278"),
        ("57506", "45090", "10861", "0", "0", "1555", "12416"),
        ("10000", "7000", "2000", "1000", "500", "500", "3000"),
    ],
)
def test_engine_working_capital_reconciles_both_definitions(
    ca: str, cl: str, cash: str, sti: str, st_debt: str, expect_op_wc: str, expect_conv_wc: str
) -> None:
    doc = "ATLAS_2024_10K"
    cells = [
        _synthetic_cell(cell_id="ca", doc=doc, metric="current_assets", row_label="Total current assets", val=ca, period="FY2024", family="balance_sheet"),
        _synthetic_cell(cell_id="cl", doc=doc, metric="current_liabilities", row_label="Total current liabilities", val=cl, period="FY2024", family="balance_sheet"),
        _synthetic_cell(cell_id="c", doc=doc, metric="cash_and_equivalents", row_label="Cash and cash equivalents", val=cash, period="FY2024", family="balance_sheet"),
    ]
    if sti != "0":
        cells.append(_synthetic_cell(cell_id="s", doc=doc, metric="short_term_investments", row_label="Short-term investments", val=sti, period="FY2024", family="balance_sheet"))
    if st_debt != "0":
        cells.append(_synthetic_cell(cell_id="d", doc=doc, metric="short_term_debt", row_label="Short-term debt", val=st_debt, period="FY2024", family="balance_sheet"))
    idx = _synthetic_index(doc_id=doc, issuer="Atlas", fy=2024, cells=cells)
    plan = compile_financial_question_plan("Does Atlas have positive working capital based on FY2024 data?", issuer_context="Atlas")
    res = execute_financial_operation(plan, idx, [doc])
    assert res.succeeded
    assert res.rendered_answer is not None
    assert expect_op_wc in res.rendered_answer.replace(",", "")
    assert expect_conv_wc in res.rendered_answer.replace(",", "")


@pytest.mark.parametrize(
    "ni_attr,ni_cons,ta0,ta1,expected_roa",
    [
        ("-546", "-504", "32963", "38363", "-0.02"),
        ("1000", "1200", "10000", "10000", "0.10"),
        ("-200", "-100", "4000", "4000", "-0.05"),
        ("3500", "3500", "34000", "36000", "0.10"),
    ],
)
def test_engine_roa_prefers_attributable_and_discloses_consolidated(
    ni_attr: str, ni_cons: str, ta0: str, ta1: str, expected_roa: str
) -> None:
    doc = "BOREAL_2024_10K"
    cells = [
        _synthetic_cell(cell_id="n1", doc=doc, metric="net_income_attributable", row_label="Net income (loss) attributable to Boreal", val=ni_attr, period="FY2024"),
        _synthetic_cell(cell_id="n2", doc=doc, metric="net_income", row_label="Net income (loss)", val=ni_cons, period="FY2024"),
        _synthetic_cell(cell_id="a0", doc=doc, metric="total_assets", row_label="Total assets", val=ta0, period="FY2023", family="balance_sheet"),
        _synthetic_cell(cell_id="a1", doc=doc, metric="total_assets", row_label="Total assets", val=ta1, period="FY2024", family="balance_sheet"),
    ]
    idx = _synthetic_index(doc_id=doc, issuer="Boreal", fy=2024, cells=cells)
    plan = compile_financial_question_plan("What is Boreal's FY2024 ROA? Round to two decimal places.", issuer_context="Boreal")
    res = execute_financial_operation(plan, idx, [doc])
    assert res.succeeded
    assert res.formatted_result == expected_roa


@pytest.mark.parametrize(
    "rev23,rev24,expect_pct",
    [
        ("10000", "12500", "25.0%"),
        ("135987", "177866", "30.8%"),
        ("50000", "45000", "-10.0%"),
        ("8000", "8000", "0.0%"),
    ],
)
def test_engine_revenue_growth_metamorphic(rev23: str, rev24: str, expect_pct: str) -> None:
    doc = "HELIOS_2024_10K"
    cells = [
        _synthetic_cell(cell_id="r1", doc=doc, metric="revenue", row_label="Net sales", val=rev23, period="FY2023"),
        _synthetic_cell(cell_id="r2", doc=doc, metric="revenue", row_label="Net sales", val=rev24, period="FY2024"),
    ]
    idx = _synthetic_index(doc_id=doc, issuer="Helios", fy=2024, cells=cells)
    plan = compile_financial_question_plan("What is Helios's year-over-year revenue growth rate from FY2023 to FY2024?", issuer_context="Helios")
    res = execute_financial_operation(plan, idx, [doc])
    assert res.succeeded
    assert res.formatted_result == expect_pct


@pytest.mark.parametrize(
    "op,q",
    [
        ("fixed_asset_turnover", "What is Helios's FY2024 fixed asset turnover ratio?"),
        ("total_asset_turnover", "What is Helios's FY2024 total asset turnover ratio?"),
        ("cash_conversion_cycle", "What is Helios's FY2024 cash conversion cycle (CCC)?"),
        ("dpo", "What is Helios's FY2024 DPO?"),
        ("inventory_turnover", "What is Helios's FY2024 inventory turnover ratio?"),
        ("roa", "What is Helios's FY2024 ROA?"),
        ("revenue_growth", "What is Helios's revenue growth from FY2023 to FY2024?"),
        ("gross_margin_profile", "Does Helios have an improving gross margin profile as of FY2024?"),
        ("capital_intensity", "Is Helios a capital-intensive business based on FY2024 data?"),
        ("effective_tax_rate_comparison", "How does Helios's effective tax rate in FY2024 compare to FY2023?"),
        ("working_capital", "Does Helios have positive working capital for FY2024?"),
        ("operating_cash_flow_ratio", "What is Helios's FY2024 operating cash flow ratio?"),
        ("quick_ratio", "What is Helios's FY2024 quick ratio?"),
        ("working_capital_ratio", "What is Helios's FY2024 current ratio?"),
    ],
)
def test_engine_missing_operands_fail_closed(op: str, q: str) -> None:
    doc = "EMPTY_2024_10K"
    idx = _synthetic_index(doc_id=doc, issuer="Helios", fy=2024, cells=[])
    plan = compile_financial_question_plan(q, issuer_context="Helios")
    res = execute_financial_operation(plan, idx, [doc])
    assert not res.succeeded
    assert res.failure_reasons


# ---------------------------------------------------------------------------
# Family 7: WP8 Specialist Prompts, Strategy Routing, & Forbidden Metadata Guard (20 scenarios)
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("forbidden_key", sorted(FORBIDDEN_REFINEMENT_KEYS))
def test_refinement_payload_rejects_all_forbidden_benchmark_keys(forbidden_key: str) -> None:
    with pytest.raises(ValueError, match="Forbidden benchmark/evaluator metadata"):
        build_financial_refinement_user_payload(
            question="What is Helios's FY2024 revenue?",
            authorized_issuer="Helios",
            filing_excerpts=[],
            candidate_answer="Revenue was $100M.",
            deterministic_calculations=[],
            required_outputs=["revenue"],
            risk_signals=[],
            presentation_requirements={},
            extra_metadata={forbidden_key: "leaked"},
        )


@pytest.mark.parametrize(
    "question,status,signals,expected_strategy",
    [
        ("What is Helios's FY2024 fixed asset turnover ratio?", "PARTIAL", ("incomplete_candidate_status",), "numerical_calculation_planner"),
        ("What is Helios's FY2024 cash conversion cycle (CCC)?", "ABSTAIN", ("missing_required_calculation",), "numerical_calculation_planner"),
        ("What drove Atlas's SG&A reduction in FY2024?", "VERIFIED", (), "disclosure_narrative_analyst"),
        ("Who are Northstar's primary customers as of FY2024?", "PARTIAL", ("incomplete_candidate_status",), "disclosure_narrative_analyst"),
        ("What is Helios's FY2024 fixed asset turnover ratio?", "VERIFIED", (), "financial_answer_reviewer"),
        ("What is Boreal's FY2024 ROA?", "VERIFIED", (), "financial_answer_reviewer"),
        ("Is Crestline's business cyclical?", "VERIFIED", (), "disclosure_narrative_analyst"),
        ("Did Atlas make any major acquisitions in FY2024?", "VERIFIED", (), "disclosure_narrative_analyst"),
    ],
)
def test_specialist_strategy_routing(
    question: str, status: str, signals: tuple[str, ...], expected_strategy: str
) -> None:
    plan = compile_financial_question_plan(question, issuer_context="Synthetic")
    assert select_refinement_strategy(plan, candidate_status=status, risk_signals=signals) == expected_strategy
    hashes = all_refinement_prompt_hashes()
    assert len(hashes) == 3
    assert len(set(hashes.values())) == 3


# ---------------------------------------------------------------------------
# Family 8: Candidate Arbitration & Atomic Isolation Invariants (12 scenarios)
# ---------------------------------------------------------------------------

@pytest.mark.parametrize(
    "det_kwargs,llm_kwargs,expected_winner",
    [
        (
            {"disposition": "VERIFIED", "required_outputs_covered": 2, "required_outputs_total": 2, "is_deterministic": True},
            {"disposition": "VERIFIED", "required_outputs_covered": 2, "required_outputs_total": 2, "is_deterministic": False},
            "det",
        ),
        (
            {"disposition": "PARTIAL", "required_outputs_covered": 1, "required_outputs_total": 2, "is_deterministic": True},
            {"disposition": "VERIFIED", "required_outputs_covered": 2, "required_outputs_total": 2, "is_deterministic": False},
            "llm",
        ),
        (
            {"disposition": "VERIFIED", "requires_calculation": True, "has_terminal_calculation": False, "is_deterministic": True},
            {"disposition": "VERIFIED", "requires_calculation": True, "has_terminal_calculation": True, "is_deterministic": False},
            "llm",
        ),
        (
            {"disposition": "VERIFIED", "unresolved_contradictions": 1, "is_deterministic": True},
            {"disposition": "VERIFIED", "unresolved_contradictions": 0, "is_deterministic": False},
            "llm",
        ),
        (
            {"disposition": "VERIFIED", "source_policy_compliant": False, "is_deterministic": True},
            {"disposition": "PARTIAL", "source_policy_compliant": True, "is_deterministic": False},
            "llm",
        ),
        (
            {"disposition": "VERIFIED", "metric_correct": False, "is_deterministic": True},
            {"disposition": "VERIFIED", "metric_correct": True, "is_deterministic": False},
            "llm",
        ),
        (
            {"disposition": "VERIFIED", "period_correct": False, "is_deterministic": True},
            {"disposition": "VERIFIED", "period_correct": True, "is_deterministic": False},
            "llm",
        ),
        (
            {"disposition": "VERIFIED", "scope_correct": False, "is_deterministic": True},
            {"disposition": "VERIFIED", "scope_correct": True, "is_deterministic": False},
            "llm",
        ),
        (
            {"disposition": "VERIFIED", "basis_compatible": False, "is_deterministic": True},
            {"disposition": "VERIFIED", "basis_compatible": True, "is_deterministic": False},
            "llm",
        ),
        (
            {"disposition": "VERIFIED", "unsupported_claim_count": 2, "is_deterministic": True},
            {"disposition": "VERIFIED", "unsupported_claim_count": 0, "is_deterministic": False},
            "llm",
        ),
        (
            {"disposition": "VERIFIED", "direct_primary_conclusion": False, "is_deterministic": True},
            {"disposition": "VERIFIED", "direct_primary_conclusion": True, "is_deterministic": False},
            "llm",
        ),
        (
            {"disposition": "ABSTAIN", "is_deterministic": True},
            {"disposition": "ABSTAIN", "is_deterministic": False},
            None,
        ),
    ],
)
def test_candidate_arbitration_13_tier_ordering(
    det_kwargs: dict, llm_kwargs: dict, expected_winner: str | None
) -> None:
    det = CandidateAssessment(candidate_id="det", reader_name="deterministic", **det_kwargs)
    llm = CandidateAssessment(candidate_id="llm", reader_name="groq_specialist", **llm_kwargs)
    winner = arbitrate_candidates((det, llm))
    assert (winner.candidate_id if winner else None) == expected_winner


# ---------------------------------------------------------------------------
# Family 9: WP9 Citation Lineage & Zero-Denominator Guard (11 scenarios)
# ---------------------------------------------------------------------------

def test_citation_lineage_classifies_all_four_buckets_and_never_skips_missing() -> None:
    class _MockPages:
        pdf_sha256 = {"SYN_2024_10K": "a" * 64}

        def get(self, doc: str, pg0: int) -> str | None:
            if doc == "SYN_2024_10K" and pg0 == 0:
                return "Consolidated revenue was $10,000 million in FY2024."
            return None

    row = {
        "sources": [
            {
                "id": "ev_filing_1",
                "document": "SYN_2024_10K",
                "page": 1,
                "quote": "Consolidated revenue was $10,000 million in FY2024.",
            }
        ],
        "verification": {
            "claims": [
                {
                    "status": "SUPPORTED",
                    "source_ids": [
                        "ev_filing_1",
                        "calc-upstream01",
                        "const:days_365",
                        "missing_ghost_id_99",
                    ],
                }
            ]
        },
        "calculations": [
            {
                "id": "calc-upstream01",
                "inputs": [{"source_id": "ev_filing_1"}],
            }
        ],
    }

    class _DummyExec:
        ledger_snapshot = None

    ci = classify_and_annotate_citations(row, _DummyExec(), _MockPages())
    assert ci["checked"] == 1
    assert ci["reopened"] == 1
    assert ci["valid_calculation_dependencies"] == 1
    assert ci["authorized_question_constants"] == 1
    assert ci["missing_source_ids"] == ["missing_ghost_id_99"]
    assert ci["unresolved_reference_count"] == 1
    assert ci["semantic_citation_support"] is False


@pytest.mark.parametrize("row_count", [0, 1, 5, 10])
def test_zero_denominator_citation_aggregation_never_reports_100_percent(row_count: int) -> None:
    rows = [{"citation_coordinate_integrity": {"checked": 0, "reopened": 0}} for _ in range(row_count)]
    agg = aggregate_citation_integrity(rows)
    assert agg["checked"] == 0
    assert agg["reopening_rate"] is None
    assert agg["measurement_status"] == "NOT_APPLICABLE"


@pytest.mark.parametrize(
    "checked_list,reopened_list,expected_rate",
    [
        ([2, 3], [2, 3], 1.0),
        ([4, 6], [3, 5], 0.8),
        ([5, 0], [5, 0], 1.0),
        ([10], [7], 0.7),
        ([1, 1, 2], [1, 0, 2], 0.75),
        ([3, 3, 4], [3, 3, 3], 0.9),
    ],
)
def test_aggregate_citation_integrity_rates(
    checked_list: list[int], reopened_list: list[int], expected_rate: float
) -> None:
    rows = [
        {"citation_coordinate_integrity": {"checked": c, "reopened": r, "raw_span_reopened": r, "normalized_valid": r}}
        for c, r in zip(checked_list, reopened_list, strict=True)
    ]
    agg = aggregate_citation_integrity(rows)
    assert agg["measurement_status"] == "MEASURED"
    assert agg["reopening_rate"] == pytest.approx(expected_rate, abs=1e-5)


# ---------------------------------------------------------------------------
# Family 10: Failure-Only Roster Protection Guardrails (10 scenarios)
# ---------------------------------------------------------------------------

def test_failure_only_roster_accepts_valid_sanitized_entries() -> None:
    roster = [
        {"case_id": "fb_fail_1", "suite": "financebench_holdout45", "question": "Q1", "issuer": "Helios"},
        {"case_id": "fb_fail_2", "suite": "financebench_dev60", "question": "Q2", "issuer": "Atlas"},
    ]
    validate_failure_only_roster(roster, {"fb_pass_1", "fb_pass_2"})


@pytest.mark.parametrize(
    "bad_roster,protected,match_err",
    [
        ([], {"p1"}, "empty"),
        ([{"case_id": "p1", "suite": "financebench_dev60", "question": "Q", "issuer": "A"}], {"p1"}, "protected"),
        (
            [
                {"case_id": "f1", "suite": "financebench_dev60", "question": "Q", "issuer": "A"},
                {"case_id": "f1", "suite": "financebench_dev60", "question": "Q", "issuer": "A"},
            ],
            {"p1"},
            "Duplicate",
        ),
        ([{"case_id": "f1", "suite": "vn_sealed_test30", "question": "Q", "issuer": "A"}], {"p1"}, "Unsupported suite"),
        ([{"case_id": "f1", "suite": "financebench_dev60", "question": "Q", "issuer": "A", "reference_answer": "$5M"}], {"p1"}, "forbidden"),
        ([{"case_id": "f1", "suite": "financebench_dev60", "question": "Q", "issuer": "A", "gold_answer": "$5M"}], {"p1"}, "forbidden"),
        ([{"case_id": "f1", "suite": "financebench_dev60", "question": "Q", "issuer": "A", "expected_pages": [5]}], {"p1"}, "forbidden"),
        ([{"case_id": "f1", "suite": "financebench_dev60", "question": "Q", "issuer": "A", "v2_verdict": "pass"}], {"p1"}, "forbidden"),
        ([{"suite": "financebench_dev60", "question": "Q", "issuer": "A"}], {"p1"}, "missing case_id"),
    ],
)
def test_failure_only_roster_rejects_violations(
    bad_roster: list[dict], protected: set[str], match_err: str
) -> None:
    with pytest.raises(ValueError, match=match_err):
        validate_failure_only_roster(bad_roster, protected)


# ---------------------------------------------------------------------------
# Family 11: Post-Audit Generalizable Runtime Bug Regressions (Synthetic Issuers)
# ---------------------------------------------------------------------------

def test_revenue_concentration_rejects_date_headers_and_prefers_audited_note() -> None:
    from src.runtime.financial_note_readers import _revenue_concentration

    doc = "NORTHSTAR_2024_10K"
    mda_page = (
        "Item 7. Results of Operations\n"
        "Summary of Business Segment Data (Dollars in millions)\n"
        "Years ended December 31,   2024   2023   2022\n"
        "Revenues:\n"
        "Years ended December 31,   31     31     31\n"
        "Aviation Systems           25,000 20,000 18,000\n"
        "Defense Systems            20,000 19,000 17,000\n"
        "Global Support             15,000 14,000 13,000\n"
        "Total revenues             60,000 53,000 48,000\n"
    )
    audited_note_page = (
        "Notes to the Consolidated Financial Statements\n"
        "Summary of Business Segment Data (Dollars in millions)\n"
        "Years ended December 31,   2024   2023   2022\n"
        "Revenues:\n"
        "Aviation Systems           25,000 20,000 18,000\n"
        "Defense Systems            20,000 19,000 17,000\n"
        "Global Support             15,000 14,000 13,000\n"
        "Total revenues             60,000 53,000 48,000\n"
    )
    rev_cell = _synthetic_cell(cell_id="r1", doc=doc, metric="revenue", row_label="Total revenues", val="60000", period="FY2024")
    idx = _synthetic_index(
        doc_id=doc,
        issuer="Northstar Aero",
        fy=2024,
        cells=[rev_cell],
        pages_text={20: mda_page, 65: audited_note_page},
    )
    idx.get_layout_page_text = lambda d, p: idx.pages.get(d, p)  # type: ignore[method-assign]
    plan = compile_financial_question_plan(
        "Are there any product categories / service categories that represent more than 20% of Northstar Aero's revenue for FY2024?",
        issuer_context="Northstar Aero",
    )
    passages = _revenue_concentration(plan, idx, [doc])
    assert passages
    assert passages[0].page == 65, "Must prefer audited Financial Statement Note over MD&A summary"
    assert "Years ended December" not in passages[0].statement, "Date header must never be parsed as a segment row"
    assert "Aviation Systems" in passages[0].statement
    assert "Defense Systems" in passages[0].statement
    assert "Global Support" in passages[0].statement


def test_legal_proceedings_prioritizes_footnote_and_extracts_distinct_topics() -> None:
    from src.runtime.financial_note_readers import _legal_proceedings_enhanced

    doc = "MERIDIAN_HEALTH_2024_10K"
    mda_pg = (
        "Item 7. MD&A. The decrease in operating income was primarily driven by $4.2 billion of opioid litigation charges in 2024."
    )
    note_pg1 = (
        "Note 16. Commitments and Contingencies — Legal Proceedings. "
        "Usual and Customary Pricing Litigation: The Company is named as a defendant in a number of lawsuits alleging retail pharmacies overcharged for prescription drugs during 2022, 2023 and 2024. "
        "PBM Litigation and Investigations: The Company is facing multiple lawsuits brought by state Attorneys General and putative class actions alleging rebate arrangements inflated drug pricing."
    )
    note_pg2 = (
        "Controlled Substances Litigation, Audits and Subpoenas: In December 2024, the Company agreed to a formal settlement agreement with state Attorneys General to resolve substantially all opioid claims for $4.2 billion."
    )
    idx = _synthetic_index(
        doc_id=doc,
        issuer="Meridian Health",
        fy=2024,
        cells=[],
        pages_text={40: mda_pg, 140: note_pg1, 141: note_pg2},
    )
    plan = compile_financial_question_plan(
        "Has Meridian Health reported any materially important ongoing legal battles from 2024, 2023 and 2022?",
        issuer_context="Meridian Health",
    )
    passages = _legal_proceedings_enhanced(plan, idx, [doc])
    assert len(passages) == 3
    cited_pages = {p.page for p in passages}
    assert {140, 141}.issubset(cited_pages), "Must prioritize dedicated Legal Proceedings footnote pages"
    assert 40 not in cited_pages, "MD&A operating-income commentary must not displace footnote legal matters"
    combined = " ".join(p.statement for p in passages)
    assert "Usual and Customary" in combined
    assert "rebate arrangements" in combined
    assert "formal settlement agreement" in combined


def test_customer_concentration_captures_three_pages_and_cleans_heading() -> None:
    from src.runtime.financial_note_readers import _customer_concentration_enhanced

    doc = "NORTHSTAR_2024_10K"
    p1 = "Risks Related to Our Business and Operations We depend heavily on commercial airlines, subjecting us to unique risks."
    p2 = "We derive a substantial portion of our revenue from the U.S. government under defense contracts."
    p3 = "In 2024, 38% of our revenues were earned pursuant to U.S. government contracts."
    idx = _synthetic_index(
        doc_id=doc,
        issuer="Northstar Aero",
        fy=2024,
        cells=[],
        pages_text={6: p1, 9: p2, 12: p3},
    )
    plan = compile_financial_question_plan(
        "Who are the primary customers of Northstar Aero as of FY2024?",
        issuer_context="Northstar Aero",
    )
    passages = _customer_concentration_enhanced(plan, idx, [doc])
    assert {p.page for p in passages} == {6, 9, 12}
    assert "Risks Related to Our Business" not in " ".join(p.statement for p in passages)


def test_retail_fiscal_calendar_alignment_note_in_driver_and_component_readers() -> None:
    from src.runtime.financial_note_readers import (
        _expense_component_direction,
        _expense_driver_explanation,
    )

    doc = "ATLAS_RETAIL_2024Q4_EARNINGS"
    p0 = 'Atlas Retail announced results for the fifty-two-week period ("fiscal year") ended January 27, 2024 compared to the prior year.'
    p1 = (
        "For the Full Year of Fiscal 2023, as a percentage of net sales, SG&A expenses decreased to 22.4% compared to 23.1% in fiscal 2022, "
        "primarily due to lower marketing expenses and leverage of incentive compensation due to higher sales, partially offset by "
        "deleverage of store payroll and benefits due to wage investments."
    )
    p2 = (
        "Balance Sheet: Merchandise inventories, net at the end of the fourth quarter of fiscal 2023 totaled $1.8 billion compared to $1.6 billion. "
        "The $200 million increase was primarily due to the opening of 35 new stores and new brand launches."
    )
    idx = _synthetic_index(
        doc_id=doc,
        issuer="Atlas Retail",
        fy=2024,
        cells=[],
        pages_text={0: p0, 1: p1, 2: p2},
    )
    idx.inventory.records[doc].filing_form = "EARNINGS"
    idx.inventory.records[doc].reporting_end_date = date(2024, 1, 27)

    p_sga = compile_financial_question_plan("What drove the reduction in SG&A expense as a percent of net sales in FY2024?", issuer_context="Atlas Retail")
    res_sga = _expense_driver_explanation(p_sga, idx, [doc])
    assert res_sga and "12 months ended January 27, 2024" in res_sga[0].statement and "fiscal 2023" in res_sga[0].statement

    p_inv = compile_financial_question_plan("What drove the increase in Atlas Retail's merchandise inventories balance at end of FY2024?", issuer_context="Atlas Retail")
    res_inv = _expense_driver_explanation(p_inv, idx, [doc])
    assert res_inv and "opening of 35 new stores" in res_inv[0].statement and "12 months ended January 27, 2024" in res_inv[0].statement

    p_wages = compile_financial_question_plan("Did Atlas Retail's wages expense as a percent of net sales increase or decrease in FY2024?", issuer_context="Atlas Retail")
    res_wages = _expense_component_direction(p_wages, idx, [doc])
    assert res_wages and "increased" in res_wages[0].statement.lower() and "12 months ended January 27, 2024" in res_wages[0].statement

