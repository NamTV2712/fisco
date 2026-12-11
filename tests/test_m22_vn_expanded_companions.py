"""M22 tests: expanded official HOSE VN companion provenance, split hygiene, tamper invalidation & multi-issuer support."""

from __future__ import annotations

from pathlib import Path

from src.ingestion.vn_companion_disclosures import (
    DEFAULT_COMPANION_MANIFEST,
    load_companion_disclosures,
    load_unavailable_companions,
    verify_companion_integrity_and_invalidation,
)
from src.ingestion.vn_pdf_store import VnPilotCache
from src.runtime.variance_explainer import (
    VarianceRequest,
    execute_variance_analysis,
    verify_management_explanation_passage,
)
from src.runtime.vietnam_provider import VietnamVasProvider


SEALED_VN_ISSUERS = frozenset({"CTG", "FRT", "REE", "SAB", "VND", "VPB"})


def test_m22_companion_manifest_hygiene_and_sha256_integrity(tmp_path: Path) -> None:
    companions = load_companion_disclosures(DEFAULT_COMPANION_MANIFEST)
    unavailable = load_unavailable_companions(DEFAULT_COMPANION_MANIFEST)
    assert len(companions) >= 12
    assert len(unavailable) >= 2
    issuers = {doc.ticker for doc in companions.values()}
    assert issuers.isdisjoint(SEALED_VN_ISSUERS)
    for expected in ("MSN", "FPT", "HPG", "VNM", "PNJ", "TCB", "SSI"):
        assert expected in issuers

    # Tamper detection on an expanded companion PDF
    sample = companions["VN_DOC:HPG_FY2024_MGMT_EXPLANATION"]
    fake_pdf = tmp_path / "tampered.pdf"
    fake_pdf.write_bytes(b"%PDF-1.4 tampered bytes")
    ok, code = verify_companion_integrity_and_invalidation(sample, fake_pdf)
    assert not ok and code == "document_sha256_mismatch_invalidated"


def test_m22_companions_distinguish_consolidated_income_from_margin_causes() -> None:
    cache = VnPilotCache()
    companions = load_companion_disclosures(DEFAULT_COMPANION_MANIFEST)
    # Only run end-to-end PDF verification when local expanded companion PDFs are present on disk
    required_ids = ("VN_DOC:VNM_FY2024_ANNUAL_REPORT", "VN_DOC:PNJ_FY2024_ANNUAL_REPORT")
    if not all(companions[sid].local_path(cache.root).is_file() for sid in required_ids):
        return

    prov = VietnamVasProvider(
        cache=cache,
        companion_manifest_path=DEFAULT_COMPANION_MANIFEST,
        auto_fetch_hose=False,
        auto_fetch_top50=False,
        use_narrative_reranker=False,
    )
    for ticker, metric, expected in (("VNM", "revenue", "VERIFIED"), ("PNJ", "net_income", "PARTIAL")):
        res = execute_variance_analysis(
            VarianceRequest(
                market="VN",
                ticker=ticker,
                metric_id=metric,
                prior_period="FY2023",
                current_period="FY2024",
                scope="consolidated",
                knowledge_as_of="2025-05-15",
                require_explanation=True,
                language="vi",
            ),
            vn_provider=prov,
        )
        assert res["status"] == expected
        expl = res.get("management_explanations") or []
        if ticker == "PNJ":
            # Physical page 42 quantifies year-on-year net income. The listed
            # cost and competition drivers explain the decline in net margin.
            assert res["change"]["delta_raw"] == "141817105811"
            assert len(res["cells"]) == 2
            assert not expl
            continue
        assert len(expl) >= 1
        direction = res["change"]["direction"]
        assert all(
            verify_management_explanation_passage(
                item["quoted_span"],
                metric_id=metric,
                direction=direction,
                current_period="FY2024",
                target_scope="consolidated",
            )[0]
            for item in expl
        )
