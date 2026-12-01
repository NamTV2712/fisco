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
