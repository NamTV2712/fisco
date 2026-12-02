"""Cross-Market Vietnam (VAS / HOSE) <-> U.S. (US-GAAP / SEC EDGAR) Comparison Engine.

Compares verified financial metrics side-by-side across Vietnam and U.S. listed companies
while strictly preserving FiSco's core invariants:
1. Dimensionless ratios (`gross_margin`, `operating_margin`, `net_margin`) are directly
   compared on one unified table and declarative `chart_spec` (bar chart).
2. Absolute monetary metrics (`revenue`, `net_income`, `pretax_income`, `total_assets`)
   strictly preserve native currencies (`VND` vs `USD`) — NEVER silently mixing currencies
   without an explicitly verified FX rate.
3. Every released cell binds directly to its market's native verified source locator
   (HOSE/IR PDF page + bbox + crop URL vs SEC EDGAR HTML URL + section).
"""

from __future__ import annotations

import time
from decimal import Decimal, ROUND_HALF_UP
from typing import Any, Sequence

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
    "gross_margin": "Biên lợi nhuận gộp {period_vi} của {ticker} là bao nhiêu?",
    "operating_margin": "Biên lợi nhuận hoạt động {period_vi} của {ticker} là bao nhiêu?",
    "net_margin": "Biên lợi nhuận sau thuế {period_vi} của {ticker} là bao nhiêu?",
    "revenue": "Doanh thu thuần hợp nhất {period_vi} của {ticker} là bao nhiêu?",
    "net_income": "Lợi nhuận sau thuế {period_vi} của {ticker} là bao nhiêu?",
    "pretax_income": "Lợi nhuận trước thuế {period_vi} của {ticker} là bao nhiêu?",
    "total_assets": "Tổng tài sản {period_vi} của {ticker} là bao nhiêu?",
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


def _period_to_vi(period: str) -> str:
    p = (period or "FY2024").strip().upper()
    if p.startswith("FY") and len(p) == 6:
        return f"năm {p[2:]}"
    if p.startswith("Q") and "FY" in p:
        q = p[1]
        yr = p[-4:]
        return f"quý {q} năm {yr}"
    return p


def _normalize_ratio_pct(raw_value: Any) -> float | None:
    if raw_value is None:
        return None
    try:
        d = Decimal(str(raw_value))
        # Ratios stored as 0.3771 -> 37.71%; if already in percent (e.g. 37.71), keep as-is
        pct = d * Decimal("100") if abs(d) <= Decimal("2.0") else d
        return float(pct.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP))
    except Exception:
        return None


def _build_cross_market_chart_spec(
    rows: list[dict[str, Any]],
    *,
    metrics: Sequence[str],
    period: str,
    language: str,
) -> dict[str, Any] | None:
    """Build a declarative bar-chart spec for directly comparable dimensionless `%` ratios across VN & US."""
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
        pct = _normalize_ratio_pct(r.get("value"))
        if pct is not None:
            lookup[(label, r["metric_id"])] = pct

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
            series.append({"id": mid, "label": labels_map.get(mid, mid), "unit": "%", "points": pts})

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
        "unit": "%",
        "categories": issuers_order,
        "series": series,
    }


def compare_cross_market(
    *,
    vn_issuers: Sequence[str],
    us_issuers: Sequence[str],
    vn_provider: VietnamVasProvider,
    sec_service: Any | None = None,
    metrics: Sequence[str] = ("gross_margin", "revenue", "net_income"),
    period: str = "FY2024",
    knowledge_as_of: str | None = None,
    language: str = "vi",
) -> dict[str, Any]:
    """Compare verified financial metrics across Vietnam (HOSE/VAS) and U.S. (SEC/US-GAAP) issuers."""
    started = time.perf_counter()
    lang = "en" if language == "en" else "vi"
    period_vi = _period_to_vi(period)
    period_en = period.strip()
    cutoff = knowledge_as_of or "2026-12-31"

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
            q = tmpl.format(ticker=tk, period_vi=period_vi)
            res = vn_provider.answer_question(q, knowledge_as_of=cutoff, language=lang)
            status = str(res.get("status") or "ABSTAIN")
            cells = list(res.get("cells") or [])
            res_srcs = list(res.get("sources") or [])
            if status == "VERIFIED" and cells:
                c0 = cells[0]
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
                        "metric_id": mid,
                        "metric_label": (_METRIC_LABELS_VI if lang == "vi" else _METRIC_LABELS_EN).get(mid, mid),
                        "fiscal_period": c0.get("fiscal_period") or period,
                        "currency": "%" if mid in RATIO_METRICS else (c0.get("unit") or "VND"),
                        "comparable_directly": mid in RATIO_METRICS,
                        "value": c0.get("value"),
                        "display_value": c0.get("display_value"),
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
                        "metric_id": mid,
                        "metric_label": (_METRIC_LABELS_VI if lang == "vi" else _METRIC_LABELS_EN).get(mid, mid),
                        "fiscal_period": period,
                        "currency": "%" if mid in RATIO_METRICS else "VND",
                        "comparable_directly": mid in RATIO_METRICS,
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
                        "metric_id": mid,
                        "metric_label": (_METRIC_LABELS_VI if lang == "vi" else _METRIC_LABELS_EN).get(mid, mid),
                        "fiscal_period": period,
                        "currency": "%" if mid in RATIO_METRICS else "USD",
                        "comparable_directly": mid in RATIO_METRICS,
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
                src_ids = []
                for s in res_srcs:
                    cit_idx += 1
                    sources.append({**s, "citation": cit_idx, "market": "US_SEC"})
                    src_ids.append(cit_idx)
                disp = c0.get("display_value")
                if disp is None and c0.get("value") is not None:
                    if mid in RATIO_METRICS:
                        pct = _normalize_ratio_pct(c0.get("value"))
                        disp = f"{pct:.2f}%" if pct is not None else str(c0.get("value"))
                    else:
                        disp = f"{c0.get('value')} {c0.get('unit') or 'USD'}"
                rows.append(
                    {
                        "ticker": c0.get("ticker") or tk,
                        "company": c0.get("company") or tk,
                        "market": "US_SEC",
                        "accounting_regime": "US-GAAP",
                        "metric_id": mid,
                        "metric_label": (_METRIC_LABELS_VI if lang == "vi" else _METRIC_LABELS_EN).get(mid, mid),
                        "fiscal_period": c0.get("fiscal_period") or period,
                        "currency": "%" if mid in RATIO_METRICS else (c0.get("unit") or "USD"),
                        "comparable_directly": mid in RATIO_METRICS,
                        "value": str(c0.get("value")),
                        "display_value": disp,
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
                        "metric_id": mid,
                        "metric_label": (_METRIC_LABELS_VI if lang == "vi" else _METRIC_LABELS_EN).get(mid, mid),
                        "fiscal_period": period,
                        "currency": "%" if mid in RATIO_METRICS else "USD",
                        "comparable_directly": mid in RATIO_METRICS,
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

    # Build clean GitHub-flavored Markdown comparison table
    md_lines = [
        "| Mã | Thị trường | Chế độ | Chỉ tiêu | Kỳ | Giá trị | Tiền tệ | Nguồn |"
        if lang == "vi"
        else "| Ticker | Market | Regime | Metric | Period | Value | Currency | Sources |",
        "|---|---|---|---|---|---:|---|---|",
    ]
    for r in rows:
        cit_txt = ", ".join(f"[Source {i}]" for i in r["citations"]) if r["citations"] else r["status"]
        val_txt = r["display_value"] if r["display_value"] is not None else "—"
        md_lines.append(
            f"| **{r['ticker']}** | {r['market']} | {r['accounting_regime']} | {r['metric_label']} | {r['fiscal_period']} | {val_txt} | {r['currency']} | {cit_txt} |"
        )

    comparability_note = (
        "Lưu ý đối chiếu: Tỷ lệ phần trăm (%) so sánh trực tiếp được; số tuyệt đối giữ nguyên tiền tệ gốc (VND vs USD, chuẩn VAS vs US-GAAP) và không cộng/trừ lẫn tiền tệ."
        if lang == "vi"
        else "Comparability note: Percentage ratios (%) are directly comparable; absolute amounts remain in native reporting currency (VND vs USD, VAS vs US-GAAP) without unverified FX conversion."
    )
    chart_spec = _build_cross_market_chart_spec(rows, metrics=metrics, period=period, language=lang)

    return {
        "schema": "fisco-cross-market-comparison-v1",
        "status": overall_status,
        "period": period,
        "knowledge_as_of": cutoff,
        "markets": ["VN", "US_SEC"],
        "comparability_note": comparability_note,
        "verified_cells": verified_count,
        "total_cells": len(rows),
        "comparison_table": {
            "rows": rows,
            "markdown": "\n".join(md_lines),
        },
        "chart_spec": chart_spec,
        "sources": sources,
        "answer": "\n".join(md_lines) + "\n\n" + comparability_note,
        "elapsed_ms": int((time.perf_counter() - started) * 1000),
    }
