"""M16 claim-boundary counterfactuals for Vietnamese companion disclosures."""

from __future__ import annotations

from pathlib import Path

from src.ingestion.vn_companion_disclosures import (
    DEFAULT_COMPANION_MANIFEST,
    load_companion_disclosures,
    load_unavailable_companions,
    verify_companion_integrity_and_invalidation,
)
from src.ingestion.vn_pdf_store import VnPilotCache
from src.runtime.variance_explainer import VarianceRequest, execute_variance_analysis, verify_management_explanation_passage
from src.runtime.vietnam_provider import VietnamVasProvider


def test_m16_counterfactual_removing_causal_clause_withdraws_explanation_only() -> None:
    valid_passage = (
        "Lợi nhuận gộp năm tài chính 2024 của Tập đoàn Masan tăng 11,5% so với cùng kỳ năm trước, "
        "phản ánh biên lợi nhuận gộp cải thiện lên 29,7%, so với 28,3% trong năm 2023. "
        "Mức tăng này chủ yếu nhờ vào nâng cao hiệu suất hoạt động và quản lý chi phí hiệu quả hơn."
    )
    ok_valid, checks_valid, _ = verify_management_explanation_passage(
        valid_passage,
        metric_id="gross_margin",
        direction="increase",
        current_period="FY2024",
        target_scope="consolidated",
    )
    assert ok_valid is True
    assert checks_valid["causal"] is True

    # Counterfactual: remove ONLY the causal clause -> explanation MUST withdraw!
    no_causal_passage = (
        "Lợi nhuận gộp năm tài chính 2024 của Tập đoàn Masan tăng 11,5% so với cùng kỳ năm trước, "
        "phản ánh biên lợi nhuận gộp cải thiện lên 29,7%, so với 28,3% trong năm 2023."
    )
    ok_stripped, checks_stripped, _ = verify_management_explanation_passage(
        no_causal_passage,
        metric_id="gross_margin",
        direction="increase",
        current_period="FY2024",
        target_scope="consolidated",
    )
    assert ok_stripped is False
    assert checks_stripped["causal"] is False


def test_m16_counterfactual_scope_separation_blocks_parent_and_commercial_bank() -> None:
    # DGC parent-only profit explanation MUST NOT pass consolidated revenue check
    parent_passage = (
        "Lợi nhuận sau thuế công ty mẹ năm 2024 giảm do doanh thu cổ tức từ công ty con giảm so với năm 2023."
    )
    ok_parent, checks_parent, _ = verify_management_explanation_passage(
        parent_passage,
        metric_id="revenue",
        direction="increase",
        current_period="FY2024",
        target_scope="consolidated",
    )
    assert ok_parent is False
    # Verify DGC separate explanation is cataloged with parent scope (never eligible for consolidated queries)
    dgc_doc = load_companion_disclosures(DEFAULT_COMPANION_MANIFEST)["VN_DOC:DGC_FY2024_MGMT_EXPLANATION"]
    assert dgc_doc.scope == "parent"

    # BID commercial-bank standalone CIR MUST NOT pass consolidated CIR check
    bank_only_passage = (
        "Tỷ lệ CIR khối ngân hàng thương mại riêng lẻ năm 2024 giảm nhờ tối ưu chi phí hoạt động."
    )
    ok_bank, _, _ = verify_management_explanation_passage(
        bank_only_passage,
        metric_id="cir",
        direction="increase",
        current_period="FY2024",
        target_scope="consolidated",
    )
    assert ok_bank is False


def test_m16_counterfactual_one_digit_scan_tamper_and_version_invalidation(tmp_path: Path) -> None:
    companions = load_companion_disclosures(DEFAULT_COMPANION_MANIFEST)
    unavailable = load_unavailable_companions(DEFAULT_COMPANION_MANIFEST)
    assert len(companions) == 5
    assert {u.acquisition_outcome for u in unavailable} == {"unavailable_link_notice", "unavailable_http_403"}

    msn_doc = companions["VN_DOC:MSN_FY2024_ANNUAL_REPORT"]
    cache = VnPilotCache()
    real_pdf = msn_doc.local_path(cache.root)
    if not real_pdf.is_file():
        return

    # 1. Exact bytes match -> verified
    ok_real, code_real = verify_companion_integrity_and_invalidation(
        msn_doc, real_pdf, cached_derived_sha256=msn_doc.sha256
    )
    assert ok_real is True and code_real == "integrity_verified"

    # 2. Alter 1 byte (simulating a 1-digit scan tamper) -> MUST invalidate immediately!
    tampered = tmp_path / "tampered_msn.pdf"
    raw = bytearray(real_pdf.read_bytes())
    raw[-1] ^= 0x01
    tampered.write_bytes(bytes(raw))
    ok_tamper, code_tamper = verify_companion_integrity_and_invalidation(msn_doc, tampered)
    assert ok_tamper is False and code_tamper == "document_sha256_mismatch_invalidated"

    # 3. Derived cache tied to an older document version -> MUST invalidate!
    ok_stale, code_stale = verify_companion_integrity_and_invalidation(
        msn_doc, real_pdf, cached_derived_sha256="0" * 64
    )
    assert ok_stale is False and code_stale == "derived_cache_invalidated_new_version"


def test_m16_counterfactual_cutoff_and_explicit_pin_block_companion() -> None:
    cache = VnPilotCache()
    provider = VietnamVasProvider(cache=cache, auto_fetch_hose=False, auto_fetch_top50=False, use_narrative_reranker=False)
    msn_doc = load_companion_disclosures(DEFAULT_COMPANION_MANIFEST)["VN_DOC:MSN_FY2024_ANNUAL_REPORT"]
    if not msn_doc.local_path(cache.root).is_file():
        return

    # 1. Cutoff after audited FY2024 FS (2025-03-03) but before MSN Annual Report (2025-04-25) ->
    #    numeric variance stays verified while Annual Report companion is blocked (status=PARTIAL)!
    req_cutoff = VarianceRequest(
        market="VN",
        ticker="MSN",
        metric_id="revenue",
        prior_period="FY2023",
        current_period="FY2024",
        scope="consolidated",
        knowledge_as_of="2025-04-01",
        require_explanation=True,
        language="vi",
    )
    res_cutoff = execute_variance_analysis(req_cutoff, vn_provider=provider)
    assert res_cutoff["status"] == "PARTIAL"
    assert not any(
        exp.get("source_id") == "VN_DOC:MSN_FY2024_ANNUAL_REPORT"
        for exp in (res_cutoff.get("management_explanations") or ())
    )

    # 2. Explicit document pin to audited financial statement -> excludes unpinned companion disclosures!
    pinned_source_id = next(
        (s.get("source_id") for s in (res_cutoff.get("sources") or ()) if s.get("source_id")),
        None,
    )
    if pinned_source_id:
        req_pinned = VarianceRequest(
            market="VN",
            ticker="MSN",
            metric_id="revenue",
            prior_period="FY2023",
            current_period="FY2024",
            scope="consolidated",
            knowledge_as_of="2025-05-01",
            selected_source_id=pinned_source_id,
            require_explanation=True,
            language="vi",
        )
        res_pinned = execute_variance_analysis(req_pinned, vn_provider=provider)
        assert res_pinned["status"] == "PARTIAL"
        assert not (res_pinned.get("management_explanations") or ())
