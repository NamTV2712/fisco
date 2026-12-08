"""Auditable two-period credit-review memo, live-formula Excel exporter, and reviewer approval workflow (M17)."""

from __future__ import annotations

from datetime import UTC, datetime
from decimal import Decimal, ROUND_HALF_UP
from pathlib import Path
from typing import Any, Literal

import openpyxl  # type: ignore[import-untyped]
from openpyxl.styles import Alignment, Font, PatternFill  # type: ignore[import-untyped]
from pydantic import BaseModel, ConfigDict, Field

from src.retrieval.canonical_json import canonical_sha256


class SourceLocator(BaseModel):
    """Reopenable primary evidence pointer pinned by document hash and physical coordinates."""

    model_config = ConfigDict(extra="forbid", strict=True, frozen=True)

    role: str = Field(min_length=1)  # "prior_operand" | "current_operand" | "management_explanation" | "ratio_operand"
    document_id: str = Field(min_length=1)
    page_1based: int | None = Field(default=None, ge=1)
    document_sha256: str | None = None
    cell_or_span: str | None = None
    raw_value: str | None = None
    official_url: str | None = None


class ManagementReason(BaseModel):
    """Verbatim management explanation bound to a verified source document and page."""

    model_config = ConfigDict(extra="forbid", strict=True, frozen=True)

    source_id: str = Field(min_length=1)
    source_role: str = Field(min_length=1)
    page_1based: int | None = Field(default=None, ge=1)
    scope: str = Field(min_length=1)
    quoted_span: str = Field(min_length=1)


class CreditReviewMetricRow(BaseModel):
    """One reconciled two-period credit metric with operands, deltas, explanation, and locators."""

    model_config = ConfigDict(extra="forbid", strict=True, frozen=True)

    metric_id: str = Field(min_length=1)
    label: str = Field(min_length=1)
    prior_value: str | None = None
    current_value: str | None = None
    abs_delta: str | None = None
    pct_delta: str | None = None
    unit: str = Field(min_length=1)
    scope: str = Field(min_length=1)
    status: Literal["VERIFIED", "PARTIAL", "ABSTAIN"]
    disclosed_reasons: tuple[ManagementReason, ...] = ()
    unresolved_questions: tuple[str, ...] = ()
    source_locators: tuple[SourceLocator, ...] = ()


class CreditReviewRequest(BaseModel):
    """Inputs for one reproducible two-period credit review."""

    model_config = ConfigDict(extra="forbid", strict=True, frozen=True)

    market: Literal["VN_HOSE", "US_SEC"]
    issuer: str = Field(min_length=1)
    prior_period: str = Field(min_length=1)
    current_period: str = Field(min_length=1)
    knowledge_as_of: str = Field(min_length=1)
    pinned_document: str | None = None
    language: Literal["vi", "en"] = "vi"


class CreditReviewApproval(BaseModel):
    """Reviewer signoff pinning the exact evidence fingerprint at approval time."""

    model_config = ConfigDict(extra="forbid", strict=True, frozen=True)

    reviewer_id: str = Field(min_length=1)
    approved_at: str = Field(min_length=1)
    decision: Literal["APPROVED", "RETURNED"]
    evidence_fingerprint: str = Field(pattern=r"^sha256:[0-9a-f]{64}$")
    notes: str = ""


class CreditReviewMemo(BaseModel):
    """Complete one-page auditable credit-review packet."""

    model_config = ConfigDict(extra="forbid", strict=True, frozen=True)

    schema_version: str = "fisco-credit-review-memo-v1"
    memo_id: str = Field(min_length=1)
    request: CreditReviewRequest
    rows: tuple[CreditReviewMetricRow, ...] = Field(min_length=1)
    evidence_fingerprint: str = Field(pattern=r"^sha256:[0-9a-f]{64}$")
    approval: CreditReviewApproval | None = None


def compute_memo_evidence_fingerprint(
    request: CreditReviewRequest,
    rows: tuple[CreditReviewMetricRow, ...],
) -> str:
    """Compute canonical SHA-256 over review date, pin, operands, explanations, and source hashes."""
    payload = {
        "market": request.market,
        "issuer": request.issuer,
        "prior_period": request.prior_period,
        "current_period": request.current_period,
        "knowledge_as_of": request.knowledge_as_of,
        "pinned_document": request.pinned_document,
        "rows": [row.model_dump(mode="json") for row in rows],
    }
    return canonical_sha256(payload)


def build_credit_review_memo(
    request: CreditReviewRequest,
    rows: tuple[CreditReviewMetricRow, ...],
    *,
    memo_id: str | None = None,
) -> CreditReviewMemo:
    fp = compute_memo_evidence_fingerprint(request, rows)
    mid = memo_id or f"memo_{request.market.lower()}_{request.issuer.lower()}_{fp[7:19]}"
    return CreditReviewMemo(
        memo_id=mid,
        request=request,
        rows=rows,
        evidence_fingerprint=fp,
        approval=None,
    )


def approve_credit_review_memo(
    memo: CreditReviewMemo,
    *,
    reviewer_id: str,
    decision: Literal["APPROVED", "RETURNED"] = "APPROVED",
    notes: str = "",
    approved_at: str | None = None,
) -> CreditReviewMemo:
    """Attach immutable reviewer approval pinned to the memo's exact evidence fingerprint."""
    stamp = approved_at or datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
    approval = CreditReviewApproval(
        reviewer_id=reviewer_id,
        approved_at=stamp,
        decision=decision,
        evidence_fingerprint=memo.evidence_fingerprint,
        notes=notes,
    )
    return memo.model_copy(update={"approval": approval})


def verify_reopened_memo(
    approved_memo: CreditReviewMemo,
    replayed_memo: CreditReviewMemo,
) -> tuple[bool, list[str]]:
    """Verify that reopening an approved memo reproduces its exact operands, sources, and fingerprint."""
    issues: list[str] = []
    if approved_memo.approval is None:
        issues.append("memo_not_approved")
    elif approved_memo.approval.evidence_fingerprint != approved_memo.evidence_fingerprint:
        issues.append("approval_fingerprint_mismatch")
    if approved_memo.evidence_fingerprint != replayed_memo.evidence_fingerprint:
        issues.append("replayed_evidence_fingerprint_drift")
    if len(approved_memo.rows) != len(replayed_memo.rows):
        issues.append("row_count_mismatch")
    else:
        for orig, rep in zip(approved_memo.rows, replayed_memo.rows, strict=True):
            if orig.metric_id != rep.metric_id or orig.status != rep.status:
                issues.append(f"status_drift:{orig.metric_id}:{orig.status}->{rep.status}")
            if orig.prior_value != rep.prior_value or orig.current_value != rep.current_value:
                issues.append(f"operand_drift:{orig.metric_id}")
    return len(issues) == 0, issues


def _to_float_or_str(val: str | None) -> float | str:
    if val is None:
        return ""
    try:
        return float(Decimal(val))
    except Exception:
        return val


def export_credit_review_workbook(memo: CreditReviewMemo, out_path: Path) -> Path:
    """Export one-page credit-review memo to a live-formula openpyxl Excel workbook."""
    wb = openpyxl.Workbook()
    header_fill = PatternFill(start_color="1F3864", end_color="1F3864", fill_type="solid")
    sub_fill = PatternFill(start_color="D9E1F2", end_color="D9E1F2", fill_type="solid")
    header_font = Font(color="FFFFFF", bold=True, size=11)
    bold_font = Font(bold=True)
    title_font = Font(bold=True, size=14, color="1F3864")

    # Sheet 1: Credit_Review_Memo
    ws = wb.active
    assert ws is not None
    ws.title = "Credit_Review_Memo"
    ws["A1"] = f"FiSco Auditable Two-Period Credit Review — {memo.request.issuer} ({memo.request.market})"
    ws["A1"].font = title_font

    meta_rows = [
        ("Memo ID", memo.memo_id),
        ("Issuer / Market", f"{memo.request.issuer} ({memo.request.market})"),
        ("Comparison Periods", f"{memo.request.prior_period} -> {memo.request.current_period}"),
        ("Review Date (knowledge_as_of)", memo.request.knowledge_as_of),
        ("Pinned Document", memo.request.pinned_document or "None (cutoff-eligible latest)"),
        ("Evidence Fingerprint", memo.evidence_fingerprint),
        ("Reviewer Signoff", f"{memo.approval.decision} by {memo.approval.reviewer_id} @ {memo.approval.approved_at}" if memo.approval else "PENDING"),
    ]
    for r_idx, (k, v) in enumerate(meta_rows, start=2):
        ws.cell(row=r_idx, column=1, value=k).font = bold_font
        ws.cell(row=r_idx, column=2, value=v)

    table_header_row = 10
    headers = [
        "Metric",
        "Scope",
        f"Prior ({memo.request.prior_period})",
        f"Current ({memo.request.current_period})",
        "Abs Delta (Formula)",
        "Pct / bps Delta (Formula)",
        "Unit",
        "Status",
        "Disclosed Management Explanation",
        "Unresolved Questions",
    ]
    for c_idx, h in enumerate(headers, start=1):
        cell = ws.cell(row=table_header_row, column=c_idx, value=h)
        cell.fill = header_fill
        cell.font = header_font
        cell.alignment = Alignment(horizontal="center", wrap_text=True)

    for offset, row in enumerate(memo.rows, start=1):
        r = table_header_row + offset
        prior_num = _to_float_or_str(row.prior_value)
        curr_num = _to_float_or_str(row.current_value)
        ws.cell(row=r, column=1, value=row.label)
        ws.cell(row=r, column=2, value=row.scope)
        ws.cell(row=r, column=3, value=prior_num)
        ws.cell(row=r, column=4, value=curr_num)
        if isinstance(prior_num, float) and isinstance(curr_num, float):
            ws.cell(row=r, column=5, value=f"=D{r}-C{r}")
            if row.unit in {"%", "pp"}:
                ws.cell(row=r, column=5).number_format = '0.00" pp"'
                ws.cell(row=r, column=6, value=f"=(D{r}-C{r})*100")
                ws.cell(row=r, column=6).number_format = '0" bps"'
            elif row.unit == "bps":
                ws.cell(row=r, column=5).number_format = '0" bps"'
                ws.cell(row=r, column=6, value=f"=(D{r}-C{r})/100")
                ws.cell(row=r, column=6).number_format = '0.00" pp"'
            else:
                ws.cell(
                    row=r,
                    column=6,
                    value=f'=IF(C{r}=0,"N/A (prior=0)",IF(C{r}<0,"N/A (negative prior)",(D{r}-C{r})/C{r}))',
                )
                ws.cell(row=r, column=6).number_format = "0.00%"
        else:
            ws.cell(row=r, column=5, value=row.abs_delta or "")
            ws.cell(row=r, column=6, value=row.pct_delta or "")
        ws.cell(row=r, column=7, value=row.unit)
        ws.cell(row=r, column=8, value=row.status)
        reason_txt = " | ".join(
            f"[{m.source_id} p.{m.page_1based}] {m.quoted_span[:240]}" for m in row.disclosed_reasons
        )
        ws.cell(row=r, column=9, value=reason_txt or "None verified under current cutoff/pin")
        ws.cell(row=r, column=10, value="; ".join(row.unresolved_questions) or "None")
        for col_i in (9, 10):
            ws.cell(row=r, column=col_i).alignment = Alignment(wrap_text=True, vertical="top")

    # Sheet 2: Evidence_Audit_Trail
    ws_ev = wb.create_sheet("Evidence_Audit_Trail")
    ev_headers = [
        "Metric", "Role", "Document ID", "Page (1-based)", "Document SHA-256",
        "Cell / Span Locator", "Printed Raw Value", "Official URL",
    ]
    for c_idx, h in enumerate(ev_headers, start=1):
        cell = ws_ev.cell(row=1, column=c_idx, value=h)
        cell.fill = header_fill
        cell.font = header_font
    ev_r = 2
    for row in memo.rows:
        for loc in row.source_locators:
            ws_ev.cell(row=ev_r, column=1, value=row.label)
            ws_ev.cell(row=ev_r, column=2, value=loc.role)
            ws_ev.cell(row=ev_r, column=3, value=loc.document_id)
            ws_ev.cell(row=ev_r, column=4, value=loc.page_1based)
            ws_ev.cell(row=ev_r, column=5, value=loc.document_sha256 or "")
            ws_ev.cell(row=ev_r, column=6, value=loc.cell_or_span or "")
            ws_ev.cell(row=ev_r, column=7, value=loc.raw_value or "")
            ws_ev.cell(row=ev_r, column=8, value=loc.official_url or "")
            ev_r += 1

    # Sheet 3: Reviewer_Signoff
    ws_rev = wb.create_sheet("Reviewer_Signoff")
    rev_rows = [
        ("Reviewer ID", memo.approval.reviewer_id if memo.approval else "PENDING"),
        ("Decision", memo.approval.decision if memo.approval else "PENDING"),
        ("Approved At (UTC)", memo.approval.approved_at if memo.approval else ""),
        ("Notes", memo.approval.notes if memo.approval else ""),
        ("Pinned Evidence Fingerprint", memo.approval.evidence_fingerprint if memo.approval else ""),
        ("Fingerprint Verification Formula", '=IF(B5=Credit_Review_Memo!B7,"MATCH","DRIFT_DETECTED")'),
    ]
    for r_idx, (k, v) in enumerate(rev_rows, start=1):
        c1 = ws_rev.cell(row=r_idx, column=1, value=k)
        c1.font = bold_font
        c1.fill = sub_fill
        ws_rev.cell(row=r_idx, column=2, value=v)

    # Set clean column widths
    for sheet in (ws, ws_ev, ws_rev):
        for col in sheet.columns:
            letter = col[0].column_letter
            sheet.column_dimensions[letter].width = min(48, max(16, max((len(str(c.value or "")) for c in col), default=16) + 2))

    out_path.parent.mkdir(parents=True, exist_ok=True)
    wb.save(out_path)
    return out_path


def compute_delta_strings(prior: Decimal, current: Decimal, *, is_percent_metric: bool = False) -> tuple[str, str]:
    abs_d = (current - prior).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
    if is_percent_metric:
        return f"{abs_d:+.2f}", f"{abs_d:+.2f} pp"
    if prior == 0:
        return f"{abs_d:+.2f}", "n/a"
    pct_d = ((current - prior) / abs(prior) * Decimal(100)).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
    return f"{abs_d:+.2f}", f"{pct_d:+.2f}%"


def build_practitioner_study_harness() -> dict[str, Any]:
    """Counterbalanced 4-analyst timing & reviewer-acceptance study protocol (honestly marked unmeasured)."""
    return {
        "schema": "fisco-m17-practitioner-study-harness-v1",
        "status": "unmeasured",
        "practitioner_runs_completed": 0,
        "median_time_saved_pct": None,
        "target_median_time_reduction_pct": 30.0,
        "design": {
            "analysts": 4,
            "within_subject_counterbalanced": True,
            "arms": ["manual_pdf_and_excel", "fisco_credit_review_workflow"],
            "markets": ["VN_HOSE", "US_SEC"],
            "primary_endpoint": "median elapsed minutes to a correctly sourced, reviewer-accepted credit memo",
            "secondary_endpoints": [
                "reviewer_rejection_rate",
                "citation_reopen_accuracy",
                "cutoff_and_scope_error_count",
            ],
            "disclosure": "No human credit analysts ran the timing protocol in this automated engineering cycle; analyst time saved is reported strictly as unmeasured.",
        },
    }
