"""M8.2–M8.4 tests: 100x duplicate alert idempotency, KPI threshold & value-change alerts, MD&A driver RAG + 4-arm comparison, and weekly brief edit recheck / approval / export."""

from __future__ import annotations

import io
import json
from decimal import Decimal
from pathlib import Path

import pytest
from openpyxl import load_workbook

from src.ingestion.sec_client import SECEdgarClient
from src.runtime.change_alerts import ChangeAlertStore
from src.runtime.live_sec import LiveSecService
from src.runtime.mda_driver_rag import (
    ScopedMdaPassage,
    analyze_margin_change_with_mda,
    compare_margin_rag_arms,
)
from src.runtime.weekly_brief import WeeklyBriefStore
from tests.test_live_sec_service import FakeSecClient, TICKER_MAP_FIXTURE
from tests.test_m7_peer_grid import (
    PEPSI_2024_FACTS,
    PEPSI_2024_SUBMISSIONS,
    PEPSI_Q1_2024_HTML,
    PEPSI_Q2_2024_HTML,
    PEPSI_Q2_2024_UNRELATED_AMEND_HTML,
)


def test_m8_change_alerts_100_duplicate_deliveries_and_revision_linking(tmp_path: Path) -> None:
    store = ChangeAlertStore(tmp_path / "alerts")

    # 1. Replay the exact same earnings filing event 100 times -> MUST produce exactly ONE visible alert!
    ev = {
        "accession": "0000858877-26-000185",
        "cik": "0000858877",
        "ticker": "CSCO",
        "company": "CISCO SYSTEMS, INC.",
        "form": "10-Q",
        "filing_date": "2026-11-17",
        "reporting_period_end": "2026-10-24",
        "official_url": "https://www.sec.gov/Archives/edgar/data/858877/000085887726000185/csco-20261024.htm",
        "content_sha256": "sha256:" + "a" * 64,
        "event_role": "authoritative_periodic_filing",
    }
    for _ in range(100):
        store.evaluate_filing_events([ev])
    visible = store.list_alerts(cik="0000858877", visible_only=True)
    assert len(visible) == 1
    assert visible[0]["delivery_count"] == 100
    assert visible[0]["source_accession"] == "0000858877-26-000185"

    # 2. KPI threshold crossing trigger + published value change trigger (with linked revision!)
    prev_grid = {
        "cells": [{
            "cik": "0000858877", "ticker": "CSCO", "company": "CISCO SYSTEMS, INC.",
            "metric_id": "operating_margin", "fiscal_period": "Q2 FY2025",
            "status": "verified", "value": "0.2219", "display_value": "22.19%",
            "source_ids": ["s1"], "operand_accessions": ["0000858877-25-000022"],
        }],
        "sources": [{"id": "s1", "accession": "0000858877-25-000022", "url": "https://sec.gov/orig", "content_sha256": "sha256:" + "b" * 64}],
    }
    curr_grid = {
        "cells": [{
            "cik": "0000858877", "ticker": "CSCO", "company": "CISCO SYSTEMS, INC.",
            "metric_id": "operating_margin", "fiscal_period": "Q2 FY2025",
            "status": "verified", "value": "0.1850", "display_value": "18.50%",
            "source_ids": ["s2"], "operand_accessions": ["0000858877-25-000099"],
            "revision_info": {"reason": "Amended in 10-Q/A (0000858877-25-000099) on 2025-06-01"},
        }],
        "sources": [{"id": "s2", "accession": "0000858877-25-000099", "url": "https://sec.gov/amend", "content_sha256": "sha256:" + "c" * 64}],
    }
    thresh_alerts = store.evaluate_kpi_thresholds(
        curr_grid,
        [{"cik": "0000858877", "metric_id": "operating_margin", "operator": "<", "threshold": "0.20", "label": "Op margin below 20%"}],
    )
    assert len(thresh_alerts) == 1
    assert thresh_alerts[0]["current_value"] == "18.50%"

    change_alerts_1 = store.evaluate_published_value_changes(prev_grid, curr_grid)
    assert len(change_alerts_1) == 1
    assert change_alerts_1[0]["previous_value"] == "22.19%"
    assert change_alerts_1[0]["current_value"] == "18.50%"

    # A subsequent correction creates a linked revision pointing to the earlier alert!
    corrected_grid = json.loads(json.dumps(curr_grid))
    corrected_grid["cells"][0]["value"] = "0.1910"
    corrected_grid["cells"][0]["display_value"] = "19.10%"
    corrected_grid["cells"][0]["operand_accessions"] = ["0000858877-25-000110"]
    change_alerts_2 = store.evaluate_published_value_changes(curr_grid, corrected_grid)
    assert change_alerts_2[0]["linked_revision_of"] == change_alerts_1[0]["alert_id"]


def test_m8_mda_driver_rag_attribution_unverified_driver_and_4arm_comparison() -> None:
    passages = [
        ScopedMdaPassage(
            passage_id="p_boilerplate",
            issuer="CSCO",
            accession="0000858877-25-000022",
            form="10-Q",
            period="Q2 FY2025",
            section="Item 2. Management's Discussion and Analysis",
            text="Total revenue for Q2 FY2025 was $13,991 million compared to Q2 FY2024 operating margin and gross margin overview tables.",
            official_url="https://www.sec.gov/Archives/edgar/data/858877/000085887725000022/csco-20250125.htm",
            content_sha256="sha256:" + "1" * 64,
            is_mda_section=True,
        ),
        ScopedMdaPassage(
            passage_id="p_driver",
            issuer="CSCO",
            accession="0000858877-25-000022",
            form="10-Q",
            period="Q2 FY2025",
            section="Item 2. Management's Discussion and Analysis — Results of Operations",
            text="Operating margin improved by 191 basis points primarily due to favorable product mix in security subscriptions and lower component costs.",
            official_url="https://www.sec.gov/Archives/edgar/data/858877/000085887725000022/csco-20250125.htm",
            content_sha256="sha256:" + "1" * 64,
            is_mda_section=True,
        ),
    ]

    # 1. 4-arm comparison with tight context_budget=1 so statement picks boilerplate while hybrid+rerank & reviewer find driver!
    comp = compare_margin_rag_arms(
        issuer="CSCO",
        metric_id="operating_margin",
        prior_period="Q2 FY2024",
        current_period="Q2 FY2025",
        prior_margin=Decimal("0.2028"),
        current_margin=Decimal("0.2219"),
        passages=passages,
        reviewer_selected_ids=["p_driver"],
        context_budget=1,
        rerank_cap=4,
    )
    assert set(comp["arms"].keys()) == {"statement", "hybrid_statement", "hybrid_statement_rerank", "reviewer_selected"}
    assert comp["arms"]["hybrid_statement_rerank"]["delta_pp"] == "+1.91 pp"
    assert comp["arms"]["hybrid_statement_rerank"]["driver_verified"] is True
    assert comp["arms"]["reviewer_selected"]["driver_verified"] is True

    # 2. If filings establish ONLY the numerical change (no attributable driver passage),
    #    publish exact arithmetic AND explicitly report driver_not_verified_in_filing!
    no_driver = analyze_margin_change_with_mda(
        issuer="CSCO",
        metric_id="operating_margin",
        prior_period="Q2 FY2024",
        current_period="Q2 FY2025",
        prior_margin=Decimal("0.2028"),
        current_margin=Decimal("0.2219"),
        passages=[passages[0]],
        policy="hybrid_statement_rerank",
    )
    assert no_driver["arithmetic_verified"] is True
    assert no_driver["delta_pp"] == "+1.91 pp"
    assert no_driver["driver_verified"] is False
    assert no_driver["driver_status"] == "driver_not_verified_in_filing"
    assert "no attributable management explanation" in no_driver["summary"].casefold()


def test_m8_weekly_brief_edit_recheck_approval_viewer_gating_and_exports(tmp_path: Path) -> None:
    fixtures = {
        SECEdgarClient.TICKER_MAP_URL: json.dumps(TICKER_MAP_FIXTURE).encode("utf-8"),
        "https://data.sec.gov/submissions/CIK0000077476.json": json.dumps(PEPSI_2024_SUBMISSIONS).encode("utf-8"),
        "https://data.sec.gov/api/xbrl/companyfacts/CIK0000077476.json": json.dumps(PEPSI_2024_FACTS).encode("utf-8"),
        "https://www.sec.gov/Archives/edgar/data/77476/000007747624000017/pep-20240323.htm": PEPSI_Q1_2024_HTML,
        "https://www.sec.gov/Archives/edgar/data/77476/000007747624000042/pep-20240615.htm": PEPSI_Q2_2024_HTML,
        "https://www.sec.gov/Archives/edgar/data/77476/000007747624000055/pep-20240615_a.htm": PEPSI_Q2_2024_UNRELATED_AMEND_HTML,
    }
    svc = LiveSecService(root=tmp_path / "m8_brief_svc", client=FakeSecClient(fixtures))
    grid = svc.build_peer_grid(["PEP"], kpis=["operating_cash_flow"], display_quarters=2, knowledge_as_of="2024-08-15")

    bstore = WeeklyBriefStore(tmp_path / "m8_brief_svc")
    draft = bstore.create_draft(
        title="PepsiCo Weekly Cash Flow Brief",
        workspace_id="ws-ir",
        author="analyst@acme.com",
        grid=grid,
        alerts=[],
        management_explanations=[],
    )
    bid = draft["brief_id"]
    assert draft["revisions"][0]["recheck"]["passed"] is True

    # Viewer CANNOT open unapproved draft!
    with pytest.raises(PermissionError):
        bstore.get_brief(bid, viewer_only=True)

    # Analyst edits a number to a hallucinated USD 9,999 million -> recheck FAILS and blocks approval!
    bad_sentences = list(draft["revisions"][0]["sentences"])
    q2 = next(i for i, sentence in enumerate(bad_sentences) if sentence["claim"]["period"] == "Q2 FY2024")
    bad_sentences[q2] = {
        **bad_sentences[q2],
        "text": "PepsiCo operating cash flow for Q2 FY2024 was USD 9,999 million.",
    }
    rev2_bad = bstore.edit_draft(bid, editor="analyst@acme.com", sentences=bad_sentences)
    assert rev2_bad["recheck"]["passed"] is False
    assert rev2_bad["status"] == "RECHECK_FAILED"
    with pytest.raises(ValueError, match="claim recheck failed"):
        bstore.approve_revision(bid, rev2_bad["revision_id"], reviewer="reviewer@acme.com")

    # Analyst fixes edit back to verified USD 2,356 million -> recheck PASSES -> Reviewer approves rev3!
    good_sentences = list(draft["revisions"][0]["sentences"])
    good_sentences[q2] = {
        **good_sentences[q2],
        "text": "PepsiCo standalone Q2 FY2024 operating cash flow was USD 2,356 million (derived from Q2 YTD less Q1).",
    }
    rev3_good = bstore.edit_draft(bid, editor="analyst@acme.com", sentences=good_sentences)
    assert rev3_good["recheck"]["passed"] is True, rev3_good["recheck"]
    approved = bstore.approve_revision(bid, rev3_good["revision_id"], reviewer="reviewer@acme.com")
    assert approved["status"] == "APPROVED"

    # Viewer can now open ONLY the approved revision!
    viewer_view = bstore.get_brief(bid, viewer_only=True)
    assert viewer_view["active_revision"]["revision_id"] == rev3_good["revision_id"]
    assert len(viewer_view["revisions"]) == 1

    # Export print-ready HTML & source-linked XLSX with Weekly Brief sheet
    html_out = WeeklyBriefStore.export_print_ready_html(viewer_view)
    assert "USD 2,356 million" in html_out
    assert "reviewer@acme.com" in html_out

    xlsx_bytes = WeeklyBriefStore.export_brief_xlsx(viewer_view)
    wb = load_workbook(io.BytesIO(xlsx_bytes))
    assert {"Peer Grid", "Operands", "Provenance", "Weekly Brief"} <= set(wb.sheetnames)
