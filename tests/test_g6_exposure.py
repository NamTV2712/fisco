import json

import pytest

from scripts.prepare_g6_exposure import (
    _filing_from_inventory, _issuer_group, _local_development_exposure, _membership, _resolve,
)


def test_exposure_mapping_retains_historical_issuers_and_rejects_unknown_tickers():
    resolved = _resolve({"CTRA", "XOM", "AAPL"}, {"AAPL": 320193, "XOM": 2115436})
    assert resolved == {"AAPL": 320193, "CTRA": 858470, "XOM": 34088}
    assert _issuer_group(resolved, {"AAPL": 320193, "XOM": 2115436}) == {320193, 858470, 34088, 2115436}
    with pytest.raises(ValueError, match="Unresolved exposed tickers: UNKNOWN"):
        _resolve({"AAPL", "UNKNOWN"}, {"AAPL": 320193})


def test_exposure_membership_is_sorted_and_deduplicated():
    member = _membership("public", (3, 2, 3), ("z", "a", "z"), "2025-12-31")
    assert member.issuer_ciks == (2, 3)
    assert member.document_ids == ("a", "z")
    assert member.through.isoformat() == "2025-12-31"


def test_legacy_external_filing_inventory_can_omit_optional_pdf_provenance():
    filing = _filing_from_inventory({
        "document_id": "finrank-filing",
        "cik": 1234567,
        "filed": "2025-02-10",
        "form": "10-K",
        "accession": "0001234567-25-000001",
        "source_url": "https://www.sec.gov/Archives/edgar/data/1234567/000123456725000001/filing.htm",
        "document_sha256": f"sha256:{'a' * 64}",
        "ticker": "FXT",
    })

    assert filing.pdf_accession is None
    assert filing.pdf_url is None


def test_local_development_inventory_adds_issuer_documents_and_filing_ceiling(tmp_path):
    directory = tmp_path / "auto-zone-development-v6"
    directory.mkdir()
    rows = []
    for document_id, filed, sequence in (
        ("AZO_FY2026_10K", "2026-10-30", "000001"),
        ("AZO_FY2026_ARS", "2026-11-01", "000002"),
    ):
        accession = f"0000866787-26-{sequence}"
        accession_path = accession.replace("-", "")
        rows.append({
            "document_id": document_id,
            "cik": 866787,
            "filed": filed,
            "form": "10-K" if document_id.endswith("10K") else "ARS",
            "accession": accession,
            "source_url": f"https://www.sec.gov/Archives/edgar/data/866787/{accession_path}/filing.htm",
            "document_sha256": f"sha256:{'b' * 64}",
            "company": "AutoZone, Inc.",
            "ticker": "AZO",
            "fiscal_year": 2026,
        })
    path = directory / "filing-inventory.json"
    path.write_text(json.dumps(rows), encoding="utf-8")

    _, membership = _local_development_exposure(path)

    assert membership.cohort == "Local_auto-zone-development-v6"
    assert membership.issuer_ciks == (866787,)
    assert membership.document_ids == ("AZO_FY2026_10K", "AZO_FY2026_ARS")
    assert membership.through.isoformat() == "2026-11-01"
