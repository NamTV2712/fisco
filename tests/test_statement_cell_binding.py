"""WP3 tests: financial statement cell binding, synthetic adversarial layouts, and diagnostic controls."""

from __future__ import annotations

from datetime import date
from decimal import Decimal

from src.decision.statement_columns import parse_statement_columns
from src.retrieval.financial_cell_index import FinancialCellIndex


def test_synthetic_parenthesized_negatives_dot_leaders_wrapped_labels_and_footnotes():
    bs_text = """
ACME TECHNOLOGIES INC.
CONSOLIDATED BALANCE SHEETS
(In thousands, except per share amounts)
As of November 30,
2022    2021
ASSETS
Current assets:
Cash and cash equivalents (Notes 1 and 2) ......................... $ 1,250,000   $ 1,100,000
Marketable securities (Note 3) ....................................     450,000       320,000
Merchandise inventories ...........................................     890,500       780,250
Total current assets ..............................................   2,590,500     2,200,250
Total assets ...................................................... $ 6,100,000   $ 5,400,000
LIABILITIES AND STOCKHOLDERS' EQUITY
Current liabilities:
Accounts payable .................................................. $   410,000   $   390,000
Total current liabilities .........................................   1,520,000     1,410,000
"""
    bs = parse_statement_columns(
        bs_text, form="10-K", fiscal_year=2022, confirmed_period_end=date(2022, 11, 30), exact_balance_sheet=True
    )
    by_mp = {(v.metric_id, v.period): v for v in bs.values}
    assert by_mp[("cash_and_equivalents", "FY2022")].amount == Decimal("1250000")
    assert by_mp[("short_term_investments", "FY2022")].amount == Decimal("450000")
    assert by_mp[("net_inventory", "FY2022")].amount == Decimal("890500")
    assert by_mp[("current_assets", "FY2022")].amount == Decimal("2590500")
    assert by_mp[("current_liabilities", "FY2022")].amount == Decimal("1520000")
    assert by_mp[("accounts_payable", "FY2021")].amount == Decimal("390000")

    is_text = """
ACME TECHNOLOGIES INC.
CONSOLIDATED STATEMENTS OF INCOME
(Amounts in millions)
Fiscal Years Ended January 31,
2020    2019    2018
Net sales $ 400,000 390,000 380,000
Total revenues 405,000 395,000 385,000
Cost of sales 300,000 295,000 290,000
Operating
income 22,500 21,000 19,500
Consolidated net income 15,000 14,000 13,000
Consolidated net income attributable to Acme 14,500 13,500 12,500
"""
    inc = parse_statement_columns(
        is_text, form="10-K", fiscal_year=2020, confirmed_period_end=date(2020, 1, 31)
    )
    inc_mp = {(v.metric_id, v.period): v for v in inc.values}
    # Total revenues takes precedence over net sales
    assert inc_mp[("revenue", "FY2020")].amount == Decimal("405000")
    # Wrapped "Operating\nincome" row reconstructed
    assert inc_mp[("operating_income", "FY2020")].amount == Decimal("22500")
    assert inc_mp[("operating_income", "FY2018")].amount == Decimal("19500")
    # Consolidated vs shareholder-attributable net income kept distinct
    assert inc_mp[("net_income", "FY2020")].amount == Decimal("15000")
    assert inc_mp[("net_income_attributable", "FY2020")].amount == Decimal("14500")

    cf_text = """
ACME TECHNOLOGIES INC.
CONSOLIDATED STATEMENTS OF CASH FLOWS
(Amounts in millions)
Years Ended December 31,
2022    2021
Operating activities:
Depreciation and amortization $ 1,200 1,100
Net cash provided by operating activities 9,500 8,400
Investing activities:
Payments for property and equipment (2,100) (1,900)
Net cash used in investing activities (2,500) (2,100)
Financing activities:
Cash dividends paid (3,200) (3,000)
Net cash used in financing activities (4,100) (3,800)
"""
    cf = parse_statement_columns(cf_text, form="10-K", fiscal_year=2022, confirmed_period_end=date(2022, 12, 31))
    cf_mp = {(v.metric_id, v.period): v for v in cf.values}
    assert cf_mp[("operating_cash_flow", "FY2022")].amount == Decimal("9500")
    assert cf_mp[("capital_expenditures", "FY2022")].amount == Decimal("-2100")
    assert cf_mp[("dividends", "FY2022")].amount == Decimal("-3200")
    assert cf_mp[("investing_cash_flow", "FY2022")].amount == Decimal("-2500")
    assert cf_mp[("financing_cash_flow", "FY2022")].amount == Decimal("-4100")


def test_cash_flow_header_and_property_acquisitions_bind_to_the_correct_columns():
    table = """
Consolidated Statements of Cash Flows
Amounts in millions; fiscal years ended June 30 2026 2025 2024
Net earnings $ 750 650 520
TOTAL OPERATING ACTIVITIES 900 800 700
Investing activities
Purchases of investments (420) (380) (310)
Acquisition of property and equipment................... (130) (110) (90)
"""
    parsed = parse_statement_columns(table, form="10-K", fiscal_year=2026)
    amounts = {(v.metric_id, v.period): v.base_amount for v in parsed.values}
    assert amounts[("operating_cash_flow", "FY2026")] == Decimal("900000000")
    assert amounts[("capital_expenditures", "FY2026")] == Decimal("-130000000")
    assert amounts[("capital_expenditures", "FY2024")] == Decimal("-90000000")


def test_adversarial_missing_currency_and_reversed_columns_and_duplicate_labels():
    no_currency = """
CONSOLIDATED STATEMENTS OF INCOME
(In millions)
Years Ended December 31,
2022    2021
Total revenues 10,000 9,000
"""
    res = parse_statement_columns(no_currency, form="10-K", fiscal_year=2022, confirmed_period_end=date(2022, 12, 31))
    assert not res.values
    assert any(a.reason == "period_or_unit_unresolved" for a in res.ambiguous_rows)

    # Ascending balance sheet columns allowed on verified 10-K balance sheet
    asc_bs = """
CONSOLIDATED BALANCE SHEETS
(In millions)
As of December 31,
2021    2022
Total assets $ 5,000 $ 5,500
"""
    res_asc = parse_statement_columns(
        asc_bs, form="10-K", fiscal_year=2022, confirmed_period_end=date(2022, 12, 31), exact_balance_sheet=True
    )
    by_mp = {(v.metric_id, v.period): v.amount for v in res_asc.values}
    assert by_mp[("total_assets", "FY2021")] == Decimal("5000")
    assert by_mp[("total_assets", "FY2022")] == Decimal("5500")

    # Duplicate labels with different values -> rejected as ambiguous rather than silently picking wrong row
    dup_is = """
CONSOLIDATED STATEMENTS OF INCOME
(In millions)
Years Ended December 31,
2022    2021
Operating income $ 500 $ 400
Operating income $ 200 $ 150
Total revenues $ 2,000 $ 1,800
"""
    res_dup = parse_statement_columns(dup_is, form="10-K", fiscal_year=2022, confirmed_period_end=date(2022, 12, 31))
    metrics = {v.metric_id for v in res_dup.values}
    assert "revenue" in metrics
    assert "operating_income" not in metrics
    assert any(a.metric_id == "operating_income" and a.reason == "row_or_column_ownership_ambiguous" for a in res_dup.ambiguous_rows)


def test_wp3_diagnostic_control_filings_via_financial_cell_index(financebench_105_roster):
    from scripts import financebench_105 as fb105
    from src.evaluation.filing_dev import development_vectors
    from src.research.filing_inventory import FilingDocumentInventory
    from src.retrieval.pdf_page_cache import FrozenPdfPages

    roster = financebench_105_roster
    val_pages = FrozenPdfPages.from_run(fb105.VALIDATION / "pages.jsonl", fb105.VALIDATION)
    val_chunks, _ = development_vectors({q.issuer for q in roster if q.suite == fb105.VAL}, run=fb105.VALIDATION)
    val_inv = FilingDocumentInventory.build(val_pages, val_chunks)
    idx = FinancialCellIndex(val_pages, val_inv)

    def _get(doc: str, metric: str, period: str, *, family=None, prefer_attr=False):
        hits = idx.lookup(metric, period=period, documents=(doc,), statement_family=family, prefer_attributable=prefer_attr)
        assert hits, f"Missing cell {metric}@{period} in {doc} (family={family})"
        cell = hits[0]
        assert cell.raw_span is not None or cell.normalized_span is not None, f"Unreopenable cell {cell.cell_id}"
        return cell

    # 1. Adobe FY2015 pp59, 63
    c_adb15_cl = _get("ADOBE_2015_10K", "current_liabilities", "FY2015", family="balance_sheet")
    assert c_adb15_cl.decimal_value == Decimal("2213556") and c_adb15_cl.scale == "thousands"
    c_adb15_ocf = _get("ADOBE_2015_10K", "operating_cash_flow", "FY2015", family="cash_flow_statement")
    assert c_adb15_ocf.decimal_value == Decimal("1469502") and c_adb15_ocf.scale == "thousands"

    # 2. Adobe FY2017 pp57, 61
    c_adb17_cl = _get("ADOBE_2017_10K", "current_liabilities", "FY2017", family="balance_sheet")
    assert c_adb17_cl.decimal_value == Decimal("3527457") and c_adb17_cl.scale == "thousands"
    c_adb17_ocf = _get("ADOBE_2017_10K", "operating_cash_flow", "FY2017", family="cash_flow_statement")
    assert c_adb17_ocf.decimal_value == Decimal("2912853") and c_adb17_ocf.scale == "thousands"

    # 3. Best Buy FY2019 p52
    c_bby19_inv = _get("BESTBUY_2019_10K", "net_inventory", "FY2019", family="balance_sheet")
    assert c_bby19_inv.decimal_value == Decimal("5409") and c_bby19_inv.scale == "millions"

    # 4. AMD FY2015 pp56, 60
    c_amd15_rev = _get("AMD_2015_10K", "revenue", "FY2015", family="income_statement")
    c_amd15_da = _get("AMD_2015_10K", "depreciation_and_amortization", "FY2015", family="cash_flow_statement")
    assert c_amd15_rev.decimal_value > 0 and c_amd15_da.decimal_value > 0

    # 5. Johnson & Johnson FY2022 pp46, 47
    c_jnj_inv22 = _get("JOHNSON_JOHNSON_2022_10K", "net_inventory", "FY2022", family="balance_sheet")
    c_jnj_inv21 = _get("JOHNSON_JOHNSON_2022_10K", "net_inventory", "FY2021", family="balance_sheet")
    c_jnj_cogs = _get("JOHNSON_JOHNSON_2022_10K", "cost_of_revenue", "FY2022", family="income_statement")
    assert c_jnj_inv22.decimal_value == Decimal("12483")
    assert c_jnj_inv21.decimal_value == Decimal("10387")
    assert c_jnj_cogs.decimal_value == Decimal("31089")

    # 6. Coca-Cola FY2022 pp63, 66
    c_ko_ni = _get("COCACOLA_2022_10K", "net_income", "FY2022", family="income_statement", prefer_attr=True)
    c_ko_div = _get("COCACOLA_2022_10K", "dividends", "FY2022", family="cash_flow_statement")
    assert c_ko_ni.decimal_value > 0 and abs(c_ko_div.decimal_value) > 0

    # 7. Walmart FY2018 pp57, 59
    c_wmt18_cogs = _get("WALMART_2018_10K", "cost_of_revenue", "FY2018", family="income_statement")
    c_wmt18_inv18 = _get("WALMART_2018_10K", "net_inventory", "FY2018", family="balance_sheet")
    c_wmt18_inv17 = _get("WALMART_2018_10K", "net_inventory", "FY2017", family="balance_sheet")
    c_wmt18_ap18 = _get("WALMART_2018_10K", "accounts_payable", "FY2018", family="balance_sheet")
    c_wmt18_ap17 = _get("WALMART_2018_10K", "accounts_payable", "FY2017", family="balance_sheet")
    assert all(c.decimal_value > 0 for c in (c_wmt18_cogs, c_wmt18_inv18, c_wmt18_inv17, c_wmt18_ap18, c_wmt18_ap17))

    # 8. Walmart FY2019 p48 (wrapped operating income + total revenues)
    c_wmt19_oi19 = _get("WALMART_2019_10K", "operating_income", "FY2019", family="income_statement")
    c_wmt19_oi18 = _get("WALMART_2019_10K", "operating_income", "FY2018", family="income_statement")
    c_wmt19_rev19 = _get("WALMART_2019_10K", "revenue", "FY2019", family="income_statement")
    assert c_wmt19_oi19.decimal_value > 0 and c_wmt19_oi18.decimal_value > 0 and c_wmt19_rev19.decimal_value > 0

    # 9. Walmart FY2020 pp51, 56 (three years of OI, revenue, D&A)
    for fy in ("FY2020", "FY2019", "FY2018"):
        assert _get("WALMART_2020_10K", "operating_income", fy, family="income_statement").decimal_value > 0
        assert _get("WALMART_2020_10K", "revenue", fy, family="income_statement").decimal_value > 0
        assert _get("WALMART_2020_10K", "depreciation_and_amortization", fy, family="cash_flow_statement").decimal_value > 0
