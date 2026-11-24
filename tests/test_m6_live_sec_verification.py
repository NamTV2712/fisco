"""M6 exit-gate tests: explicit-period vs latest routing, 4-cell EN/VI peer plans, strict HTML/XBRL fact binding, evidence-vs-telemetry separation, missing peer, wrong unit, and post-cutoff amendment guards."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from src.ingestion.sec_client import SECEdgarClient
from src.runtime.live_sec import LiveSecService
from tests.test_live_sec_service import FakeSecClient, TICKER_MAP_FIXTURE


CISCO_MULTI_SUBMISSIONS = {
    "cik": "0000858877",
    "entityType": "operating",
    "name": "CISCO SYSTEMS, INC.",
    "filings": {
        "recent": {
            "accessionNumber": [
                "0000858877-26-000185",  # Q1 FY2027 (latest)
                "0000858877-25-000099",  # Post-cutoff 10-Q/A amending Q2 FY2025 (filed 2025-06-01)
                "0000858877-25-000022",  # Original Q2 FY2025 10-Q (filed 2025-02-18)
            ],
            "filingDate": ["2026-11-17", "2025-06-01", "2025-02-18"],
            "reportDate": ["2026-10-24", "2025-01-25", "2025-01-25"],
            "acceptanceDateTime": [
                "2026-11-17T16:12:00.000Z",
                "2025-06-01T16:00:00.000Z",
                "2025-02-18T16:05:00.000Z",
            ],
            "form": ["10-Q", "10-Q/A", "10-Q"],
            "primaryDocument": ["csco-20261024.htm", "csco-20250125_a.htm", "csco-20250125.htm"],
            "items": [[], [], []],
            "primaryDocDescription": ["10-Q", "10-Q/A", "10-Q"],
        },
        "files": [],
    },
}

CISCO_MULTI_FACTS = {
    "cik": 858877,
    "entityName": "CISCO SYSTEMS, INC.",
    "facts": {
        "us-gaap": {
            "Revenues": {
                "label": "Revenues",
                "units": {
                    "USD": [
                        {
                            "start": "2024-10-27",
                            "end": "2025-01-25",
                            "val": 13991000000,
                            "accn": "0000858877-25-000022",
                            "fy": 2025,
                            "fp": "Q2",
                            "form": "10-Q",
                            "filed": "2025-02-18",
                        },
                        {
                            "start": "2024-10-27",
                            "end": "2025-01-25",
                            "val": 14050000000,
                            "accn": "0000858877-25-000099",
                            "fy": 2025,
                            "fp": "Q2",
                            "form": "10-Q/A",
                            "filed": "2025-06-01",
                        },
                        {
                            "start": "2026-07-26",
                            "end": "2026-10-24",
                            "val": 14800000000,
                            "accn": "0000858877-26-000185",
                            "fy": 2027,
                            "fp": "Q1",
                            "form": "10-Q",
                            "filed": "2026-11-17",
                        },
                    ]
                },
            },
            "OperatingIncomeLoss": {
                "label": "Operating Income (Loss)",
                "units": {
                    "USD": [
                        {
                            "start": "2024-10-27",
                            "end": "2025-01-25",
                            "val": 3104000000,
                            "accn": "0000858877-25-000022",
                            "fy": 2025,
                            "fp": "Q2",
                            "form": "10-Q",
                            "filed": "2025-02-18",
                        },
                    ]
                },
            },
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
                        },
                    ]
                },
            },
        }
    },
}

CISCO_Q2_2025_HTML = b"""
<html><body>
<h2>Consolidated Statements of Operations</h2>
<table>
  <tr><th>(in millions)</th><th>January 25, 2025</th><th>January 27, 2024</th></tr>
  <tr><td>Total revenue</td><td>$ 13,991</td><td>$ 12,791</td></tr>
  <tr><td>Operating income</td><td>$ 3,104</td><td>$ 2,950</td></tr>
</table>
</body></html>
"""

# HTML intentionally missing any matching financial table/value to test NO loose HTML fallback!
CISCO_Q2_2025_AMENDED_HTML_NO_TABLE = b"""
<html><body>
<h2>Item 2. Management Discussion</h2>
<p>This filing amends a footnote disclosure and does not reproduce the income statement table.</p>
</body></html>
"""

# Inline XBRL HTML for Q1 FY2027
CISCO_Q1_2027_IXBRL_HTML = b"""
<html xmlns:ix="http://www.xbrl.org/2013/inlineXBRL" xmlns:xbrli="http://www.xbrl.org/2003/instance">
<head>
<xbrli:context id="c_inst"><xbrli:period><xbrli:instant>2026-10-24</xbrli:instant></xbrli:period></xbrli:context>
<xbrli:unit id="u_usd"><xbrli:measure>iso4217:USD</xbrli:measure></xbrli:unit>
</head>
<body>
<h2>Consolidated Balance Sheets</h2>
<table>
  <tr><th>Assets (in millions)</th><th>October 24, 2026</th></tr>
  <tr><td>Total assets</td><td><ix:nonFraction name="us-gaap:Assets" contextRef="c_inst" unitRef="u_usd" scale="6">129,458</ix:nonFraction></td></tr>
</table>
</body></html>
"""

PEPSI_MULTI_SUBMISSIONS = {
    "cik": "0000077476",
    "entityType": "operating",
    "name": "PEPSICO INC",
    "filings": {
        "recent": {
            "accessionNumber": ["0000077476-25-000044"],
            "filingDate": ["2025-07-17"],
            "reportDate": ["2025-06-14"],
            "acceptanceDateTime": ["2025-07-17T11:00:00.000Z"],
            "form": ["10-Q"],
            "primaryDocument": ["pep-20250614.htm"],
            "items": [[]],
            "primaryDocDescription": ["10-Q"],
        },
        "files": [],
    },
}

PEPSI_MULTI_FACTS = {
    "cik": 77476,
    "entityName": "PEPSICO INC",
    "facts": {
        "us-gaap": {
            "Revenues": {
                "label": "Net Revenue",
                "units": {
                    "USD": [
                        {
                            "start": "2025-03-23",
                            "end": "2025-06-14",
                            "val": 22726000000,
                            "accn": "0000077476-25-000044",
                            "fy": 2025,
                            "fp": "Q2",
                            "form": "10-Q",
                            "filed": "2025-07-17",
                        },
                    ]
                },
            },
            "OperatingIncomeLoss": {
                "label": "Operating Profit",
                "units": {
                    "USD": [
                        {
                            "start": "2025-03-23",
                            "end": "2025-06-14",
                            "val": 3890000000,
                            "accn": "0000077476-25-000044",
                            "fy": 2025,
                            "fp": "Q2",
                            "form": "10-Q",
                            "filed": "2025-07-17",
                        },
                    ]
                },
            },
        }
    },
}

PEPSI_Q2_2025_HTML = b"""
<html><body>
<h2>Condensed Consolidated Statement of Income</h2>
<table>
  <tr><th>(in millions)</th><th>12 Weeks Ended June 14, 2025</th></tr>
  <tr><td>Net Revenue</td><td>$ 22,726</td></tr>
  <tr><td>Operating Profit</td><td>$ 3,890</td></tr>
</table>
</body></html>
"""


def _m6_fixtures() -> dict[str, bytes]:
    return {
        SECEdgarClient.TICKER_MAP_URL: json.dumps(TICKER_MAP_FIXTURE).encode("utf-8"),
        "https://data.sec.gov/submissions/CIK0000858877.json": json.dumps(CISCO_MULTI_SUBMISSIONS).encode("utf-8"),
        "https://data.sec.gov/api/xbrl/companyfacts/CIK0000858877.json": json.dumps(CISCO_MULTI_FACTS).encode("utf-8"),
        "https://www.sec.gov/Archives/edgar/data/858877/000085887725000022/csco-20250125.htm": CISCO_Q2_2025_HTML,
        "https://www.sec.gov/Archives/edgar/data/858877/000085887725000099/csco-20250125_a.htm": CISCO_Q2_2025_AMENDED_HTML_NO_TABLE,
        "https://www.sec.gov/Archives/edgar/data/858877/000085887726000185/csco-20261024.htm": CISCO_Q1_2027_IXBRL_HTML,
        "https://data.sec.gov/submissions/CIK0000077476.json": json.dumps(PEPSI_MULTI_SUBMISSIONS).encode("utf-8"),
        "https://data.sec.gov/api/xbrl/companyfacts/CIK0000077476.json": json.dumps(PEPSI_MULTI_FACTS).encode("utf-8"),
        "https://www.sec.gov/Archives/edgar/data/77476/000007747625000044/pep-20250614.htm": PEPSI_Q2_2025_HTML,
    }


def test_m6_explicit_period_never_substitutes_latest_and_handles_post_cutoff_amendment(tmp_path: Path) -> None:
    svc = LiveSecService(root=tmp_path / "m6_period", client=FakeSecClient(_m6_fixtures()))

    # 1. Explicit Q2 FY2025 at cutoff 2025-05-01 MUST return original 10-Q ($13,991M),
    #    NEVER substituting latest Q1 FY2027 ($14,800M) and NEVER leaking the 2025-06-01 10-Q/A ($14,050M)!
    pre_amend = svc.answer_live_question("What was Cisco's revenue for Q2 FY2025?", knowledge_as_of="2025-05-01")
    assert pre_amend["status"] == "VERIFIED"
    assert pre_amend["selected_accession"] == "0000858877-25-000022"
    assert "USD 13,991 million" in pre_amend["answer"]
    assert pre_amend["cells"][0]["period_start"] == "2024-10-27"
    assert pre_amend["cells"][0]["period_end"] == "2025-01-25"
    assert pre_amend["cells"][0]["duration_days"] == 91
    assert pre_amend["sources"][0]["locator_type"] == "html_table_cell"
    assert pre_amend["sources"][0]["table_row"] == 1
    assert pre_amend["sources"][0]["table_column"] == 1

    # 2. Cutoff after 2025-06-01 picks up the 10-Q/A under default latest-known-by-cutoff,
    #    and because the amended HTML has NO matching table cell, it MUST emit xbrl_fact (NO loose HTML fallback!).
    post_amend = svc.answer_live_question("What was Cisco's revenue for Q2 FY2025?", knowledge_as_of="2025-08-01")
    assert post_amend["status"] == "VERIFIED"
    assert post_amend["selected_accession"] == "0000858877-25-000099"
    assert "USD 14,050 million" in post_amend["answer"]
    assert post_amend["sources"][0]["locator_type"] == "xbrl_fact"
    assert post_amend["sources"][0]["binding_method"] == "xbrl_company_facts_only"
    assert post_amend["sources"][0]["table_row"] is None
    assert post_amend["sources"][0]["quoted_span"] is None

    # 3. "As originally reported" preserves original $13,991M even after 2025-06-01!
    as_orig = svc.answer_live_question(
        "What was Cisco's revenue for Q2 FY2025 as originally reported?",
        knowledge_as_of="2025-08-01",
    )
    assert as_orig["status"] == "VERIFIED"
    assert as_orig["selected_accession"] == "0000858877-25-000022"
    assert "USD 13,991 million" in as_orig["answer"]

    # 4. Missing explicit period (Q3 FY2024) MUST ABSTAIN — never substitute latest!
    missing_q = svc.answer_live_question("What was Cisco's revenue for Q3 FY2024?", knowledge_as_of="2026-11-24")
    assert missing_q["status"] == "ABSTAIN"
    assert missing_q["cells"][0]["status"] == "missing"

    # 5. Unspecified period (no explicit period and no 'latest') MUST ABSTAIN — never silently call resolve_latest!
    unspec = svc.answer_live_question("What was Cisco's revenue?", knowledge_as_of="2026-11-24")
    assert unspec["status"] == "ABSTAIN"
    assert unspec["cells"][0]["reason"] == "explicit_period_or_latest_required"


def test_m6_four_cell_comparison_bilingual_plan_equivalence_and_fiscal_dates(tmp_path: Path) -> None:
    svc = LiveSecService(root=tmp_path / "m6_compare", client=FakeSecClient(_m6_fixtures()))

    q_en = "Compare Cisco and PepsiCo revenue and operating margin for Q2 FY2025"
    q_vi = "So sánh doanh thu và biên lợi nhuận hoạt động quý 2 năm tài chính 2025 của PepsiCo và Cisco"

    plan_en, _, _, _ = svc.plan_live_question(q_en, knowledge_as_of="2025-08-01")
    plan_vi, _, _, _ = svc.plan_live_question(q_vi, knowledge_as_of="2025-08-01")

    # Exact language-independent plan parity & 4 required cells
    assert plan_en.to_canonical_dict() == plan_vi.to_canonical_dict()
    assert plan_en.plan_sha256() == plan_vi.plan_sha256()
    assert len(plan_en.required_cells) == 4
    assert plan_en.operation == "compare"
    assert plan_en.entities == ("CSCO", "PEP")
    assert plan_en.metrics == ("operating_margin", "revenue")

    # Run at cutoff 2025-07-31 (both original Q2 FY2025 10-Qs filed, Cisco 10-Q/A also filed; use as-originally-reported for exact 13991/3104)
    res = svc.answer_live_question(
        "Compare Cisco and PepsiCo revenue and operating margin for Q2 FY2025 as originally reported",
        knowledge_as_of="2025-08-01",
    )
    assert res["status"] == "VERIFIED"
    assert len(res["cells"]) == 4
    by_key = {(c["ticker"], c["metric_id"]): c for c in res["cells"]}
    assert by_key[("CSCO", "revenue")]["status"] == "verified"
    assert by_key[("CSCO", "revenue")]["period_start"] == "2024-10-27"
    assert by_key[("CSCO", "revenue")]["period_end"] == "2025-01-25"
    assert by_key[("CSCO", "revenue")]["duration_days"] == 91
    assert by_key[("CSCO", "operating_margin")]["display_value"] == "22.19%"

    assert by_key[("PEP", "revenue")]["status"] == "verified"
    assert by_key[("PEP", "revenue")]["period_start"] == "2025-03-23"
    assert by_key[("PEP", "revenue")]["period_end"] == "2025-06-14"
    assert by_key[("PEP", "revenue")]["duration_days"] == 84
    assert by_key[("PEP", "operating_margin")]["display_value"] == "17.12%"

    # Unequal quarter lengths (91d vs 84d) flagged and rankings suppressed!
    assert "unequal_quarter_length" in res["comparability_flags"]
    assert res["ranking_suppressed"] is True


def test_m6_missing_peer_and_wrong_unit_never_verify_and_preserve_partial_grid(tmp_path: Path) -> None:
    svc = LiveSecService(root=tmp_path / "m6_guards", client=FakeSecClient(_m6_fixtures()))

    # Missing peer: Cisco cell verifies in partial grid, MissingPeerCorp is missing, question ABSTAINS!
    missing_peer = svc.answer_live_question(
        "Compare Cisco and FakePeerCorp revenue for Q2 FY2025",
        knowledge_as_of="2025-05-01",
    )
    assert missing_peer["status"] == "ABSTAIN"
    assert len(missing_peer["cells"]) == 2
    by_q = {c["issuer_query"]: c for c in missing_peer["cells"]}
    assert by_q["CSCO"]["status"] == "verified"
    assert by_q["FakePeerCorp"]["status"] == "missing"
    assert by_q["FakePeerCorp"]["reason"] == "missing_peer"

    # Wrong unit / currency: requesting EUR when Cisco reports USD MUST ABSTAIN as incomparable!
    wrong_unit = svc.answer_live_question(
        "What was Cisco's revenue in EUR for Q2 FY2025?",
        knowledge_as_of="2025-05-01",
    )
    assert wrong_unit["status"] == "ABSTAIN"
    assert wrong_unit["cells"][0]["status"] == "incomparable"
    assert wrong_unit["cells"][0]["reason"] == "currency_mismatch"


def test_m6_inline_xbrl_binding_and_stable_evidence_fingerprint_vs_telemetry(tmp_path: Path) -> None:
    client = FakeSecClient(_m6_fixtures())
    client.delay_seconds = 0.015  # Force non-zero wall_time_ms on first fetch
    svc = LiveSecService(root=tmp_path / "m6_fp", client=client)

    # 1. Explicit-period fetch #1 (live network fetch -> fresh_from_sec)
    r1 = svc.answer_live_question("What was Cisco's revenue for Q2 FY2025?", knowledge_as_of="2025-05-01")
    assert r1["status"] == "VERIFIED"
    assert r1["telemetry"]["freshness_label"] == "fresh_from_sec"
    assert len(r1["telemetry"]["network_checks"]) >= 2

    # 2. Identical request #2 (warm TTL cache hit -> served_from_cache, faster wall_time_ms)
    client.delay_seconds = 0.0
    r2 = svc.answer_live_question("What was Cisco's revenue for Q2 FY2025?", knowledge_as_of="2025-05-01")
    assert r2["status"] == "VERIFIED"
    assert r2["telemetry"]["freshness_label"] == "served_from_cache"
    assert r2["telemetry"]["network_checks"] == []

    # 3. Offline cache replay (client=None -> offline_cache_replay)
    offline_svc = LiveSecService(root=tmp_path / "m6_fp", client=None)
    r3 = offline_svc.answer_live_question("What was Cisco's revenue for Q2 FY2025?", knowledge_as_of="2025-05-01")
    assert r3["status"] == "VERIFIED"
    assert r3["telemetry"]["freshness_label"] == "offline_cache_replay"

    # Evidence fingerprint MUST be byte-identical across all three despite differing telemetry/wall_time_ms!
    assert r1["evidence_fingerprint"] == r2["evidence_fingerprint"] == r3["evidence_fingerprint"]

    # 4. Inline XBRL exact cell binding on Cisco Q1 FY2027 latest total assets
    ix_res = svc.answer_live_question("What were Cisco's latest reported total assets?", knowledge_as_of="2026-11-24")
    assert ix_res["status"] == "VERIFIED"
    assert ix_res["sources"][0]["locator_type"] == "html_table_cell"
    assert ix_res["sources"][0]["binding_method"] == "inline_xbrl_cell"
    assert ix_res["sources"][0]["table_row"] == 1
    assert ix_res["sources"][0]["table_column"] == 1
