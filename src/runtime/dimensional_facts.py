"""Milestone P3: Dimensional Inline XBRL (Segment / Product Category / Geography) & Non-GAAP verification.

Extracts accession-bound Inline XBRL facts preserving full `(axis, member)` dimensions
directly from official SEC HTML filings (e.g. Apple Services $26,645M on
`srt:ProductOrServiceAxis=us-gaap:ServiceMember`, Amazon AWS on
`us-gaap:StatementBusinessSegmentsAxis`, and geographic breakdowns), builds
dimension-aware `LeafNode` / `ResolvedCell` objects whose Excel formulas never
collide, and enforces SEC Non-GAAP reconciliation checks separately from
original-vs-revised filing policy.
"""

from __future__ import annotations

import re
import time
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from datetime import date
from decimal import Decimal, InvalidOperation
from typing import Any

from lxml import etree

from src.ingestion.company_facts import CompanyFactsResolver, METRIC_CONCEPTS, normalize_cik
from src.ingestion.sec_client import FilingMetadata, IssuerMatch
from src.ingestion.sec_corpus import discover_filings
from src.runtime.calc_tree import LeafNode, canonicalize_dimensions, operand_key_for
from src.runtime.live_sec_planner import LiveSecPlan, compute_evidence_fingerprint
from src.runtime.sec_fact_engine import compute_duration_days, format_kpi_value

DIMENSIONAL_SCHEMA = "filingscope-dimensional-fact-v1"

_SCOPE_MEMBER_HINTS: dict[str, tuple[str, ...]] = {
    "services": ("servicemember", "servicesmember", "servicessegmentmember"),
    "products": ("productmember", "productsmember", "productssegmentmember"),
    "iphone": ("iphonemember",),
    "aws": ("awsmember", "amazonwebservicesmember", "awssegmentmember"),
    "greater china": ("greaterchinasegmentmember", "greaterchinamember", "chinamember"),
    "americas": ("americassegmentmember", "americasmember"),
    "europe": ("europesegmentmember", "europemember"),
}

_SCOPE_AXIS_PREFERENCE: dict[str, tuple[str, ...]] = {
    "product_category": ("productorserviceaxis", "subsegmentsaxis", "statementbusinesssegmentsaxis"),
    "segment": ("statementbusinesssegmentsaxis", "productorserviceaxis"),
    "geography": ("statementgeographicalaxis", "statementbusinesssegmentsaxis"),
}


@dataclass(frozen=True)
class DimensionalFact:
    concept: str
    value: Decimal
    unit: str
    scale: int
    period_start: str | None
    period_end: str
    duration_days: int | None
    dimensions: tuple[tuple[str, str], ...]
    row_label: str
    raw_text: str
    accession: str
    form: str
    filing_date: str
    report_date: str
    official_url: str
    content_sha256: str


def _parse_scaled_number(raw_text: str, *, scale: int, sign: str | None) -> Decimal | None:
    cleaned = re.sub(r"[\s$,]", "", raw_text or "").strip()
    if not cleaned or cleaned in {"-", "—", "–"}:
        return None
    neg = False
    if cleaned.startswith("(") and cleaned.endswith(")"):
        neg = True
        cleaned = cleaned[1:-1]
    if sign and sign.strip() == "-":
        neg = True
    try:
        base = Decimal(cleaned)
    except InvalidOperation:
        return None
    if not base.is_finite():
        return None
    scaled = base * (Decimal(10) ** scale)
    return -abs(scaled) if neg else scaled


def _nearest_row_label(el: etree._Element) -> str:
    cur: etree._Element | None = el
    for _ in range(8):
        if cur is None:
            break
        tag = cur.tag.lower() if isinstance(cur.tag, str) else ""
        if tag == "tr":
            cells = ["".join(td.itertext()).strip() for td in cur if isinstance(td.tag, str) and td.tag.lower() in {"td", "th"}]
            for cell_txt in cells:
                norm = re.sub(r"\s+", " ", cell_txt).strip()
                if norm and not re.fullmatch(r"[\d,.$()%—–\-\s]+", norm):
                    return norm[:120]
            break
        cur = cur.getparent()
    return ""


def extract_dimensional_ixbrl_facts(
    html_bytes: bytes,
    *,
    accession: str,
    form: str,
    filing_date: str,
    report_date: str,
    official_url: str,
    content_sha256: str,
) -> list[DimensionalFact]:
    """Extract all numeric Inline XBRL facts carrying explicit `(axis, member)` dimensions."""
    root = etree.fromstring(html_bytes, parser=etree.HTMLParser(huge_tree=True))
    contexts: dict[str, tuple[str | None, str | None, tuple[tuple[str, str], ...]]] = {}
    units: dict[str, str] = {}
    non_fractions: list[etree._Element] = []

    for el in root.iter():
        tag = el.tag if isinstance(el.tag, str) else ""
        low = tag.lower()
        if low.endswith(":context") or low == "context":
            cid = el.get("id")
            if not cid:
                continue
            start: str | None = None
            end: str | None = None
            dims: list[tuple[str, str]] = []
            for sub in el.iter():
                st = sub.tag.lower() if isinstance(sub.tag, str) else ""
                if st.endswith(":startdate") or st == "startdate":
                    start = (sub.text or "").strip() or None
                elif st.endswith(":enddate") or st == "enddate" or st.endswith(":instant") or st == "instant":
                    end = (sub.text or "").strip() or None
                elif st.endswith(":explicitmember") or st == "explicitmember":
                    ax = (sub.get("dimension") or "").strip()
                    mem = (sub.text or "").strip()
                    if ax and mem:
                        dims.append((ax, mem))
            contexts[cid] = (start, end, canonicalize_dimensions(dims))
        elif low.endswith(":unit") or low == "unit":
            uid = el.get("id")
            if not uid:
                continue
            for sub in el.iter():
                st = sub.tag.lower() if isinstance(sub.tag, str) else ""
                if st.endswith(":measure") or st == "measure":
                    txt = (sub.text or "").strip()
                    if txt:
                        units[uid] = txt.split(":")[-1].upper()
                        break
        elif low.endswith(":nonfraction") or low == "nonfraction":
            non_fractions.append(el)

    out: list[DimensionalFact] = []
    for nf in non_fractions:
        cid = nf.get("contextref") or nf.get("contextRef")
        if not cid or cid not in contexts:
            continue
        start, end, dims = contexts[cid]
        if not dims or not end:
            continue
        concept = (nf.get("name") or "").strip()
        if not concept:
            continue
        raw_txt = "".join(nf.itertext()).strip()
        try:
            scale_int = int(nf.get("scale") or "0")
        except ValueError:
            scale_int = 0
        val = _parse_scaled_number(raw_txt, scale=scale_int, sign=nf.get("sign"))
        if val is None:
            continue
        uid = nf.get("unitref") or nf.get("unitRef") or ""
        unit = units.get(uid, "USD")
        dur = compute_duration_days(start, end)
        out.append(
            DimensionalFact(
                concept=concept,
                value=val,
                unit=unit,
                scale=10**scale_int if scale_int >= 0 else 1,
                period_start=start,
                period_end=end,
                duration_days=dur,
                dimensions=dims,
                row_label=_nearest_row_label(nf),
                raw_text=raw_txt,
                accession=accession,
                form=form,
                filing_date=filing_date,
                report_date=report_date,
                official_url=official_url,
                content_sha256=content_sha256,
            )
        )
    return out


def _matches_scope_label(fact: DimensionalFact, *, scope: str, scope_label: str | None) -> bool:
    if not scope_label:
        return False
    low_label = scope_label.strip().casefold()
    hints = _SCOPE_MEMBER_HINTS.get(low_label, (re.sub(r"[^a-z0-9]", "", low_label),))
    # Require a single-axis match (avoid multi-dimensional intersections like Services x Greater China!)
    if len(fact.dimensions) != 1:
        return False
    axis, member = fact.dimensions[0]
    member_local = member.split(":")[-1].casefold()
    axis_local = axis.split(":")[-1].casefold()
    preferred_axes = _SCOPE_AXIS_PREFERENCE.get(scope, ())
    if preferred_axes and not any(pa in axis_local for pa in preferred_axes):
        return False
    return any(h == member_local or h in member_local for h in hints)


def verify_nongaap_reconciliation(
    *,
    issuer_definition: str | None,
    gaap_metric_id: str | None,
    gaap_value: Decimal | None,
    nongaap_metric_label: str,
    nongaap_value: Decimal | None,
    reconciliation_adjustments: Sequence[tuple[str, Decimal]],
    tolerance: Decimal = Decimal("1000000"),
) -> dict[str, Any]:
    """Enforce SEC Non-GAAP disclosure rules: issuer definition + comparable GAAP measure + exact reconciliation."""
    reasons: list[str] = []
    if not issuer_definition or not issuer_definition.strip():
        reasons.append("missing_issuer_nongaap_definition")
    if not gaap_metric_id or gaap_value is None:
        reasons.append("missing_comparable_gaap_measure")
    if nongaap_value is None:
        reasons.append("missing_nongaap_value")
    if not reconciliation_adjustments:
        reasons.append("missing_gaap_to_nongaap_reconciliation")

    reconciled_total: Decimal | None = None
    residual: Decimal | None = None
    if gaap_value is not None and nongaap_value is not None and reconciliation_adjustments:
        adj_sum = sum((amt for _, amt in reconciliation_adjustments), Decimal(0))
        reconciled_total = gaap_value + adj_sum
        residual = nongaap_value - reconciled_total
        if abs(residual) > tolerance:
            reasons.append("nongaap_reconciliation_mismatch")

    return {
        "schema": "filingscope-nongaap-reconciliation-v1",
        "accounting_basis": "Non-GAAP",
        "nongaap_metric_label": nongaap_metric_label,
        "issuer_definition": issuer_definition,
        "comparable_gaap_metric_id": gaap_metric_id,
        "comparable_gaap_value": str(gaap_value) if gaap_value is not None else None,
        "nongaap_value": str(nongaap_value) if nongaap_value is not None else None,
        "reconciliation_adjustments": [
            {"item": name, "amount": str(amt)} for name, amt in reconciliation_adjustments
        ],
        "reconciled_total": str(reconciled_total) if reconciled_total is not None else None,
        "residual": str(residual) if residual is not None else None,
        "verified": len(reasons) == 0,
        "reasons": reasons,
    }


def resolve_dimensional_metric_question(
    service: Any,
    *,
    question: str,
    plan: LiveSecPlan,
    issuer: IssuerMatch,
    cutoff: date,
    out_lang: str,
    started_perf: float,
    emit: Callable[[Any], None],
) -> dict[str, Any]:
    """Resolve a scoped dimensional question (e.g. Apple Services revenue, Amazon AWS) from Inline XBRL."""
    from src.runtime.live_sec import PERIODIC_FORMS
    from src.runtime.peer_grid import _discover_quarter_slots

    norm_cik = normalize_cik(issuer.cik)
    metric_id = plan.metrics[0] if plan.metrics else "revenue"
    allowed_concepts = {c.casefold() for c in METRIC_CONCEPTS.get(metric_id, ())}
    if not allowed_concepts:
        return service._abstain_result(
            question=question,
            status="UNSUPPORTED",
            cutoff=cutoff,
            freshness_outcome="dimensional_metric_unsupported",
            reason_codes=("dimensional_metric_unsupported",),
            message_en=f"Dimensional breakdown for metric '{metric_id}' is not supported.",
            message_vi=f"Chưa hỗ trợ phân tách theo mảng/chiều cho chỉ tiêu '{metric_id}'.",
            elapsed_ms=int((time.perf_counter() - started_perf) * 1000),
            out_lang=out_lang,
            plan=plan.to_canonical_dict(),
        )

    sub_payload, _sub_rec, hist_tables, _ = service._load_submissions(
        issuer.cik, force_revalidate=False, knowledge_as_of=cutoff,
    )
    facts_payload, _ = service._load_company_facts(issuer.cik, force_revalidate=False)
    periodic_filings = discover_filings(
        sub_payload,
        cik=issuer.cik,
        ticker=issuer.ticker,
        cutoff=cutoff,
        forms=PERIODIC_FORMS,
        historical_tables=hist_tables,
    )
    report_dates = {f.accession_number: f.report_date for f in periodic_filings if f.report_date}
    resolver = CompanyFactsResolver(facts_payload, expected_cik=issuer.cik, report_dates=report_dates)
    slots = _discover_quarter_slots(periodic_filings, resolver, cutoff=cutoff, history_quarters=24)

    explicit = [p for p in plan.periods if p.mode == "explicit" and p.year]
    target_quarter = explicit[0].quarter if explicit else None
    target_year = explicit[0].year if explicit else None
    target_period_label = explicit[0].fiscal_period if explicit else None
    want_ytd = bool(explicit[0].year_to_date) if explicit else False

    target_end: str | None = None
    if target_year is not None:
        want_q = target_quarter or "Q4"
        target_end = next((end_iso for q, fy, end_iso in slots if q == want_q and fy == int(target_year)), None)
    elif slots:
        q_last, fy_last, target_end = slots[-1]
        target_quarter = q_last
        target_year = fy_last
        target_period_label = f"{q_last} FY{fy_last}"

    target_filing: FilingMetadata | None = None
    if target_end is not None:
        want_form = "10-K" if target_quarter in {None, "Q4"} else "10-Q"
        cands = [
            f for f in periodic_filings
            if f.report_date == target_end and f.form_type.removesuffix("/A") == want_form
        ]
        if cands:
            cands.sort(key=lambda f: (0 if not f.form_type.endswith("/A") else 1, f.filing_date))
            target_filing = cands[0]

    if target_filing is None or target_end is None:
        return service._abstain_result(
            question=question,
            status="ABSTAIN",
            cutoff=cutoff,
            freshness_outcome="dimensional_filing_unavailable",
            reason_codes=("requested_period_unavailable",),
            message_en=f"No eligible SEC filing found for {issuer.ticker} {target_period_label or ''} on or before {cutoff.isoformat()}.",
            message_vi=f"Không tìm thấy hồ sơ SEC hợp lệ của {issuer.ticker} kỳ {target_period_label or ''} tính đến {cutoff.isoformat()}.",
            elapsed_ms=int((time.perf_counter() - started_perf) * 1000),
            out_lang=out_lang,
            plan=plan.to_canonical_dict(),
        )

    try:
        html_bytes, doc_rec, official_url = service._acquire_filing_document(target_filing)
    except Exception:
        return service._abstain_result(
            question=question,
            status="ABSTAIN",
            cutoff=cutoff,
            freshness_outcome="dimensional_html_unavailable",
            reason_codes=("filing_document_unavailable",),
            message_en=f"The official filing HTML for {issuer.ticker} ({target_filing.accession_number}) is unavailable.",
            message_vi=f"Không thể đọc tệp HTML hồ sơ gốc của {issuer.ticker} ({target_filing.accession_number}).",
            elapsed_ms=int((time.perf_counter() - started_perf) * 1000),
            out_lang=out_lang,
            plan=plan.to_canonical_dict(),
        )

    all_dim_facts = extract_dimensional_ixbrl_facts(
        html_bytes,
        accession=target_filing.accession_number,
        form=target_filing.form_type,
        filing_date=target_filing.filing_date,
        report_date=target_filing.report_date or target_end,
        official_url=official_url,
        content_sha256=str(doc_rec.get("sha256") or ""),
    )

    matched: list[DimensionalFact] = []
    for df in all_dim_facts:
        if df.concept.casefold() not in allowed_concepts:
            continue
        if df.period_end != target_end:
            continue
        if not _matches_scope_label(df, scope=plan.scope, scope_label=plan.scope_label):
            continue
        # Match standalone quarter vs YTD vs full-year duration strictly!
        if target_quarter in {"Q1", "Q2", "Q3"} and not want_ytd:
            if df.duration_days is None or not (70 <= df.duration_days <= 110):
                continue
        elif target_quarter is None:
            if df.duration_days is None or not (340 <= df.duration_days <= 385):
                continue
        matched.append(df)

    if not matched:
        return service._abstain_result(
            question=question,
            status="ABSTAIN",
            cutoff=cutoff,
            freshness_outcome="dimensional_fact_not_disclosed",
            reason_codes=("scoped_dimension_fact_unavailable",),
            message_en=(
                f"No Inline XBRL fact matching {plan.scope} '{plan.scope_label}' for {metric_id} "
                f"was found in {issuer.ticker}'s {target_filing.form_type} ({target_filing.accession_number})."
            ),
            message_vi=(
                f"Không tìm thấy dữ liệu Inline XBRL cho phạm vi {plan.scope} '{plan.scope_label}' ({metric_id}) "
                f"trong báo cáo {target_filing.form_type} ({target_filing.accession_number}) của {issuer.ticker}."
            ),
            elapsed_ms=int((time.perf_counter() - started_perf) * 1000),
            out_lang=out_lang,
            plan=plan.to_canonical_dict(),
        )

    distinct_vals = {m.value for m in matched}
    if len(distinct_vals) > 1:
        return service._abstain_result(
            question=question,
            status="ABSTAIN",
            cutoff=cutoff,
            freshness_outcome="conflicting_dimensional_facts",
            reason_codes=("conflicting_dimensional_facts",),
            message_en=f"Conflicting Inline XBRL values found for {plan.scope_label} {metric_id} in {target_filing.accession_number}.",
            message_vi=f"Phát hiện giá trị Inline XBRL mâu thuẫn cho {plan.scope_label} ({metric_id}) trong hồ sơ {target_filing.accession_number}.",
            elapsed_ms=int((time.perf_counter() - started_perf) * 1000),
            out_lang=out_lang,
            plan=plan.to_canonical_dict(),
        )

    chosen = matched[0]
    okey = operand_key_for(
        filing_id=chosen.accession,
        metric_id=metric_id,
        period_start=chosen.period_start,
        period_end=chosen.period_end,
        dimensions=chosen.dimensions,
        reporting_scope=f"{plan.scope}:{plan.scope_label}",
        concept=chosen.concept,
    )
    leaf = LeafNode(
        operand_key=okey,
        metric_id=metric_id,
        fiscal_period=target_period_label or target_end,
        period_start=chosen.period_start,
        period_end=chosen.period_end,
        reporting_basis=plan.reporting_basis,
        unit=chosen.unit,
        value=chosen.value,
        issuer_id=norm_cik,
        filing_id=chosen.accession,
        cik=norm_cik,
        accession=chosen.accession,
        accounting_basis=plan.accounting_basis,
        reporting_scope=f"{plan.scope}:{plan.scope_label}",
        dimensions=chosen.dimensions,
        concept=chosen.concept,
        scale=chosen.scale,
        locator_type="inline_xbrl_dimensional_fact",
    )
    disp = format_kpi_value(metric_id, chosen.value, chosen.unit)
    sid = "dim_src_1"
    dim_pairs_json = [[ax, mem] for ax, mem in chosen.dimensions]
    source_dict = {
        "id": sid,
        "citation": 1,
        "company": issuer.title,
        "ticker": issuer.ticker,
        "cik": norm_cik,
        "metric_id": metric_id,
        "period": target_period_label or target_end,
        "start": chosen.period_start,
        "end": chosen.period_end,
        "normalized_value": str(chosen.value),
        "raw_value": chosen.raw_text,
        "unit": chosen.unit,
        "original_scale": chosen.scale,
        "accession": chosen.accession,
        "original_accession": chosen.accession,
        "form": chosen.form,
        "filed": chosen.filing_date,
        "locator_type": "inline_xbrl_dimensional_fact",
        "section": f"{plan.scope}: {plan.scope_label}",
        "row_label": chosen.row_label or str(plan.scope_label or ""),
        "cell_text": chosen.raw_text,
        "xbrl_concept": chosen.concept,
        "reporting_scope": f"{plan.scope}:{plan.scope_label}",
        "dimensions": dim_pairs_json,
        "operand_key": okey,
        "url": chosen.official_url,
        "content_sha256": chosen.content_sha256,
    }
    cell_dict = {
        "cell_id": "dim_cell_1",
        "issuer_query": issuer.ticker,
        "cik": norm_cik,
        "ticker": issuer.ticker,
        "company": issuer.title,
        "metric_id": metric_id,
        "fiscal_period": target_period_label or target_end,
        "status": "verified",
        "reason": None,
        "value": str(chosen.value),
        "display_value": disp,
        "unit": chosen.unit,
        "period_start": chosen.period_start,
        "period_end": chosen.period_end,
        "duration_days": chosen.duration_days,
        "derived": False,
        "derivation_method": "inline_xbrl_dimensional_fact",
        "formula_version": None,
        "formula_variant": None,
        "accounting_basis": plan.accounting_basis,
        "reporting_scope": f"{plan.scope}:{plan.scope_label}",
        "dimensions": dim_pairs_json,
        "xbrl_concept": chosen.concept,
        "calc_tree": leaf.to_dict(),
        "source_ids": [sid],
        "operand_accessions": [chosen.accession],
        "comparability_flags": [],
        "revision_info": {
            "revision_kind": "AMENDED" if chosen.form.endswith("/A") else "ORIGINAL",
            "revision_policy": plan.reporting_basis,
            "original_accession": chosen.accession,
        },
    }

    if out_lang == "vi":
        answer_text = (
            f"Doanh thu mảng/nhóm {plan.scope_label} của {issuer.title} ({issuer.ticker}) "
            f"trong {target_period_label or target_end} ({chosen.period_start} → {chosen.period_end}) là {disp} [1] "
            f"(nguồn Inline XBRL: {chosen.concept}, chiều {chosen.dimensions[0][0]}={chosen.dimensions[0][1]}, "
            f"báo cáo {chosen.form} nộp ngày {chosen.filing_date})."
        )
    else:
        answer_text = (
            f"{issuer.title} ({issuer.ticker}) {plan.scope_label} {metric_id} "
            f"for {target_period_label or target_end} ({chosen.period_start} to {chosen.period_end}) was {disp} [1] "
            f"(Inline XBRL {chosen.concept}, dimension {chosen.dimensions[0][0]}={chosen.dimensions[0][1]}, "
            f"{chosen.form} filed {chosen.filing_date})."
        )

    plan_dict = plan.to_canonical_dict()
    fp = compute_evidence_fingerprint(
        status="VERIFIED",
        plan=plan_dict,
        answer=answer_text,
        cells=[cell_dict],
        sources=[source_dict],
        knowledge_as_of=cutoff.isoformat(),
        policy="live_sec_dimensional_ixbrl",
        revision_policy=plan.reporting_basis,
    )
    return {
        "schema": DIMENSIONAL_SCHEMA,
        "status": "VERIFIED",
        "answer": answer_text,
        "language": out_lang,
        "question": question,
        "knowledge_as_of": cutoff.isoformat(),
        "plan": plan_dict,
        "plan_sha256": plan.plan_sha256(),
        "cells": [cell_dict],
        "sources": [source_dict],
        "evidence_fingerprint": fp,
        "verification": {
            "status": "VERIFIED",
            "reason_codes": ("dimensional_ixbrl_fact_verified", "all_claims_supported"),
        },
        "telemetry": {
            "wall_time_ms": int((time.perf_counter() - started_perf) * 1000),
            "route": "dimensional_ixbrl",
        },
    }
