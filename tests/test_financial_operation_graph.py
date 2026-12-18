"""WP4 tests: shared deterministic financial operation engine, DAG dependencies, and numerical controls."""

from __future__ import annotations

from datetime import date
from decimal import Decimal

from src.decision.financial_question_plan import PresentationContract, compile_financial_question_plan
from src.research.filing_inventory import FilingDocumentInventory
from src.retrieval.financial_cell_index import FinancialCell, FinancialCellIndex
from src.runtime.financial_operation_engine import (
    compute_remaining_expected_cost,
    compute_signed_interest_coverage,
    execute_financial_operation,
)


class _StubCellIndex:
    def __init__(self, cells: list[FinancialCell]):
        self._cells = cells

    def lookup(self, metric_id: str, *, period=None, documents=None, statement_family=None, prefer_attributable=False):
        alias_map = {
            "operating_cash_flow": ("operating_cash_flow",),
            "net_income": ("net_income_attributable", "net_income") if prefer_attributable else ("net_income", "net_income_attributable"),
        }
        names = alias_map.get(metric_id, (metric_id,))
        hits = []
        for c in self._cells:
            if c.canonical_metric not in names:
                continue
            if period is not None and c.fiscal_period != period:
                continue
            if documents is not None and c.document_id not in documents:
                continue
            if statement_family is not None and c.statement_family != statement_family:
                continue
            hits.append((names.index(c.canonical_metric), c))
        hits.sort(key=lambda x: x[0])
        return tuple(c for _, c in hits)


def _cell(doc, fam, metric, period, amount, *, currency="USD", scale="millions", page=10, row=1):
    mult = {"units": 1, "thousands": 1000, "millions": 1_000_000, "billions": 1_000_000_000}[scale]
    val = Decimal(str(amount))
    return FinancialCell(
        cell_id=f"cell-{doc}-{metric}-{period}-{row}",
        document_id=doc,
        page_0based=page - 1,
        page_1based=page,
        table_title=fam,
        statement_family=fam,
        row_label=metric,
        canonical_metric=metric,
        printed_value=str(amount),
        decimal_value=val,
        currency=currency,
        scale=scale,
        base_amount=val * Decimal(mult),
        fiscal_period=period,
        header_evidence=f"Header {period}",
        row_index=row,
        column_index=0,
        raw_span=(0, 10),
        normalized_span=(0, 10),
        raw_row_text=f"{metric} {amount}",
    )


def test_synthetic_mixed_scales_zero_denominator_currency_conflict_and_signed_operations():
    # 1. Mixed scales (thousands vs millions) normalize cleanly via base_amount
    idx = _StubCellIndex([
        _cell("DOC1", "cash_flow_statement", "operating_cash_flow", "FY2022", "1500000", scale="thousands"),
        _cell("DOC1", "balance_sheet", "current_liabilities", "FY2022", "2000", scale="millions"),
    ])
    plan = compile_financial_question_plan(
        "What is Acme Corp's FY2022 operating cash flow ratio? Round to two decimal places.",
        issuer_context="Acme Corp",
    )
    res = execute_financial_operation(plan, idx, ("DOC1",))  # type: ignore[arg-type]
    assert res.succeeded
    assert res.terminal_value == Decimal("0.75")
    assert res.formatted_result == "0.75"
    assert res.terminal_node_id is not None
    assert len(res.nodes[0].depends_on_cells) == 2
    assert "0.75" in (res.rendered_answer or "")

    # 2. Zero denominator fails cleanly
    idx_zero = _StubCellIndex([
        _cell("DOC1", "cash_flow_statement", "operating_cash_flow", "FY2022", "1000"),
        _cell("DOC1", "balance_sheet", "current_liabilities", "FY2022", "0"),
    ])
    res_zero = execute_financial_operation(plan, idx_zero, ("DOC1",))  # type: ignore[arg-type]
    assert not res_zero.succeeded
    assert "zero_denominator" in res_zero.failure_reasons

    # 3. Incompatible currencies rejected
    idx_curr = _StubCellIndex([
        _cell("DOC1", "cash_flow_statement", "operating_cash_flow", "FY2022", "1000", currency="EUR"),
        _cell("DOC1", "balance_sheet", "current_liabilities", "FY2022", "2000", currency="USD"),
    ])
    res_curr = execute_financial_operation(plan, idx_curr, ("DOC1",))  # type: ignore[arg-type]
    assert not res_curr.succeeded
    assert any("incompatible_currencies" in r for r in res_curr.failure_reasons)

    # 4. Signed negative interest coverage retains negative value, never silently zero
    neg_ic = compute_signed_interest_coverage(Decimal("-450"), Decimal("150"))
    assert neg_ic.succeeded
    assert neg_ic.terminal_value == Decimal("-3")
    assert neg_ic.formatted_result == "-3.00x"
    assert neg_ic.direction == "negative"
    assert "do not cover" in (neg_ic.interpretation or "")

    # 5. Remaining expected cost distinguishes estimated costs from future cash payments
    rem = compute_remaining_expected_cost(
        Decimal("700"), Decimal("90"), scale="millions", presentation=PresentationContract(decimal_places=0, scale="million", format_kind="amount")
    )
    assert rem.succeeded
    assert rem.terminal_value == Decimal("70")
    assert "$70 million" in (rem.formatted_result or "")
    assert "future cash payment" in (rem.interpretation or "")


def test_wp4_all_ten_independent_numerical_controls(financebench_105_roster):
    from scripts import financebench_105 as fb105
    from src.evaluation.filing_dev import development_vectors
    from src.retrieval.pdf_page_cache import FrozenPdfPages

    roster = financebench_105_roster
    val_pages = FrozenPdfPages.from_run(fb105.VALIDATION / "pages.jsonl", fb105.VALIDATION)
    val_chunks, _ = development_vectors({q.issuer for q in roster if q.suite == fb105.VAL}, run=fb105.VALIDATION)
    val_inv = FilingDocumentInventory.build(val_pages, val_chunks)
    cell_idx = FinancialCellIndex(val_pages, val_inv)

    def _run(question: str, issuer: str, doc: str):
        plan = compile_financial_question_plan(question, issuer_context=issuer)
        res = execute_financial_operation(plan, cell_idx, (doc,))
        assert res.succeeded, f"Failed {question} on {doc}: {res.failure_reasons}"
        assert res.rendered_answer and res.formatted_result in res.rendered_answer
        return res

    # 1. Adobe FY2015 operating cash flow ratio -> 0.66
    r1 = _run("What is Adobe's FY2015 operating cash flow ratio? Round to two decimal places.", "Adobe", "ADOBE_2015_10K")
    assert r1.formatted_result == "0.66"

    # 2. Adobe FY2017 operating cash flow ratio -> 0.83
    r2 = _run("What is Adobe's FY2017 operating cash flow ratio? Round to two decimal places.", "Adobe", "ADOBE_2017_10K")
    assert r2.formatted_result == "0.83"

    # 3. AMD FY2015 D&A margin -> 4.18% (or 4.2% at 1 decimal)
    r3 = _run("What is AMD's FY2015 D&A % margin? Round to two decimal places.", "AMD", "AMD_2015_10K")
    assert r3.formatted_result == "4.18%"

    # 4. Best Buy 3-year average net margin (FY2015-FY2017) -> 2.8% (2.8141%)
    r4 = _run("What is Best Buy's 3-year average net profit margin from FY2015 to FY2017? Round to one decimal place.", "Best Buy", "BESTBUY_2017_10K")
    assert r4.formatted_result == "2.8%"

    # 5. Coca-Cola FY2022 dividend payout ratio -> 0.80 (0.7982)
    r5 = _run("What is Coca-Cola's FY2022 dividend payout ratio? Round to two decimal places.", "Coca-Cola", "COCACOLA_2022_10K")
    assert r5.formatted_result == "0.80"

    # 6. Kraft Heinz FY2019 inventory turnover -> 6.25
    r6 = _run("What is Kraft Heinz's FY2019 inventory turnover? Round to two decimal places.", "Kraft Heinz", "KRAFTHEINZ_2019_10K")
    assert r6.formatted_result == "6.25"

    # 7. Johnson & Johnson FY2022 inventory turnover -> 2.72
    r7 = _run("What is Johnson & Johnson's FY2022 inventory turnover? Round to two decimal places.", "Johnson & Johnson", "JOHNSON_JOHNSON_2022_10K")
    assert r7.formatted_result == "2.72"

    # 8. Walmart FY2018 DPO -> 42.69 days
    r8 = _run("What is Walmart's FY2018 DPO? Round to two decimal places.", "Walmart", "WALMART_2018_10K")
    assert r8.formatted_result == "42.69 days"

    # 9. Walmart operating margin change FY2018->FY2019 -> +0.18 percentage points (+0.1838 pp)
    r9 = _run("By how many percentage points did Walmart's operating margin change from FY2018 to FY2019? Round to two decimal places.", "Walmart", "WALMART_2019_10K")
    assert r9.formatted_result == "+0.18 percentage points"

    # 10. Walmart 3-year average EBITDA margin FY2018-FY2020 -> 6.2% (6.1852%)
    r10 = _run("What is Walmart's 3-year average unadjusted EBITDA margin from FY2018 to FY2020? Round to one decimal place.", "Walmart", "WALMART_2020_10K")
    assert r10.formatted_result == "6.2%"
