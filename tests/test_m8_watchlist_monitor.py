"""M8 tests: peer-group watchlists by CIK, 15-minute deduplicated polling, 4-timestamp lifecycle tracking, Cisco Nov 12 8-K + Nov 17 10-Q dual-event period linkage, and M7/M8 HTTP API routes."""

from __future__ import annotations

import io
import json
from datetime import UTC, datetime, timedelta
from http.client import HTTPConnection
from pathlib import Path
from threading import Thread

import pytest
from openpyxl import load_workbook

from scripts.run_local_research import LocalResearchServer
from src.agent.specialist_graph import SpecialistResearchGraph
from src.ingestion.sec_client import ReservedIssuerError, SECEdgarClient
from src.runtime.live_sec import LiveSecService
from tests.test_live_sec_service import FakeSecClient, TICKER_MAP_FIXTURE


CISCO_DUAL_EVENT_SUBMISSIONS = {
    "cik": "0000858877",
    "entityType": "operating",
    "name": "CISCO SYSTEMS, INC.",
    "filings": {
        "recent": {
            "accessionNumber": [
                "0000858877-26-000185",  # Nov 17, 2026 10-Q (Q1 FY2027 ended Oct 24, 2026)
                "0000858877-26-000170",  # Nov 12, 2026 8-K Item 2.02 earnings release
            ],
            "filingDate": ["2026-11-17", "2026-11-12"],
            "reportDate": ["2026-10-24", "2026-11-12"],
            "acceptanceDateTime": [
                "2026-11-17T16:12:00.000Z",
                "2026-11-12T21:05:00.000Z",
            ],
            "form": ["10-Q", "8-K"],
            "primaryDocument": ["csco-20261024.htm", "csco-20261112.htm"],
            "items": [[], ["2.02", "9.01"]],
            "primaryDocDescription": ["10-Q", "8-K"],
        },
        "files": [],
    },
}

CISCO_EARNINGS_8K_HTML = b"""
<html><body>
<h3>Item 2.02 Results of Operations and Financial Condition.</h3>
<p>On November 12, 2026, Cisco Systems, Inc. issued a press release announcing financial results for Q1 FY2027 ended October 24, 2026.</p>
</body></html>
"""

CISCO_10Q_HTML = b"""
<html><body>
<h2>Consolidated Balance Sheets</h2>
<table>
  <tr><th>Assets (in millions)</th><th>October 24, 2026</th></tr>
  <tr><td>Total assets</td><td>$ 129,458</td></tr>
</table>
</body></html>
"""

CISCO_FACTS = {
    "cik": 858877,
    "entityName": "CISCO SYSTEMS, INC.",
    "facts": {
        "us-gaap": {
            "Assets": {
                "label": "Assets",
                "units": {
                    "USD": [
                        {
                            "end": "2026-10-24",
                            "val": 129458000000,
                            "accn": "0000858877-26-000185",
                            "fy": 2027,
                            "fp": "Q1",
                            "form": "10-Q",
                            "filed": "2026-11-17",
                        }
                    ]
                },
            }
        }
    },
}

PEPSI_MIN_SUBMISSIONS = {
    "cik": "0000077476",
    "entityType": "operating",
    "name": "PEPSICO INC",
    "filings": {
        "recent": {
            "accessionNumber": ["0000077476-26-000010"],
            "filingDate": ["2026-02-09"],
            "reportDate": ["2025-12-27"],
            "acceptanceDateTime": ["2026-02-09T16:15:00.000Z"],
            "form": ["10-K"],
            "primaryDocument": ["pep-20251227.htm"],
            "items": [[]],
            "primaryDocDescription": ["10-K"],
        },
        "files": [],
    },
}


def _m8_fixtures() -> dict[str, bytes]:
    return {
        SECEdgarClient.TICKER_MAP_URL: json.dumps(TICKER_MAP_FIXTURE).encode("utf-8"),
        "https://data.sec.gov/submissions/CIK0000858877.json": json.dumps(CISCO_DUAL_EVENT_SUBMISSIONS).encode("utf-8"),
        "https://data.sec.gov/api/xbrl/companyfacts/CIK0000858877.json": json.dumps(CISCO_FACTS).encode("utf-8"),
        "https://www.sec.gov/Archives/edgar/data/858877/000085887726000170/csco-20261112.htm": CISCO_EARNINGS_8K_HTML,
        "https://www.sec.gov/Archives/edgar/data/858877/000085887726000185/csco-20261024.htm": CISCO_10Q_HTML,
        "https://data.sec.gov/submissions/CIK0000077476.json": json.dumps(PEPSI_MIN_SUBMISSIONS).encode("utf-8"),
        "https://www.sec.gov/Archives/edgar/data/77476/000007747626000010/pep-20251227.htm": b"<html><body><p>PepsiCo 10-K</p></body></html>",
    }


def test_m8_watchlists_deduplication_15min_cadence_and_cisco_dual_event_period(tmp_path: Path) -> None:
    client = FakeSecClient(_m8_fixtures())
    svc = LiveSecService(root=tmp_path / "m8_wl", client=client)
    monitor = svc.watchlist_monitor(poll_interval_seconds=15 * 60)

    # PFGC is strictly blocked from watchlists
    with pytest.raises(ReservedIssuerError):
        monitor.save_watchlist("Forbidden", ["PFGC"])

    # Save two overlapping watchlists that BOTH contain Cisco (CIK 0000858877)!
    t0 = datetime(2026, 11, 13, 12, 0, 0, tzinfo=UTC)
    wl1 = monitor.save_watchlist("Enterprise Networking", ["CSCO"], now=t0)
    wl2 = monitor.save_watchlist("Mega Cap Core", ["0000858877", "PEP"], now=t0)
    assert wl1["ciks"] == ["0000858877"]
    assert wl2["ciks"] == ["0000077476", "0000858877"]

    # Poll 1 at 2026-11-13 (after Nov 12 8-K, BEFORE Nov 17 10-Q):
    # - Overlapping CIK 0000858877 MUST be fetched ONLY ONCE!
    client.fetched_urls.clear()
    p1 = monitor.poll_watchlists(knowledge_as_of="2026-11-13", now=t0)
    assert p1["watchlist_count"] == 2
    assert p1["unique_ciks_total"] == 2
    assert p1["checked_ciks"] == ["0000077476", "0000858877"]
    csco_sub_fetches = [u for u in client.fetched_urls if "CIK0000858877.json" in u]
    assert len(csco_sub_fetches) == 1
    assert "0000858877-26-000170" in p1["newly_observed_accessions"]
    assert "0000858877-26-000185" not in p1["newly_observed_accessions"]

    # Poll 2 only 5 minutes later -> skipped due to 15-minute cadence!
    p2 = monitor.poll_watchlists(knowledge_as_of="2026-11-13", now=t0 + timedelta(minutes=5))
    assert p2["checked_ciks"] == []
    assert p2["skipped_due_to_interval_ciks"] == ["0000077476", "0000858877"]

    # Poll 3 on 2026-11-18 (after Nov 17 10-Q arrived, >15 minutes later):
    # Cisco's Nov 12 8-K (0000858877-26-000170) AND Nov 17 10-Q (0000858877-26-000185)
    # MUST be linked as TWO source events for the SAME reporting period (2026-10-24)!
    t3 = datetime(2026, 11, 18, 12, 0, 0, tzinfo=UTC)
    p3 = monitor.poll_watchlists(knowledge_as_of="2026-11-18", now=t3)
    assert "0000858877-26-000185" in p3["newly_observed_accessions"]
    csco_grp = next(g for g in p3["period_groups"] if g["cik"] == "0000858877" and g["reporting_period_end"] == "2026-10-24")
    assert csco_grp["dual_source_period"] is True
    assert csco_grp["source_event_count"] == 2
    accs = [e["accession"] for e in csco_grp["events"]]
    assert accs == ["0000858877-26-000170", "0000858877-26-000185"]

    ev_8k, ev_10q = csco_grp["events"]
    assert ev_8k["event_role"] == "earnings_release_8k"
    assert ev_8k["superseded_by_accession"] == "0000858877-26-000185"
    assert ev_10q["event_role"] == "authoritative_periodic_filing"
    # Verify all 4 lifecycle timestamps and preservation of first_observed_at across polls!
    assert ev_8k["acceptance_time"] == "2026-11-12T21:05:00.000Z"
    assert ev_8k["first_observed_at"] == t0.isoformat()
    assert ev_8k["ingestion_completed_at"] is not None
    assert ev_8k["published_at"] is not None
    assert ev_10q["acceptance_time"] == "2026-11-17T16:12:00.000Z"
    assert ev_10q["first_observed_at"] == t3.isoformat()
    assert ev_10q["ingestion_completed_at"] is not None
    assert ev_10q["published_at"] is not None

    # Evidence-backed watchlist brief includes both accessions & dual-source badge
    brief = monitor.build_evidence_brief(wl1["watchlist_id"])
    assert "8-K Earnings + 10-Q Linked" in brief["brief_markdown"]
    assert "0000858877-26-000170" in brief["brief_markdown"]
    assert "0000858877-26-000185" in brief["brief_markdown"]


def test_m7_and_m8_http_endpoints(tmp_path: Path) -> None:
    svc = LiveSecService(root=tmp_path / "m78_api", client=FakeSecClient(_m8_fixtures()))
    with LocalResearchServer(0, SpecialistResearchGraph(), live_sec_service=svc) as server:
        thread = Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            # 1. POST /api/peer-grid (JSON)
            conn = HTTPConnection("127.0.0.1", server.server_port, timeout=15)
            try:
                conn.request(
                    "POST",
                    "/api/peer-grid",
                    json.dumps({"issuers": ["CSCO"], "kpis": ["total_assets"], "display_quarters": 1, "knowledge_as_of": "2026-11-24"}),
                    {"Content-Type": "application/json", "Origin": server.url},
                )
                resp = conn.getresponse()
                assert resp.status == 200
                grid = json.loads(resp.read())
                assert grid["status"] == "VERIFIED"
                assert grid["cells"][0]["display_value"] == "USD 129,458 million"
            finally:
                conn.close()

            # 2. POST /api/peer-grid.xlsx (XLSX download)
            conn = HTTPConnection("127.0.0.1", server.server_port, timeout=15)
            try:
                conn.request(
                    "POST",
                    "/api/peer-grid.xlsx",
                    json.dumps({"issuers": ["CSCO"], "kpis": ["total_assets"], "display_quarters": 1, "knowledge_as_of": "2026-11-24"}),
                    {"Content-Type": "application/json", "Origin": server.url},
                )
                resp = conn.getresponse()
                assert resp.status == 200
                wb = load_workbook(io.BytesIO(resp.read()))
                assert "Peer Grid" in wb.sheetnames
            finally:
                conn.close()

            # 3. POST /api/watchlists -> POST /api/watchlists/poll -> GET /api/watchlists/<id>/brief
            conn = HTTPConnection("127.0.0.1", server.server_port, timeout=15)
            try:
                conn.request(
                    "POST",
                    "/api/watchlists",
                    json.dumps({"name": "Cisco Watch", "issuers": ["CSCO"]}),
                    {"Content-Type": "application/json", "Origin": server.url},
                )
                resp = conn.getresponse()
                assert resp.status == 200
                wl = json.loads(resp.read())
                wid = wl["watchlist_id"]
            finally:
                conn.close()

            conn = HTTPConnection("127.0.0.1", server.server_port, timeout=15)
            try:
                conn.request(
                    "POST",
                    "/api/watchlists/poll",
                    json.dumps({"knowledge_as_of": "2026-11-24", "force": True}),
                    {"Content-Type": "application/json", "Origin": server.url},
                )
                resp = conn.getresponse()
                assert resp.status == 200
                poll = json.loads(resp.read())
                assert poll["unique_ciks_total"] == 1
            finally:
                conn.close()

            conn = HTTPConnection("127.0.0.1", server.server_port, timeout=15)
            try:
                conn.request("GET", f"/api/watchlists/{wid}/brief")
                resp = conn.getresponse()
                assert resp.status == 200
                brief = json.loads(resp.read())
                assert "0000858877-26-000170" in brief["brief_markdown"]
                assert "0000858877-26-000185" in brief["brief_markdown"]
            finally:
                conn.close()
        finally:
            server.shutdown()
            thread.join(timeout=5)
