"""Regression tests for the independent SEC checks used by the M14 scorer."""

from __future__ import annotations

import json
from decimal import Decimal
from pathlib import Path

import pytest

from scripts.evaluate_m14_auto import margin_matches
from src.evaluation.m14_sec_reference import ReferenceUnavailable, SecReference, matches_value
from src.ingestion.sec_client import SECEdgarClient
from src.ingestion.sec_corpus import SourceCache


def test_reference_derives_q4_cash_flow_and_checks_issuer_fiscal_scope(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    cik = "0001069183"
    dates = ("2023-12-31", "2024-09-30", "2024-12-31")
    forms = ("10-K", "10-Q", "10-K")
    accessions = ("0001069183-24-000001", "0001069183-24-000003", "0001069183-25-000001")
    filed = ("2024-02-28", "2024-11-08", "2025-02-28")
    metadata = {"cik": cik, "filings": {"recent": {
        "accessionNumber": accessions, "filingDate": filed, "reportDate": dates, "form": forms,
        "primaryDocument": [f"axon-{day.replace('-', '')}.htm" for day in dates],
    }}}
    assets, cash = [], []
    for i, (acc, end, filed_at, form) in enumerate(zip(accessions, dates, filed, forms, strict=True)):
        raw = {"accn": acc, "end": end, "filed": filed_at, "form": form, "fy": (2023, 2024, 2024)[i], "fp": ("FY", "Q3", "FY")[i]}
        assets.append({**raw, "val": 200})
        if i:
            cash.append({**raw, "start": "2024-01-01", "val": (70, 120)[i - 1]})
    facts = {"cik": int(cik), "facts": {"us-gaap": {
        "Assets": {"units": {"USD": assets}}, "NetCashProvidedByUsedInOperatingActivities": {"units": {"USD": cash}},
    }}}
    cache = SourceCache(tmp_path, None)
    files = {}
    for suffix, template, data in (
        ("submissions", SECEdgarClient.SUBMISSIONS_URL_TEMPLATE, metadata),
        ("facts", SECEdgarClient.COMPANY_FACTS_URL_TEMPLATE, facts),
    ):
        path = tmp_path / suffix
        path.write_text(json.dumps(data), encoding="utf-8")
        files[template.format(cik=cik)] = path
    monkeypatch.setattr(cache, "source", lambda url, _max_bytes: (files[url], {"sha256": "test"}))

    resolver = SecReference(cache, cik)
    with pytest.raises(ReferenceUnavailable):
        resolver.quarter("operating_cash_flow", "Q4 FY2024", "2025-02-27")
    expected = resolver.quarter("operating_cash_flow", "Q4 FY2024", "2025-02-28")
    assert (expected.value, expected.start, expected.end) == (Decimal(50), "2024-10-01", "2024-12-31")
    assert [operand.filing.accession for operand in expected.operands] == [accessions[2], accessions[1]]
    valid = {"unit": "USD", "value": "50", "period_start": "2024-10-01", "period_end": "2024-12-31"}
    assert matches_value(expected, valid)
    assert not matches_value(expected, {**valid, "unit": "percent"})
    assert not matches_value(expected, {**valid, "period_start": "2024-01-01"})


def test_margin_score_rejects_label_match_with_wrong_period_scope_or_basis_point_change() -> None:
    url = "https://www.sec.gov/filing.htm"
    wanted = {"cik": "0001069183", "period": "Q3 FY2025", "prior_period": "Q3 FY2024", "accession": "filing", "filing_url": url,
              "start_margin_pct": "25.018", "end_margin_pct": "25.97"}
    answer = {
        "cik": wanted["cik"], "current_period": wanted["period"], "prior_period": wanted["prior_period"], "metric_id": "operating_margin",
        "segment_scope": "consolidated", "period_scope": "three_months", "reporting_basis": "GAAP",
        "selected_filing": {"accession": "filing"}, "start_margin_pct": "25.0", "end_margin_pct": "26.0", "net_change_bp": "100",
        "primary_evidence": {"accession": "filing", "official_url": url, "content_sha256": "hash", "unit_id": "mda-7"},
    }
    assert margin_matches(answer, wanted, {url: "hash"}) == (True, True)
    assert margin_matches({**answer, "period_scope": "year_to_date"}, wanted, {url: "hash"}) == (False, False)
    assert margin_matches({**answer, "net_change_bp": "400"}, wanted, {url: "hash"}) == (False, True)
    assert margin_matches(answer, wanted, {url: "other"}) == (True, False)
