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
