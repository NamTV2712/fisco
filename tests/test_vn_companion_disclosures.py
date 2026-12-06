from pathlib import Path

from src.runtime.variance_explainer import verify_management_explanation_passage
from src.runtime.vietnam_provider import VietnamVasProvider


def test_companion_catalog_applies_market_scope_year_and_publication_cutoff(tmp_path: Path) -> None:
    provider = VietnamVasProvider(root=tmp_path, enable_pdf_extraction=False)

    def find(**overrides):
        parameters = dict(ticker="MSN", market="VN_HOSE", fiscal_period="FY2024",
                          scope="consolidated", knowledge_as_of="2025-12-31")
        parameters.update(overrides)
        return provider.find_companion_disclosures(**parameters)

    matches = find()
    assert len(matches) == 2
    assert len(find(knowledge_as_of="2025-03-03")) == 1
    assert not find(knowledge_as_of="2025-03-02")
    assert not find(fiscal_period="FY2023")
    assert not find(market="VN_HNX")
    assert not find(scope="parent")
    pdf, digest = provider.companion_pdf(matches[0]["doc_id"])
    assert pdf == tmp_path / "raw" / f"{digest}.pdf"
    assert provider.companion_pdf("unknown") is None


def test_consolidated_explanation_rejects_cagr_and_parent_attributed_profit() -> None:
    for metric, text in (
        ("revenue", "Từ năm 2022 đến 2024, tốc độ tăng trưởng kép (CAGR) doanh thu thuần đạt 11% nhờ mở rộng bán lẻ."),
        ("net_income", "Lợi nhuận sau thuế sau phân bổ cổ đông thiểu số (NPAT Post-MI) năm 2024 tăng nhờ doanh thu bán lẻ."),
    ):
        accepted, _, _ = verify_management_explanation_passage(
            text, metric_id=metric, direction="increase", current_period="FY2024", target_scope="consolidated",
        )
        assert not accepted
