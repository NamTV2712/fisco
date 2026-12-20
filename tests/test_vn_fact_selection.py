from dataclasses import replace
from pathlib import Path

import pytest

from src.runtime import vietnam_provider
from src.runtime.market_provider import build_peer_grid_from_provider
from src.runtime.vietnam_provider import VietnamVasProvider
from tests.fixtures.vn_pilot_corpus import _make_fact, build_pinned_vn_pilot_provider


def _fact(metric: str, **changes):
    fact = _make_fact(
        ticker="FPT", filing_id="FY24", metric_id=metric, fiscal_period="FY2024",
        period_start="2024-01-01", period_end="2024-12-31", filing_date="2025-03-01",
        value_m="100" if metric == "revenue" else "40",
    )
    return replace(fact, **changes)


def test_pinned_report_still_requires_eligible_issuer_and_publication(tmp_path: Path) -> None:
    provider = build_pinned_vn_pilot_provider(tmp_path)
    pin = "FPT_FY2024_ANNUAL"
    for ticker, cutoff in (("HPG", "2025-05-01"), ("FPT", "2024-12-31")):
        assert not provider.retrieve_financial_facts(
            ticker, metrics=["revenue"], selected_source_id=pin, knowledge_as_of=cutoff,
        )
        with pytest.raises(ValueError):
            provider.export_xlsx([ticker], selected_source_id=pin, knowledge_as_of=cutoff)


def test_pinned_consolidated_filing_cannot_answer_standalone_request(tmp_path: Path) -> None:
    provider = build_pinned_vn_pilot_provider(tmp_path)
    for question in ("Doanh thu thuần riêng lẻ của FPT năm 2024?", "FPT standalone revenue FY2024?"):
        result = provider.answer_question(
            question, selected_source_id="FPT_FY2024_ANNUAL", knowledge_as_of="2025-05-01",
        )
        assert result["status"] == "ABSTAIN" and not result["cells"]
        assert result["verification"]["reason_codes"] == ["pinned_scope_mismatch"]


def test_standalone_annual_request_uses_live_hose_instead_of_group_catalog(tmp_path, monkeypatch):
    provider = VietnamVasProvider(root=tmp_path, auto_fetch_top50=True, auto_fetch_hose=True)
    monkeypatch.setattr(provider, "_maybe_auto_fetch_top50", lambda **kw: pytest.fail("group catalog"))
    calls = []
    monkeypatch.setattr(provider, "_maybe_auto_fetch_hose", lambda **kw: calls.append(kw))
    provider.answer_question("Doanh thu thuần riêng lẻ của FPT năm 2024?", knowledge_as_of="2025-05-01")
    assert calls == [dict(issuer_ticker="FPT", requested_period="FY2024", requested_scope="parent",
                          cutoff_iso="2025-05-01")]


def test_export_does_not_pin_other_requests(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    provider = build_pinned_vn_pilot_provider(tmp_path)
    original = vietnam_provider.build_peer_grid_from_provider

    def during_export(*args, **kwargs):
        # Simulate another request on the shared provider while the grid is being built.
        facts = provider.retrieve_financial_facts(
            "SSI", metrics=["revenue"], knowledge_as_of="2024-08-15",
        )
        assert [f.filing_id for f in facts] == ["VN_DOC:SSI_2024H1_REVIEWED"]
        grid = original(*args, **kwargs)
        assert {s["filing_id"] for s in grid["sources"]} == {"VN_DOC:SSI_2024Q2_CONSOLIDATED"}
        return grid

    monkeypatch.setattr(vietnam_provider, "build_peer_grid_from_provider", during_export)
    provider.export_xlsx([], selected_source_id="SSI_2024Q2_CONSOLIDATED",
                         knowledge_as_of="2024-08-15", kpis=["revenue"])


@pytest.mark.parametrize("change", [
    {"reporting_scope": "parent"}, {"period_end": "2024-06-30"}, {"currency": "USD"},
])
def test_incompatible_margin_inputs_are_withheld_in_chat_and_grid(tmp_path: Path, change: dict) -> None:
    provider = VietnamVasProvider(root=tmp_path)
    provider.add_facts([_fact("revenue"), _fact("cost_of_revenue", **change)])
    result = provider.answer_question("gross_margin FPT FY2024", knowledge_as_of="2025-05-01")
    assert result["status"] == "ABSTAIN"
    grid = build_peer_grid_from_provider(provider, ["FPT"], kpis=["gross_margin"], knowledge_as_of="2025-05-01")
    assert grid["cells"][0]["status"] != "verified"


def test_latest_ratio_uses_period_end_instead_of_alphabetical_label(tmp_path: Path) -> None:
    provider = VietnamVasProvider(root=tmp_path)
    provider.add_facts([
        _fact("revenue"), _fact("cost_of_revenue"),
        _fact("revenue", fiscal_period="Q3 FY2023", period_end="2023-09-30", period_start="2023-07-01"),
        _fact("cost_of_revenue", fiscal_period="Q3 FY2023", period_end="2023-09-30", period_start="2023-07-01"),
    ])
    result = provider.answer_question("gross_margin FPT", knowledge_as_of="2025-05-01")
    assert result["cells"][0]["fiscal_period"] == "FY2024"


def test_peer_comparison_rejects_parent_against_group(tmp_path: Path) -> None:
    provider = VietnamVasProvider(root=tmp_path)
    provider.add_facts([_fact("revenue"), _fact("revenue", issuer_id="VN:HPG", reporting_scope="parent")])
    result = provider.answer_question("Compare revenue FPT and HPG FY2024", knowledge_as_of="2025-05-01")
    assert result["status"] == "ABSTAIN"
    assert result["verification"]["reason_codes"] == ["incompatible_or_missing_peer_operand"]


def test_asset_identity_uses_same_currency_and_revision_policy_as_direct_facts(tmp_path: Path) -> None:
    provider = VietnamVasProvider(root=tmp_path)
    original = _fact("total_liabilities_and_equity", period_start=None)
    revised = replace(original, filing_id="FY24R", filing_date="2025-04-01", revision_kind="REVISED")
    provider.add_facts([original, revised])
    query = dict(metrics=["total_assets"], knowledge_as_of="2025-05-01")
    assert provider.retrieve_financial_facts("FPT", requested_currency="USD", **query) == []
    assert provider.retrieve_financial_facts("FPT", **query)[0].filing_id == "FY24R"
    facts = provider.retrieve_financial_facts("FPT", revision_policy="as_originally_reported", **query)
    assert facts[0].filing_id == "FY24"


def test_requested_cells_currency_and_release_are_bound_to_the_whole_question(tmp_path):
    provider = VietnamVasProvider(root=tmp_path)
    provider.add_facts([_fact("revenue"), _fact("net_income")])
    query = "Doanh thu và lợi nhuận sau thuế của FPT năm 2024 là bao nhiêu?"
    complete = provider.answer_question(query, knowledge_as_of="2025-05-01")
    assert complete["status"] == "VERIFIED"
    assert [c["metric_id"] for c in complete["cells"]] == ["revenue", "net_income"]
    assert [s["citation"] for s in complete["sources"]] == [1, 2]
    assert "[Source 2]" in complete["answer"]
    years = "Doanh thu của FPT năm 2023 và 2024?"
    partial = provider.answer_question(years, knowledge_as_of="2025-05-01")
    assert partial["status"] == partial["verification"]["disposition"] == "PARTIAL"
    assert "FY2023" in partial["answer"]
    provider.add_facts([_fact("revenue", fiscal_period="FY2023", period_start="2023-01-01",
                              period_end="2023-12-31", filing_date="2024-03-01", filing_id="FY23")])
    both = provider.answer_question(years, knowledge_as_of="2025-05-01")
    assert both["status"] == "VERIFIED"
    assert [c["fiscal_period"] for c in both["cells"]] == ["FY2023", "FY2024"]
    usd = provider.answer_question("What was FPT revenue FY2024 in USD?", knowledge_as_of="2025-05-01")
    assert usd["status"] == "ABSTAIN" and not usd["cells"]


def test_failed_cell_review_is_scoped_to_document_and_period(tmp_path):
    provider = VietnamVasProvider(root=tmp_path)
    for version in provider.cache.versions:
        if version.issuer not in {"SSI", "FPT"}:
            continue
        provider._extracted_cache[version.version_id, version.content_sha256] = ([], [
            {"metric_id": "revenue", "period_label": "FY2023", "page_1based": 13,
             "checks": ["unit"], "raw_text": version.issuer},
        ])
    result = provider.answer_question("FPT revenue FY2024", knowledge_as_of="2025-06-01")
    assert result["status"] == "ABSTAIN" and not result["review_candidates"]
    result = provider.answer_question("FPT revenue FY2023", knowledge_as_of="2025-06-01")
    assert [row["raw_text"] for row in result["review_candidates"]] == ["FPT"]


def test_hr_fallback_cannot_replace_the_selected_pdf_or_scope(tmp_path, monkeypatch):
    provider = VietnamVasProvider(root=tmp_path)
    document = tmp_path / "other.pdf"
    document.touch()
    monkeypatch.setattr(provider.cache, "cached_pdf_path",
                        lambda ver: document if ver.source_id != "SSI_2024Q2_CONSOLIDATED" else None)
    monkeypatch.setattr(vietnam_provider, "search_vn_pdf_passages",
                        lambda *a, **kw: pytest.fail("Searched an ineligible PDF"))
    for args in ({"selected_source_id": "SSI_2024Q2_CONSOLIDATED"}, {"requested_scope": "parent"}):
        result = provider.answer_question("headcount SSI FY2024", knowledge_as_of="2024-10-01", **args)
        assert result["status"] == "ABSTAIN"


def test_version_diff_discovers_metrics_from_pdf_extraction(tmp_path, monkeypatch):
    provider = build_pinned_vn_pilot_provider(tmp_path)
    extracted = provider._facts
    provider._facts = []
    monkeypatch.setattr(provider, "_ensure_extracted_facts_for_version",
                        lambda ver: ([f for f in extracted if f.filing_id == ver.version_id], []))
    result = provider.compare_versions("SSI", period="6M FY2024", cutoff_early="2024-08-01",
                                       cutoff_late="2024-08-15")
    assert any(row["metric_id"] == "revenue" and row["value_changed"] for row in result["diffs"])


def test_cutoffs_do_not_substitute_for_the_requested_reporting_period(tmp_path):
    provider = build_pinned_vn_pilot_provider(tmp_path)
    question = "So sánh lợi nhuận trước thuế SSI 6 tháng năm 2024 giữa 01/08/2024 và 15/08/2024"
    result = provider.answer_question(question, knowledge_as_of="2024-08-15")
    assert result["status"] == "VERIFIED"
    assert result["cells"][0]["value"] == "3400000000"
    assert len(result["sources"]) == 2
    assert provider.answer_question(question, knowledge_as_of="2024-08-05")["status"] == "ABSTAIN"
    no_period = question.replace("6 tháng năm 2024", "")
    assert provider.answer_question(no_period, knowledge_as_of="2024-08-15")["status"] == "ABSTAIN"


@pytest.mark.parametrize("question", [
    "FPT doanh thu mảng công nghệ năm 2024 là bao nhiêu?",
    "Ý kiến kiểm toán FPT năm 2024?",
])
def test_vn_note_fallback_excludes_other_reporting_basis(tmp_path, monkeypatch, question):
    from io import BytesIO

    from pypdf import PdfWriter

    provider = VietnamVasProvider(root=tmp_path, enable_pdf_extraction=True)
    pdf = PdfWriter()
    pdf.add_blank_page(width=612, height=792)
    stream = BytesIO()
    pdf.write(stream)
    provider.cache.register_user_upload(
        stream.getvalue(), filename="group.pdf", issuer="FPT", period_end="2024-12-31",
        scope="consolidated", document_kind="annual_report", published_on_vn="2025-03-01",
    )

    def forbidden(*args, **kwargs):
        pytest.fail("parent-only query tried to read consolidated evidence")

    monkeypatch.setattr("src.ingestion.vn_note_table_parser.extract_noncode_note_tables", forbidden)
    monkeypatch.setattr("src.ingestion.vn_narrative_index.search_and_verify_vn_narrative", forbidden)
    result = provider.answer_question(question, requested_scope="parent", knowledge_as_of="2025-04-01")
    assert result["status"] != "VERIFIED" and not result["sources"]


def test_missing_segment_cannot_use_total_revenue(tmp_path):
    provider = build_pinned_vn_pilot_provider(tmp_path)
    total = provider.answer_question("Doanh thu FPT năm 2024?", knowledge_as_of="2025-05-01")
    assert total["status"] == "VERIFIED"
    result = provider.answer_question("Doanh thu mảng công nghệ FPT năm 2024?", knowledge_as_of="2025-05-01")
    assert result["status"] == "ABSTAIN" and not result["cells"]
    assert result["verification"]["reason_codes"] == ["vn_segment_unavailable"]


def test_vn_cannot_verify_one_side_of_a_comparison(tmp_path):
    provider = build_pinned_vn_pilot_provider(tmp_path)
    for q in ("So sánh doanh thu FPT và Cisco năm 2024", "Compare FPT and MSFT revenue FY2024",
              "So sánh doanh thu hợp nhất và riêng lẻ của FPT năm 2024"):
        result = provider.answer_question(q, knowledge_as_of="2025-05-01")
        assert result["status"] == "ABSTAIN" and not result["cells"]


def test_fiscal_year_before_quarter_preserves_the_quarter():
    from src.runtime.variance_explainer import _extract_ordered_periods

    assert vietnam_provider._extract_vn_requested_period("FPT FY2026 Q3") == "Q3 FY2026"
    assert _extract_ordered_periods("FY2026 Q3 compared with FY2025 Q3") == ["Q3 FY2026", "Q3 FY2025"]


@pytest.mark.parametrize(("question", "reason"), [
    ("So sánh doanh thu thuần năm 2024 giữa VCB và VCB", "vn_duplicate_issuer"),
    ("So sánh doanh thu thuần năm 2024 giữa FPT và FPT", "vn_duplicate_issuer"),
    ("Compare FPT vs FPT revenue in FY2024", "vn_duplicate_issuer"),
    ("So sánh doanh thu thuần năm 2024 giữa VCB và TCB", "vn_bank_revenue_unsupported"),
])
def test_invalid_vn_peers_decline_before_fetch(tmp_path, monkeypatch, question, reason):
    provider = VietnamVasProvider(root=tmp_path, auto_fetch_top50=True, auto_fetch_hose=True)
    monkeypatch.setattr(provider, "_maybe_auto_fetch_top50", lambda **kw: pytest.fail("unexpected fetch"))
    monkeypatch.setattr(provider, "_maybe_auto_fetch_hose", lambda **kw: pytest.fail("unexpected fetch"))
    result = provider.answer_question(question)
    assert result["status"] == "ABSTAIN" and not result["cells"]
    assert result["verification"]["reason_codes"] == [reason]


def test_vn_composer_and_peer_selector_resolve_catalog_tickers_in_order(tmp_path):
    provider = VietnamVasProvider(root=tmp_path)

    def symbols(question):
        return [issuer.ticker for issuer in provider.extract_issuers_from_question(question)]

    for company in provider.list_top50_catalog():
        ticker = company["ticker"]
        other = "TCB" if ticker == "VCB" else "VCB"
        assert symbols(f"{ticker}: Tổng tài sản năm 2024?") == [ticker]
        assert symbols(f"{ticker} FY2024: Tổng tài sản?") == [ticker]
        for a, b in [(other, ticker), (ticker, other)]:
            assert symbols(f"So sánh lợi nhuận trước thuế năm 2024 giữa {a} và {b}") == [a, b]
    assert symbols("FPT có doanh thu bao nhiêu triệu VND tại TP. HCM?") == ["FPT"]


@pytest.mark.parametrize("question, message", [
    ("Doanh thu thuần của FPT trong báo cáo 2024-12-31 là bao nhiêu?", "PDF đã chọn"),
    ("What was FPT's net revenue in 2024?", "selected PDF"),
])
def test_missing_selected_pdf_never_silently_switches_to_other_evidence(tmp_path, question, message):
    provider = VietnamVasProvider(root=tmp_path)
    result = provider.answer_question(question, selected_source_id="FPT_FY2024_ANNUAL", knowledge_as_of="2025-06-01")
    assert result["status"] == "ABSTAIN" and not result["sources"]
    assert result["verification"]["reason_codes"] == ["vn_selected_pdf_unavailable"]
    assert message in result["answer"]


def test_postgres_extraction_refreshes_a_previous_miss_without_restarting(tmp_path, monkeypatch):
    from types import SimpleNamespace

    provider = build_pinned_vn_pilot_provider(tmp_path)
    provider.enable_pdf_extraction = True
    version = provider.cache.versions[0]
    monkeypatch.setattr(provider.cache, "cached_pdf_path", lambda ver: Path(__file__))
    monkeypatch.setattr(provider, "_get_ocr_engine", lambda: None)
    provider._extracted_cache[version.version_id, version.content_sha256] = ([], [{"stale": True}])
    provider.cache.extraction_reader = lambda key: {"cells": []}
    monkeypatch.setattr("src.ingestion.vn_table_extractor.extract_and_verify_pdf_tables",
                        lambda *args, **kwargs: SimpleNamespace(cells=[]))
    assert provider._ensure_extracted_facts_for_version(version) == ([], [])


@pytest.mark.parametrize("question", [
    "Tổng tài sản của FPT quý 2 năm 2029 theo báo cáo năm 2024?",
    "From FY2024 filings, what was FPT revenue for Q2 FY2029?",
])
def test_future_target_does_not_fall_back_to_older_document(tmp_path, question):
    result = build_pinned_vn_pilot_provider(tmp_path).answer_question(question, knowledge_as_of="2025-05-01")
    assert result["status"] == "ABSTAIN" and not result["cells"]
    assert "vn_future_period" in result["verification"]["reason_codes"]


@pytest.mark.parametrize("phrase", [
    "Lợi nhuận sau thuế của cổ đông công ty mẹ",
    "Net income attributable to owners of the parent",
    "Profit attributable to owners of the parent",
    "Profit after tax attributable to shareholders of the parent",
])
def test_attribution_is_a_consolidated_line_not_a_standalone_filing(phrase):
    assert vietnam_provider._requested_metrics(phrase) == ["net_income_parent"]
    assert vietnam_provider._extract_vn_requested_scope(phrase) == "consolidated"

def test_parent_separate_status_is_distinct_from_attribution():
    phrase = "Net income in the parent's standalone financial statements"
    assert vietnam_provider._requested_metrics(phrase) == ["net_income"]
    assert vietnam_provider._extract_vn_requested_scope(phrase) == "parent"
