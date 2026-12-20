"""M11.1 Unified typed calculation tree evaluated in Decimal for APIs and compiled directly to Excel formulas."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from decimal import Decimal
from typing import Any

OPERAND_KEY_VERSION = "operand-key-v2"


def canonicalize_dimensions(
    dimensions: Mapping[str, str] | Sequence[tuple[str, str]] | None,
) -> tuple[tuple[str, str], ...]:
    """Return canonically sorted (axis, member) pairs for dimension-aware fact identity."""
    if not dimensions:
        return ()
    if isinstance(dimensions, Mapping):
        items = [(str(k).strip(), str(v).strip()) for k, v in dimensions.items() if str(k).strip() and str(v).strip()]
    else:
        items = [(str(pair[0]).strip(), str(pair[1]).strip()) for pair in dimensions if len(pair) == 2 and str(pair[0]).strip() and str(pair[1]).strip()]
    return tuple(sorted(set(items)))


def operand_key_for(
    *,
    accession: str | None = None,
    filing_id: str | None = None,
    metric_id: str,
    period_start: str | None,
    period_end: str,
    dimensions: Mapping[str, str] | Sequence[tuple[str, str]] | None = None,
    reporting_scope: str | None = None,
    concept: str | None = None,
) -> str:
    """Build a deterministic operand key; dimension-aware when scoped, backward-compatible for consolidated facts."""
    resolved_filing = filing_id or accession or ""
    base = f"{resolved_filing}:{metric_id}:{period_start}..{period_end}"
    canon_dims = canonicalize_dimensions(dimensions)
    if canon_dims:
        dim_str = ";".join(f"{ax}={mem}" for ax, mem in canon_dims)
        suffix = f"|dim:{dim_str}"
        if concept:
            suffix += f"|concept:{concept}"
        return base + suffix
    if reporting_scope and str(reporting_scope).strip().casefold() != "consolidated":
        suffix = f"|scope:{str(reporting_scope).strip()}"
        if concept:
            suffix += f"|concept:{concept}"
        return base + suffix
    return base


@dataclass(frozen=True)
class LeafNode:
    operand_key: str
    metric_id: str
    fiscal_period: str
    period_start: str | None
    period_end: str
    reporting_basis: str
    unit: str
    value: Decimal
    issuer_id: str = ""
    filing_id: str = ""
    cik: str = ""
    accession: str = ""
    market: str = "US_SEC"
    provider: str = "sec_edgar"
    accounting_basis: str = "US-GAAP"
    reporting_scope: str = "consolidated"
    dimensions: tuple[tuple[str, str], ...] = ()
    concept: str | None = None
    scale: int = 1
    locator_type: str = "xbrl_fact"
    kind: str = "leaf"

    def __post_init__(self) -> None:
        resolved_issuer = self.issuer_id or self.cik
        resolved_filing = self.filing_id or self.accession
        if not self.issuer_id and resolved_issuer:
            object.__setattr__(self, "issuer_id", resolved_issuer)
        if not self.cik and resolved_issuer:
            object.__setattr__(self, "cik", resolved_issuer)
        if not self.filing_id and resolved_filing:
            object.__setattr__(self, "filing_id", resolved_filing)
        if not self.accession and resolved_filing:
            object.__setattr__(self, "accession", resolved_filing)
        if self.dimensions and not isinstance(self.dimensions, tuple):
            object.__setattr__(self, "dimensions", canonicalize_dimensions(self.dimensions))

    def to_dict(self) -> dict[str, Any]:
        out: dict[str, Any] = {
            "kind": self.kind,
            "operand_key": self.operand_key,
            "issuer_id": self.issuer_id,
            "filing_id": self.filing_id,
            "cik": self.cik,
            "market": self.market,
            "provider": self.provider,
            "accounting_basis": self.accounting_basis,
            "reporting_scope": self.reporting_scope,
            "scale": self.scale,
            "metric_id": self.metric_id,
            "fiscal_period": self.fiscal_period,
            "period_start": self.period_start,
            "period_end": self.period_end,
            "reporting_basis": self.reporting_basis,
            "accession": self.accession,
            "unit": self.unit,
            "value": str(self.value),
            "locator_type": self.locator_type,
        }
        if self.dimensions:
            out["dimensions"] = [[ax, mem] for ax, mem in self.dimensions]
        if self.concept:
            out["concept"] = self.concept
        return out


@dataclass(frozen=True)
class AddNode:
    left: CalcNode
    right: CalcNode
    unit: str
    kind: str = "add"

    def to_dict(self) -> dict[str, Any]:
        return {
            "kind": self.kind,
            "left": self.left.to_dict(),
            "right": self.right.to_dict(),
            "unit": self.unit,
        }


@dataclass(frozen=True)
class SubtractNode:
    left: CalcNode
    right: CalcNode
    unit: str
    kind: str = "subtract"

    def to_dict(self) -> dict[str, Any]:
        return {
            "kind": self.kind,
            "left": self.left.to_dict(),
            "right": self.right.to_dict(),
            "unit": self.unit,
        }


@dataclass(frozen=True)
class DivideNode:
    numerator: CalcNode
    denominator: CalcNode
    unit: str = "percent"
    kind: str = "divide"

    def to_dict(self) -> dict[str, Any]:
        return {
            "kind": self.kind,
            "numerator": self.numerator.to_dict(),
            "denominator": self.denominator.to_dict(),
            "unit": self.unit,
        }


@dataclass(frozen=True)
class GrowthNode:
    current: CalcNode
    prior: CalcNode
    unit: str = "percent"
    kind: str = "growth"
    annualization_years: int | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "kind": self.kind,
            "current": self.current.to_dict(),
            "prior": self.prior.to_dict(),
            **({"annualization_years": self.annualization_years} if self.annualization_years is not None else {}),
            "unit": self.unit,
        }


@dataclass(frozen=True)
class MarginChangePpNode:
    current_margin: CalcNode
    prior_margin: CalcNode
    unit: str = "pp"
    kind: str = "margin_change_pp"

    def to_dict(self) -> dict[str, Any]:
        return {
            "kind": self.kind,
            "current_margin": self.current_margin.to_dict(),
            "prior_margin": self.prior_margin.to_dict(),
            "unit": self.unit,
        }


@dataclass(frozen=True)
class RollingSumNode:
    """Typed rolling sum over consecutive standalone flow periods (e.g. 4-quarter TTM FCF)."""

    terms: tuple[CalcNode, ...]
    unit: str
    window_size: int = 4
    kind: str = "rolling_sum"

    def __post_init__(self) -> None:
        if len(self.terms) != self.window_size or self.window_size < 1:
            raise ValueError(f"RollingSumNode requires exactly {self.window_size} terms, got {len(self.terms)}")

    def to_dict(self) -> dict[str, Any]:
        return {
            "kind": self.kind,
            "terms": [t.to_dict() for t in self.terms],
            "unit": self.unit,
            "window_size": self.window_size,
        }


@dataclass(frozen=True)
class MeanNode:
    """Typed arithmetic mean explicitly recording aggregation_kind ('mean_of_ratios' vs 'mean_of_levels')."""

    terms: tuple[CalcNode, ...]
    unit: str
    aggregation_kind: str = "mean_of_ratios"
    kind: str = "mean"

    def __post_init__(self) -> None:
        if not self.terms:
            raise ValueError("MeanNode requires at least 1 term")

    def to_dict(self) -> dict[str, Any]:
        return {
            "kind": self.kind,
            "terms": [t.to_dict() for t in self.terms],
            "unit": self.unit,
            "aggregation_kind": self.aggregation_kind,
        }


CalcNode = (
    LeafNode
    | AddNode
    | SubtractNode
    | DivideNode
    | GrowthNode
    | MarginChangePpNode
    | RollingSumNode
    | MeanNode
)


def calc_tree_from_dict(data: Mapping[str, Any]) -> CalcNode:
    """Reconstruct a typed CalcNode tree from its JSON dictionary representation."""
    kind = str(data.get("kind") or "")
    if kind == "leaf":
        issuer_id = str(data.get("issuer_id") or data.get("cik") or "")
        filing_id = str(data.get("filing_id") or data.get("accession") or "")
        return LeafNode(
            operand_key=str(data["operand_key"]),
            issuer_id=issuer_id,
            filing_id=filing_id,
            cik=str(data.get("cik") or issuer_id),
            accession=str(data.get("accession") or filing_id),
            market=str(data.get("market") or "US_SEC"),
            provider=str(data.get("provider") or "sec_edgar"),
            accounting_basis=str(data.get("accounting_basis") or "US-GAAP"),
            reporting_scope=str(data.get("reporting_scope") or "consolidated"),
            dimensions=canonicalize_dimensions(data.get("dimensions")),
            concept=data.get("concept"),
            scale=int(data.get("scale") or 1),
            metric_id=str(data["metric_id"]),
            fiscal_period=str(data["fiscal_period"]),
            period_start=data.get("period_start"),
            period_end=str(data["period_end"]),
            reporting_basis=str(data["reporting_basis"]),
            unit=str(data["unit"]),
            value=Decimal(str(data["value"])),
            locator_type=str(data.get("locator_type") or "xbrl_fact"),
        )
    if kind == "add":
        return AddNode(
            left=calc_tree_from_dict(data["left"]),
            right=calc_tree_from_dict(data["right"]),
            unit=str(data["unit"]),
        )
    if kind == "subtract":
        return SubtractNode(
            left=calc_tree_from_dict(data["left"]),
            right=calc_tree_from_dict(data["right"]),
            unit=str(data["unit"]),
        )
    if kind == "divide":
        return DivideNode(
            numerator=calc_tree_from_dict(data["numerator"]),
            denominator=calc_tree_from_dict(data["denominator"]),
            unit=str(data.get("unit") or "percent"),
        )
    if kind == "growth":
        return GrowthNode(
            current=calc_tree_from_dict(data["current"]),
            prior=calc_tree_from_dict(data["prior"]),
            annualization_years=data.get("annualization_years"),
            unit=str(data.get("unit") or "percent"),
        )
    if kind == "margin_change_pp":
        return MarginChangePpNode(
            current_margin=calc_tree_from_dict(data["current_margin"]),
            prior_margin=calc_tree_from_dict(data["prior_margin"]),
            unit=str(data.get("unit") or "pp"),
        )
    if kind == "rolling_sum":
        terms = tuple(calc_tree_from_dict(t) for t in (data.get("terms") or ()))
        return RollingSumNode(
            terms=terms,
            unit=str(data["unit"]),
            window_size=int(data.get("window_size") or len(terms)),
        )
    if kind == "mean":
        terms = tuple(calc_tree_from_dict(t) for t in (data.get("terms") or ()))
        return MeanNode(
            terms=terms,
            unit=str(data["unit"]),
            aggregation_kind=str(data.get("aggregation_kind") or "mean_of_ratios"),
        )
    raise ValueError(f"Unknown CalcNode kind: {kind!r}")


def evaluate_calc_tree(node: CalcNode) -> Decimal:
    """Evaluate a CalcNode tree strictly in exact Decimal arithmetic."""
    if isinstance(node, LeafNode):
        return node.value
    if isinstance(node, AddNode):
        return evaluate_calc_tree(node.left) + evaluate_calc_tree(node.right)
    if isinstance(node, SubtractNode):
        return evaluate_calc_tree(node.left) - evaluate_calc_tree(node.right)
    if isinstance(node, DivideNode):
        den = evaluate_calc_tree(node.denominator)
        if den == Decimal(0):
            raise ZeroDivisionError("zero_denominator")
        return evaluate_calc_tree(node.numerator) / den
    if isinstance(node, GrowthNode):
        prior = evaluate_calc_tree(node.prior)
        if prior == Decimal(0):
            raise ZeroDivisionError("zero_denominator")
        cur = evaluate_calc_tree(node.current)
        years = node.annualization_years
        if years is not None:
            if type(years) is not int or years <= 0 or cur <= 0 or prior <= 0:
                raise ValueError("invalid_cagr_inputs")
            return (cur / prior) ** (Decimal(1) / Decimal(years)) - 1
        return (cur - prior) / prior
    if isinstance(node, MarginChangePpNode):
        return (evaluate_calc_tree(node.current_margin) - evaluate_calc_tree(node.prior_margin)) * Decimal("100")
    if isinstance(node, RollingSumNode):
        return sum((evaluate_calc_tree(t) for t in node.terms), Decimal(0))
    if isinstance(node, MeanNode):
        total = sum((evaluate_calc_tree(t) for t in node.terms), Decimal(0))
        return total / Decimal(len(node.terms))
    raise TypeError(f"Unsupported CalcNode: {type(node).__name__}")


def _compile_expr(
    node: CalcNode,
    row_by_operand_key: Mapping[str, int],
    *,
    sheet: str,
    value_col: str,
) -> str:
    if isinstance(node, LeafNode):
        row = row_by_operand_key.get(node.operand_key)
        if row is None:
            raise KeyError(f"Missing Operands row for leaf {node.operand_key}")
        return f"{sheet}!{value_col}{row}"
    if isinstance(node, AddNode):
        left = _compile_expr(node.left, row_by_operand_key, sheet=sheet, value_col=value_col)
        right = _compile_expr(node.right, row_by_operand_key, sheet=sheet, value_col=value_col)
        return f"({left}+{right})"
    if isinstance(node, SubtractNode):
        left = _compile_expr(node.left, row_by_operand_key, sheet=sheet, value_col=value_col)
        right = _compile_expr(node.right, row_by_operand_key, sheet=sheet, value_col=value_col)
        return f"({left}-{right})"
    if isinstance(node, DivideNode):
        num = _compile_expr(node.numerator, row_by_operand_key, sheet=sheet, value_col=value_col)
        den = _compile_expr(node.denominator, row_by_operand_key, sheet=sheet, value_col=value_col)
        return f"({num}/{den})"
    if isinstance(node, GrowthNode):
        cur = _compile_expr(node.current, row_by_operand_key, sheet=sheet, value_col=value_col)
        pri = _compile_expr(node.prior, row_by_operand_key, sheet=sheet, value_col=value_col)
        if node.annualization_years is not None:
            evaluate_calc_tree(node)
            return f"(({cur}/{pri})^(1/{node.annualization_years})-1)"
        return f"(({cur}-{pri})/{pri})"
    if isinstance(node, MarginChangePpNode):
        cur = _compile_expr(node.current_margin, row_by_operand_key, sheet=sheet, value_col=value_col)
        pri = _compile_expr(node.prior_margin, row_by_operand_key, sheet=sheet, value_col=value_col)
        return f"(({cur}-{pri})*100)"
    if isinstance(node, RollingSumNode):
        parts = [_compile_expr(t, row_by_operand_key, sheet=sheet, value_col=value_col) for t in node.terms]
        return f"({'+'.join(parts)})"
    if isinstance(node, MeanNode):
        parts = [_compile_expr(t, row_by_operand_key, sheet=sheet, value_col=value_col) for t in node.terms]
        return f"(({'+'.join(parts)})/{len(parts)})"
    raise TypeError(f"Unsupported CalcNode: {type(node).__name__}")


def _strip_outer_parens(expr: str) -> str:
    if not (expr.startswith("(") and expr.endswith(")")):
        return expr
    depth = 0
    for idx, ch in enumerate(expr):
        if ch == "(":
            depth += 1
        elif ch == ")":
            depth -= 1
            if depth == 0 and idx < len(expr) - 1:
                return expr
    return expr[1:-1] if depth == 0 else expr


def compile_calc_tree_to_excel(
    node: CalcNode,
    row_by_operand_key: Mapping[str, int],
    *,
    sheet: str = "Operands",
    value_col: str = "F",
) -> str:
    """Compile a CalcNode tree directly into an auditable Excel formula referencing the Operands sheet."""
    expr = _compile_expr(node, row_by_operand_key, sheet=sheet, value_col=value_col)
    return f"={_strip_outer_parens(expr)}"


def collect_leaf_nodes(node: CalcNode) -> tuple[LeafNode, ...]:
    """Return all unique LeafNodes referenced in the tree in deterministic traversal order."""
    seen: dict[str, LeafNode] = {}

    def _walk(cur: CalcNode) -> None:
        if isinstance(cur, LeafNode):
            seen.setdefault(cur.operand_key, cur)
        elif isinstance(cur, (AddNode, SubtractNode)):
            _walk(cur.left)
            _walk(cur.right)
        elif isinstance(cur, DivideNode):
            _walk(cur.numerator)
            _walk(cur.denominator)
        elif isinstance(cur, GrowthNode):
            _walk(cur.current)
            _walk(cur.prior)
        elif isinstance(cur, MarginChangePpNode):
            _walk(cur.current_margin)
            _walk(cur.prior_margin)
        elif isinstance(cur, (RollingSumNode, MeanNode)):
            for term in cur.terms:
                _walk(term)

    _walk(node)
    return tuple(seen.values())
