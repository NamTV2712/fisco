"""M17 tests: auditable credit-review memo, live-formula Excel export, and reopen drift detection."""

from __future__ import annotations

from pathlib import Path

import openpyxl

from src.runtime.credit_review_memo import (
    CreditReviewMetricRow,
    CreditReviewRequest,
    ManagementReason,
    SourceLocator,
    approve_credit_review_memo,
    build_credit_review_memo,
    build_practitioner_study_harness,
    export_credit_review_workbook,
    verify_reopened_memo,
)


def _sample_memo(*, knowledge_as_of: str = "2025-05-01", status: str = "VERIFIED"):
    req = CreditReviewRequest(
        market="VN_HOSE",
        issuer="MSN",
        prior_period="FY2023",
        current_period="FY2024",
        knowledge_as_of=knowledge_as_of,
        language="vi",
    )
    row = CreditReviewMetricRow(
        metric_id="revenue",
        label="Consolidated Net Revenue",
        prior_value="78252",
        current_value="83178",
        abs_delta="+4926.00",
        pct_delta="+6.30%",
        unit="VND billion",
        scope="consolidated",
        status=status,  # type: ignore[arg-type]
        disclosed_reasons=(
            ManagementReason(
                source_id="VN_DOC:MSN_FY2024_ANNUAL_REPORT",
                source_role="annual_report",
                page_1based=51,
                scope="consolidated",
                quoted_span="Doanh thu thuần tăng 6,3% nhờ tăng trưởng mảng tiêu dùng bán lẻ cốt lõi.",
            ),
        ) if status == "VERIFIED" else (),
        unresolved_questions=() if status == "VERIFIED" else ("No companion eligible before 2025-04-25",),
        source_locators=(
            SourceLocator(
                role="current_operand",
                document_id="VN_DOC:MSN_FY2024_FS",
                page_1based=7,
                document_sha256="sha256:" + "a" * 64,
                cell_or_span="Doanh thu thuần | Năm 2024",
                raw_value="83.178",
                official_url="https://staticfile.hsx.vn/example.pdf",
            ),
        ),
    )
    return build_credit_review_memo(req, (row,))


def test_credit_review_approval_reopen_and_drift_detection() -> None:
    memo = _sample_memo(knowledge_as_of="2025-05-01", status="VERIFIED")
    approved = approve_credit_review_memo(memo, reviewer_id="rev-01", notes="Approved")
    assert approved.approval is not None
    assert approved.approval.evidence_fingerprint == approved.evidence_fingerprint

    # Reopening on exact same review date -> zero drift
    reopened = _sample_memo(knowledge_as_of="2025-05-01", status="VERIFIED")
    ok, issues = verify_reopened_memo(approved, reopened)
    assert ok is True and issues == []

    # Reopening on earlier cutoff where explanation is unavailable -> drift detected!
    earlier = _sample_memo(knowledge_as_of="2025-04-01", status="PARTIAL")
    ok_drift, drift_issues = verify_reopened_memo(approved, earlier)
    assert ok_drift is False
    assert "replayed_evidence_fingerprint_drift" in drift_issues
    assert any(x.startswith("status_drift:revenue:VERIFIED->PARTIAL") for x in drift_issues)


def test_export_credit_review_workbook_writes_live_excel_formulas(tmp_path: Path) -> None:
    memo = approve_credit_review_memo(_sample_memo(), reviewer_id="rev-01", notes="LGTM")
    out_xlsx = tmp_path / "memo.xlsx"
    export_credit_review_workbook(memo, out_xlsx)
    assert out_xlsx.is_file()

    wb = openpyxl.load_workbook(out_xlsx, data_only=False)
    assert set(wb.sheetnames) == {"Credit_Review_Memo", "Evidence_Audit_Trail", "Reviewer_Signoff"}
    ws = wb["Credit_Review_Memo"]
    assert ws["E11"].value == "=D11-C11"
    assert ws["F11"].value == '=IF(C11=0,"N/A (prior=0)",IF(C11<0,"N/A (negative prior)",(D11-C11)/C11))'
    ws_rev = wb["Reviewer_Signoff"]
    assert ws_rev["B6"].value == '=IF(B5=Credit_Review_Memo!B7,"MATCH","DRIFT_DETECTED")'
    assert ws_rev["B5"].value == memo.evidence_fingerprint


def test_practitioner_study_harness_is_honestly_unmeasured() -> None:
    study = build_practitioner_study_harness()
    assert study["status"] == "unmeasured"
    assert study["practitioner_runs_completed"] == 0
    assert study["median_time_saved_pct"] is None
