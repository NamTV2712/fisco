"""Priority 1 (P4-1) Acceptance & Regression Tests: Whole-Question VERIFIED Release Decision.

Runs 100% deterministically in CI using compact pinned Inline XBRL & SEC JSON fixtures
(no .local/ dependency), plus real M14 offline-cache parity checks when available.
"""

from __future__ import annotations

import json
from decimal import Decimal
from pathlib import Path
from unittest.mock import patch

import pytest

from src.ingestion.sec_client import SECEdgarClient
from src.ingestion.sec_corpus import SourceCache
from src.runtime.live_sec import LiveSecService
from src.runtime.peer_grid_export import export_peer_grid_xlsx
from src.runtime.xlsx_recalc import verify_workbook_against_grid
from tests.test_live_sec_service import FakeSecClient

CACHE_M14 = Path(".local/filingscope/m14-sec/cache")


def _ixbrl_doc(
    *,
    cik: str,
    contexts: list[str],
    facts_html: list[str],
    narrative_html: str = "",
) -> bytes:
    body = f"""<html xmlns="http://www.w3.org/1999/xhtml"
 xmlns:ix="http://www.xbrl.org/2013/inlineXBRL"
 xmlns:xbrli="http://www.xbrl.org/2003/instance"
 xmlns:xbrldi="http://xbrl.org/2006/xbrldi"
 xmlns:us-gaap="http://fasb.org/us-gaap/2025"
 xmlns:srt="http://fasb.org/srt/2025"
 xmlns:aapl="http://www.apple.com/2025">
<head><title>Filing</title></head>
<body>
<div style="display:none"><ix:header><ix:resources>
{"".join(contexts)}
<xbrli:unit id="usd"><xbrli:measure>iso4217:USD</xbrli:measure></xbrli:unit>
</ix:resources></ix:header></div>
<table>{"".join(facts_html)}</table>
{narrative_html}
</body></html>"""
    return body.encode("utf-8")


def _ctx(cid: str, cik: str, start: str, end: str, dims: list[tuple[str, str]]) -> str:
    members = "".join(
        f'<xbrldi:explicitMember dimension="{ax}">{mem}</xbrldi:explicitMember>'
        for ax, mem in dims
    )
    seg = f"<xbrli:segment>{members}</xbrli:segment>" if members else ""
    return (
        f'<xbrli:context id="{cid}">'
        f'<xbrli:entity><xbrli:identifier scheme="http://www.sec.gov/CIK">{cik}</xbrli:identifier>{seg}</xbrli:entity>'
        f'<xbrli:period><xbrli:startDate>{start}</xbrli:startDate><xbrli:endDate>{end}</xbrli:endDate></xbrli:period>'
        f"</xbrli:context>"
    )


def _pinned_p1_fixtures(*, include_q3_9m: bool = True, include_msft_tariff: bool = True) -> dict[str, bytes]:
    tickers = {
        "0": {"cik_str": 320193, "ticker": "AAPL", "title": "Apple Inc."},
        "1": {"cik_str": 789019, "ticker": "MSFT", "title": "MICROSOFT CORP"},
    }
    aapl_acc_q1 = "0000320193-25-000008"
    aapl_acc_q2 = "0000320193-25-000057"
    aapl_acc_q3 = "0000320193-25-000073"
    aapl_acc_fy = "0000320193-25-000079"
    msft_acc_q2 = "0000950170-25-010491"

    aapl_recent_acc = [aapl_acc_fy, aapl_acc_q3, aapl_acc_q2, aapl_acc_q1]
    aapl_recent_fdt = ["2025-10-31", "2025-08-01", "2025-05-02", "2025-01-31"]
    aapl_recent_rdt = ["2025-09-27", "2025-06-28", "2025-03-29", "2024-12-28"]
    aapl_recent_frm = ["10-K", "10-Q", "10-Q", "10-Q"]
    aapl_recent_doc = ["aapl-20250927.htm", "aapl-20250628.htm", "aapl-20250329.htm", "aapl-20241228.htm"]
    if not include_q3_9m:
        aapl_recent_acc = [aapl_acc_fy, aapl_acc_q2, aapl_acc_q1]
        aapl_recent_fdt = ["2025-10-31", "2025-05-02", "2025-01-31"]
        aapl_recent_rdt = ["2025-09-27", "2025-03-29", "2024-12-28"]
        aapl_recent_frm = ["10-K", "10-Q", "10-Q"]
        aapl_recent_doc = ["aapl-20250927.htm", "aapl-20250329.htm", "aapl-20241228.htm"]

    aapl_sub = {
        "cik": "0000320193",
        "name": "Apple Inc.",
        "tickers": ["AAPL"],
        "filings": {
            "recent": {
                "accessionNumber": aapl_recent_acc,
                "filingDate": aapl_recent_fdt,
                "reportDate": aapl_recent_rdt,
                "acceptanceDateTime": [f"{d}T16:30:00.000Z" for d in aapl_recent_fdt],
                "form": aapl_recent_frm,
                "primaryDocument": aapl_recent_doc,
                "items": [[] for _ in aapl_recent_acc],
                "primaryDocDescription": aapl_recent_frm,
            },
            "files": [],
        },
    }
    aapl_facts = {
        "cik": 320193,
        "entityName": "Apple Inc.",
        "facts": {
            "us-gaap": {
                "RevenueFromContractWithCustomerExcludingAssessedTax": {
                    "label": "Revenue",
                    "units": {
                        "USD": [
                            {"start": "2024-09-29", "end": "2024-12-28", "val": 124300000000, "accn": aapl_acc_q1, "fy": 2025, "fp": "Q1", "form": "10-Q", "filed": "2025-01-31"},
                            {"start": "2024-12-29", "end": "2025-03-29", "val": 95359000000, "accn": aapl_acc_q2, "fy": 2025, "fp": "Q2", "form": "10-Q", "filed": "2025-05-02"},
                            {"start": "2025-03-30", "end": "2025-06-28", "val": 94036000000, "accn": aapl_acc_q3, "fy": 2025, "fp": "Q3", "form": "10-Q", "filed": "2025-08-01"},
                            {"start": "2024-09-29", "end": "2025-09-27", "val": 416161000000, "accn": aapl_acc_fy, "fy": 2025, "fp": "FY", "form": "10-K", "filed": "2025-10-31"},
                        ]
                    },
                }
            }
        },
    }

    msft_sub = {
        "cik": "0000789019",
        "name": "MICROSOFT CORP",
        "tickers": ["MSFT"],
        "filings": {
            "recent": {
                "accessionNumber": [msft_acc_q2],
                "filingDate": ["2025-01-29"],
                "reportDate": ["2024-12-31"],
                "acceptanceDateTime": ["2025-01-29T16:30:00.000Z"],
                "form": ["10-Q"],
                "primaryDocument": ["msft-20241231.htm"],
                "items": [[]],
                "primaryDocDescription": ["10-Q"],
            },
            "files": [],
        },
    }
    msft_facts = {
        "cik": 789019,
        "entityName": "MICROSOFT CORP",
        "facts": {
            "us-gaap": {
                "RevenueFromContractWithCustomerExcludingAssessedTax": {
                    "label": "Revenue",
                    "units": {
                        "USD": [
                            {"start": "2024-10-01", "end": "2024-12-31", "val": 69632000000, "accn": msft_acc_q2, "fy": 2025, "fp": "Q2", "form": "10-Q", "filed": "2025-01-29"},
                        ]
                    },
                }
            }
        },
    }

    q1_html = _ixbrl_doc(
        cik="0000320193",
        contexts=[_ctx("c_q1_svc", "0000320193", "2024-09-29", "2024-12-28", [("srt:ProductOrServiceAxis", "us-gaap:ServiceMember")])],
        facts_html=[
            '<tr><td>Services</td><td><ix:nonFraction id="q1_svc" name="us-gaap:RevenueFromContractWithCustomerExcludingAssessedTax" contextRef="c_q1_svc" unitRef="usd" scale="6">26,340</ix:nonFraction></td></tr>'
        ],
    )
    q2_html = _ixbrl_doc(
        cik="0000320193",
        contexts=[
            _ctx("c_q2_svc", "0000320193", "2024-12-29", "2025-03-29", [("srt:ProductOrServiceAxis", "us-gaap:ServiceMember")]),
            _ctx("c_q2_cn", "0000320193", "2024-12-29", "2025-03-29", [("us-gaap:StatementBusinessSegmentsAxis", "aapl:GreaterChinaSegmentMember")]),
            _ctx("c_q2_jp", "0000320193", "2024-12-29", "2025-03-29", [("us-gaap:StatementBusinessSegmentsAxis", "aapl:JapanSegmentMember")]),
        ],
        facts_html=[
            '<tr><td>Services</td><td><ix:nonFraction id="q2_svc" name="us-gaap:RevenueFromContractWithCustomerExcludingAssessedTax" contextRef="c_q2_svc" unitRef="usd" scale="6">26,645</ix:nonFraction></td></tr>',
            '<tr><td>Greater China</td><td><ix:nonFraction id="q2_cn" name="us-gaap:RevenueFromContractWithCustomerExcludingAssessedTax" contextRef="c_q2_cn" unitRef="usd" scale="6">16,002</ix:nonFraction></td></tr>',
            '<tr><td>Japan</td><td><ix:nonFraction id="q2_jp" name="us-gaap:RevenueFromContractWithCustomerExcludingAssessedTax" contextRef="c_q2_jp" unitRef="usd" scale="6">7,298</ix:nonFraction></td></tr>',
        ],
        narrative_html=(
            "<h2>PART II — OTHER INFORMATION</h2><h3>Item 1A. Risk Factors</h3>"
            "<p>Tariffs and trade restrictions may materially adversely affect the Company's revenue, gross margin, and supply chain operations.</p>"
        ),
    )
    q3_html = _ixbrl_doc(
        cik="0000320193",
        contexts=[
            _ctx("c_9m_svc", "0000320193", "2024-09-29", "2025-06-28", [("srt:ProductOrServiceAxis", "us-gaap:ServiceMember")]),
        ],
        facts_html=[
            '<tr><td>Services (9M)</td><td><ix:nonFraction id="q3_9m_svc" name="us-gaap:RevenueFromContractWithCustomerExcludingAssessedTax" contextRef="c_9m_svc" unitRef="usd" scale="6">80,408</ix:nonFraction></td></tr>',
        ],
    )
    fy_html = _ixbrl_doc(
        cik="0000320193",
        contexts=[
            _ctx("c_fy_svc", "0000320193", "2024-09-29", "2025-09-27", [("srt:ProductOrServiceAxis", "us-gaap:ServiceMember")]),
        ],
        facts_html=[
            '<tr><td>Services (FY)</td><td><ix:nonFraction id="fy_svc" name="us-gaap:RevenueFromContractWithCustomerExcludingAssessedTax" contextRef="c_fy_svc" unitRef="usd" scale="6">109,158</ix:nonFraction></td></tr>',
        ],
    )
    msft_html = _ixbrl_doc(
        cik="0000789019",
        contexts=[],
        facts_html=[],
        narrative_html=(
            "<h2>PART II — OTHER INFORMATION</h2><h3>Item 1A. Risk Factors</h3>"
            "<p>International trade policies and tariffs could adversely affect our global cloud hardware costs and revenue.</p>"
            if include_msft_tariff
            else "<h2>PART II — OTHER INFORMATION</h2><h3>Item 1A. Risk Factors</h3><p>General software competition risks.</p>"
        ),
    )

    return {
        SECEdgarClient.TICKER_MAP_URL: json.dumps(tickers).encode("utf-8"),
        "https://data.sec.gov/submissions/CIK0000320193.json": json.dumps(aapl_sub).encode("utf-8"),
        "https://data.sec.gov/api/xbrl/companyfacts/CIK0000320193.json": json.dumps(aapl_facts).encode("utf-8"),
        "https://data.sec.gov/submissions/CIK0000789019.json": json.dumps(msft_sub).encode("utf-8"),
        "https://data.sec.gov/api/xbrl/companyfacts/CIK0000789019.json": json.dumps(msft_facts).encode("utf-8"),
        f"https://www.sec.gov/Archives/edgar/data/320193/{aapl_acc_q1.replace('-', '')}/aapl-20241228.htm": q1_html,
        f"https://www.sec.gov/Archives/edgar/data/320193/{aapl_acc_q2.replace('-', '')}/aapl-20250329.htm": q2_html,
        f"https://www.sec.gov/Archives/edgar/data/320193/{aapl_acc_q3.replace('-', '')}/aapl-20250628.htm": q3_html,
        f"https://www.sec.gov/Archives/edgar/data/320193/{aapl_acc_fy.replace('-', '')}/aapl-20250927.htm": fy_html,
        f"https://www.sec.gov/Archives/edgar/data/789019/{msft_acc_q2.replace('-', '')}/msft-20241231.htm": msft_html,
    }


def test_p4_1_q4_services_derives_fy_minus_9m_and_never_releases_364d_full_year(tmp_path: Path):
    """Q4 Services derives FY ($109,158M) - 9M ($80,408M) = $28,750M in EN & VI, exports live Excel, and abstains if 9M is missing."""
    svc = LiveSecService(root=tmp_path / "full", client=FakeSecClient(_pinned_p1_fixtures(include_q3_9m=True)))
    r_en = svc.answer_live_question("What was Apple's Services revenue in Q4 FY2025?", knowledge_as_of="2026-03-31", language="en")
    r_vi = svc.answer_live_question("Doanh thu Services của Apple Q4 FY2025 là bao nhiêu?", knowledge_as_of="2026-03-31", language="vi")

    assert r_en["status"] == "VERIFIED"
    assert r_vi["status"] == "VERIFIED"
    assert r_en["plan_sha256"] == r_vi["plan_sha256"]
    cell = r_en["cells"][0]
    assert Decimal(cell["value"]) == Decimal("28750000000")
    assert cell["derivation_method"] == "annual_minus_nine_months"
    assert cell["duration_days"] == 91
    assert set(cell["operand_accessions"]) == {"0000320193-25-000079", "0000320193-25-000073"}
    assert r_en["status_label"] == "VERIFIED · 1/1 cells"
    assert cell["cell_id"] in r_en["chart_spec"]["why_this_number"]

    # Excel round-trip recalculates FY - 9M with ZERO mismatches
    grid = {"schema": "filingscope-peer-grid-v1", "status": "VERIFIED", "knowledge_as_of": "2026-03-31",
            "cells": r_en["cells"], "sources": r_en["sources"]}
    recalc = verify_workbook_against_grid(export_peer_grid_xlsx(grid), grid, use_libreoffice_if_available=False)
    assert recalc["passed"] is True
    assert recalc["mismatches"] == []

    # Without Q3 9M filing, MUST NOT release 364-day FY $109,158M as Q4!
    svc_no_9m = LiveSecService(root=tmp_path / "no9m", client=FakeSecClient(_pinned_p1_fixtures(include_q3_9m=False)))
    r_no9m = svc_no_9m.answer_live_question("What was Apple's Services revenue in Q4 FY2025?", knowledge_as_of="2026-03-31")
    assert r_no9m["status"] != "VERIFIED"
    assert r_no9m["cells"] == []


def test_p4_1_geography_japan_services_china_intersection_and_unknown_geography(tmp_path: Path):
    """Japan resolves $7,298M in EN & VI; Services × Greater China and unknown Brazil MUST ABSTAIN (never consolidated/global)."""
    svc = LiveSecService(root=tmp_path, client=FakeSecClient(_pinned_p1_fixtures()))

    jp_en = svc.answer_live_question("What was Apple's revenue in Japan in Q2 FY2025?", knowledge_as_of="2026-03-31", language="en")
    jp_vi = svc.answer_live_question("Doanh thu Apple tại Nhật Bản Q2 FY2025 là bao nhiêu?", knowledge_as_of="2026-03-31", language="vi")
    assert jp_en["status"] == "VERIFIED"
    assert jp_vi["status"] == "VERIFIED"
    assert jp_en["plan_sha256"] == jp_vi["plan_sha256"]
    assert Decimal(jp_en["cells"][0]["value"]) == Decimal("7298000000")

    # Multi-dimension intersection NOT disclosed in filing -> MUST NOT return global Services $26,645M!
    sc_en = svc.answer_live_question("What was Apple's Services revenue in Greater China in Q2 FY2025?", knowledge_as_of="2026-03-31", language="en")
    sc_vi = svc.answer_live_question("Doanh thu Services của Apple tại Trung Quốc Q2 FY2025 là bao nhiêu?", knowledge_as_of="2026-03-31", language="vi")
    assert sc_en["status"] == "ABSTAIN"
    assert sc_vi["status"] == "ABSTAIN"
    assert sc_en["plan_sha256"] == sc_vi["plan_sha256"]
    assert sc_en["cells"] == []

    # Unknown geography (Brazil) -> retains scope and abstains, NEVER returns consolidated $95,359M!
    br_en = svc.answer_live_question("What was Apple's revenue in Brazil in Q2 FY2025?", knowledge_as_of="2026-03-31", language="en")
    br_vi = svc.answer_live_question("Doanh thu Apple tại Brazil Q2 FY2025 là bao nhiêu?", knowledge_as_of="2026-03-31", language="vi")
    assert br_en["status"] == "ABSTAIN"
    assert br_vi["status"] == "ABSTAIN"
    assert br_en["plan_sha256"] == br_vi["plan_sha256"]
    assert br_en["plan"]["dimensions"] == [["geography", "Brazil"]]
    assert br_en["cells"] == []


def test_p4_1_two_quarter_partial_coverage_and_currency_mismatch_never_verified(tmp_path: Path):
    """Two-quarter request reports 2/2 when both exist and PARTIAL 1/2 when one is missing; EUR reports currency_mismatch."""
    svc = LiveSecService(root=tmp_path, client=FakeSecClient(_pinned_p1_fixtures()))

    both_en = svc.answer_live_question("What was Apple's Services revenue in Q1 and Q2 FY2025?", knowledge_as_of="2026-03-31", language="en")
    both_vi = svc.answer_live_question("Doanh thu Services của Apple trong Q1 và Q2 FY2025 là bao nhiêu?", knowledge_as_of="2026-03-31", language="vi")
    assert both_en["status"] == "VERIFIED"
    assert both_vi["status"] == "VERIFIED"
    assert both_en["plan_sha256"] == both_vi["plan_sha256"]
    assert both_en["request_coverage"] == {"verified": 2, "requested": 2}
    assert both_en["status_label"] == "VERIFIED · 2/2 cells"

    partial = svc.answer_live_question("What was Apple's Services revenue in Q2 FY2025 and Q2 FY2030?", knowledge_as_of="2026-03-31", language="en")
    assert partial["status"] == "PARTIAL"
    assert partial["request_coverage"] == {"verified": 1, "requested": 2}
    assert partial["verified_cells"] == 1
    assert partial["requested_cells"] == 2
    assert partial["status_label"] == "PARTIAL · 1/2 cells"

    # EUR requested for dimensional Services AND consolidated revenue -> explicit currency_mismatch (NEVER VERIFIED USD!)
    eur_dim_en = svc.answer_live_question("What was Apple's Services revenue in Q2 FY2025 in EUR?", knowledge_as_of="2026-03-31", language="en")
    eur_dim_vi = svc.answer_live_question("Doanh thu Services của Apple Q2 FY2025 bằng EUR là bao nhiêu?", knowledge_as_of="2026-03-31", language="vi")
    assert eur_dim_en["status"] == "ABSTAIN"
    assert eur_dim_vi["status"] == "ABSTAIN"
    assert eur_dim_en["plan_sha256"] == eur_dim_vi["plan_sha256"]
    assert "currency_mismatch" in (eur_dim_en.get("verification") or {}).get("reason_codes", ())
    assert "EUR" in eur_dim_en["answer"] and "USD" in eur_dim_en["answer"]

    eur_cons = svc.answer_live_question("What was Apple's total revenue in Q2 FY2025 in EUR?", knowledge_as_of="2026-03-31", language="en")
    assert eur_cons["status"] != "VERIFIED"
    assert "currency_mismatch" in (eur_cons.get("verification") or {}).get("reason_codes", ())


def test_p4_1_narrative_future_period_withheld_and_multi_issuer_requires_each_issuer(tmp_path: Path):
    """Q2 FY2030 tariff question abstains (never returns Q2 FY2025); multi-issuer narrative requires both issuers' evidence."""
    svc_both = LiveSecService(root=tmp_path / "both", client=FakeSecClient(_pinned_p1_fixtures(include_msft_tariff=True)))

    fut_en = svc_both.answer_live_question("What did Apple say about tariff risks in Q2 FY2030?", knowledge_as_of="2025-05-05", language="en")
    fut_vi = svc_both.answer_live_question("Apple nói gì về rủi ro thuế quan Q2 FY2030?", knowledge_as_of="2025-05-05", language="vi")
    assert fut_en["status"] == "ABSTAIN"
    assert fut_vi["status"] == "ABSTAIN"
    assert fut_en["plan_sha256"] == fut_vi["plan_sha256"]
    assert fut_en.get("narrative_claims", []) == []

    # Both Apple and Microsoft disclose tariffs -> VERIFIED 2/2 citing BOTH filings!
    cmp_ok = svc_both.answer_live_question(
        "Compare what Apple and Microsoft said about tariff risks in Q2 FY2025",
        knowledge_as_of="2026-03-31",
        language="en",
    )
    assert cmp_ok["status"] == "VERIFIED"
    assert cmp_ok["request_coverage"] == {"verified": 2, "requested": 2}
    cited_accs = {c["accession"] for c in cmp_ok["narrative_claims"]}
    assert cited_accs == {"0000320193-25-000057", "0000950170-25-010491"}

    # When Microsoft has NO tariff disclosure -> PARTIAL 1/2 (NEVER VERIFIED citing only Apple!)
    svc_one = LiveSecService(root=tmp_path / "one", client=FakeSecClient(_pinned_p1_fixtures(include_msft_tariff=False)))
    cmp_part = svc_one.answer_live_question(
        "Compare what Apple and Microsoft said about tariff risks in Q2 FY2025",
        knowledge_as_of="2026-03-31",
        language="en",
    )
    assert cmp_part["status"] == "PARTIAL"
    assert cmp_part["request_coverage"] == {"verified": 1, "requested": 2}
    assert cmp_part["status_label"] == "PARTIAL · 1/2 items"


@pytest.mark.skipif(not CACHE_M14.is_dir(), reason="Requires local M14 offline SEC cache")
def test_p4_1_real_m14_cache_apple_q4_fy23_25_japan_and_currency_regressions(tmp_path: Path):
    """Verify exact real-filing numbers on cached Apple FY2023-FY2025 filings."""
    with patch("socket.socket.connect", side_effect=OSError("offline")):
        svc = LiveSecService(root=tmp_path, client=None)
        svc.cache = SourceCache(CACHE_M14, None)
        for fy, expected in [(2023, "22314000000"), (2024, "24972000000"), (2025, "28750000000")]:
            res = svc.answer_live_question(f"What was Apple's Services revenue in Q4 FY{fy}?", knowledge_as_of="2026-03-31")
            assert res["status"] == "VERIFIED"
            assert Decimal(res["cells"][0]["value"]) == Decimal(expected)
        jp = svc.answer_live_question("Doanh thu Apple tại Nhật Bản Q2 FY2025 là bao nhiêu?", knowledge_as_of="2026-03-31", language="vi")
        assert jp["status"] == "VERIFIED"
        assert Decimal(jp["cells"][0]["value"]) == Decimal("7298000000")
        eur = svc.answer_live_question("What was Apple's Services revenue in Q2 FY2025 in EUR?", knowledge_as_of="2026-03-31")
        assert eur["status"] == "ABSTAIN"
        assert "currency_mismatch" in (eur.get("verification") or {}).get("reason_codes", ())
