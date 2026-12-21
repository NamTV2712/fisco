"""Safe AST-based Python Decimal formula evaluator and scratchpad tracer for the Evidence-Gated LLM Reader."""

from __future__ import annotations

import ast
import re
from dataclasses import dataclass
from decimal import Decimal, DecimalException, InvalidOperation, ROUND_HALF_UP
from typing import Any, Sequence

# ---------------------------------------------------------------------------
# Safe AST-Based Python Decimal Evaluator v2 (NO eval)
# ---------------------------------------------------------------------------

_POW_MAX_EXP = Decimal("30")
_POW_MAX_BASE = Decimal("1e12")
_AST_MAX_NODES = 64
_AST_MAX_DEPTH = 12
FRACTIONAL_POWER_PRECISION_POLICY = "decimal_28digit_ln_exp_round_half_up_1e-12"


def _validate_ast_bounds(node: ast.AST, *, max_nodes: int = _AST_MAX_NODES, max_depth: int = _AST_MAX_DEPTH) -> None:
    """Enforce deterministic AST node-count and nesting-depth bounds before evaluating any formula."""
    nodes = 0

    def _walk(cur: ast.AST, depth: int) -> None:
        nonlocal nodes
        nodes += 1
        if nodes > max_nodes:
            raise ValueError("ast_node_limit_exceeded")
        if depth > max_depth:
            raise ValueError("ast_depth_limit_exceeded")
        for child in ast.iter_child_nodes(cur):
            _walk(child, depth + 1)

    _walk(node, 0)


def _normalize_formula_expr(expr: str) -> str:
    """Strip inline comments and normalize Unicode arithmetic symbols for AST Decimal evaluation."""
    s = (expr or "").split("#", 1)[0].strip()
    if not s:
        return ""
    s = re.sub(r"(?<=\d),(?=\d{3}(?!\d))", "", s)
    s = re.sub(r"(?<=[A-Za-z0-9_])&(?=[A-Za-z0-9_])", "_", s)
    s = (
        s.replace("\u00d7", "*")
        .replace("\u00b7", "*")
        .replace("\u00f7", "/")
        .replace("\u2212", "-")
        .replace("\u2013", "-")
        .replace("\u2014", "-")
        .replace("^", "**")
        .replace("$", "")
        .replace("%", "")
    )
    return s.strip()


def _safe_pow_decimal(left: Decimal, right: Decimal) -> Decimal:
    """Evaluate bounded power in pure Decimal (exact integer pow; 28-digit Decimal ln/exp for fractional CAGR)."""
    if abs(right) > _POW_MAX_EXP or abs(left) > _POW_MAX_BASE:
        raise ValueError("exponent_or_base_out_of_bounds")
    if left == 0 and right <= 0:
        raise ZeroDivisionError("zero_to_nonpositive_power")
    if right == right.to_integral_value():
        return left ** int(right)
    if left < 0:
        raise ValueError("negative_base_fractional_power")
    if left == 0:
        return Decimal("0")
    # Pure Decimal exp(right * ln(left)) avoids binary float drift on CAGR / fractional exponents
    exact = (right * left.ln()).exp()
    if not exact.is_finite():
        raise ValueError("non_finite_power")
    return exact.quantize(Decimal("0.000000000001"), rounding=ROUND_HALF_UP)


def _safe_call_decimal(node: ast.Call, eval_fn: Any) -> Decimal:
    if not isinstance(node.func, ast.Name) or node.keywords:
        raise ValueError("disallowed_call")
    fn = node.func.id
    if fn == "abs" and len(node.args) == 1:
        return abs(eval_fn(node.args[0]))
    if fn in {"min", "max"} and 2 <= len(node.args) <= 6:
        vals = [eval_fn(arg) for arg in node.args]
        return min(vals) if fn == "min" else max(vals)
    if fn == "round" and len(node.args) in (1, 2):
        val = eval_fn(node.args[0])
        if len(node.args) == 1:
            return val.quantize(Decimal("1"))
        nd = eval_fn(node.args[1])
        if nd != nd.to_integral_value() or abs(nd) > Decimal("10"):
            raise ValueError("invalid_round_ndigits")
        return round(val, int(nd))
    raise ValueError(f"disallowed_call:{fn}")


def _safe_eval_decimal(expr: str) -> Decimal | None:
    """Safely evaluate a pure arithmetic expression (+, -, *, /, bounded **, abs, round, min, max) using Decimal."""
    cleaned = _normalize_formula_expr(expr)
    if not cleaned or len(cleaned) > 320:
        return None
    # M37 FF1: Route semicolon-chained or assignment/display-equation formulas through the pure-AST step evaluator
    if ";" in cleaned or ("=" in cleaned and "==" not in cleaned and ">=" not in cleaned and "<=" not in cleaned):
        parts = [p.strip() for p in cleaned.split(";") if p.strip()]
        val, _, _ = _safe_eval_decimal_steps(parts)
        return val
    try:
        tree = ast.parse(cleaned, mode="eval")
        _validate_ast_bounds(tree)
    except (SyntaxError, ValueError):
        return None

    def _eval(node: ast.AST) -> Decimal:
        if isinstance(node, ast.Expression):
            return _eval(node.body)
        if isinstance(node, ast.Constant) and isinstance(node.value, (int, float)) and not isinstance(node.value, bool):
            return Decimal(str(node.value))
        if isinstance(node, ast.UnaryOp):
            val = _eval(node.operand)
            if isinstance(node.op, ast.UAdd):
                return +val
            if isinstance(node.op, ast.USub):
                return -val
            raise ValueError("unsupported unary op")
        if isinstance(node, ast.BinOp):
            left = _eval(node.left)
            right = _eval(node.right)
            if isinstance(node.op, ast.Add):
                return left + right
            if isinstance(node.op, ast.Sub):
                return left - right
            if isinstance(node.op, ast.Mult):
                return left * right
            if isinstance(node.op, ast.Div):
                if right == 0:
                    raise ZeroDivisionError("division by zero")
                return left / right
            if isinstance(node.op, ast.Pow):
                return _safe_pow_decimal(left, right)
            raise ValueError("unsupported binary op")
        if isinstance(node, ast.Call):
            return _safe_call_decimal(node, _eval)
        raise ValueError(f"disallowed ast node: {type(node).__name__}")

    try:
        return _eval(tree)
    except (ValueError, ZeroDivisionError, InvalidOperation, DecimalException, OverflowError):
        return None


def _extract_formula_literals(expr: str) -> list[Decimal]:
    cleaned = _normalize_formula_expr(expr)
    if not cleaned:
        return []
    try:
        tree = ast.parse(cleaned, mode="eval")
    except SyntaxError:
        return []
    skip_nodes: set[int] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id == "round" and len(node.args) == 2:
            skip_nodes.add(id(node.args[1]))
    nums: list[Decimal] = []
    for node in ast.walk(tree):
        if id(node) in skip_nodes:
            continue
        if isinstance(node, ast.Constant) and isinstance(node.value, (int, float)) and not isinstance(node.value, bool):
            try:
                nums.append(Decimal(str(node.value)))
            except (InvalidOperation, DecimalException):
                continue
    return nums


@dataclass(frozen=True)
class _ExecutedFormulaStep:
    step_index: int
    target_var: str | None
    expression: str
    result: Decimal
    var_deps: tuple[str, ...]
    literals: tuple[Decimal, ...]


def _trace_decimal_steps(
    steps: Sequence[str],
) -> tuple[Decimal | None, list[_ExecutedFormulaStep], list[Decimal]]:
    """Execute sequential pure-AST Decimal steps and return (final_result, executed_step_traces, external_literals)."""
    if not steps or len(steps) > 15:
        return None, [], []
    env: dict[str, Decimal] = {}
    executed: list[_ExecutedFormulaStep] = []
    intermediate_pool: set[Decimal] = set()
    external_literals: list[Decimal] = []
    last_val: Decimal | None = None

    def _eval_node(
        node: ast.AST,
        step_lits: list[Decimal],
        step_vars: list[str],
        *,
        record_literal: bool = True,
    ) -> Decimal:
        if isinstance(node, ast.Constant) and isinstance(node.value, (int, float)) and not isinstance(node.value, bool):
            d = Decimal(str(node.value))
            if record_literal:
                step_lits.append(d)
            return d
        if isinstance(node, ast.Name) and isinstance(node.ctx, ast.Load):
            if node.id not in env:
                raise ValueError(f"undefined_var:{node.id}")
            if node.id not in step_vars:
                step_vars.append(node.id)
            return env[node.id]
        if isinstance(node, ast.UnaryOp):
            v = _eval_node(node.operand, step_lits, step_vars, record_literal=record_literal)
            if isinstance(node.op, ast.UAdd):
                return +v
            if isinstance(node.op, ast.USub):
                return -v
            raise ValueError("unsupported_unary")
        if isinstance(node, ast.BinOp):
            left = _eval_node(node.left, step_lits, step_vars, record_literal=record_literal)
            right = _eval_node(node.right, step_lits, step_vars, record_literal=record_literal)
            if isinstance(node.op, ast.Add):
                return left + right
            if isinstance(node.op, ast.Sub):
                return left - right
            if isinstance(node.op, ast.Mult):
                return left * right
            if isinstance(node.op, ast.Div):
                if right == 0:
                    raise ZeroDivisionError("division by zero")
                return left / right
            if isinstance(node.op, ast.Pow):
                return _safe_pow_decimal(left, right)
            raise ValueError("unsupported_binop")
        if isinstance(node, ast.Compare) and len(node.ops) == 1 and len(node.comparators) == 1:
            left = _eval_node(node.left, step_lits, step_vars, record_literal=record_literal)
            right = _eval_node(node.comparators[0], step_lits, step_vars, record_literal=record_literal)
            op = node.ops[0]
            if isinstance(op, ast.Gt):
                return Decimal("1") if left > right else Decimal("0")
            if isinstance(op, ast.GtE):
                return Decimal("1") if left >= right else Decimal("0")
            if isinstance(op, ast.Lt):
                return Decimal("1") if left < right else Decimal("0")
            if isinstance(op, ast.LtE):
                return Decimal("1") if left <= right else Decimal("0")
            if isinstance(op, ast.Eq):
                return Decimal("1") if left == right else Decimal("0")
            raise ValueError("unsupported_compare")
        if isinstance(node, ast.Call):
            if isinstance(node.func, ast.Name) and node.func.id == "round" and len(node.args) == 2:
                val = _eval_node(node.args[0], step_lits, step_vars, record_literal=record_literal)
                nd = _eval_node(node.args[1], step_lits, step_vars, record_literal=False)
                if nd != nd.to_integral_value() or abs(nd) > Decimal("10"):
                    raise ValueError("invalid_round_ndigits")
                return round(val, int(nd))
            return _safe_call_decimal(node, lambda n: _eval_node(n, step_lits, step_vars, record_literal=record_literal))
        raise ValueError(f"disallowed_ast:{type(node).__name__}")

    for raw_step in steps:
        cleaned = _normalize_formula_expr(str(raw_step or ""))
        if not cleaned:
            continue
        if len(cleaned) > 240:
            return None, [], []
        if ":" in cleaned:
            lhs_colon, rhs_colon = cleaned.split(":", 1)
            if re.fullmatch(r"[A-Za-z0-9 _.-]{1,32}", lhs_colon.strip()) and rhs_colon.strip():
                cleaned = rhs_colon.strip()
        if "=" in cleaned and "==" not in cleaned and ">=" not in cleaned and "<=" not in cleaned:
            parts = [p.strip() for p in cleaned.split("=")]
            # Keep literal assignments. Strip only a displayed result following an expression.
            is_binding = len(parts) == 2 and parts[0].isidentifier()
            if not is_binding and re.fullmatch(r"[+-]?\d+(?:\.\d+)?\s*[a-zA-Z/%]{0,8}", parts[-1]):
                parts = parts[:-1]
            if len(parts) == 2:
                lhs = re.sub(r"[^A-Za-z0-9_]+", "_", parts[0]).strip("_")
                if lhs and lhs[0].isdigit():
                    lhs = f"v_{lhs}"
                cleaned = f"{lhs} = {parts[1]}" if lhs else parts[1]
            elif len(parts) == 1:
                cleaned = parts[0]
        try:
            mod = ast.parse(cleaned, mode="exec")
            _validate_ast_bounds(mod)
        except (SyntaxError, ValueError):
            return None, [], []
        if len(mod.body) != 1:
            return None, [], []
        stmt = mod.body[0]
        step_lits: list[Decimal] = []
        step_vars: list[str] = []
        target_var: str | None = None
        try:
            if isinstance(stmt, ast.Assign) and len(stmt.targets) == 1 and isinstance(stmt.targets[0], ast.Name):
                val = _eval_node(stmt.value, step_lits, step_vars)
                target_var = stmt.targets[0].id
                env[target_var] = val
            elif isinstance(stmt, ast.Expr):
                val = _eval_node(stmt.value, step_lits, step_vars)
            else:
                return None, [], []
        except ValueError as exc:
            if str(exc).startswith("undefined_var:") and not step_lits:
                has_const = any(
                    isinstance(n, ast.Constant) and isinstance(n.value, (int, float))
                    for n in ast.walk(stmt)
                )
                if not has_const:
                    continue
            return None, [], []
        except (ZeroDivisionError, InvalidOperation, DecimalException, OverflowError):
            return None, [], []

        for lit in step_lits:
            matches_prev = any(
                abs(abs(lit) - abs(iv)) <= max(Decimal("0.02"), abs(iv) * Decimal("0.015"))
                for iv in intermediate_pool
                if iv != 0
            )
            if not matches_prev:
                external_literals.append(lit)
        executed.append(
            _ExecutedFormulaStep(
                step_index=len(executed),
                target_var=target_var,
                expression=cleaned,
                result=val,
                var_deps=tuple(step_vars),
                literals=tuple(step_lits),
            )
        )
        intermediate_pool.update({val, abs(val), val * Decimal(100), abs(val * Decimal(100)), val / Decimal(100), abs(val / Decimal(100))})
        last_val = val
    return last_val, executed, external_literals


def _safe_eval_decimal_steps(steps: Sequence[str]) -> tuple[Decimal | None, list[Decimal], list[Decimal]]:
    """Safely execute a sequential multi-step financial scratchpad (`var = expr`) in pure AST Decimal (NO eval/exec)."""
    last_val, executed, external_literals = _trace_decimal_steps(steps)
    return last_val, [st.result for st in executed], external_literals
