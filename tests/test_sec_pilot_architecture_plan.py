"""Regression & negative tests for the FiSco SEC Pilot Architecture & Quality Plan (Milestones 1–5)."""

from __future__ import annotations

import io
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import openpyxl
import pytest

from scripts.evaluate_m14_auto import grade
from scripts.run_llamaindex_benchmark import (
    BenchmarkPrediction,
    paired_issuer_cluster_bootstrap,
    score_prediction,
)
from src.ingestion.sec_client import EdgarClientError, IssuerMatch, IssuerResolution
from src.runtime.chart_spec import build_declarative_chart_spec
from src.runtime.comparison_service import InMemoryComparisonStore, execute_on_demand_comparison
from src.runtime.forecasting import (
    QuarterRevenuePoint,
    _compute_yoy_series,
    evaluate_rolling_forecasts,
)
from src.runtime.formula_registry import (
    FORMULA_REGISTRY_VERSION,
    evaluate_derived_metric,
)
from src.runtime.live_sec import LiveSecService
from src.runtime.margin_bridge import verify_proposed_margin_drivers
from src.runtime.market_provider import SecEdgarProvider
from src.runtime.peer_grid_export import export_peer_grid_xlsx
from src.runtime.scenarios import build_peer_trend_series
from src.runtime.sec_fact_engine import ResolvedCell, cross_entity_comparability_by_column


CACHE_M14 = Path(".local/filingscope/m14-sec")


def _cell(
    *,
    cell_id: str,
    ticker: str,
    cik: str,
    metric_id: str,
    fiscal_period: str,
    value: str,
    unit: str,
    period_start: str | None = "2025-01-01",
    period_end: str = "2025-03-31",
    duration_days: int | None = 90,
    formula_variant: str | None = None,
    source_ids: list[str] | None = None,
) -> dict:
    return {
        "cell_id": cell_id,
        "issuer_query": ticker,
        "cik": cik,
        "ticker": ticker,
        "company": f"{ticker} Corp",
        "metric_id": metric_id,
        "fiscal_period": fiscal_period,
        "status": "verified",
        "reason": None,
        "value": value,
        "display_value": value,
        "unit": unit,
        "period_start": period_start,
        "period_end": period_end,
        "duration_days": duration_days,
        "derived": formula_variant is not None,
        "derivation_method": formula_variant,
        "formula_version": FORMULA_REGISTRY_VERSION if formula_variant else None,
        "formula_variant": formula_variant,
        "source_ids": source_ids or [f"src_{cell_id}"],
        "comparability_flags": [],
        "revision_info": {"revision_kind": "ORIGINAL", "revision_policy": "latest_known_by_cutoff"},
    }


# ---------------------------------------------------------------------------
# Milestone 1: Formula parity, planner fallback, verifier hardening, eval bug
# ---------------------------------------------------------------------------


def test_unhandled_derived_metric_returns_unsupported_never_yoy_growth():
    cell = evaluate_derived_metric(
        metric_id="return_on_invested_capital",
        requested_period="Q2 FY2025",
        cell_id="c1",
        issuer_query="AAPL",
        cik="0000320193",
        ticker="AAPL",
        company="Apple Inc.",
        resolve_operand=lambda *_a: pytest.fail("Should not resolve operands for unhandled formula"),
    )
    assert cell.status == "unsupported"
    assert cell.reason == "formula_not_implemented"
    assert cell.value is None


def test_incompatible_quick_ratio_variants_suppress_comparison():
    c1 = ResolvedCell(
        cell_id="c1", issuer_query="AAA", cik="0000000001", ticker="AAA", company="AAA Inc.",
        metric_id="quick_ratio", fiscal_period="Q2 FY2025", status="verified", reason=None,
        value=Decimal("1.20"), display_value="1.20x", unit="ratio",
        period_start=None, period_end="2025-03-31", duration_days=None,
        derived=True, formula_version=FORMULA_REGISTRY_VERSION,
        formula_variant="current_assets_minus_inventory_over_current_liabilities",
    )
    c2 = ResolvedCell(
        cell_id="c2", issuer_query="BBB", cik="0000000002", ticker="BBB", company="BBB Inc.",
        metric_id="quick_ratio", fiscal_period="Q2 FY2025", status="verified", reason=None,
        value=Decimal("0.95"), display_value="0.95x", unit="ratio",
        period_start=None, period_end="2025-03-31", duration_days=None,
        derived=True, formula_version=FORMULA_REGISTRY_VERSION,
        formula_variant="cash_plus_sti_plus_ar_over_current_liabilities",
    )
    by_col, flags, suppressed = cross_entity_comparability_by_column([c1, c2])
    assert suppressed is True
    assert "incompatible_formula_variants" in flags
    assert by_col["quick_ratio:Q2 FY2025"]["ranking_suppressed"] is True


def test_margin_bridge_rejects_reversed_direction_and_unrelated_topic():
    from src.ingestion.sec_mda_indexer import FilingEvidenceUnit
    from src.runtime.margin_bridge import MarginBridgeRequest

    unit = FilingEvidenceUnit(
        unit_id="u1",
        unit_type="narrative",
        accession="0000320193-25-000001",
        form="10-Q",
        filing_date="2025-05-02",
        report_date="2025-03-29",
        official_url="https://www.sec.gov/Archives/edgar/data/320193/000032019325000001/aapl.htm",
        content_sha256="sha256:" + "0" * 64,
        part="Part I",
        item="Item 2",
        section_path="Item 2 > MD&A > Gross Margin",
        heading_hierarchy=("Part I", "Item 2", "Gross Margin"),
        period_scope="three_months",
        is_mda=True,
        is_risk_factor=False,
        text="Gross margin decreased primarily due to higher product material costs and foreign exchange headwinds.",
    )
    req = MarginBridgeRequest(
        issuer="AAPL",
        metric_id="gross_margin",
        segment_scope="consolidated",
        period_scope="three_months",
        reporting_basis="GAAP",
        period_label="Q2 FY2025",
        language="en",
    )
    # 1. Reversed direction: span says "decreased" / "headwinds", driver claims "favorable"
    ok_rev, rej_rev, _ = verify_proposed_margin_drivers(
        [
            {
                "driver": "Product material costs",
                "direction": "favorable",
                "quoted_span": "Gross margin decreased primarily due to higher product material costs",
                "unit_id": "u1",
            }
        ],
        units_by_id={"u1": unit},
        request=req,
    )
    assert ok_rev == []
    assert any(r["reason"] == "span_direction_contradiction" for r in rej_rev)

    # 2. Unrelated driver topic: span mentions material costs, driver claims "Cloud subscription pricing"
    ok_top, rej_top, _ = verify_proposed_margin_drivers(
        [
            {
                "driver": "Cloud subscription pricing",
                "direction": "unfavorable",
                "quoted_span": "Gross margin decreased primarily due to higher product material costs",
                "unit_id": "u1",
            }
        ],
        units_by_id={"u1": unit},
        request=req,
    )
    assert ok_top == []
    assert any(r["reason"] == "driver_topic_not_in_span" for r in rej_top)


def test_evaluate_m14_auto_counts_wrong_citation_as_incorrect_verified_release():
    predictions = {
        "suite_sha256": "sha256:test",
        "tasks": [
            {
                "id": "t1",
                "category": "period_specific",
                "cluster": "0000320193",
                "arms": {
                    "lexical": {
                        "status": "VERIFIED",
                        "cells": [
                            {
                                "cik": "0000320193",
                                "metric_id": "revenue",
                                "fiscal_period": "Q2 FY2025",
                                "status": "verified",
                                "value": "100",
                                "unit": "USD",
                                "period_start": "2025-01-01",
                                "period_end": "2025-03-31",
                                "source_ids": ["s1"],
                            }
                        ],
                        "sources": [{"id": "s1", "accession": "0000320193-24-999999"}],
                    }
                },
            }
        ],
        "bilingual_intents": [],
        "bilingual_agreement": {"pairs": 0, "matched": 0},
    }
    gold = {
        "suite_sha256": "sha256:test",
        "filing_sha256": {},
        "references": {
            "t1": {
                "kind": "cells",
                "cutoff": "2025-12-31",
                "cells": [
                    {
                        "cik": "0000320193",
                        "metric_id": "revenue",
                        "period": "Q2 FY2025",
                        "value": "100",
                        "unit": "USD",
                        "start": "2025-01-01",
                        "end": "2025-03-31",
                        "operands": [{"accession": "0000320193-25-000001"}],
                    }
                ],
            }
        },
    }
    report = grade(predictions, gold, refs={})
    grp = report["scores"]["period_specific:lexical"]
    assert grp["number_or_expected_withholding_match"] == 1
    assert grp["number_and_source_match"] == 0
    assert grp["incorrect_verified_release"] == 1


@pytest.mark.skipif(not (CACHE_M14 / "cache").is_dir(), reason="Requires local M14 offline SEC cache")
def test_chat_grid_chart_excel_four_surface_parity_fcf_and_quick_ratio():
    svc = LiveSecService(root=CACHE_M14, client=None)
    cutoff = "2025-12-31"
    grid = svc.build_peer_grid(
        ["AAPL"],
        kpis=("free_cash_flow", "quick_ratio"),
        knowledge_as_of=cutoff,
        display_quarters=4,
    )
    for metric, q_text in [
        ("free_cash_flow", "What was Apple's free cash flow in Q2 FY2025?"),
        ("quick_ratio", "What was Apple's quick ratio in Q2 FY2025?"),
    ]:
        chat = svc.answer_live_question(q_text, knowledge_as_of=cutoff)
        assert chat["status"] == "VERIFIED"
        chat_cell = chat["cells"][0]
        grid_cell = next(
            c for c in grid["cells"]
            if c["metric_id"] == metric and c["fiscal_period"] == "Q2 FY2025" and c["status"] == "verified"
        )
        assert Decimal(chat_cell["value"]) == Decimal(grid_cell["value"])
        assert chat_cell["formula_version"] == grid_cell["formula_version"]
        assert chat_cell["formula_version"]
        assert chat_cell["formula_variant"] == grid_cell["formula_variant"]

        # Chart spec why_this_number matches the exact same cell_id & formula metadata
        why = grid["chart_spec"]["why_this_number"][grid_cell["cell_id"]]
        assert Decimal(why["value"]) == Decimal(grid_cell["value"])
        assert why["formula_variant"] == grid_cell["formula_variant"]
        assert len(why["operands"]) >= 2

    # Excel export compiles live formulas AND carries Formula Version, Variant & Snapshot Revision
    xlsx_bytes = export_peer_grid_xlsx(grid)
    wb = openpyxl.load_workbook(io.BytesIO(xlsx_bytes), data_only=False)
    ws = wb["Peer Grid"]
    headers = [c.value for c in ws[1]]
    assert "Formula Version" in headers
    assert "Formula Variant" in headers
    assert "Snapshot Revision" in headers
    v_idx = headers.index("Formula Version")
    f_idx = headers.index("Excel Formula")
    verified_rows = [row for row in ws.iter_rows(min_row=2, values_only=True) if row[headers.index("Status")] == "verified"]
    assert verified_rows
    assert any(bool(r[v_idx]) and str(r[f_idx] or "").startswith("=") for r in verified_rows)


# ---------------------------------------------------------------------------
# Milestone 2: Raw SEC provider below build_peer_grid (no circular callback!)
# ---------------------------------------------------------------------------


@pytest.mark.skipif(not (CACHE_M14 / "cache").is_dir(), reason="Requires local M14 offline SEC cache")
def test_sec_edgar_provider_does_not_call_build_peer_grid():
    svc = LiveSecService(root=CACHE_M14, client=None)
    provider = SecEdgarProvider(svc)
    with patch.object(svc, "build_peer_grid", side_effect=AssertionError("Provider must NOT call build_peer_grid!")):
        facts = provider.retrieve_financial_facts(
            "AAPL",
            metrics=("revenue", "free_cash_flow", "quick_ratio"),
            periods=("Q2 FY2025",),
            knowledge_as_of="2025-12-31",
        )
    by_metric = {f.metric_id: f for f in facts}
    assert set(by_metric.keys()) == {"revenue", "free_cash_flow", "quick_ratio"}
    assert by_metric["free_cash_flow"].value == Decimal("20881000000")


# ---------------------------------------------------------------------------
# Milestone 3: On-demand comparison (2/3 partial + disambiguation + cutoff pin)
# ---------------------------------------------------------------------------


def test_on_demand_comparison_partial_2_of_3_and_disambiguation_preserves_cutoff():
    class _FakeService:
        def resolve_issuer(self, query: str, *, force_revalidate: bool = False):
            q = query.strip().upper()
            if q in {"AAPL", "0000320193"}:
                return IssuerResolution(
                    status="resolved",
                    query=query,
                    matches=(IssuerMatch(cik=320193, ticker="AAPL", title="Apple Inc."),),
                    reason_code=None,
                )
            if q in {"MSFT", "0000789019"}:
                return IssuerResolution(
                    status="resolved",
                    query=query,
                    matches=(IssuerMatch(cik=789019, ticker="MSFT", title="Microsoft Corp."),),
                    reason_code=None,
                )
            if q in {"DELTA"}:
                return IssuerResolution(
                    status="ambiguous",
                    query=query,
                    matches=(
                        IssuerMatch(cik=27904, ticker="DAL", title="Delta Air Lines Inc."),
                        IssuerMatch(cik=1234567, ticker="DLT", title="Delta Apparel Inc."),
                    ),
                    reason_code="multiple_sec_issuers_matched",
                )
            if q in {"0000027904", "DAL"}:
                return IssuerResolution(
                    status="resolved",
                    query=query,
                    matches=(IssuerMatch(cik=27904, ticker="DAL", title="Delta Air Lines Inc."),),
                    reason_code=None,
                )
            if q == "OUTAGE":
                raise EdgarClientError("SEC EDGAR HTTP 429 rate limited")
            return IssuerResolution(status="not_found", query=query, matches=(), reason_code="sec_issuer_not_found")

        def build_peer_grid(self, issuers, *, kpis, display_quarters, knowledge_as_of, revision_policy, requested_currency):
            cells = []
            iss_meta = []
            for idx, cik in enumerate(issuers, start=1):
                ticker = {"0000320193": "AAPL", "0000789019": "MSFT", "0000027904": "DAL"}[cik]
                iss_meta.append({"cik": cik, "ticker": ticker, "company": ticker, "history_quarters_discovered": 4})
                cells.append(
                    _cell(
                        cell_id=f"c_{idx}",
                        ticker=ticker,
                        cik=cik,
                        metric_id="operating_margin",
                        fiscal_period="Q1 FY2025",
                        value=str(Decimal("0.20") + Decimal("0.05") * idx),
                        unit="percent",
                        period_start="2025-01-01",
                        period_end="2025-03-31",
                    )
                )
            return {
                "schema": "filingscope-peer-grid-v1",
                "status": "VERIFIED",
                "knowledge_as_of": knowledge_as_of,
                "revision_policy": revision_policy,
                "formula_registry_version": FORMULA_REGISTRY_VERSION,
                "snapshot_revision": f"snap_{len(issuers)}",
                "kpis": list(kpis),
                "issuers": iss_meta,
                "cells": cells,
                "sources": [{"id": f"src_{c['cell_id']}", "accession": "0000000000-25-000001", "filed": "2025-05-01"} for c in cells],
                "comparability_by_column": {},
                "comparability_flags": [],
                "ranking_suppressed": False,
                "evidence_fingerprint": f"sha256:fp_{len(issuers)}",
            }

    svc = _FakeService()
    store = InMemoryComparisonStore()

    # 2 resolved + 1 ambiguous -> usable 2/3 PARTIAL result!
    rev1 = store.create_comparison(
        svc,
        issuers=["AAPL", "MSFT", "Delta"],
        kpis=("operating_margin",),
        knowledge_as_of="2025-06-30",
    )
    assert rev1["status"] == "PARTIAL"
    assert rev1["usable_fraction"] == "2/3"
    assert rev1["revision_number"] == 1
    assert len(rev1["pending_disambiguations"]) == 1
    assert rev1["pending_disambiguations"][0]["candidates"][0]["cik"] == "0000027904"

    assert store.get_comparison(rev1["comparison_id"], revision_number=0) is None
    for query, cik in (("Delta", "123"), ("Other", "0000027904"), ("MSFT", "0000027904")):
        with pytest.raises(ValueError, match="proposed issuers"):
            store.select_issuer(svc, rev1["comparison_id"], query=query, selected_cik=cik)

    # Selecting candidate creates revision 2 preserving exact original cutoff!
    rev2 = store.select_issuer(
        svc,
        rev1["comparison_id"],
        query="Delta",
        selected_cik="0000027904",
    )
    assert rev2["revision_number"] == 2
    assert rev2["knowledge_as_of"] == "2025-06-30"
    assert rev2["status"] == "VERIFIED"
    assert rev2["usable_fraction"] == "3/3"

    # Reopening revision 1 retrieves original 2/3 snapshot unchanged!
    reopened_rev1 = store.get_comparison(rev1["comparison_id"], revision_number=1)
    assert reopened_rev1 is not None
    assert reopened_rev1["usable_fraction"] == "2/3"
    assert reopened_rev1["evidence_fingerprint"] == "sha256:fp_2"

    # Distinct error statuses: identity_unresolved + sec_unavailable + >10 issuer guard
    err_comp = execute_on_demand_comparison(svc, ["UNKNOWN_XYZ", "OUTAGE"], knowledge_as_of="2025-06-30")
    st_by_q = {s["query"]: s["status"] for s in err_comp["issuer_statuses"]}
    assert st_by_q["UNKNOWN_XYZ"] == "identity_unresolved"
    assert st_by_q["OUTAGE"] == "sec_unavailable"
    assert err_comp["status"] == "UNAVAILABLE"

    with pytest.raises(ValueError, match="at most 10"):
        execute_on_demand_comparison(svc, [f"T{i}" for i in range(11)])


# ---------------------------------------------------------------------------
# Section 4: Negative tests for peer median suppression, mixed-quarter scatter,
#            6-10 small multiples, and cost composition reconciliation
# ---------------------------------------------------------------------------


def test_chart_spec_and_scenarios_suppress_invalid_peer_median():
    # Two peers with incompatible fiscal calendar end dates (90 days apart -> > 45d!)
    grid = {
        "knowledge_as_of": "2025-12-31",
        "revision_policy": "latest_known_by_cutoff",
        "ranking_suppressed": True,
        "comparability_flags": ["non_aligned_fiscal_calendars"],
        "comparability_by_column": {
            "operating_margin:Q2 FY2025": {
                "ranking_suppressed": True,
                "flags": ["non_aligned_fiscal_calendars"],
            }
        },
        "issuers": [
            {"ticker": "AAA", "cik": "0000000001", "company": "AAA Corp"},
            {"ticker": "BBB", "cik": "0000000002", "company": "BBB Corp"},
        ],
        "cells": [
            _cell(cell_id="c1", ticker="AAA", cik="0000000001", metric_id="operating_margin",
                  fiscal_period="Q2 FY2025", value="0.20", unit="percent",
                  period_start="2025-01-01", period_end="2025-03-31"),
            _cell(cell_id="c2", ticker="BBB", cik="0000000002", metric_id="operating_margin",
                  fiscal_period="Q2 FY2025", value="0.40", unit="percent",
                  period_start="2025-04-01", period_end="2025-06-30"),
        ],
        "sources": [],
    }
    # BOTH chart_spec AND build_peer_trend_series MUST suppress the 30% median!
    spec = build_declarative_chart_spec(grid)
    med_entry = spec["trends"]["operating_margin"]["comparable_peer_median"][0]
    assert med_entry["median"] is None
    assert med_entry["suppressed"] is True
    assert "non_aligned_fiscal_calendars" in med_entry["suppressed_reason"]

    legacy_trends = build_peer_trend_series(grid, metrics=("operating_margin",))
    leg_med = legacy_trends["metrics"]["operating_margin"]["comparable_peer_median"][0]
    assert leg_med["median"] is None
    assert leg_med["suppressed"] is True


def test_scatter_rejects_mixed_quarters_and_exposes_dual_axis_evidence():
    grid = {
        "knowledge_as_of": "2025-12-31",
        "issuers": [
            {"ticker": "GOOD", "cik": "0000000001", "company": "Good Co"},
            {"ticker": "MIXED", "cik": "0000000002", "company": "Mixed Co"},
        ],
        "cells": [
            # GOOD has BOTH X and Y in Q2 FY2025 (same interval!)
            _cell(cell_id="gx", ticker="GOOD", cik="0000000001", metric_id="yoy_revenue_growth",
                  fiscal_period="Q2 FY2025", value="0.12", unit="percent", period_start="2025-01-01", period_end="2025-03-31"),
            _cell(cell_id="gy", ticker="GOOD", cik="0000000001", metric_id="operating_margin",
                  fiscal_period="Q2 FY2025", value="0.28", unit="percent", period_start="2025-01-01", period_end="2025-03-31"),
            # MIXED has X only in Q2 FY2025 and Y only in Q1 FY2025 -> MUST NOT be plotted!
            _cell(cell_id="mx", ticker="MIXED", cik="0000000002", metric_id="yoy_revenue_growth",
                  fiscal_period="Q2 FY2025", value="0.08", unit="percent", period_start="2025-01-01", period_end="2025-03-31"),
            _cell(cell_id="my", ticker="MIXED", cik="0000000002", metric_id="operating_margin",
                  fiscal_period="Q1 FY2025", value="0.15", unit="percent", period_start="2024-10-01", period_end="2024-12-31"),
        ],
        "sources": [],
    }
    spec = build_declarative_chart_spec(grid)
    scatter = spec["scatter"]
    assert [p["ticker"] for p in scatter["points"]] == ["GOOD"]
    assert scatter["points"][0]["x_cell_id"] == "gx"
    assert scatter["points"][0]["y_cell_id"] == "gy"
    assert [e["ticker"] for e in scatter["excluded_mismatches"]] == ["MIXED"]
    assert scatter["excluded_mismatches"][0]["reason"] == "no_shared_fiscal_interval_for_x_and_y"


def test_chart_spec_small_multiples_for_6_to_10_issuers_and_cost_reconciliation():
    issuers = [{"ticker": f"C{i}", "cik": f"{i:010d}", "company": f"Co {i}"} for i in range(1, 7)]
    cells = []
    for i, iss in enumerate(issuers, start=1):
        cells.append(_cell(cell_id=f"r{i}", ticker=iss["ticker"], cik=iss["cik"], metric_id="revenue",
                           fiscal_period="Q1 FY2025", value="1000", unit="USD"))
        cells.append(_cell(cell_id=f"g{i}", ticker=iss["ticker"], cik=iss["cik"], metric_id="gross_profit",
                           fiscal_period="Q1 FY2025", value="600", unit="USD"))
        # Issuer 6 has an operating loss -> must be omitted from 100% revenue stack!
        oi_val = "-50" if i == 6 else "250"
        cells.append(_cell(cell_id=f"o{i}", ticker=iss["ticker"], cik=iss["cik"], metric_id="operating_income",
                           fiscal_period="Q1 FY2025", value=oi_val, unit="USD"))
        cells.append(_cell(cell_id=f"m{i}", ticker=iss["ticker"], cik=iss["cik"], metric_id="operating_margin",
                           fiscal_period="Q1 FY2025", value=str(Decimal(oi_val) / Decimal("1000")), unit="percent"))
    spec = build_declarative_chart_spec({"issuers": issuers, "cells": cells, "sources": []})
    assert spec["trend_layout"] == "small_multiples"
    assert spec["trends"]["operating_margin"]["layout"] == "small_multiples"
    assert spec["trends"]["operating_margin"]["shared_y_domain"] is not None
    assert len(spec["cost_composition"]["items"]) == 5
    assert spec["cost_composition"]["items"][0]["reconciled_total_pct"] == 100.0
    assert spec["cost_composition"]["unreconciled_issuers"][0]["ticker"] == "C6"
    assert spec["cost_composition"]["unreconciled_issuers"][0]["reason"] == "operating_loss_cannot_100pct_stack"


# ---------------------------------------------------------------------------
# Section 5: Forecast fiscal-quarter YoY matching + interval width + LlamaIndex scorer
# ---------------------------------------------------------------------------


def test_forecast_yoy_preserves_missing_quarter_gap_and_handles_53_week_calendar():
    pts = [
        # FY2023 Q1..Q4, but Q2 FY2023 is MISSING!
        QuarterRevenuePoint("Q1 FY2023", "2023-03-31", "2023-05-01", Decimal("100"), "f1"),
        QuarterRevenuePoint("Q3 FY2023", "2023-09-30", "2023-11-01", Decimal("110"), "f2"),
        QuarterRevenuePoint("Q4 FY2023", "2023-12-31", "2024-02-01", Decimal("120"), "f3"),
        # FY2024 Q1 (53-week calendar: 371 days after Q1 FY2023 -> valid!)
        QuarterRevenuePoint("Q1 FY2024", "2024-04-05", "2024-05-05", Decimal("110"), "f4"),
        # FY2024 Q2 has NO Q2 FY2023 -> MUST be None (NOT blind pts[idx - 4] = Q1 FY2023!)
        QuarterRevenuePoint("Q2 FY2024", "2024-06-30", "2024-08-01", Decimal("115"), "f5"),
        # FY2024 Q3 matches Q3 FY2023 -> valid!
        QuarterRevenuePoint("Q3 FY2024", "2024-09-30", "2024-11-01", Decimal("121"), "f6"),
    ]
    yoy = dict((p.fiscal_period, g) for p, g in _compute_yoy_series(pts))
    assert yoy["Q1 FY2024"] == pytest.approx(0.10, abs=1e-6)
    assert yoy["Q2 FY2024"] is None
    assert yoy["Q3 FY2024"] == pytest.approx(0.10, abs=1e-6)


def test_forecast_backtest_reports_interval_80_width():
    # Build 28 clean contiguous quarters for 1 issuer
    pts: list[QuarterRevenuePoint] = []
    q_ends = [(3, 31), (6, 30), (9, 30), (12, 31)]
    rev = Decimal("1000")
    for yr in range(2018, 2025):
        for q_idx, (mo, dy) in enumerate(q_ends, start=1):
            rev = (rev * Decimal("1.02")).quantize(Decimal("0.01"))
            end_s = f"{yr}-{mo:02d}-{dy:02d}"
            pub_s = f"{yr if mo < 12 else yr + 1}-{(mo % 12) + 1:02d}-15"
            pts.append(QuarterRevenuePoint(f"Q{q_idx} FY{yr}", end_s, pub_s, rev, f"f_{yr}_{q_idx}"))
    report = evaluate_rolling_forecasts({"TEST": pts}, reserved_origins=4, min_quarters=20)
    assert "interval_80_mean_width_pp" in report
    assert report["interval_80_mean_width_pp"] >= 0.0


def test_llamaindex_benchmark_scorer_enforces_finqa_and_alce_checks():
    gold = {
        "task_id": "t1",
        "issuer": "AAPL",
        "expected_metric_id": "free_cash_flow",
        "expected_unit": "USD",
        "expected_formula_variant": "ocf_minus_capex",
        "expected_value": "20881000000",
        "expected_accessions": ["0000320193-25-000057", "0000320193-25-000008"],
        "expect_abstain": False,
    }
    # Right number + right formula + independent gold citation match -> pass
    good = BenchmarkPrediction(
        task_id="t1", issuer="AAPL", system="fisco", status="VERIFIED",
        metric_id="free_cash_flow", formula_variant="ocf_minus_capex",
        numeric_value="20881000000", unit="USD",
        claims_total=1, claims_supported=1, citations_total=2, citations_supporting=2, latency_ms=42.0,
        cited_accessions=("0000320193-25-000057", "0000320193-25-000008"),
    )
    # Wrong program (revenue growth) even if value happened to match -> FAIL FinQA & count incorrect release!
    wrong_prog = BenchmarkPrediction(
        task_id="t1", issuer="AAPL", system="llamaindex", status="VERIFIED",
        metric_id="yoy_revenue_growth", formula_variant=None,
        numeric_value="20881000000", unit="USD",
        claims_total=1, claims_supported=1, citations_total=1, citations_supporting=1, latency_ms=120.0,
        cited_accessions=("0000320193-25-000057", "0000320193-25-000008"),
    )
    # Unsupported citation (wrong accession) -> FAIL ALCE & count incorrect release!
    bad_cit = BenchmarkPrediction(
        task_id="t2", issuer="MSFT", system="llamaindex", status="VERIFIED",
        metric_id="free_cash_flow", formula_variant="ocf_minus_capex",
        numeric_value="20881000000", unit="USD",
        claims_total=1, claims_supported=1, citations_total=1, citations_supporting=1, latency_ms=110.0,
        cited_accessions=("0000320193-24-999999",),
    )
    s_good = score_prediction(good, gold)
    s_wrong_prog = score_prediction(wrong_prog, gold)
    s_bad_cit = score_prediction(bad_cit, gold)

    assert s_good["fully_supported_correct"] is True
    assert s_good["incorrect_verified_release"] is False
    assert s_wrong_prog["finqa_program_and_result_ok"] is False
    assert s_wrong_prog["incorrect_verified_release"] is True
    assert s_bad_cit["alce_citation_precision"] == 0.0
    assert s_bad_cit["incorrect_verified_release"] is True

    delta = paired_issuer_cluster_bootstrap([s_good], [s_wrong_prog])
    assert delta["mean_delta"] == 1.0


def test_comparison_missing_offline_cache_reports_source_unavailable(tmp_path):
    from src.runtime.live_sec import LiveSecService

    result = execute_on_demand_comparison(LiveSecService(root=tmp_path, client=None), ["MSFT", "AAPL"])
    assert result["status"] == "UNAVAILABLE" and result["verified_cells"] == 0
    assert all(s["status"] == "sec_unavailable" for s in result["issuer_statuses"])
    assert all("offline cache" in s["reason"] for s in result["issuer_statuses"])
