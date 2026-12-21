"""Live SEC metric operand resolution, multi-period/multi-issuer plan execution, and answer rendering."""

from __future__ import annotations

import json
import logging
import time
from collections.abc import Callable
from dataclasses import asdict
from datetime import UTC, date, datetime
from decimal import Decimal
from typing import TYPE_CHECKING, Any

from src.agent.research_progress import ResearchProgress
from src.ingestion.company_facts import (
    CompanyFactsResolver,
    INSTANT_METRICS,
    METRIC_CONCEPTS,
    ResolvedCompanyFact,
    RevisionKind,
    RevisionPolicy,
    normalize_currency,
)
from src.ingestion.sec_client import (
    EdgarClientError,
    FilingMetadata,
    IssuerMatch,
    ReservedIssuerError,
)
from src.ingestion.sec_corpus import (
    SecUnavailableWithCacheError,
    discover_filings,
    revision_links,
)
from src.ingestion.sec_html_live import (
    bind_fact_to_html_cell,
    parse_sec_html_blocks,
)
from src.runtime.live_sec_planner import (
    DERIVED_METRICS,
    LiveSecCellPlan,
    LiveSecPeriodSpec,
    LiveSecPlan,
    METRIC_LABELS,
    compute_evidence_fingerprint,
)
from src.runtime.sec_fact_engine import (
    BoundOperand,
    ResolvedCell,
    build_revision_info,
    compute_duration_days,
    cross_entity_comparability_flags,
    detect_period_comparability_flags,
    extract_filing_html_table_fallback,
    format_kpi_value,
    resolve_standalone_or_derived_period,
)

if TYPE_CHECKING:
    from src.runtime.live_sec import LiveSecService

logger = logging.getLogger(__name__)


def resolve_single_metric_operand(
    self,
    *,
    resolver: CompanyFactsResolver,
    metric_id: str,
    period_spec: LiveSecPeriodSpec,
    cutoff: date,
    revision: RevisionPolicy,
    requested_currency: str | None,
    periodic_filings: list[FilingMetadata],
    allowed_accessions: frozenset[str],
    amendment_links: dict[str, dict[str, Any]],
    cache_events: list[dict[str, Any]],
    acquired_filings: dict[str, dict[str, Any]],
    emit: Callable[[ResearchProgress], None],
) -> tuple[
    Decimal | None,
    str | None,
    str | None,
    str | None,
    str | None,
    bool,
    str | None,
    str | None,
    tuple[BoundOperand, ...],
    dict[str, Any] | None,
    str | None,
]:
    """Resolve one non-derived metric cell.

    Returns:
      (value, unit, fiscal_period, period_start, period_end, derived,
       derivation_method, formula_expr, operands, revision_info, error_reason)
    """
    form_types = ("10-K", "10-Q", "10-K/A", "10-Q/A")
    if period_spec.mode == "unspecified":
        return None, None, None, None, None, False, None, None, (), None, "explicit_period_or_latest_required"

    if period_spec.mode == "latest":
        # Use latest-value resolver STRICTLY for latest-value requests.
        res = resolver.resolve_latest(
            metric_id,
            knowledge_as_of=cutoff,
            currency=requested_currency,
            form_types=form_types,
            allowed_accessions=allowed_accessions,
        )
        if res.fact is None:
            if requested_currency is not None:
                any_ccy = resolver.resolve_latest(
                    metric_id,
                    knowledge_as_of=cutoff,
                    currency=None,
                    form_types=form_types,
                    allowed_accessions=allowed_accessions,
                )
                if any_ccy.fact is not None and any_ccy.fact.currency != normalize_currency(requested_currency):
                    return None, None, None, None, None, False, None, None, (), None, "currency_mismatch"
            return None, None, None, None, None, False, None, None, (), None, res.reason
        bound, err = self._bind_company_fact(
            fact=res.fact,
            metric_id=metric_id,
            periodic_filings=periodic_filings,
            cache_events=cache_events,
            acquired_filings=acquired_filings,
            amendment_links=amendment_links,
            emit=emit,
        )
        if err is not None or bound is None:
            return None, None, None, None, None, False, None, None, (), None, err or "fact_binding_failed"
        return (
            bound.value,
            bound.unit,
            bound.fiscal_period,
            bound.period_start,
            bound.period_end,
            False,
            None,
            None,
            (bound,),
            build_revision_info(res.fact),
            None,
        )

    # Explicit period -> STRICTLY period-aware resolver (NEVER calls resolve_latest!).
    assert period_spec.year is not None
    direct_fact, derived_pair, derived_start, err = resolve_standalone_or_derived_period(
        resolver,
        metric_id,
        quarter=period_spec.quarter,
        year=period_spec.year,
        year_to_date=period_spec.year_to_date,
        cutoff=cutoff,
        revision=revision,
        allowed_accessions=allowed_accessions,
        requested_currency=requested_currency,
    )
    if direct_fact is not None:
        bound, b_err = self._bind_company_fact(
            fact=direct_fact,
            metric_id=metric_id,
            periodic_filings=periodic_filings,
            cache_events=cache_events,
            acquired_filings=acquired_filings,
            amendment_links=amendment_links,
            emit=emit,
        )
        if b_err is not None or bound is None:
            return None, None, None, None, None, False, None, None, (), None, b_err or "fact_binding_failed"
        return (
            bound.value,
            bound.unit,
            bound.fiscal_period,
            bound.period_start,
            bound.period_end,
            False,
            None,
            None,
            (bound,),
            build_revision_info(direct_fact),
            None,
        )
    if derived_pair is not None and derived_start is not None:
        m_fact, s_fact = derived_pair
        m_bound, m_err = self._bind_company_fact(
            fact=m_fact,
            metric_id=metric_id,
            periodic_filings=periodic_filings,
            cache_events=cache_events,
            acquired_filings=acquired_filings,
            amendment_links=amendment_links,
            emit=emit,
        )
        s_bound, s_err = self._bind_company_fact(
            fact=s_fact,
            metric_id=metric_id,
            periodic_filings=periodic_filings,
            cache_events=cache_events,
            acquired_filings=acquired_filings,
            amendment_links=amendment_links,
            emit=emit,
        )
        if m_err or s_err or m_bound is None or s_bound is None:
            return None, None, None, None, None, False, None, None, (), None, m_err or s_err or "fact_binding_failed"
        derived_val = m_bound.value - s_bound.value
        return (
            derived_val,
            m_bound.unit,
            period_spec.fiscal_period,
            derived_start,
            m_bound.period_end,
            True,
            "ytd_difference",
            f"{m_bound.value} - ({s_bound.value})",
            (m_bound, s_bound),
            build_revision_info(m_fact),
            None,
        )
    return None, None, period_spec.fiscal_period, None, None, False, None, None, (), None, err or "original_period_unavailable"

def resolve_cell_plan(
    self,
    *,
    cell_plan: LiveSecCellPlan,
    issuer: IssuerMatch,
    resolver: CompanyFactsResolver,
    periodic_filings: list[FilingMetadata],
    allowed_accessions: frozenset[str],
    amendment_links: dict[str, dict[str, Any]],
    cutoff: date,
    cache_events: list[dict[str, Any]],
    acquired_filings: dict[str, dict[str, Any]],
    emit: Callable[[ResearchProgress], None],
) -> ResolvedCell:
    rev_policy = RevisionPolicy(cell_plan.revision_policy)
    metric_id = cell_plan.metric_id
    pspec = cell_plan.period
    req_ccy = cell_plan.requested_currency

    from src.runtime.calc_tree import CalcNode, SubtractNode
    from src.runtime.formula_registry import evaluate_derived_metric
    from src.runtime.sec_fact_engine import leaf_node_from_operand

    def _build_base_cell(target_metric: str, target_pspec: LiveSecPeriodSpec, cid: str) -> ResolvedCell:
        val, unit, f_period, p_start, p_end, derived, d_method, formula, ops, rev_info, err = (
            self._resolve_single_metric_operand(
                resolver=resolver,
                metric_id=target_metric,
                period_spec=target_pspec,
                cutoff=cutoff,
                revision=rev_policy,
                requested_currency=req_ccy,
                periodic_filings=periodic_filings,
                allowed_accessions=allowed_accessions,
                amendment_links=amendment_links,
                cache_events=cache_events,
                acquired_filings=acquired_filings,
                emit=emit,
            )
        )
        if err is not None or val is None or unit is None:
            status = (
                "incomparable"
                if err in {"currency_mismatch", "accounting_basis_mismatch", "fiscal_start_mismatch"}
                else "missing"
            )
            return ResolvedCell(
                cell_id=cid,
                issuer_query=cell_plan.issuer_query,
                cik=cell_plan.cik,
                ticker=issuer.ticker,
                company=issuer.title,
                metric_id=target_metric,
                fiscal_period=f_period or target_pspec.fiscal_period,
                status=status,
                reason=err or "fact_unresolved",
            )
        node: CalcNode | None = None
        if ops:
            if d_method == "ytd_difference" and len(ops) == 2:
                node = SubtractNode(
                    left=leaf_node_from_operand(ops[0], cik=cell_plan.cik),
                    right=leaf_node_from_operand(ops[1], cik=cell_plan.cik),
                    unit=unit,
                )
            else:
                node = leaf_node_from_operand(ops[0], cik=cell_plan.cik)
        flags = detect_period_comparability_flags(
            period_start=p_start,
            period_end=p_end,
            fiscal_period=f_period,
        )
        return ResolvedCell(
            cell_id=cid,
            issuer_query=cell_plan.issuer_query,
            cik=cell_plan.cik,
            ticker=issuer.ticker,
            company=issuer.title,
            metric_id=target_metric,
            fiscal_period=f_period,
            status="verified",
            value=val,
            display_value=format_kpi_value(target_metric, val, unit),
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

    if metric_id == "ttm_free_cash_flow":
        from src.runtime.concept_discovery import build_four_quarter_rolling_sum_cell, trailing_quarters
        from src.runtime.peer_grid import _discover_quarter_slots

        quarter, year = pspec.quarter, pspec.year
        if pspec.mode == "latest":
            slots = _discover_quarter_slots(periodic_filings, resolver, cutoff=cutoff, history_quarters=4)
            if slots:
                quarter, year, _ = slots[-1]
        if not quarter or not year or pspec.year_to_date:
            return ResolvedCell(cell_id=cell_plan.cell_id, issuer_query=issuer.ticker, cik=cell_plan.cik,
                                ticker=issuer.ticker, company=issuer.title, metric_id=metric_id,
                                fiscal_period=pspec.fiscal_period, status="missing", reason="multi_quarter_window_required")
        terms = []
        for q, fy in trailing_quarters(quarter, year):
            spec = LiveSecPeriodSpec(mode="explicit", quarter=q, year=fy, fiscal_period=f"{q} FY{fy}")
            term = evaluate_derived_metric(metric_id="free_cash_flow", cell_id=f"{cell_plan.cell_id}_{q}",
                issuer_query=issuer.ticker, cik=cell_plan.cik, ticker=issuer.ticker, company=issuer.title,
                requested_period=spec.fiscal_period,
                resolve_operand=lambda metric, prior, spec=spec: _build_base_cell(metric, spec, f"{q}_{metric}"))
            terms.append(term)
        return build_four_quarter_rolling_sum_cell(terms, metric_id=metric_id, cell_id=cell_plan.cell_id)

    if metric_id not in DERIVED_METRICS:
        return _build_base_cell(metric_id, pspec, cell_plan.cell_id)

    # Shared versioned formula registry & CalcNode evaluator (exact parity with Peer Grid!)
    def _resolve_operand(operand_metric: str, is_prior_year: bool) -> ResolvedCell:
        if not is_prior_year:
            return _build_base_cell(operand_metric, pspec, f"{cell_plan.cell_id}_{operand_metric}")
        if pspec.mode != "explicit" or pspec.year is None:
            return ResolvedCell(
                cell_id=f"{cell_plan.cell_id}_{operand_metric}_prior",
                issuer_query=cell_plan.issuer_query,
                cik=cell_plan.cik,
                ticker=issuer.ticker,
                company=issuer.title,
                metric_id=operand_metric,
                fiscal_period=pspec.fiscal_period,
                status="missing",
                reason="explicit_period_required_for_yoy",
            )
        prior_spec = LiveSecPeriodSpec(
            mode="explicit",
            fiscal_period=(
                f"{pspec.quarter} {'YTD ' if pspec.year_to_date else ''}FY{pspec.year - 1}"
                if pspec.quarter
                else f"FY{pspec.year - 1}"
            ),
            quarter=pspec.quarter,
            year=pspec.year - 1,
            year_to_date=pspec.year_to_date,
        )
        return _build_base_cell(operand_metric, prior_spec, f"{cell_plan.cell_id}_{operand_metric}_prior")

    return evaluate_derived_metric(
        metric_id=metric_id,
        cell_id=cell_plan.cell_id,
        issuer_query=cell_plan.issuer_query,
        cik=cell_plan.cik,
        ticker=issuer.ticker,
        company=issuer.title,
        requested_period=pspec.fiscal_period,
        resolve_operand=_resolve_operand,
    )

def execute_metric_plan(
    self,
    *,
    question: str,
    plan: LiveSecPlan,
    resolved_by_ticker: dict[str, IssuerMatch],
    cutoff: date,
    out_lang: str,
    started: float,
    emit: Callable[[ResearchProgress], None],
    pinned_accession: str | None = None,
    strategy_requested: bool = False,
) -> dict[str, Any]:
    from src.runtime.live_sec import PERIODIC_FORMS

    emit(ResearchProgress.CHECKING_SEC)
    force_revalidate = any(p.mode == "latest" for p in plan.periods)
    cache_events: list[dict[str, Any]] = []
    issuer_contexts: dict[str, dict[str, Any]] = {}
    checked_at_values: list[str] = []

    for ticker, issuer in resolved_by_ticker.items():
        try:
            sub_payload, sub_rec, hist_tables, _ = self._load_submissions(
                issuer.cik,
                start_date=plan.submission_start,
                force_revalidate=force_revalidate,
                knowledge_as_of=cutoff,
            )
            facts_payload, facts_rec = self._load_company_facts(
                issuer.cik,
                force_revalidate=force_revalidate,
            )
        except SecUnavailableWithCacheError as exc:
            cached_filing_date = None
            try:
                cached_sub = json.loads(exc.cached_path.read_text(encoding="utf-8"))
                dates = cached_sub.get("filings", {}).get("recent", {}).get("filingDate") or []
                if dates:
                    cached_filing_date = max(d for d in dates if d <= cutoff.isoformat())
            except Exception:
                pass
            return self._unavailable_result(
                question=question,
                cutoff=cutoff,
                last_checked_at=exc.cached_record.get("checked_at"),
                cached_filing_date=cached_filing_date,
                cached_note="SEC EDGAR could not be revalidated; cached filing figures are not asserted as current.",
                elapsed_ms=int((time.perf_counter() - started) * 1000),
                out_lang=out_lang,
                plan=plan.to_canonical_dict(),
            )
        except (EdgarClientError, Exception) as exc:
            return self._unavailable_result(
                question=question,
                cutoff=cutoff,
                last_checked_at=None,
                cached_note=f"SEC EDGAR is unavailable ({type(exc).__name__}).",
                elapsed_ms=int((time.perf_counter() - started) * 1000),
                out_lang=out_lang,
                plan=plan.to_canonical_dict(),
            )

        for rec in (sub_rec, facts_rec):
            cache_events.append(self.cache.last_event_for(str(rec.get("url") or "")))
            if rec.get("checked_at"):
                checked_at_values.append(str(rec["checked_at"]))

        periodic_filings = discover_filings(
            sub_payload,
            cik=issuer.cik,
            ticker=issuer.ticker,
            cutoff=cutoff,
            forms=PERIODIC_FORMS,
            first_filed=None,
            historical_tables=hist_tables,
        )
        if pinned_accession is not None:
            periodic_filings = [f for f in periodic_filings if f.accession_number == pinned_accession]
            if not periodic_filings:
                return self._abstain_result(
                    question=question, status="ABSTAIN", cutoff=cutoff, freshness_outcome="pin_outside_scope",
                    reason_codes=("pin_outside_scope",),
                    message_en="The selected SEC filing is unavailable for this issuer and cutoff.",
                    message_vi="H\u1ed3 s\u01a1 SEC kh\u00f4ng kh\u1edbp doanh nghi\u1ec7p ho\u1eb7c ng\u00e0y ch\u1ed1t.",
                    elapsed_ms=int((time.perf_counter() - started) * 1000), out_lang=out_lang,
                    plan=plan.to_canonical_dict(),
                )
            # Company Facts is issuer-wide. Bind facts before the resolver ever sees them.
            facts_payload = {**facts_payload, "facts": {
                taxonomy: {
                    concept: {**entry, "units": {
                        unit: [v for v in values if v.get("accn") == pinned_accession]
                        for unit, values in entry.get("units", {}).items()
                    }} for concept, entry in concepts.items()
                } for taxonomy, concepts in facts_payload.get("facts", {}).items()
            }}
        links = revision_links(periodic_filings)
        report_dates = {f.accession_number: f.report_date for f in periodic_filings if f.report_date}
        allowed_accessions = frozenset(f.accession_number for f in periodic_filings)
        resolver = CompanyFactsResolver(
            facts_payload,
            expected_cik=issuer.cik,
            report_dates=report_dates,
        )
        issuer_contexts[ticker] = {
            "issuer": issuer,
            "sub_rec": sub_rec,
            "facts_rec": facts_rec,
            "periodic_filings": periodic_filings,
            "links": links,
            "allowed_accessions": allowed_accessions,
            "resolver": resolver,
            "acquired_filings": {},
        }

    emit(ResearchProgress.SEARCHING_STRUCTURED_FACTS)
    resolved_cells: list[ResolvedCell] = []
    for cell_plan in plan.required_cells:
        if cell_plan.entity_status != "resolved" or cell_plan.ticker not in issuer_contexts:
            resolved_cells.append(
                ResolvedCell(
                    cell_id=cell_plan.cell_id,
                    issuer_query=cell_plan.issuer_query,
                    cik=cell_plan.cik,
                    ticker=cell_plan.ticker,
                    company=cell_plan.company,
                    metric_id=cell_plan.metric_id,
                    fiscal_period=cell_plan.period.fiscal_period,
                    status="missing",
                    reason=cell_plan.entity_reason or "missing_peer",
                )
            )
            continue

        ctx = issuer_contexts[cell_plan.ticker]
        if not ctx["periodic_filings"]:
            resolved_cells.append(
                ResolvedCell(
                    cell_id=cell_plan.cell_id,
                    issuer_query=cell_plan.issuer_query,
                    cik=cell_plan.cik,
                    ticker=ctx["issuer"].ticker,
                    company=ctx["issuer"].title,
                    metric_id=cell_plan.metric_id,
                    fiscal_period=cell_plan.period.fiscal_period,
                    status="missing",
                    reason="no_filing_on_or_before_cutoff",
                )
            )
            continue

        try:
            cell = self._resolve_cell_plan(
                cell_plan=cell_plan,
                issuer=ctx["issuer"],
                resolver=ctx["resolver"],
                periodic_filings=ctx["periodic_filings"],
                allowed_accessions=ctx["allowed_accessions"],
                amendment_links=ctx["links"],
                cutoff=cutoff,
                cache_events=cache_events,
                acquired_filings=ctx["acquired_filings"],
                emit=emit,
            )
        except Exception as exc:
            return self._unavailable_result(
                question=question,
                cutoff=cutoff,
                last_checked_at=max(checked_at_values) if checked_at_values else None,
                cached_note=f"Could not acquire official filing HTML ({type(exc).__name__}).",
                elapsed_ms=int((time.perf_counter() - started) * 1000),
                out_lang=out_lang,
                plan=plan.to_canonical_dict(),
            )
        if pinned_accession is not None and cell.status == "verified" and (
            not cell.operands or any(op.accession != pinned_accession for op in cell.operands)
        ):
            return self._abstain_result(
                question=question, status="ABSTAIN", cutoff=cutoff, freshness_outcome="unbound_operand",
                reason_codes=("unbound_operand",), message_en="An input cannot be traced to the pinned filing.",
                message_vi="Kh\u00f4ng truy \u0111\u01b0\u1ee3c d\u1eef li\u1ec7u v\u1ec1 h\u1ed3 s\u01a1 \u0111\u00e3 ghim.",
                elapsed_ms=int((time.perf_counter() - started) * 1000), out_lang=out_lang,
                plan=plan.to_canonical_dict(),
            )
        resolved_cells.append(cell)

    if plan.aggregation == "cagr":
        from src.runtime.concept_discovery import build_cagr_cell
        first, last = sorted(resolved_cells, key=lambda c: c.fiscal_period or "")
        resolved_cells = [build_cagr_cell(first, last)]
    if plan.aggregation == "mean_of_ratios":
        from src.runtime.concept_discovery import build_mean_ratio_cell

        resolved_cells = [
            build_mean_ratio_cell([c for c in resolved_cells if c.issuer_query == entity],
                                  metric_id=plan.metrics[0], cell_id=f"mean_{idx}")
            for idx, entity in enumerate(plan.entities, 1)
        ]

    checked_at = max(checked_at_values) if checked_at_values else datetime.now(UTC).isoformat()

    # Publish immutable snapshots for issuers whose filings were acquired.
    last_snapshot_id: str | None = None
    for ctx in issuer_contexts.values():
        if not ctx["acquired_filings"]:
            continue
        filings_manifest = [
            {
                "accession": acq["meta"].accession_number,
                "form": acq["meta"].form_type,
                "filing_date": acq["meta"].filing_date,
                "report_date": acq["meta"].report_date,
                "document": acq["meta"].primary_document,
                "official_url": acq["official_url"],
                "content_sha256": acq["doc_rec"]["sha256"],
                "amendment_relationship": acq["amendment_info"],
            }
            for acq in ctx["acquired_filings"].values()
        ]
        snap = self.publish_snapshot(
            issuer=ctx["issuer"],
            knowledge_as_of=cutoff,
            checked_at=checked_at,
            filings=filings_manifest,
            company_facts_record={k: v for k, v in ctx["facts_rec"].items() if k not in {"cache_event", "network_fetched"}},
            submissions_record={k: v for k, v in ctx["sub_rec"].items() if k not in {"cache_event", "network_fetched"}},
        )
        last_snapshot_id = snap["snapshot_id"]

    # Deduplicate bound operands into deterministic numbered sources.
    sources: list[dict[str, Any]] = []
    source_id_map: dict[tuple[str, str, str], str] = {}
    for cell in resolved_cells:
        if cell.ticker not in issuer_contexts:
            continue
        issuer = issuer_contexts[cell.ticker]["issuer"]
        for op in cell.operands:
            key = (op.accession, op.metric_id, f"{op.period_start}..{op.period_end}")
            if key in source_id_map:
                continue
            cit_num = len(sources) + 1
            sid = f"live_xbrl_{cit_num}"
            source_id_map[key] = sid
            sources.append(op.to_source_dict(source_id=sid, citation=cit_num, issuer=issuer, checked_at=checked_at))

    cell_dicts = [c.to_dict(source_id_map=source_id_map) for c in resolved_cells]
    cross_flags, ranking_suppressed = cross_entity_comparability_flags(resolved_cells)

    # Question-level verification gate: VERIFIED only when ALL required cells and entities are verified.
    all_verified = bool(resolved_cells) and all(c.status == "verified" for c in resolved_cells) and not plan.unresolved_entities
    if "currency_mismatch" in cross_flags:
        all_verified = False

    emit(ResearchProgress.CHECKING_CLAIMS)
    calculations: list[dict[str, Any]] = []
    for idx, cell in enumerate(resolved_cells, start=1):
        if cell.status == "verified" and cell.derived and cell.formula_expression:
            calculations.append({
                "id": f"calc_live_{idx}",
                "operation": cell.derivation_method or "derived",
                "formula": cell.formula_expression,
                "result": str(cell.value),
                "unit": cell.unit,
                "period": cell.fiscal_period,
                "status": "VERIFIED",
                "rounding": "decimal_context" if cell.derivation_method == "cagr" else "exact_decimal",
                "inputs": [
                    {
                        "value": str(op.value),
                        "source_id": source_id_map.get((op.accession, op.metric_id, f"{op.period_start}..{op.period_end}")),
                    }
                    for op in cell.operands
                ],
            })

    freshness_label = self._summarize_freshness(cache_events)
    wall_ms = int((time.perf_counter() - started) * 1000)
    telemetry = {
        "wall_time_ms": wall_ms,
        "checked_at": checked_at,
        "freshness_label": freshness_label,
        "network_checks": [e for e in cache_events if e.get("network_fetched")],
        "cache_events": cache_events,
        "retrieval_calls": 0,
        "tool_calls": max(1, len(cache_events)),
        "llm_calls": 0,
    }

    if not all_verified:
        reasons = tuple(
            dict.fromkeys(
                [c.reason for c in resolved_cells if c.status != "verified" and c.reason]
                + (["currency_mismatch"] if "currency_mismatch" in cross_flags else [])
            )
        ) or ("required_operands_incomplete",)
        if pinned_accession and any(reason.startswith("original_period") for reason in reasons):
            return self._abstain_result(
                question=question, status="ABSTAIN", cutoff=cutoff, freshness_outcome="pinned_period_unbound",
                reason_codes=("pinned_period_unbound", *reasons),
                message_en="The pinned filing alone does not establish the original period. Pin the original report or clear the pin.",
                message_vi="H\u1ed3 s\u01a1 \u0111\u00e3 ghim ch\u01b0a x\u00e1c nh\u1eadn \u0111\u01b0\u1ee3c k\u1ef3 g\u1ed1c. H\u00e3y ghim b\u00e1o c\u00e1o g\u1ed1c ho\u1eb7c b\u1ecf ghim.",
                elapsed_ms=int((time.perf_counter() - started) * 1000), out_lang=out_lang,
                plan=plan.to_canonical_dict(),
            )
        verified_count = sum(1 for c in resolved_cells if c.status == "verified")
        missing_parts = [
            f"{c.company or c.issuer_query} {c.metric_id} ({c.fiscal_period or 'unspecified'}): {c.reason}"
            for c in resolved_cells
            if c.status != "verified"
        ]
        msg_en = (
            f"Withheld comparative/question release ({verified_count}/{len(resolved_cells)} cells verified). "
            f"Unresolved cells: {'; '.join(missing_parts)}."
        )
        msg_vi = (
            f"Tạm dừng phát hành câu trả lời ({verified_count}/{len(resolved_cells)} ô đã xác minh). "
            f"Các ô chưa đủ điều kiện: {'; '.join(missing_parts)}."
        )
        if "currency_mismatch" in reasons and plan.requested_currency:
            msg_vi = f"Không xác minh được số liệu báo cáo trực tiếp bằng {plan.requested_currency} cho kỳ yêu cầu. Hệ thống không tự quy đổi tiền tệ."
            msg_en = f"No amount reported directly in {plan.requested_currency} could be verified for the requested period. No conversion was applied."
        answer_text = msg_vi if out_lang == "vi" else msg_en
        fp = compute_evidence_fingerprint(
            status="ABSTAIN",
            plan=plan.to_canonical_dict(),
            answer=answer_text,
            cells=cell_dicts,
            sources=sources,
            knowledge_as_of=cutoff.isoformat(),
            policy="live_sec_xbrl",
            revision_policy=plan.reporting_basis,
        )
        emit(ResearchProgress.CLAIM_CHECKS_COMPLETE)
        emit(ResearchProgress.FINALIZING_ANSWER)
        return {
            "status": "ABSTAIN",
            "route": "live_sec_xbrl",
            "source_mode": "live_sec",
            "knowledge_as_of": cutoff.isoformat(),
            "freshness_outcome": reasons[0] if reasons[0] in {"no_filing_on_or_before_cutoff", "ambiguous_amendment"} else freshness_label,
            "checked_at": checked_at,
            "selected_accession": sources[0]["accession"] if len(sources) == 1 else None,
            "original_accession": sources[0].get("original_accession") if len(sources) == 1 else None,
            "source_sha256": sources[0]["content_sha256"] if len(sources) == 1 else None,
            "snapshot_id": last_snapshot_id,
            "source_capability": "live_sec_edgar",
            "plan": plan.to_canonical_dict(),
            "plan_sha256": plan.plan_sha256(),
            "cells": cell_dicts,
            "comparability_flags": list(cross_flags),
            "ranking_suppressed": ranking_suppressed,
            "evidence_fingerprint": fp,
            "telemetry": telemetry,
            "answer": answer_text,
            "sources": sources,
            "coverage": [
                {
                    "id": c["cell_id"],
                    "company": c["company"] or c["issuer_query"],
                    "metric": METRIC_LABELS.get(c["metric_id"], (c["metric_id"], c["metric_id"]))[0],
                    "period": c["fiscal_period"],
                    "status": "found" if c["status"] == "verified" else "missing",
                    "reason": c["reason"],
                    "source_ids": c["source_ids"],
                }
                for c in cell_dicts
            ],
            "coverage_sufficient": False,
            "coverage_issues": reasons,
            "calculations": calculations,
            "verification": {
                "disposition": "ABSTAIN",
                "reason_codes": reasons,
                "claims": [],
            },
            "attempts": [{
                "stage": "Live SEC EDGAR",
                "status": "abstained",
                "searches": len(issuer_contexts),
                "tools": telemetry["tool_calls"],
                "candidates": sum(len(ctx["periodic_filings"]) for ctx in issuer_contexts.values()),
                "issues": list(reasons),
            }],
            "scopes": [],
            "usage": {
                "retrieval_calls": 0,
                "tool_calls": telemetry["tool_calls"],
                "llm_calls": 0,
                "wall_time_ms": wall_ms,
            },
        }

    # All required cells verified -> render single-cell or multi-cell verified answer.
    answer_text = self._render_verified_cells_answer(
        resolved_cells=resolved_cells,
        plan=plan,
        source_id_map=source_id_map,
        sources=sources,
        cross_flags=cross_flags,
        ranking_suppressed=ranking_suppressed,
        out_lang=out_lang,
    )
    release = "PARTIAL" if strategy_requested else "VERIFIED"
    gaps = ("strategy_evidence_missing",) if strategy_requested else ()
    if strategy_requested:
        answer_text += ("\nCác số liệu cho thấy mức chi tiêu. Chưa đủ bằng chứng để kết luận về chiến lược của ban lãnh đạo."
                        if out_lang == "vi" else
                        "\nThe figures quantify spending. They do not establish management's strategy.")
    fp = compute_evidence_fingerprint(
        status=release,
        plan=plan.to_canonical_dict(),
        answer=answer_text,
        cells=cell_dicts,
        sources=sources,
        knowledge_as_of=cutoff.isoformat(),
        policy="live_sec_xbrl",
        revision_policy=plan.reporting_basis,
    )

    primary_source = sources[0] if sources else None
    emit(ResearchProgress.CLAIM_CHECKS_COMPLETE)
    emit(ResearchProgress.FINALIZING_ANSWER)
    return {
        "status": release,
        "route": "live_sec_xbrl",
        "source_mode": "live_sec",
        "knowledge_as_of": cutoff.isoformat(),
        "freshness_outcome": freshness_label,
        "checked_at": checked_at,
        "selected_accession": primary_source["accession"] if primary_source else None,
        "original_accession": primary_source.get("original_accession") if primary_source else None,
        "source_sha256": primary_source["content_sha256"] if primary_source else None,
        "snapshot_id": last_snapshot_id,
        "source_capability": "live_sec_edgar",
        "plan": plan.to_canonical_dict(),
        "plan_sha256": plan.plan_sha256(),
        "cells": cell_dicts,
        "comparability_flags": list(cross_flags),
        "ranking_suppressed": ranking_suppressed,
        "evidence_fingerprint": fp,
        "telemetry": telemetry,
        "answer": answer_text,
        "sources": sources,
        "coverage": [
            {
                "id": c["cell_id"],
                "company": c["company"] or c["issuer_query"],
                "metric": METRIC_LABELS.get(c["metric_id"], (c["metric_id"], c["metric_id"]))[0],
                "period": c["fiscal_period"],
                "status": "found",
                "reason": None,
                "source_ids": c["source_ids"],
            }
            for c in cell_dicts
        ],
        "coverage_sufficient": not strategy_requested,
        "coverage_issues": gaps,
        "calculations": calculations,
        "verification": {
            "disposition": release,
            "reason_codes": gaps or ("all_claims_supported", "numeric_claim_matches_cited_fact"),
            "claims": [{
                "id": f"claim_live_{i}",
                "statement": answer_text if len(cell_dicts) == 1 and not strategy_requested else f"{c['company']} {c['metric_id']} ({c['fiscal_period']}): {c['display_value']}",
                "status": "SUPPORTED",
                "type": "calculated" if c["derived"] else "numeric",
                "citation_status": "VALID",
                "source_ids": c["source_ids"],
                "requirement_ids": [c["cell_id"]],
                "calculation_id": f"calc_live_{i}" if c["derived"] and resolved_cells[i - 1].formula_expression else None,
                "reason_codes": ("numeric_claim_matches_cited_fact",),
            } for i, c in enumerate(cell_dicts, start=1)],
        },
        "attempts": [{
            "stage": "Live SEC EDGAR",
            "status": "succeeded",
            "searches": len(issuer_contexts),
            "tools": telemetry["tool_calls"],
            "candidates": sum(len(ctx["periodic_filings"]) for ctx in issuer_contexts.values()),
            "issues": [],
        }],
        "scopes": [
            {
                "company": c["company"] or c["issuer_query"],
                "metric": METRIC_LABELS.get(c["metric_id"], (c["metric_id"], c["metric_id"]))[0],
                "period": c["fiscal_period"],
                "availability": "live_sec",
                "documents": len(c["operand_accessions"]),
            }
            for c in cell_dicts
        ],
        "usage": {
            "retrieval_calls": 0,
            "tool_calls": telemetry["tool_calls"],
            "llm_calls": 0,
            "wall_time_ms": wall_ms,
        },
    }

def render_verified_cells_answer(
    self,
    *,
    resolved_cells: list[ResolvedCell],
    plan: LiveSecPlan,
    source_id_map: dict[tuple[str, str, str], str],
    sources: list[dict[str, Any]],
    cross_flags: tuple[str, ...],
    ranking_suppressed: bool,
    out_lang: str,
) -> str:
    from src.runtime.live_sec import (
        _format_english_date,
        _format_usd_human,
        _format_vietnamese_date,
    )

    cit_by_sid = {s["id"]: s["citation"] for s in sources}

    def _cits(cell: ResolvedCell) -> str:
        nums: list[int] = []
        for op in cell.operands:
            sid = source_id_map.get((op.accession, op.metric_id, f"{op.period_start}..{op.period_end}"))
            if sid and sid in cit_by_sid and cit_by_sid[sid] not in nums:
                nums.append(cit_by_sid[sid])
        return " ".join(f"[Source {n}]" for n in nums)

    # Single-cell latest or explicit lookup preserves natural EN/VI phrasing.
    if len(resolved_cells) == 1:
        cell = resolved_cells[0]
        label_en, label_vi = METRIC_LABELS.get(cell.metric_id, (cell.metric_id, cell.metric_id))
        if cell.derivation_method == "cagr":
            label = label_vi if out_lang == "vi" else label_en
            return f"{cell.company} · CAGR {label} ({cell.fiscal_period}) = {cell.display_value} {_cits(cell)}"
        op = cell.operands[0]
        amend_note_en = ""
        amend_note_vi = ""
        if cell.revision_info and cell.revision_info.get("revision_kind") == str(RevisionKind.AMENDMENT) and cell.revision_info.get("original_accession") != op.accession:
            orig_val = _format_usd_human(Decimal(str(cell.revision_info["original_value"])))
            amend_note_en = (
                f" This {op.form} amended original accession {cell.revision_info['original_accession']}"
                f" (originally {orig_val})."
            )
            amend_note_vi = (
                f" Báo cáo {op.form} này sửa đổi hồ sơ gốc {cell.revision_info['original_accession']}"
                f" (giá trị ban đầu {orig_val})."
            )
        is_latest = plan.periods[0].mode == "latest"
        if out_lang == "vi":
            if is_latest and cell.period_end:
                return (
                    f"{label_vi.capitalize()} mới nhất được báo cáo của {cell.company} tính đến "
                    f"{_format_vietnamese_date(cell.period_end)} là {cell.display_value} "
                    f"(theo Form {op.form} nộp ngày {op.filing_date}, "
                    f"mã hồ sơ {op.accession}).{amend_note_vi} {_cits(cell)}"
                )
            span_txt = f"{cell.period_start} đến {cell.period_end}" if cell.period_start else str(cell.period_end)
            return (
                f"{label_vi.capitalize()} của {cell.company} cho kỳ {cell.fiscal_period} ({span_txt}) là "
                f"{cell.display_value} (theo Form {op.form} nộp ngày {op.filing_date}, "
                f"mã hồ sơ {op.accession}).{amend_note_vi} {_cits(cell)}"
            )
        if is_latest and cell.period_end:
            return (
                f"{cell.company}'s latest reported {label_en} as of {_format_english_date(cell.period_end)} "
                f"was {cell.display_value}, reported in Form {op.form} filed on {op.filing_date} "
                f"(accession {op.accession}).{amend_note_en} {_cits(cell)}"
            )
        span_txt = f"{cell.period_start} to {cell.period_end}, {cell.duration_days}d" if cell.period_start else f"as of {cell.period_end}"
        derived_note = " (derived from consecutive YTD filings)" if cell.derived and cell.derivation_method == "ytd_difference" else ""
        return (
            f"{cell.company}'s {label_en} for {cell.fiscal_period} ({span_txt}) was {cell.display_value}{derived_note}, "
            f"per Form {op.form} filed on {op.filing_date} (accession {op.accession}).{amend_note_en} {_cits(cell)}"
        )

    # Multi-cell / multi-issuer comparison: explicit fiscal dates per issuer + comparability notice.
    lines: list[str] = []
    for cell in resolved_cells:
        label_en, label_vi = METRIC_LABELS.get(cell.metric_id, (cell.metric_id, cell.metric_id))
        label = label_vi if out_lang == "vi" else label_en
        span = (
            f"{cell.period_start} to {cell.period_end}, {cell.duration_days}d"
            if cell.period_start
            else f"as of {cell.period_end}"
        )
        tag = " [derived]" if cell.derived else ""
        lines.append(
            f"- {cell.company} ({cell.ticker}) — {label} ({cell.fiscal_period}, {span}): "
            f"{cell.display_value}{tag} {_cits(cell)}"
        )
    if ranking_suppressed and cross_flags:
        note = (
            f"Comparability note: {', '.join(cross_flags)} detected; peer figures are shown side-by-side without ranking."
            if out_lang != "vi"
            else f"Lưu ý khả năng so sánh: phát hiện {', '.join(cross_flags)}; số liệu được trình bày song song không xếp hạng."
        )
        lines.append(note)
    return "\n".join(lines)
