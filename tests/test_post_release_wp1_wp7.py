"""Synthetic regression tests for Post-Release Accuracy Audit WP1-WP7."""

from __future__ import annotations

from decimal import Decimal
import re
from types import SimpleNamespace

import pytest

from src.decision.financial_question_plan import compile_financial_question_plan
from src.ledger.evidence_ledger import EvidenceLedger
from src.retrieval.comparative_tables import _cell, comparative_cells
from src.retrieval.financial_cell_index import FinancialCell, locate_row_spans
from src.runtime.financial_operation_engine import (
    CalculationNode,
    OperationExecutionResult,
    record_operation_to_ledger,
)
from src.verification.citation_resolver import (
    CitationResolver,
    canonical_fold,
    map_normalized_span_to_raw,
    map_raw_span_to_normalized,
    validate_normalized_span,
)


def _sha(ch: str = "a") -> str:
    return "sha256:" + (ch * 64)


class _SyntheticPages:
    def __init__(self, texts: dict[tuple[str, int], str], shas: dict[str, str] | None = None, cover: dict[tuple[str, int], str] | None = None):
        self._texts = texts
        self.pdf_sha256 = shas or {doc: _sha() for doc, _ in texts}
        self._cover = cover or {}

    def get(self, doc: str, page_0: int) -> str | None:
        return self._texts.get((doc, page_0))

    def page_numbers(self, doc: str) -> list[int]:
        return sorted(pg for d, pg in self._texts if d == doc)

    def cover_recovery(self, doc: str, page_0: int):
        if (doc, page_0) in self._cover:
            return SimpleNamespace(text=self._cover[(doc, page_0)], method="pdfium_cover_ocr", pdf_sha256=self.pdf_sha256[doc])
        return None

    def recover_page_text(self, doc: str, page_0: int):
        if (doc, page_0) in self._cover:
            return SimpleNamespace(text=self._cover[(doc, page_0)], method="pdfium_native_page", pdf_sha256=self.pdf_sha256[doc])
        return None


# ---------------------------------------------------------------------------
# WP1 — Citation-Coordinate Integrity
# ---------------------------------------------------------------------------


def test_wp1_raw_and_normalized_span_mapping_handles_irregular_whitespace_and_duplicates():
    # Irregular whitespace: leading spaces, tabs, CRLF, NBSP, repeated "1,250", negative "(473)"
    raw_page = (
        "   Note 12 - Segment Results\r\n"
        "\t  Three Months Ended March 31,   2022 and 2021\r\n"
        "   \u00a0(in millions)\t   2022\t   2021\r\n"
        "Alpha\t\t   $\u00a0 1,250    $   1,250\r\n"
        "Beta     \t   2,400        (473)\r\n"
        "Gamma\t   1,250        980   \r\n"
    )
    lines = raw_page.splitlines(keepends=True)
    rec = SimpleNamespace(pdf_sha256=_sha("b"), fiscal_quarter=1)

    # First "1,250" on Alpha (col 0) and second "1,250" on Alpha (col 1)
    cell_alpha_22 = _cell("SYN_DOC", rec, 5, lines, 3, 0, "Alpha", "revenue", "Q1 FY2022", "Segment Results", "Alpha", full_text=raw_page)
    cell_alpha_21 = _cell("SYN_DOC", rec, 5, lines, 3, 1, "Alpha", "revenue", "Q1 FY2021", "Segment Results", "Alpha", full_text=raw_page)
    cell_beta_neg = _cell("SYN_DOC", rec, 5, lines, 4, 1, "Beta", "revenue", "Q1 FY2021", "Segment Results", "Beta", full_text=raw_page)
    cell_gamma_22 = _cell("SYN_DOC", rec, 5, lines, 5, 0, "Gamma", "revenue", "Q1 FY2022", "Segment Results", "Gamma", full_text=raw_page)

    folded = canonical_fold(raw_page)
    assert cell_alpha_22.raw_span is not None and cell_alpha_22.normalized_span is not None
    assert cell_alpha_21.raw_span is not None and cell_alpha_21.normalized_span is not None
    assert cell_beta_neg.raw_span is not None and cell_beta_neg.normalized_span is not None
    assert cell_gamma_22.raw_span is not None and cell_gamma_22.normalized_span is not None

    # Duplicate values must map to DISTINCT offsets — never redirecting to the first occurrence
    assert cell_alpha_22.normalized_span != cell_alpha_21.normalized_span
    assert cell_alpha_22.normalized_span != cell_gamma_22.normalized_span
    assert cell_alpha_21.normalized_span != cell_gamma_22.normalized_span
    assert cell_alpha_22.normalized_span[1] < cell_alpha_21.normalized_span[0] < cell_gamma_22.normalized_span[0]

    for cell in (cell_alpha_22, cell_alpha_21, cell_beta_neg, cell_gamma_22):
        r0, r1 = cell.raw_span
        n0, n1 = cell.normalized_span
        assert raw_page[r0:r1] == cell.printed_value
        assert folded[n0:n1] == cell.printed_value
        assert map_normalized_span_to_raw(raw_page, (n0, n1)) == (r0, r1)
        assert validate_normalized_span(raw_page, (n0, n1), cell.printed_value, allow_substring=True)

    assert cell_beta_neg.decimal_value == Decimal("-473")


def test_wp1_ledger_export_rejects_raw_only_cell_and_resolver_rejects_corrupted_offsets():
    raw_page = "   \t  Revenue    \r\n   Alpha\t   1,250    1,250\r\n"
    pages = _SyntheticPages({("DOC_X", 2): raw_page}, {"DOC_X": _sha("c")})
    # Deliberately find raw span of second "1,250"
    raw_matches = list(re.finditer(r"1,250", raw_page))
    assert len(raw_matches) == 2
    second_raw = raw_matches[1].span()
    second_norm = map_raw_span_to_normalized(raw_page, second_raw)
    assert second_norm is not None
    assert second_raw != second_norm

    # Valid normalized span reopens to the SECOND occurrence specifically
    ok_res = CitationResolver.resolve(
        {
            "id": "ev_ok",
            "document": "DOC_X",
            "page": 3,
            "value": "1,250",
            "table_cell_id": "cell-2",
            "page_text_span": list(second_norm),
            "raw_text_span": list(second_raw),
        },
        pages,
    )
    assert ok_res.reopened is True
    assert ok_res.normalized_span_valid is True
    assert ok_res.resolved_span == second_raw
    assert ok_res.resolved_normalized_span == second_norm

    # Deliberately exporting RAW offsets as page_text_span MUST FAIL (no silent fallback)
    bad_raw_as_norm = CitationResolver.resolve(
        {
            "id": "ev_bad",
            "document": "DOC_X",
            "page": 3,
            "value": "1,250",
            "table_cell_id": "cell-2",
            "page_text_span": list(second_raw),
        },
        pages,
    )
    assert bad_raw_as_norm.reopened is False
    assert bad_raw_as_norm.normalized_span_valid is False
    assert "normalized_span_mismatch" in bad_raw_as_norm.match_method

    # record_operation_to_ledger refuses a cell missing normalized_span
    broken_cell = FinancialCell(
        cell_id="cell-broken",
        document_id="DOC_X",
        pdf_sha256=_sha("c"),
        page_0based=2,
        page_1based=3,
        table_title="Revenue",
        statement_family="income_statement",
        row_label="Alpha",
        canonical_metric="revenue",
        printed_value="1,250",
        decimal_value=Decimal("1250"),
        currency="USD",
        scale="millions",
        base_amount=Decimal("1250000000"),
        fiscal_period="FY2022",
        header_evidence="Revenue",
        row_index=1,
        column_index=1,
        raw_span=second_raw,
        normalized_span=None,
        raw_row_text="Alpha 1,250 1,250",
    )
    node = CalculationNode(
        node_id="n1",
        operation="lookup",
        formula="1250000000",
        value=Decimal("1250000000"),
        unit="USD",
        period="FY2022",
        depends_on_cells=("cell-broken",),
    )
    op = OperationExecutionResult(
        succeeded=True,
        operation="lookup",
        cells=(broken_cell,),
        nodes=(node,),
        terminal_node_id="n1",
        rendered_answer="Alpha revenue was $1,250 million [Source 1].",
    )
    plan = compile_financial_question_plan("What was Acme FY2022 revenue?", issuer_context="Acme")
    with pytest.raises(ValueError, match="without normalized_span"):
        record_operation_to_ledger(op, plan=plan, ledger=EvidenceLedger(request_id="req-1"), request_id="req-1")


def test_wp1_cover_recovery_and_locate_row_spans_remain_intact():
    pages = _SyntheticPages(
        {("COV_DOC", 0): ""},
        {"COV_DOC": _sha("d")},
        cover={("COV_DOC", 0): "Common Stock   JNJ   New York Stock Exchange"},
    )
    res = CitationResolver.resolve(
        {
            "id": "ev_cov",
            "document": "COV_DOC",
            "page": 1,
            "value": "Common Stock JNJ",
            "pdf_extraction": "pdfium_cover_ocr",
            "pdf_sha256": _sha("d"),
        },
        pages,
    )
    assert res.reopened is True
    assert res.normalized_span_valid is True
    assert "pdfium_cover_ocr" in res.match_method

    raw_stmt = "   Balance Sheet\r\n   Total   current\tliabilities    $ 2,213,556   $ 1,900,000\r\n"
    raw_span, norm_span = locate_row_spans(
        raw_stmt,
        "Total   current\tliabilities    $ 2,213,556   $ 1,900,000",
        "2,213,556",
    )
    assert raw_span is not None and norm_span is not None
    assert validate_normalized_span(raw_stmt, norm_span, "2,213,556", allow_substring=True)
    assert map_raw_span_to_normalized(raw_stmt, raw_span) == norm_span


# ---------------------------------------------------------------------------
# WP2 — Complete Multi-Block Segment Extraction & Unified Ranking
# ---------------------------------------------------------------------------


def _make_two_block_bank_page(*, block2_scale: str = "millions", omit_corporate: bool = False, dup_corporate: bool = False) -> str:
    b2_cols = (
        "                                          Corporate             Corporate             Total\n"
        f"As of or for the three months ended March 31,\n"
        f"(in {block2_scale}, except ratios)        2021      2020        2021      2020        2021      2020\n"
        "Total net revenue                    $    (25)  $    10     $    (25)  $    10     $   850   $   810\n"
    ) if dup_corporate else (
        "                                          Reconciliation (a)    Total\n"
        f"As of or for the three months ended March 31,\n"
        f"(in {block2_scale}, except ratios)        2021      2020        2021      2020\n"
        "Total net revenue                    $    (50)  $   (40)    $   825   $   790\n"
    ) if omit_corporate else (
        "                                          Corporate             Reconciliation (a)    Total\n"
        f"As of or for the three months ended March 31,\n"
        f"(in {block2_scale}, except ratios)        2021      2020        2021      2020        2021      2020\n"
        "Total net revenue                    $    (25)  $    10     $    (50)  $   (40)    $   825   $   790\n"
        "Net income/(loss)                    $    (15)  $     5     $      —   $     —     $   210   $   180\n"
    )
    return (
        "Note 18 - Business segments\n"
        "The Firm has three operating segments: Retail, Commercial Banking, and Markets. In addition, there is a Corporate segment.\n"
        "                                          Retail                Commercial Banking    Markets\n"
        "As of or for the three months ended March 31,\n"
        "(in millions, except ratios)              2021      2020        2021      2020        2021      2020\n"
        "Total net revenue                    $    420   $   400     $    170   $   160     $   310   $   260\n"
        "Net income/(loss)                    $    110   $    95     $     45   $    40     $    70   $    40\n"
        "ROE                                       24 %      44 %          14 %      23 %          15 %      23 %\n"
        + b2_cols
        + "\n"
        # Six-months YTD block on same page must NEVER contaminate three-months Q1 ranking
        "                                          Retail                Commercial Banking    Markets\n"
        "As of or for the six months ended June 30,\n"
        "(in millions, except ratios)              2021      2020        2021      2020        2021      2020\n"
        "Total net revenue                    $    999   $   900     $    400   $   380     $   700   $   600\n"
    )


def test_wp2_multiblock_bank_segments_include_corporate_and_exclude_reconciliation():
    from src.runtime.financial_operation_engine import execute_financial_operation
    from src.runtime.segment_comparison import DimensionCell, classify_dimension_kind, rank_dimension_candidates

    page_text = _make_two_block_bank_page()
    pages = _SyntheticPages({("BANK_Q1", 10): page_text}, {"BANK_Q1": _sha("e")})
    inv_rec = SimpleNamespace(
        conflicts=(),
        pdf_sha256=_sha("e"),
        fiscal_year_label=2021,
        fiscal_quarter=1,
        reporting_end_date=None,
    )
    fake_index = SimpleNamespace(inventory={"BANK_Q1": inv_rec}, pages=pages)

    # 1. Unrestricted lowest segment revenue -> Corporate (-25), noting Commercial Banking (170) for operating lines
    plan_min = compile_financial_question_plan(
        "Which of SyntheticBank's business segments had the lowest net revenue in 2021 Q1?",
        issuer_context="SyntheticBank",
    )
    res_min = execute_financial_operation(plan_min, fake_index, ("BANK_Q1",))
    assert res_min.succeeded is True
    assert res_min.winner == "Corporate"
    assert res_min.terminal_value == Decimal("-25000000")
    assert "Commercial Banking" in (res_min.interpretation or "")
    assert "Reconciliation" in (res_min.interpretation or "")
    # Verify all cells have valid normalized spans
    for cell in res_min.cells:
        assert cell.normalized_span is not None
        assert validate_normalized_span(page_text, cell.normalized_span, cell.printed_value, allow_substring=True)

    # 2. Operating segments only (excluding Corporate) -> Commercial Banking (170)
    plan_op_only = compile_financial_question_plan(
        "Which of SyntheticBank's business segments had the lowest net revenue in 2021 Q1, excluding Corporate?",
        issuer_context="SyntheticBank",
    )
    res_op = execute_financial_operation(plan_op_only, fake_index, ("BANK_Q1",))
    assert res_op.succeeded is True
    assert res_op.winner == "Commercial Banking"
    assert res_op.terminal_value == Decimal("170000000")

    # 3. Highest segment net income -> Retail (110) with Corporate (-15) included in universe and em-dash reconciliation handled
    plan_max = compile_financial_question_plan(
        "In 2021 Q1, which of SyntheticBank's business segments had the highest net income?",
        issuer_context="SyntheticBank",
    )
    res_max = execute_financial_operation(plan_max, fake_index, ("BANK_Q1",))
    assert res_max.succeeded is True
    assert res_max.winner == "Retail"
    assert res_max.terminal_value == Decimal("110000000")
    assert any(c.dimension == "Corporate" for c in res_max.cells)

    # 4. Similar names: Corporate Banking is business_line while Corporate is corporate_central
    assert classify_dimension_kind("Corporate Banking") == "business_line"
    assert classify_dimension_kind("Corporate") == "corporate_central"
    assert classify_dimension_kind("Reconciliation") == "elimination_reconciliation"
    assert classify_dimension_kind("Consolidated") == "consolidated_total"

    # 5. Explicitly requested reconciliation ranking -> Reconciliation (-50)
    dim_cells = [
        DimensionCell(label="Retail", dimension_kind="business_line", metric="revenue", period="Q1 FY2021", value=Decimal("420")),
        DimensionCell(label="Corporate", dimension_kind="corporate_central", metric="revenue", period="Q1 FY2021", value=Decimal("-25")),
        DimensionCell(label="Reconciliation", dimension_kind="elimination_reconciliation", metric="revenue", period="Q1 FY2021", value=Decimal("-50")),
        DimensionCell(label="Consolidated", dimension_kind="consolidated_total", metric="revenue", period="Q1 FY2021", value=Decimal("825")),
    ]
    rec_rank = rank_dimension_candidates(
        dim_cells,
        target_period="Q1 FY2021",
        target_metric="revenue",
        allowed_kinds=frozenset({"elimination_reconciliation"}),
        direction="min",
    )
    assert rec_rank.succeeded is True
    assert rec_rank.winners == ("Reconciliation",)
    assert rec_rank.winning_value == Decimal("-50")


def test_wp2_rejects_incomplete_reconciliation_mixed_scales_duplicates_and_handles_ties_and_negatives():
    from src.runtime.segment_comparison import DimensionCell, rank_dimension_candidates

    inv_rec = SimpleNamespace(conflicts=(), pdf_sha256=_sha("f"), fiscal_year_label=2021, fiscal_quarter=1, reporting_end_date=None)
    plan_min = compile_financial_question_plan(
        "Which of SyntheticBank's business segments had the lowest net revenue in 2021 Q1?",
        issuer_context="SyntheticBank",
    )

    # Missing Corporate -> components sum to 850 != Total 825 -> incomplete universe rejected!
    incomplete_pages = _SyntheticPages({("B_INC", 0): _make_two_block_bank_page(omit_corporate=True)}, {"B_INC": _sha("f")})
    assert comparative_cells(SimpleNamespace(inventory={"B_INC": inv_rec}, pages=incomplete_pages), ("B_INC",), plan_min) == []

    # Mixed scales across blocks -> rejected!
    mixed_pages = _SyntheticPages({("B_MIX", 0): _make_two_block_bank_page(block2_scale="thousands")}, {"B_MIX": _sha("f")})
    assert comparative_cells(SimpleNamespace(inventory={"B_MIX": inv_rec}, pages=mixed_pages), ("B_MIX",), plan_min) == []

    # Duplicate corporate label across columns -> rejected!
    dup_pages = _SyntheticPages({("B_DUP", 0): _make_two_block_bank_page(dup_corporate=True)}, {"B_DUP": _sha("f")})
    assert comparative_cells(SimpleNamespace(inventory={"B_DUP": inv_rec}, pages=dup_pages), ("B_DUP",), plan_min) == []

    # Tied maximum values & negative-only candidate sets
    tied = rank_dimension_candidates(
        [
            DimensionCell(label="Unit A", dimension_kind="business_line", metric="revenue", period="Q1 FY2021", value=Decimal("-10")),
            DimensionCell(label="Unit B", dimension_kind="business_line", metric="revenue", period="Q1 FY2021", value=Decimal("-10")),
            DimensionCell(label="Unit C", dimension_kind="business_line", metric="revenue", period="Q1 FY2021", value=Decimal("-45")),
        ],
        target_period="Q1 FY2021",
        target_metric="revenue",
        direction="max",
    )
    assert tied.succeeded is True
    assert tied.winners == ("Unit A", "Unit B")
    assert tied.winning_value == Decimal("-10")


# ---------------------------------------------------------------------------
# WP3 — Financial Metric Definitions & Ambiguous Interpretations
# ---------------------------------------------------------------------------


def test_wp3_1_best_category_discloses_both_revenue_and_comparable_sales_growth():
    from datetime import date
    from src.runtime.financial_operation_engine import execute_financial_operation

    p1 = (
        "11. Segments\n"
        "Reportable segment and product category revenue information was as follows ($ in millions):\n"
        "                                          Three Months Ended              Six Months Ended\n"
        "                                    July 29, 2023   July 30, 2022   July 29, 2023   July 30, 2022\n"
        "Revenue by product category\n"
        "  Domestic:\n"
        "    Electronics                         $     850       $     900       $   1,700       $   1,800\n"
        "    Entertainment                             130             100             250             200\n"
        "      Total Domestic revenue            $     980       $   1,000       $   1,950       $   2,000\n"
    )
    p2 = (
        "Domestic segment revenue mix percentages and comparable sales percentage changes by revenue category were as follows:\n"
        "                                        Revenue Mix                     Comparable Sales\n"
        "                                    Three Months Ended                 Three Months Ended\n"
        "                              July 29, 2023   July 30, 2022       July 29, 2023   July 30, 2022\n"
        "Electronics                         87 %            90 %              (5.0)%          (2.0)%\n"
        "Entertainment                       13 %            10 %              15.0 %          (1.0)%\n"
        " Total                             100 %           100 %              (2.4)%          (1.9)%\n"
    )
    p3 = (
        "Notable comparable sales changes by revenue category were as follows:\n"
        "Entertainment: The 15.0% comparable sales growth was driven primarily by interactive media.\n"
    )
    pages = _SyntheticPages({("RET_Q2", 10): p1, ("RET_Q2", 14): p2, ("RET_Q2", 15): p3}, {"RET_Q2": _sha("1")})
    inv_rec = SimpleNamespace(
        conflicts=(),
        pdf_sha256=_sha("1"),
        fiscal_year_label=2024,
        fiscal_quarter=2,
        reporting_end_date=date(2023, 7, 29),
    )
    fake_index = SimpleNamespace(inventory={"RET_Q2": inv_rec}, pages=pages)

    plan_ambig = compile_financial_question_plan(
        "Which SynthRetail product category performed the best (by top line) in the domestic (USA) Market during Q2 of FY2024?",
        issuer_context="SynthRetail",
    )
    assert plan_ambig.requested_measure == "ambiguous_top_line"
    assert "top_line_performance_level_vs_growth" in plan_ambig.ambiguity

    res = execute_financial_operation(plan_ambig, fake_index, ("RET_Q2",))
    assert res.succeeded is True
    assert "Electronics" in (res.rendered_answer or "")
    assert "Entertainment" in (res.rendered_answer or "")
    assert "+15.0%" in (res.rendered_answer or "")
    # WP4: adjacent-page driver narrative is stored with explicit physical page-16 provenance, not embedded unlinked
    assert len(res.narrative_evidence) == 1
    assert res.narrative_evidence[0].page_1based == 16
    assert "interactive media" in res.narrative_evidence[0].verbatim_quote
    assert len(res.nodes) == 2


def test_wp3_2_guidance_comparison_separates_adjusted_and_operational_series():
    from src.runtime.filing_passages import GuidanceRecord, compare_guidance_series

    hist = GuidanceRecord(
        metric="eps",
        adjusted=True,
        operational=False,
        currency_assumption="reported",
        historical_or_forecast="historical",
        guidance_low=None,
        guidance_high=None,
        guidance_midpoint=Decimal("10.00"),
        growth_low=None,
        growth_high=None,
        growth_midpoint=Decimal("6.0"),
        applicable_period="FY2022",
    )
    f_adj = GuidanceRecord(
        metric="eps",
        adjusted=True,
        operational=False,
        currency_assumption="stated_fx_assumption",
        historical_or_forecast="forecast",
        guidance_low=Decimal("10.50"),
        guidance_high=Decimal("10.90"),
        guidance_midpoint=Decimal("10.70"),
        growth_low=Decimal("5.0"),
        growth_high=Decimal("9.0"),
        growth_midpoint=Decimal("7.0"),
        applicable_period="FY2023",
    )
    f_op = GuidanceRecord(
        metric="eps",
        adjusted=True,
        operational=True,
        currency_assumption="constant_currency",
        historical_or_forecast="forecast",
        guidance_low=Decimal("10.40"),
        guidance_high=Decimal("10.60"),
        guidance_midpoint=Decimal("10.50"),
        growth_low=Decimal("4.0"),
        growth_high=Decimal("6.0"),
        growth_midpoint=Decimal("5.0"),
        applicable_period="FY2023",
    )

    comp = compare_guidance_series(hist, [f_op, f_adj], requested_operational=False)
    assert comp["matched"] is True
    assert comp["primary_forecast"] is f_adj
    assert comp["primary_accelerates"] is True
    assert comp["primary_delta_pp"] == Decimal("1.0")
    assert len(comp["alternatives"]) == 1
    assert comp["alternatives"][0]["record"] is f_op
    assert comp["alternatives"][0]["comparable"] is False
    assert comp["alternatives"][0]["accelerates"] is None
    assert comp["alternatives"][0]["delta_pp"] is None
    assert comp["alternatives"][0]["basis_differs_from_historical"] is True


def test_wp3_3_and_3_4_liquidation_assumptions_and_negative_interest_coverage():
    from datetime import date
    from src.runtime.filing_passages import _extract
    from src.runtime.financial_operation_engine import compute_signed_interest_coverage

    plan_liq = compile_financial_question_plan(
        "If SynthBank went bankrupted by the end of 2021 Q1 and liquidated all of its assets to pay its shareholders, how much could each shareholder get?",
        issuer_context="SynthBank",
    )
    assert plan_liq.requested_measure == "liquidation_value_per_share"
    rec = SimpleNamespace(fiscal_year_label=2021, fiscal_quarter=1, reporting_end_date=date(2021, 3, 31))
    body = "March 31, 2021 Common shares at period-end 100.0 Book value per share $ 50.00 Tangible book value per share $ 37.00"
    extracted = list(_extract(plan_liq, rec, body))
    assert len(extracted) == 1
    stmt = extracted[0][1]
    assert "$37.00" in stmt and "$50.00" in stmt
    assert "cannot be determined" in stmt.lower()
    assert stmt.index("$37.00") < stmt.index("$50.00")

    cov = compute_signed_interest_coverage(Decimal("-80"), Decimal("20"))
    assert cov.succeeded is True
    assert cov.terminal_value == Decimal("-4")
    assert cov.formatted_result == "-4.00x"
    assert "0x" in (cov.interpretation or "")
    assert "do not cover" in (cov.interpretation or "").lower()


# ---------------------------------------------------------------------------
# WP4 — Derived Disclosure Analytics with Calculation Provenance
# ---------------------------------------------------------------------------


def test_wp4_derived_disclosure_calculations_and_guards():
    from datetime import date
    from src.runtime.filing_passages import (
        Passage,
        _extract,
        aggregate_geographic_counts,
        compute_component_share,
        compute_percentage_point_spread,
        compute_signed_change,
        record_passages,
    )

    # 1. Restructuring concentration: Employee 72, assets 3, other 5, total 80 -> 90%
    share = compute_component_share(Decimal("72"), Decimal("80"), components=(Decimal("72"), Decimal("3"), Decimal("5")))
    assert share == Decimal("90")

    # 2. Missing/unreconciled subtotal -> rejected (None)
    assert compute_component_share(Decimal("72"), Decimal("80"), components=(Decimal("72"), Decimal("3"))) is None

    # 3. Negative amount movement: 200 -> 150 => -50 and -25%
    delta, pct = compute_signed_change(Decimal("200"), Decimal("150"))
    assert delta == Decimal("-50")
    assert pct == Decimal("-25")

    # 4. Zero denominator -> relative change undefined (None), no ZeroDivisionError
    z_delta, z_pct = compute_signed_change(Decimal("0"), Decimal("40"))
    assert z_delta == Decimal("40")
    assert z_pct is None

    # 5. Geographic aggregation: Domestic 80 + International 20 = 100
    assert aggregate_geographic_counts({"domestic": Decimal("80"), "international": Decimal("20")}) == Decimal("100")

    # 6. Percentage-point spread
    assert compute_percentage_point_spread(Decimal("3.0"), Decimal("-0.6")) == Decimal("3.6")

    # 7. End-to-end restructuring disclosure records DerivedCalculation in EvidenceLedger
    plan_rest = compile_financial_question_plan(
        "What is the nature & purpose of SynthCo's restructuring liability as of Q2 of FY2023 close?",
        issuer_context="SynthCo",
    )
    rec = SimpleNamespace(fiscal_year_label=2023, fiscal_quarter=2, reporting_end_date=date(2022, 12, 31))
    body = (
        "The Company's restructuring activities in the quarter were primarily related to European plant closures. "
        "An analysis of restructuring liability ($ in millions) Employee Costs Fixed Asset Related Costs Other Costs Total "
        "Liability balance at December 31, 2022 $ 72 $ 3 $ 5 $ 80 "
        "The Company expects the majority of the liability to be paid within twelve months."
    )
    extracted = list(_extract(plan_rest, rec, body))
    assert len(extracted) == 2
    assert len(extracted[0]) == 3  # includes DisclosureCalculation
    assert "90.0%" in extracted[0][1]
    passages = [
        Passage("SYN_10Q", 14, _sha("2"), body, extracted[0][0], extracted[0][1], extracted[0][2]),
        Passage("SYN_10Q", 14, _sha("2"), body, extracted[1][0], extracted[1][1]),
    ]
    ledger = EvidenceLedger(request_id="req-wp4")
    ans, ver, cids = record_passages(plan_rest, passages, ledger, "req-wp4")
    snap = ledger.snapshot()
    assert len(snap.calculations) == 1
    assert snap.calculations[0].operation == "component_share"
    assert snap.calculations[0].result == Decimal("90")
    assert "90.0%" in ans
    assert ver.disposition.value == "VERIFIED"


# ---------------------------------------------------------------------------
# WP5 — Typed Primary Conclusions & Presentation
# ---------------------------------------------------------------------------


def test_wp5_presentation_contracts_and_label_cleaning():
    from datetime import date
    from src.runtime.event_disclosures import _risk, _separation
    from src.runtime.financial_operation_engine import (
        clean_display_row_label,
        execute_financial_operation,
    )

    # 1. Transaction disclosure with $12M cash proceeds and $24M accounting gain -> ONLY $12M for cash-proceeds question
    body_sep = (
        "On August 30, 2023, the Company completed an exchange offer to finalize the separation of SpinCo, "
        "and will now present its Consumer Goods business financial results as discontinued operations, "
        "including a gain of approximately $24 million in the third quarter of 2023. "
        "Earlier, the Company secured $12 million in cash proceeds from the SpinCo debt offering and initial public offering."
    )
    cash_items = _separation(
        "What is the amount of the cash proceeds realized from the separation of SpinCo as of August 30, 2023?",
        body_sep,
        2023,
    )
    assert len(cash_items) == 1
    assert "$12 million" in cash_items[0][1]
    assert "$24 million" not in cash_items[0][1]

    # Gain question still returns the $24 million gain
    gain_items = _separation(
        "What was the accounting gain from the separation of SpinCo as of August 30, 2023?",
        body_sep,
        2023,
    )
    assert len(gain_items) == 1
    assert "$24 million" in gain_items[0][1]

    # 2. Directional risk decline (90 -> 70) produces explicit "Yes." and records calculation
    body_var = (
        "Total VaR Three months ended June 30, 2023 March 31, 2023 June 30, 2022 "
        "(in millions) Avg. Min Max Avg. Min Max Avg. Min Max "
        "Total VaR $ 70 $ 55 $ 85 $ 72 $ 60 $ 88 $ 90 $ 75 $ 110"
    )
    rec_var = SimpleNamespace(reporting_end_date=None, fiscal_quarter=2, fiscal_year_label=2023)
    var_items = _risk(
        "Looking at VaR, did risk in the second fiscal quarter of 2023 decrease compared to the same period in the prior year?",
        body_var,
        rec_var,
    )
    assert len(var_items) == 1
    assert var_items[0][1].startswith("Yes.")
    assert "$90 million" in var_items[0][1] and "$70 million" in var_items[0][1]
    assert "$20 million" in var_items[0][1]
    assert len(var_items[0][2]) == 1 and var_items[0][2][0].result == Decimal("-20")

    # 3. Clean display row labels strip truncated note fragments and unbalanced parens
    assert clean_display_row_label("Inventories (Notes", "net_inventory") == "Inventories"
    assert clean_display_row_label("Total net revenue (a)", "revenue") == "Total net revenue"
    assert clean_display_row_label("income", "operating_income") == "Operating income"
    assert clean_display_row_label("Cost of products sold (Note 3", "cost_of_revenue") == "Cost of products sold"

    # 4. Margin growth 4.1% -> 4.3% with 1 decimal place requested + inventory turnover natural unit + ranking winner first
    class _MiniCellIndex:
        def __init__(self, cells):
            self._cells = cells

        def lookup(self, metric, *, period=None, documents=(), statement_family=None, prefer_attributable=False):
            return [
                c
                for c in self._cells
                if c.canonical_metric == metric
                and (period is None or c.fiscal_period == period)
                and (statement_family is None or c.statement_family == statement_family)
            ]

    def _mk(cid, metric, period, val, fam, label):
        return FinancialCell(
            cell_id=cid,
            document_id="D1",
            pdf_sha256=_sha("9"),
            page_0based=1,
            page_1based=2,
            table_title=fam,
            statement_family=fam,
            row_label=label,
            canonical_metric=metric,
            printed_value=str(val),
            decimal_value=Decimal(str(val)),
            currency="USD",
            scale="millions",
            base_amount=Decimal(str(val)) * Decimal("1000000"),
            fiscal_period=period,
            header_evidence=period,
            row_index=1,
            column_index=0,
            raw_span=(0, 4),
            normalized_span=(0, 4),
            raw_row_text=f"{label} {val}",
        )

    idx_m = _MiniCellIndex([
        _mk("c1", "operating_income", "FY2018", 41, "income_statement", "income"),
        _mk("c2", "revenue", "FY2018", 1000, "income_statement", "Total revenues"),
        _mk("c3", "operating_income", "FY2019", 43, "income_statement", "income"),
        _mk("c4", "revenue", "FY2019", 1000, "income_statement", "Total revenues"),
        _mk("c5", "cost_of_revenue", "FY2022", 3246, "income_statement", "Cost of goods sold"),
        _mk("c6", "net_inventory", "FY2021", 950, "balance_sheet", "Inventories (Notes"),
        _mk("c7", "net_inventory", "FY2022", 1050, "balance_sheet", "Inventories (Notes"),
        _mk("c8", "operating_cash_flow", "FY2022", -100, "cash_flow_statement", "Operating cash flow"),
        _mk("c9", "investing_cash_flow", "FY2022", -250, "cash_flow_statement", "Investing cash flow"),
        _mk("c10", "financing_cash_flow", "FY2022", -500, "cash_flow_statement", "Financing cash flow"),
    ])

    plan_mc = compile_financial_question_plan(
        "What is the FY2018 - FY2019 change in operating income % margin for SynthCo? Round to one decimal place.",
        issuer_context="SynthCo",
    )
    res_mc = execute_financial_operation(plan_mc, idx_m, ("D1",))
    assert res_mc.succeeded and res_mc.formatted_result == "+0.2 percentage points"
    assert "Operating income (FY2018)" in (res_mc.rendered_answer or "")
    assert "4.1%" in (res_mc.rendered_answer or "") and "4.3%" in (res_mc.rendered_answer or "")

    plan_inv = compile_financial_question_plan(
        "What is SynthCo's FY2022 inventory turnover ratio? Round to two decimal places.",
        issuer_context="SynthCo",
    )
    res_inv = execute_financial_operation(plan_inv, idx_m, ("D1",))
    assert res_inv.succeeded and res_inv.formatted_result == "3.25"
    assert "3.25 times" in (res_inv.rendered_answer or "")
    assert "Inventories (Notes" not in (res_inv.rendered_answer or "")

    plan_cf = compile_financial_question_plan(
        "Among operations, investing, and financing activities, which brought in the most (or lost the least) cash flow for SynthCo in FY22?",
        issuer_context="SynthCo",
    )
    res_cf = execute_financial_operation(plan_cf, idx_m, ("D1",))
    assert res_cf.succeeded and res_cf.winner == "Operating activities"
    assert (res_cf.rendered_answer or "").startswith("Operating activities (operations) lost the least cash flow")
    assert "ranking is" not in (res_cf.rendered_answer or "")


# ---------------------------------------------------------------------------
# WP6 — Complementary Statement/Disclosure Evidence Coverage
# ---------------------------------------------------------------------------


def test_wp6_complementary_statement_note_pair_excludes_wrong_year_and_conflicts():
    from src.runtime.filing_passages import find_complementary_passages, propose_passages

    # Fictional filing containing:
    # - p.10: Consolidated Statement of Income with 2021 (no gain), 2020 (unrelated $500M gain), 2019 ($8,107M matching gain)
    # - p.20: Transaction Note describing 2019 $8.1B pre-tax gain
    # - p.30: Conflicting unaudited preliminary figure ($2,000M) on a separate page
    p_stmt = (
        "Consolidated Statements of Income SynthPharma Inc. Year Ended December 31, (MILLIONS) 2021 2020 2019 "
        "Revenues $ 50,000 $ 42,000 $ 40,000 "
        "(Gain) on completion of Joint Venture transaction — (500) (8,107) "
        "Net income $ 12,000 $ 8,000 $ 15,000"
    )
    p_note = (
        "Note 4. Divestitures. Upon closing of the Joint Venture transaction on July 31, 2019, "
        "we recognized a pre-tax gain of $8.1 billion in 2019 upon deconsolidation of the consumer business."
    )
    pages = _SyntheticPages({("PHARMA_10K", 10): p_stmt, ("PHARMA_10K", 20): p_note}, {"PHARMA_10K": _sha("6")})
    inv_rec = SimpleNamespace(conflicts=(), pdf_sha256=_sha("6"), filing_form="10-K", fiscal_year_label=2021, fiscal_quarter=None, reporting_end_date=None)
    fake_index = SimpleNamespace(inventory={"PHARMA_10K": inv_rec}, pages=pages)

    plan_evt = compile_financial_question_plan(
        "Were there any potential events that are not in SynthPharma's standard business operations that substantially increased net income in 2019?",
        issuer_context="SynthPharma",
    )
    passages = propose_passages(plan_evt, fake_index, ("PHARMA_10K",))
    # Must retrieve BOTH the transaction note (p.20) AND the matching 2019 income statement line (p.10)
    assert len(passages) == 2
    assert {p.page for p in passages} == {10, 20}
    assert any("8,107" in p.statement and "2019" in p.statement for p in passages)

    # Conflicting figure ($2,000M vs $8.1B) must NOT be silently merged!
    p_conflict = (
        "Consolidated Statements of Income SynthPharma Inc. Year Ended December 31, (MILLIONS) 2021 2020 2019 "
        "(Gain) on completion of Joint Venture transaction — (500) (2,000)"
    )
    conflict_pages = _SyntheticPages({("PHARMA_10K", 10): p_conflict, ("PHARMA_10K", 20): p_note}, {"PHARMA_10K": _sha("6")})
    conflict_index = SimpleNamespace(inventory={"PHARMA_10K": inv_rec}, pages=conflict_pages)
    conflict_extras = find_complementary_passages(plan_evt, conflict_index, "PHARMA_10K", inv_rec, [passages[0]])
    assert conflict_extras == []

    # Audited 10-K preferred over unaudited EARNINGS release for annual growth assessment
    p_10k_growth = "Results of Operations. In 2022, worldwide sales increased 1.3% to $94.9 billion compared to 2021."
    p_earn_growth = "2022 Full-Year reported sales growth of 1.3% to $94.9 Billion. 2022 Full-Year earnings per share (EPS) of $6.73 decreasing 13.8% and adjusted EPS of $10.15 increasing by 3.6%."
    g_pages = _SyntheticPages(
        {("CO_2022Q4_EARNINGS", 0): p_earn_growth, ("CO_2022_10K", 5): p_10k_growth},
        {"CO_2022Q4_EARNINGS": _sha("7"), "CO_2022_10K": _sha("8")},
    )
    g_inv = {
        "CO_2022Q4_EARNINGS": SimpleNamespace(conflicts=(), pdf_sha256=_sha("7"), filing_form="EARNINGS", fiscal_year_label=2022, fiscal_quarter=4, reporting_end_date=None),
        "CO_2022_10K": SimpleNamespace(conflicts=(), pdf_sha256=_sha("8"), filing_form="10-K", fiscal_year_label=2022, fiscal_quarter=None, reporting_end_date=None),
    }
    plan_g = compile_financial_question_plan(
        "Are SynthCo's FY2022 financials that of a high growth company?",
        issuer_context="SynthCo",
    )
    # Even when EARNINGS is passed first, audited 10-K wins!
    g_passages = propose_passages(plan_g, SimpleNamespace(inventory=g_inv, pages=g_pages), ("CO_2022Q4_EARNINGS", "CO_2022_10K"))
    assert len(g_passages) == 1
    assert g_passages[0].doc == "CO_2022_10K"
    assert "1.3%" in g_passages[0].statement
    assert "$94.9 billion" in g_passages[0].quote
    assert "$94." not in g_passages[0].quote.replace("$94.9", "")


# ---------------------------------------------------------------------------
# WP7 — Strengthened Verification & Release Readiness Gates
# ---------------------------------------------------------------------------


def test_wp7_integrity_gates_enforce_normalized_spans_ranking_universe_labels_and_provenance():
    from scripts.verify_financial_readiness import integrity_errors

    base_row = {
        "measurement": "EXECUTED",
        "status": "VERIFIED",
        "answer": "Corporate had the lowest net revenue at -$25 million [Source 1].",
        "sources": [
            {
                "id": "s1",
                "document": "DOC1",
                "page": 10,
                "page_text_span": [0, 4],
                "span_reopened": True,
                "normalized_span_valid": True,
                "resolved_pdf_sha256": _sha("a"),
                "pdf_sha256": _sha("a"),
                "resolved_raw_span": [0, 4],
            },
            {
                "id": "s2",
                "document": "DOC1",
                "page": 10,
                "page_text_span": [10, 14],
                "span_reopened": True,
                "normalized_span_valid": True,
                "resolved_pdf_sha256": _sha("a"),
                "pdf_sha256": _sha("a"),
                "resolved_raw_span": [10, 14],
            },
        ],
        "calculations": [
            {
                "id": "c1",
                "operation": "business_line_min_revenue",
                "formula": "min(Corporate=-25, Retail=420)",
                "unit": "USD",
                "depends_on_calculation_ids": [],
                "inputs": [{"source_id": "s1", "value": "-25"}, {"source_id": "s2", "value": "420"}],
            }
        ],
        "verification": {
            "disposition": "VERIFIED",
            "reason_codes": [],
            "claims": [
                {"id": "cl1", "status": "SUPPORTED", "source_ids": ["s1", "s2"], "calculation_id": "c1"}
            ],
        },
    }
    assert integrity_errors(base_row) == []

    # Gate 1: Invalid normalized span fails even if span_reopened were True
    bad_norm = {**base_row, "sources": [{**base_row["sources"][0], "normalized_span_valid": False}, base_row["sources"][1]]}
    assert "normalized_span_invalid" in integrity_errors(bad_norm)

    # Gate 2: Single-candidate segment ranking fails
    bad_rank = {
        **base_row,
        "calculations": [{**base_row["calculations"][0], "inputs": [{"source_id": "s1", "value": "-25"}]}],
    }
    assert "incomplete_ranking_universe" in integrity_errors(bad_rank)

    # Gate 5: Truncated malformed label fails
    bad_label = {**base_row, "answer": "Inventories (Notes (FY2022): 10,387 [Source 1]."}
    assert "malformed_row_label" in integrity_errors(bad_label)

    # Gate 6: Missing formula/unit fails
    bad_prov = {**base_row, "calculations": [{**base_row["calculations"][0], "formula": ""}]}
    assert "incomplete_calculation_provenance" in integrity_errors(bad_prov)






