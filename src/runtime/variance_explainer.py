"""Cross-Market Metric Change & Verified Management Explanation Engine (VN VAS/HOSE + US SEC).

Answers: "How much did this metric change, and how did management explain it?"
("Chỉ tiêu này thay đổi bao nhiêu, và doanh nghiệp giải thích thế nào?")

Strict verification invariants:
1. Both `prior_period` and `current_period` figures must be independently `VERIFIED`
   using `TypedMetricValue` (no magnitude guessing; exact `Decimal` delta + `pp`/`bps`
   for ratios or absolute + `%` YoY growth for amounts).
2. Management explanation passages are marked `VERIFIED` ONLY when the cited verbatim
   disclosure matches ALL FOUR:
   - target metric topic,
   - actual direction of change (`increase` / `decrease` / `unchanged`),
   - target reporting period/year,
   - causal explanation / driver wording.
3. If both figures are verified but no passage satisfies all four checks, returns
   `status = "PARTIAL"` with both exact verified figures, exact change, and reopenable
   sources, while explicitly withholding the unverified explanation.
"""

from __future__ import annotations

import re
import time
from datetime import date, datetime, timezone
from decimal import Decimal, ROUND_HALF_UP
from typing import Any, Callable, Sequence

from src.ingestion.vn_narrative_index import search_and_verify_vn_narrative
from src.ingestion.vn_pdf_parser import normalize_ws, strip_vietnamese_diacritics
from src.runtime.value_contract import TypedMetricValue, parse_typed_metric_value

RATIO_METRICS: frozenset[str] = frozenset({"gross_margin", "operating_margin", "net_margin", "cir"})

_METRIC_LABELS: dict[str, tuple[str, str]] = {
    "revenue": ("Doanh thu thuần", "Revenue"),
    "gross_margin": ("Biên lợi nhuận gộp", "Gross Margin"),
    "operating_margin": ("Biên lợi nhuận hoạt động", "Operating Margin"),
    "net_margin": ("Biên lợi nhuận ròng", "Net Margin"),
    "net_income": ("Lợi nhuận sau thuế", "Net Income"),
    "pretax_income": ("Lợi nhuận trước thuế", "Profit Before Tax"),
    "nii": ("Thu nhập lãi thuần", "Net Interest Income"),
    "toi": ("Tổng thu nhập hoạt động", "Total Operating Income"),
    "cir": ("Tỷ lệ chi phí/thu nhập (CIR)", "Cost-to-Income Ratio (CIR)"),
}

_VN_Q_TEMPLATES: dict[str, str] = {
    "revenue": "Doanh thu thuần hợp nhất {period_vi} của {ticker} là bao nhiêu?",
    "gross_margin": "Biên lợi nhuận gộp {period_vi} của {ticker} là bao nhiêu?",
    "operating_margin": "Biên lợi nhuận hoạt động {period_vi} của {ticker} là bao nhiêu?",
    "net_margin": "Biên lợi nhuận sau thuế {period_vi} của {ticker} là bao nhiêu?",
    "net_income": "Lợi nhuận sau thuế {period_vi} của {ticker} là bao nhiêu?",
    "pretax_income": "Lợi nhuận trước thuế {period_vi} của {ticker} là bao nhiêu?",
    "nii": "Thu nhập lãi thuần {period_vi} của {ticker} là bao nhiêu?",
    "toi": "Tổng thu nhập hoạt động {period_vi} của {ticker} là bao nhiêu?",
    "cir": "Tỷ lệ CIR {period_vi} của {ticker} là bao nhiêu?",
}

_US_Q_TEMPLATES: dict[str, str] = {
    "revenue": "What was {ticker}'s {period_en} revenue?",
    "gross_margin": "What was {ticker}'s {period_en} gross margin?",
    "operating_margin": "What was {ticker}'s {period_en} operating margin?",
    "net_margin": "What was {ticker}'s {period_en} net profit margin?",
    "net_income": "What was {ticker}'s {period_en} net income?",
    "pretax_income": "What was {ticker}'s {period_en} income before taxes?",
}

_METRIC_TOPIC_CUES: dict[str, tuple[str, ...]] = {
    "revenue": ("doanh thu", "revenue", "sales", "net sales"),
    "gross_margin": ("bien loi nhuan gop", "loi nhuan gop", "gia von", "gross margin", "gross profit"),
    "operating_margin": ("bien loi nhuan hoat dong", "loi nhuan hoat dong", "operating margin", "operating income"),
    "net_margin": ("bien loi nhuan", "loi nhuan sau thue", "net margin", "net income"),
    "net_income": ("loi nhuan sau thue", "loi nhuan rong", "net income", "net profit"),
    "pretax_income": ("loi nhuan truoc thue", "lntt", "pre-tax", "before tax", "before income taxes"),
    "nii": ("thu nhap lai thuan", "lai thuan", "net interest income"),
    "toi": ("tong thu nhap hoat dong", "thu nhap hoat dong", "operating income"),
    "cir": ("cir", "chi phi hoat dong", "chi phi tren thu nhap", "cost-to-income"),
}

_INCREASE_CUES: tuple[str, ...] = (
    "tang", "tang truong", "cai thien", "mo rong", "vuot", "cao hon", "khoi sac",
    "increase", "increased", "grew", "growth", "improved", "higher", "expanded", "up ",
)
_DECREASE_CUES: tuple[str, ...] = (
    "giam", "suy giam", "thu hep", "thap hon", "sut giam",
    "decrease", "decreased", "declined", "lower", "compressed", "down ", "fell",
)
_CAUSAL_CUES: tuple[str, ...] = (
    "do ", "nho ", "chu yeu", "dong gop", "tu mang", "den tu", "nguyen nhan", "thuc day", "bien dong",
    "due to", "driven by", "primarily", "because", "offset by", "reflecting", "attributed to", "resulted from",
)


def _fold(text: str) -> str:
    return strip_vietnamese_diacritics(normalize_ws(text)).casefold()


def _period_to_vi(period: str) -> str:
    p = (period or "FY2024").strip().upper()
    if p.startswith("FY") and len(p) == 6:
        return f"năm {p[2:]}"
    if p.startswith("Q") and "FY" in p:
        return f"quý {p[1]} năm {p[-4:]}"
    if p.startswith("9M") and "FY" in p:
        return f"9 tháng năm {p[-4:]}"
    return p


def _extract_year_token(period: str) -> str | None:
    m = re.search(r"(20\d{2})", str(period or ""))
    return m.group(1) if m else None


def verify_management_explanation_passage(
    passage_text: str,
    *,
    metric_id: str,
    direction: str,  # "increase" | "decrease" | "unchanged"
    current_period: str,
) -> tuple[bool, dict[str, bool], str]:
    """Verify whether a verbatim disclosure passage supports metric + direction + period + causal driver."""
    folded = _fold(passage_text)
    if len(folded) < 20:
        return False, {"metric": False, "direction": False, "period": False, "causal": False}, "passage_too_short"

    topic_cues = _METRIC_TOPIC_CUES.get(metric_id, (metric_id,))
    metric_ok = any(c in folded for c in topic_cues)

    has_inc = any(c in folded for c in _INCREASE_CUES)
    has_dec = any(c in folded for c in _DECREASE_CUES)
    if direction == "increase":
        direction_ok = has_inc
    elif direction == "decrease":
        direction_ok = has_dec
    else:
        direction_ok = ("khong doi" in folded) or ("on dinh" in folded) or ("unchanged" in folded) or ("flat" in folded)

    yr = _extract_year_token(current_period)
    period_ok = (yr in folded) if yr else True
    causal_ok = any(c in folded for c in _CAUSAL_CUES)

    checks = {
        "metric": metric_ok,
        "direction": direction_ok,
        "period": period_ok,
        "causal": causal_ok,
    }
    if all(checks.values()):
        return True, checks, "verified"
    failed = [k for k, v in checks.items() if not v]
    return False, checks, "unmatched:" + ",".join(failed)


def _compute_change(
    prior_val: TypedMetricValue,
    current_val: TypedMetricValue,
    *,
    language: str,
) -> dict[str, Any]:
    if prior_val.value_kind in {"ratio", "percent"} and current_val.value_kind in {"ratio", "percent"}:
        delta_pp = current_val.to_percent_points() - prior_val.to_percent_points()
        bps = int((delta_pp * Decimal("100")).quantize(Decimal("1"), rounding=ROUND_HALF_UP))
        direction = "increase" if delta_pp > 0 else ("decrease" if delta_pp < 0 else "unchanged")
        pp_typed = TypedMetricValue(raw_value=delta_pp, value_kind="percentage_point", unit="pp")
        return {
            "direction": direction,
            "value_kind": "percentage_point",
            "unit": "pp",
            "delta_raw": str(delta_pp),
            "delta_display": pp_typed.format_display(language=language, signed=True),
            "delta_bps": bps,
            "pct_change_raw": None,
            "pct_change_display": None,
        }

    p_amt = prior_val.raw_value * prior_val.scale_factor
    c_amt = current_val.raw_value * current_val.scale_factor
    delta_amt = c_amt - p_amt
    direction = "increase" if delta_amt > 0 else ("decrease" if delta_amt < 0 else "unchanged")
    delta_typed = TypedMetricValue(
        raw_value=delta_amt,
        value_kind="amount",
        unit=current_val.unit,
        currency=current_val.currency,
        scale_factor=Decimal("1"),
    )
    pct_raw: str | None = None
    pct_disp: str | None = None
    if p_amt != 0:
        pct = ((delta_amt / abs(p_amt)) * Decimal("100")).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
        pct_raw = str(pct)
        pct_typed = TypedMetricValue(raw_value=pct, value_kind="percent", unit="%")
        pct_disp = pct_typed.format_display(language=language, signed=True)
    return {
        "direction": direction,
        "value_kind": "amount",
        "unit": current_val.unit,
        "currency": current_val.currency,
        "delta_raw": str(delta_amt),
        "delta_display": ("+" if delta_amt > 0 else "") + delta_typed.format_display(language=language),
        "delta_bps": None,
        "pct_change_raw": pct_raw,
        "pct_change_display": pct_disp,
    }


def explain_metric_change(
    *,
    ticker: str,
    metric_id: str,
    prior_period: str = "FY2023",
    current_period: str = "FY2024",
    market: str = "VN_HOSE",
    vn_provider: Any | None = None,
    sec_service: Any | None = None,
    knowledge_as_of: str | None = None,
    language: str = "vi",
    use_reranker: bool = False,
    clock: Callable[[], date] | None = None,
) -> dict[str, Any]:
    """Compute exact verified change between two periods and attach ONLY direction/metric/period-verified management explanations."""
    started = time.perf_counter()
    lang = "en" if language == "en" else "vi"
    tk = str(ticker).strip().upper()
    mid = str(metric_id).strip().lower()
    mkt_norm = "VN_HOSE" if str(market or "").strip().upper() in {"VN", "VN_HOSE", "HOSE"} else "US_SEC"
    today_fn = clock if clock is not None else (lambda: datetime.now(timezone.utc).date())
    cutoff = str(knowledge_as_of).strip() if knowledge_as_of else today_fn().isoformat()

    metric_label = _METRIC_LABELS.get(mid, (mid, mid))[0 if lang == "vi" else 1]

    # 1. Fetch verified prior & current figures
    prior_res: dict[str, Any]
    current_res: dict[str, Any]
    default_currency = "VND" if mkt_norm == "VN_HOSE" else "USD"

    if mkt_norm == "VN_HOSE":
        if vn_provider is None:
            return {"schema": "fisco-variance-explanation-v1", "status": "UNAVAILABLE", "error": "vn_provider_unavailable"}
        tmpl = _VN_Q_TEMPLATES.get(mid)
        if tmpl is None:
            return {"schema": "fisco-variance-explanation-v1", "status": "UNSUPPORTED", "error": f"unsupported_metric:{mid}"}
        prior_res = vn_provider.answer_question(tmpl.format(ticker=tk, period_vi=_period_to_vi(prior_period)), knowledge_as_of=cutoff, language=lang)
        current_res = vn_provider.answer_question(tmpl.format(ticker=tk, period_vi=_period_to_vi(current_period)), knowledge_as_of=cutoff, language=lang)
    else:
        if sec_service is None:
            return {"schema": "fisco-variance-explanation-v1", "status": "UNAVAILABLE", "error": "sec_service_unavailable"}
        tmpl = _US_Q_TEMPLATES.get(mid)
        if tmpl is None:
            return {"schema": "fisco-variance-explanation-v1", "status": "UNSUPPORTED", "error": f"unsupported_metric:{mid}"}
        prior_res = sec_service.answer_live_question(tmpl.format(ticker=tk, period_en=prior_period), knowledge_as_of=cutoff, language="en")
        current_res = sec_service.answer_live_question(tmpl.format(ticker=tk, period_en=current_period), knowledge_as_of=cutoff, language="en")

    p_cells = list(prior_res.get("cells") or [])
    c_cells = list(current_res.get("cells") or [])
    if prior_res.get("status") != "VERIFIED" or current_res.get("status") != "VERIFIED" or not p_cells or not c_cells:
        return {
            "schema": "fisco-variance-explanation-v1",
            "status": "ABSTAIN",
            "market": mkt_norm,
            "ticker": tk,
            "metric_id": mid,
            "prior_period": prior_period,
            "current_period": current_period,
            "knowledge_as_of": cutoff,
            "reason": "missing_verified_endpoint_values",
            "prior_status": prior_res.get("status"),
            "current_status": current_res.get("status"),
            "elapsed_ms": int((time.perf_counter() - started) * 1000),
        }

    p0, c0 = p_cells[0], c_cells[0]
    p_typed = parse_typed_metric_value(
        p0.get("value"),
        value_kind=p0.get("value_kind"),
        unit=p0.get("unit") or ("%" if mid in RATIO_METRICS else default_currency),
        currency=None if mid in RATIO_METRICS else (p0.get("currency") or default_currency),
        display_hint=p0.get("display_value"),
        is_ratio_metric=mid in RATIO_METRICS,
    )
    c_typed = parse_typed_metric_value(
        c0.get("value"),
        value_kind=c0.get("value_kind"),
        unit=c0.get("unit") or ("%" if mid in RATIO_METRICS else default_currency),
        currency=None if mid in RATIO_METRICS else (c0.get("currency") or default_currency),
        display_hint=c0.get("display_value"),
        is_ratio_metric=mid in RATIO_METRICS,
    )
    if p_typed is None or c_typed is None:
        return {
            "schema": "fisco-variance-explanation-v1",
            "status": "ABSTAIN",
            "market": mkt_norm,
            "ticker": tk,
            "metric_id": mid,
            "reason": "unparseable_endpoint_values",
            "elapsed_ms": int((time.perf_counter() - started) * 1000),
        }

    change = _compute_change(p_typed, c_typed, language=lang)
    sources: list[dict[str, Any]] = []
    prior_src_ids: list[int] = []
    current_src_ids: list[int] = []
    for s in prior_res.get("sources") or []:
        sources.append({**s, "citation": len(sources) + 1, "role": "prior_value", "market": mkt_norm})
        prior_src_ids.append(len(sources))
    for s in current_res.get("sources") or []:
        sources.append({**s, "citation": len(sources) + 1, "role": "current_value", "market": mkt_norm})
        current_src_ids.append(len(sources))

    # 2. Search & strictly verify management explanation passages
    verified_explanations: list[dict[str, Any]] = []
    rejected_candidates: list[dict[str, Any]] = []

    if mkt_norm == "VN_HOSE" and vn_provider is not None and hasattr(vn_provider, "cache"):
        # Inspect the current period's official cached PDF for verbatim management discussion
        cur_srcs = list(current_res.get("sources") or [])
        sid = str(cur_srcs[0].get("source_id") or "").strip() if cur_srcs else ""
        ver = vn_provider.cache.get_version_by_source_id(sid) if sid else None
        pdf_path = vn_provider.cache.cached_pdf_path(ver) if ver is not None else None
        if ver is not None and pdf_path is not None and pdf_path.is_file():
            dir_word = "tăng trưởng nguyên nhân đóng góp" if change["direction"] == "increase" else "giảm nguyên nhân biến động"
            expl_query = f"{metric_label} {current_period} {dir_word} {tk}"
            hits = search_and_verify_vn_narrative(
                pdf_path,
                cache=vn_provider.cache,
                content_sha256=ver.content_sha256,
                question=expl_query,
                top_k=4,
                mode="hybrid",
                use_reranker=use_reranker,
            )
            for h in hits:
                ok_exp, checks, reason = verify_management_explanation_passage(
                    h.quoted_span,
                    metric_id=mid,
                    direction=change["direction"],
                    current_period=current_period,
                )
                if ok_exp:
                    cit_num = len(sources) + 1
                    sources.append(
                        {
                            "citation": cit_num,
                            "role": "management_explanation",
                            "market": "VN_HOSE",
                            "source_id": ver.source_id,
                            "content_sha256": f"sha256:{ver.content_sha256}",
                            "page": h.page_1based,
                            "quoted_span": h.quoted_span,
                            "retrieval_mode": h.retrieval_mode,
                        }
                    )
                    verified_explanations.append(
                        {
                            "citation": cit_num,
                            "page": h.page_1based,
                            "quoted_span": h.quoted_span,
                            "checks": checks,
                        }
                    )
                else:
                    rejected_candidates.append(
                        {"page": h.page_1based, "reason": reason, "checks": checks, "preview": h.quoted_span[:120]}
                    )
    elif mkt_norm == "US_SEC" and sec_service is not None:
        # Try SEC's built-in margin bridge for margin metrics, then verify each driver passage
        candidate_passages: list[tuple[str, dict[str, Any]]] = []
        if mid in {"gross_margin", "operating_margin"} and hasattr(sec_service, "explain_margin_change"):
            try:
                mb = sec_service.explain_margin_change(
                    issuer=tk,
                    metric_id=mid,
                    period_label=current_period,
                    knowledge_as_of=cutoff,
                    language=lang,
                )
                for drv in mb.get("drivers") or []:
                    span = str(drv.get("quoted_span") or drv.get("quote") or drv.get("text") or "").strip()
                    if span:
                        candidate_passages.append((span, drv))
                prim = mb.get("primary_evidence") or {}
                if prim.get("quoted_span"):
                    candidate_passages.append((str(prim["quoted_span"]), prim))
            except Exception:
                pass
        for span, src_meta in candidate_passages:
            ok_exp, checks, reason = verify_management_explanation_passage(
                span,
                metric_id=mid,
                direction=change["direction"],
                current_period=current_period,
            )
            if ok_exp:
                cit_num = len(sources) + 1
                sources.append({**src_meta, "citation": cit_num, "role": "management_explanation", "market": "US_SEC", "quoted_span": span})
                verified_explanations.append({"citation": cit_num, "quoted_span": span, "checks": checks})
            else:
                rejected_candidates.append({"reason": reason, "checks": checks, "preview": span[:120]})

    # 3. Strict PARTIAL vs VERIFIED gating
    if verified_explanations:
        overall_status = "VERIFIED"
        explanation_status = "verified"
    else:
        overall_status = "PARTIAL"
        explanation_status = "withheld_unmatched"

    # Build clean side-by-side comparison markdown
    chg_txt = change["delta_display"]
    if change.get("pct_change_display"):
        chg_txt = f"{chg_txt} ({change['pct_change_display']})"
    elif change.get("delta_bps") is not None:
        sign_bps = "+" if change["delta_bps"] > 0 else ""
        chg_txt = f"{chg_txt} ({sign_bps}{change['delta_bps']} bps)"

    md_lines = [
        f"| Doanh nghiệp | Chỉ tiêu | {prior_period} | {current_period} | Biến động | Giải thích |"
        if lang == "vi"
        else f"| Issuer | Metric | {prior_period} | {current_period} | Change | Explanation |",
        "|---|---|---:|---:|---|---|",
        (
            f"| **{tk}** ({mkt_norm}) | {metric_label} | {p_typed.format_display(language=lang)} | "
            f"{c_typed.format_display(language=lang)} | **{chg_txt}** | "
            f"{'Đã xác minh' if verified_explanations else 'Chưa xác minh được đoạn giải thích khớp kỳ & chiều biến động (PARTIAL)'} |"
            if lang == "vi"
            else f"| **{tk}** ({mkt_norm}) | {metric_label} | {p_typed.format_display(language=lang)} | "
            f"{c_typed.format_display(language=lang)} | **{chg_txt}** | "
            f"{'Verified' if verified_explanations else 'No period+direction-matched disclosure verified (PARTIAL)'} |"
        ),
    ]
    if verified_explanations:
        md_lines.append("")
        for ve in verified_explanations[:2]:
            pg_str = f" (trang {ve['page']})" if ve.get("page") else ""
            md_lines.append(f"- [Source {ve['citation']}]{pg_str}: “{ve['quoted_span']}”")

    return {
        "schema": "fisco-variance-explanation-v1",
        "status": overall_status,
        "explanation_status": explanation_status,
        "market": mkt_norm,
        "ticker": tk,
        "metric_id": mid,
        "metric_label": metric_label,
        "prior_period": prior_period,
        "current_period": current_period,
        "knowledge_as_of": cutoff,
        "prior_value": {**p_typed.to_dict(language=lang), "citations": prior_src_ids},
        "current_value": {**c_typed.to_dict(language=lang), "citations": current_src_ids},
        "change": change,
        "management_explanations": verified_explanations,
        "rejected_explanation_candidates": rejected_candidates[:5],
        "sources": sources,
        "answer": "\n".join(md_lines),
        "elapsed_ms": int((time.perf_counter() - started) * 1000),
    }
