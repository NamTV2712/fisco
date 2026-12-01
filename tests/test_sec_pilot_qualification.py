"""Qualification & acceptance tests for FiSco SEC Pilot Qualification Plan (P0–P3)."""

from __future__ import annotations

from decimal import Decimal
from pathlib import Path
from unittest.mock import patch

import pytest

from src.ingestion.sec_client import IssuerMatch, IssuerResolution
from src.ingestion.sec_corpus import SourceCache
from src.runtime.comparison_service import InMemoryComparisonStore, execute_on_demand_comparison
from src.runtime.live_sec import LiveSecService
from src.runtime.neuro_symbolic import propose_canonical_live_plan_fallback

CACHE_M14 = Path(".local/filingscope/m14-sec/cache")


def _offline_m14_service(tmp_path: Path) -> LiveSecService:
    svc = LiveSecService(root=tmp_path, client=None)
    svc.cache = SourceCache(CACHE_M14, None)
    return svc


@pytest.mark.skipif(not CACHE_M14.is_dir(), reason="Requires local M14 offline SEC cache")
def test_p0a_four_apple_q2_fy2025_questions_produce_distinct_en_vi_canonical_plans(tmp_path: Path):
    """All 4 Apple Q2 FY2025 questions must produce 4 distinct canonical plans, with EN == VI parity."""
    with patch("socket.socket.connect", side_effect=OSError("offline")):
        svc = _offline_m14_service(tmp_path)
        cutoff = "2026-03-31"
        pairs = [
            (
                "total_rev",
                "What was Apple's total revenue in Q2 FY2025?",
                "Doanh thu toàn công ty của Apple Q2 FY2025 là bao nhiêu?",
            ),
            (
                "services_rev",
                "What was Apple's Services revenue in Q2 FY2025?",
                "Doanh thu Services của Apple Q2 FY2025 là bao nhiêu?",
            ),
            (
                "rd_pct",
                "What percentage of revenue was Apple's R&D expense in Q2 FY2025?",
                "Chi phí R&D của Apple Q2 FY2025 chiếm bao nhiêu phần trăm doanh thu?",
            ),
            (
                "tariff_risk",
                "What did Apple say about tariff risks to revenue in Q2 FY2025?",
                "Apple nói gì về rủi ro thuế quan đối với doanh thu Q2 FY2025?",
            ),
        ]
        results: dict[str, dict] = {}
        hashes: set[str] = set()
        for name, en_q, vi_q in pairs:
            r_en = svc.answer_live_question(en_q, knowledge_as_of=cutoff, language="en")
            r_vi = svc.answer_live_question(vi_q, knowledge_as_of=cutoff, language="vi")
            assert r_en["plan_sha256"] == r_vi["plan_sha256"], f"EN/VI plan mismatch for {name}"
            hashes.add(r_en["plan_sha256"])
            results[name] = r_en

        assert len(hashes) == 4, "Four distinct Apple intents must not collapse to the same plan_sha256"

        # 1. Consolidated revenue -> 95,359M USD
        assert results["total_rev"]["status"] == "VERIFIED"
        assert Decimal(results["total_rev"]["cells"][0]["value"]) == Decimal("95359000000")

        # 2. Services revenue -> NEVER 95,359M consolidated revenue!
        if results["services_rev"]["status"] == "VERIFIED":
            assert Decimal(results["services_rev"]["cells"][0]["value"]) == Decimal("26645000000")
        else:
            assert results["services_rev"]["cells"] == []

        # 3. R&D % of revenue -> 8.97% (8,550 / 95,359), NEVER 95,359M!
        assert results["rd_pct"]["status"] == "VERIFIED"
        rd_cell = results["rd_pct"]["cells"][0]
        assert rd_cell["metric_id"] == "rd_to_revenue"
        assert rd_cell["unit"] == "percent"
        assert rd_cell["display_value"] == "8.97%"

        # 4. Tariff risk narrative -> NEVER returns 95,359M consolidated revenue!
        assert all(c.get("value") != "95359000000" for c in (results["tariff_risk"].get("cells") or []))


@pytest.mark.skipif(not CACHE_M14.is_dir(), reason="Requires local M14 offline SEC cache")
def test_p0a_four_quarter_fcf_cannot_release_single_quarter_value(tmp_path: Path):
    with patch("socket.socket.connect", side_effect=OSError("offline")):
        svc = _offline_m14_service(tmp_path)
        res = svc.answer_live_question(
            "What was Apple's trailing four-quarter free cash flow as of Q2 FY2025?",
            knowledge_as_of="2026-03-31",
        )
        # Must NEVER release single-quarter Q2 FCF ($20,881M) for a 4-quarter request!
        if res["status"] == "VERIFIED":
            assert Decimal(res["cells"][0]["value"]) != Decimal("20881000000")
        else:
            assert "multi_quarter_window_required" in (res.get("verification") or {}).get("reason_codes", ())


@pytest.mark.skipif(not CACHE_M14.is_dir(), reason="Requires local M14 offline SEC cache")
def test_p0a_home_depot_pepsico_partial_2_of_4_and_unavailable_period_never_verified(tmp_path: Path):
    with patch("socket.socket.connect", side_effect=OSError("offline")):
        svc = _offline_m14_service(tmp_path)
        cmp_hp = execute_on_demand_comparison(
            svc,
            ["HD", "PEP"],
            kpis=("free_cash_flow", "quick_ratio"),
            knowledge_as_of="2026-03-31",
            revision_policy="AS_REPORTED",
            requested_period="Q2 FY2025",
        )
        # Cell counts are explicit and separate from issuer counts!
        assert cmp_hp["requested_cells"] == 4
        if cmp_hp["verified_cells"] < 4:
            assert cmp_hp["status"] == "PARTIAL"
            assert f"{cmp_hp['verified_cells']}/4 cells" in cmp_hp["status_label"]

        # Unavailable quarter Q1 FY2023 must NEVER return VERIFIED with Q2 FY2025 data!
        cmp_old = execute_on_demand_comparison(
            svc,
            ["AAPL"],
            kpis=("free_cash_flow", "quick_ratio"),
            knowledge_as_of="2026-03-31",
            revision_policy="AS_REPORTED",
            requested_period="Q1 FY2023",
        )
        assert cmp_old["status"] != "VERIFIED"
        assert cmp_old["verified_cells"] == 0
        assert cmp_old["issuer_statuses"][0]["status"] == "period_unavailable"
        assert cmp_old["issuer_statuses"][0]["reason"] == "requested_period_unavailable"


def test_p0a_neuro_symbolic_fallback_does_not_short_circuit_on_unaccounted_question():
    called = {"count": 0}

    def _fake_llm(_sys: str, _usr: str) -> str:
        called["count"] += 1
        return '{"intent_type": "unsupported"}'

    # Bare "revenue" appears in a tariff risk question -> MUST NOT skip fallback as if fully accounted!
    out = propose_canonical_live_plan_fallback(
        "What did Apple say about tariff risks to revenue in Q2 FY2025?",
        llm_fn=_fake_llm,
        knowledge_as_of="2026-03-31",
    )
    assert called["count"] == 1
    assert out["used_llm_fallback"] is True


def test_p0a_comparison_select_issuer_preserves_period_language_cutoff_and_window():
    seen_calls: list[dict] = []

    class _SpyService:
        def resolve_issuer(self, query: str, *, force_revalidate: bool = False):
            q = query.strip().upper()
            if q in {"AAPL", "0000320193"}:
                return IssuerResolution("resolved", query, (IssuerMatch(320193, "AAPL", "Apple Inc."),))
            if q == "DELTA":
                return IssuerResolution(
                    "ambiguous",
                    query,
                    (IssuerMatch(27904, "DAL", "Delta Air Lines"), IssuerMatch(999999, "DLT", "Delta Other")),
                )
            if q in {"0000027904", "DAL"}:
                return IssuerResolution("resolved", query, (IssuerMatch(27904, "DAL", "Delta Air Lines"),))
            return IssuerResolution("not_found", query, ())

        def build_peer_grid(self, issuers, **kwargs):
            seen_calls.append({"issuers": list(issuers), **kwargs})
            fp = (kwargs.get("fiscal_periods") or ("Q2 FY2025",))[0]
            cells = [
                {
                    "cell_id": f"c_{i}",
                    "cik": cik,
                    "ticker": "AAPL" if cik == "0000320193" else "DAL",
                    "company": "Co",
                    "metric_id": "operating_margin",
                    "fiscal_period": fp,
                    "status": "verified",
                    "value": "0.25",
                    "display_value": "25.0%",
                    "unit": "percent",
                    "period_start": "2025-01-01",
                    "period_end": "2025-03-31",
                    "source_ids": [],
                }
                for i, cik in enumerate(issuers, start=1)
            ]
            return {
                "status": "VERIFIED",
                "knowledge_as_of": kwargs["knowledge_as_of"],
                "revision_policy": kwargs["revision_policy"],
                "issuers": [{"cik": cik, "ticker": cik, "company": cik, "history_quarters_discovered": 4} for cik in issuers],
                "cells": cells,
                "sources": [],
                "comparability_by_column": {},
                "comparability_flags": [],
                "ranking_suppressed": False,
                "evidence_fingerprint": f"sha256:fp_{len(issuers)}",
            }

    store = InMemoryComparisonStore()
    svc = _SpyService()
    r1 = store.create_comparison(
        svc,
        issuers=["AAPL", "Delta"],
        kpis=("operating_margin",),
        knowledge_as_of="2025-06-30",
        display_quarters=6,
        revision_policy="as_originally_reported",
        requested_period="Q2 FY2025",
        language="vi",
    )
    assert r1["status"] == "PARTIAL"
    assert r1["status_label"] == "PARTIAL · 1/2 cells"

    r2 = store.select_issuer(svc, r1["comparison_id"], query="Delta", selected_cik="0000027904")
    assert r2["status"] == "VERIFIED"
    assert r2["status_label"] == "VERIFIED · 2/2 cells"
    assert r2["knowledge_as_of"] == "2025-06-30"
    assert r2["requested_period"] == "Q2 FY2025"
    assert r2["language"] == "vi"
    assert r2["display_quarters"] == 6
    assert r2["revision_policy"] == "as_originally_reported"
    assert seen_calls[-1]["fiscal_periods"] == ("Q2 FY2025",)


# ---------------------------------------------------------------------------
# Milestone P0-B: Excel ratio scaling, dimension-aware CalcNode keys,
#                 independent benchmark grader, and scorecard provenance
# ---------------------------------------------------------------------------


@pytest.mark.skipif(not CACHE_M14.is_dir(), reason="Requires local M14 offline SEC cache")
def test_p0b_excel_recalc_passes_dimensionless_quick_ratio_and_fcf(tmp_path: Path):
    """Quick Ratio must be compared at original ratio scale (NOT divided by 1,000,000!)."""
    from src.runtime.peer_grid_export import export_peer_grid_xlsx
    from src.runtime.xlsx_recalc import verify_workbook_against_grid

    with patch("socket.socket.connect", side_effect=OSError("offline")):
        svc = _offline_m14_service(tmp_path)
        grid = svc.build_peer_grid(
            ["AAPL"],
            kpis=("free_cash_flow", "quick_ratio", "rd_to_revenue"),
            fiscal_periods=("Q2 FY2025",),
            knowledge_as_of="2026-03-31",
            revision_policy="AS_REPORTED",
        )
        xlsx_bytes = export_peer_grid_xlsx(grid)
        recalc = verify_workbook_against_grid(xlsx_bytes, grid, use_libreoffice_if_available=False)
        assert recalc["mismatches"] == [], f"Unexpected Excel recalc mismatches: {recalc['mismatches']}"
        assert recalc["formulas_evaluated"] == 3
        assert recalc["passed"] is True


def test_p0b_dimension_aware_calc_tree_compiles_distinct_excel_operands():
    """Two scoped facts from the SAME filing, metric, and period (9 - 3 = 6) must NOT collapse to F2-F2."""
    import io
    import openpyxl

    from src.runtime.calc_tree import LeafNode, SubtractNode, evaluate_calc_tree, operand_key_for
    from src.runtime.peer_grid_export import export_peer_grid_xlsx
    from src.runtime.xlsx_recalc import verify_workbook_against_grid

    dim_prod = (("srt:ProductOrServiceAxis", "aapl:ProductsMember"),)
    dim_serv = (("srt:ProductOrServiceAxis", "aapl:ServicesMember"),)
    k_prod = operand_key_for(
        filing_id="0000320193-25-000057",
        metric_id="revenue",
        period_start="2024-12-29",
        period_end="2025-03-29",
        dimensions=dim_prod,
    )
    k_serv = operand_key_for(
        filing_id="0000320193-25-000057",
        metric_id="revenue",
        period_start="2024-12-29",
        period_end="2025-03-29",
        dimensions=dim_serv,
    )
    assert k_prod != k_serv

    leaf_prod = LeafNode(
        operand_key=k_prod, metric_id="revenue", fiscal_period="Q2 FY2025",
        period_start="2024-12-29", period_end="2025-03-29", reporting_basis="AS_REPORTED",
        unit="USD", value=Decimal("9000000"), filing_id="0000320193-25-000057",
        reporting_scope="product_category", dimensions=dim_prod,
    )
    leaf_serv = LeafNode(
        operand_key=k_serv, metric_id="revenue", fiscal_period="Q2 FY2025",
        period_start="2024-12-29", period_end="2025-03-29", reporting_basis="AS_REPORTED",
        unit="USD", value=Decimal("3000000"), filing_id="0000320193-25-000057",
        reporting_scope="product_category", dimensions=dim_serv,
    )
    diff_tree = SubtractNode(left=leaf_prod, right=leaf_serv, unit="USD")
    assert evaluate_calc_tree(diff_tree) == Decimal("6000000")

    grid = {
        "schema": "filingscope-peer-grid-v1",
        "status": "VERIFIED",
        "knowledge_as_of": "2026-03-31",
        "cells": [
            {
                "cell_id": "diff_1",
                "ticker": "AAPL",
                "cik": "0000320193",
                "company": "Apple Inc.",
                "metric_id": "revenue_spread",
                "fiscal_period": "Q2 FY2025",
                "status": "verified",
                "value": "6000000",
                "display_value": "USD 6 million",
                "unit": "USD",
                "derived": True,
                "calc_tree": diff_tree.to_dict(),
                "source_ids": ["s_prod", "s_serv"],
                "operand_accessions": ["0000320193-25-000057"],
            }
        ],
        "sources": [
            {
                "id": "s_prod",
                "metric_id": "revenue",
                "period": "Q2 FY2025",
                "start": "2024-12-29",
                "end": "2025-03-29",
                "accession": "0000320193-25-000057",
                "normalized_value": "9000000",
                "unit": "USD",
                "reporting_scope": "product_category",
                "dimensions": [["srt:ProductOrServiceAxis", "aapl:ProductsMember"]],
            },
            {
                "id": "s_serv",
                "metric_id": "revenue",
                "period": "Q2 FY2025",
                "start": "2024-12-29",
                "end": "2025-03-29",
                "accession": "0000320193-25-000057",
                "normalized_value": "3000000",
                "unit": "USD",
                "reporting_scope": "product_category",
                "dimensions": [["srt:ProductOrServiceAxis", "aapl:ServicesMember"]],
            },
        ],
    }
    xlsx_bytes = export_peer_grid_xlsx(grid)
    wb = openpyxl.load_workbook(io.BytesIO(xlsx_bytes), data_only=False)
    ws = wb["Peer Grid"]
    headers = [c.value for c in ws[1]]
    formula = ws.cell(row=2, column=headers.index("Excel Formula") + 1).value
    assert formula == "=Operands!F2-Operands!F3"

    recalc = verify_workbook_against_grid(xlsx_bytes, grid, use_libreoffice_if_available=False)
    assert recalc["mismatches"] == []
    assert recalc["formulas_evaluated"] == 1
    assert recalc["passed"] is True


def test_p0b_benchmark_grader_negative_controls_and_missing_task_accounting():
    from scripts.run_llamaindex_benchmark import BenchmarkPrediction, evaluate_benchmark_suite, score_prediction

    gold_tasks = [
        {
            "task_id": "t1",
            "issuer": "AAPL",
            "expected_metric_id": "quick_ratio",
            "expected_unit": "ratio",
            "expected_formula_variant": "current_assets_minus_inventory_over_current_liabilities",
            "expected_period": "Q2 FY2025",
            "expected_scope": "consolidated",
            "expected_value": "0.7775",
            "expected_accessions": ["0000320193-25-000057"],
        },
        {
            "task_id": "t2",
            "issuer": "MSFT",
            "expected_metric_id": "free_cash_flow",
            "expected_unit": "USD",
            "expected_formula_variant": "ocf_minus_capex",
            "expected_period": "Q2 FY2025",
            "expected_scope": "consolidated",
            "expected_value": "6487000000",
            "expected_accessions": ["0000950170-25-010491"],
        },
    ]

    # Negative control 1: right value, WRONG unit & WRONG formula variant -> MUST fail & flag incorrect release!
    wrong_uv = BenchmarkPrediction(
        task_id="t1", issuer="AAPL", system="bad", status="VERIFIED",
        metric_id="quick_ratio", formula_variant="cash_sti_ar_over_current_liabilities",
        numeric_value="0.7775", unit="percent",
        claims_total=1, claims_supported=1, citations_total=1, citations_supporting=1, latency_ms=10.0,
        fiscal_period="Q2 FY2025", scope="consolidated", cited_accessions=("0000320193-25-000057",),
    )
    res_uv = score_prediction(wrong_uv, gold_tasks[0])
    assert res_uv["unit_match"] is False
    assert res_uv["formula_variant_match"] is False
    assert res_uv["fully_supported_correct"] is False
    assert res_uv["incorrect_verified_release"] is True

    # Negative control 2: self-reported citations_supporting=1 with NO independent gold verification -> MUST NOT pass!
    gold_no_cits = {k: v for k, v in gold_tasks[0].items() if k != "expected_accessions"}
    self_only = BenchmarkPrediction(
        task_id="t1", issuer="AAPL", system="bad", status="VERIFIED",
        metric_id="quick_ratio", formula_variant="current_assets_minus_inventory_over_current_liabilities",
        numeric_value="0.7775", unit="ratio",
        claims_total=1, claims_supported=1, citations_total=1, citations_supporting=1, latency_ms=10.0,
        fiscal_period="Q2 FY2025", scope="consolidated",
    )
    res_self = score_prediction(self_only, gold_no_cits)
    assert res_self["citation_independently_verified"] is False
    assert res_self["fully_supported_correct"] is False

    # Negative control 3: missing task t2 counted in missing_or_error_count and denominator = 2!
    rows, summary = evaluate_benchmark_suite(gold_tasks, [wrong_uv], system_name="bad")
    assert len(rows) == 2
    assert summary["count"] == 2
    assert summary["missing_or_error_count"] == 1


def test_p0b_scorecard_includes_git_and_receipt_provenance():
    from src.evaluation.scorecard import build_fisco_scorecard

    sc = build_fisco_scorecard()
    prov = sc["provenance"]
    assert "git_commit" in prov
    assert "formula_registry_version" in prov
    assert "current_forecast_model_version" in prov
    assert "receipt_sha256" in prov


# ---------------------------------------------------------------------------
# Milestone P1: COST ticker recovery, Home Depot Q2 FY2025 FCF YTD-subtraction,
#               and ALCE-verified Open Narrative QA (Apple tariff risk)
# ---------------------------------------------------------------------------


@pytest.mark.skipif(not CACHE_M14.is_dir(), reason="Requires local M14 offline SEC cache")
def test_p1_cost_ticker_and_home_depot_q2_fy2025_fcf_recovered(tmp_path: Path):
    """COST ticker is no longer dropped as stopword 'cost'; HD Q2 FY2025 FCF = $3,726M citing Q1+Q2 filings."""
    with patch("socket.socket.connect", side_effect=OSError("offline")):
        svc = _offline_m14_service(tmp_path)
        cutoff = "2026-03-31"

        # 1. COST FCF and Quick Ratio both VERIFIED in Chat!
        r_cost_fcf = svc.answer_live_question(
            "What was the free cash flow of COST in Q2 FY2025 as originally reported?",
            knowledge_as_of=cutoff,
        )
        r_cost_qr = svc.answer_live_question(
            "What was the quick ratio of COST in Q2 FY2025 as originally reported?",
            knowledge_as_of=cutoff,
        )
        assert r_cost_fcf["status"] == "VERIFIED"
        assert r_cost_qr["status"] == "VERIFIED"
        assert r_cost_fcf["cells"][0]["ticker"] == "COST"
        assert r_cost_qr["cells"][0]["ticker"] == "COST"

        # 2. Home Depot Q2 FY2025 FCF = (8,968 - 4,325) - (1,723 - 806) = USD 3,726 million, citing Q1 + Q2!
        r_hd = svc.answer_live_question(
            "What was the free cash flow of HD in Q2 FY2025 as originally reported?",
            knowledge_as_of=cutoff,
        )
        assert r_hd["status"] == "VERIFIED"
        assert Decimal(r_hd["cells"][0]["value"]) == Decimal("3726000000")
        assert r_hd["cells"][0]["unit"] == "USD"
        cited_accs = {s["accession"] for s in r_hd["sources"]}
        assert "0000354950-25-000165" in cited_accs
        assert "0000354950-25-000217" in cited_accs


@pytest.mark.skipif(not CACHE_M14.is_dir(), reason="Requires local M14 offline SEC cache")
def test_p1_apple_tariff_risk_open_narrative_qa_en_vi_and_negative_controls(tmp_path: Path):
    from datetime import date
    from src.ingestion.sec_mda_indexer import FilingEvidenceUnit
    from src.runtime.narrative_qa import verify_narrative_claims

    with patch("socket.socket.connect", side_effect=OSError("offline")):
        svc = _offline_m14_service(tmp_path)
        cutoff = "2026-03-31"
        r_en = svc.answer_live_question(
            "What did Apple say about tariff risks to revenue in Q2 FY2025?",
            knowledge_as_of=cutoff,
            language="en",
        )
        r_vi = svc.answer_live_question(
            "Apple nói gì về rủi ro thuế quan đối với doanh thu Q2 FY2025?",
            knowledge_as_of=cutoff,
            language="vi",
        )
        assert r_en["status"] == "VERIFIED"
        assert r_vi["status"] == "VERIFIED"
        assert r_en["plan_sha256"] == r_vi["plan_sha256"]
        assert r_en["cells"] == []  # Never returns $95,359M consolidated revenue!
        claims = r_en["narrative_claims"]
        assert len(claims) >= 1
        assert all(c["accession"] == "0000320193-25-000057" for c in claims)
        assert all(c["clause_kind"] == "risk_disclosure" for c in claims)
        assert any("tariff" in c["quoted_span_en"].lower() for c in claims)
        # Vietnamese response preserves original English span alongside Vietnamese explanation!
        assert claims[0]["quoted_span_en"] in r_vi["answer"]

    # Negative controls on ALCE narrative verifier:
    unit = FilingEvidenceUnit(
        unit_id="u_risk",
        unit_type="narrative",
        accession="0000320193-25-000057",
        form="10-Q",
        filing_date="2025-05-02",
        report_date="2025-03-29",
        official_url="https://www.sec.gov/Archives/edgar/data/320193/000032019325000057/aapl-20250329.htm",
        content_sha256="sha256:" + "a" * 64,
        part="Part II",
        item="Item 1A",
        section_path="Part II > Item 1A > Risk Factors",
        heading_hierarchy=("Part II", "Item 1A", "Risk Factors"),
        period_scope="unspecified",
        is_mda=False,
        is_risk_factor=True,
        text="Tariffs may materially adversely affect the Company's business and supply chain.",
    )
    ok, rej = verify_narrative_claims(
        [
            # 1. Risk mislabeled as observed_event -> REJECT!
            {
                "unit_id": "u_risk",
                "clause_kind": "observed_event",
                "quoted_span_en": "Tariffs may materially adversely affect the Company's business and supply chain.",
            },
            # 2. Ungrounded dollar figure fabricated in summary -> REJECT!
            {
                "unit_id": "u_risk",
                "clause_kind": "risk_disclosure",
                "quoted_span_en": "Tariffs may materially adversely affect the Company's business and supply chain.",
                "summary_en": "Tariffs reduced revenue by $500 million.",
            },
            # 3. Non-verbatim span -> REJECT!
            {
                "unit_id": "u_risk",
                "clause_kind": "risk_disclosure",
                "quoted_span_en": "Apple recorded a $1 billion tariff loss.",
            },
        ],
        units_by_id={"u_risk": unit},
        expected_accessions={"0000320193-25-000057"},
        cutoff=date(2026, 3, 31),
    )
    assert ok == []
    reasons = {r["reason"] for r in rej}
    assert "risk_or_guidance_mislabeled_as_observed_event" in reasons
    assert "ungrounded_figure_in_narrative_claim" in reasons
    assert "span_not_verbatim_in_unit" in reasons


# ---------------------------------------------------------------------------
# Milestone P2: Composable RollingSumNode/MeanNode, concept discovery &
#               consecutive-quarter forecast alignment
# ---------------------------------------------------------------------------


def test_p2_rolling_sum_and_mean_calc_nodes_enforce_accounting_invariants():
    from src.runtime.calc_tree import LeafNode, compile_calc_tree_to_excel, evaluate_calc_tree, operand_key_for
    from src.runtime.concept_discovery import build_four_quarter_rolling_sum_cell, build_mean_ratio_cell
    from src.runtime.sec_fact_engine import ResolvedCell

    def _q_cell(q_idx: int, fy: int, end_iso: str, val: str, metric: str = "free_cash_flow", unit: str = "USD") -> ResolvedCell:
        fp = f"Q{q_idx} FY{fy}"
        ok = operand_key_for(filing_id=f"acc_{fy}_{q_idx}", metric_id=metric, period_start=None, period_end=end_iso)
        leaf = LeafNode(
            operand_key=ok, metric_id=metric, fiscal_period=fp, period_start=None,
            period_end=end_iso, reporting_basis="AS_REPORTED", unit=unit, value=Decimal(val),
            filing_id=f"acc_{fy}_{q_idx}",
        )
        return ResolvedCell(
            cell_id=f"c_{fy}_{q_idx}", issuer_query="AAPL", cik="0000320193", ticker="AAPL",
            company="Apple Inc.", metric_id=metric, fiscal_period=fp, status="verified",
            value=Decimal(val), display_value=val, unit=unit, period_start=None,
            period_end=end_iso, duration_days=91, calc_tree=leaf,
        )

    q_cells = [
        _q_cell(3, 2024, "2024-06-29", "100"),
        _q_cell(4, 2024, "2024-09-28", "200"),
        _q_cell(1, 2025, "2024-12-28", "300"),
        _q_cell(2, 2025, "2025-03-29", "400"),
    ]
    ttm = build_four_quarter_rolling_sum_cell(q_cells, metric_id="ttm_free_cash_flow", cell_id="ttm_1")
    assert ttm.status == "verified"
    assert ttm.value == Decimal("1000")
    assert ttm.calc_tree is not None
    assert evaluate_calc_tree(ttm.calc_tree) == Decimal("1000")

    row_map = {c.calc_tree.operand_key: idx + 2 for idx, c in enumerate(q_cells)}
    excel_f = compile_calc_tree_to_excel(ttm.calc_tree, row_map)
    assert excel_f == "=Operands!F2+Operands!F3+Operands!F4+Operands!F5"

    # Negative 1: cannot sum instant balance-sheet metric (total_assets)
    instant_cells = [
        _q_cell(3, 2024, "2024-06-29", "100", metric="total_assets"),
        _q_cell(4, 2024, "2024-09-28", "105", metric="total_assets"),
        _q_cell(1, 2025, "2024-12-28", "110", metric="total_assets"),
        _q_cell(2, 2025, "2025-03-29", "115", metric="total_assets"),
    ]
    bad_inst = build_four_quarter_rolling_sum_cell(instant_cells, metric_id="ttm_assets", cell_id="ttm_bad1")
    assert bad_inst.status == "incomparable"
    assert bad_inst.reason == "cannot_sum_instant_balance_sheet_metric"

    # Negative 2: non-consecutive quarters (Q4 skipped!) -> REJECT!
    gapped = [
        _q_cell(2, 2024, "2024-03-30", "100"),
        _q_cell(3, 2024, "2024-06-29", "200"),
        _q_cell(1, 2025, "2024-12-28", "300"),
        _q_cell(2, 2025, "2025-03-29", "400"),
    ]
    bad_gap = build_four_quarter_rolling_sum_cell(gapped, metric_id="ttm_fcf", cell_id="ttm_bad2")
    assert bad_gap.status == "incomparable"
    assert bad_gap.reason == "non_consecutive_quarters"

    # Mean-of-ratios explicitly distinguished from ratio-of-totals & compiles to Excel!
    m1 = _q_cell(1, 2025, "2024-12-28", "0.20", metric="operating_margin", unit="percent")
    m2 = _q_cell(2, 2025, "2025-03-29", "0.30", metric="operating_margin", unit="percent")
    mean_c = build_mean_ratio_cell([m1, m2], metric_id="mean_operating_margin", cell_id="mean_1")
    assert mean_c.status == "verified"
    assert mean_c.value == Decimal("0.25")
    assert mean_c.formula_variant == "mean_of_ratios"
    assert mean_c.calc_tree is not None
    assert compile_calc_tree_to_excel(
        mean_c.calc_tree,
        {m1.calc_tree.operand_key: 2, m2.calc_tree.operand_key: 3},
    ) == "=(Operands!F2+Operands!F3)/2"


@pytest.mark.skipif(not CACHE_M14.is_dir(), reason="Requires local M14 offline SEC cache")
def test_p2_dynamic_concept_discovery_on_real_apple_companyfacts(tmp_path: Path):
    from src.runtime.concept_discovery import discover_issuer_concepts

    with patch("socket.socket.connect", side_effect=OSError("offline")):
        svc = _offline_m14_service(tmp_path)
        facts, _ = svc._load_company_facts(320193, force_revalidate=False)
        rd = discover_issuer_concepts(facts, "Research and Development Expense")
        assert rd["candidates"]
        assert rd["candidates"][0]["concept"] == "us-gaap:ResearchAndDevelopmentExpense"
        assert rd["candidates"][0]["period_kind"] == "duration"


def test_p2_forecast_backtest_skips_non_consecutive_fiscal_quarter_origins():
    from src.runtime.forecasting import QuarterRevenuePoint, evaluate_rolling_forecasts

    pts: list[QuarterRevenuePoint] = []
    q_ends = [(3, 31), (6, 30), (9, 30), (12, 31)]
    rev = Decimal("1000")
    for yr in range(2018, 2026):
        for q_idx, (mo, dy) in enumerate(q_ends, start=1):
            # Intentionally drop Q2 FY2025 to create a non-consecutive Q1 -> Q3 jump in reserved window!
            if yr == 2025 and q_idx == 2:
                continue
            rev = (rev * Decimal("1.02")).quantize(Decimal("0.01"))
            end_s = f"{yr}-{mo:02d}-{dy:02d}"
            pub_s = f"{yr if mo < 12 else yr + 1}-{(mo % 12) + 1:02d}-15"
            pts.append(QuarterRevenuePoint(f"Q{q_idx} FY{yr}", end_s, pub_s, rev, f"f_{yr}_{q_idx}"))

    report = evaluate_rolling_forecasts({"TEST": pts}, reserved_origins=6, min_quarters=20)
    assert report["skipped_non_consecutive_origins"] >= 1


# ---------------------------------------------------------------------------
# Milestone P3: Dimensional iXBRL (Apple Services $26,645M, Greater China
#               $16,002M), Non-GAAP reconciliation, & full 4-question acceptance
# ---------------------------------------------------------------------------


@pytest.mark.skipif(not CACHE_M14.is_dir(), reason="Requires local M14 offline SEC cache")
def test_p3_all_four_apple_q2_fy2025_questions_verified_end_to_end_en_vi_and_excel(tmp_path: Path):
    """Sprint acceptance gate: all 4 Apple Q2 FY2025 questions (+ Greater China) VERIFIED end-to-end in EN & VI."""
    from src.runtime.peer_grid_export import export_peer_grid_xlsx
    from src.runtime.xlsx_recalc import verify_workbook_against_grid

    with patch("socket.socket.connect", side_effect=OSError("offline")):
        svc = _offline_m14_service(tmp_path)
        cutoff = "2026-03-31"
        pairs = [
            (
                "total_rev",
                "What was Apple's total revenue in Q2 FY2025?",
                "Doanh thu toàn công ty của Apple Q2 FY2025 là bao nhiêu?",
            ),
            (
                "services_rev",
                "What was Apple's Services revenue in Q2 FY2025?",
                "Doanh thu Services của Apple Q2 FY2025 là bao nhiêu?",
            ),
            (
                "rd_pct",
                "What percentage of revenue was Apple's R&D expense in Q2 FY2025?",
                "Chi phí R&D của Apple Q2 FY2025 chiếm bao nhiêu phần trăm doanh thu?",
            ),
            (
                "tariff_risk",
                "What did Apple say about tariff risks to revenue in Q2 FY2025?",
                "Apple nói gì về rủi ro thuế quan đối với doanh thu Q2 FY2025?",
            ),
            (
                "china_rev",
                "What was Apple's Greater China revenue in Q2 FY2025?",
                "Doanh thu tại Trung Quốc của Apple Q2 FY2025 là bao nhiêu?",
            ),
        ]

        res_en: dict[str, dict] = {}
        res_vi: dict[str, dict] = {}
        hashes: set[str] = set()
        for name, en_q, vi_q in pairs:
            r_en = svc.answer_live_question(en_q, knowledge_as_of=cutoff, language="en")
            r_vi = svc.answer_live_question(vi_q, knowledge_as_of=cutoff, language="vi")
            assert r_en["status"] == "VERIFIED", f"{name} EN not VERIFIED: {r_en.get('verification')}"
            assert r_vi["status"] == "VERIFIED", f"{name} VI not VERIFIED: {r_vi.get('verification')}"
            assert r_en["plan_sha256"] == r_vi["plan_sha256"], f"{name} EN/VI plan mismatch"
            hashes.add(r_en["plan_sha256"])
            res_en[name] = r_en
            res_vi[name] = r_vi

        assert len(hashes) == 5

        # 1. Consolidated revenue = $95,359M
        assert Decimal(res_en["total_rev"]["cells"][0]["value"]) == Decimal("95359000000")

        # 2. Apple Services = $26,645M (exact Inline XBRL dimension + Excel round-trip!)
        svc_cell = res_en["services_rev"]["cells"][0]
        assert Decimal(svc_cell["value"]) == Decimal("26645000000")
        assert svc_cell["reporting_scope"] == "product_category:Services"
        assert svc_cell["dimensions"] == [["srt:ProductOrServiceAxis", "us-gaap:ServiceMember"]]
        assert svc_cell["operand_accessions"] == ["0000320193-25-000057"]

        # Verify Excel export + recalculation on the dimensional Services cell!
        dim_grid = {
            "schema": "filingscope-peer-grid-v1",
            "status": "VERIFIED",
            "knowledge_as_of": cutoff,
            "cells": res_en["services_rev"]["cells"],
            "sources": res_en["services_rev"]["sources"],
        }
        xlsx_bytes = export_peer_grid_xlsx(dim_grid)
        recalc = verify_workbook_against_grid(xlsx_bytes, dim_grid, use_libreoffice_if_available=False)
        assert recalc["passed"] is True
        assert recalc["mismatches"] == []

        # 3. R&D % of revenue = 8.97% (8,550 / 95,359)
        assert res_en["rd_pct"]["cells"][0]["display_value"] == "8.97%"

        # 4. Tariff risk narrative disclosure from 0000320193-25-000057
        assert len(res_en["tariff_risk"]["narrative_claims"]) >= 1
        assert all(c["accession"] == "0000320193-25-000057" for c in res_en["tariff_risk"]["narrative_claims"])
        assert res_en["tariff_risk"]["narrative_claims"][0]["quoted_span_en"] in res_vi["tariff_risk"]["answer"]

        # 5. Geographic breakdown: Greater China = $16,002M
        cn_cell = res_en["china_rev"]["cells"][0]
        assert Decimal(cn_cell["value"]) == Decimal("16002000000")
        assert cn_cell["dimensions"] == [["us-gaap:StatementBusinessSegmentsAxis", "aapl:GreaterChinaSegmentMember"]]


def test_p3_nongaap_reconciliation_enforces_definition_comparable_gaap_and_sum():
    from src.runtime.dimensional_facts import verify_nongaap_reconciliation

    ok = verify_nongaap_reconciliation(
        issuer_definition="Adjusted EBITDA is defined as GAAP net income plus interest, taxes, D&A, and stock-based compensation.",
        gaap_metric_id="net_income",
        gaap_value=Decimal("100000000"),
        nongaap_metric_label="Adjusted EBITDA",
        nongaap_value=Decimal("145000000"),
        reconciliation_adjustments=[
            ("Income tax expense", Decimal("20000000")),
            ("Depreciation & amortization", Decimal("15000000")),
            ("Stock-based compensation", Decimal("10000000")),
        ],
    )
    assert ok["verified"] is True
    assert ok["accounting_basis"] == "Non-GAAP"
    assert ok["residual"] == "0"

    bad = verify_nongaap_reconciliation(
        issuer_definition=None,
        gaap_metric_id="net_income",
        gaap_value=Decimal("100000000"),
        nongaap_metric_label="Adjusted EBITDA",
        nongaap_value=Decimal("200000000"),
        reconciliation_adjustments=[("D&A", Decimal("15000000"))],
    )
    assert bad["verified"] is False
    assert "missing_issuer_nongaap_definition" in bad["reasons"]
    assert "nongaap_reconciliation_mismatch" in bad["reasons"]




