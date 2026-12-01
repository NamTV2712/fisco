"""Verified SEC Decision-Support Brief for Advisory & Open-Ended Unsupported Questions.

Design invariant:
- Never provides buy/sell/hold investment advice or price targets.
- Never upgrades an `UNSUPPORTED` advisory question to `VERIFIED` (preserves 0 false VERIFIED).
- Strictly excludes reserved acceptance issuers (PFGC) and strictly honors `knowledge_as_of`.
- Every number in the historical fundamentals table and chart is bound directly to official SEC
  Company Facts (`10-K` annual filings on or before `knowledge_as_of`) with exact `Decimal` math
  and clickable SEC filing provenance.
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from typing import Any

from src.ingestion.company_facts import (
    CompanyFactsResolver,
    METRIC_CONCEPTS,
    normalize_cik,
)
from src.ingestion.sec_client import (
    IssuerMatch,
    RESERVED_ACCEPTANCE_CIKS,
    RESERVED_ACCEPTANCE_TICKERS,
)
from src.ingestion.sec_corpus import discover_filings
from src.runtime.chart_spec import build_declarative_chart_spec
from src.runtime.sec_fact_engine import compute_duration_days, format_kpi_value

DECISION_SUPPORT_SCHEMA = "filingscope-decision-support-v1"
_MAX_ISSUERS = 3
_MAX_YEARS = 4

_ANNUAL_METRIC_ORDER: tuple[str, ...] = (
    "revenue",
    "operating_income",
    "net_income",
    "operating_cash_flow",
    "capital_expenditures",
)


def _resolve_fiscal_year_for_filing(
    facts_payload: dict[str, Any],
    *,
    accession: str,
    target_end: str,
) -> int:
    """Resolve the true fiscal year of `target_end` from its own 10-K accession (never a later comparative filing)."""
    facts_root = facts_payload.get("facts") or {}
    for mid in ("revenue", "net_income", "operating_income"):
        for concept in METRIC_CONCEPTS.get(mid, ()):
            if ":" not in concept:
                continue
            tax, tag = concept.split(":", 1)
            obs_list = (((facts_root.get(tax) or {}).get(tag) or {}).get("units") or {}).get("USD") or []
            for obs in obs_list:
                if (
                    isinstance(obs, dict)
                    and str(obs.get("accn") or "") == accession
                    and str(obs.get("end") or "") == target_end
                    and obs.get("fy")
                ):
                    try:
                        return int(obs["fy"])
                    except (TypeError, ValueError):
                        pass
    return int(target_end[:4])


def _is_reserved_issuer(issuer: IssuerMatch) -> bool:
    if issuer.ticker.upper() in RESERVED_ACCEPTANCE_TICKERS:
        return True
    try:
        if int(issuer.cik) in RESERVED_ACCEPTANCE_CIKS:
            return True
    except (TypeError, ValueError):
        pass
    return False


def _pick_annual_usd_fact(
    facts_payload: dict[str, Any],
    *,
    metric_id: str,
    target_end: str,
    allowed_accessions: set[str],
    cutoff_iso: str,
) -> dict[str, Any] | None:
    """Pick a clean annual (330–400 day) USD fact for `metric_id` ending on `target_end`."""
    facts_root = facts_payload.get("facts") or {}
    concepts = METRIC_CONCEPTS.get(metric_id, ())
    for concept in concepts:
        if ":" not in concept:
            continue
        tax, tag = concept.split(":", 1)
        body = (facts_root.get(tax) or {}).get(tag)
        if not isinstance(body, dict):
            continue
        obs_list = (body.get("units") or {}).get("USD")
        if not isinstance(obs_list, list):
            continue
        matches: list[dict[str, Any]] = []
        for obs in obs_list:
            if not isinstance(obs, dict):
                continue
            acc = str(obs.get("accn") or "")
            filed = str(obs.get("filed") or "")
            end = str(obs.get("end") or "")
            start = str(obs.get("start") or "")
            if not acc or acc not in allowed_accessions:
                continue
            if not filed or filed > cutoff_iso:
                continue
            if end != target_end:
                continue
            dur = compute_duration_days(start, end) if start else None
            if dur is None or not (330 <= dur <= 400):
                continue
            val = obs.get("val")
            if val is None:
                continue
            try:
                dec = Decimal(str(val))
            except Exception:
                continue
            if not dec.is_finite():
                continue
            matches.append(
                {
                    "concept": concept,
                    "value": dec,
                    "start": start,
                    "end": end,
                    "accn": acc,
                    "filed": filed,
                    "form": str(obs.get("form") or "10-K"),
                    "fy": obs.get("fy"),
                }
            )
        if matches:
            # Prefer latest filed observation on or before cutoff (deterministic tie-break by accn)
            matches.sort(key=lambda item: (item["filed"], item["accn"]), reverse=True)
            return matches[0]
    return None


def _build_suggested_questions(issuers: list[IssuerMatch], *, out_lang: str) -> list[dict[str, str]]:
    if not issuers:
        return []
    first = issuers[0]
    if len(issuers) >= 2:
        second = issuers[1]
        if out_lang == "vi":
            return [
                {
                    "label": f"So sánh biên LN hoạt động {first.ticker} vs {second.ticker}",
                    "question": f"So sánh biên lợi nhuận hoạt động của {first.ticker} và {second.ticker} trong quý gần nhất?",
                },
                {
                    "label": f"So sánh doanh thu {first.ticker} vs {second.ticker}",
                    "question": f"So sánh doanh thu của {first.ticker} và {second.ticker} trong quý gần nhất?",
                },
                {
                    "label": f"Dòng tiền tự do TTM của {first.ticker}",
                    "question": f"Tổng dòng tiền tự do 4 quý gần nhất của {first.ticker} là bao nhiêu?",
                },
                {
                    "label": f"Rủi ro & triển vọng của {first.ticker}",
                    "question": f"{first.ticker} nói gì về yếu tố rủi ro trong hồ sơ gần nhất?",
                },
            ]
        return [
            {
                "label": f"Compare {first.ticker} vs {second.ticker} operating margin",
                "question": f"Compare operating margin of {first.ticker} and {second.ticker} in the latest quarter?",
            },
            {
                "label": f"Compare {first.ticker} vs {second.ticker} revenue",
                "question": f"Compare revenue of {first.ticker} and {second.ticker} in the latest quarter?",
            },
            {
                "label": f"{first.ticker} TTM free cash flow",
                "question": f"What was {first.ticker}'s trailing four-quarter free cash flow?",
            },
            {
                "label": f"{first.ticker} risk disclosures",
                "question": f"What did {first.ticker} say about risk factors in its latest filing?",
            },
        ]

    t = first.ticker
    if out_lang == "vi":
        return [
            {
                "label": f"Doanh thu quý gần nhất ({t})",
                "question": f"Doanh thu của {t} trong quý gần nhất là bao nhiêu?",
            },
            {
                "label": f"Biên lợi nhuận hoạt động ({t})",
                "question": f"Biên lợi nhuận hoạt động của {t} trong quý gần nhất là bao nhiêu?",
            },
            {
                "label": f"Dòng tiền tự do 4 quý gần nhất ({t})",
                "question": f"Tổng dòng tiền tự do 4 quý gần nhất của {t} là bao nhiêu?",
            },
            {
                "label": f"Rủi ro & triển vọng trong hồ sơ ({t})",
                "question": f"{t} nói gì về yếu tố rủi ro và triển vọng trong hồ sơ gần nhất?",
            },
        ]
    return [
        {
            "label": f"{t} latest quarterly revenue",
            "question": f"What was {t}'s revenue in the latest quarter?",
        },
        {
            "label": f"{t} operating margin",
            "question": f"What was {t}'s operating margin in the latest quarter?",
        },
        {
            "label": f"{t} trailing 4-quarter FCF",
            "question": f"What was {t}'s trailing four-quarter free cash flow?",
        },
        {
            "label": f"{t} risk factors & outlook",
            "question": f"What did {t} say about risk factors and outlook in its latest filing?",
        },
    ]


def build_decision_support_brief(
    service: Any,
    *,
    issuers: list[IssuerMatch],
    cutoff: date,
    out_lang: str,
    is_advisory: bool = True,
) -> dict[str, Any] | None:
    """Build a verified multi-year SEC fundamentals table, chart spec, sources, and follow-up prompts.

    Returns None if no eligible non-reserved issuer has cached/accessible annual SEC facts on or before `cutoff`.
    Never raises out to callers so a missing cache can never break a clean UNSUPPORTED response.
    """
    eligible = [m for m in issuers if not _is_reserved_issuer(m)][:_MAX_ISSUERS]
    if not eligible:
        return None

    cutoff_iso = cutoff.isoformat()
    rows: list[dict[str, Any]] = []
    chart_cells: list[dict[str, Any]] = []
    sources: list[dict[str, Any]] = []
    source_index_by_acc: dict[str, int] = {}
    covered_issuers: list[dict[str, Any]] = []

    for issuer in eligible:
        try:
            sub_payload, _, hist_tables, _ = service._load_submissions(
                issuer.cik, force_revalidate=False, knowledge_as_of=cutoff,
            )
            facts_payload, _ = service._load_company_facts(issuer.cik, force_revalidate=False)
        except Exception:
            continue

        norm_cik = normalize_cik(issuer.cik)
        annual_filings = discover_filings(
            sub_payload,
            cik=issuer.cik,
            ticker=issuer.ticker,
            cutoff=cutoff,
            forms={"10-K", "10-K/A"},
            historical_tables=hist_tables,
        )
        if not annual_filings:
            continue

        # Deduplicate by report_date keeping latest filing <= cutoff
        by_end: dict[str, Any] = {}
        for fmeta in annual_filings:
            if not fmeta.report_date:
                continue
            prev = by_end.get(fmeta.report_date)
            if prev is None or (fmeta.filing_date, fmeta.accession_number) > (prev.filing_date, prev.accession_number):
                by_end[fmeta.report_date] = fmeta

        recent_ends = sorted(by_end.keys(), reverse=True)[:_MAX_YEARS]
        recent_ends.reverse()  # Chronological order for tables & trend charts
        allowed_accs = {f.accession_number for f in annual_filings}

        issuer_rows_added = 0
        for end_iso in recent_ends:
            fmeta = by_end[end_iso]
            picked: dict[str, dict[str, Any]] = {}
            for mid in _ANNUAL_METRIC_ORDER:
                fact = _pick_annual_usd_fact(
                    facts_payload,
                    metric_id=mid,
                    target_end=end_iso,
                    allowed_accessions=allowed_accs,
                    cutoff_iso=cutoff_iso,
                )
                if fact is not None:
                    picked[mid] = fact

            if "revenue" not in picked and "net_income" not in picked:
                continue

            # Determine true fiscal year label from the 10-K filed for `end_iso` (not a later comparative filing)
            fy_val = _resolve_fiscal_year_for_filing(
                facts_payload,
                accession=fmeta.accession_number,
                target_end=end_iso,
            )
            fp_label = f"FY{fy_val}"

            acc = fmeta.accession_number
            if acc not in source_index_by_acc:
                cit = len(sources) + 1
                source_index_by_acc[acc] = cit
                acc_nodash = acc.replace("-", "")
                doc_name = fmeta.primary_document or ""
                official_url = (
                    f"https://www.sec.gov/Archives/edgar/data/{int(issuer.cik)}/{acc_nodash}/{doc_name}"
                    if doc_name
                    else f"https://www.sec.gov/Archives/edgar/data/{int(issuer.cik)}/{acc_nodash}/"
                )
                sources.append(
                    {
                        "id": f"ds_src_{cit}",
                        "citation": cit,
                        "company": issuer.title,
                        "ticker": issuer.ticker,
                        "cik": norm_cik,
                        "accession": acc,
                        "form": fmeta.form_type,
                        "filed": fmeta.filing_date,
                        "period": fp_label,
                        "end": end_iso,
                        "url": official_url,
                        "locator_type": "companyfacts_annual_summary",
                    }
                )
            cit_num = source_index_by_acc[acc]

            rev = picked["revenue"]["value"] if "revenue" in picked else None
            opinc = picked["operating_income"]["value"] if "operating_income" in picked else None
            netinc = picked["net_income"]["value"] if "net_income" in picked else None
            ocf = picked["operating_cash_flow"]["value"] if "operating_cash_flow" in picked else None
            capex = picked["capital_expenditures"]["value"] if "capital_expenditures" in picked else None

            op_margin = (opinc / rev) if (opinc is not None and rev is not None and rev != 0) else None
            fcf = (ocf - abs(capex)) if (ocf is not None and capex is not None) else None

            def _fmt_usd(val: Decimal | None) -> str:
                return format_kpi_value("revenue", val, "USD") if val is not None else "—"

            def _fmt_pct(val: Decimal | None) -> str:
                return f"{(val * Decimal(100)).quantize(Decimal('0.01'))}%" if val is not None else "—"

            rows.append(
                {
                    "ticker": issuer.ticker,
                    "company": issuer.title,
                    "cik": norm_cik,
                    "fiscal_period": fp_label,
                    "period_end": end_iso,
                    "revenue": str(rev) if rev is not None else None,
                    "revenue_display": _fmt_usd(rev),
                    "operating_income": str(opinc) if opinc is not None else None,
                    "operating_income_display": _fmt_usd(opinc),
                    "operating_margin": str(op_margin) if op_margin is not None else None,
                    "operating_margin_display": _fmt_pct(op_margin),
                    "net_income": str(netinc) if netinc is not None else None,
                    "net_income_display": _fmt_usd(netinc),
                    "free_cash_flow": str(fcf) if fcf is not None else None,
                    "free_cash_flow_display": _fmt_usd(fcf),
                    "form": fmeta.form_type,
                    "filing_date": fmeta.filing_date,
                    "accession": acc,
                    "citation": cit_num,
                    "url": sources[cit_num - 1]["url"],
                }
            )
            issuer_rows_added += 1

            # Populate chart cells (Revenue + Operating Margin + Free Cash Flow)
            def _push_cell(mid: str, val: Decimal | None, unit: str, disp: str) -> None:
                if val is None:
                    return
                chart_cells.append(
                    {
                        "cell_id": f"ds_{issuer.ticker}_{fp_label}_{mid}",
                        "ticker": issuer.ticker,
                        "company": issuer.title,
                        "cik": norm_cik,
                        "metric_id": mid,
                        "fiscal_period": fp_label,
                        "period_end": end_iso,
                        "value": str(val),
                        "display_value": disp,
                        "unit": unit,
                        "status": "verified",
                        "form": fmeta.form_type,
                        "filing_date": fmeta.filing_date,
                        "accession": acc,
                    }
                )

            _push_cell("revenue", rev, "USD", _fmt_usd(rev))
            _push_cell("operating_margin", op_margin, "ratio", _fmt_pct(op_margin))
            _push_cell("free_cash_flow", fcf, "USD", _fmt_usd(fcf))

        if issuer_rows_added > 0:
            covered_issuers.append(
                {
                    "ticker": issuer.ticker,
                    "company": issuer.title,
                    "cik": norm_cik,
                    "years_covered": issuer_rows_added,
                }
            )

    if not rows:
        return None

    # Build Markdown table for Chat / CLI / MCP / Copy Markdown
    if out_lang == "vi":
        boundary = (
            "FiSco không đưa ra khuyến nghị mua/bán hay dự báo giá cổ phiếu — quyết định đầu tư hoàn toàn thuộc về bạn. "
            "Tuy nhiên, để giúp bạn tự đánh giá nền tảng tài chính, dưới đây là dữ liệu lịch sử đã xác minh từ hồ sơ SEC 10-K gần đây:"
            if is_advisory
            else "Câu hỏi này nằm ngoài phạm vi chỉ tiêu trực tiếp được yêu cầu, nhưng dưới đây là bảng tổng hợp tài chính nhiều năm đã xác minh từ hồ sơ SEC 10-K gần đây để bạn tham khảo:"
        )
        headers = ["Mã", "Kỳ", "Doanh thu", "Biên LN hoạt động", "Lợi nhuận ròng", "Dòng tiền tự do (FCF)", "Hồ sơ SEC"]
    else:
        boundary = (
            "FiSco does not provide buy/sell recommendations or stock price forecasts — the investment decision is yours. "
            "To help you evaluate the business yourself, here are verified multi-year fundamentals from recent official SEC 10-K filings:"
            if is_advisory
            else "This question is outside a single verified metric lookup, so here is a verified multi-year SEC 10-K fundamentals summary for reference:"
        )
        headers = ["Ticker", "Period", "Revenue", "Operating Margin", "Net Income", "Free Cash Flow", "SEC Filing"]

    md_lines = [
        boundary,
        "",
        "| " + " | ".join(headers) + " |",
        "| " + " | ".join(["---"] * len(headers)) + " |",
    ]
    for r in rows:
        filing_ref = f"{r['form']} ({r['filing_date']}) [Source {r['citation']}]"
        md_lines.append(
            "| "
            + " | ".join(
                [
                    r["ticker"],
                    r["fiscal_period"],
                    r["revenue_display"],
                    r["operating_margin_display"],
                    r["net_income_display"],
                    r["free_cash_flow_display"],
                    filing_ref,
                ]
            )
            + " |"
        )

    suggested = _build_suggested_questions(eligible, out_lang=out_lang)
    if suggested:
        md_lines.append("")
        md_lines.append("**Gợi ý câu hỏi phân tích sâu hơn:**" if out_lang == "vi" else "**Suggested follow-up questions:**")
        for s in suggested:
            md_lines.append(f"- {s['question']}")

    chart_spec = build_declarative_chart_spec(
        {
            "status": "UNSUPPORTED",
            "cells": chart_cells,
            "sources": sources,
            "knowledge_as_of": cutoff_iso,
        },
        language=out_lang,
    )

    return {
        "answer_markdown": "\n".join(md_lines),
        "sources": sources,
        "chart_spec": chart_spec,
        "decision_support": {
            "schema": DECISION_SUPPORT_SCHEMA,
            "is_advisory_boundary": is_advisory,
            "disclaimer_en": (
                "Informational SEC filing fundamentals only — not investment advice or a buy/sell recommendation."
            ),
            "disclaimer_vi": (
                "Chỉ cung cấp dữ liệu tài chính từ hồ sơ SEC để tham khảo — không phải khuyến nghị đầu tư hay tư vấn mua/bán."
            ),
            "knowledge_as_of": cutoff_iso,
            "issuers": covered_issuers,
            "historical_table": {
                "columns": headers,
                "rows": rows,
            },
            "suggested_questions": suggested,
        },
    }
