"""Canonical Typed Value Contract shared across Provider -> API, Chat, Charts, and Excel.

Eliminates magnitude-guessing bugs (e.g. `1.50%` accidentally multiplied by 100 -> `150%`)
by requiring every numeric financial value to carry an explicit `value_kind`:
- `ratio`: dimensionless decimal ratio (`0.015` -> displays as `1.50%`, chart `1.50`, Excel `0.015` with `0.00%`)
- `percent`: already scaled to percentage points (`1.50` -> displays as `1.50%`, chart `1.50`, Excel `0.015` with `0.00%`)
- `percentage_point`: spread / difference in percentage points (`1.50` -> displays as `1.50 pp`, chart `1.50`, Excel `1.50` with `0.00" pp"`)
- `amount`: monetary amount with explicit `currency` (`VND`, `USD`, ...) and `scale_factor` (`1`, `1000`, `1000000`, ...)
- `count`: integer/headcount with explicit unit (`people`, `shares`, ...)
- `multiple`: valuation/coverage multiple (`x`)
"""

from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from typing import Any, Literal

ValueKind = Literal["ratio", "percent", "percentage_point", "amount", "count", "multiple"]


@dataclass(frozen=True)
class TypedMetricValue:
    """Explicitly typed financial value — NEVER infers ratio vs percent from numeric magnitude."""

    raw_value: Decimal
    value_kind: ValueKind
    unit: str
    currency: str | None = None
    scale_factor: Decimal = Decimal("1")

    def to_ratio(self) -> Decimal:
        """Return decimal ratio (e.g. `0.015` for 1.50%). Valid for `ratio` and `percent`."""
        if self.value_kind == "ratio":
            return self.raw_value
        if self.value_kind == "percent":
            return self.raw_value / Decimal("100")
        raise ValueError(f"Cannot convert value_kind={self.value_kind!r} to ratio")

    def to_percent_points(self) -> Decimal:
        """Return percentage-scaled numeric value (e.g. `1.50` for both `0.015` ratio and `1.50` percent/pp)."""
        if self.value_kind == "ratio":
            return (self.raw_value * Decimal("100")).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
        if self.value_kind in {"percent", "percentage_point"}:
            return self.raw_value.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
        raise ValueError(f"Cannot convert value_kind={self.value_kind!r} to percent points")

    def to_chart_number(self) -> float:
        """Return canonical numeric value for declarative chart series."""
        if self.value_kind in {"ratio", "percent", "percentage_point"}:
            return float(self.to_percent_points())
        return float(self.raw_value * self.scale_factor)

    def to_excel_cell(self) -> tuple[float, str]:
        """Return `(excel_numeric_value, excel_number_format)` preserving exact math across surfaces."""
        if self.value_kind == "ratio":
            return float(self.raw_value), "0.00%"
        if self.value_kind == "percent":
            return float(self.raw_value / Decimal("100")), "0.00%"
        if self.value_kind == "percentage_point":
            return float(self.raw_value.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)), '+0.00" pp";-0.00" pp";0.00" pp"'
        if self.value_kind == "amount":
            cur = (self.currency or self.unit or "").strip().upper()
            amt = float(self.raw_value * self.scale_factor)
            if cur == "VND":
                return amt, '#,##0" VND"'
            if cur == "USD":
                return amt, '"USD "#,##0'
            return amt, "#,##0.00"
        if self.value_kind == "multiple":
            return float(self.raw_value), '0.00"x"'
        return float(self.raw_value), "#,##0"

    def format_display(self, *, language: str = "en", signed: bool = False) -> str:
        """Canonical human display shared across API, Chat Markdown, and UI tooltips."""
        if self.value_kind in {"ratio", "percent"}:
            pct = self.to_percent_points()
            prefix = "+" if (signed and pct > 0) else ""
            return f"{prefix}{pct:.2f}%"
        if self.value_kind == "percentage_point":
            pp = self.to_percent_points()
            prefix = "+" if (signed and pp > 0) else ""
            unit_lbl = "điểm %" if language == "vi" else "pp"
            return f"{prefix}{pp:.2f} {unit_lbl}"
        if self.value_kind == "amount":
            full = self.raw_value * self.scale_factor
            cur = (self.currency or self.unit or "").strip().upper()
            if cur == "VND":
                rounded = full.quantize(Decimal("1"), rounding=ROUND_HALF_UP)
                return f"{rounded:,.0f} VND"
            if cur == "USD":
                if abs(full) >= Decimal("1000000"):
                    millions = (full / Decimal("1000000")).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
                    if millions == millions.to_integral_value():
                        return f"USD {millions:,.0f} million"
                    return f"USD {millions:,.2f} million"
                return f"USD {full:,.2f}"
            return f"{full:,.2f} {cur}".strip()
        if self.value_kind == "multiple":
            return f"{self.raw_value.quantize(Decimal('0.01'), rounding=ROUND_HALF_UP):.2f}x"
        return f"{self.raw_value:,.0f} {self.unit}".strip()

    def to_dict(self, *, language: str = "en") -> dict[str, Any]:
        return {
            "raw_value": str(self.raw_value),
            "value_kind": self.value_kind,
            "unit": self.unit,
            "currency": self.currency,
            "scale_factor": str(self.scale_factor),
            "display_value": self.format_display(language=language),
        }


def parse_typed_metric_value(
    raw_value: Any,
    *,
    value_kind: ValueKind | None = None,
    unit: str | None = None,
    currency: str | None = None,
    scale_factor: Decimal | str | int = Decimal("1"),
    display_hint: str | None = None,
    is_ratio_metric: bool = False,
) -> TypedMetricValue | None:
    """Build a `TypedMetricValue` from explicit metadata (NEVER guessing ratio vs percent from magnitude!)."""
    if raw_value is None or isinstance(raw_value, bool):
        return None
    raw_str = str(raw_value).strip()
    if not raw_str:
        return None

    inferred_kind: ValueKind | None = value_kind
    cleaned = raw_str.replace(",", "")
    if cleaned.endswith("%"):
        cleaned = cleaned[:-1].strip()
        inferred_kind = inferred_kind or "percent"
    elif cleaned.casefold().endswith("pp"):
        cleaned = cleaned[:-2].strip()
        inferred_kind = inferred_kind or "percentage_point"

    try:
        dec = Decimal(cleaned)
    except (InvalidOperation, ValueError):
        return None

    u_norm = str(unit or "").strip()
    u_low = u_norm.casefold()
    if inferred_kind is None:
        if u_low in {"pp", "percentage_point", "percentage_points", "điểm %", "điểm phần trăm"}:
            inferred_kind = "percentage_point"
        elif u_low in {"ratio"}:
            inferred_kind = "ratio"
        elif u_low in {"percent", "pct"}:
            inferred_kind = "percent"
        elif u_low == "%":
            # Providers storing decimal ratios (e.g. 0.3771) with unit="%" often also emit display_value="37.71%".
            # Compare against display_hint explicitly instead of guessing from magnitude (`<= 2.0`)!
            if display_hint and "%" in display_hint:
                hint_clean = display_hint.replace("%", "").replace(",", ".").strip()
                try:
                    hint_dec = Decimal(hint_clean)
                    if abs(dec * Decimal("100") - hint_dec) <= Decimal("0.05") and abs(dec - hint_dec) > Decimal("0.05"):
                        inferred_kind = "ratio"
                    else:
                        inferred_kind = "percent"
                except (InvalidOperation, ValueError):
                    inferred_kind = "percent"
            else:
                inferred_kind = "percent"
        elif is_ratio_metric:
            # Explicit ratio metric with no "%" unit -> canonical decimal ratio
            inferred_kind = "ratio"
        elif u_low in {"vnd", "usd", "eur", "gbp", "jpy", "đồng", "dong"}:
            inferred_kind = "amount"
        elif u_low in {"x", "multiple"}:
            inferred_kind = "multiple"
        elif u_low in {"people", "employees", "người", "shares", "count"}:
            inferred_kind = "count"
        else:
            inferred_kind = "amount"

    cur = currency
    if inferred_kind == "amount":
        if not cur:
            cur = "VND" if u_low in {"vnd", "đồng", "dong"} else (u_norm.upper() or None)
        canon_unit = cur or u_norm or "USD"
    elif inferred_kind == "percentage_point":
        canon_unit = "pp"
        cur = None
    elif inferred_kind in {"ratio", "percent"}:
        canon_unit = "%"
        cur = None
    else:
        canon_unit = u_norm or inferred_kind
        cur = None

    sf = Decimal(str(scale_factor))
    return TypedMetricValue(
        raw_value=dec,
        value_kind=inferred_kind,
        unit=canon_unit,
        currency=cur,
        scale_factor=sf,
    )
