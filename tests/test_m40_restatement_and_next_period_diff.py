"""M40 Next-Period & Restatement Diff Workflow — 4 Historical Filing Acceptance Scenarios."""

from __future__ import annotations

from src.runtime.credit_review_memo import (
    CreditReviewMemo,
    CreditReviewMetricRow,
    CreditReviewRequest,
    ManagementReason,
    SourceLocator,
    approve_credit_review_memo,
    build_credit_review_memo,
    reconcile_memo_with_new_filing,
)


def _baseline_approved_memo() -> tuple[CreditReviewMemo, CreditReviewRequest, tuple[CreditReviewMetricRow, ...]]:
    req = CreditReviewRequest(
        market="US_SEC",
        issuer="AMCOR",
        prior_period="FY2022",
        current_period="FY2023",
        knowledge_as_of="2023-09-01",
        language="en",
    )
    rows = (
        CreditReviewMetricRow(
            metric_id="net_sales",
            label="Net Sales",
            prior_value="14544",
            current_value="14694",
            abs_delta="+150.00",
            pct_delta="+1.03%",
            unit="USD million",
            scope="consolidated",
            status="VERIFIED",
            disclosed_reasons=(
                ManagementReason(
                    source_id="AMCOR_2023_10K",
                    source_role="filing",
                    page_1based=49,
                    scope="consolidated",
                    quoted_span="Net sales increased 1% reflecting pass-through of higher raw material costs.",
                ),
            ),
            source_locators=(
                SourceLocator(
                    role="current_operand",
                    document_id="AMCOR_2023_10K",
                    page_1based=49,
                    document_sha256="sha256:" + "1" * 64,
                    raw_value="14,694",
                ),
            ),
        ),
    )
    approved = approve_credit_review_memo(
        build_credit_review_memo(req, rows),
        reviewer_id="credit_head_01",
        approved_at="2023-09-02T09:00:00Z",
    )
    return approved, req, rows


def test_m40_01_duplicate_filing_is_noop_and_preserves_approved_memo() -> None:
    approved, req, rows = _baseline_approved_memo()
    diff = reconcile_memo_with_new_filing(
        approved,
        req,
        rows,
        new_filing_published_at="2023-08-17",
        new_filing_sha256="sha256:" + "1" * 64,
        prior_filing_sha256="sha256:" + "1" * 64,
    )
    assert diff.decision == "NOOP_DUPLICATE_FILING"
    assert diff.new_draft_memo is None
    assert diff.impacted_metric_ids == ()
    assert diff.preserved_approved_memo == approved


def test_m40_02_restatement_number_changed_creates_new_unapproved_draft_with_side_by_side_sources() -> None:
    approved, req, rows = _baseline_approved_memo()
    restated_req = req.model_copy(update={"knowledge_as_of": "2023-11-15"})
    restated_rows = (
        rows[0].model_copy(
            update={
                "current_value": "14680",
                "abs_delta": "+136.00",
                "pct_delta": "+0.94%",
                "source_locators": (
                    SourceLocator(
                        role="current_operand",
                        document_id="AMCOR_2023_10KA",
                        page_1based=49,
                        document_sha256="sha256:" + "2" * 64,
                        raw_value="14,680",
                    ),
                ),
            }
        ),
    )
    diff = reconcile_memo_with_new_filing(
        approved,
        restated_req,
        restated_rows,
        new_filing_published_at="2023-11-10",
        new_filing_sha256="sha256:" + "2" * 64,
        prior_filing_sha256="sha256:" + "1" * 64,
    )
    assert diff.decision == "DRAFT_CREATED_NUMERIC_CHANGE"
    assert diff.impacted_metric_ids == ("net_sales",)
    assert diff.new_draft_memo is not None
    assert diff.new_draft_memo.approval is None
    assert diff.new_draft_memo.evidence_fingerprint != approved.evidence_fingerprint
    # Approved memo at old knowledge_as_of is preserved 100% immutably!
    assert diff.preserved_approved_memo == approved
    assert diff.preserved_approved_memo.request.knowledge_as_of == "2023-09-01"
    # Side-by-side 2-source provenance recorded
    assert diff.metric_deltas[0].change_kind == "numeric_changed"
    assert diff.metric_deltas[0].old_current_value == "14694"
    assert diff.metric_deltas[0].new_current_value == "14680"
    assert diff.metric_deltas[0].old_sources[0].document_id == "AMCOR_2023_10K"
    assert diff.metric_deltas[0].new_sources[0].document_id == "AMCOR_2023_10KA"


def test_m40_03_disclosure_only_changed_creates_disclosure_draft_without_numeric_change() -> None:
    approved, req, rows = _baseline_approved_memo()
    updated_req = req.model_copy(update={"knowledge_as_of": "2023-11-15"})
    updated_rows = (
        rows[0].model_copy(
            update={
                "disclosed_reasons": (
                    ManagementReason(
                        source_id="AMCOR_2023_10KA",
                        source_role="filing",
                        page_1based=50,
                        scope="consolidated",
                        quoted_span="Amended Note 4 clarifies FX headwind of -3% and divestiture impact of -1%.",
                    ),
                ),
            }
        ),
    )
    diff = reconcile_memo_with_new_filing(
        approved,
        updated_req,
        updated_rows,
        new_filing_published_at="2023-11-10",
        new_filing_sha256="sha256:" + "3" * 64,
        prior_filing_sha256="sha256:" + "1" * 64,
    )
    assert diff.decision == "DRAFT_CREATED_DISCLOSURE_ONLY"
    assert diff.impacted_metric_ids == ("net_sales",)
    assert diff.metric_deltas[0].change_kind == "disclosure_only_changed"
    assert diff.metric_deltas[0].disclosure_changed is True
    assert diff.new_draft_memo is not None and diff.new_draft_memo.approval is None
    assert diff.preserved_approved_memo == approved


def test_m40_04_post_cutoff_revision_is_deferred_and_never_leaks_into_earlier_as_of() -> None:
    approved, req, rows = _baseline_approved_memo()
    restated_rows = (rows[0].model_copy(update={"current_value": "14680"}),)
    # Filing published on 2023-11-10 MUST be deferred when review cutoff is 2023-09-01!
    diff = reconcile_memo_with_new_filing(
        approved,
        req,
        restated_rows,
        new_filing_published_at="2023-11-10",
        new_filing_sha256="sha256:" + "4" * 64,
        prior_filing_sha256="sha256:" + "1" * 64,
    )
    assert diff.decision == "DEFERRED_POST_CUTOFF"
    assert diff.new_draft_memo is None
    assert diff.impacted_metric_ids == ()
    assert diff.preserved_approved_memo == approved
