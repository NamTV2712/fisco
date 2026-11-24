"""Offline recorded-HTTP tests for LiveSecService (M3.1–M3.3): Cisco, PepsiCo 8-K, cutoffs, amendments, PFGC guard, and atomic snapshots."""

from __future__ import annotations

import json
import threading
import time
from datetime import date
from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest
import requests

from src.ingestion.sec_client import (
    EdgarNotFoundError,
    EdgarRateLimitError,
    ReservedIssuerError,
    SECEdgarClient,
)
from src.ingestion.sec_corpus import SourceCache
from src.ingestion.sec_efts import SecEftsAdapter
from src.runtime.live_sec import LiveSecService


TICKER_MAP_FIXTURE = {
    "0": {"cik_str": 858877, "ticker": "CSCO", "title": "CISCO SYSTEMS, INC."},
    "1": {"cik_str": 77476, "ticker": "PEP", "title": "PEPSICO INC"},
    "2": {"cik_str": 80424, "ticker": "PG", "title": "PROCTER & GAMBLE Co"},
    "3": {"cik_str": 1618673, "ticker": "PFGC", "title": "Performance Food Group Co"},
    "4": {"cik_str": 27904, "ticker": "DAL", "title": "DELTA AIR LINES, INC."},
    "5": {"cik_str": 100001, "ticker": "DALT", "title": "DELTA TECHNOLOGIES CORP"},
}

CISCO_SUBMISSIONS = {
    "cik": "0000858877",
    "entityType": "operating",
    "name": "CISCO SYSTEMS, INC.",
    "filings": {
        "recent": {
            "accessionNumber": [
                "0000858877-26-000199",  # Newer unrelated 8-K — must NOT supersede 10-Q!
                "0000858877-26-000185",  # Nov 17, 2026 10-Q (Q1 FY27 ended Oct 24, 2026)
                "0000858877-26-000132",  # Sep 2, 2026 10-K (FY26 ended Jul 25, 2026)
            ],
            "filingDate": ["2026-11-20", "2026-11-17", "2026-09-02"],
            "reportDate": ["2026-11-20", "2026-10-24", "2026-07-25"],
            "acceptanceDateTime": [
                "2026-11-20T16:05:00.000Z",
                "2026-11-17T16:12:00.000Z",
                "2026-09-02T16:30:00.000Z",
            ],
            "form": ["8-K", "10-Q", "10-K"],
            "primaryDocument": ["csco-20261120_8k.htm", "csco-20261024.htm", "csco-20260725.htm"],
            "items": [["5.02"], [], []],
            "primaryDocDescription": ["8-K", "10-Q", "10-K"],
        },
        "files": [],
    },
}

CISCO_COMPANY_FACTS = {
    "cik": 858877,
    "entityName": "CISCO SYSTEMS, INC.",
    "facts": {
        "us-gaap": {
            "Assets": {
                "label": "Assets",
                "units": {
                    "USD": [
                        {
                            "end": "2026-07-25",
                            "val": 129637000000,
                            "accn": "0000858877-26-000132",
                            "fy": 2026,
                            "fp": "FY",
                            "form": "10-K",
                            "filed": "2026-09-02",
                        },
                        {
                            "end": "2026-07-25",
                            "val": 129637000000,
                            "accn": "0000858877-26-000185",
                            "fy": 2027,
                            "fp": "Q1",
                            "form": "10-Q",
                            "filed": "2026-11-17",
                        },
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
            }
        }
    },
}

CISCO_10Q_HTML = b"""
<html><body>
<h2>Consolidated Balance Sheets</h2>
<table>
  <tr><th>Assets (in millions)</th><th>October 24, 2026</th><th>July 25, 2026</th></tr>
  <tr><td>Total assets</td><td>$ 129,458</td><td>$ 129,637</td></tr>
</table>
</body></html>
"""

CISCO_10K_HTML = b"""
<html><body>
<h2>Consolidated Balance Sheets</h2>
<table>
  <tr><th>Assets (in millions)</th><th>July 25, 2026</th></tr>
  <tr><td>Total assets</td><td>$ 129,637</td></tr>
</table>
</body></html>
"""

PEPSI_RECENT_SUBMISSIONS = {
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
        "files": [
            {
                "name": "CIK0000077476-submissions-001.json",
                "filingCount": 1,
                "filingFrom": "2023-01-01",
                "filingTo": "2023-12-31",
            }
        ],
    },
}

PEPSI_HIST_SUBMISSIONS = {
    "accessionNumber": ["0001104659-23-066134"],
    "filingDate": ["2023-05-30"],
    "reportDate": ["2023-05-26"],
    "acceptanceDateTime": ["2023-05-30T16:10:00.000Z"],
    "form": ["8-K"],
    "primaryDocument": ["tm2317115d1_8k.htm"],
    "items": [["8.01"]],
    "primaryDocDescription": ["8-K"],
}

PEPSI_8K_HTML = b"""
<html><body>
<h3>Item 8.01 Other Events.</h3>
<p>On May 26, 2023, PepsiCo, Inc. entered into a new Five-Year Credit Agreement which replaced its prior five-year credit agreement and increased aggregate borrowing capacity from $3.8 billion to $4.2 billion. PepsiCo may request an increase in total commitments up to an additional $750 million subject to lender consent.</p>
</body></html>
"""


class FakeSecClient(SECEdgarClient):
    """Deterministic recorded-HTTP client double with zero network access."""

    def __init__(self, payloads: dict[str, bytes], *, efts_payload: dict[str, Any] | None = None, fail_urls: set[str] | None = None):
        super().__init__("FilingScope Test test@filingscope.local")
        self.payloads = dict(payloads)
        self.efts_payload = efts_payload
        self.fail_urls = set(fail_urls or ())
        self.fetched_urls: list[str] = []
        self.fetch_lock = threading.Lock()
        self.delay_seconds = 0.0

    def fetch_bounded(self, url: str, *, max_bytes: int) -> bytes:
        with self.fetch_lock:
            self.fetched_urls.append(url)
        if self.delay_seconds > 0:
            time.sleep(self.delay_seconds)
        if url in self.fail_urls:
            raise requests.ConnectionError(f"Simulated SEC outage for {url}")
        if url not in self.payloads:
            raise EdgarNotFoundError(f"Missing fixture for {url}")
        data = self.payloads[url]
        if len(data) > max_bytes:
            raise ValueError("Exceeds max_bytes")
        return data

    def fetch_efts_json(self, params: dict[str, Any], *, timeout: int = 15) -> dict[str, Any]:
        if self.efts_payload is None:
            raise requests.ConnectionError("Simulated EFTS outage")
        return self.efts_payload


def _base_fixtures() -> dict[str, bytes]:
    return {
        SECEdgarClient.TICKER_MAP_URL: json.dumps(TICKER_MAP_FIXTURE).encode("utf-8"),
        "https://data.sec.gov/submissions/CIK0000858877.json": json.dumps(CISCO_SUBMISSIONS).encode("utf-8"),
        "https://data.sec.gov/api/xbrl/companyfacts/CIK0000858877.json": json.dumps(CISCO_COMPANY_FACTS).encode("utf-8"),
        "https://www.sec.gov/Archives/edgar/data/858877/000085887726000185/csco-20261024.htm": CISCO_10Q_HTML,
        "https://www.sec.gov/Archives/edgar/data/858877/000085887726000132/csco-20260725.htm": CISCO_10K_HTML,
        "https://data.sec.gov/submissions/CIK0000077476.json": json.dumps(PEPSI_RECENT_SUBMISSIONS).encode("utf-8"),
        "https://data.sec.gov/submissions/CIK0000077476-submissions-001.json": json.dumps(PEPSI_HIST_SUBMISSIONS).encode("utf-8"),
        "https://www.sec.gov/Archives/edgar/data/77476/000110465923066134/tm2317115d1_8k.htm": PEPSI_8K_HTML,
    }


def test_cisco_vertical_slice_nov24_vs_sep02_en_and_vi(tmp_path: Path):
    client = FakeSecClient(_base_fixtures())
    svc = LiveSecService(root=tmp_path / "live", client=client)

    # 1. Nov 24, 2026 cutoff -> selects Nov 17 10-Q (NOT newer Nov 20 8-K!), USD 129,458M
    nov = svc.answer_live_question("What were Cisco's latest reported total assets?", knowledge_as_of="2026-11-24")
    assert nov["status"] == "VERIFIED"
    assert nov["selected_accession"] == "0000858877-26-000185"
    assert "USD 129,458 million" in nov["answer"]
    assert "October 24, 2026" in nov["answer"]
    assert nov["sources"][0]["page"] is None
    assert nov["sources"][0]["url"].endswith("/csco-20261024.htm")

    # Vietnamese phrasing at Nov 24 cutoff
    nov_vi = svc.answer_live_question("Tổng tài sản mới nhất được báo cáo của Cisco là bao nhiêu?", knowledge_as_of="2026-11-24")
    assert nov_vi["status"] == "VERIFIED"
    assert nov_vi["selected_accession"] == "0000858877-26-000185"
    assert "USD 129,458 million" in nov_vi["answer"]
    assert "ngày 24 tháng 10 năm 2026" in nov_vi["answer"]

    # 2. Sep 2, 2026 cutoff -> selects Sep 2 10-K, USD 129,637M (no post-cutoff leakage!)
    sep = svc.answer_live_question("What were Cisco's latest reported total assets?", knowledge_as_of="2026-09-02")
    assert sep["status"] == "VERIFIED"
    assert sep["selected_accession"] == "0000858877-26-000132"
    assert "USD 129,637 million" in sep["answer"]
    assert "July 25, 2026" in sep["answer"]

    # 3. Offline byte-identical replay (client=None) using cached blobs
    offline = LiveSecService(root=tmp_path / "live", client=None)
    replay = offline.answer_live_question("What were Cisco's latest reported total assets?", knowledge_as_of="2026-11-24")
    assert replay["status"] == "VERIFIED"
    assert replay["selected_accession"] == nov["selected_accession"]
    assert replay["source_sha256"] == nov["source_sha256"]
    assert replay["answer"] == nov["answer"]


def test_pepsico_8k_credit_facility_efts_fallback_and_cutoff_guard(tmp_path: Path):
    efts_hits = {
        "hits": {
            "total": {"value": 1},
            "hits": [{
                "_id": "0001104659-23-066134:tm2317115d1_8k.htm",
                "_source": {
                    "adsh": "0001104659-23-066134",
                    "form": "8-K",
                    "file_date": "2023-05-30",
                    "period_ending": "2023-05-26",
                    "ciks": ["0000077476"],
                    "file_type": "8-K",
                    "items": ["8.01"],
                },
            }],
        }
    }
    client = FakeSecClient(_base_fixtures(), efts_payload=efts_hits)
    svc = LiveSecService(root=tmp_path / "live_pep", client=client)

    # Full live query with EFTS + historical filings.files pagination -> USD 400 million (3.8B -> 4.2B; accordion ignored)
    ans = svc.answer_live_question(
        "How much did PepsiCo increase its five-year credit facility on May 26, 2023?",
        knowledge_as_of="2026-11-24",
    )
    assert ans["status"] == "VERIFIED"
    assert ans["selected_accession"] == "0001104659-23-066134"
    assert "USD 400 million" in ans["answer"]
    assert ans["calculations"][0]["result"] == "400000000"
    assert ans["sources"][0]["locator_type"] == "html_block"
    assert ans["sources"][0]["page"] is None
    assert "Item 8.01" in ans["sources"][0]["section"]
    assert ans["sources"][0]["url"].endswith("/tm2317115d1_8k.htm")

    # Event-date vs information-cutoff guard: cutoff 2023-05-26 MUST exclude May 30, 2023 8-K!
    pre_filing = svc.answer_live_question(
        "How much did PepsiCo increase its five-year credit facility on May 26, 2023?",
        knowledge_as_of="2023-05-26",
    )
    assert pre_filing["status"] == "ABSTAIN"
    assert pre_filing["freshness_outcome"] == "no_filing_on_or_before_cutoff"
    assert pre_filing["selected_accession"] is None

    # EFTS unavailable -> clean fallback to bounded official submissions metadata + historical pagination
    fallback_client = FakeSecClient(_base_fixtures(), efts_payload=None)
    fallback_svc = LiveSecService(root=tmp_path / "live_pep_fb", client=fallback_client)
    fb_ans = fallback_svc.answer_live_question(
        "How much did PepsiCo increase its five-year credit facility on May 26, 2023?",
        knowledge_as_of="2026-11-24",
    )
    assert fb_ans["status"] == "VERIFIED"
    assert fb_ans["selected_accession"] == "0001104659-23-066134"
    assert "USD 400 million" in fb_ans["answer"]


def test_pfgc_reserved_and_ambiguous_issuer_clarification(tmp_path: Path):
    client = FakeSecClient(_base_fixtures())
    svc = LiveSecService(root=tmp_path / "live_guard", client=client)

    # PFGC must be excluded before fetching any submissions or filings
    for query in [
        "What were PFGC's latest reported total assets?",
        "What were Performance Food Group's latest reported total assets?",
    ]:
        res = svc.answer_live_question(query, knowledge_as_of="2026-11-24")
        assert res["status"] == "UNSUPPORTED"
        assert res["freshness_outcome"] == "reserved_issuer_excluded"
        assert "pfgc_reserved_for_independent_acceptance" in res["coverage_issues"]

    find_pfgc = svc.find_filings("0001618673", knowledge_as_of="2026-11-24")
    assert find_pfgc["status"] == "reserved"
    assert find_pfgc["reason_code"] == "pfgc_reserved_for_independent_acceptance"

    # Ambiguous issuer ("Delta" matches DAL and DALT) -> typed clarification request
    amb = svc.answer_live_question("What were Delta's latest reported total assets?", knowledge_as_of="2026-11-24")
    assert amb["status"] == "ABSTAIN"
    assert amb["freshness_outcome"] == "ambiguous_issuer_clarification_required"
    assert len(amb["issuer_candidates"]) == 2


def test_amendment_linking_and_sec_unavailable_honest_reporting(tmp_path: Path):
    fixtures = _base_fixtures()
    # Add a 10-Q/A amending Cisco's Q1 FY27 10-Q with restated total assets
    amended_sub = json.loads(fixtures["https://data.sec.gov/submissions/CIK0000858877.json"])
    recent = amended_sub["filings"]["recent"]
    recent["accessionNumber"].insert(0, "0000858877-26-000210")
    recent["filingDate"].insert(0, "2026-11-22")
    recent["reportDate"].insert(0, "2026-10-24")
    recent["acceptanceDateTime"].insert(0, "2026-11-22T17:00:00.000Z")
    recent["form"].insert(0, "10-Q/A")
    recent["primaryDocument"].insert(0, "csco-20261024_a.htm")
    recent["items"].insert(0, [])
    recent["primaryDocDescription"].insert(0, "10-Q/A")
    fixtures["https://data.sec.gov/submissions/CIK0000858877.json"] = json.dumps(amended_sub).encode("utf-8")
    fixtures["https://www.sec.gov/Archives/edgar/data/858877/000085887726000210/csco-20261024_a.htm"] = CISCO_10Q_HTML

    amended_facts = json.loads(fixtures["https://data.sec.gov/api/xbrl/companyfacts/CIK0000858877.json"])
    amended_facts["facts"]["us-gaap"]["Assets"]["units"]["USD"].append({
        "end": "2026-10-24",
        "val": 129500000000,
        "accn": "0000858877-26-000210",
        "fy": 2027,
        "fp": "Q1",
        "form": "10-Q/A",
        "filed": "2026-11-22",
    })
    fixtures["https://data.sec.gov/api/xbrl/companyfacts/CIK0000858877.json"] = json.dumps(amended_facts).encode("utf-8")

    client = FakeSecClient(fixtures)
    svc = LiveSecService(root=tmp_path / "live_amend", client=client)
    res = svc.answer_live_question("What were Cisco's latest reported total assets?", knowledge_as_of="2026-11-24")
    assert res["status"] == "VERIFIED"
    assert res["selected_accession"] == "0000858877-26-000210"
    assert res["original_accession"] == "0000858877-26-000185"
    assert "USD 129,500 million" in res["answer"]
    assert "0000858877-26-000185" in res["answer"]

    # Now simulate SEC outage on revalidation ("latest" forces revalidation): must report sec_unavailable
    # with last_checked_at & cached_filing_date without claiming cached figures are current!
    client.fail_urls.add("https://data.sec.gov/submissions/CIK0000858877.json")
    outage = svc.answer_live_question("What were Cisco's latest reported total assets?", knowledge_as_of="2026-11-24")
    assert outage["status"] == "ABSTAIN"
    assert outage["freshness_outcome"] == "sec_unavailable"
    assert outage["last_checked_at"] is not None
    assert outage["cached_filing_date"] == "2026-11-22"


def test_atomic_staging_interruption_preserves_previous_generation_and_inflight_dedupe(tmp_path: Path):
    client = FakeSecClient(_base_fixtures())
    svc = LiveSecService(root=tmp_path / "live_atomic", client=client)
    first = svc.answer_live_question("What were Cisco's latest reported total assets?", knowledge_as_of="2026-09-02")
    assert first["status"] == "VERIFIED"
    prior_sid = svc.current_snapshot_id()
    assert prior_sid == first["snapshot_id"]

    # Simulate interruption during staging of a new snapshot -> prior pointer MUST remain intact!
    def _boom(_staging: Path) -> None:
        raise RuntimeError("Simulated crash during indexing")

    with pytest.raises(RuntimeError, match="Simulated crash"):
        svc.publish_snapshot(
            issuer=svc.resolve_issuer("CSCO").match,  # type: ignore[arg-type]
            knowledge_as_of=date(2026, 11, 24),
            checked_at="2026-11-24T00:00:00+00:00",
            filings=[],
            stage_hook=_boom,
        )
    assert svc.current_snapshot_id() == prior_sid

    # Shared in-flight deduplication: two concurrent callers requesting same uncached URL make 1 HTTP fetch!
    dedupe_client = FakeSecClient(_base_fixtures())
    dedupe_client.delay_seconds = 0.08
    cache = SourceCache(tmp_path / "dedupe_cache", dedupe_client)
    url = "https://www.sec.gov/Archives/edgar/data/858877/000085887726000185/csco-20261024.htm"
    results: list[tuple[Path, dict]] = []

    def _worker() -> None:
        results.append(cache.source(url, 1024 * 1024))

    t1 = threading.Thread(target=_worker)
    t2 = threading.Thread(target=_worker)
    t1.start()
    t2.start()
    t1.join()
    t2.join()
    assert len(results) == 2
    assert results[0][1]["sha256"] == results[1][1]["sha256"]
    assert dedupe_client.fetched_urls.count(url) == 1


def test_http_429_retry_after_honored(monkeypatch: pytest.MonkeyPatch):
    client = SECEdgarClient("FilingScope Test test@filingscope.local")
    sleeps: list[float] = []
    monkeypatch.setattr("src.ingestion.sec_client.time.sleep", lambda s: sleeps.append(s))

    class FakeResp:
        def __init__(self, code: int, body: bytes = b"", headers: dict[str, str] | None = None):
            self.status_code = code
            self._body = body
            self.headers = headers or {}

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def iter_content(self, _size: int):
            yield self._body

        def close(self):
            pass

        def raise_for_status(self):
            pass

    calls = {"n": 0}

    def fake_get(_url: str, **_kwargs):
        calls["n"] += 1
        if calls["n"] == 1:
            return FakeResp(429, headers={"Retry-After": "1.5"})
        return FakeResp(200, body=b"ok-bytes")

    monkeypatch.setattr(client.session, "get", fake_get)
    body = client.fetch_bounded("https://www.sec.gov/files/company_tickers.json", max_bytes=1024)
    assert body == b"ok-bytes"
    assert calls["n"] == 2
    assert any(abs(s - 1.5) < 1e-6 for s in sleeps)
