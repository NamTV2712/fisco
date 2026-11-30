"""End-user analytical tools for FiSco: Filing Redline/Diff, Scenario Sensitivity Heatmap,
KPI Threshold Alert Rules, Executive One-Pager HTML export, Issuer Autocomplete, and Follow-up Context."""

from __future__ import annotations

import difflib
import html
import re
from collections.abc import Sequence
from datetime import UTC, datetime
from decimal import Decimal, ROUND_HALF_UP
from typing import Any

from src.ingestion.sec_client import RESERVED_ACCEPTANCE_CIKS, RESERVED_ACCEPTANCE_TICKERS
from src.ingestion.sec_html_live import parse_sec_html_blocks
from src.runtime.live_sec_planner import (
    extract_entity_candidates,
    extract_periods_from_question,
)
from src.runtime.scenarios import evaluate_operating_margin_scenario
from src.runtime.sec_fact_engine import format_kpi_value

_FALLBACK_ISSUER_DIRECTORY: tuple[dict[str, str], ...] = (
    {"ticker": "AAPL", "cik": "0000320193", "title": "Apple Inc."},
    {"ticker": "MSFT", "cik": "0000789019", "title": "MICROSOFT CORP"},
    {"ticker": "CSCO", "cik": "0000858877", "title": "CISCO SYSTEMS, INC."},
    {"ticker": "PEP", "cik": "0000077476", "title": "PEPSICO INC"},
    {"ticker": "PG", "cik": "0000080424", "title": "PROCTER & GAMBLE Co"},
    {"ticker": "NVDA", "cik": "0001045810", "title": "NVIDIA CORP"},
    {"ticker": "AMZN", "cik": "0001018724", "title": "AMAZON COM INC"},
    {"ticker": "GOOGL", "cik": "0001652044", "title": "Alphabet Inc."},
    {"ticker": "META", "cik": "0001326801", "title": "Meta Platforms, Inc."},
    {"ticker": "KO", "cik": "0000021344", "title": "COCA COLA CO"},
    {"ticker": "COST", "cik": "0000909832", "title": "COSTCO WHOLESALE CORP"},
    {"ticker": "WMT", "cik": "0000104169", "title": "Walmart Inc."},
    {"ticker": "JNJ", "cik": "0000200406", "title": "JOHNSON & JOHNSON"},
    {"ticker": "NKE", "cik": "0000320187", "title": "NIKE, Inc."},
    {"ticker": "PFE", "cik": "0000078003", "title": "PFIZER INC"},
)


def search_issuers_autocomplete(
    query: str,
    *,
    ticker_map_payload: dict[str, Any] | None = None,
    limit: int = 8,
) -> list[dict[str, str]]:
    """Fast prefix/substring issuer autocomplete strictly excluding reserved PFGC."""
    q = (query or "").strip().casefold()
    limit = max(1, min(int(limit), 20))

    entries: list[dict[str, str]] = []
    if isinstance(ticker_map_payload, dict) and ticker_map_payload:
        for row in ticker_map_payload.values():
            if not isinstance(row, dict):
                continue
            raw_cik = str(row.get("cik_str") or "").strip()
            cik_int = int(raw_cik) if raw_cik.isdigit() else -1
            ticker = str(row.get("ticker") or "").upper()
            if cik_int in RESERVED_ACCEPTANCE_CIKS or ticker in RESERVED_ACCEPTANCE_TICKERS:
                continue
            cik = raw_cik.zfill(10)
            title = str(row.get("title") or "")
            if ticker and title:
                entries.append({"ticker": ticker, "cik": cik, "title": title})
    else:
        entries = [dict(item) for item in _FALLBACK_ISSUER_DIRECTORY]

    if not q:
        return entries[:limit]

    scored: list[tuple[int, str, dict[str, str]]] = []
    for item in entries:
        t_low = item["ticker"].casefold()
        n_low = item["title"].casefold()
        c_low = item["cik"].casefold()
        if t_low == q or c_low == q:
            rank = 0
        elif t_low.startswith(q):
            rank = 1
        elif n_low.startswith(q):
            rank = 2
        elif q in t_low or q in n_low or q in c_low:
            rank = 3
        else:
            continue
        scored.append((rank, item["ticker"], item))
    scored.sort(key=lambda x: (x[0], x[1]))
    return [item for _, _, item in scored[:limit]]


def resolve_followup_question(
    question: str,
    *,
    previous_issuer: str | None = None,
    previous_period: str | None = None,
) -> str:
    """Enrich short follow-up questions with active issuer and fiscal period context."""
    q = (question or "").strip()
    if not q:
        return q
    has_entity = bool(extract_entity_candidates(q))
    periods = extract_periods_from_question(q)
    has_period = any(p.mode in {"explicit", "latest"} for p in periods)

    additions: list[str] = []
    if not has_entity and previous_issuer:
        additions.append(f"for {previous_issuer}")
    if not has_period and previous_period:
        additions.append(f"in {previous_period}")
    if not additions:
        return q
    stem = q.rstrip(" ?!.")
    suffix = "?" if q.endswith("?") else ""
    return f"{stem} {' '.join(additions)}{suffix}"


def build_scenario_sensitivity_matrix(
    *,
    issuer: str,
    base_period: str,
    base_revenue: Decimal | str | int | float,
    base_operating_income: Decimal | str | int | float,
    center_revenue_growth: Decimal | str | int | float,
    center_cost_growth: Decimal | str | int | float,
    step: Decimal | str = Decimal("0.02"),
    currency: str = "USD",
    market: str = "US_SEC",
    base_filing_id: str | None = None,
) -> dict[str, Any]:
    """Build a 5x5 exact-Decimal operating-margin sensitivity matrix around analyst assumptions."""
    c_rev = Decimal(str(center_revenue_growth))
    c_cost = Decimal(str(center_cost_growth))
    st = Decimal(str(step))
    offsets = (Decimal("-2"), Decimal("-1"), Decimal("0"), Decimal("1"), Decimal("2"))

    rev_axis = [c_rev + off * st for off in offsets]
    cost_axis = [c_cost + off * st for off in offsets]

    rows: list[list[dict[str, Any]]] = []
    for cg in cost_axis:
        row_cells: list[dict[str, Any]] = []
        for rg in rev_axis:
            sc = evaluate_operating_margin_scenario(
                issuer=issuer,
                base_period=base_period,
                base_revenue=base_revenue,
                base_operating_income=base_operating_income,
                revenue_growth_assumption=rg,
                operating_cost_growth_assumption=cg,
                currency=currency,
                market=market,
                base_filing_id=base_filing_id,
            )
            row_cells.append(
                {
                    "revenue_growth": str(rg),
                    "cost_growth": str(cg),
                    "projected_operating_margin": sc["projected_operating_margin"],
                    "projected_operating_margin_display": sc["projected_operating_margin_display"],
                    "margin_delta_bp": sc["margin_delta_bp"],
                    "is_center": (rg == c_rev and cg == c_cost),
                }
            )
        rows.append(row_cells)

    return {
        "schema": "filingscope-scenario-sensitivity-v1",
        "issuer": issuer,
        "base_period": base_period,
        "currency": currency,
        "revenue_growth_axis": [str(x) for x in rev_axis],
        "cost_growth_axis": [str(x) for x in cost_axis],
        "revenue_growth_labels": [format_kpi_value("yoy_revenue_growth", x, "percent") for x in rev_axis],
        "cost_growth_labels": [format_kpi_value("yoy_revenue_growth", x, "percent") for x in cost_axis],
        "matrix": rows,
    }


def _normalize_para(text: str) -> str:
    return re.sub(r"\s+", " ", (text or "")).strip()


_REDLINE_SECTION_RE = re.compile(
    r"\b(?:item\s+1a|risk\s+factors|item\s+[27]\b|management['’]?s\s+discussion|md&a|results\s+of\s+operations|"
    r"liquidity|gross\s+margin|operating\s+margin|operating\s+income|revenue)\b",
    re.I,
)


def compute_filing_diff(
    *,
    issuer: str,
    left_filing: dict[str, Any],
    right_filing: dict[str, Any],
    left_html: bytes,
    right_html: bytes,
    left_metrics: dict[str, tuple[Decimal, str]] | None = None,
    right_metrics: dict[str, tuple[Decimal, str]] | None = None,
    max_changes: int = 20,
) -> dict[str, Any]:
    """Compare two filings (e.g. prior vs current 10-Q, or original 10-K vs 10-K/A) for numeric & MD&A/Risk redlines."""
    checked_now = datetime.now(UTC).isoformat()
    left_blocks = parse_sec_html_blocks(
        left_html,
        accession=str(left_filing.get("accession") or left_filing.get("filing_id") or "left"),
        form=str(left_filing.get("form") or left_filing.get("form_type") or ""),
        filing_date=str(left_filing.get("filing_date") or ""),
        report_date=str(left_filing.get("report_date") or ""),
        official_url=str(left_filing.get("official_url") or ""),
        content_sha256=str(left_filing.get("content_sha256") or ""),
        checked_at=checked_now,
    )
    right_blocks = parse_sec_html_blocks(
        right_html,
        accession=str(right_filing.get("accession") or right_filing.get("filing_id") or "right"),
        form=str(right_filing.get("form") or right_filing.get("form_type") or ""),
        filing_date=str(right_filing.get("filing_date") or ""),
        report_date=str(right_filing.get("report_date") or ""),
        official_url=str(right_filing.get("official_url") or ""),
        content_sha256=str(right_filing.get("content_sha256") or ""),
        checked_at=checked_now,
    )

    def _narrative_items(blocks: list[Any]) -> list[tuple[str, str]]:
        scoped = [
            (b.section_heading, _normalize_para(b.text))
            for b in blocks
            if b.locator_type == "html_block" and len(_normalize_para(b.text)) >= 50
            and _REDLINE_SECTION_RE.search(f"{b.section_heading} {b.text[:120]}")
        ]
        if not scoped:
            scoped = [
                (b.section_heading, _normalize_para(b.text))
                for b in blocks
                if b.locator_type == "html_block" and len(_normalize_para(b.text)) >= 40
            ]
        return scoped[:120]

    left_items = _narrative_items(left_blocks)
    right_items = _narrative_items(right_blocks)
    left_texts = [t for _, t in left_items]
    right_texts = [t for _, t in right_items]
    left_sec_by_text = {t: sec for sec, t in left_items}
    right_sec_by_text = {t: sec for sec, t in right_items}

    matcher = difflib.SequenceMatcher(a=left_texts, b=right_texts, autojunk=False)
    added: list[dict[str, str]] = []
    removed: list[dict[str, str]] = []
    modified: list[dict[str, Any]] = []

    for tag, i1, i2, j1, j2 in matcher.get_opcodes():
        if tag == "equal":
            continue
        if tag == "insert":
            for t in right_texts[j1:j2]:
                added.append({"section": right_sec_by_text.get(t, ""), "text": t[:500]})
        elif tag == "delete":
            for t in left_texts[i1:i2]:
                removed.append({"section": left_sec_by_text.get(t, ""), "text": t[:500]})
        elif tag == "replace":
            l_chunk = left_texts[i1:i2]
            r_chunk = right_texts[j1:j2]
            paired = min(len(l_chunk), len(r_chunk))
            for idx in range(paired):
                sim = difflib.SequenceMatcher(a=l_chunk[idx], b=r_chunk[idx]).ratio()
                if sim >= 0.35:
                    modified.append(
                        {
                            "section": right_sec_by_text.get(r_chunk[idx], left_sec_by_text.get(l_chunk[idx], "")),
                            "before": l_chunk[idx][:400],
                            "after": r_chunk[idx][:400],
                            "similarity": round(sim, 3),
                        }
                    )
                else:
                    removed.append({"section": left_sec_by_text.get(l_chunk[idx], ""), "text": l_chunk[idx][:500]})
                    added.append({"section": right_sec_by_text.get(r_chunk[idx], ""), "text": r_chunk[idx][:500]})
            for t in l_chunk[paired:]:
                removed.append({"section": left_sec_by_text.get(t, ""), "text": t[:500]})
            for t in r_chunk[paired:]:
                added.append({"section": right_sec_by_text.get(t, ""), "text": t[:500]})

    numeric_diffs: list[dict[str, Any]] = []
    lm = left_metrics or {}
    rm = right_metrics or {}
    for metric_id in sorted(set(lm.keys()) | set(rm.keys())):
        if metric_id not in lm or metric_id not in rm:
            continue
        l_val, l_unit = lm[metric_id]
        r_val, r_unit = rm[metric_id]
        if l_unit != r_unit:
            continue
        delta = r_val - l_val
        pct_change = None
        if l_val != Decimal(0) and l_unit not in {"percent", "pp"}:
            pct_change = str(((delta / abs(l_val)) * Decimal("100")).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)) + "%"
        delta_display = (
            format_kpi_value(metric_id, (delta * Decimal("100")).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP), "pp")
            if l_unit == "percent"
            else format_kpi_value(metric_id, delta, l_unit)
        )
        numeric_diffs.append(
            {
                "metric_id": metric_id,
                "unit": l_unit,
                "left_value": str(l_val),
                "left_display": format_kpi_value(metric_id, l_val, l_unit),
                "right_value": str(r_val),
                "right_display": format_kpi_value(metric_id, r_val, r_unit),
                "delta": str(delta),
                "delta_display": delta_display,
                "pct_change": pct_change,
                "changed": delta != Decimal(0),
            }
        )

    return {
        "schema": "filingscope-filing-diff-v1",
        "issuer": issuer,
        "left_filing": {
            "accession": left_filing.get("accession") or left_filing.get("filing_id"),
            "form": left_filing.get("form") or left_filing.get("form_type"),
            "filing_date": left_filing.get("filing_date"),
            "report_date": left_filing.get("report_date"),
            "official_url": left_filing.get("official_url"),
            "content_sha256": left_filing.get("content_sha256"),
        },
        "right_filing": {
            "accession": right_filing.get("accession") or right_filing.get("filing_id"),
            "form": right_filing.get("form") or right_filing.get("form_type"),
            "filing_date": right_filing.get("filing_date"),
            "report_date": right_filing.get("report_date"),
            "official_url": right_filing.get("official_url"),
            "content_sha256": right_filing.get("content_sha256"),
        },
        "numeric_diffs": numeric_diffs,
        "narrative_diff": {
            "added_count": len(added),
            "removed_count": len(removed),
            "modified_count": len(modified),
            "added": added[:max_changes],
            "removed": removed[:max_changes],
            "modified": modified[:max_changes],
        },
    }


def evaluate_kpi_threshold_rules(
    grid: dict[str, Any],
    rules: Sequence[dict[str, Any]],
) -> list[dict[str, Any]]:
    """Evaluate user-configured KPI threshold alert rules against verified Peer Grid cells.

    Each rule has: `ticker` (or `*`), `metric_id`, `operator` (`<`, `<=`, `>`, `>=`), `threshold` (number;
    for percentage metrics use ratio e.g. 0.05 = 5%, or `threshold_unit="percent"` to supply 5.0).
    """
    verified = [
        c
        for c in (grid.get("cells") or [])
        if c.get("status") == "verified" and c.get("value") is not None
    ]
    latest_by_tk: dict[tuple[str, str], dict[str, Any]] = {}
    for c in verified:
        key = (str(c.get("ticker") or c.get("issuer_query") or "").upper(), str(c.get("metric_id") or ""))
        prev = latest_by_tk.get(key)
        if prev is None or str(c.get("period_end") or "") > str(prev.get("period_end") or ""):
            latest_by_tk[key] = c

    sources_by_id = {str(s["id"]): s for s in (grid.get("sources") or []) if s.get("id")}
    triggered: list[dict[str, Any]] = []
    now_iso = datetime.now(UTC).isoformat()

    for idx, rule in enumerate(rules, start=1):
        target_ticker = str(rule.get("ticker") or "*").strip().upper()
        metric_id = str(rule.get("metric_id") or "").strip()
        op = str(rule.get("operator") or "<").strip()
        if op not in {"<", "<=", ">", ">="} or not metric_id:
            continue
        raw_thresh = Decimal(str(rule["threshold"]))
        if str(rule.get("threshold_unit") or "").casefold() == "percent":
            threshold = raw_thresh / Decimal("100")
        else:
            threshold = raw_thresh

        for (ticker, mid), cell in sorted(latest_by_tk.items()):
            if mid != metric_id:
                continue
            if target_ticker not in {"*", "ALL"} and ticker != target_ticker:
                continue
            obs = Decimal(str(cell["value"]))
            hit = (
                (op == "<" and obs < threshold)
                or (op == "<=" and obs <= threshold)
                or (op == ">" and obs > threshold)
                or (op == ">=" and obs >= threshold)
            )
            if not hit:
                continue
            sids = list(cell.get("source_ids") or [])
            src = sources_by_id.get(sids[0]) if sids else None
            triggered.append(
                {
                    "alert_type": "kpi_threshold_crossed",
                    "rule_index": idx,
                    "ticker": ticker,
                    "company": cell.get("company") or ticker,
                    "metric_id": metric_id,
                    "fiscal_period": cell.get("fiscal_period"),
                    "observed_value": str(obs),
                    "observed_display": cell.get("display_value"),
                    "operator": op,
                    "threshold": str(threshold),
                    "threshold_display": format_kpi_value(metric_id, threshold, str(cell.get("unit") or "")),
                    "source_accession": (src or {}).get("accession") or ((cell.get("operand_accessions") or [None])[0]),
                    "official_url": (src or {}).get("url"),
                    "content_sha256": (src or {}).get("content_sha256"),
                    "evaluated_at": now_iso,
                }
            )
    return triggered


def render_executive_one_pager_html(
    *,
    title: str,
    language: str = "en",
    summary_items: Sequence[dict[str, Any]] = (),
    peer_grid: dict[str, Any] | None = None,
    margin_bridge: dict[str, Any] | None = None,
    scenario: dict[str, Any] | None = None,
    sources: Sequence[dict[str, Any]] = (),
) -> str:
    """Render a self-contained, print-ready Executive One-Pager HTML brief with verified citations."""
    is_vi = language == "vi"
    lbl_generated = "Ngày tạo" if is_vi else "Generated"
    lbl_summary = "Tóm tắt kết quả đã xác minh" if is_vi else "Verified Research Highlights"
    lbl_grid = "Bảng so sánh doanh nghiệp (Peer Grid)" if is_vi else "Verified Peer Comparison"
    lbl_bridge = "Giải trình biến động biên lợi nhuận" if is_vi else "Margin-Change Bridge"
    lbl_scenario = "Kịch bản giả định" if is_vi else "Analyst Scenario"
    lbl_sources = "Nguồn bằng chứng gốc (SEC EDGAR)" if is_vi else "Cited Filing Sources"
    now_str = datetime.now(UTC).strftime("%Y-%m-%d %H:%M UTC")

    parts = [
        f"<!doctype html><html lang='{html.escape(language)}'><head><meta charset='utf-8'>",
        f"<title>{html.escape(title)} · FiSco Executive Brief</title>",
        "<style>"
        "body{font-family:'Segoe UI',system-ui,sans-serif;color:#152721;max-width:980px;margin:1.5rem auto;padding:0 1.2rem;line-height:1.45;font-size:13px}"
        "header{border-bottom:2px solid #1f5c3f;padding-bottom:.6rem;margin-bottom:1rem;display:flex;justify-content:space-between;align-items:baseline;flex-wrap:wrap}"
        "h1{margin:0;font-size:1.35rem;color:#103a28}h2{font-size:1rem;color:#1f5c3f;margin:1rem 0 .45rem;border-bottom:1px solid #d7e3dc;padding-bottom:3px}"
        "table{width:100%;border-collapse:collapse;font-variant-numeric:tabular-nums;margin:.4rem 0;font-size:12px}"
        "th,td{border-bottom:1px solid #dde6e0;padding:5px 7px;text-align:left}thead th{background:#f1f6f3;color:#274236}"
        ".card{background:#f9fcfa;border:1px solid #d7e3dc;border-radius:6px;padding:.65rem .85rem;margin:.45rem 0}"
        ".meta{color:#52635b;font-size:11.5px}.print-btn{background:#1f5c3f;color:#fff;border:0;border-radius:5px;padding:6px 12px;cursor:pointer}"
        "@media print{.print-btn{display:none}body{margin:0;max-width:none}}"
        "</style></head><body>",
        f"<header><div><h1>{html.escape(title)}</h1><div class='meta'>FiSco · {lbl_generated}: {now_str}</div></div>"
        f"<button class='print-btn' onclick='window.print()'>{'In / Lưu PDF' if is_vi else 'Print / Save PDF'}</button></header>",
    ]

    if summary_items:
        parts.append(f"<h2>{lbl_summary}</h2>")
        for item in summary_items:
            q_txt = html.escape(str(item.get("question") or ""))
            a_txt = html.escape(str(item.get("answer") or ""))
            st = html.escape(str(item.get("status") or ""))
            parts.append(f"<div class='card'><strong>{q_txt}</strong> <span class='meta'>[{st}]</span><p>{a_txt}</p></div>")

    if peer_grid and peer_grid.get("cells"):
        parts.append(f"<h2>{lbl_grid}</h2><table><thead><tr><th>Issuer</th><th>KPI</th><th>Period</th><th>Value</th><th>Status</th></tr></thead><tbody>")
        for c in (peer_grid.get("cells") or [])[:40]:
            if c.get("status") != "verified":
                continue
            parts.append(
                f"<tr><td>{html.escape(str(c.get('ticker') or c.get('issuer_query') or ''))}</td>"
                f"<td>{html.escape(str(c.get('metric_id') or ''))}</td>"
                f"<td>{html.escape(str(c.get('fiscal_period') or ''))}</td>"
                f"<td><strong>{html.escape(str(c.get('display_value') or c.get('value') or ''))}</strong></td>"
                f"<td>{html.escape(str(c.get('status') or ''))}</td></tr>"
            )
        parts.append("</tbody></table>")

    if margin_bridge:
        parts.append(f"<h2>{lbl_bridge}</h2>")
        parts.append(f"<div class='card'><p>{html.escape(str(margin_bridge.get('summary') or ''))}</p>")
        if margin_bridge.get("drivers"):
            parts.append("<table><thead><tr><th>Driver</th><th>Impact (bp)</th><th>Kind</th><th>Locator</th></tr></thead><tbody>")
            for d in margin_bridge["drivers"]:
                parts.append(
                    f"<tr><td>{html.escape(str(d.get('driver') or ''))}</td>"
                    f"<td>{html.escape(str(d.get('impact_bp')))}</td>"
                    f"<td>{html.escape(str(d.get('kind') or ''))}</td>"
                    f"<td>{html.escape(str(d.get('locator') or ''))}</td></tr>"
                )
            parts.append("</tbody></table>")
        parts.append("</div>")

    if scenario:
        parts.append(f"<h2>{lbl_scenario}</h2>")
        parts.append(
            "<div class='card'><table><tbody>"
            f"<tr><th>Issuer / Base</th><td>{html.escape(str(scenario.get('issuer')))} · {html.escape(str(scenario.get('base_period')))}</td>"
            f"<th>Base Margin</th><td>{html.escape(str(scenario.get('base_operating_margin_display')))}</td></tr>"
            f"<tr><th>Projected Revenue</th><td>{html.escape(str(scenario.get('projected_revenue_display')))}</td>"
            f"<th>Projected Margin</th><td><strong>{html.escape(str(scenario.get('projected_operating_margin_display')))} ({html.escape(str(scenario.get('margin_delta_bp')))} bp)</strong></td></tr>"
            "</tbody></table></div>"
        )

    all_sources = list(sources)
    if peer_grid and peer_grid.get("sources"):
        all_sources.extend(peer_grid["sources"][:20])
    if all_sources:
        parts.append(f"<h2>{lbl_sources}</h2><ul>")
        seen_urls: set[str] = set()
        for src in all_sources:
            url = str(src.get("url") or src.get("official_url") or "")
            acc = str(src.get("accession") or src.get("filing_id") or "")
            key = f"{acc}:{url}:{src.get('metric_id') or src.get('section')}"
            if key in seen_urls:
                continue
            seen_urls.add(key)
            desc = " · ".join(
                str(x) for x in (src.get("company") or src.get("ticker"), src.get("form"), acc, src.get("section") or src.get("metric")) if x
            )
            link = f" — <a href='{html.escape(url)}' target='_blank' rel='noopener noreferrer'>SEC Filing</a>" if url.startswith("https://") else ""
            sha = f" <span class='meta'>({html.escape(str(src.get('content_sha256'))[:19])}…)</span>" if src.get("content_sha256") else ""
            parts.append(f"<li>{html.escape(desc)}{link}{sha}</li>")
        parts.append("</ul>")

    parts.append("</body></html>")
    return "".join(parts)
