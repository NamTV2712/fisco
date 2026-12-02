"""Cross-Market Vietnam (VAS / HOSE) <-> U.S. (US-GAAP / SEC EDGAR) Comparison Engine.

Compares verified financial metrics side-by-side across Vietnam and U.S. listed companies
while strictly preserving FiSco's core invariants:
1. Every numeric value carries an explicit `TypedMetricValue` (`value_kind`: `ratio`,
   `percent`, `percentage_point`, `amount`, `count`, `multiple`), currency, and `scale_factor`
   — NEVER inferring percent vs ratio from numeric magnitude (`1.50%` NEVER becomes `150%`).
2. Per-request `knowledge_as_of` defaults to the application UTC clock (never a hardcoded
   future date), and carries actual `fiscal_period`, `fiscal_period_end`, `reporting_scope`,
   `selected_filing_id`, and `definition_basis` from provider to API, Chat, Charts, and Excel.
3. Dimensionless `%` ratios are directly comparable on one unified table and declarative
   `chart_spec`; spreads are emitted explicitly as `percentage_point` (`pp`) ONLY after
   disclosing differing accounting regimes (`VAS` vs `US-GAAP`) and fiscal year-end dates.
4. Absolute monetary metrics strictly preserve native currencies (`VND` vs `USD`) without
   unverified FX conversion.
"""

from __future__ import annotations

import io
import time
from datetime import date, datetime, timezone
from decimal import Decimal
from typing import Any, Callable, Sequence

from src.runtime.value_contract import TypedMetricValue, parse_typed_metric_value
from src.runtime.vietnam_provider import VietnamVasProvider

RATIO_METRICS: frozenset[str] = frozenset({"gross_margin", "operating_margin", "net_margin", "cir"})

_METRIC_LABELS_VI: dict[str, str] = {
    "gross_margin": "Biên lợi nhuận gộp",
    "operating_margin": "Biên lợi nhuận hoạt động",
    "net_margin": "Biên lợi nhuận ròng",
    "revenue": "Doanh thu thuần",
    "net_income": "Lợi nhuận sau thuế",
    "pretax_income": "Lợi nhuận trước thuế",
    "total_assets": "Tổng tài sản",
}

_METRIC_LABELS_EN: dict[str, str] = {
    "gross_margin": "Gross Margin",
    "operating_margin": "Operating Margin",
    "net_margin": "Net Margin",
    "revenue": "Revenue",
    "net_income": "Net Income",
    "pretax_income": "Profit Before Tax",
    "total_assets": "Total Assets",
}

_VN_QUESTION_TEMPLATES: dict[str, str] = {
    "gross_margin": "Biên lợi nhuận gộp {scope_vi} {period_vi} của {ticker} là bao nhiêu?",
    "operating_margin": "Biên lợi nhuận hoạt động {scope_vi} {period_vi} của {ticker} là bao nhiêu?",
    "net_margin": "Biên lợi nhuận sau thuế {scope_vi} {period_vi} của {ticker} là bao nhiêu?",
    "revenue": "Doanh thu thuần {scope_vi} {period_vi} của {ticker} là bao nhiêu?",
    "net_income": "Lợi nhuận sau thuế {scope_vi} {period_vi} của {ticker} là bao nhiêu?",
    "pretax_income": "Lợi nhuận trước thuế {scope_vi} {period_vi} của {ticker} là bao nhiêu?",
    "total_assets": "Tổng tài sản {scope_vi} {period_vi} của {ticker} là bao nhiêu?",
}

_US_QUESTION_TEMPLATES: dict[str, str] = {
    "gross_margin": "What was {ticker}'s {period_en} gross margin?",
    "operating_margin": "What was {ticker}'s {period_en} operating margin?",
    "net_margin": "What was {ticker}'s {period_en} net profit margin?",
    "revenue": "What was {ticker}'s {period_en} revenue?",
    "net_income": "What was {ticker}'s {period_en} net income?",
    "pretax_income": "What was {ticker}'s {period_en} income before taxes?",
    "total_assets": "What were {ticker}'s {period_en} total assets?",
}


def _default_utc_today() -> date:
    return datetime.now(timezone.utc).date()


def _period_to_vi(period: str) -> str:
    p = (period or "FY2024").strip().upper()
    if p.startswith("FY") and len(p) == 6:
        return f"năm {p[2:]}"
    if p.startswith("Q") and "FY" in p:
        q = p[1]
        yr = p[-4:]
        return f"quý {q} năm {yr}"
    return p


def _scope_to_vi(scope: str) -> str:
    return "báo cáo riêng công ty mẹ" if scope == "parent" else "hợp nhất"


def _extract_typed_value(
    c0: dict[str, Any],
    *,
    metric_id: str,
    default_currency: str,
) -> TypedMetricValue | None:
    is_ratio = metric_id in RATIO_METRICS
    explicit_kind = c0.get("value_kind")
    unit = c0.get("unit") or ("%" if is_ratio else default_currency)
    currency = None if is_ratio else (c0.get("currency") or (c0.get("unit") if str(c0.get("unit") or "").upper() in {"VND", "USD", "EUR"} else default_currency))
    scale = c0.get("scale_factor") or Decimal("1")
    return parse_typed_metric_value(
        c0.get("value"),
        value_kind=explicit_kind,
        unit=unit,
        currency=currency,
        scale_factor=scale,
        display_hint=c0.get("display_value"),
        is_ratio_metric=is_ratio,
    )


def _extract_filing_metadata(
    c0: dict[str, Any],
    res_srcs: Sequence[dict[str, Any]],
    *,
    fallback_period: str,
    fallback_scope: str,
) -> dict[str, Any]:
    s0 = res_srcs[0] if res_srcs else {}
    return {
        "actual_fiscal_period": c0.get("fiscal_period") or s0.get("period") or fallback_period,
        "fiscal_period_end": c0.get("period_end") or s0.get("end") or None,
        "reporting_scope": c0.get("reporting_scope") or s0.get("scope") or fallback_scope,
        "selected_filing_id": (
            s0.get("source_id")
            or s0.get("accession")
            or s0.get("filing_id")
            or c0.get("accession")
            or None
        ),
        "document_sha256": s0.get("content_sha256") or s0.get("source_sha256") or None,
    }


def _build_cross_market_chart_spec(
    rows: list[dict[str, Any]],
    *,
    metrics: Sequence[str],
    period: str,
    language: str,
) -> dict[str, Any] | None:
    """Build a declarative bar-chart spec for directly comparable `%` ratios using `TypedMetricValue`."""
    ratio_list = [m for m in metrics if m in RATIO_METRICS]
    if not ratio_list:
        return None

    issuers_order: list[str] = []
    lookup: dict[tuple[str, str], float] = {}
    for r in rows:
        if r.get("status") != "VERIFIED" or r.get("metric_id") not in RATIO_METRICS:
            continue
        label = f"{r['ticker']} ({r['market']})"
        if label not in issuers_order:
            issuers_order.append(label)
        typed_val = parse_typed_metric_value(
            r.get("raw_value", r.get("value")),
            value_kind=r.get("value_kind"),
            unit=r.get("unit") or r.get("currency"),
            display_hint=r.get("display_value"),
            is_ratio_metric=True,
        )
        if typed_val is not None:
            lookup[(label, r["metric_id"])] = typed_val.to_chart_number()

    if not issuers_order or not lookup:
        return None

    labels_map = _METRIC_LABELS_VI if language == "vi" else _METRIC_LABELS_EN
    series = []
    for mid in ratio_list:
        pts = [
            {"x": iss_lbl, "y": lookup.get((iss_lbl, mid))}
            for iss_lbl in issuers_order
            if (iss_lbl, mid) in lookup
        ]
        if pts:
            series.append(
                {
                    "id": mid,
                    "label": labels_map.get(mid, mid),
                    "value_kind": "percent",
                    "unit": "%",
                    "points": pts,
                }
            )

    if not series:
        return None

    title = (
        f"So sánh tỷ lệ tài chính Việt Nam ↔ Hoa Kỳ ({period})"
        if language == "vi"
        else f"Vietnam vs U.S. Financial Ratio Comparison ({period})"
    )
    subtitle = (
        "Tỷ lệ % không phụ thuộc tiền tệ · Chế độ kế toán VAS (HOSE PDF) vs US-GAAP (SEC EDGAR)"
        if language == "vi"
        else "Currency-neutral % ratios · VAS (HOSE PDF) vs US-GAAP (SEC EDGAR)"
    )
    return {
        "schema": "fisco-chart-spec-v1",
        "chart_type": "grouped_bar" if len(series) > 1 else "bar",
        "title": title,
        "subtitle": subtitle,
        "x_label": "Doanh nghiệp (Thị trường)" if language == "vi" else "Issuer (Market)",
        "y_label": "%",
        "value_kind": "percent",
        "unit": "%",
        "categories": issuers_order,
        "series": series,
    }


def _compute_ratio_spreads(
    rows: list[dict[str, Any]],
    *,
    language: str,
) -> list[dict[str, Any]]:
    """Compute explicit `percentage_point` spreads across verified ratio pairs with basis & FY-end disclosure."""
    spreads: list[dict[str, Any]] = []
    by_metric: dict[str, list[dict[str, Any]]] = {}
    for r in rows:
        if r.get("status") == "VERIFIED" and r.get("metric_id") in RATIO_METRICS:
            by_metric.setdefault(r["metric_id"], []).append(r)

    for mid, mrows in by_metric.items():
        if len(mrows) < 2:
            continue
        left, right = mrows[0], mrows[1]
        lv = parse_typed_metric_value(
            left.get("raw_value", left.get("value")),
            value_kind=left.get("value_kind"),
            unit=left.get("unit"),
            display_hint=left.get("display_value"),
            is_ratio_metric=True,
        )
        rv = parse_typed_metric_value(
            right.get("raw_value", right.get("value")),
            value_kind=right.get("value_kind"),
            unit=right.get("unit"),
            display_hint=right.get("display_value"),
            is_ratio_metric=True,
        )
        if lv is None or rv is None:
            continue
        diff_pp = lv.to_percent_points() - rv.to_percent_points()
        spread_typed = TypedMetricValue(
            raw_value=diff_pp,
            value_kind="percentage_point",
            unit="pp",
            currency=None,
            scale_factor=Decimal("1"),
        )
        basis_differs = left.get("accounting_regime") != right.get("accounting_regime")
        fy_end_differs = bool(
            left.get("fiscal_period_end")
            and right.get("fiscal_period_end")
            and left.get("fiscal_period_end") != right.get("fiscal_period_end")
        )
        spreads.append(
            {
                "metric_id": mid,
                "left_issuer": f"{left['ticker']} ({left['market']})",
                "right_issuer": f"{right['ticker']} ({right['market']})",
                "left_basis": left.get("accounting_regime"),
                "right_basis": right.get("accounting_regime"),
                "left_period_end": left.get("fiscal_period_end"),
                "right_period_end": right.get("fiscal_period_end"),
                "basis_differs": basis_differs,
                "fiscal_year_end_differs": fy_end_differs,
                "value_kind": "percentage_point",
                "unit": "pp",
                "raw_value": str(diff_pp),
                "display_value": spread_typed.format_display(language=language, signed=True),
            }
        )
    return spreads


def compare_cross_market(
    *,
    vn_issuers: Sequence[str],
    us_issuers: Sequence[str],
    vn_provider: VietnamVasProvider,
    sec_service: Any | None = None,
    metrics: Sequence[str] = ("gross_margin", "revenue", "net_income"),
    period: str = "FY2024",
    scope: str = "consolidated",
    knowledge_as_of: str | None = None,
    language: str = "vi",
    clock: Callable[[], date] | None = None,
) -> dict[str, Any]:
    """Compare verified financial metrics across Vietnam (HOSE/VAS) and U.S. (SEC/US-GAAP) issuers."""
    started = time.perf_counter()
    lang = "en" if language == "en" else "vi"
    norm_scope = "parent" if str(scope or "").strip().casefold() in {"parent", "separate"} else "consolidated"
    period_vi = _period_to_vi(period)
    period_en = period.strip()
    scope_vi = _scope_to_vi(norm_scope)

    today_fn = clock if clock is not None else _default_utc_today
    cutoff = str(knowledge_as_of).strip() if knowledge_as_of else today_fn().isoformat()

    rows: list[dict[str, Any]] = []
    sources: list[dict[str, Any]] = []
    cit_idx = 0

    # 1. Vietnam issuers via VietnamVasProvider (official HOSE/IR PDFs, VAS)
    for raw_tk in vn_issuers:
        tk = str(raw_tk).strip().upper()
        if not tk:
            continue
        for mid in metrics:
            tmpl = _VN_QUESTION_TEMPLATES.get(mid)
            if tmpl is None:
                continue
            q = tmpl.format(ticker=tk, period_vi=period_vi, scope_vi=scope_vi)
            res = vn_provider.answer_question(q, knowledge_as_of=cutoff, language=lang)
            status = str(res.get("status") or "ABSTAIN")
            cells = list(res.get("cells") or [])
            res_srcs = list(res.get("sources") or [])
            if status == "VERIFIED" and cells:
                c0 = cells[0]
                typed_val = _extract_typed_value(c0, metric_id=mid, default_currency="VND")
                meta = _extract_filing_metadata(c0, res_srcs, fallback_period=period, fallback_scope=norm_scope)
                src_ids: list[int] = []
                for s in res_srcs:
                    cit_idx += 1
                    sources.append({**s, "citation": cit_idx, "market": "VN"})
                    src_ids.append(cit_idx)
                rows.append(
                    {
                        "ticker": c0.get("ticker") or tk,
                        "company": c0.get("company") or tk,
                        "market": "VN",
                        "accounting_regime": c0.get("accounting_basis") or "VAS-TT200",
                        "definition_basis": c0.get("definition_basis") or c0.get("accounting_basis") or "VAS-TT200",
                        "metric_id": mid,
                        "metric_label": (_METRIC_LABELS_VI if lang == "vi" else _METRIC_LABELS_EN).get(mid, mid),
                        "requested_period": period,
                        "fiscal_period": meta["actual_fiscal_period"],
                        "fiscal_period_end": meta["fiscal_period_end"],
                        "reporting_scope": meta["reporting_scope"],
                        "selected_filing_id": meta["selected_filing_id"],
                        "document_sha256": meta["document_sha256"],
                        "value_kind": typed_val.value_kind if typed_val else ("ratio" if mid in RATIO_METRICS else "amount"),
                        "unit": typed_val.unit if typed_val else ("%" if mid in RATIO_METRICS else "VND"),
                        "currency": typed_val.currency if typed_val else (None if mid in RATIO_METRICS else "VND"),
                        "scale_factor": str(typed_val.scale_factor) if typed_val else "1",
                        "comparable_directly": mid in RATIO_METRICS,
                        "raw_value": str(typed_val.raw_value) if typed_val else None,
                        "value": str(typed_val.raw_value) if typed_val else c0.get("value"),
                        "display_value": typed_val.format_display(language=lang) if typed_val else c0.get("display_value"),
                        "status": "VERIFIED",
                        "citations": src_ids,
                    }
                )
            else:
                rows.append(
                    {
                        "ticker": tk,
                        "company": tk,
                        "market": "VN",
                        "accounting_regime": "VAS",
                        "definition_basis": "VAS",
                        "metric_id": mid,
                        "metric_label": (_METRIC_LABELS_VI if lang == "vi" else _METRIC_LABELS_EN).get(mid, mid),
                        "requested_period": period,
                        "fiscal_period": period,
                        "fiscal_period_end": None,
                        "reporting_scope": norm_scope,
                        "selected_filing_id": None,
                        "document_sha256": None,
                        "value_kind": "ratio" if mid in RATIO_METRICS else "amount",
                        "unit": "%" if mid in RATIO_METRICS else "VND",
                        "currency": None if mid in RATIO_METRICS else "VND",
                        "scale_factor": "1",
                        "comparable_directly": mid in RATIO_METRICS,
                        "raw_value": None,
                        "value": None,
                        "display_value": None,
                        "status": status,
                        "citations": [],
                    }
                )

    # 2. U.S. issuers via LiveSecService (official SEC EDGAR XBRL/HTML, US-GAAP)
    for raw_tk in us_issuers:
        tk = str(raw_tk).strip().upper()
        if not tk:
            continue
        for mid in metrics:
            tmpl = _US_QUESTION_TEMPLATES.get(mid)
            if tmpl is None:
                continue
            if sec_service is None:
                rows.append(
                    {
                        "ticker": tk,
                        "company": tk,
                        "market": "US_SEC",
                        "accounting_regime": "US-GAAP",
                        "definition_basis": "US-GAAP",
                        "metric_id": mid,
                        "metric_label": (_METRIC_LABELS_VI if lang == "vi" else _METRIC_LABELS_EN).get(mid, mid),
                        "requested_period": period,
                        "fiscal_period": period,
                        "fiscal_period_end": None,
                        "reporting_scope": norm_scope,
                        "selected_filing_id": None,
                        "document_sha256": None,
                        "value_kind": "ratio" if mid in RATIO_METRICS else "amount",
                        "unit": "%" if mid in RATIO_METRICS else "USD",
                        "currency": None if mid in RATIO_METRICS else "USD",
                        "scale_factor": "1",
                        "comparable_directly": mid in RATIO_METRICS,
                        "raw_value": None,
                        "value": None,
                        "display_value": None,
                        "status": "UNAVAILABLE",
                        "citations": [],
                    }
                )
                continue
            q = tmpl.format(ticker=tk, period_en=period_en)
            res = sec_service.answer_live_question(q, knowledge_as_of=cutoff, language="en")
            status = str(res.get("status") or "ABSTAIN")
            cells = list(res.get("cells") or [])
            res_srcs = list(res.get("sources") or [])
            if status == "VERIFIED" and cells:
                c0 = cells[0]
                typed_val = _extract_typed_value(c0, metric_id=mid, default_currency="USD")
                meta = _extract_filing_metadata(c0, res_srcs, fallback_period=period, fallback_scope=norm_scope)
                src_ids = []
                for s in res_srcs:
                    cit_idx += 1
                    sources.append({**s, "citation": cit_idx, "market": "US_SEC"})
                    src_ids.append(cit_idx)
                rows.append(
                    {
                        "ticker": c0.get("ticker") or tk,
                        "company": c0.get("company") or tk,
                        "market": "US_SEC",
                        "accounting_regime": "US-GAAP",
                        "definition_basis": c0.get("definition_basis") or "US-GAAP",
                        "metric_id": mid,
                        "metric_label": (_METRIC_LABELS_VI if lang == "vi" else _METRIC_LABELS_EN).get(mid, mid),
                        "requested_period": period,
                        "fiscal_period": meta["actual_fiscal_period"],
                        "fiscal_period_end": meta["fiscal_period_end"],
                        "reporting_scope": meta["reporting_scope"],
                        "selected_filing_id": meta["selected_filing_id"],
                        "document_sha256": meta["document_sha256"],
                        "value_kind": typed_val.value_kind if typed_val else ("ratio" if mid in RATIO_METRICS else "amount"),
                        "unit": typed_val.unit if typed_val else ("%" if mid in RATIO_METRICS else "USD"),
                        "currency": typed_val.currency if typed_val else (None if mid in RATIO_METRICS else "USD"),
                        "scale_factor": str(typed_val.scale_factor) if typed_val else "1",
                        "comparable_directly": mid in RATIO_METRICS,
                        "raw_value": str(typed_val.raw_value) if typed_val else None,
                        "value": str(typed_val.raw_value) if typed_val else str(c0.get("value")),
                        "display_value": typed_val.format_display(language=lang) if typed_val else c0.get("display_value"),
                        "status": "VERIFIED",
                        "citations": src_ids,
                    }
                )
            else:
                rows.append(
                    {
                        "ticker": tk,
                        "company": tk,
                        "market": "US_SEC",
                        "accounting_regime": "US-GAAP",
                        "definition_basis": "US-GAAP",
                        "metric_id": mid,
                        "metric_label": (_METRIC_LABELS_VI if lang == "vi" else _METRIC_LABELS_EN).get(mid, mid),
                        "requested_period": period,
                        "fiscal_period": period,
                        "fiscal_period_end": None,
                        "reporting_scope": norm_scope,
                        "selected_filing_id": None,
                        "document_sha256": None,
                        "value_kind": "ratio" if mid in RATIO_METRICS else "amount",
                        "unit": "%" if mid in RATIO_METRICS else "USD",
                        "currency": None if mid in RATIO_METRICS else "USD",
                        "scale_factor": "1",
                        "comparable_directly": mid in RATIO_METRICS,
                        "raw_value": None,
                        "value": None,
                        "display_value": None,
                        "status": status,
                        "citations": [],
                    }
                )

    verified_count = sum(1 for r in rows if r["status"] == "VERIFIED")
    if verified_count == len(rows) and rows:
        overall_status = "VERIFIED"
    elif verified_count > 0:
        overall_status = "PARTIAL"
    else:
        overall_status = "ABSTAIN"

    # Surface fiscal year-end differences and accounting basis differences explicitly
    verified_ends: dict[str, str] = {}
    verified_bases: dict[str, str] = {}
    for r in rows:
        if r["status"] != "VERIFIED":
            continue
        lbl = f"{r['ticker']} ({r['market']})"
        if r.get("fiscal_period_end"):
            verified_ends[lbl] = str(r["fiscal_period_end"])
        if r.get("accounting_regime"):
            verified_bases[lbl] = str(r["accounting_regime"])

    distinct_ends = sorted(set(verified_ends.values()))
    fiscal_year_end_mismatch = len(distinct_ends) > 1
    distinct_bases = sorted(set(verified_bases.values()))
    basis_mismatch = len(distinct_bases) > 1

    comparability_warnings: list[str] = []
    if fiscal_year_end_mismatch:
        ends_str = ", ".join(f"{k}: {v}" for k, v in verified_ends.items())
        comparability_warnings.append(
            f"Ngày kết thúc kỳ tài chính khác nhau ({ends_str})."
            if lang == "vi"
            else f"Fiscal period-end dates differ ({ends_str})."
        )
    if basis_mismatch:
        bases_str = ", ".join(f"{k}: {v}" for k, v in verified_bases.items())
        comparability_warnings.append(
            f"Chuẩn mực / căn cứ chỉ tiêu khác nhau ({bases_str}) — xem kỹ căn cứ trước khi tính chênh lệch."
            if lang == "vi"
            else f"Reporting/definition bases differ ({bases_str}) — review bases before interpreting spreads."
        )

    ratio_spreads = _compute_ratio_spreads(rows, language=lang)

    # Build clean GitHub-flavored Markdown comparison table (including period-end, scope, unit, and basis)
    md_lines = [
        "| Mã | Thị trường | Căn cứ | Chỉ tiêu | Kỳ (Kết thúc) | Phạm vi | Giá trị | Loại / Đơn vị | Hồ sơ | Nguồn |"
        if lang == "vi"
        else "| Ticker | Market | Basis | Metric | Period (End) | Scope | Value | Kind / Unit | Filing | Sources |",
        "|---|---|---|---|---|---|---:|---|---|---|",
    ]
    for r in rows:
        cit_txt = ", ".join(f"[Source {i}]" for i in r["citations"]) if r["citations"] else r["status"]
        val_txt = r["display_value"] if r["display_value"] is not None else "—"
        per_txt = f"{r['fiscal_period']} ({r['fiscal_period_end']})" if r.get("fiscal_period_end") else str(r["fiscal_period"])
        unit_txt = f"{r['value_kind']} ({r['currency'] or r['unit']})"
        fil_txt = str(r.get("selected_filing_id") or "—")
        md_lines.append(
            f"| **{r['ticker']}** | {r['market']} | {r['accounting_regime']} | {r['metric_label']} | {per_txt} | {r['reporting_scope']} | {val_txt} | {unit_txt} | {fil_txt} | {cit_txt} |"
        )

    comparability_note = (
        "Lưu ý đối chiếu: Tỷ lệ phần trăm (%) so sánh trực tiếp được; số tuyệt đối giữ nguyên tiền tệ gốc (VND vs USD, chuẩn VAS vs US-GAAP) và không cộng/trừ lẫn tiền tệ."
        if lang == "vi"
        else "Comparability note: Percentage ratios (%) are directly comparable; absolute amounts remain in native reporting currency (VND vs USD, VAS vs US-GAAP) without unverified FX conversion."
    )
    answer_parts = ["\n".join(md_lines)]
    if comparability_warnings:
        answer_parts.append("\n".join(f"- {w}" for w in comparability_warnings))
    if ratio_spreads:
        sp_lines = []
        for sp in ratio_spreads:
            if lang == "vi":
                sp_lines.append(
                    f"- Chênh lệch `{sp['metric_id']}` ({sp['left_issuer']} [{sp['left_basis']}] − {sp['right_issuer']} [{sp['right_basis']}]): **{sp['display_value']}**"
                )
            else:
                sp_lines.append(
                    f"- Spread `{sp['metric_id']}` ({sp['left_issuer']} [{sp['left_basis']}] − {sp['right_issuer']} [{sp['right_basis']}]): **{sp['display_value']}**"
                )
        answer_parts.append("\n".join(sp_lines))
    answer_parts.append(comparability_note)

    chart_spec = _build_cross_market_chart_spec(rows, metrics=metrics, period=period, language=lang)

    return {
        "schema": "fisco-cross-market-comparison-v2",
        "status": overall_status,
        "period": period,
        "reporting_scope": norm_scope,
        "knowledge_as_of": cutoff,
        "markets": ["VN", "US_SEC"],
        "fiscal_year_end_mismatch": fiscal_year_end_mismatch,
        "fiscal_period_ends": verified_ends,
        "definition_basis_mismatch": basis_mismatch,
        "definition_bases": verified_bases,
        "comparability_warnings": comparability_warnings,
        "comparability_note": comparability_note,
        "ratio_spreads": ratio_spreads,
        "verified_cells": verified_count,
        "total_cells": len(rows),
        "comparison_table": {
            "rows": rows,
            "markdown": "\n".join(md_lines),
        },
        "chart_spec": chart_spec,
        "sources": sources,
        "answer": "\n\n".join(answer_parts),
        "elapsed_ms": int((time.perf_counter() - started) * 1000),
    }


def export_cross_market_xlsx(comparison: dict[str, Any]) -> bytes:
    """Export a cross-market comparison payload to `.xlsx` using the exact shared `TypedMetricValue` contract."""
    from openpyxl import Workbook

    wb = Workbook()
    ws = wb.active
    ws.title = "CrossMarket"

    ws.append([
        "Ticker",
        "Market",
        "Accounting Regime",
        "Definition Basis",
        "Metric",
        "Requested Period",
        "Actual Fiscal Period",
        "Fiscal Period End",
        "Reporting Scope",
        "Value Kind",
        "Unit",
        "Currency",
        "Scale Factor",
        "Value",
        "Display Value",
        "Selected Filing",
        "Status",
    ])

    for r in (comparison.get("comparison_table") or {}).get("rows") or []:
        typed = parse_typed_metric_value(
            r.get("raw_value", r.get("value")),
            value_kind=r.get("value_kind"),
            unit=r.get("unit"),
            currency=r.get("currency"),
            scale_factor=r.get("scale_factor") or "1",
            display_hint=r.get("display_value"),
            is_ratio_metric=r.get("metric_id") in RATIO_METRICS,
        )
        excel_num: float | None = None
        excel_fmt: str | None = None
        if typed is not None:
            excel_num, excel_fmt = typed.to_excel_cell()
        ws.append([
            r.get("ticker"),
            r.get("market"),
            r.get("accounting_regime"),
            r.get("definition_basis"),
            r.get("metric_id"),
            r.get("requested_period"),
            r.get("fiscal_period"),
            r.get("fiscal_period_end"),
            r.get("reporting_scope"),
            r.get("value_kind"),
            r.get("unit"),
            r.get("currency"),
            r.get("scale_factor"),
            excel_num,
            r.get("display_value"),
            r.get("selected_filing_id"),
            r.get("status"),
        ])
        if excel_fmt is not None:
            ws.cell(row=ws.max_row, column=14).number_format = excel_fmt

    spreads = comparison.get("ratio_spreads") or []
    if spreads:
        ws_sp = wb.create_sheet("RatioSpreads")
        ws_sp.append([
            "Metric",
            "Left Issuer",
            "Left Basis",
            "Left Period End",
            "Right Issuer",
            "Right Basis",
            "Right Period End",
            "Value Kind",
            "Spread (pp)",
            "Display",
        ])
        for sp in spreads:
            typed_sp = TypedMetricValue(
                raw_value=Decimal(str(sp["raw_value"])),
                value_kind="percentage_point",
                unit="pp",
            )
            num_sp, fmt_sp = typed_sp.to_excel_cell()
            ws_sp.append([
                sp.get("metric_id"),
                sp.get("left_issuer"),
                sp.get("left_basis"),
                sp.get("left_period_end"),
                sp.get("right_issuer"),
                sp.get("right_basis"),
                sp.get("right_period_end"),
                "percentage_point",
                num_sp,
                sp.get("display_value"),
            ])
            ws_sp.cell(row=ws_sp.max_row, column=9).number_format = fmt_sp

    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()
