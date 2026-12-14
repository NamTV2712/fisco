"""Synthetic controls for filing-specific verification paths. No benchmark inputs."""

from types import SimpleNamespace as NS
from datetime import date

import pytest

from scripts.verify_financial_readiness import integrity_errors, quality_gate
from src.decision.financial_question_plan import compile_financial_question_plan
from src.runtime.event_disclosures import _risk, _separation
from src.runtime.evidence_gated_llm_reader import (
    _transaction_excerpt,
    _unsupported_current_transaction,
)
from src.runtime.filing_passages import _extract, _named_acquisitions
from src.runtime.store_rollforward import closing_counts
from src.verification.citation_resolver import CitationResolver


@pytest.mark.parametrize(
    "question,operation",
    [
        ("What was the total inventory in FY2020?", "inventory_amount"),
        ("What drove sales growth in FY2017?", "revenue_drivers"),
        (
            "Which main products and services did the company offer in FY2018?",
            "product_portfolio",
        ),
        (
            "What was the total inventory turnover ratio for FY2020?",
            "inventory_turnover",
        ),
        (
            "What was the amount of inventories in FY2020 as a percent of total assets?",
            None,
        ),
    ],
)
def test_operation_routing(question, operation):
    plan = compile_financial_question_plan(question, issuer_context="Example")
    if operation:
        assert plan.operation == operation
    else:
        assert plan.operation != "inventory_amount"


def test_unequal_store_rollforward_fails_closed():
    assert closing_counts("10 3 (2) 11 9 1 - 10", True) == (11, 10)
    assert closing_counts("10 3 (2) 11 1 - 12", False) == (11, 12)
    assert closing_counts("10 3 (2) 11 9 1 - 12", True) is None
    assert closing_counts("10 3 2 15 9 1 - 10", True) is None
    assert closing_counts("10 - 10", False) is None


def test_repeated_cells_require_consistent_layout():
    raw = "Heading\n" + "\n".join(
        f"{name:10}{a:16}{b:16}{c:16}"
        for name, a, b, c in [
            ("Sales", 53, 53, 25),
            ("Costs", 42, 32, 28),
            ("Net", 11, 21, 12),
        ]
    )
    pages = NS(get=lambda *a: raw, pdf_sha256={"doc": "digest"})
    source = dict(
        document="doc",
        page=1,
        pdf_sha256="digest",
        table_cell_id="id",
        table_column=1,
        page_text_span=(8, 22),
        row_label="Sales",
        value="53",
    )
    result = CitationResolver.resolve(source, pages)
    assert result.reopened and result.resolved_span[0] == raw.rfind("53")
    assert not CitationResolver.resolve({**source, "table_column": 2}, pages).reopened
    assert not CitationResolver.resolve(
        {**source, "pdf_sha256": "different"}, pages
    ).reopened
    assert not CitationResolver.resolve({**source, "value": "3"}, pages).reopened
    raw = raw.split("\nCosts")[0]
    assert not CitationResolver.resolve(source, pages).reopened


def test_risk_calendar_and_bounds():
    rec = NS(fiscal_quarter=1, reporting_end_date=date(2020, 3, 31))
    question = "Did VaR decrease in the first fiscal quarter of 2020?"
    body = (
        "Total VaR Three months ended March 31, 2020 December 31, 2019 March 31, 2019 "
        "(in millions) Avg. Min Max Avg. Min Max Avg. Min Max Equity Total VaR "
        "$ 14 $ 12 $ 16 $ 16 $ 10 $ 17 $ 19 $ 18 $ 20"
    )
    assert "-5 million" in _risk(question, body, rec)[0][1]
    assert not _risk(question, body.replace("$ 14", "$ 21"), rec)
    assert not _risk(question.replace("first", "third"), body, rec)


def test_event_requires_date_and_subject():
    body = (
        "May 8, 2020 completed an exchange offer to finalize the separation of Example Inc. "
        "The company will now present its Grocery business financial results as discontinued operations, "
        "including a gain of approximately $3 billion in the second quarter of 2020."
    )
    question = "What gain resulted from the Grocery separation on May 8, 2020?"
    gain_pairs = _separation(question, body, 2020)
    assert gain_pairs
    assert "gain of approximately $3 billion" in gain_pairs[0][1]
    disc_pairs = _separation(
        "Which business will be treated as discontinued from May 8, 2020?", body, 2020
    )
    assert disc_pairs and "identified Grocery as discontinued" in disc_pairs[0][1]
    assert not _separation(question.replace("Grocery", "Petroleum"), body, 2020)
    assert not _separation(question.replace("8,", "9,"), body, 2020)
    assert not _separation(question + " cash proceeds", body, 2020)


def test_operating_margin_bridge_captures_sga_impact_and_goodwill_impairment():
    from src.runtime.financial_analysis import _drivers

    body = (
        "Operating Expenses: (Percent of net sales) 2021 2020 Change "
        "Cost of sales 54.0 % 52.0 % 2.0 % SG&A 25.0 20.0 5.0 "
        "Gain on business divestitures (6.0) — (6.0) Goodwill impairment expense 0.5 — 0.5 "
        "Operating income margin 18.5 % 20.0 % (1.5)% "
        "Cost of Sales: Cost of sales, measured as a percent of sales, increased in 2021 vs prior year. "
        "Increases were primarily due to higher freight costs. "
        "Selling, General and Administrative Expenses: SG&A, measured as a percent of sales, increased in 2021 vs prior year. "
        "SG&A was impacted by a $500 million litigation charge and restructuring expenses. "
        "Gain on Business Divestitures: In the second quarter of 2021, Example recorded a pre-tax gain of $1.5 billion on its divestiture. "
        "Goodwill Impairment Expense: Example recorded a goodwill impairment charge on exiting legacy manufacturing. Next section."
    )
    rec = NS(conflicts=(), fiscal_year_label=2021, filing_form="10-K", pdf_sha256="sha256:" + "a" * 64)
    index = NS(
        inventory={"d": rec},
        pages=NS(page_numbers=lambda doc: (0,), get=lambda doc, p: body),
    )
    passages = _drivers(index, "d", 2021, gross=False)
    rendered = "\n".join(p.statement for p in passages)
    assert "$500 million litigation charge" in rendered
    assert "goodwill impairment charge" in rendered
    assert "higher freight costs" in rendered


def test_named_deals_require_closed_note_and_exact_count():
    plan = NS(
        periods=(),
        filing_form_constraints=("10-K",),
        normalized_question="Which two major companies acquired were disclosed in the 10-K?",
    )
    pages = {
        0: "A. Acquisitions Northern Foods On June 1, 2018, we acquired Northern Foods, a retailer.",
        1: "South On December 1, 2019, we acquired all the remaining shares of South, a brewery. B. Sales",
    }
    rec = NS(filing_form="10-K", pdf_sha256="digest", conflicts=())
    index = NS(
        inventory={"d": rec},
        pages=NS(page_numbers=lambda doc: pages.keys(), get=lambda doc, p: pages[p]),
    )
    assert [p.page for p in _named_acquisitions(plan, index, ("d",))] == [0, 1]
    assert not _named_acquisitions(plan, index, ("d", "d"))
    pages[1] = pages[1].replace("of South", "of East")
    assert not _named_acquisitions(plan, index, ("d",))
    pages.pop(1)
    assert not _named_acquisitions(plan, index, ("d",))


def test_business_overview_cannot_cross_fiscal_year():
    plan = NS(operation="product_portfolio", periods=("FY2020",))
    rec = NS(fiscal_year_label=2020, filing_form="10-K")
    body = "Overview We are a company offering: • appliances and • repair services."
    assert list(_extract(plan, rec, body))[0][0] in body
    rec.fiscal_year_label = 2021
    assert not list(_extract(plan, rec, body))


def test_transaction_anchors_and_temporal_support():
    text = (
        "x" * 500
        + " Note 3. Acquisitions On May 7, 2018, we acquired Example. "
        + "y" * 400
    )
    assert "Note 3" in _transaction_excerpt("List acquisitions", text, 100, "fallback")
    assert _transaction_excerpt("Sales?", text, 100, "fallback") == "fallback"
    question = "Is the company spinning off a division?"
    claims = [
        NS(
            statement="Costs continued.",
            verbatim_quote="Expenses include separation costs.",
        )
    ]
    assert _unsupported_current_transaction(
        question, "There is an ongoing spin-off.", claims
    )
    assert not _unsupported_current_transaction(
        question, "No ongoing spin-off.", claims
    )
    claims[0].verbatim_quote = "The company plans to spin off the division."
    assert not _unsupported_current_transaction(
        question, "It is spinning off a division.", claims
    )


def test_readiness_cannot_trade_protected_pass_for_more_new_passes():
    protected = set(range(75))
    assert quality_gate(protected, set(range(100)), {})
    assert not quality_gate(protected, set(range(99)), {})
    assert not quality_gate(protected, set(range(1, 105)), {})
    assert not quality_gate(protected, set(range(105)), {4: ["unmeasured"]})


def test_integrity_walks_dag_regardless_of_export_order():
    row = dict(
        measurement="EXECUTED",
        answer="Result",
        sources=[
            dict(
                id="s",
                span_reopened=True,
                resolved_pdf_sha256="digest",
                resolved_raw_span=[1, 2],
            )
        ],
        verification=dict(
            claims=[dict(status="SUPPORTED", source_ids=["s"], calculation_id="b")]
        ),
        calculations=[
            dict(id="b", depends_on_calculation_ids=["a"]),
            dict(id="a", inputs=[{"source_id": "s"}]),
        ],
    )
    assert not integrity_errors(row)
    row["calculations"][1]["depends_on_calculation_ids"] = ["b"]
    assert "cyclic_dag" in integrity_errors(row)
    row["calculations"].pop()
    assert "missing_dag_input" in integrity_errors(row)
