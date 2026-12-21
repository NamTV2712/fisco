"""Segment, geographic, business-line, and comparative income operation handlers for Financial Operation Engine."""

from __future__ import annotations

import re
from decimal import Decimal, ROUND_HALF_UP
from typing import TYPE_CHECKING, Literal

from src.retrieval.financial_cell_index import FinancialCell

if TYPE_CHECKING:
    from src.runtime.financial_operation_engine import _OpExecContext, OperationExecutionResult

def execute_segment_and_comparative_op(ctx: _OpExecContext) -> OperationExecutionResult | None:
    from src.runtime.financial_operation_engine import (
        CalculationNode,
        NarrativeEvidenceRecord,
        OperationExecutionResult,
        _node_id,
        _pick_cell,
        format_decimal_output,
    )
    op = ctx.op
    plan = ctx.plan
    index = ctx.index
    docs = ctx.docs
    target_period = ctx.target_period
    cells = ctx.cells
    nodes = ctx.nodes
    missing = ctx.missing
    _add_cell = ctx.add_cell
    _finalize = ctx.finalize

    if op in {"segment_revenue_growth", "domestic_category_revenue", "business_line_max_income",
              "business_line_min_revenue", "quarterly_earnings_margin_change"}:
        from src.retrieval.comparative_tables import comparative_cells, domestic_category_comp_sales
        from src.runtime.segment_comparison import (
            DimensionCell,
            clarify_best_category_interpretations,
            classify_dimension_kind,
            compute_segment_growth_ranking,
            rank_dimension_candidates,
        )

        block = comparative_cells(index, docs, plan)
        if not block:
            return OperationExecutionResult(operation=op, succeeded=False, failure_reasons=("missing_comparative_block",))
        ctx.comparative_block = block
        if op != "quarterly_earnings_margin_change":
            if op == "segment_revenue_growth":
                cells.extend(block)
                prior_period, current_period = sorted(plan.periods)
                dimensions = [DimensionCell(label=c.dimension or c.row_label, dimension_kind="business_line",
                              value=c.base_amount, period=c.fiscal_period, metric=c.canonical_metric,
                              scale="units", document_id=c.document_id, page_1based=c.page_1based)
                              for c in cells]
                ranking = compute_segment_growth_ranking(dimensions, dimensions, current_period=current_period,
                    prior_period=prior_period, metric="revenue", exclude_labels=plan.exclusions)
                if not ranking.succeeded or ranking.winning_value is None or len(ranking.excluded_candidates) != len(plan.exclusions):
                    return OperationExecutionResult(operation=op, succeeded=False, failure_reasons=("incomplete_universe",))
                value = ranking.winning_value
                explanation = "Highest proportional sales growth: " + ", ".join(ranking.winners) + ". "
                if ranking.excluded_candidates:
                    explanation += "Excluded " + ", ".join(ranking.excluded_candidates) + ". "
                explanation += "Comparable growth rates: " + ", ".join(
                    f"{name} {rate:.2f}%" for name,rate,_ in ranking.ordered_candidates) + "."
                formula = "maximum of (current sales - prior sales) / prior sales * 100 across eligible segments"
                unit = "%"
                node = CalculationNode(node_id=_node_id(op,target_period,1),operation=op,
                    formula=formula,depends_on_cells=tuple(c.cell_id for c in cells),value=value,unit=unit,
                    period=" to ".join(plan.periods))
                nodes.append(node)
                res = _finalize(
                    node,
                    format_kind=plan.presentation.format_kind,
                    winner=ranking.winners[0],
                    ties=ranking.winners if len(ranking.winners) > 1 else (),
                    interpretation=explanation,
                    default_scale="millions",
                )
                return res
            else:
                minimum = op == "business_line_min_revenue"
                low_q = plan.normalized_question.casefold()
                _DimKind = Literal[
                    "business_line",
                    "corporate_central",
                    "geography",
                    "product_category",
                    "consolidated_total",
                    "elimination_reconciliation",
                ]
                allowed_kinds: frozenset[_DimKind]
                if op == "domestic_category_revenue":
                    allowed_kinds = frozenset({"product_category", "business_line"})
                elif re.search(r"\breconcil(?:ing|iation)\b", low_q):
                    allowed_kinds = frozenset({"elimination_reconciliation"})
                elif re.search(
                    r"\b(?:operating\s+segments?\s+only|reportable\s+business\s+lines?\s+only|major\s+operating|excluding\s+corporate)\b",
                    low_q,
                ):
                    allowed_kinds = frozenset({"business_line"})
                else:
                    allowed_kinds = frozenset({"business_line", "corporate_central"})

                dim_cells: list[DimensionCell] = []
                excluded_non_segment: list[str] = []
                eligible_source_cells: list[FinancialCell] = []
                for c in block:
                    dkind = (
                        "product_category"
                        if op == "domestic_category_revenue"
                        else (c.dimension_kind or classify_dimension_kind(c.dimension or c.row_label))
                    )
                    if dkind in allowed_kinds:
                        eligible_source_cells.append(c)
                    elif dkind == "elimination_reconciliation":
                        excluded_non_segment.append(c.dimension or c.row_label)
                    dim_cells.append(
                        DimensionCell(
                            label=c.dimension or c.row_label,
                            dimension_kind=dkind,
                            value=c.base_amount,
                            period=c.fiscal_period,
                            basis="quarter" if c.fiscal_period.startswith("Q") else "annual",
                            metric=c.canonical_metric,
                            currency=c.currency,
                            scale=c.scale,
                            document_id=c.document_id,
                            page_1based=c.page_1based,
                            source_id=c.cell_id,
                        )
                    )
                target_metric = "net_income" if op.endswith("income") else "revenue"
                ranking = rank_dimension_candidates(
                    dim_cells,
                    target_period=target_period or block[0].fiscal_period,
                    target_metric=target_metric,
                    allowed_kinds=allowed_kinds,
                    exclude_labels=plan.exclusions,
                    direction="min" if minimum else "max",
                )
                if not ranking.succeeded or ranking.winning_value is None:
                    return OperationExecutionResult(
                        operation=op,
                        succeeded=False,
                        failure_reasons=ranking.failure_reasons or ("ambiguous_members",),
                    )
                if op == "domestic_category_revenue":
                    comp_mix_cells, comp_driver_ev = domestic_category_comp_sales(index, docs, plan)
                    narr_evs: tuple[NarrativeEvidenceRecord, ...] = ()
                    if comp_driver_ev is not None:
                        narr_evs = (
                            NarrativeEvidenceRecord(
                                document_id=comp_driver_ev.document_id,
                                pdf_sha256=comp_driver_ev.pdf_sha256,
                                page_0based=comp_driver_ev.page_0based,
                                page_1based=comp_driver_ev.page_1based,
                                raw_span=comp_driver_ev.raw_span,
                                normalized_span=comp_driver_ev.normalized_span,
                                verbatim_quote=comp_driver_ev.verbatim_quote,
                                evidence_role=comp_driver_ev.evidence_role,
                                fiscal_period=comp_driver_ev.fiscal_period,
                                entity_scope=comp_driver_ev.entity_scope,
                                financial_basis=comp_driver_ev.financial_basis,
                                statement=f'Management explanation for comparable-sales driver: "{comp_driver_ev.verbatim_quote}"',
                            ),
                        )
                    all_dim_cells = list(dim_cells)
                    comp_only_cells = [c for c in comp_mix_cells if c.canonical_metric == "comp_sales_growth"]
                    for cc in comp_mix_cells:
                        all_dim_cells.append(
                            DimensionCell(
                                label=cc.dimension or cc.row_label,
                                dimension_kind="product_category",
                                value=cc.decimal_value,
                                period=cc.fiscal_period,
                                basis="quarter" if cc.fiscal_period.startswith("Q") else "annual",
                                metric="revenue",
                                measure=cc.canonical_metric,
                                currency="%",
                                scale="percent",
                                document_id=cc.document_id,
                                page_1based=cc.page_1based,
                                source_id=cc.cell_id,
                            )
                        )
                    interps = clarify_best_category_interpretations(
                        all_dim_cells,
                        target_period=target_period or block[0].fiscal_period,
                        target_metric="revenue",
                    )
                    comp_rank = interps.get("comp_sales_growth")
                    if comp_rank and comp_rank.succeeded and comp_rank.winning_value is not None:
                        comp_winners = ", ".join(comp_rank.winners)
                        comp_val_str = f"{comp_rank.winning_value:+.1f}%" if comp_rank.winning_value > 0 else f"{comp_rank.winning_value:.1f}%"
                        if plan.requested_measure == "comp_sales_growth":
                            cells.extend(comp_only_cells)
                            comp_node = CalculationNode(
                                node_id=_node_id("comp_sales_growth_ranking", target_period, 1),
                                operation="comp_sales_growth_ranking",
                                formula="max(" + ", ".join(f"{nm}={val}%" for nm, val, _ in comp_rank.ordered_candidates) + ")",
                                depends_on_cells=tuple(c.cell_id for c in comp_only_cells),
                                value=comp_rank.winning_value,
                                unit="%",
                                period=" to ".join(plan.periods),
                            )
                            nodes.append(comp_node)
                            expl = f"{comp_winners} achieved the strongest domestic comparable-sales growth at {comp_val_str}."
                            res = _finalize(
                                comp_node,
                                format_kind="percent",
                                winner=comp_rank.winners[0],
                                ties=comp_rank.winners if len(comp_rank.winners) > 1 else (),
                                interpretation=expl,
                                narrative_evidence=narr_evs,
                            )
                            return res
                        if plan.requested_measure == "ambiguous_top_line" and comp_rank.winners != ranking.winners:
                            cells.extend(eligible_source_cells)
                            cells.extend(comp_only_cells)
                            rev_node = CalculationNode(
                                node_id=_node_id(op, target_period, 1),
                                operation=op,
                                formula="max(" + ", ".join(f"{nm}={val}" for nm, val, _ in ranking.ordered_candidates) + ")",
                                depends_on_cells=tuple(c.cell_id for c in eligible_source_cells),
                                value=ranking.winning_value,
                                unit=cells[0].currency,
                                period=" to ".join(plan.periods),
                            )
                            comp_node = CalculationNode(
                                node_id=_node_id("comp_sales_growth_ranking", target_period, 2),
                                operation="comp_sales_growth_ranking",
                                formula="max(" + ", ".join(f"{nm}={val}%" for nm, val, _ in comp_rank.ordered_candidates) + ")",
                                depends_on_cells=tuple(c.cell_id for c in comp_only_cells),
                                value=comp_rank.winning_value,
                                unit="%",
                                period=" to ".join(plan.periods),
                            )
                            nodes.extend([comp_node, rev_node])
                            rev_fmt = format_decimal_output(
                                ranking.winning_value,
                                format_kind="amount",
                                presentation=plan.presentation,
                                currency=cells[0].currency,
                                default_scale=cells[0].scale,
                            )
                            rev_winners = ", ".join(ranking.winners)
                            expl = (
                                f"Top-line performance has two distinct filing-backed interpretations for {target_period}: "
                                f"(1) By absolute domestic revenue, {rev_winners} ranked highest at {rev_fmt}; "
                                f"(2) By domestic comparable-sales growth, {comp_winners} performed best at {comp_val_str}."
                            )
                            res = _finalize(
                                rev_node,
                                format_kind=plan.presentation.format_kind,
                                winner=rev_winners,
                                ties=ranking.winners if len(ranking.winners) > 1 else (),
                                interpretation=expl,
                                methodology="Evaluated both absolute product-category revenue and comparable-sales growth because 'best performing (by top line)' is ambiguous between revenue level and top-line growth.",
                                narrative_evidence=narr_evs,
                                alternative_interpretations=(
                                    f"By comparable-sales growth: {comp_winners} ({comp_val_str}).",
                                ),
                                currency=cells[0].currency,
                                default_scale=cells[0].scale,
                            )
                            return res
                cells.extend(eligible_source_cells)
                value = ranking.winning_value
                winners_str = ", ".join(ranking.winners)
                rank_word = "lowest" if minimum else "highest"
                scale = cells[0].scale if cells else "millions"
                currency = cells[0].currency if cells else "USD"
                fmt_winner_val = format_decimal_output(
                    value,
                    format_kind="amount",
                    presentation=plan.presentation,
                    currency=currency,
                    default_scale=scale,
                )
                if op == "domestic_category_revenue":
                    scope = "domestic product categories by absolute revenue"
                elif allowed_kinds == frozenset({"business_line"}):
                    scope = "reportable operating business lines (excluding Corporate)"
                elif allowed_kinds == frozenset({"elimination_reconciliation"}):
                    scope = "reconciling items"
                elif ranking.corporate_included:
                    scope = "all identified business segments (including the separate Corporate segment)"
                else:
                    scope = "identified business segments"
                explanation = f"{winners_str} ranked {rank_word} ({fmt_winner_val}) among {scope}."
                if ranking.corporate_included and any(
                    k == "corporate_central" and nm in ranking.winners
                    for nm, _, k in ranking.ordered_candidates
                ):
                    op_only = [item for item in ranking.ordered_candidates if item[2] != "corporate_central"]
                    if op_only:
                        op_fmt = format_decimal_output(
                            op_only[0][1],
                            format_kind="amount",
                            presentation=plan.presentation,
                            currency=currency,
                            default_scale=scale,
                        )
                        explanation += (
                            f" Among major operating business lines alone (excluding Corporate), "
                            f"{op_only[0][0]} ranked {rank_word} at {op_fmt}."
                        )
                if excluded_non_segment:
                    explanation += (
                        " Non-segment adjustments excluded from segment ranking: "
                        + ", ".join(excluded_non_segment)
                        + "."
                    )
                formula = ("min" if minimum else "max") + "(" + ", ".join(
                    f"{nm}={val}" for nm, val, _ in ranking.ordered_candidates
                ) + ")"
                node = CalculationNode(
                    node_id=_node_id(op, target_period, 1),
                    operation=op,
                    formula=formula,
                    depends_on_cells=tuple(c.cell_id for c in cells),
                    value=value,
                    unit=currency,
                    period=" to ".join(plan.periods),
                )
                nodes.append(node)
                res = _finalize(
                    node,
                    format_kind=plan.presentation.format_kind,
                    winner=ranking.winners[0],
                    ties=ranking.winners if len(ranking.winners) > 1 else (),
                    interpretation=explanation,
                    currency=currency,
                    default_scale=scale,
                )
                return res

    if op == "operating_income_growth":
        if len(plan.periods) != 2 or not all(re.fullmatch(r"FY\d{4}", p) for p in plan.periods):
            return OperationExecutionResult(operation=op, succeeded=False, failure_reasons=("annual_pair_required",))
        for period in sorted(plan.periods):
            hit = _pick_cell(index, "operating_income", period, docs, family="income_statement")
            if hit is None:
                return OperationExecutionResult(operation=op, succeeded=False, failure_reasons=("missing_operating_income",))
            cells.append(hit)
        prior, current = (c.base_amount for c in cells)
        if prior <= 0:
            return OperationExecutionResult(operation=op, succeeded=False, failure_reasons=("nonpositive_growth_base",))
        node = CalculationNode(node_id=_node_id(op, cells[-1].fiscal_period, 1), operation=op,
            formula=f"({current} - {prior}) / {prior} * 100",
            depends_on_cells=tuple(c.cell_id for c in cells), value=(current - prior) / prior * 100,
            unit="%", period=" to ".join(c.fiscal_period for c in cells))
        nodes.append(node)
        return _finalize(node, format_kind="percent")
    return None
