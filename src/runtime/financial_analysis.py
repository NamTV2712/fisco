"""Combine measured margin movements and management's supporting disclosures."""

import re
from decimal import Decimal

from src.runtime.filing_passages import (
    Passage,
    find_dividend_policy_passage,
    propose_passages,
)
from src.runtime.financial_operation_engine import execute_financial_operation


def _drivers(index, doc, year, gross):
    rec = index.inventory.get(doc)
    if rec.conflicts or rec.fiscal_year_label != year or rec.filing_form != "10-K":
        return []
    drivers = {}
    for page in index.pages.page_numbers(doc):
        body = " ".join((index.pages.get(doc, page) or "").split())

        def add(key, match, description):
            quote = match[0].strip()
            if body.count(quote) == 1:
                drivers.setdefault(
                    key,
                    Passage(
                        doc,
                        page,
                        rec.pdf_sha256,
                        body,
                        quote,
                        description + f' "{quote}"',
                    ),
                )

        if gross:
            cost = re.search(
                r"cost of (?:products|goods) sold increased as a percent (?:of|to) sales driven by:"
                r".{1,480}?partially offset by .{1,160}?(?= (?-i:The) |\. )",
                body,
                re.I,
            )
            if cost:
                add(
                    "gross",
                    cost,
                    "The higher cost share reduced gross margin. Management identified these pressures and offsets.",
                )
            continue
        income = re.search(
            rf"Operating income for {year} was .{{1,145}}?for {year - 1}\. "
            r"The decrease in operating income was primarily driven by .{1,230}?\.(?= )",
            body,
            re.I,
        )
        if income:
            add(
                "income",
                income,
                "Management attributed the decline in operating income to the following.",
            )
        research = re.search(
            rf"research and development expenses of .{{1,80}}?in {year} increased .{{1,140}}?"
            rf"in {year - 1}\. The increase was primarily driven by .{{1,300}}?\.(?= )",
            body,
            re.I,
        )
        if research:
            add(
                "research",
                research,
                "Higher development spending also weighed on operating profit.",
            )
        bridge = re.search(
            rf"Percent of net sales\) {year} {year - 1} Change .{{1,650}}?"
            r"Operating income margin [\d.]+ % [\d.]+ % \([\d.]+\)%",
            body,
            re.I,
        )
        gain = re.search(
            rf"In the \w+ quarter of {year}, .{{1,85}}?recorded a pre-tax gain .{{1,230}}?\.(?= )",
            body,
            re.I,
        )
        if bridge and gain and "gain on" in bridge[0].lower():
            add(
                "bridge",
                bridge,
                "Cost increases reduced margin while lower expense shares and the gain offset them. "
                "The final column reports changes in percentage points, with gains shown as negative expenses.",
            )
            add("gain", gain, "The company identified the source of the offset.")
            for m in re.finditer(
                rf"(?:Cost of sales|SG&A), measured as a percent of sales, increased in {year} "
                r".{1,85}?\.(?: (?:Increases? (?:were|was)|(?:SG&A|Cost of sales) was impacted by) .{1,850}?\.(?= [A-Z]))",
                body,
                re.I,
            ):
                add(m[0].split(",")[0], m, "Management explained the cost increase.")
            impairment = re.search(
                r"Goodwill Impairment Expense:\s*(.{1,400}?\.(?= [A-Z]|$))",
                body,
                re.I,
            )
            if impairment:
                add(
                    "goodwill_impairment",
                    impairment,
                    "Management also disclosed a goodwill impairment charge.",
                )
    if gross:
        return list(drivers.values())
    if "bridge" in drivers and len(drivers) > 2 or "income" in drivers:
        return list(drivers.values())
    return []


def analyze(plan, index, docs):
    if plan.operation == "gross_margin_consistency":
        passages = propose_passages(plan, index, docs)
        if passages:
            return None, passages
    if plan.operation not in {"operating_margin_driver", "gross_margin_driver"}:
        res = execute_financial_operation(plan, index, docs)
        if res.succeeded and plan.operation == "common_dividends_paid":
            extras = find_dividend_policy_passage(plan, index, docs)
            return res, extras
        return res, []
    if (
        len(plan.periods) != 1
        or not re.fullmatch(r"FY\d{4}", plan.periods[0])
        or not re.search(
            r"what drove|drivers? of|why did", plan.normalized_question, re.I
        )
    ):
        return None, []
    year = int(plan.periods[0][-4:])
    gross = plan.operation == "gross_margin_driver"
    comparison = plan.model_copy(
        update={
            "operation": "gross_margin_change" if gross else "operating_margin_change",
            "operation_category": "comparison",
            "periods": (f"FY{year - 1}", f"FY{year}"),
        }
    )
    for doc in docs:
        result = execute_financial_operation(comparison, index, (doc,))
        if not result.succeeded or result.terminal_value >= Decimal(0):
            continue
        passages = _drivers(index, doc, year, gross)
        if passages:
            return result, passages
    return None, []
