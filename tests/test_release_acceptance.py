from __future__ import annotations

import pytest

import scripts.prepare_release_acceptance as release


def _distractors() -> list[dict]:
    return [
        {
            "document_id": "PG_FY2026_10K", "company": "The Procter & Gamble Company", "ticker": "PG",
            "cik": 80424, "fiscal_year": 2026, "form": "10-K", "filed": "2026-08-04",
            "accession": "0000080424-26-000103",
            "source_url": "https://www.sec.gov/Archives/edgar/data/80424/000008042426000103/pg-20260630.htm",
            "document_sha256": "sha256:" + "a" * 64, "pdf_accession": "0001193125-26-372220",
            "pdf_url": "https://www.sec.gov/Archives/edgar/data/80424/000119312526372220/pg_ars_2026.pdf",
        },
        {
            "document_id": "CSCO_FY2026_10K", "company": "Cisco Systems, Inc.", "ticker": "CSCO",
            "cik": 858877, "fiscal_year": 2026, "form": "10-K", "filed": "2026-09-02",
            "accession": "0000858877-26-000132",
            "source_url": "https://www.sec.gov/Archives/edgar/data/858877/000085887726000132/csco-20260725.htm",
            "document_sha256": "sha256:" + "b" * 64, "pdf_accession": "0001308179-26-000441",
            "pdf_url": "https://www.sec.gov/Archives/edgar/data/858877/000130817926000441/csco_arsa.pdf",
        },
    ]


def test_candidates_are_cutoff_checked_and_outside_exposure_draft() -> None:
    candidates = release._sources()

    assert set(candidates) == {"AZO_FY2026_10K", "PFGC_FY2026_10K"}
    assert candidates[release.COHORT_DOCUMENT["development"]]["ticker"] == "AZO"
    assert candidates[release.COHORT_DOCUMENT["final"]]["ticker"] == "PFGC"
    assert {row["cik"] for row in candidates.values()}.isdisjoint(release._read_exposed_ciks())


@pytest.mark.parametrize(
    ("cohort", "expected_target"),
    [("development", "AZO_FY2026_10K"), ("final", "PFGC_FY2026_10K")],
)
def test_candidate_workspaces_share_only_the_pg_cisco_distractors(
    monkeypatch: pytest.MonkeyPatch, cohort: str, expected_target: str,
) -> None:
    monkeypatch.setattr(release, "_shared_sources", _distractors)

    inventory = release._source_inventory(cohort, release._sources())

    assert {row.document_id for row in inventory} == {
        expected_target, "PG_FY2026_10K", "CSCO_FY2026_10K",
    }
    assert all(row.pdf_accession and row.pdf_url for row in inventory)


def test_runtime_bundle_refuses_question_or_scoring_files(tmp_path) -> None:
    (tmp_path / "questions.jsonl").write_text("{}\n", encoding="utf-8")

    with pytest.raises(ValueError, match="must not contain QA labels or questions"):
        release._ensure_label_free(tmp_path)


def test_final_inventory_pins_new_filing_and_shared_distractors() -> None:
    final, *others = release._source_inventory("final", release._sources())
    assert final.cik == 1618673
    assert final.accession == "0001193125-26-346886"
    assert final.pdf_accession == "0001193125-26-419157"
    assert final.document_sha256 == "sha256:c8fbfeef5da14f5a9857eeb13be360faedf77a4cba4177c1c48d4edd5b047d57"
    assert {row.cik for row in others} == {80424, 858877}
