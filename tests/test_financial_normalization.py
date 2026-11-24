from datetime import date
from decimal import Decimal

from src.decision.period_value_parser import extract_period_value_mentions, period_matches
from src.decision.requirement_extractor import EvidenceRequirementExtractor
from src.decision.statement_columns import parse_statement_columns, statement_period_kind, statement_report_date
from src.ingestion.period_identity import PeriodIdentity, PeriodKind, PeriodScope, YearBasis


def test_calendar_quarter_and_year_to_date_remain_distinct():
    fiscal = PeriodIdentity.from_label("Q2 FY2024", kind=PeriodKind.DURATION, end=date(2024, 3, 30))
    cumulative = PeriodIdentity.from_label("Q2 YTD FY2024", kind=PeriodKind.DURATION, end=date(2024, 3, 30))
    calendar = PeriodIdentity.from_label("CY2024", kind=PeriodKind.DURATION)
    assert fiscal.scope == PeriodScope.QUARTER
    assert cumulative.scope == PeriodScope.YEAR_TO_DATE
    assert calendar.year_basis == YearBasis.CALENDAR
    assert not period_matches(fiscal.label, cumulative.label)
    assert not period_matches("FY2024", calendar.label)
    extractor = EvidenceRequirementExtractor()
    assert extractor.extract("Apple's year-to-date revenue in Q2 FY2024?").periods == (cumulative.label,)
    assert not extractor.extract("Apple's six months ended in Q3 FY2024 revenue?").supported
    assert extractor.extract("Apple's calendar year 2024 revenue?").periods == (calendar.label,)


def test_claim_period_stays_quarterly_and_ungrouped_numbers_are_not_truncated():
    mentions = extract_period_value_mentions("Apple reported USD 90753000000 for Q2 FY2024.")
    assert len(mentions) == 1
    assert mentions[0].pair.period == "Q2 FY2024"
    assert Decimal(mentions[0].pair.numeric_value) == Decimal(90_753_000_000)
    value, = extract_period_value_mentions("Apple reported USD 2024 for FY2025.")
    assert (value.pair.numeric_value, value.pair.period) == ("2024", "FY2025")


def test_company_identifier_is_not_parsed_as_part_of_a_financial_claim():
    value, = extract_period_value_mentions("3M reported revenue of USD 8,325 million for Q2 FY2023.")
    assert (Decimal(value.pair.numeric_value), value.pair.scale, value.pair.period) == (Decimal(8325), "million", "Q2 FY2023")
    assert not extract_period_value_mentions("3M and product SKU 3P12")
    amount, = extract_period_value_mentions("The contract totaled USD 3M.")
    assert (amount.pair.numeric_value, amount.pair.currency, amount.pair.scale) == ("3", "USD", "million")


def test_multirow_quarter_columns_keep_ytd_negatives_missing_cells_and_footnotes():
    text = """Condensed Consolidated Statements of Income
    Three Months Ended September 30, Nine Months Ended September 30,
    (USD in thousands, except per share data) 2024 2023 2024 2023 Change
    Net sales $ 105 — $ 305 $ 291 4.8%
    Operating income (15) (20) -31 45(a) 20%
    """
    result = parse_statement_columns(text, form="10-Q", fiscal_year=2024, quarter=3)
    values = {(item.metric_id, item.period): item for item in result.values}
    assert not result.ambiguous_rows
    assert ("revenue", "Q3 FY2023") not in values
    assert values["revenue", "Q3 YTD FY2024"].column_index == 2
    assert values["revenue", "Q3 YTD FY2024"].base_amount == Decimal(305_000)
    assert values["operating_income", "Q3 FY2024"].base_amount == Decimal(-15_000)
    assert values["operating_income", "Q3 YTD FY2024"].base_amount == Decimal(-31_000)
    assert values["operating_income", "Q3 YTD FY2023"].raw_cell == "45(a)"


def test_row_with_a_collapsed_blank_remains_ambiguous():
    text = """Consolidated Statements of Income
    Years Ended December 31
    (USD in millions) 2024 2023 2022
    Revenue $ 109              $ 70
    """
    result = parse_statement_columns(text, form="10-K", fiscal_year=2024)
    assert result.recognized and not result.values
    assert result.ambiguous_rows[0].reason == "row_or_column_ownership_ambiguous"


def test_january_period_end_needs_a_fiscal_anchor():
    text = """Consolidated Statements of Income
    Fiscal Years Ended
    January 28, January 29,
    (USD in millions) 2023 2022
    Revenue $ 100 $ 90
    """
    ambiguous = parse_statement_columns(text, form="10-K", fiscal_year=2022)
    aligned = parse_statement_columns(
        text, form="10-K", fiscal_year=2022, confirmed_period_end=date(2023, 1, 28),
    )
    assert ambiguous.recognized and not ambiguous.values
    assert [(item.period, item.period_identity.end) for item in aligned.values] == [
        ("FY2022", date(2023, 1, 28)), ("FY2021", date(2022, 1, 29)),
    ]


def test_restated_header_and_percent_cells_preserve_their_own_units():
    text = """Consolidated Statements of Income
    Years Ended December 31
    (USD in millions, restated) 2024 2023
    Operating margin 16% 15%
    Net sales $ 900 $ 800
    """
    result = parse_statement_columns(text, form="10-K", fiscal_year=2024)
    assert len(result.values) == 4 and all(item.restated for item in result.values)
    margin = next(item for item in result.values if item.metric_id == "operating_margin")
    revenue = next(item for item in result.values if item.metric_id == "revenue")
    assert (margin.currency, margin.scale, margin.base_amount) == ("%", "units", Decimal(16))
    assert (revenue.currency, revenue.scale, revenue.base_amount) == ("USD", "millions", Decimal(900_000_000))


def test_incompatible_currency_marks_withhold_table_observations():
    text = """Consolidated Statements of Income
    Years Ended December 31
    (EUR in millions) 2024 2023
    Net sales $ 900 $ 800
    """
    result = parse_statement_columns(text, form="10-K", fiscal_year=2024)
    assert result.recognized and not result.values
    assert result.ambiguous_rows[0].reason == "period_or_unit_unresolved"


def test_january_statement_preserves_total_revenue_and_requires_matching_anchor():
    text = """Walmart Inc.
    Consolidated Statements of Income
    Fiscal Years Ended January 31,
    (Amounts in millions, except per share data) 2025 2024
    Revenues:
    Net sales $ 674,538 $ 642,637
    Membership and other income 6,447 5,488
    Total revenues 680,985 648,125
    Costs and expenses:
    Operating income 29,348 27,012
    """
    report_end = statement_report_date({"accession": "0000104169-25-000021", "report_date": "2025-01-31"})
    assert report_end == date(2025, 1, 31)
    assert statement_report_date({"report_date": "2025-01-31"}) is None
    assert statement_report_date({"accession": "0000104169-25-000021", "report_date": "2025-02-30"}) is None
    valid = parse_statement_columns(text, form="10-K", fiscal_year=2025, confirmed_period_end=report_end)
    assert [(item.period, item.amount) for item in valid.values if item.metric_id == "revenue"] == [
        ("FY2025", Decimal(680_985)), ("FY2024", Decimal(648_125)),
    ]
    for anchor in (None, date(2025, 1, 30)):
        invalid = parse_statement_columns(text, form="10-K", fiscal_year=2025, confirmed_period_end=anchor)
        assert invalid.recognized and not invalid.values


def test_abbreviated_months_preserve_exact_annual_dates():
    text = """NVIDIA Corporation and Subsidiaries
    Consolidated Statements of Income
    (In millions, except per share data)
    Year Ended
    Jan 26, 2025 Jan. 28, 2024 Jan 29, 2023
    Revenue $ 130,497 $ 60,922 $ 26,974
    """
    args = {"form": "10-K", "fiscal_year": 2025, "confirmed_period_end": date(2025, 1, 26)}
    result = parse_statement_columns(text, **args)
    assert [(value.amount, value.period_identity.end) for value in result.values] == [
        (Decimal(130_497), date(2025, 1, 26)),
        (Decimal(60_922), date(2024, 1, 28)),
        (Decimal(26_974), date(2023, 1, 29)),
    ]
    assert not parse_statement_columns(text.replace("Jan 26", "NotJan 26"), **args).values


def test_slash_date_statement_headers_use_unambiguous_us_calendar_dates():
    income = """LA-Z-BOY INCORPORATED
    CONSOLIDATED STATEMENT OF INCOME
    Fiscal Year Ended
    (52 weeks) (52 weeks) (52 weeks)
    (Amounts in thousands, except per share data) 4/25/2026 4/26/2025 4/27/2024
    Cost of sales $ 1,190,034 $ 1,182,789 $ 1,165,357
    Operating income 129,207 135,837 150,796
    """
    parsed_income = parse_statement_columns(income, form="10-K", fiscal_year=2026)
    values = {(item.metric_id, item.period): item.amount for item in parsed_income.values}
    assert values["cost_of_revenue", "FY2026"] == Decimal(1_190_034)
    assert values["operating_income", "FY2025"] == Decimal(135_837)

    balance = """LA-Z-BOY INCORPORATED
    CONSOLIDATED BALANCE SHEET
    (Amounts in thousands, except par value) 4/25/2026 4/26/2025
    Current assets
    Total current assets 773,914 805,688
    Property, plant and equipment, net 356,717 339,212
    Total assets $ 2,042,335 $ 1,922,162
    Current liabilities
    Accounts payable 101,875 95,984
    Total current liabilities 429,895 420,791
    Total liabilities 1,172,688 1,111,329
    """
    parsed_balance = parse_statement_columns(balance, form="10-K", fiscal_year=2026, exact_balance_sheet=True)
    balance_values = {(item.metric_id, item.period): item.amount for item in parsed_balance.values}
    assert balance_values["net_property_plant_equipment", "FY2026"] == Decimal(356_717)
    assert balance_values["accounts_payable", "FY2025"] == Decimal(95_984)

    ambiguous = balance.replace("4/25/2026 4/26/2025", "4/5/2026 4/6/2025")
    ambiguous_values = parse_statement_columns(
        ambiguous, form="10-K", fiscal_year=2026, exact_balance_sheet=True,
    ).values
    assert ambiguous_values and all(item.period_identity.end is None for item in ambiguous_values)


def test_separate_share_count_scale_keeps_dollars_and_quarter_columns():
    text = """Condensed Consolidated Statements of Operations (Unaudited)
    (In millions, except number of shares, which are reflected in thousands, and per-share amounts)
    Three Months Ended Nine Months Ended
    June 28, June 29, June 28, June 29,
    2025 2024 2025 2024
    Total net sales $ 94,036 $ 85,777 $ 313,695 $ 296,105
    """
    args = {"form": "10-Q", "fiscal_year": 2025, "quarter": 3, "confirmed_period_end": date(2025, 6, 28)}
    result = parse_statement_columns(text, **args)
    values = {value.period: value.base_amount for value in result.values}
    assert values == {"Q3 FY2025": Decimal(94_036_000_000), "Q3 FY2024": Decimal(85_777_000_000),
                      "Q3 YTD FY2025": Decimal(313_695_000_000), "Q3 YTD FY2024": Decimal(296_105_000_000)}
    assert not parse_statement_columns(text.replace("number of shares", "other financial data"), **args).values
    assert not parse_statement_columns(text, **{**args, "confirmed_period_end": date(2025, 6, 29)}).values


def test_verified_statement_rows_cover_costs_and_balance_sheet_operands():
    income = """Consolidated Statements of Income
    Years Ended December 31
    (USD in millions) 2024 2023
    Cost of goods sold $700 $600
    """
    cost = parse_statement_columns(income, form="10-K", fiscal_year=2024)
    assert [(row.metric_id, row.period, row.base_amount) for row in cost.values] == [
        ("cost_of_revenue", "FY2024", Decimal(700_000_000)),
        ("cost_of_revenue", "FY2023", Decimal(600_000_000)),
    ]

    balance = """Consolidated Balance Sheets
    As of December 31
    (USD in millions) 2024 2023
    Current assets:
    Cash and cash equivalents $100 $90
    Short-term investments 10 9
    Total current assets 150 140
    Property, plant and equipment, net 300 280
    Total assets 500 480
    LIABILITIES AND EQUITY
    Accounts payable 40 35
    Total current liabilities 100 90
    Total liabilities 200 190
    Total stockholders' equity 300 290
    """
    parsed = parse_statement_columns(balance, form="10-K", fiscal_year=2024, exact_balance_sheet=True)
    values = {(row.metric_id, row.period): row.base_amount for row in parsed.values}
    assert values["current_assets", "FY2024"] == Decimal(150_000_000)
    assert values["current_liabilities", "FY2024"] == Decimal(100_000_000)
    assert values["net_property_plant_equipment", "FY2024"] == Decimal(300_000_000)
    assert values["accounts_payable", "FY2024"] == Decimal(40_000_000)
    assert values["short_term_investments", "FY2024"] == Decimal(10_000_000)


def test_scoped_balance_sheet_accepts_stockholders_deficit_footer():
    balance = """AutoZone, Inc. Consolidated Balance Sheets
    August 29, August 30,
    (in thousands) 2026 2025
    Assets
    Current assets
    Cash and cash equivalents $326,115 $271,803
    Total current assets 9,106,134 8,341,379
    Total assets 21,630,510 19,355,324
    Liabilities
    Total liabilities 24,132,980 22,769,637
    Stockholders’ deficit (2,502,470) (3,414,313)
    Total liabilities and stockholders’ deficit $21,630,510 $19,355,324
    """
    parsed = parse_statement_columns(
        balance, form="10-K", fiscal_year=2026, exact_balance_sheet=True, scoped_balance_sheet=True,
    )
    values = {(item.metric_id, item.period): item.base_amount for item in parsed.values}
    assert values["cash_and_equivalents", "FY2026"] == Decimal(326_115_000)
    assert values["total_assets", "FY2026"] == Decimal(21_630_510_000)
    assert not parsed.ambiguous_rows


def test_percentage_change_is_treated_as_a_growth_operation():
    extractor = EvidenceRequirementExtractor.from_document_rows([{"company": "AutoZone, Inc.", "ticker": "AZO"}])
    requirements = extractor.extract(
        "What was the percentage change in AutoZone's net sales from FY2025 to FY2026?"
    )
    assert requirements.supported
    assert [item.operation for item in requirements.operations] == ["growth"]


def test_translated_net_profit_resolves_to_net_income():
    extractor = EvidenceRequirementExtractor.from_document_rows([{"company": "AutoZone, Inc.", "ticker": "AZO"}])
    requirements = extractor.extract(
        "What is AutoZone's consolidated net profit in FY2026? Please state the exact amount in USD."
    )
    assert requirements.supported
    assert [item.metric_id for item in requirements.metrics] == ["net_income"]


def test_translated_how_many_percent_change_is_a_growth_operation():
    extractor = EvidenceRequirementExtractor.from_document_rows([{"company": "AutoZone, Inc.", "ticker": "AZO"}])
    requirements = extractor.extract(
        "How many percent did AutoZone's net revenue change from FY2025 to FY2026?"
    )
    assert requirements.supported
    assert [item.metric_id for item in requirements.metrics] == ["revenue"]
    assert [item.operation for item in requirements.operations] == ["growth"]
    assert requirements.periods == ("FY2025", "FY2026")


def test_unmodeled_geographic_revenue_scope_is_not_a_consolidated_lookup():
    extractor = EvidenceRequirementExtractor.from_document_rows([{"company": "AutoZone, Inc.", "ticker": "AZO"}])
    questions = (
        "How much revenue did AutoZone report from European operations in FY2026?",
        "What is AutoZone's reported revenue FY2026 from its operations in Europe?",
        "For Pfizer, which geographic region had the biggest drop in Q22023 year over year revenues "
        "(on a percentage basis)?",
        "Which region had the largest year-over-year drop in Pfizer revenues for Q2 2023?",
        "How did Pfizer's revenue change across geographic regions in FY2023?",
    )
    for question in questions:
        requirements = extractor.extract(question)
        assert not requirements.supported
        assert "geographic_revenue_scope_not_supported" in requirements.unsupported_reasons


def test_known_ocr_splits_in_sec_statement_titles_preserve_physical_page_kind():
    assert statement_period_kind("3M Company and Subsidiaries\nConsolidated Statement of Incom e") == PeriodKind.DURATION
    assert statement_period_kind("3M Company and Subsidiaries\nConsolidated Balance Shee t") == PeriodKind.INSTANT
    assert statement_period_kind("3M Company and Subsidiaries\nConsolidated Statement of Cash Flow s") == PeriodKind.DURATION

    balance = """3M Company and Subsidiaries
    Consolidated Balance Shee t
    At December 31
    December 31, December 31,
    (Dollars in millions, except per share amount) 2018 2017
    Assets
    Current assets
    Cash and cash equivalents $ 2,853 $ 3,053
    Total current assets 13,709 14,277
    Property, plant and equipment 24,873 24,914
    Less: Accumulated depreciation (16,135) (16,048)
    Property, plant and equipment – net 8,738 8,866
    Other assets 1,345 1,395
    Total assets $ 36,500 $ 37,987
    Liabilities
    Accounts payable 2,266 1,945
    Total current liabilities 7,244 7,687
    Total liabilities $ 26,652 $ 26,365
    """
    parsed = parse_statement_columns(balance, form="10-K", fiscal_year=2018, exact_balance_sheet=True)
    values = {(item.metric_id, item.period): item.base_amount for item in parsed.values}
    assert values["net_property_plant_equipment", "FY2018"] == Decimal(8_738_000_000)
    assert values["accounts_payable", "FY2018"] == Decimal(2_266_000_000)


def test_financebench_financial_aliases_resolve_to_typed_requirements():
    extractor = EvidenceRequirementExtractor.from_document_rows([
        {"company": "3M", "ticker": "MMM"},
        {"company": "Microsoft Corporation", "ticker": "MSFT"},
        {"company": "Amcor", "ticker": "AMCR"},
        {"company": "MGM Resorts", "ticker": "MGM"},
    ])
    examples = {
        "What was 3M's net PPNE at year end FY2018?": "net_property_plant_equipment",
        "What was Microsoft's FY2016 COGS?": "cost_of_revenue",
        "What was Amcor's FY2020 net AR?": "current_net_accounts_receivable",
        "What was MGM's accounts payable at year end FY2018?": "accounts_payable",
    }
    for question, expected in examples.items():
        requirements = extractor.extract(question)
        assert requirements.supported, requirements.unsupported_reasons
        assert len(requirements.entities) == 1
        assert tuple(metric.metric_id for metric in requirements.metrics) == (expected,)
