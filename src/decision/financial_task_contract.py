"""Machine-readable FinancialTaskContract and central operation registry (WP1 / Section 3).

Ensures that the financial question compiler, operation engine, specialist graph,
disclosure readers, risk assessor, and completeness verifier share ONE explicit
definition of every financial task, its required outputs, and its execution path.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any, Literal, Sequence

from pydantic import BaseModel, ConfigDict, Field

TASK_CONTRACT_VERSION = "fisco-task-contract-v1"

ExecutionLayer = Literal[
    "financial_operation_engine",
    "sec_disclosure_reader",
    "filing_passages",
    "sec_capability_ops",
    "specialist_graph",
]

MissingInfoPolicy = Literal[
    "abstain_if_missing",
    "partial_with_limitation",
    "zero_if_absent_on_statement",
    "bounded_negative_disclosure",
]


@dataclass(frozen=True)
class OperationSpec:
    """Single source of truth for one supported financial operation family."""

    operation_id: str
    financial_category: str
    required_metrics: tuple[str, ...]
    period_requirements: str  # "single", "single_plus_opening", "comparative_two", "multi_year", "schedule", "any"
    required_outputs: tuple[str, ...]
    execution_layer: ExecutionLayer
    presentation_kind: str
    verification_requirements: tuple[str, ...]
    required_evidence_roles: tuple[str, ...] = ("primary_statement_cell",)


class FinancialTaskContract(BaseModel):
    """Persistent task contract carried through retrieval, calculation, verification, and rendering."""

    model_config = ConfigDict(frozen=True)

    primary_operation: str = Field(min_length=1)
    required_outputs: tuple[str, ...] = ()
    required_financial_metrics: tuple[str, ...] = ()
    required_periods: tuple[str, ...] = ()
    required_opening_periods: tuple[str, ...] = ()
    entity_scope: tuple[str, ...] = ()
    statement_scope: tuple[str, ...] = ()
    accounting_basis: str | None = None
    comparison_direction: str | None = None
    requested_currency: str | None = None
    requested_scale: str | None = None
    requested_precision: int | None = None
    required_qualitative_components: tuple[str, ...] = ()
    required_evidence_roles: tuple[str, ...] = ()
    permitted_interpretations: tuple[str, ...] = ()
    missing_information_policy: MissingInfoPolicy = "abstain_if_missing"
    filing_period_scope: tuple[str, ...] = ()
    target_payment_years: tuple[int, ...] = ()


class TaskCompletionAudit(BaseModel):
    """Explicit verification of whether a candidate answer satisfies its FinancialTaskContract."""

    model_config = ConfigDict(frozen=True)

    complete: bool
    required_outputs: tuple[str, ...] = ()
    satisfied_outputs: tuple[str, ...] = ()
    missing_outputs: tuple[str, ...] = ()
    recovery_strategy: str | None = None


# Central Operation Registry covering every calculation, comparison, ranking, negative, and disclosure family.
OPERATION_SPECS: dict[str, OperationSpec] = {
    # --- Core Financial Calculations (Group A & existing) ---
    "fixed_asset_turnover": OperationSpec(
        operation_id="fixed_asset_turnover",
        financial_category="calculation",
        required_metrics=("revenue", "net_property_plant_equipment"),
        period_requirements="single_plus_opening",
        required_outputs=("fixed_asset_turnover_ratio", "average_net_ppe", "supporting_operands"),
        execution_layer="financial_operation_engine",
        presentation_kind="ratio",
        verification_requirements=("terminal_calculation", "opening_and_closing_balance", "positive_denominator"),
    ),
    "total_asset_turnover": OperationSpec(
        operation_id="total_asset_turnover",
        financial_category="calculation",
        required_metrics=("revenue", "total_assets"),
        period_requirements="single_plus_opening",
        required_outputs=("total_asset_turnover_ratio", "average_total_assets", "supporting_operands"),
        execution_layer="financial_operation_engine",
        presentation_kind="ratio",
        verification_requirements=("terminal_calculation", "opening_and_closing_balance", "positive_denominator"),
    ),
    "cash_conversion_cycle": OperationSpec(
        operation_id="cash_conversion_cycle",
        financial_category="calculation",
        required_metrics=("revenue", "cost_of_revenue", "net_inventory", "current_net_accounts_receivable", "accounts_payable"),
        period_requirements="single_plus_opening",
        required_outputs=("cash_conversion_cycle_days", "dio_days", "dso_days", "dpo_days"),
        execution_layer="financial_operation_engine",
        presentation_kind="days",
        verification_requirements=("terminal_calculation", "all_three_submetrics_present"),
    ),
    "dpo": OperationSpec(
        operation_id="dpo",
        financial_category="calculation",
        required_metrics=("cost_of_revenue", "net_inventory", "accounts_payable"),
        period_requirements="single_plus_opening",
        required_outputs=("dpo_days", "average_accounts_payable", "estimated_purchases"),
        execution_layer="financial_operation_engine",
        presentation_kind="days",
        verification_requirements=("terminal_calculation", "positive_economic_cost_magnitude"),
    ),
    "dio": OperationSpec(
        operation_id="dio",
        financial_category="calculation",
        required_metrics=("cost_of_revenue", "net_inventory"),
        period_requirements="single_plus_opening",
        required_outputs=("dio_days", "average_inventory"),
        execution_layer="financial_operation_engine",
        presentation_kind="days",
        verification_requirements=("terminal_calculation", "positive_economic_cost_magnitude"),
    ),
    "dso": OperationSpec(
        operation_id="dso",
        financial_category="calculation",
        required_metrics=("revenue", "current_net_accounts_receivable"),
        period_requirements="single_plus_opening",
        required_outputs=("dso_days", "average_receivables"),
        execution_layer="financial_operation_engine",
        presentation_kind="days",
        verification_requirements=("terminal_calculation", "positive_denominator"),
    ),
    "inventory_turnover": OperationSpec(
        operation_id="inventory_turnover",
        financial_category="calculation",
        required_metrics=("cost_of_revenue", "net_inventory"),
        period_requirements="single_plus_opening",
        required_outputs=("inventory_turnover_ratio", "supporting_operands", "methodology_disclosure"),
        execution_layer="financial_operation_engine",
        presentation_kind="ratio",
        verification_requirements=("terminal_calculation", "positive_economic_cost_magnitude"),
    ),
    "roa": OperationSpec(
        operation_id="roa",
        financial_category="calculation",
        required_metrics=("net_income", "total_assets"),
        period_requirements="single_plus_opening",
        required_outputs=("roa_value", "income_basis_disclosure", "average_total_assets"),
        execution_layer="financial_operation_engine",
        presentation_kind="ratio",
        verification_requirements=("terminal_calculation", "attributable_vs_consolidated_disclosed"),
    ),
    "revenue_growth": OperationSpec(
        operation_id="revenue_growth",
        financial_category="comparison",
        required_metrics=("revenue",),
        period_requirements="comparative_two",
        required_outputs=("revenue_growth_percent", "prior_and_current_revenue"),
        execution_layer="financial_operation_engine",
        presentation_kind="percent",
        verification_requirements=("terminal_calculation", "chronological_period_binding"),
    ),
    "revenue_cagr": OperationSpec(
        operation_id="revenue_cagr",
        financial_category="calculation",
        required_metrics=("revenue",),
        period_requirements="comparative_two",
        required_outputs=("revenue_cagr_percent", "start_and_end_revenue"),
        execution_layer="financial_operation_engine",
        presentation_kind="percent",
        verification_requirements=("terminal_calculation", "chronological_period_binding", "positive_denominator"),
    ),
    "free_cash_flow": OperationSpec(
        operation_id="free_cash_flow",
        financial_category="calculation",
        required_metrics=("cash_from_operations", "capital_expenditures"),
        period_requirements="single",
        required_outputs=("free_cash_flow_amount", "supporting_operands"),
        execution_layer="financial_operation_engine",
        presentation_kind="amount",
        verification_requirements=("terminal_calculation", "cash_flow_outflow_sign_normalized"),
    ),
    "operating_income_growth": OperationSpec(
        operation_id="operating_income_growth",
        financial_category="comparison",
        required_metrics=("operating_income",),
        period_requirements="comparative_two",
        required_outputs=("operating_income_growth_percent",),
        execution_layer="financial_operation_engine",
        presentation_kind="percent",
        verification_requirements=("terminal_calculation",),
    ),
    "gross_margin_profile": OperationSpec(
        operation_id="gross_margin_profile",
        financial_category="comparison",
        required_metrics=("gross_profit", "revenue"),
        period_requirements="comparative_two",
        required_outputs=("direct_direction_conclusion", "gross_profit_values", "gross_margin_comparison"),
        execution_layer="financial_operation_engine",
        presentation_kind="percentage_points",
        verification_requirements=("terminal_calculation", "subtotal_reconciled"),
    ),
    "working_capital": OperationSpec(
        operation_id="working_capital",
        financial_category="calculation",
        required_metrics=("current_assets", "current_liabilities"),
        period_requirements="single",
        required_outputs=("working_capital_amount", "operating_working_capital_reconciliation"),
        execution_layer="financial_operation_engine",
        presentation_kind="amount",
        verification_requirements=("terminal_calculation", "definition_reconciliation"),
    ),
    "operating_working_capital": OperationSpec(
        operation_id="operating_working_capital",
        financial_category="calculation",
        required_metrics=("current_assets", "current_liabilities"),
        period_requirements="single",
        required_outputs=("operating_working_capital_amount", "conventional_working_capital_amount"),
        execution_layer="financial_operation_engine",
        presentation_kind="amount",
        verification_requirements=("terminal_calculation", "line_item_classification"),
    ),
    "capital_intensity": OperationSpec(
        operation_id="capital_intensity",
        financial_category="assessment",
        required_metrics=("total_assets", "revenue"),
        period_requirements="single",
        required_outputs=("direct_assessment", "asset_to_revenue_ratio", "asset_composition_context"),
        execution_layer="financial_operation_engine",
        presentation_kind="ratio",
        verification_requirements=("terminal_calculation", "supporting_productivity_context"),
    ),
    "effective_tax_rate_comparison": OperationSpec(
        operation_id="effective_tax_rate_comparison",
        financial_category="comparison",
        required_metrics=("income_tax_expense", "pretax_income"),
        period_requirements="comparative_two",
        required_outputs=("prior_etr", "current_etr", "etr_change_and_sign_disclosure"),
        execution_layer="financial_operation_engine",
        presentation_kind="percentage_points",
        verification_requirements=("terminal_calculation", "sign_convention_disclosed"),
    ),
    # --- Structured Notes, Rankings, & Schedules (Group B) ---
    "revenue_concentration": OperationSpec(
        operation_id="revenue_concentration",
        financial_category="assessment",
        required_metrics=("revenue",),
        period_requirements="single",
        required_outputs=("direct_threshold_conclusion", "qualifying_categories", "consolidated_revenue_denominator"),
        execution_layer="filing_passages",
        presentation_kind="text",
        verification_requirements=("complete_segment_universe", "threshold_comparison"),
        required_evidence_roles=("segment_table", "primary_statement_cell"),
    ),
    "derivative_notional_ranking": OperationSpec(
        operation_id="derivative_notional_ranking",
        financial_category="ranking",
        required_metrics=("derivative_notional",),
        period_requirements="single",
        required_outputs=("winning_instrument", "winning_notional_amount", "complete_instrument_universe"),
        execution_layer="filing_passages",
        presentation_kind="amount",
        verification_requirements=("complete_ranking_universe", "notional_not_fair_value"),
        required_evidence_roles=("note_table",),
    ),
    "future_benefit_payment": OperationSpec(
        operation_id="future_benefit_payment",
        financial_category="lookup",
        required_metrics=("future_benefit_payments",),
        period_requirements="schedule",
        required_outputs=("pension_benefit_amount", "healthcare_life_benefit_amount", "target_payment_year"),
        execution_layer="filing_passages",
        presentation_kind="amount",
        verification_requirements=("future_schedule_disclosed_in_historical_filing",),
        required_evidence_roles=("note_table",),
    ),
    "debt_movement": OperationSpec(
        operation_id="debt_movement",
        financial_category="comparison",
        required_metrics=("total_debt",),
        period_requirements="comparative_two",
        required_outputs=("direct_direction_conclusion", "prior_total_debt", "current_total_debt", "exact_debt_change"),
        execution_layer="filing_passages",
        presentation_kind="amount",
        verification_requirements=("exact_reconciled_debt_note_preferred",),
        required_evidence_roles=("note_table", "primary_statement_cell"),
    ),
    "quarterly_expenditure_share": OperationSpec(
        operation_id="quarterly_expenditure_share",
        financial_category="calculation",
        required_metrics=("share_repurchases",),
        period_requirements="single",
        required_outputs=("quarterly_share_percent", "quarterly_amount", "annual_amount"),
        execution_layer="filing_passages",
        presentation_kind="percent",
        verification_requirements=("fiscal_year_label_reconciled", "terminal_calculation"),
        required_evidence_roles=("disclosure_passage", "note_table"),
    ),
    # --- Disclosures, Negative Evidence, & Narrative Reasoning (Groups C & D) ---
    "expense_driver_explanation": OperationSpec(
        operation_id="expense_driver_explanation",
        financial_category="explanation",
        required_metrics=("expense_drivers",),
        period_requirements="single",
        required_outputs=("primary_drivers", "material_offsets", "fiscal_period_alignment"),
        execution_layer="filing_passages",
        presentation_kind="text",
        verification_requirements=("management_explanation_cited",),
        required_evidence_roles=("management_explanation",),
    ),
    "expense_component_direction": OperationSpec(
        operation_id="expense_component_direction",
        financial_category="comparison",
        required_metrics=("expense_component_direction",),
        period_requirements="single",
        required_outputs=("component_direction", "component_driver_citation", "distinction_from_aggregate"),
        execution_layer="filing_passages",
        presentation_kind="text",
        verification_requirements=("component_independent_of_aggregate",),
        required_evidence_roles=("management_explanation",),
    ),
    "statement_line_absence": OperationSpec(
        operation_id="statement_line_absence",
        financial_category="lookup",
        required_metrics=("statement_line_check",),
        period_requirements="single",
        required_outputs=("zero_if_absent_result", "income_statement_inspection_citation"),
        execution_layer="filing_passages",
        presentation_kind="amount",
        verification_requirements=("complete_statement_inspected",),
        required_evidence_roles=("primary_statement_cell",),
    ),
    "production_guidance": OperationSpec(
        operation_id="production_guidance",
        financial_category="explanation",
        required_metrics=("production_guidance",),
        period_requirements="single",
        required_outputs=("disclosed_production_rates", "program_outlook_summary", "uncertainty_qualification"),
        execution_layer="filing_passages",
        presentation_kind="text",
        verification_requirements=("disclosed_management_forecast_only",),
        required_evidence_roles=("management_explanation",),
    ),
    "business_cyclicality": OperationSpec(
        operation_id="business_cyclicality",
        financial_category="assessment",
        required_metrics=("business_cyclicality",),
        period_requirements="single",
        required_outputs=("direct_yes_no_conclusion", "cyclicality_drivers"),
        execution_layer="filing_passages",
        presentation_kind="text",
        verification_requirements=("direct_conclusion",),
        required_evidence_roles=("disclosure_passage",),
    ),
    "executive_experience_assessment": OperationSpec(
        operation_id="executive_experience_assessment",
        financial_category="assessment",
        required_metrics=("executive_experience",),
        period_requirements="any",
        required_outputs=("direct_yes_no_conclusion", "prior_role_and_company", "business_model_similarity"),
        execution_layer="filing_passages",
        presentation_kind="text",
        verification_requirements=("business_model_similarity_evaluated",),
        required_evidence_roles=("disclosure_passage",),
    ),
    "voting_results_comparison": OperationSpec(
        operation_id="voting_results_comparison",
        financial_category="ranking",
        required_metrics=("shareholder_voting_results",),
        period_requirements="any",
        required_outputs=("direct_yes_no_conclusion", "highest_opposition_nominee", "vote_count_comparison"),
        execution_layer="filing_passages",
        presentation_kind="text",
        verification_requirements=("complete_nominee_universe",),
        required_evidence_roles=("note_table", "disclosure_passage"),
    ),
    "legal_proceedings_disclosure": OperationSpec(
        operation_id="legal_proceedings_disclosure",
        financial_category="explanation",
        required_metrics=("legal_proceedings",),
        period_requirements="any",
        required_outputs=("direct_assessment", "material_legal_matters", "status_and_settlements"),
        execution_layer="filing_passages",
        presentation_kind="text",
        verification_requirements=("multi_matter_coverage",),
        required_evidence_roles=("disclosure_passage",),
    ),
    "customer_concentration": OperationSpec(
        operation_id="customer_concentration",
        financial_category="lookup",
        required_metrics=("customer_concentration",),
        period_requirements="single",
        required_outputs=("primary_customer_categories", "concentration_percentage_if_disclosed"),
        execution_layer="filing_passages",
        presentation_kind="text",
        verification_requirements=("concentration_percentage_retrieved",),
        required_evidence_roles=("disclosure_passage",),
    ),
    "acquisitions_list": OperationSpec(
        operation_id="acquisitions_list",
        financial_category="list",
        required_metrics=("acquisitions",),
        period_requirements="any",
        required_outputs=("acquisitions_summary_or_bounded_absence", "cash_flow_reconciliation"),
        execution_layer="filing_passages",
        presentation_kind="text",
        verification_requirements=("cash_flow_and_notes_checked",),
        required_evidence_roles=("disclosure_passage", "primary_statement_cell"),
    ),
    "registered_debt_securities": OperationSpec(
        operation_id="registered_debt_securities",
        financial_category="list",
        required_metrics=("registered_securities",),
        period_requirements="any",
        required_outputs=("registered_debt_list_or_equity_only_confirmation",),
        execution_layer="sec_disclosure_reader",
        presentation_kind="text",
        verification_requirements=("complete_section_12b_table_inspected",),
        required_evidence_roles=("disclosure_passage",),
    ),
    "transaction_status": OperationSpec(
        operation_id="transaction_status",
        financial_category="explanation",
        required_metrics=("transaction_status",),
        period_requirements="single",
        required_outputs=("chronology_distinction", "transaction_name", "post_completion_costs_context"),
        execution_layer="filing_passages",
        presentation_kind="text",
        verification_requirements=("no_truncated_entity_name",),
        required_evidence_roles=("disclosure_passage",),
    ),
}


def build_task_contract(
    *,
    operation: str,
    periods: tuple[str, ...],
    opening_periods: tuple[str, ...],
    entity_scope: tuple[str, ...],
    source_constraints: tuple[str, ...],
    required_input_metrics: tuple[str, ...],
    required_output_ids: tuple[str, ...],
    currency: str | None = None,
    scale: str | None = None,
    precision: int | None = None,
    accounting_basis: str | None = None,
    comparison_direction: str | None = None,
    alternative_interpretations: tuple[str, ...] = (),
    filing_period_scope: tuple[str, ...] = (),
    target_payment_years: tuple[int, ...] = (),
) -> FinancialTaskContract:
    spec = OPERATION_SPECS.get(operation)
    missing_policy: MissingInfoPolicy = "abstain_if_missing"
    if operation == "statement_line_absence":
        missing_policy = "zero_if_absent_on_statement"
    elif operation in {"acquisitions_list", "registered_debt_securities", "transaction_status"}:
        missing_policy = "bounded_negative_disclosure"
    elif operation in {"expense_driver_explanation", "legal_proceedings_disclosure", "production_guidance"}:
        missing_policy = "partial_with_limitation"

    qual_components: list[str] = []
    if operation in {"expense_driver_explanation", "revenue_drivers"}:
        qual_components.extend(["management_drivers", "offsets"])
    elif operation == "expense_component_direction":
        qual_components.extend(["specific_component_direction", "aggregate_vs_component_distinction"])
    elif operation == "capital_intensity":
        qual_components.extend(["direct_assessment", "asset_composition_interpretation"])
    elif operation in {"business_cyclicality", "executive_experience_assessment", "voting_results_comparison"}:
        qual_components.append("direct_yes_no_conclusion")

    return FinancialTaskContract(
        primary_operation=operation,
        required_outputs=spec.required_outputs if spec else required_output_ids,
        required_financial_metrics=spec.required_metrics if spec else required_input_metrics,
        required_periods=periods,
        required_opening_periods=opening_periods,
        entity_scope=entity_scope,
        statement_scope=source_constraints,
        accounting_basis=accounting_basis,
        comparison_direction=comparison_direction,
        requested_currency=currency,
        requested_scale=scale,
        requested_precision=precision,
        required_qualitative_components=tuple(qual_components),
        required_evidence_roles=spec.required_evidence_roles if spec else ("primary_statement_cell",),
        permitted_interpretations=alternative_interpretations,
        missing_information_policy=missing_policy,
        filing_period_scope=filing_period_scope or periods,
        target_payment_years=target_payment_years,
    )


def evaluate_task_completion(
    contract: FinancialTaskContract,
    *,
    answer: str,
    status: str,
    has_terminal_calculation: bool = False,
    evidence_count: int = 0,
) -> TaskCompletionAudit:
    """Verify whether a rendered candidate satisfies every output obligation of its FinancialTaskContract."""
    text = (answer or "").strip()
    low = text.casefold()
    satisfied: list[str] = []
    missing: list[str] = []
    spec = OPERATION_SPECS.get(contract.primary_operation)

    if status not in {"VERIFIED", "PARTIAL"} or not text or evidence_count == 0:
        return TaskCompletionAudit(
            complete=False,
            required_outputs=contract.required_outputs,
            satisfied_outputs=(),
            missing_outputs=contract.required_outputs or ("supported_answer",),
            recovery_strategy="retrieve_missing_evidence_and_retry",
        )

    is_calc_op = bool(spec and spec.financial_category in {"calculation", "comparison"}) and contract.primary_operation not in {
        "expense_component_direction",
    }
    for out_id in contract.required_outputs:
        ok = True
        if out_id in {
            "fixed_asset_turnover_ratio",
            "total_asset_turnover_ratio",
            "cash_conversion_cycle_days",
            "dpo_days",
            "dio_days",
            "dso_days",
            "inventory_turnover_ratio",
            "roa_value",
            "revenue_growth_percent",
            "working_capital_amount",
            "operating_working_capital_amount",
            "asset_to_revenue_ratio",
            "quarterly_share_percent",
            "exact_debt_change",
        }:
            ok = has_terminal_calculation and bool(re.search(r"\d", text))
        elif out_id in {"direct_yes_no_conclusion", "direct_assessment", "direct_threshold_conclusion", "direct_direction_conclusion"}:
            ok = bool(re.match(r"^\s*(?:yes|no|increase|decrease|higher|lower|improving|declining|not\s+applicable)\b", low))
        elif out_id == "complete_instrument_universe":
            ok = len(re.findall(r"\$?\d[\d,]*(?:\.\d+)?\s*(?:million|billion)?", text)) >= 2
        elif out_id == "primary_drivers":
            ok = bool(re.search(r"\b(?:driven|due\s+to|reflect|leverage|offset|higher|lower|increase|decrease|opening|expansion|launch)\b", low))
        elif is_calc_op and out_id.endswith(("_days", "_ratio", "_percent", "_amount")):
            ok = bool(re.search(r"\d", text))
        if ok:
            satisfied.append(out_id)
        else:
            missing.append(out_id)

    recovery = None
    if missing:
        if is_calc_op and not has_terminal_calculation:
            recovery = "execute_deterministic_calculation_or_numerical_planner"
        elif any("driver" in m or "explanation" in m or "matter" in m for m in missing):
            recovery = "retrieve_disclosure_narrative_and_run_analyst"
        else:
            recovery = "targeted_evidence_recovery_and_reviewer"

    return TaskCompletionAudit(
        complete=len(missing) == 0 and status == "VERIFIED",
        required_outputs=contract.required_outputs,
        satisfied_outputs=tuple(satisfied),
        missing_outputs=tuple(missing),
        recovery_strategy=recovery,
    )


def validate_operation_registry(
    engine_ops: Sequence[str],
    passage_ops: Sequence[str],
    disclosure_ops: Sequence[str],
) -> list[str]:
    """Automated registry consistency check: every registered operation must have a reachable handler."""
    eng = set(engine_ops)
    pas = set(passage_ops)
    dis = set(disclosure_ops)
    errors: list[str] = []
    for op_id, spec in OPERATION_SPECS.items():
        if spec.execution_layer == "financial_operation_engine" and op_id not in eng:
            errors.append(f"Operation '{op_id}' declares financial_operation_engine but is not registered there")
        elif spec.execution_layer == "filing_passages" and op_id not in pas:
            errors.append(f"Operation '{op_id}' declares filing_passages but is not registered there")
        elif spec.execution_layer == "sec_disclosure_reader" and op_id not in dis:
            errors.append(f"Operation '{op_id}' declares sec_disclosure_reader but is not registered there")
    return errors
