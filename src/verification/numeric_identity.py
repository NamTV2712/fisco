"""Strict sign-preserving, precision-bounded numeric identity verification (WP9 Problem A & B).

Separates:
- exact financial identity (same sign, exact magnitude)
- explicit display-precision rounding (only when source has finer precision)
- declared unit/scale conversion (never implicit x100/x1000/x1e6/x1e9 drift)
- strict summary verification (no synthetic pairwise laundering)
"""

from __future__ import annotations

import re
from decimal import Decimal, DecimalException, InvalidOperation, ROUND_HALF_UP

_NUM_RE = re.compile(r"(?<![A-Za-z0-9])(?:\(\s*\d[\d,]*(?:\.\d+)?\s*\)|[+-]?\d[\d,]*(?:\.\d+)?)(?![A-Za-z])")


def extract_signed_decimals(text: str) -> list[Decimal]:
    out: list[Decimal] = []
    for m in _NUM_RE.finditer(text or ""):
        raw = m.group(0).strip()
        neg = raw.startswith("(") and raw.endswith(")")
        core = raw.strip("() ").replace(",", "")
        try:
            val = Decimal(core)
        except (InvalidOperation, DecimalException):
            continue
        if neg:
            val = -abs(val)
        out.append(val)
    return out


def verify_numeric_identity(
    val: Decimal,
    supported_pool: set[Decimal],
    *,
    declared_scale_multipliers: tuple[Decimal, ...] = (Decimal("1"),),
    allow_sign_flip: bool = False,
) -> bool:
    """Return True iff `val` matches a verified source/calculation number with matching sign and display rounding."""
    if val == val.to_integral_value() and Decimal(1900) <= val <= Decimal(2199):
        return val in supported_pool
    if val in supported_pool:
        return True
    if allow_sign_flip and (-val) in supported_pool:
        return True

    val_exp = val.as_tuple().exponent
    decimals = -val_exp if isinstance(val_exp, int) and val_exp < 0 else 0
    quant = Decimal("1").scaleb(-decimals)

    for ref in supported_pool:
        if ref == 0:
            continue
        for mult in declared_scale_multipliers:
            scaled = ref * mult
            if not allow_sign_flip and ((val < 0) != (scaled < 0)):
                continue
            target = abs(scaled) if allow_sign_flip else scaled
            cmp_val = abs(val) if allow_sign_flip else val
            if cmp_val == target:
                return True
            ref_exp = target.normalize().as_tuple().exponent
            ref_decimals = -ref_exp if isinstance(ref_exp, int) and ref_exp < 0 else 0
            if ref_decimals > decimals and target.quantize(quant, rounding=ROUND_HALF_UP) == cmp_val:
                return True
    return False


def filter_verified_summary_strict(
    summary: str,
    verified_numbers: set[Decimal],
    *,
    declared_scale_multipliers: tuple[Decimal, ...] = (Decimal("1"),),
) -> str:
    """Keep only summary sentences whose numbers are strictly verified (no synthetic pairwise laundering)."""
    text = (summary or "").strip()
    if not text:
        return ""
    sentences = [s.strip() for s in re.split(r"(?<=[.!?])\s+(?=[A-Z$0-9(])", text) if s.strip()]
    kept = [
        s for s in sentences
        if all(
            verify_numeric_identity(sn, verified_numbers, declared_scale_multipliers=declared_scale_multipliers)
            for sn in extract_signed_decimals(s)
        )
    ]
    return " ".join(kept).strip()
