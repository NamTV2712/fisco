"""Operation-family rule compilers extracted from `financial_question_plan._compile_operation`."""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import TYPE_CHECKING

from src.decision.capability_registry import CapabilityDecision
from src.decision.models import QuestionRequirements

if TYPE_CHECKING:
    from src.decision.financial_question_plan import (
        ConditionalRequirement,
        FormatKind,
        OperationCategory,
        PlanInputSlot,
        PlanOutputObligation,
        _CompiledOp,
    )


@dataclass
class _PlanCompileContext:
    normalized: str
    low: str
    requirements: QuestionRequirements
    capability: CapabilityDecision | None
    exclusions: tuple[str, ...]
    conditionals: tuple[ConditionalRequirement, ...]
    periods: tuple[str, ...]
    fy_years: list[int]
    latest_fy: str | None
    prior_fy: str | None

    def slot(self, metric_id: str, period: str | None, family: str = "any", basis: str = "consolidated") -> PlanInputSlot:
        from src.decision.financial_question_plan import PlanInputSlot

        return PlanInputSlot(
            metric_id=metric_id,
            period=period,
            statement_family=family,  # type: ignore[arg-type]
            basis=basis,  # type: ignore[arg-type]
        )

    def cond_outputs(self) -> list[PlanOutputObligation]:
        from src.decision.financial_question_plan import PlanOutputObligation

        return [
            PlanOutputObligation(
                output_id=f"conditional_{idx}",
                kind="non_applicability_explanation",
                description=c.obligation,
                required=False,
                conditional_on=c.trigger,
            )
            for idx, c in enumerate(self.conditionals)
        ]


def _compile_direct_and_disclosure_ops(ctx: _PlanCompileContext) -> _CompiledOp | None:
    from src.decision.financial_question_plan import PlanOutputObligation, _CompiledOp
    normalized = ctx.normalized
    low = ctx.low
    requirements = ctx.requirements
    capability = ctx.capability
    exclusions = ctx.exclusions
    conditionals = ctx.conditionals
    periods = ctx.periods
    fy_years = ctx.fy_years
    latest_fy = ctx.latest_fy
    prior_fy = ctx.prior_fy
    _slot = ctx.slot
    _cond_outputs = ctx.cond_outputs

    if len(periods) == 2 and re.search(r"\b(?:operating income|operating profit)\b", low) and re.search(
        r"\b(?:growth|year.over.year change)\b", low
    ) and "margin" not in low and "adjusted operating" not in low.replace("unadjusted", "") and "percent" in low:
        return _CompiledOp(
            operation="operating_income_growth", category="calculation", metric_definition="operating_income",
            periods=periods, inputs=tuple(_slot("operating_income", p, "income_statement") for p in periods),
            outputs=(PlanOutputObligation(output_id="growth", kind="numeric_result", description="Growth rate"),),
            format_kind="percent",
        )
    if len(periods) == 2 and re.search(r"\bcash\s+(?:and|&)\s+cash equivalents\b", low) and re.search(
        r"\b(?:drop|decline|decrease|increase|change)\b", low
    ) and not re.search(r"restricted|percent|%", low):
        return _CompiledOp(
            operation="cash_balance_change", category="comparison", metric_definition="cash_and_equivalents",
            periods=periods, inputs=tuple(_slot("cash_and_equivalents", p, "balance_sheet") for p in periods),
            outputs=(PlanOutputObligation(output_id="change", kind="numeric_result", description="Cash change"),
                     PlanOutputObligation(output_id="direction", kind="direction", description="Direction")),
            format_kind="amount",
        )
    if len(periods) == 1 and not re.search(r"ratio|margin|growth|percent|change|why|compare|%", low):
        if re.search(r"\b(?:amount of|total|ending) (?:inventories|inventory)\b", low) and not re.search(
            r"turnover|average|obsolete|days|write.down|raw material|finished goods|work in process", low
        ):
            return _CompiledOp(
                operation="inventory_amount", category="calculation", metric_definition="net_inventory",
                periods=periods, inputs=(_slot("net_inventory", periods[0], "balance_sheet"),),
                outputs=(PlanOutputObligation(output_id="amount", kind="numeric_result", description="Inventory"),),
                format_kind="amount",
            )
        payment = bool(re.search(r"\bpaid dividends to common shareholders\b", low))
        cash = bool(re.search(r"\bhow much\b.*\bcash flow from operating activities\b", low))
        if payment or cash:
            metric = "dividends" if payment else "operating_cash_flow"
            return _CompiledOp(
                operation="common_dividends_paid" if payment else "operating_cash_flow_amount",
                category="calculation", metric_definition=metric, periods=periods,
                inputs=(_slot(metric, periods[0], "cash_flow_statement"),),
                outputs=(PlanOutputObligation(output_id="amount", kind="numeric_result", description=metric),),
                format_kind="amount",
            )

    if (re.search(r"\bgross margins?\b",low) and "consistent" in low and re.search(r"\d+(?:\.\d+)?\s*%", low)
            and not periods):
        return _CompiledOp(operation="gross_margin_consistency",category="assessment",
            metric_definition="gross_margin",periods=(),format_kind="percentage_points",
            inputs=(_slot("gross_profit",None,"income_statement"),_slot("revenue",None,"income_statement")),
            outputs=(PlanOutputObligation(output_id="consistency",kind="assessment",description="Largest adjacent change"),
                     *_cond_outputs()))
    disclosure = None
    if re.search(r"retain (?:its )?card ?members",low) and len(periods)==1:
        disclosure = "member_retention"
    elif "restructuring liability" in low and "purpose" in low and len(periods)==1:
        disclosure = "restructuring_purpose"
    elif "liquidat" in low and "shareholder" in low and len(periods)==1:
        disclosure = "book_value_scenario"
    elif "gross margin" in low and "consistent" in low and "relevant" in low:
        disclosure = "bank_margin_applicability"
    elif "net income" in low and re.search(r"non.recurring|not in .{1,90}standard business|one.time",low) and len(periods)==1:
        disclosure = "material_income_event"
    elif "high growth" in low and len(periods)==1:
        disclosure = "growth_assessment"
    elif "adjusted eps" in low and "accelerat" in low and len(periods)==1:
        disclosure = "guidance_acceleration"
    elif "discontinued operation" in low and "which" in low and "segment" in low:
        disclosure = "discontinued_segment"
    elif re.search(r"\b(?:is|are)\b.{1,60}\b(?:spinning\s+off|divesting)\b", low) and len(periods) == 1:
        disclosure = "transaction_status"
    elif "separation" in low and ("cash proceeds" in low or "gain" in low):
        disclosure = "separation_cash" if "cash proceeds" in low else "separation_gain"
    elif re.search(r"\bvar\b",low) and "prior year" in low and "decrease" in low:
        disclosure = "quarterly_risk"
    elif len(periods)==1 and periods[0].startswith("FY"):
        if re.search(r"\b(?:major|main|principal|primary)\s+products and services\b",low):
            disclosure = "product_portfolio"
        elif re.search(r"(?:what drove|drivers? of|why did) (?:net )?(?:revenue|sales) (?:growth|change|decline)",low):
            disclosure = "revenue_drivers"
        elif "sales growth" in low and "international" in low and re.search(r"\b(?:us|u\.s\.?|domestic)\b",low):
            disclosure = "geographic_sales_growth"
    elif (len(periods)==2 and "stores" in low and "change" in low and "number" in low
          and not re.search(r"domestic|international|same.store|comparable|average|percent|%",low)):
        disclosure = "store_count_change"
    if disclosure:
        return _CompiledOp(operation=disclosure,category="explanation",metric_definition=disclosure,
            periods=periods,format_kind="text",inputs=(_slot(disclosure,latest_fy,"disclosure"),),
            outputs=(PlanOutputObligation(output_id="assessment",kind="assessment",description=disclosure),))
    ranking = None
    if "segment" in low and len(periods) == 2 and re.search(r"sales|revenue", low) and re.search(
        r"proportionally increase the most|highest (?:sales|revenue) growth", low
    ):
        ranking = "segment_revenue_growth"
    if len(periods) == 1 and periods[0].startswith("Q"):
        if "business segment" in low and "highest net income" in low:
            ranking = "business_line_max_income"
        elif "business segment" in low and "lowest net revenue" in low:
            ranking = "business_line_min_revenue"
        elif "product categor" in low and "domestic" in low and "best" in low and "top line" in low:
            ranking = "domestic_category_revenue"
    if ranking:
        metric = "net_income" if ranking.endswith("income") else "revenue"
        return _CompiledOp(operation=ranking, category="ranking", metric_definition=metric,
            periods=periods, format_kind="percent" if ranking.endswith("growth") else "amount",
            inputs=tuple(_slot(metric, p, "segment_table", "segment") for p in periods),
            outputs=(PlanOutputObligation(output_id="winner", kind="ranking_winner", description=ranking),),
            dimensions=("product_category","geography") if ranking.startswith("domestic") else ("segment",))
    if (len(periods) == 2 and all(p.startswith("Q") for p in periods)
            and re.search(r"net (?:earnings|income) as a percent(?:age)? of sales",low)
            and "adjusted" not in low):
        return _CompiledOp(operation="quarterly_earnings_margin_change", category="comparison",
            metric_definition="net_margin", periods=tuple(sorted(periods,key=lambda p:(p[-4:],p[:2]))),
            inputs=tuple(_slot(m,p,"income_statement") for p in periods for m in ("net_income","revenue")),
            outputs=(PlanOutputObligation(output_id="movement",kind="numeric_result",description="Margin change"),
                     PlanOutputObligation(output_id="direction",kind="direction",description="Direction")),
            format_kind="percentage_points")

    # 0. Future benefit payment schedule (separate filing period from scheduled future payment year!)
    if re.search(r"\b(?:future\s+benefit\s+payments?|estimated\s+.*benefit\s+payments?|expect\w*\s+to\s+pay\s+for\s+(?:its\s+)?retirees?)\b", low):
        m_asof = re.search(r"\bas\s+of\s+(?:fy\s*)?((?:19|20)\d{2})\b", low)
        m_in_yr = re.search(r"\b(?:in|for)\s+((?:19|20)\d{2})\b", low)
        filing_p = (f"FY{m_asof.group(1)}",) if m_asof else (periods[:1] if periods else ())
        pay_yrs = (int(m_in_yr.group(1)),) if m_in_yr else ()
        return _CompiledOp(
            operation="future_benefit_payment",
            category="lookup",
            metric_definition="future_benefit_payments",
            format_kind="amount",
            periods=filing_p,
            dimensions=tuple(str(y) for y in pay_yrs),
            inputs=(_slot("future_benefit_payments", filing_p[0] if filing_p else None, "note_table"),),
            outputs=(
                PlanOutputObligation(output_id="future_benefit_payments", kind="numeric_result", description="Scheduled future retiree benefit payments"),
                *_cond_outputs(),
            ),
        )

    # 0b. Derivative notional ranking (must precede generic compare/lookup)
    if re.search(r"\bderivative\b", low) and re.search(r"\bnotional\b", low) and re.search(r"\b(?:highest|largest|most|greatest|max)\b", low):
        p = latest_fy
        return _CompiledOp(
            operation="derivative_notional_ranking",
            category="ranking",
            metric_definition="derivative_notional",
            format_kind="amount",
            periods=(p,) if p else (),
            inputs=(_slot("derivative_notional", p, "note_table"),),
            outputs=(
                PlanOutputObligation(output_id="winner", kind="ranking_winner", description="Derivative instrument with highest notional value"),
                *_cond_outputs(),
            ),
        )

    # 0c. Quarterly share of annual expenditure / share repurchases
    if re.search(r"\b(?:what\s+(?:%|percent(?:age)?)|percent(?:age)?\s+of)\b", low) and re.search(
        r"\bq[1-4]\b", low
    ) and re.search(r"\b(?:repurchase|buyback|spend|expenditure|capex)\b", low):
        p = latest_fy
        q_match = re.search(r"\bQ([1-4])\s+FY((?:19|20)\d{2})\b", normalized)
        q_lbl = f"Q{q_match.group(1)} FY{q_match.group(2)}" if q_match else (periods[0] if periods else None)
        fy_lbl = f"FY{q_match.group(2)}" if q_match else p
        return _CompiledOp(
            operation="quarterly_expenditure_share",
            category="calculation",
            metric_definition="share_repurchases",
            format_kind="percent",
            periods=tuple(dict.fromkeys(x for x in (q_lbl, fy_lbl) if x)),
            inputs=(
                _slot("share_repurchases_quarterly", q_lbl, "disclosure"),
                _slot("share_repurchases_annual", fy_lbl, "disclosure"),
            ),
            outputs=(
                PlanOutputObligation(output_id="quarterly_share_percent", kind="numeric_result", description="Quarterly share of annual expenditure"),
                *_cond_outputs(),
            ),
        )

    # 0d. Explicit statement-line absence with user-defined zero rule
    if re.search(r"\b(?:if\s+[^.?]*\bnot\s+(?:explicitly\s+|separately\s+)?outlined|state\s+0\b|answer\s+0\b|report\s+0\b)\b", low):
        p = latest_fy
        return _CompiledOp(
            operation="statement_line_absence",
            category="lookup",
            metric_definition="statement_line_check",
            format_kind="amount",
            periods=(p,) if p else (),
            inputs=(_slot("statement_line_check", p, "income_statement"),),
            outputs=(
                PlanOutputObligation(output_id="zero_if_absent_result", kind="numeric_result", description="Disclosed amount or 0 if not separately outlined"),
                *_cond_outputs(),
            ),
        )

    # 0e. Expense component direction (e.g. wages/payroll as % of sales — distinct from aggregate SG&A)
    if re.search(r"\b(?:did|has|was)\b", low[:25]) and re.search(
        r"\b(?:wages?|payroll|labor|marketing|advertising)\s+(?:expense|costs?)?\b", low
    ) and re.search(r"\b(?:increase|decrease|grow|decline|higher|lower)\b", low):
        p = latest_fy
        return _CompiledOp(
            operation="expense_component_direction",
            category="comparison",
            metric_definition="expense_component_direction",
            format_kind="text",
            periods=(p,) if p else (),
            inputs=(_slot("expense_component_direction", p, "disclosure"),),
            outputs=(
                PlanOutputObligation(output_id="component_direction", kind="direction", description="Direction of requested expense component"),
                *_cond_outputs(),
            ),
        )

    # 0f. Expense / inventory driver management explanation (must precede numeric percentage/growth!)
    if re.search(r"\b(?:what\s+drove|why\s+did|drivers?\s+of|explain\s+why)\b", low) and re.search(
        r"\b(?:sg&a|selling,?\s+general|merchandise\s+inventories?|inventories?|inventory\s+balance|operating\s+expenses?)\b", low
    ):
        p = latest_fy
        return _CompiledOp(
            operation="expense_driver_explanation",
            category="explanation",
            metric_definition="expense_drivers",
            format_kind="text",
            periods=(p,) if p else (),
            inputs=(_slot("expense_drivers", p, "disclosure"),),
            outputs=(
                PlanOutputObligation(output_id="primary_drivers", kind="causal_explanation", description="Management-disclosed drivers and offsets"),
                *_cond_outputs(),
            ),
        )

    # 0g. Revenue concentration threshold (e.g. product/service categories > 20% of revenue)
    if re.search(r"\b(?:product|service|segment)\s+categor", low) and re.search(
        r"\b(?:more\s+than|over|exceed\w*|greater\s+than)\s+\d+(?:\.\d+)?\s*%\s+of\b", low
    ) and re.search(r"\b(?:revenue|sales)\b", low):
        p = latest_fy
        return _CompiledOp(
            operation="revenue_concentration",
            category="assessment",
            metric_definition="revenue_concentration",
            format_kind="text",
            periods=(p,) if p else (),
            inputs=(_slot("revenue", p, "income_statement"), _slot("segment_revenue", p, "segment_table", "segment")),
            outputs=(
                PlanOutputObligation(output_id="direct_threshold_conclusion", kind="assessment", description="Categories exceeding revenue threshold"),
                *_cond_outputs(),
            ),
        )

    # 0h. Disclosed management production rate / guidance forecast
    if re.search(r"\b(?:production\s+rate|production\s+guidance|production\s+outlook)\b", low) or (
        re.search(r"\bforecast\w*\b", low) and re.search(r"\bproduction\b", low)
    ):
        return _CompiledOp(
            operation="production_guidance",
            category="explanation",
            metric_definition="production_guidance",
            format_kind="text",
            periods=periods,
            inputs=(_slot("production_guidance", latest_fy, "disclosure"),),
            outputs=(
                PlanOutputObligation(output_id="disclosed_production_rates", kind="direct_answer", description="Management-disclosed production forecast"),
                *_cond_outputs(),
            ),
        )

    # 0i. Business cyclicality, executive experience similarity, board nominee voting, legal proceedings
    if re.search(r"\bcyclical(?:ity)?\b", low):
        return _CompiledOp(
            operation="business_cyclicality",
            category="assessment",
            metric_definition="business_cyclicality",
            format_kind="text",
            periods=periods,
            inputs=(_slot("business_cyclicality", latest_fy, "disclosure"),),
            outputs=(PlanOutputObligation(output_id="direct_yes_no_conclusion", kind="assessment", description="Cyclicality assessment"), *_cond_outputs()),
        )
    if re.search(r"\bceo\b", low) and re.search(r"\b(?:previous|prior)\s+ceo\s+experience\b|\bsimilar\s+(?:company|business)\b", low):
        return _CompiledOp(
            operation="executive_experience_assessment",
            category="assessment",
            metric_definition="executive_experience",
            format_kind="text",
            periods=periods,
            inputs=(_slot("executive_experience", latest_fy, "disclosure"),),
            outputs=(PlanOutputObligation(output_id="direct_yes_no_conclusion", kind="assessment", description="Executive experience assessment"), *_cond_outputs()),
        )
    if re.search(r"\bnominees?\b", low) and re.search(r"\bvotes?\s+against\b", low):
        return _CompiledOp(
            operation="voting_results_comparison",
            category="ranking",
            metric_definition="shareholder_voting_results",
            format_kind="text",
            periods=periods,
            inputs=(_slot("shareholder_voting_results", latest_fy, "disclosure"),),
            outputs=(PlanOutputObligation(output_id="direct_yes_no_conclusion", kind="ranking_winner", description="Nominee votes-against comparison"), *_cond_outputs()),
        )
    if re.search(r"\b(?:ongoing\s+)?legal\s+(?:battles?|proceedings?|matters?|litigation)\b", low):
        return _CompiledOp(
            operation="legal_proceedings_disclosure",
            category="explanation",
            metric_definition="legal_proceedings",
            format_kind="text",
            periods=periods,
            inputs=(_slot("legal_proceedings", latest_fy, "disclosure"),),
            outputs=(PlanOutputObligation(output_id="direct_assessment", kind="direct_answer", description="Material legal proceedings disclosure"), *_cond_outputs()),
        )

    return None


def _compile_liquidity_and_efficiency_ops(ctx: _PlanCompileContext) -> _CompiledOp | None:
    from src.decision.financial_question_plan import PlanOutputObligation, _CompiledOp
    normalized = ctx.normalized
    low = ctx.low
    requirements = ctx.requirements
    capability = ctx.capability
    exclusions = ctx.exclusions
    conditionals = ctx.conditionals
    periods = ctx.periods
    fy_years = ctx.fy_years
    latest_fy = ctx.latest_fy
    prior_fy = ctx.prior_fy
    _slot = ctx.slot
    _cond_outputs = ctx.cond_outputs

    # 1. Operating cash flow ratio
    if re.search(r"\boperating\s+cash\s+flow\s+ratio\b", low):
        p = latest_fy
        return _CompiledOp(
            operation="operating_cash_flow_ratio",
            category="calculation",
            metric_definition="operating_cash_flow_ratio",
            format_kind="ratio",
            periods=(p,) if p else (),
            inputs=(
                _slot("cash_from_operations", p, "cash_flow_statement"),
                _slot("current_liabilities", p, "balance_sheet"),
            ),
            outputs=(
                PlanOutputObligation(output_id="ratio", kind="numeric_result", description="Operating cash flow ratio"),
                *_cond_outputs(),
            ),
        )

    # 2. Working capital ratio / current ratio
    if re.search(r"\b(?:working\s+capital\s+ratio|current\s+ratio)\b", low):
        p = latest_fy
        return _CompiledOp(
            operation="working_capital_ratio",
            category="calculation",
            metric_definition="working_capital_ratio",
            format_kind="ratio",
            periods=(p,) if p else (),
            inputs=(
                _slot("current_assets", p, "balance_sheet"),
                _slot("current_liabilities", p, "balance_sheet"),
            ),
            outputs=(
                PlanOutputObligation(output_id="ratio", kind="numeric_result", description="Working capital / current ratio"),
                *_cond_outputs(),
            ),
        )

    # 3. Quick ratio (with optional liquidity assessment)
    if re.search(r"\bquick\s+ratio\b", low):
        needs_assess = bool(re.search(r"\b(?:healthy|adequate|sufficient|liquidity\s+profile|assess|evaluate|strong)\b", low))
        target_periods = periods or ((latest_fy,) if latest_fy else ())
        inputs: list[PlanInputSlot] = []
        for p in target_periods:
            inputs.extend([
                _slot("cash", p, "balance_sheet"),
                _slot("marketable_securities", p, "balance_sheet"),
                _slot("accounts_receivable", p, "balance_sheet"),
                _slot("current_assets", p, "balance_sheet"),
                _slot("net_inventory", p, "balance_sheet"),
                _slot("current_liabilities", p, "balance_sheet"),
            ])
        outs = [
            PlanOutputObligation(output_id="quick_ratio", kind="numeric_result", description="Quick ratio"),
            PlanOutputObligation(output_id="methodology", kind="methodology_disclosure", description="Disclose liquid asset convention"),
        ]
        if needs_assess:
            outs.append(PlanOutputObligation(output_id="liquidity_assessment", kind="assessment", description="Qualified liquidity assessment"))
        if len(target_periods) >= 2:
            outs.append(PlanOutputObligation(output_id="direction", kind="direction", description="Direction of quick ratio change"))
        return _CompiledOp(
            operation="quick_ratio_change" if len(target_periods) >= 2 else "quick_ratio",
            category="assessment" if needs_assess else ("comparison" if len(target_periods) >= 2 else "calculation"),
            metric_definition="quick_ratio",
            format_kind="ratio",
            periods=target_periods,
            inputs=tuple(inputs),
            outputs=(*outs, *_cond_outputs()),
        )

    # 4. FCF conversion
    if re.search(r"\b(?:fcf|free\s+cash\s+flow)\s+conversion\b", low):
        target_periods = periods or ((latest_fy,) if latest_fy else ())
        is_trend = bool(re.search(r"\b(?:improv\w*|deteriorat\w*|chang\w*|compar\w*|increas\w*|decreas\w*|trend)\b", low))
        if is_trend and len(target_periods) == 1 and prior_fy:
            target_periods = (prior_fy, target_periods[0])
        inputs = []
        for p in target_periods:
            inputs.extend([
                _slot("cash_from_operations", p, "cash_flow_statement"),
                _slot("capital_expenditures", p, "cash_flow_statement"),
                _slot("net_income", p, "income_statement"),
            ])
        outs = [PlanOutputObligation(output_id="fcf_conversion", kind="numeric_result", description="FCF conversion ratio/percentage")]
        if len(target_periods) >= 2 or is_trend:
            outs.append(PlanOutputObligation(output_id="direction", kind="direction", description="Direction and change in FCF conversion"))
        return _CompiledOp(
            operation="fcf_conversion",
            category="comparison" if len(target_periods) >= 2 else "calculation",
            metric_definition="fcf_conversion",
            format_kind="percent",
            periods=target_periods,
            inputs=tuple(inputs),
            outputs=(*outs, *_cond_outputs()),
        )

    # 4b. Free Cash Flow (FCF = cash from operations - capex)
    if (
        re.search(r"\b(?:free\s+cash\s+flow|fcf)\b", low)
        and not re.search(r"\b(?:conversion|margin|yield|ratio|growth|change|per\s+share|average|avg|mean|compare|why|drove)\b", low)
        and len(periods) == 1
    ):
        p = periods[0]
        return _CompiledOp(
            operation="free_cash_flow",
            category="calculation",
            metric_definition="free_cash_flow",
            format_kind="amount",
            periods=(p,),
            inputs=(
                _slot("cash_from_operations", p, "cash_flow_statement"),
                _slot("capital_expenditures", p, "cash_flow_statement"),
            ),
            outputs=(
                PlanOutputObligation(output_id="free_cash_flow_amount", kind="numeric_result", description="Free cash flow (cash from operations minus capital expenditures)"),
                *_cond_outputs(),
            ),
        )

    # 5. D&A margin (depreciation and amortization as % of revenue)
    if re.search(r"\bdepreciation\s+and\s+amortization\b.*\b(?:margin|%\s+of\s+(?:revenue|net\s+sales)|percent(?:age)?\s+of\s+(?:revenue|net\s+sales))\b", low) or re.search(
        r"\bdepreciation\s+and\s+amortization\s+(?:%\s+|percent(?:age)?\s+)?margin\b", low
    ):
        p = latest_fy
        return _CompiledOp(
            operation="da_margin",
            category="calculation",
            metric_definition="da_margin",
            format_kind="percent",
            periods=(p,) if p else (),
            inputs=(
                _slot("depreciation_and_amortization", p, "cash_flow_statement"),
                _slot("revenue", p, "income_statement"),
            ),
            outputs=(
                PlanOutputObligation(output_id="da_margin", kind="numeric_result", description="D&A percentage of revenue"),
                *_cond_outputs(),
            ),
        )

    # 5b. Cash Conversion Cycle (CCC) — MUST precede DPO/DIO/DSO so embedded formulas never hijack CCC!
    if re.search(r"\bcash\s+conversion\s+cycle\b|\bccc\b", low):
        p = latest_fy
        open_p = (prior_fy,) if prior_fy else ()
        inputs = [
            _slot("revenue", p, "income_statement"),
            _slot("cost_of_revenue", p, "income_statement"),
            _slot("net_inventory", p, "balance_sheet"),
            _slot("current_net_accounts_receivable", p, "balance_sheet"),
            _slot("accounts_payable", p, "balance_sheet"),
        ]
        if prior_fy:
            inputs.extend([
                _slot("net_inventory", prior_fy, "balance_sheet"),
                _slot("current_net_accounts_receivable", prior_fy, "balance_sheet"),
                _slot("accounts_payable", prior_fy, "balance_sheet"),
            ])
        return _CompiledOp(
            operation="cash_conversion_cycle",
            category="calculation",
            metric_definition="cash_conversion_cycle",
            format_kind="days",
            periods=(p,) if p else (),
            opening_periods=open_p,
            inputs=tuple(inputs),
            outputs=(
                PlanOutputObligation(output_id="cash_conversion_cycle_days", kind="numeric_result", description="Cash Conversion Cycle (DIO + DSO - DPO in days)"),
                *_cond_outputs(),
            ),
        )

    # 5c. Fixed Asset Turnover — MUST precede generic asset turnover!
    if re.search(r"\bfixed\s+asset\s+turnover\b", low):
        p = latest_fy
        open_p = (prior_fy,) if prior_fy else ()
        inputs = [
            _slot("revenue", p, "income_statement"),
            _slot("net_property_plant_equipment", p, "balance_sheet"),
        ]
        if prior_fy:
            inputs.append(_slot("net_property_plant_equipment", prior_fy, "balance_sheet"))
        return _CompiledOp(
            operation="fixed_asset_turnover",
            category="calculation",
            metric_definition="fixed_asset_turnover",
            format_kind="ratio",
            periods=(p,) if p else (),
            opening_periods=open_p,
            inputs=tuple(inputs),
            outputs=(
                PlanOutputObligation(output_id="fixed_asset_turnover_ratio", kind="numeric_result", description="Fixed asset turnover ratio"),
                *_cond_outputs(),
            ),
        )

    # 5d. Total Asset Turnover
    if re.search(r"\b(?:total\s+)?asset\s+turnover(?:\s+ratio)?\b", low):
        p = latest_fy
        open_p = (prior_fy,) if prior_fy else ()
        inputs = [
            _slot("revenue", p, "income_statement"),
            _slot("total_assets", p, "balance_sheet"),
        ]
        if prior_fy:
            inputs.append(_slot("total_assets", prior_fy, "balance_sheet"))
        return _CompiledOp(
            operation="total_asset_turnover",
            category="calculation",
            metric_definition="total_asset_turnover",
            format_kind="ratio",
            periods=(p,) if p else (),
            opening_periods=open_p,
            inputs=tuple(inputs),
            outputs=(
                PlanOutputObligation(output_id="total_asset_turnover_ratio", kind="numeric_result", description="Total asset turnover ratio"),
                *_cond_outputs(),
            ),
        )

    # 5e. Capital Intensity
    if re.search(r"\bcapital[- ]intens(?:ity|ive)\b", low):
        p = latest_fy
        open_p = (prior_fy,) if prior_fy else ()
        inputs = [
            _slot("total_assets", p, "balance_sheet"),
            _slot("revenue", p, "income_statement"),
            _slot("net_property_plant_equipment", p, "balance_sheet"),
            _slot("net_income", p, "income_statement"),
        ]
        if prior_fy:
            inputs.append(_slot("total_assets", prior_fy, "balance_sheet"))
        return _CompiledOp(
            operation="capital_intensity",
            category="assessment",
            metric_definition="capital_intensity",
            format_kind="ratio",
            periods=(p,) if p else (),
            opening_periods=open_p,
            inputs=tuple(inputs),
            outputs=(
                PlanOutputObligation(output_id="direct_assessment", kind="assessment", description="Capital intensity assessment"),
                PlanOutputObligation(output_id="asset_to_revenue_ratio", kind="numeric_result", description="Total Assets / Revenue ratio"),
                *_cond_outputs(),
            ),
        )

    # 5f. Gross Margin Profile / Improvement (1 or 2 FYs)
    if re.search(r"\bgross\s+margin\s+profile\b|\bimprov\w*\s+gross\s+margin\b", low):
        target_periods = periods or ((latest_fy,) if latest_fy else ())
        if len(target_periods) == 1 and prior_fy:
            target_periods = (prior_fy, target_periods[0])
        inputs = []
        for p in target_periods:
            inputs.append(_slot("gross_profit", p, "income_statement"))
            inputs.append(_slot("revenue", p, "income_statement"))
        return _CompiledOp(
            operation="gross_margin_profile",
            category="comparison",
            metric_definition="gross_margin",
            format_kind="percentage_points",
            periods=target_periods,
            inputs=tuple(inputs),
            outputs=(
                PlanOutputObligation(output_id="direct_direction_conclusion", kind="direction", description="Gross margin profile improvement conclusion"),
                PlanOutputObligation(output_id="gross_margin_comparison", kind="numeric_result", description="Comparative gross margins"),
                *_cond_outputs(),
            ),
        )

    # 5g-0. Multi-year Revenue CAGR (2 explicit FY endpoints)
    if (
        len(fy_years) >= 2
        and re.search(r"\b(?:cagr|compound\s+annual\s+growth\s+rate)\b", low)
        and re.search(r"\b(?:revenue|net\s+sales|total\s+sales)\b", low)
        and not re.search(r"\b(?:segment|international|domestic|why|drove|margin|adjusted|organic|constant[- ]currency)\b", low)
    ):
        start_fy, end_fy = f"FY{fy_years[0]}", f"FY{fy_years[-1]}"
        return _CompiledOp(
            operation="revenue_cagr",
            category="calculation",
            metric_definition="revenue_cagr",
            format_kind="percent",
            periods=(start_fy, end_fy),
            inputs=(
                _slot("revenue", start_fy, "income_statement"),
                _slot("revenue", end_fy, "income_statement"),
            ),
            outputs=(
                PlanOutputObligation(output_id="revenue_cagr_percent", kind="numeric_result", description="Compound annual revenue growth rate"),
                *_cond_outputs(),
            ),
        )

    # 5g. Year-over-year Revenue Growth (consolidated, 2 FYs)
    if len(periods) == 2 and re.search(r"\b(?:year.over.year\s+(?:change|growth)\s+in\s+(?:total\s+)?(?:revenue|net\s+sales)|(?:total\s+)?(?:revenue|net\s+sales)\s+(?:growth|year.over.year\s+change))\b", low) and not re.search(
        r"\b(?:segment|international|domestic|why|drove|margin)\b", low
    ):
        ordered_p = tuple(sorted(periods, key=lambda x: int(x[-4:]) if x[-4:].isdigit() else 0))
        return _CompiledOp(
            operation="revenue_growth",
            category="comparison",
            metric_definition="revenue",
            format_kind="percent",
            periods=ordered_p,
            inputs=tuple(_slot("revenue", p, "income_statement") for p in ordered_p),
            outputs=(
                PlanOutputObligation(output_id="revenue_growth_percent", kind="numeric_result", description="Year-over-year revenue growth percentage"),
                *_cond_outputs(),
            ),
        )

    # 5h. Effective Tax Rate Comparison (2 FYs)
    if re.search(r"\beffective\s+(?:income\s+)?tax\s+rate\b", low) and (len(periods) == 2 or re.search(r"\b(?:chang\w*|compar\w*)\b", low)):
        ordered_p = tuple(sorted(periods, key=lambda x: int(x[-4:]) if x[-4:].isdigit() else 0))
        if len(ordered_p) == 1 and prior_fy:
            ordered_p = (prior_fy, ordered_p[0])
        inputs = []
        for p in ordered_p:
            inputs.append(_slot("income_tax_expense", p, "income_statement"))
            inputs.append(_slot("pretax_income", p, "income_statement"))
        return _CompiledOp(
            operation="effective_tax_rate_comparison",
            category="comparison",
            metric_definition="effective_tax_rate",
            format_kind="percentage_points",
            periods=ordered_p,
            inputs=tuple(inputs),
            outputs=(
                PlanOutputObligation(output_id="etr_change", kind="numeric_result", description="Effective tax rate comparison and change"),
                *_cond_outputs(),
            ),
        )

    # 5i. Working Capital (conventional + operating working capital reconciliation)
    if re.search(r"\bworking\s+capital\b", low) and not re.search(
        r"\b(?:ratio|turnover|days|change\s+in\s+working\s+capital|net\s+working\s+capital\s+change)\b", low
    ):
        p = latest_fy
        return _CompiledOp(
            operation="working_capital",
            category="calculation",
            metric_definition="working_capital",
            format_kind="amount",
            periods=(p,) if p else (),
            inputs=(
                _slot("current_assets", p, "balance_sheet"),
                _slot("current_liabilities", p, "balance_sheet"),
                _slot("cash_and_equivalents", p, "balance_sheet"),
                _slot("short_term_investments", p, "balance_sheet"),
                _slot("short_term_debt", p, "balance_sheet"),
            ),
            outputs=(
                PlanOutputObligation(output_id="working_capital_amount", kind="numeric_result", description="Working capital and operating working capital"),
                *_cond_outputs(),
            ),
        )

    # 5j. Debt Movement across 2 FYs
    if len(periods) == 2 and re.search(r"\b(?:total\s+)?debt\b", low) and re.search(
        r"\b(?:increas\w*|decreas\w*|chang\w*|compar\w*|higher|lower)\b", low
    ) and not re.search(r"\b(?:ratio|equity|ebitda|registered|securities|interest)\b", low):
        ordered_p = tuple(sorted(periods, key=lambda x: int(x[-4:]) if x[-4:].isdigit() else 0))
        return _CompiledOp(
            operation="debt_movement",
            category="comparison",
            metric_definition="total_debt",
            format_kind="amount",
            periods=ordered_p,
            inputs=tuple(_slot("total_debt", p, "note_table") for p in ordered_p),
            outputs=(
                PlanOutputObligation(output_id="direct_direction_conclusion", kind="direction", description="Direction and exact amount of total debt change"),
                *_cond_outputs(),
            ),
        )

    # 6. Days Payable Outstanding (DPO)
    if re.search(r"\b(?:days\s+payable\s+outstanding|dpo)\b", low):
        p = latest_fy
        open_p = (prior_fy,) if prior_fy else ()
        inputs = [
            _slot("cost_of_revenue", p, "income_statement"),
            _slot("accounts_payable", p, "balance_sheet"),
            _slot("net_inventory", p, "balance_sheet"),
        ]
        if prior_fy:
            inputs.append(_slot("accounts_payable", prior_fy, "balance_sheet"))
            inputs.append(_slot("net_inventory", prior_fy, "balance_sheet"))
        return _CompiledOp(
            operation="dpo",
            category="calculation",
            metric_definition="dpo",
            format_kind="days",
            periods=(p,) if p else (),
            opening_periods=open_p,
            inputs=tuple(inputs),
            outputs=(
                PlanOutputObligation(output_id="dpo", kind="numeric_result", description="Days Payable Outstanding (days)"),
                *_cond_outputs(),
            ),
        )

    # 7. Inventory turnover
    if re.search(r"\binventory\s+turnover\b", low):
        p = latest_fy
        open_p = (prior_fy,) if prior_fy else ()
        inputs = [
            _slot("cost_of_revenue", p, "income_statement"),
            _slot("net_inventory", p, "balance_sheet"),
        ]
        if prior_fy:
            inputs.append(_slot("net_inventory", prior_fy, "balance_sheet"))
        return _CompiledOp(
            operation="inventory_turnover",
            category="calculation",
            metric_definition="inventory_turnover",
            format_kind="ratio",
            periods=(p,) if p else (),
            opening_periods=open_p,
            inputs=tuple(inputs),
            outputs=(
                PlanOutputObligation(output_id="inventory_turnover", kind="numeric_result", description="Inventory turnover ratio"),
                *_cond_outputs(),
            ),
        )

    return None


def _compile_profitability_and_ranking_ops(ctx: _PlanCompileContext) -> _CompiledOp | None:
    from src.decision.financial_question_plan import PlanOutputObligation, _CompiledOp
    normalized = ctx.normalized
    low = ctx.low
    requirements = ctx.requirements
    capability = ctx.capability
    exclusions = ctx.exclusions
    conditionals = ctx.conditionals
    periods = ctx.periods
    fy_years = ctx.fy_years
    latest_fy = ctx.latest_fy
    prior_fy = ctx.prior_fy
    _slot = ctx.slot
    _cond_outputs = ctx.cond_outputs

    # 8. Return on Assets (ROA)
    if re.search(r"\b(?:return\s+on\s+assets|roa)\b", low):
        p = latest_fy
        open_p = (prior_fy,) if prior_fy else ()
        inputs = [
            _slot("net_income", p, "income_statement"),
            _slot("total_assets", p, "balance_sheet"),
        ]
        if prior_fy:
            inputs.append(_slot("total_assets", prior_fy, "balance_sheet"))
        return _CompiledOp(
            operation="roa",
            category="calculation",
            metric_definition="roa",
            format_kind="ratio",
            periods=(p,) if p else (),
            opening_periods=open_p,
            inputs=tuple(inputs),
            outputs=(
                PlanOutputObligation(output_id="roa", kind="numeric_result", description="Return on Assets"),
                *_cond_outputs(),
            ),
        )

    # 9. Dividend payout ratio
    if re.search(r"\bdividend\s+payout\s+ratio\b", low):
        p = latest_fy
        return _CompiledOp(
            operation="dividend_payout_ratio",
            category="calculation",
            metric_definition="dividend_payout_ratio",
            format_kind="ratio",
            periods=(p,) if p else (),
            inputs=(
                _slot("cash_dividends_paid", p, "cash_flow_statement"),
                _slot("net_income", p, "income_statement"),
            ),
            outputs=(
                PlanOutputObligation(output_id="payout_ratio", kind="numeric_result", description="Dividend payout ratio"),
                *_cond_outputs(),
            ),
        )

    # 9b. Retention ratio (plowback ratio)
    if re.search(r"\b(?:retention|plowback)\s+ratio\b", low):
        p = latest_fy
        return _CompiledOp(
            operation="retention_ratio",
            category="calculation",
            metric_definition="retention_ratio",
            format_kind="ratio",
            periods=(p,) if p else (),
            inputs=(
                _slot("cash_dividends_paid", p, "cash_flow_statement"),
                _slot("net_income", p, "income_statement"),
            ),
            outputs=(
                PlanOutputObligation(output_id="retention_ratio", kind="numeric_result", description="Retention ratio"),
                *_cond_outputs(),
            ),
        )

    # 10. Multi-year average EBITDA margin, EBITDA less capex, or single-year unadjusted EBITDA / EBITDA margin
    if re.search(r"\bunadjusted\s+ebitda\b|\bebitda\s+margin\b|\bebitda\s+(?:less|minus)\s+(?:capex|capital\s+expenditures?)\b", low) and not re.search(r"\badjusted\s+ebitda\b", low):
        is_less_capex = bool(re.search(r"\bebitda\s+(?:less|minus)\s+(?:capex|capital\s+expenditures?)\b", low))
        is_avg = bool(re.search(r"\b(?:average|avg|mean)\b", low))
        is_margin = bool(re.search(r"\bmargin\b", low)) and not is_less_capex
        target_periods = periods or ((latest_fy,) if latest_fy else ())
        inputs = []
        for p in target_periods:
            inputs.append(_slot("operating_income", p, "income_statement"))
            inputs.append(_slot("depreciation_and_amortization", p, "cash_flow_statement"))
            if is_less_capex:
                inputs.append(_slot("capital_expenditures", p, "cash_flow_statement"))
            elif is_margin:
                inputs.append(_slot("revenue", p, "income_statement"))
        op_name = (
            "ebitda_less_capex"
            if is_less_capex
            else (
                "mean_annual_ebitda_margin"
                if (is_avg and is_margin and len(target_periods) >= 2)
                else ("ebitda_margin" if is_margin else "unadjusted_ebitda")
            )
        )
        return _CompiledOp(
            operation=op_name,
            category="calculation",
            metric_definition=op_name,
            format_kind="percent" if is_margin else "amount",
            periods=target_periods,
            inputs=tuple(inputs),
            outputs=(
                PlanOutputObligation(output_id=op_name, kind="numeric_result", description=f"Computed {op_name}"),
                *_cond_outputs(),
            ),
        )

    # 11. Multi-year average net/operating/gross profit margin or margin change
    low = low.replace("cost of goods sold", "cogs")
    for margin_label, num_id in (
        ("cogs", "cost_of_revenue"),
        ("operating", "operating_income"),
        ("gross", "gross_profit"),
        ("net", "net_income"),
    ):
        if re.search(rf"\b{margin_label}\s+(?:profit\s+|income\s+)?(?:%\s*)?margin\b", low):
            is_avg = bool(re.search(r"\b(?:average|avg|mean)\b", low))
            is_change = bool(re.search(r"\b(?:change|expand|contract|increase|decrease|by\s+how\s+much|how\s+many\s+(?:percentage\s+points?|bps))\b", low))
            is_why = bool(re.search(r"\b(?:why|what\s+drove|drivers?|reasons?|explain\s+why)\b", low))
            target_periods = periods or ((latest_fy,) if latest_fy else ())
            inputs = []
            for p in target_periods:
                inputs.append(_slot(num_id, p, "income_statement"))
                inputs.append(_slot("revenue", p, "income_statement"))
            if is_why:
                return _CompiledOp(
                    operation=f"{margin_label}_margin_driver",
                    category="explanation",
                    metric_definition=f"{margin_label}_margin",
                    format_kind="percentage_points",
                    periods=target_periods,
                    inputs=tuple(inputs),
                    outputs=(
                        PlanOutputObligation(output_id="margin_movement", kind="numeric_result", description=f"{margin_label.title()} margin movement"),
                        PlanOutputObligation(output_id="causal_drivers", kind="causal_explanation", description="Management-disclosed drivers"),
                        *_cond_outputs(),
                    ),
                )
            if is_avg and len(target_periods) >= 2:
                op_name = f"mean_annual_{margin_label}_margin"
                return _CompiledOp(
                    operation=op_name,
                    category="calculation",
                    metric_definition=f"{margin_label}_margin",
                    format_kind="percent",
                    periods=target_periods,
                    inputs=tuple(inputs),
                    outputs=(
                        PlanOutputObligation(output_id=op_name, kind="numeric_result", description=f"Average {margin_label} margin"),
                        *_cond_outputs(),
                    ),
                )
            if is_change and len(target_periods) >= 2:
                op_name = f"{margin_label}_margin_change"
                return _CompiledOp(
                    operation=op_name,
                    category="comparison",
                    metric_definition=f"{margin_label}_margin",
                    format_kind="percentage_points",
                    periods=target_periods,
                    inputs=tuple(inputs),
                    outputs=(
                        PlanOutputObligation(output_id=op_name, kind="numeric_result", description=f"{margin_label.title()} margin change in percentage points"),
                        PlanOutputObligation(output_id="direction", kind="direction", description="Direction of margin change"),
                        *_cond_outputs(),
                    ),
                )
            return _CompiledOp(
                operation=f"{margin_label}_margin",
                category="calculation",
                metric_definition=f"{margin_label}_margin",
                format_kind="percent",
                periods=target_periods,
                inputs=tuple(inputs),
                outputs=(
                    PlanOutputObligation(output_id=f"{margin_label}_margin", kind="numeric_result", description=f"{margin_label.title()} margin"),
                    *_cond_outputs(),
                ),
            )

    # 12. Segment / product category / cash flow ranking (preserving exclusions)
    if re.search(r"\b(?:which|what)\b.*\b(?:segment|business\s+line|product\s+categor|cash\s+flow|region)\b", low) and re.search(
        r"\b(?:most|least|highest|lowest|largest|smallest|best|worst|fastest|slowest|biggest|top|bottom|dragged)\b", low
    ):
        dims: list[str] = []
        if re.search(r"\bsegment|business\s+line\b", low):
            dims.append("segment")
        if re.search(r"\bproduct\s+categor", low):
            dims.append("product_category")
        if re.search(r"\bdomestic|international|geographic|region\b", low):
            dims.append("geography")
        if re.search(r"\bcash\s+flow\b", low):
            dims.append("cash_flow_category")
        ambiguity: list[str] = []
        if re.search(r"\bbest\b", low) and "product_category" in dims:
            ambiguity.append("best_category_can_mean_revenue_share_or_comparable_growth")
        return _CompiledOp(
            operation="ranking",
            category="ranking",
            metric_definition="segment_ranking" if "segment" in dims else (dims[0] if dims else "ranking"),
            format_kind="text",
            periods=periods,
            dimensions=tuple(dims),
            ambiguity=tuple(ambiguity),
            inputs=(
                _slot(
                    "cash_flow_categories" if "cash_flow_category" in dims else "segment_performance",
                    latest_fy,
                    "cash_flow_statement" if "cash_flow_category" in dims else "segment_table",
                    "consolidated" if "cash_flow_category" in dims else "segment",
                ),
            ),
            outputs=(
                PlanOutputObligation(output_id="winner", kind="ranking_winner", description="Identify ranked winner across complete eligible candidate set"),
                *_cond_outputs(),
            ),
        )

    # 13. Acquisition / product / region / securities list
    if re.search(r"\b(?:acquisitions?|acquired|businesses\s+acquired)\b", low):
        return _CompiledOp(
            operation="acquisitions_list",
            category="list",
            metric_definition="acquisitions",
            format_kind="text",
            periods=periods,
            inputs=(_slot("acquisitions", latest_fy, "disclosure"),),
            outputs=(
                PlanOutputObligation(output_id="acquisitions_list", kind="entity_list", description="Complete list of qualifying acquisitions in period"),
                *_cond_outputs(),
            ),
        )

    # 14. Customer concentration
    if re.search(r"\b(?:primary|major|key|largest)\s+customers?\b|\bcustomer\s+concentration\b|\bsingle\s+customer\b|\b10%\s+of\s+(?:total\s+)?(?:revenue|net\s+sales)\b", low):
        return _CompiledOp(
            operation="customer_concentration",
            category="disclosure" if False else "lookup",
            metric_definition="customer_concentration",
            format_kind="text",
            periods=periods,
            inputs=(_slot("customer_concentration", latest_fy, "disclosure"),),
            outputs=(
                PlanOutputObligation(output_id="customer_disclosure", kind="direct_answer", description="Realized customer concentration disclosure"),
                *_cond_outputs(),
            ),
        )

    # 15. Remaining expected cost / separation cost
    if re.search(r"\b(?:remaining|left\s+to\s+be\s+incurred|expected\s+to\s+be\s+incurred)\b", low) and re.search(
        r"\b(?:cost|expense|separation|spin[\s-]?off|restructuring)\b", low
    ):
        return _CompiledOp(
            operation="remaining_expected_cost",
            category="calculation",
            metric_definition="remaining_expected_cost",
            format_kind="amount",
            periods=periods,
            inputs=(_slot("expected_separation_cost", latest_fy, "disclosure"),),
            outputs=(
                PlanOutputObligation(output_id="remaining_cost", kind="numeric_result", description="Remaining estimated cost"),
                *_cond_outputs(),
            ),
        )

    return None


def _compile_fallback_op(ctx: _PlanCompileContext) -> _CompiledOp:
    from src.decision.financial_question_plan import FormatKind, OperationCategory, PlanOutputObligation, _CompiledOp
    normalized = ctx.normalized
    low = ctx.low
    requirements = ctx.requirements
    capability = ctx.capability
    exclusions = ctx.exclusions
    conditionals = ctx.conditionals
    periods = ctx.periods
    fy_years = ctx.fy_years
    latest_fy = ctx.latest_fy
    prior_fy = ctx.prior_fy
    _slot = ctx.slot
    _cond_outputs = ctx.cond_outputs

    # 16. Fallback to existing requirements / capability decision
    if capability is not None and capability.supported and capability.match is not None:
        cap_op = capability.operation_id or capability.match.operation_id
        cat: OperationCategory = "lookup"
        if cap_op in {"quick_ratio", "quick_ratio_change", "user_defined_ratio", "effective_tax_rate_change"}:
            cat = "calculation"
        elif cap_op in {"cash_flow_category_ranking", "balance_sheet_category_ranking", "note_member_ranking", "segment_ebitdar_share"}:
            cat = "ranking"
        elif cap_op in {"debt_movement", "segment_sales_comparison"}:
            cat = "comparison"
        elif cap_op in {"acquisitions_disclosure", "geographic_regions_disclosure", "registered_debt_securities"}:
            cat = "list"
        return _CompiledOp(
            operation=cap_op,
            category=cat,
            metric_definition=cap_op,
            format_kind="text",
            periods=capability.match.periods or periods,
            inputs=tuple(_slot(ev.metric_id, ev.period) for ev in requirements.evidence),
            outputs=(
                PlanOutputObligation(output_id="direct_answer", kind="direct_answer", description=f"Answer {cap_op}"),
                *_cond_outputs(),
            ),
        )

    op = requirements.operations[0].operation if requirements.operations else "lookup"
    cat_map: dict[str, OperationCategory] = {
        "lookup": "lookup",
        "growth": "comparison",
        "compare": "comparison",
        "difference": "calculation",
        "ratio": "calculation",
        "percentage": "calculation",
        "average": "calculation",
        "explain": "explanation",
        "working_capital": "calculation",
        "inventory_turnover": "calculation",
        "mean_annual_ratio": "calculation",
        "unadjusted_ebitda": "calculation",
        "ebitda_margin": "calculation",
        "ebitda_less_capex": "calculation",
    }
    category = cat_map.get(op, "lookup")
    if re.search(r"\b(?:why|what\s+drove|drivers?|reasons?)\b", low):
        category = "explanation"
    elif re.search(r"\b(?:did|has|is|are|was|were)\b", low[:25]) and re.search(
        r"\b(?:healthy|capital\s+intensive|high\s+growth|consistent|meaningful)\b", low
    ):
        category = "assessment"

    metric_def = requirements.metrics[0].metric_id if requirements.metrics else None
    fmt: FormatKind = "percent" if op in {"growth", "percentage", "mean_annual_ratio", "ebitda_margin"} else (
        "ratio" if op in {"ratio", "inventory_turnover"} else (
            "amount" if requirements.metrics and requirements.metrics[0].quantitative else "text"
        )
    )
    return _CompiledOp(
        operation=op,
        category=category,
        metric_definition=metric_def,
        format_kind=fmt,
        periods=periods,
        inputs=tuple(_slot(ev.metric_id, ev.period) for ev in requirements.evidence),
        outputs=(
            PlanOutputObligation(output_id="direct_answer", kind="direct_answer", description=f"Direct answer for {op}"),
            *_cond_outputs(),
        ),
    )




def compile_operation_rules(ctx: _PlanCompileContext) -> _CompiledOp:
    for compiler in (
        _compile_direct_and_disclosure_ops,
        _compile_liquidity_and_efficiency_ops,
        _compile_profitability_and_ranking_ops,
    ):
        compiled = compiler(ctx)
        if compiled is not None:
            return compiled
    return _compile_fallback_op(ctx)
