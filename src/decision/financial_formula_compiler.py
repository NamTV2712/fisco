"""Restricted general financial formula compiler and typed Decimal AST evaluator (Section 4 / WP3).

Compiles explicit user-provided financial formula definitions and standard
compound financial definitions into typed calculation trees evaluated strictly
with Decimal arithmetic over verified financial cell IDs.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from decimal import Decimal, DivisionByZero, InvalidOperation
from typing import Literal, Mapping

FORMULA_COMPILER_VERSION = "fisco-formula-compiler-v1"

FormulaOp = Literal["ADD", "SUBTRACT", "MULTIPLY", "DIVIDE", "AVERAGE", "ABS", "CELL_REF", "CONSTANT"]


@dataclass(frozen=True)
class FormulaNode:
    """Typed node in a bounded financial formula AST."""

    op: FormulaOp
    metric_id: str | None = None
    period_role: Literal["current", "opening", "prior", "quarterly", "annual"] = "current"
    constant: Decimal | None = None
    children: tuple["FormulaNode", ...] = ()
    label: str = ""


@dataclass(frozen=True)
class CompiledFormula:
    """Compiled formula definition with precedence metadata and dependency list."""

    formula_id: str
    root: FormulaNode
    required_slots: tuple[tuple[str, str], ...]  # (metric_id, period_role)
    output_unit: Literal["ratio", "percent", "days", "amount"]
    source: Literal["explicit_user_definition", "standard_financial_formula"]
    formula_text: str


@dataclass(frozen=True)
class FormulaEvalResult:
    """Exact Decimal evaluation result with full node trace."""

    succeeded: bool
    value: Decimal | None = None
    formula_rendered: str = ""
    used_cell_ids: tuple[str, ...] = ()
    missing_slots: tuple[str, ...] = ()
    error: str | None = None


def _cell(metric: str, role: Literal["current", "opening", "prior", "quarterly", "annual"] = "current") -> FormulaNode:
    return FormulaNode(op="CELL_REF", metric_id=metric, period_role=role, label=f"{metric}({role})")


def _const(val: str, label: str = "") -> FormulaNode:
    return FormulaNode(op="CONSTANT", constant=Decimal(val), label=label or val)


def _avg(metric: str) -> FormulaNode:
    return FormulaNode(
        op="AVERAGE",
        children=(_cell(metric, "opening"), _cell(metric, "current")),
        label=f"avg({metric})",
    )


def build_standard_formula(operation: str) -> CompiledFormula | None:
    """Return the canonical typed calculation tree for a supported financial operation."""
    if operation == "fixed_asset_turnover":
        root = FormulaNode(
            op="DIVIDE",
            children=(_cell("revenue", "current"), _avg("net_property_plant_equipment")),
            label="fixed_asset_turnover",
        )
        return CompiledFormula(
            formula_id="fixed_asset_turnover",
            root=root,
            required_slots=(
                ("revenue", "current"),
                ("net_property_plant_equipment", "opening"),
                ("net_property_plant_equipment", "current"),
            ),
            output_unit="ratio",
            source="standard_financial_formula",
            formula_text="Revenue / average(Opening Net PP&E, Closing Net PP&E)",
        )
    if operation == "total_asset_turnover":
        root = FormulaNode(
            op="DIVIDE",
            children=(_cell("revenue", "current"), _avg("total_assets")),
            label="total_asset_turnover",
        )
        return CompiledFormula(
            formula_id="total_asset_turnover",
            root=root,
            required_slots=(
                ("revenue", "current"),
                ("total_assets", "opening"),
                ("total_assets", "current"),
            ),
            output_unit="ratio",
            source="standard_financial_formula",
            formula_text="Revenue / average(Opening Total Assets, Closing Total Assets)",
        )
    if operation == "dio":
        root = FormulaNode(
            op="MULTIPLY",
            children=(
                _const("365"),
                FormulaNode(
                    op="DIVIDE",
                    children=(_avg("net_inventory"), FormulaNode(op="ABS", children=(_cell("cost_of_revenue", "current"),))),
                ),
            ),
            label="dio",
        )
        return CompiledFormula(
            formula_id="dio",
            root=root,
            required_slots=(("cost_of_revenue", "current"), ("net_inventory", "opening"), ("net_inventory", "current")),
            output_unit="days",
            source="standard_financial_formula",
            formula_text="365 * average(Opening Inventory, Closing Inventory) / abs(COGS)",
        )
    if operation == "dso":
        root = FormulaNode(
            op="MULTIPLY",
            children=(
                _const("365"),
                FormulaNode(
                    op="DIVIDE",
                    children=(_avg("current_net_accounts_receivable"), _cell("revenue", "current")),
                ),
            ),
            label="dso",
        )
        return CompiledFormula(
            formula_id="dso",
            root=root,
            required_slots=(
                ("revenue", "current"),
                ("current_net_accounts_receivable", "opening"),
                ("current_net_accounts_receivable", "current"),
            ),
            output_unit="days",
            source="standard_financial_formula",
            formula_text="365 * average(Opening Receivables, Closing Receivables) / Revenue",
        )
    if operation == "dpo":
        purchases = FormulaNode(
            op="SUBTRACT",
            children=(
                FormulaNode(
                    op="ADD",
                    children=(
                        FormulaNode(op="ABS", children=(_cell("cost_of_revenue", "current"),)),
                        _cell("net_inventory", "current"),
                    ),
                ),
                _cell("net_inventory", "opening"),
            ),
            label="purchases",
        )
        root = FormulaNode(
            op="MULTIPLY",
            children=(
                _const("365"),
                FormulaNode(op="DIVIDE", children=(_avg("accounts_payable"), purchases)),
            ),
            label="dpo",
        )
        return CompiledFormula(
            formula_id="dpo",
            root=root,
            required_slots=(
                ("cost_of_revenue", "current"),
                ("net_inventory", "opening"),
                ("net_inventory", "current"),
                ("accounts_payable", "opening"),
                ("accounts_payable", "current"),
            ),
            output_unit="days",
            source="standard_financial_formula",
            formula_text="365 * average(Opening AP, Closing AP) / (abs(COGS) + Closing Inventory - Opening Inventory)",
        )
    if operation == "cash_conversion_cycle":
        dio = build_standard_formula("dio")
        dso = build_standard_formula("dso")
        dpo = build_standard_formula("dpo")
        assert dio and dso and dpo
        root = FormulaNode(
            op="SUBTRACT",
            children=(FormulaNode(op="ADD", children=(dio.root, dso.root), label="DIO + DSO"), dpo.root),
            label="cash_conversion_cycle",
        )
        return CompiledFormula(
            formula_id="cash_conversion_cycle",
            root=root,
            required_slots=(
                ("revenue", "current"),
                ("cost_of_revenue", "current"),
                ("net_inventory", "opening"),
                ("net_inventory", "current"),
                ("current_net_accounts_receivable", "opening"),
                ("current_net_accounts_receivable", "current"),
                ("accounts_payable", "opening"),
                ("accounts_payable", "current"),
            ),
            output_unit="days",
            source="standard_financial_formula",
            formula_text="DIO + DSO - DPO",
        )
    if operation == "revenue_growth":
        root = FormulaNode(
            op="MULTIPLY",
            children=(
                FormulaNode(
                    op="DIVIDE",
                    children=(
                        FormulaNode(op="SUBTRACT", children=(_cell("revenue", "current"), _cell("revenue", "prior"))),
                        _cell("revenue", "prior"),
                    ),
                ),
                _const("100"),
            ),
            label="revenue_growth",
        )
        return CompiledFormula(
            formula_id="revenue_growth",
            root=root,
            required_slots=(("revenue", "prior"), ("revenue", "current")),
            output_unit="percent",
            source="standard_financial_formula",
            formula_text="((Current Revenue - Prior Revenue) / Prior Revenue) * 100",
        )
    if operation == "capital_intensity":
        root = FormulaNode(
            op="DIVIDE",
            children=(_cell("total_assets", "current"), _cell("revenue", "current")),
            label="capital_intensity",
        )
        return CompiledFormula(
            formula_id="capital_intensity",
            root=root,
            required_slots=(("total_assets", "current"), ("revenue", "current")),
            output_unit="ratio",
            source="standard_financial_formula",
            formula_text="Total Assets / Revenue",
        )
    if operation == "roa":
        root = FormulaNode(
            op="DIVIDE",
            children=(_cell("net_income", "current"), _avg("total_assets")),
            label="roa",
        )
        return CompiledFormula(
            formula_id="roa",
            root=root,
            required_slots=(("net_income", "current"), ("total_assets", "opening"), ("total_assets", "current")),
            output_unit="ratio",
            source="standard_financial_formula",
            formula_text="Net Income / average(Opening Total Assets, Closing Total Assets)",
        )
    if operation == "inventory_turnover":
        root = FormulaNode(
            op="DIVIDE",
            children=(FormulaNode(op="ABS", children=(_cell("cost_of_revenue", "current"),)), _avg("net_inventory")),
            label="inventory_turnover",
        )
        return CompiledFormula(
            formula_id="inventory_turnover",
            root=root,
            required_slots=(("cost_of_revenue", "current"), ("net_inventory", "opening"), ("net_inventory", "current")),
            output_unit="ratio",
            source="standard_financial_formula",
            formula_text="abs(COGS) / average(Opening Inventory, Closing Inventory)",
        )
    if operation == "quarterly_expenditure_share":
        root = FormulaNode(
            op="MULTIPLY",
            children=(
                FormulaNode(op="DIVIDE", children=(_cell("expenditure", "quarterly"), _cell("expenditure", "annual"))),
                _const("100"),
            ),
            label="quarterly_expenditure_share",
        )
        return CompiledFormula(
            formula_id="quarterly_expenditure_share",
            root=root,
            required_slots=(("expenditure", "quarterly"), ("expenditure", "annual")),
            output_unit="percent",
            source="standard_financial_formula",
            formula_text="(Quarterly Expenditure / Annual Expenditure) * 100",
        )
    return None


def compile_explicit_formula(question: str) -> CompiledFormula | None:
    """Compile a user-supplied financial question into its primary requested formula tree.

    Enforces strict precedence so compound top-level metrics (e.g. Cash Conversion Cycle)
    are ALWAYS recognized ahead of embedded component definitions (e.g. DPO/DIO/DSO).
    """
    low = " ".join((question or "").casefold().split())
    # 1. Compound Cash Conversion Cycle ALWAYS precedes DPO / DIO / DSO
    if re.search(r"\bcash\s+conversion\s+cycle\b|\bccc\b", low):
        return build_standard_formula("cash_conversion_cycle")
    # 2. Fixed Asset Turnover precedes generic Asset Turnover
    if re.search(r"\bfixed\s+asset\s+turnover\b|\brevenue\s*/\s*average\s+(?:net\s+)?pp&?e\b", low):
        return build_standard_formula("fixed_asset_turnover")
    # 3. Total Asset Turnover
    if re.search(r"\b(?:total\s+)?asset\s+turnover\b|\brevenue\s*/\s*average\s+total\s+assets\b", low):
        return build_standard_formula("total_asset_turnover")
    # 4. Capital Intensity
    if re.search(r"\bcapital\s+intens(?:ity|ive)\b", low):
        return build_standard_formula("capital_intensity")
    # 5. Days metrics
    if re.search(r"\b(?:days\s+payable\s+outstanding|dpo)\b", low):
        return build_standard_formula("dpo")
    if re.search(r"\b(?:days\s+inventory\s+outstanding|dio)\b", low):
        return build_standard_formula("dio")
    if re.search(r"\b(?:days\s+sales\s+outstanding|dso)\b", low):
        return build_standard_formula("dso")
    # 6. ROA & Inventory Turnover
    if re.search(r"\b(?:return\s+on\s+assets|roa)\b", low):
        return build_standard_formula("roa")
    if re.search(r"\binventory\s+turnover\b", low):
        return build_standard_formula("inventory_turnover")
    return None


def evaluate_formula_tree(
    node: FormulaNode,
    cell_values: Mapping[tuple[str, str], tuple[Decimal, str]],
    *,
    max_nodes: int = 64,
) -> FormulaEvalResult:
    """Evaluate a typed FormulaNode strictly using Decimal over verified (value, cell_id) bindings."""
    visited = 0
    used_ids: list[str] = []
    missing: list[str] = []

    def _eval(n: FormulaNode) -> tuple[Decimal | None, str]:
        nonlocal visited
        visited += 1
        if visited > max_nodes:
            raise ValueError("formula_ast_node_limit_exceeded")
        if n.op == "CONSTANT":
            assert n.constant is not None
            return n.constant, str(n.constant)
        if n.op == "CELL_REF":
            assert n.metric_id is not None
            key = (n.metric_id, n.period_role)
            if key not in cell_values:
                missing.append(f"{n.metric_id}:{n.period_role}")
                return None, f"<MISSING:{n.metric_id}:{n.period_role}>"
            val, cid = cell_values[key]
            if cid not in used_ids:
                used_ids.append(cid)
            return val, str(val)
        child_results = [_eval(ch) for ch in n.children]
        if any(v is None for v, _ in child_results):
            return None, ""
        vals = [v for v, _ in child_results if v is not None]
        exprs = [e for _, e in child_results]
        if n.op == "ABS":
            return abs(vals[0]), f"abs({exprs[0]})"
        if n.op == "ADD":
            return vals[0] + vals[1], f"({exprs[0]} + {exprs[1]})"
        if n.op == "SUBTRACT":
            return vals[0] - vals[1], f"({exprs[0]} - {exprs[1]})"
        if n.op == "MULTIPLY":
            return vals[0] * vals[1], f"({exprs[0]} * {exprs[1]})"
        if n.op == "DIVIDE":
            if vals[1] == 0:
                raise ZeroDivisionError("division_by_zero")
            return vals[0] / vals[1], f"({exprs[0]} / {exprs[1]})"
        if n.op == "AVERAGE":
            if not vals:
                raise ValueError("empty_average")
            total = sum(vals, Decimal("0"))
            return total / Decimal(len(vals)), f"(({' + '.join(exprs)}) / {len(vals)})"
        raise ValueError(f"unsupported_op:{n.op}")

    try:
        val, rendered = _eval(node)
    except (ZeroDivisionError, DivisionByZero):
        return FormulaEvalResult(succeeded=False, error="zero_denominator", used_cell_ids=tuple(used_ids))
    except (ValueError, InvalidOperation) as exc:
        return FormulaEvalResult(succeeded=False, error=str(exc), used_cell_ids=tuple(used_ids))

    if missing or val is None:
        return FormulaEvalResult(
            succeeded=False,
            missing_slots=tuple(dict.fromkeys(missing)),
            used_cell_ids=tuple(used_ids),
            error="missing_operands",
        )
    return FormulaEvalResult(
        succeeded=True,
        value=val,
        formula_rendered=rendered,
        used_cell_ids=tuple(used_ids),
    )
