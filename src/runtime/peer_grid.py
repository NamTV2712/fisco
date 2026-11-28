"""M7 Eight-Quarter Peer Grid engine with standalone quarter derivation, fiscal comparability, amendments, and filing-level fallback."""

from __future__ import annotations

import time
from collections.abc import Sequence
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal, ROUND_HALF_UP
from typing import Any

from src.ingestion.company_facts import (
    CompanyFactsResolver,
    INSTANT_METRICS,
    METRIC_CONCEPTS,
    RevisionPolicy,
    normalize_cik,
    normalize_currency,
)
from src.ingestion.sec_client import FilingMetadata, IssuerMatch
from src.ingestion.sec_corpus import discover_filings, revision_links
from src.runtime.calc_tree import (
    CalcNode,
    DivideNode,
    GrowthNode,
    MarginChangePpNode,
    SubtractNode,
    evaluate_calc_tree,
)
from src.runtime.live_sec_planner import (
    DERIVED_METRICS,
    LiveSecPeriodSpec,
    METRIC_LABELS,
    compute_evidence_fingerprint,
)
from src.runtime.sec_fact_engine import (
    BoundOperand,
    CONCEPT_MAPPING_VERSION,
    PEER_GRID_KPIS,
    ResolvedCell,
    build_revision_info,
    compute_duration_days,
    cross_entity_comparability_by_column,
    cross_entity_comparability_flags,
    detect_period_comparability_flags,
    extract_filing_html_table_fallback,
    format_kpi_value,
    leaf_node_from_operand,
    resolve_standalone_or_derived_period,
)


def _discover_quarter_slots(
    periodic_filings: list[FilingMetadata],
    resolver: CompanyFactsResolver,
    *,
    cutoff: date,
    history_quarters: int = 12,
) -> list[tuple[str, int, str]]:
    """Discover up to `history_quarters` fiscal quarter slots (quarter, fy, report_end) ordered oldest -> newest.

    Uses periodic filings + Company Facts observations (strictly <= cutoff) so both native quarters
    and YTD-only quarters (e.g., cash flow statements) are represented accurately.
    """
    allowed = frozenset(f.accession_number for f in periodic_filings)
    slot_by_key: dict[tuple[str, int], str] = {}

    # Inspect standard KPI concepts to discover exact (fp, fy, end) slots for this issuer.
    for metric_id in ("revenue", "operating_cash_flow", "total_assets", "operating_income"):
        for concept in METRIC_CONCEPTS.get(metric_id, ()):
            for row in resolver._observations(concept):
                if row.filed > cutoff or row.accession not in allowed:
                    continue
                if row.form.removesuffix("/A") not in {"10-K", "10-Q"}:
                    continue
                report_end = resolver.report_dates.get(row.accession)
                if report_end is not None and row.end.isoformat() != report_end:
                    continue
                if row.fiscal_focus in {"Q1", "Q2", "Q3"}:
                    key = (row.fiscal_focus, row.fiscal_year)
                    prev_end = slot_by_key.get(key)
                    if prev_end is None or row.end.isoformat() > prev_end:
                        slot_by_key[key] = row.end.isoformat()
                elif row.fiscal_focus in {"FY", "Q4"} and row.form.removesuffix("/A") == "10-K":
                    key = ("Q4", row.fiscal_year)
                    prev_end = slot_by_key.get(key)
                    if prev_end is None or row.end.isoformat() > prev_end:
                        slot_by_key[key] = row.end.isoformat()

    # Fallback: if a filing has no standard Company Facts tags (missing standard tags case!),
    # infer quarter slots from submissions periodic filings directly.
    if not slot_by_key:
        by_end: dict[str, FilingMetadata] = {}
        for f in periodic_filings:
            base_form = f.form_type.removesuffix("/A")
            if base_form in {"10-K", "10-Q"} and f.report_date:
                by_end.setdefault(f.report_date, f)
        ordered_filings = sorted(by_end.values(), key=lambda x: x.report_date)
        q_counter = 0
        for f in ordered_filings:
            y = int(f.report_date[:4])
            if f.form_type.removesuffix("/A") == "10-K":
                slot_by_key[("Q4", y)] = f.report_date
                q_counter = 0
            else:
                q_counter = (q_counter % 3) + 1
                slot_by_key[(f"Q{q_counter}", y)] = f.report_date

    ordered = sorted(
        [(q, fy, end_iso) for (q, fy), end_iso in slot_by_key.items()],
        key=lambda item: (item[2], item[1], item[0]),
    )
    return ordered[-history_quarters:]


def _infer_filing_for_slot(
    periodic_filings: list[FilingMetadata],
    *,
    quarter: str,
    report_end: str,
) -> FilingMetadata | None:
    """Find the latest non-unrelated periodic filing matching report_end (preferring original unless amended)."""
    target_base = "10-K" if quarter == "Q4" else "10-Q"
    matching = [
        f
        for f in periodic_filings
        if f.report_date == report_end and f.form_type.removesuffix("/A") == target_base
    ]
    if not matching:
        return None
    # Prefer the base filing first for HTML table fallback when an amendment is an unrelated disclosure.
    base_only = [f for f in matching if not f.form_type.endswith("/A")]
    return base_only[0] if base_only else matching[0]


def _normalize_revision_policy(value: str) -> tuple[str, RevisionPolicy]:
    low = (value or "latest_known_by_cutoff").strip().casefold()
    if low in {"as_originally_reported", "as_reported", "original"}:
        return "as_originally_reported", RevisionPolicy.AS_REPORTED
    return "latest_known_by_cutoff", RevisionPolicy.LATEST


def build_peer_grid(
    service: Any,
    issuers: Sequence[str],
    *,
    kpis: Sequence[str] = PEER_GRID_KPIS,
    display_quarters: int = 8,
    history_quarters: int = 12,
    knowledge_as_of: date | str | None = None,
    revision_policy: str = "latest_known_by_cutoff",
    requested_currency: str | None = None,
    fiscal_periods: Sequence[str] | None = None,
) -> dict[str, Any]:
    """Build a verified multi-issuer, 8-quarter (12-quarter history) peer comparison grid."""
    from src.runtime.live_sec import PERIODIC_FORMS, parse_cutoff_date

    started = time.perf_counter()
    cutoff = parse_cutoff_date(knowledge_as_of)
    rev_label, rev_enum = _normalize_revision_policy(revision_policy)
    requested_kpis = tuple(dict.fromkeys(kpis)) or PEER_GRID_KPIS
    effective_history = max(history_quarters, display_quarters + 4)
    # 12 quarters ~ 3.5 years -> pull historical submissions tables if needed.
    history_start = cutoff - timedelta(days=int(effective_history * 105) + 180)

    cache_events: list[dict[str, Any]] = []
    checked_at_values: list[str] = []
    resolved_issuers: list[IssuerMatch] = []
    missing_issuers: list[tuple[str, str]] = []

    for query in issuers:
        res = service.resolve_issuer(query, force_revalidate=False)
        if res.status == "reserved":
            missing_issuers.append((query, res.reason_code or "pfgc_reserved_for_independent_acceptance"))
        elif res.status == "resolved" and res.match is not None:
            if all(m.cik != res.match.cik for m in resolved_issuers):
                resolved_issuers.append(res.match)
        elif res.status == "ambiguous":
            missing_issuers.append((query, "ambiguous_issuer_clarification_required"))
        else:
            missing_issuers.append((query, "missing_peer"))

    all_cells: list[ResolvedCell] = []
    yoy_margin_pp_by_cell_id: dict[str, str | None] = {}
    yoy_margin_pp_val_by_cell_id: dict[str, str | None] = {}
    yoy_margin_pp_tree_by_cell_id: dict[str, dict[str, Any] | None] = {}
    issuer_meta_out: list[dict[str, Any]] = []
    sources: list[dict[str, Any]] = []
    source_id_map: dict[tuple[str, str, str], str] = {}

    def _register_operands(issuer: IssuerMatch, ops: tuple[BoundOperand, ...], checked_at: str) -> None:
        for op in ops:
            key = (op.accession, op.metric_id, f"{op.period_start}..{op.period_end}")
            if key in source_id_map:
                continue
            cit_num = len(sources) + 1
            sid = f"grid_src_{cit_num}"
            source_id_map[key] = sid
            sources.append(op.to_source_dict(source_id=sid, citation=cit_num, issuer=issuer, checked_at=checked_at))

    cell_seq = 0
    for issuer in resolved_issuers:
        sub_payload, sub_rec, hist_tables, _ = service._load_submissions(
            issuer.cik,
            force_revalidate=False,
            start_date=history_start,
            knowledge_as_of=cutoff,
        )
        facts_payload, facts_rec = service._load_company_facts(
            issuer.cik,
            force_revalidate=False,
        )
        for rec in (sub_rec, facts_rec):
            cache_events.append(service.cache.last_event_for(str(rec.get("url") or "")))
            if rec.get("checked_at"):
                checked_at_values.append(str(rec["checked_at"]))

        periodic_filings = discover_filings(
            sub_payload,
            cik=issuer.cik,
            ticker=issuer.ticker,
            cutoff=cutoff,
            forms=PERIODIC_FORMS,
            first_filed=history_start,
            historical_tables=hist_tables,
        )
        links = revision_links(periodic_filings)
        report_dates = {f.accession_number: f.report_date for f in periodic_filings if f.report_date}
        allowed_accessions = frozenset(f.accession_number for f in periodic_filings)
        resolver = CompanyFactsResolver(
            facts_payload,
            expected_cik=issuer.cik,
            report_dates=report_dates,
        )
        acquired_filings: dict[str, dict[str, Any]] = {}

        slots = _discover_quarter_slots(
            periodic_filings,
            resolver,
            cutoff=cutoff,
            history_quarters=effective_history,
        )
        display_slots = (
            [slot for slot in slots if f"{slot[0]} FY{slot[1]}" in fiscal_periods]
            if fiscal_periods is not None else slots[-display_quarters:]
        )
        issuer_meta_out.append({
            "cik": normalize_cik(issuer.cik),
            "ticker": issuer.ticker,
            "company": issuer.title,
            "status": "resolved",
            "history_quarters_discovered": len(slots),
            "display_quarters": [f"{q} FY{fy}" for q, fy, _ in display_slots],
        })

        # Helper to resolve a base metric for (quarter, fy) with filing-level HTML fallback on missing standard tag.
        slot_end_by_key = {(q, fy): end_iso for q, fy, end_iso in slots}
        base_cache: dict[tuple[str, str, int], tuple[ResolvedCell, str | None]] = {}

        def _noop_emit(_stage: Any) -> None:
            return None

        def _resolve_base(metric_id: str, quarter: str, fy: int, cid: str) -> ResolvedCell:
            ckey = (metric_id, quarter, fy)
            if ckey in base_cache:
                cached_cell = base_cache[ckey][0]
                return ResolvedCell(
                    cell_id=cid,
                    issuer_query=cached_cell.issuer_query,
                    cik=cached_cell.cik,
                    ticker=cached_cell.ticker,
                    company=cached_cell.company,
                    metric_id=cached_cell.metric_id,
                    fiscal_period=cached_cell.fiscal_period,
                    status=cached_cell.status,
                    reason=cached_cell.reason,
                    value=cached_cell.value,
                    display_value=cached_cell.display_value,
                    unit=cached_cell.unit,
                    period_start=cached_cell.period_start,
                    period_end=cached_cell.period_end,
                    duration_days=cached_cell.duration_days,
                    derived=cached_cell.derived,
                    derivation_method=cached_cell.derivation_method,
                    formula_expression=cached_cell.formula_expression,
                    operands=cached_cell.operands,
                    comparability_flags=cached_cell.comparability_flags,
                    revision_info=cached_cell.revision_info,
                    calc_tree=cached_cell.calc_tree,
                )

            pspec = LiveSecPeriodSpec(
                mode="explicit",
                fiscal_period=f"{quarter} FY{fy}",
                quarter=quarter,
                year=fy,
                year_to_date=False,
            )
            val, unit, f_period, p_start, p_end, derived, d_method, formula, ops, rev_info, err = (
                service._resolve_single_metric_operand(
                    resolver=resolver,
                    metric_id=metric_id,
                    period_spec=pspec,
                    cutoff=cutoff,
                    revision=rev_enum,
                    requested_currency=requested_currency,
                    periodic_filings=periodic_filings,
                    allowed_accessions=allowed_accessions,
                    amendment_links=links,
                    cache_events=cache_events,
                    acquired_filings=acquired_filings,
                    emit=_noop_emit,
                )
            )
            # Filing-level HTML table fallback when standard Company Facts tag is absent for this slot!
            if (err is not None or val is None) and err not in {"currency_mismatch", "accounting_basis_mismatch", "fiscal_start_mismatch"}:
                slot_end = slot_end_by_key.get((quarter, fy))
                filing_meta = _infer_filing_for_slot(periodic_filings, quarter=quarter, report_end=slot_end) if slot_end else None
                if filing_meta is not None and slot_end is not None:
                    acc = filing_meta.accession_number
                    if acc not in acquired_filings:
                        try:
                            html_bytes, doc_rec, official_url = service._acquire_filing_document(filing_meta)
                            cache_events.append(service.cache.last_event_for(str(doc_rec.get("url") or official_url)))
                            acquired_filings[acc] = {
                                "meta": filing_meta,
                                "html_bytes": html_bytes,
                                "doc_rec": doc_rec,
                                "official_url": official_url,
                                "amendment_info": links.get(acc),
                            }
                        except Exception:
                            pass
                    if acc in acquired_filings:
                        acq = acquired_filings[acc]
                        fb_op, fb_gap = extract_filing_html_table_fallback(
                            acq["html_bytes"],
                            filing=filing_meta,
                            official_url=acq["official_url"],
                            content_sha256=acq["doc_rec"]["sha256"],
                            metric_id=metric_id,
                            period_start=None,
                            period_end=slot_end,
                            fiscal_period=f"{quarter} FY{fy}",
                            requested_currency=requested_currency,
                        )
                        if fb_op is not None:
                            val = fb_op.value
                            unit = fb_op.unit
                            f_period = fb_op.fiscal_period
                            p_start = fb_op.period_start
                            p_end = fb_op.period_end
                            derived = False
                            d_method = "filing_html_table"
                            formula = None
                            ops = (fb_op,)
                            rev_info = {
                                "revision_policy": str(rev_enum),
                                "revision_kind": "ORIGINAL",
                                "original_accession": fb_op.accession,
                                "selected_accession": fb_op.accession,
                                "original_value": fb_op.raw_value,
                                "selected_value": fb_op.raw_value,
                                "value_changed": False,
                                "reason": f"Filing-level HTML table fallback ({CONCEPT_MAPPING_VERSION})",
                                "history": [],
                            }
                            err = None
                        elif fb_gap == "ambiguous_issuer_concept_mapping":
                            err = fb_gap

            if err is not None or val is None or unit is None:
                status = (
                    "incomparable"
                    if err in {"currency_mismatch", "accounting_basis_mismatch", "fiscal_start_mismatch"}
                    else "missing"
                )
                cell = ResolvedCell(
                    cell_id=cid,
                    issuer_query=issuer.ticker,
                    cik=normalize_cik(issuer.cik),
                    ticker=issuer.ticker,
                    company=issuer.title,
                    metric_id=metric_id,
                    fiscal_period=f"{quarter} FY{fy}",
                    status=status,
                    reason=err or "original_period_unavailable",
                )
                base_cache[ckey] = (cell, err)
                return cell

            flags = detect_period_comparability_flags(
                period_start=p_start,
                period_end=p_end,
                fiscal_period=f_period,
            )
            norm_cik_str = normalize_cik(issuer.cik)
            node: CalcNode | None = None
            if derived and d_method == "ytd_difference" and len(ops) == 2:
                node = SubtractNode(
                    left=leaf_node_from_operand(ops[0], cik=norm_cik_str),
                    right=leaf_node_from_operand(ops[1], cik=norm_cik_str),
                    unit=unit,
                )
                val = evaluate_calc_tree(node)
            elif len(ops) >= 1:
                node = leaf_node_from_operand(ops[0], cik=norm_cik_str)
                val = evaluate_calc_tree(node)
            cell = ResolvedCell(
                cell_id=cid,
                issuer_query=issuer.ticker,
                cik=norm_cik_str,
                ticker=issuer.ticker,
                company=issuer.title,
                metric_id=metric_id,
                fiscal_period=f_period,
                status="verified",
                value=val,
                display_value=format_kpi_value(metric_id, val, unit),
                unit=unit,
                period_start=p_start,
                period_end=p_end,
                duration_days=compute_duration_days(p_start, p_end),
                derived=derived,
                derivation_method=d_method,
                formula_expression=formula,
                operands=ops,
                comparability_flags=flags,
                revision_info=rev_info,
                calc_tree=node,
            )
            base_cache[ckey] = (cell, None)
            return cell

        def _compute_margin(metric_id: str, quarter: str, fy: int, cid: str) -> ResolvedCell:
            rev_c = _resolve_base("revenue", quarter, fy, f"{cid}_rev")
            if rev_c.status != "verified" or rev_c.value is None or rev_c.calc_tree is None:
                return ResolvedCell(
                    cell_id=cid, issuer_query=issuer.ticker, cik=normalize_cik(issuer.cik),
                    ticker=issuer.ticker, company=issuer.title, metric_id=metric_id,
                    fiscal_period=f"{quarter} FY{fy}", status=rev_c.status, reason=rev_c.reason,
                )
            if rev_c.value == Decimal(0):
                return ResolvedCell(
                    cell_id=cid, issuer_query=issuer.ticker, cik=normalize_cik(issuer.cik),
                    ticker=issuer.ticker, company=issuer.title, metric_id=metric_id,
                    fiscal_period=rev_c.fiscal_period, status="incomparable", reason="zero_denominator",
                )
            if metric_id == "operating_margin":
                op_c = _resolve_base("operating_income", quarter, fy, f"{cid}_opinc")
                if op_c.status != "verified" or op_c.value is None or op_c.calc_tree is None:
                    return ResolvedCell(
                        cell_id=cid, issuer_query=issuer.ticker, cik=normalize_cik(issuer.cik),
                        ticker=issuer.ticker, company=issuer.title, metric_id=metric_id,
                        fiscal_period=rev_c.fiscal_period, status=op_c.status, reason=op_c.reason,
                    )
                if op_c.unit != rev_c.unit or (op_c.period_start, op_c.period_end) != (rev_c.period_start, rev_c.period_end):
                    return ResolvedCell(
                        cell_id=cid, issuer_query=issuer.ticker, cik=normalize_cik(issuer.cik),
                        ticker=issuer.ticker, company=issuer.title, metric_id=metric_id,
                        fiscal_period=rev_c.fiscal_period, status="incomparable", reason="operand_period_or_currency_mismatch",
                    )
                margin_tree: CalcNode = DivideNode(numerator=op_c.calc_tree, denominator=rev_c.calc_tree, unit="percent")
                ratio = evaluate_calc_tree(margin_tree)
                ops = (*op_c.operands, *rev_c.operands)
                expr = f"{op_c.value} / {rev_c.value}"
            else:  # gross_margin
                gp_c = _resolve_base("gross_profit", quarter, fy, f"{cid}_gp")
                if gp_c.status == "verified" and gp_c.value is not None and gp_c.calc_tree is not None and gp_c.unit == rev_c.unit and (gp_c.period_start, gp_c.period_end) == (rev_c.period_start, rev_c.period_end):
                    margin_tree = DivideNode(numerator=gp_c.calc_tree, denominator=rev_c.calc_tree, unit="percent")
                    ratio = evaluate_calc_tree(margin_tree)
                    ops = (*gp_c.operands, *rev_c.operands)
                    expr = f"{gp_c.value} / {rev_c.value}"
                else:
                    cogs_c = _resolve_base("cost_of_revenue", quarter, fy, f"{cid}_cogs")
                    if cogs_c.status != "verified" or cogs_c.value is None or cogs_c.calc_tree is None:
                        return ResolvedCell(
                            cell_id=cid, issuer_query=issuer.ticker, cik=normalize_cik(issuer.cik),
                            ticker=issuer.ticker, company=issuer.title, metric_id=metric_id,
                            fiscal_period=rev_c.fiscal_period, status=cogs_c.status, reason=cogs_c.reason,
                        )
                    if cogs_c.unit != rev_c.unit or (cogs_c.period_start, cogs_c.period_end) != (rev_c.period_start, rev_c.period_end):
                        return ResolvedCell(
                            cell_id=cid, issuer_query=issuer.ticker, cik=normalize_cik(issuer.cik),
                            ticker=issuer.ticker, company=issuer.title, metric_id=metric_id,
                            fiscal_period=rev_c.fiscal_period, status="incomparable", reason="operand_period_or_currency_mismatch",
                        )
                    gp_tree = SubtractNode(left=rev_c.calc_tree, right=cogs_c.calc_tree, unit=rev_c.unit or "USD")
                    margin_tree = DivideNode(numerator=gp_tree, denominator=rev_c.calc_tree, unit="percent")
                    ratio = evaluate_calc_tree(margin_tree)
                    ops = (*rev_c.operands, *cogs_c.operands)
                    expr = f"({rev_c.value} - {cogs_c.value}) / {rev_c.value}"
            return ResolvedCell(
                cell_id=cid, issuer_query=issuer.ticker, cik=normalize_cik(issuer.cik),
                ticker=issuer.ticker, company=issuer.title, metric_id=metric_id,
                fiscal_period=rev_c.fiscal_period, status="verified", value=ratio,
                display_value=format_kpi_value(metric_id, ratio, "percent"),
                unit="percent", period_start=rev_c.period_start, period_end=rev_c.period_end,
                duration_days=rev_c.duration_days, derived=True, derivation_method="margin_ratio",
                formula_expression=expr, operands=ops, comparability_flags=rev_c.comparability_flags,
                revision_info=rev_c.revision_info, calc_tree=margin_tree,
            )

        checked_at_local = max(checked_at_values) if checked_at_values else datetime.now(UTC).isoformat()

        for quarter, fy, _end_iso in display_slots:
            for kpi in requested_kpis:
                cell_seq += 1
                cid = f"grid_cell_{cell_seq}"
                if kpi not in DERIVED_METRICS:
                    cell = _resolve_base(kpi, quarter, fy, cid)
                elif kpi in {"gross_margin", "operating_margin"}:
                    cell = _compute_margin(kpi, quarter, fy, cid)
                    # Compute YoY margin change in percentage points (pp) using the exact same CalcNode tree!
                    if cell.status == "verified" and cell.value is not None and cell.calc_tree is not None:
                        prior_m = _compute_margin(kpi, quarter, fy - 1, f"{cid}_prior")
                        if prior_m.status == "verified" and prior_m.value is not None and prior_m.calc_tree is not None:
                            pp_tree = MarginChangePpNode(current_margin=cell.calc_tree, prior_margin=prior_m.calc_tree)
                            delta_pp_raw = evaluate_calc_tree(pp_tree)
                            delta_pp = delta_pp_raw.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
                            yoy_margin_pp_by_cell_id[cid] = format_kpi_value(kpi, delta_pp, "pp")
                            yoy_margin_pp_val_by_cell_id[cid] = str(delta_pp_raw)
                            yoy_margin_pp_tree_by_cell_id[cid] = pp_tree.to_dict()
                            if prior_m.operands:
                                _register_operands(issuer, prior_m.operands, checked_at_local)
                else:  # yoy_revenue_growth
                    cur_r = _resolve_base("revenue", quarter, fy, f"{cid}_cur")
                    prev_r = _resolve_base("revenue", quarter, fy - 1, f"{cid}_prev")
                    if cur_r.status != "verified" or cur_r.value is None or cur_r.calc_tree is None:
                        cell = ResolvedCell(
                            cell_id=cid, issuer_query=issuer.ticker, cik=normalize_cik(issuer.cik),
                            ticker=issuer.ticker, company=issuer.title, metric_id=kpi,
                            fiscal_period=f"{quarter} FY{fy}", status=cur_r.status, reason=cur_r.reason,
                        )
                    elif prev_r.status != "verified" or prev_r.value is None or prev_r.calc_tree is None:
                        cell = ResolvedCell(
                            cell_id=cid, issuer_query=issuer.ticker, cik=normalize_cik(issuer.cik),
                            ticker=issuer.ticker, company=issuer.title, metric_id=kpi,
                            fiscal_period=cur_r.fiscal_period, status=prev_r.status, reason=prev_r.reason or "prior_year_revenue_missing",
                        )
                    elif cur_r.unit != prev_r.unit:
                        cell = ResolvedCell(
                            cell_id=cid, issuer_query=issuer.ticker, cik=normalize_cik(issuer.cik),
                            ticker=issuer.ticker, company=issuer.title, metric_id=kpi,
                            fiscal_period=cur_r.fiscal_period, status="incomparable", reason="currency_mismatch",
                        )
                    elif prev_r.value == Decimal(0):
                        cell = ResolvedCell(
                            cell_id=cid, issuer_query=issuer.ticker, cik=normalize_cik(issuer.cik),
                            ticker=issuer.ticker, company=issuer.title, metric_id=kpi,
                            fiscal_period=cur_r.fiscal_period, status="incomparable", reason="zero_denominator",
                        )
                    else:
                        growth_tree = GrowthNode(current=cur_r.calc_tree, prior=prev_r.calc_tree, unit="percent")
                        g = evaluate_calc_tree(growth_tree)
                        cell = ResolvedCell(
                            cell_id=cid, issuer_query=issuer.ticker, cik=normalize_cik(issuer.cik),
                            ticker=issuer.ticker, company=issuer.title, metric_id=kpi,
                            fiscal_period=cur_r.fiscal_period, status="verified", value=g,
                            display_value=format_kpi_value(kpi, g, "percent"),
                            unit="percent", period_start=cur_r.period_start, period_end=cur_r.period_end,
                            duration_days=cur_r.duration_days, derived=True, derivation_method="yoy_growth",
                            formula_expression=f"({cur_r.value} - {prev_r.value}) / {prev_r.value}",
                            operands=(*cur_r.operands, *prev_r.operands),
                            comparability_flags=cur_r.comparability_flags,
                            revision_info=cur_r.revision_info,
                            calc_tree=growth_tree,
                        )
                if cell.operands:
                    _register_operands(issuer, cell.operands, checked_at_local)
                all_cells.append(cell)

    for miss_q, miss_reason in missing_issuers:
        issuer_meta_out.append({
            "cik": None,
            "ticker": None,
            "company": None,
            "issuer_query": miss_q,
            "status": "missing",
            "reason": miss_reason,
            "history_quarters_discovered": 0,
            "display_quarters": [],
        })
        for kpi in requested_kpis:
            cell_seq += 1
            all_cells.append(
                ResolvedCell(
                    cell_id=f"grid_cell_{cell_seq}",
                    issuer_query=miss_q,
                    cik=None,
                    ticker=None,
                    company=None,
                    metric_id=kpi,
                    fiscal_period=None,
                    status="missing",
                    reason=miss_reason,
                )
            )

    cell_dicts: list[dict[str, Any]] = []
    for c in all_cells:
        d = c.to_dict(source_id_map=source_id_map)
        d["yoy_margin_change_pp"] = yoy_margin_pp_by_cell_id.get(c.cell_id)
        d["yoy_margin_change_pp_value"] = yoy_margin_pp_val_by_cell_id.get(c.cell_id)
        d["yoy_margin_change_calc_tree"] = yoy_margin_pp_tree_by_cell_id.get(c.cell_id)
        cell_dicts.append(d)

    comparability_by_column, cross_flags, ranking_suppressed = cross_entity_comparability_by_column(all_cells)
    checked_at = max(checked_at_values) if checked_at_values else datetime.now(UTC).isoformat()
    wall_ms = int((time.perf_counter() - started) * 1000)
    freshness_label = service._summarize_freshness(cache_events)

    verified_count = sum(1 for c in all_cells if c.status == "verified")
    grid_status = "VERIFIED" if (all_cells and verified_count == len(all_cells) and not missing_issuers) else ("PARTIAL" if verified_count > 0 else "ABSTAIN")

    plan_stub = {
        "schema": "filingscope-peer-grid-plan-v1",
        "issuers": list(issuers),
        "kpis": list(requested_kpis),
        "display_quarters": display_quarters,
        "history_quarters": effective_history,
        "revision_policy": rev_label,
        "requested_currency": requested_currency,
        "knowledge_as_of": cutoff.isoformat(),
    }
    fp = compute_evidence_fingerprint(
        status=grid_status,
        plan=plan_stub,
        answer=f"peer_grid:{len(resolved_issuers)}_issuers:{verified_count}/{len(all_cells)}_verified",
        cells=cell_dicts,
        sources=sources,
        knowledge_as_of=cutoff.isoformat(),
        policy="live_sec_peer_grid",
        revision_policy=rev_label,
    )

    return {
        "schema": "filingscope-peer-grid-v1",
        "status": grid_status,
        "knowledge_as_of": cutoff.isoformat(),
        "revision_policy": rev_label,
        "concept_mapping_version": CONCEPT_MAPPING_VERSION,
        "display_quarters": display_quarters,
        "history_quarters": effective_history,
        "kpis": list(requested_kpis),
        "issuers": issuer_meta_out,
        "cells": cell_dicts,
        "sources": sources,
        "comparability_by_column": comparability_by_column,
        "comparability_flags": list(cross_flags),
        "ranking_suppressed": ranking_suppressed,
        "evidence_fingerprint": fp,
        "telemetry": {
            "wall_time_ms": wall_ms,
            "checked_at": checked_at,
            "freshness_label": freshness_label,
            "network_checks": [e for e in cache_events if e.get("network_fetched")],
            "cache_events": cache_events,
        },
    }
