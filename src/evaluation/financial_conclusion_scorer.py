"""M35 Parallel Final-Conclusion Financial Scorer (keeps historical numeric_exact untouched).

Provides a deterministic, metric-aware financial conclusion scorer that runs alongside
``score_numeric_answer`` on the exact same predictions.

Key differences from historical ``score_numeric_answer``:
1. Parses financial multiples (``5.20x``, ``-3.46x``), per-unit rates (``$13.55/boe``,
   ``$77.40 per bbl``), days (``-49.16d``), percentages (without flipping parenthetical
   ``(37.32%)`` to negative unless accounting-negative), currency amounts, and share counts.
2. Excludes calendar date days (``February 13, 2025``), citation brackets (``[1]``,
   ``[Source 1]``), and accounting hierarchy labels (``Level 2``, ``Level 3``).
3. Enforces final-conclusion completeness: when a question/gold expects a derived ratio,
   percentage, multiple, or per-unit rate (e.g., ``$/boe``), listing raw numerator and
   denominator operands without the final computed result is classified explicitly as
   ``missing_final_conclusion`` (match = False).
4. Classifies every mismatch into a deterministic root-cause bucket so historical
   ``0/43`` scores can be decomposed cleanly into real financial errors vs missing
   conclusions vs extra supporting numbers vs formatting/rounding differences.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
from typing import Any

from src.evaluation.answer_metrics import score_numeric_answer

_CITATION_RE = re.compile(r"[\[【][^\]】]*[\]】]")
_DATE_RE = re.compile(
    r"\b(?:jan(?:uary)?|feb(?:ruary)?|mar(?:ch)?|apr(?:il)?|may|jun(?:e)?|"
    r"jul(?:y)?|aug(?:ust)?|sep(?:t(?:ember)?)?|oct(?:ober)?|nov(?:ember)?|"
    r"dec(?:ember)?)\s+\d{1,2}(?:st|nd|rd|th)?,?\s*(?:19|20)\d{2}\b",
    re.IGNORECASE,
)
_NUMERIC_DATE_RE = re.compile(r"\b\d{1,2}/\d{1,2}/(?:19|20)?\d{2}\b")
_NON_METRIC_LABEL_RE = re.compile(
    r"\b(?:level|item|note|part|section|tier|stage|step|quarter|q|fy|form)\s*[-:]?\s*\d+[a-z]?\b",
    re.IGNORECASE,
)
_BARE_YEAR_RE = re.compile(r"(?<![\d.,$])(?:19|20)\d{2}(?![\d.,%x])")
_RESERVE_CLASS_RE = re.compile(r"\b[123]p\b", re.IGNORECASE)
_SCALE_MULT: dict[str, Decimal] = {
    "": Decimal("1"),
    "k": Decimal("1000"),
    "thousand": Decimal("1000"),
    "thousands": Decimal("1000"),
    "m": Decimal("1000000"),
    "mm": Decimal("1000000"),
    "mn": Decimal("1000000"),
    "million": Decimal("1000000"),
    "millions": Decimal("1000000"),
    "b": Decimal("1000000000"),
    "bn": Decimal("1000000000"),
    "billion": Decimal("1000000000"),
    "billions": Decimal("1000000000"),
}

# Ordered by unit specificity so derived units (%, x, $/unit, days, years) bind before bare amounts.
_VALUE_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    (
        "per_unit",
        re.compile(
            r"(?P<sign>[-−+])?\s*\$\s*(?P<num>\d{1,3}(?:,\d{3})*(?:\.\d+)?|\d+(?:\.\d+)?)"
            r"\s*(?:/|per\s+)(?P<unit>boe/d|barrels?\s+of\s+oil\s+equivalent|boe|barrels?|bbls?|mcfe?|mcf|share|mmboe)\b",
            re.IGNORECASE,
        ),
    ),
    (
        "multiple",
        re.compile(
            r"(?P<sign>[-−+])?\s*(?P<num>\d{1,3}(?:,\d{3})*(?:\.\d+)?|\d+(?:\.\d+)?)\s*x\b",
            re.IGNORECASE,
        ),
    ),
    (
        "percent",
        re.compile(
            r"(?P<sign>[-−+])?\s*(?P<num>\d{1,3}(?:,\d{3})*(?:\.\d+)?|\d+(?:\.\d+)?)\s*(?:%|percent\b|percentage\s+points?\b|pp\b)",
            re.IGNORECASE,
        ),
    ),
    (
        "days",
        re.compile(
            r"(?P<sign>[-−+])?\s*(?P<num>\d{1,3}(?:,\d{3})*(?:\.\d+)?|\d+(?:\.\d+)?)\s*(?:days?|d)\b",
            re.IGNORECASE,
        ),
    ),
    (
        "years",
        re.compile(
            r"(?P<sign>[-−+])?\s*(?P<num>\d{1,3}(?:,\d{3})*(?:\.\d+)?|\d+(?:\.\d+)?)\s*years?\b",
            re.IGNORECASE,
        ),
    ),
    (
        "currency",
        re.compile(
            r"(?P<neg_open>\()?\s*(?P<sign>[-−+])?\s*(?:\$|usd\s*)(?P<num>\d{1,3}(?:,\d{3})*(?:\.\d+)?|\d+(?:\.\d+)?)"
            r"\s*(?P<scale>billion|billions|bn|b|million|millions|mm|mn|m|thousand|thousands|k)?(?:\b|(?=\)))"
            r"(?P<neg_close>\))?",
            re.IGNORECASE,
        ),
    ),
    (
        "volume_or_count",
        re.compile(
            r"(?P<sign>[-−+])?\s*(?P<num>\d{1,3}(?:,\d{3})*(?:\.\d+)?|\d+(?:\.\d+)?)"
            r"\s*(?P<unit>mmboe|mboe/d|mboe|mmbbl|bcf|shares?|common\s+shares?)\b",
            re.IGNORECASE,
        ),
    ),
)

_DERIVED_KINDS = frozenset({"per_unit", "multiple", "percent", "days", "years"})

_METRIC_TOLERANCES: dict[str, tuple[Decimal, Decimal]] = {
    # (relative_tolerance, absolute_tolerance)
    "percent": (Decimal("0.015"), Decimal("0.10")),       # 1.5% rel or 0.10 pp rounding
    "multiple": (Decimal("0.02"), Decimal("0.05")),       # 2% rel or 0.05x
    "per_unit": (Decimal("0.02"), Decimal("0.05")),       # 2% rel or $0.05/unit
    "days": (Decimal("0.02"), Decimal("0.25")),           # 2% rel or 0.25d
    "years": (Decimal("0.02"), Decimal("0.05")),          # 2% rel or 0.05yr
    "currency": (Decimal("0.015"), Decimal("1000000")),   # 1.5% rel or $1M rounding (for $B displays)
    "volume_or_count": (Decimal("0.01"), Decimal("0.5")),
}


@dataclass(frozen=True)
class FinancialQuantity:
    kind: str
    value: Decimal
    unit: str
    raw: str
    start: int
    end: int

    def as_dict(self) -> dict[str, Any]:
        return {
            "kind": self.kind,
            "value": format(self.value.normalize(), "f"),
            "unit": self.unit,
            "raw": self.raw,
        }


def _sanitize_text(text: str) -> str:
    cleaned = _CITATION_RE.sub(lambda m: " " * len(m.group(0)), text or "")
    cleaned = _DATE_RE.sub(lambda m: " " * len(m.group(0)), cleaned)
    cleaned = _NUMERIC_DATE_RE.sub(lambda m: " " * len(m.group(0)), cleaned)
    cleaned = _NON_METRIC_LABEL_RE.sub(lambda m: " " * len(m.group(0)), cleaned)
    cleaned = _RESERVE_CLASS_RE.sub(lambda m: " " * len(m.group(0)), cleaned)
    cleaned = _BARE_YEAR_RE.sub(lambda m: " " * len(m.group(0)), cleaned)
    return cleaned


def extract_financial_quantities(text: str) -> tuple[FinancialQuantity, ...]:
    """Extract typed financial quantities without overlapping spans."""
    cleaned = _sanitize_text(text)
    occupied: list[tuple[int, int]] = []
    found: list[FinancialQuantity] = []

    def _overlaps(start: int, end: int) -> bool:
        return any(not (end <= s or start >= e) for s, e in occupied)

    for kind, pattern in _VALUE_PATTERNS:
        for match in pattern.finditer(cleaned):
            start, end = match.span()
            if _overlaps(start, end):
                continue
            num_str = match.group("num").replace(",", "")
            try:
                val = Decimal(num_str)
            except InvalidOperation:
                continue
            sign = match.groupdict().get("sign") or ""
            neg_open = bool(match.groupdict().get("neg_open"))
            neg_close = bool(match.groupdict().get("neg_close"))
            if sign in {"-", "−"} or (neg_open and neg_close):
                val = -abs(val)
            unit = ""
            if kind == "currency":
                scale_tok = (match.groupdict().get("scale") or "").casefold()
                val = val * _SCALE_MULT.get(scale_tok, Decimal("1"))
                unit = "USD"
            elif kind == "per_unit":
                raw_u = re.sub(r"\s+", " ", (match.groupdict().get("unit") or "").casefold()).strip()
                if raw_u in {"barrel", "barrels", "bbl", "bbls"}:
                    unit = "bbl"
                elif "barrel" in raw_u and "oil equivalent" in raw_u:
                    unit = "boe"
                else:
                    unit = raw_u.rstrip("s")
            elif kind == "volume_or_count":
                unit = (match.groupdict().get("unit") or "").casefold().replace("common ", "").rstrip("s")
            else:
                unit = kind
            occupied.append((start, end))
            found.append(
                FinancialQuantity(
                    kind=kind,
                    value=val,
                    unit=unit,
                    raw=match.group(0).strip(),
                    start=start,
                    end=end,
                )
            )
    found.sort(key=lambda q: q.start)
    return tuple(found)


def _quantities_match(pred: FinancialQuantity, gold: FinancialQuantity) -> tuple[bool, bool]:
    """Return (matched_within_policy, exact_value_match)."""
    if pred.kind != gold.kind:
        return False, False
    if pred.kind in {"per_unit", "volume_or_count"} and pred.unit != gold.unit:
        return False, False

    p_val, g_val = pred.value, gold.value
    # Allow sign-insensitive comparison for percentage changes expressed as "decreased by 8%" vs "-8%"
    if pred.kind == "percent" and abs(p_val) == abs(g_val):
        return True, True
    if p_val == g_val:
        return True, True

    rel_tol, abs_tol = _METRIC_TOLERANCES.get(pred.kind, (Decimal("0.01"), Decimal("0.01")))
    # For currency values under $10M, use tighter absolute tolerance ($10k)
    if pred.kind == "currency" and abs(g_val) < Decimal("10000000"):
        abs_tol = Decimal("10000")
    diff = abs(p_val - g_val)
    if pred.kind == "percent":
        diff = min(diff, abs(abs(p_val) - abs(g_val)))
    denom = max(abs(g_val), Decimal("1"))
    if diff <= abs_tol or (diff / denom) <= rel_tol:
        return True, False
    return False, False


def score_final_conclusion_numeric(
    prediction: str,
    gold_answer: str,
    *,
    question: str = "",
    released: bool = True,
) -> dict[str, Any]:
    """Dual-score a prediction: historical ``score_numeric_answer`` + locked final-conclusion policy."""
    historical = score_numeric_answer(prediction, gold_answer)
    gold_qs = extract_financial_quantities(gold_answer)
    pred_qs = extract_financial_quantities(prediction)

    if not gold_qs:
        return {
            "scored": False,
            "conclusion_match": None,
            "exact_conclusion_match": None,
            "failure_bucket": "no_numeric_gold",
            "historical_exact": historical.get("exact_match"),
            "gold_quantities": [],
            "pred_quantities": [q.as_dict() for q in pred_qs],
            "required_derived_kinds": [],
        }

    if not released or not (prediction or "").strip():
        return {
            "scored": True,
            "conclusion_match": False,
            "exact_conclusion_match": False,
            "failure_bucket": "not_released",
            "historical_exact": historical.get("exact_match"),
            "gold_quantities": [q.as_dict() for q in gold_qs],
            "pred_quantities": [],
            "required_derived_kinds": sorted({q.kind for q in gold_qs if q.kind in _DERIVED_KINDS}),
        }

    # If gold contains derived target quantities (%/x/$/unit/days/years), those are required conclusions;
    # otherwise all gold quantities (excluding small par-value $0.01 distractors when share count is asked) are required.
    derived_gold = [q for q in gold_qs if q.kind in _DERIVED_KINDS]
    q_low = (question or "").casefold()
    if derived_gold:
        # Take the final derived conclusion(s); for multi-year series keep distinct targets.
        required_gold = derived_gold
    else:
        required_gold = [
            q for q in gold_qs
            if not (
                q.kind == "currency"
                and q.value <= Decimal("1")
                and "par value" in gold_answer.casefold()
                and "par value" not in q_low
            )
        ] or list(gold_qs)

    required_derived_kinds = sorted({q.kind for q in required_gold if q.kind in _DERIVED_KINDS})
    pred_kinds = {q.kind for q in pred_qs}

    # Check if EVERY required derived kind is missing from prediction (e.g., raw operands listed, no ratio/BOE/%)
    missing_derived_kinds = [k for k in required_derived_kinds if k not in pred_kinds]
    if required_derived_kinds and missing_derived_kinds:
        return {
            "scored": True,
            "conclusion_match": False,
            "exact_conclusion_match": False,
            "failure_bucket": "missing_final_conclusion",
            "missing_derived_kinds": missing_derived_kinds,
            "historical_exact": historical.get("exact_match"),
            "gold_quantities": [q.as_dict() for q in required_gold],
            "pred_quantities": [q.as_dict() for q in pred_qs],
            "required_derived_kinds": required_derived_kinds,
        }

    matched_policy = 0
    matched_exact = 0
    # Match each required gold quantity against any predicted quantity of compatible kind
    # (for multi-year gold like 2022/2023/2024 where prediction answers the current year,
    # also track whether the final/latest gold target matched).
    matched_flags: list[tuple[bool, bool]] = []
    for gq in required_gold:
        best_pol, best_ex = False, False
        for pq in pred_qs:
            pol, ex = _quantities_match(pq, gq)
            if pol:
                best_pol = True
            if ex:
                best_ex = True
                break
        matched_flags.append((best_pol, best_ex))
        if best_pol:
            matched_policy += 1
        if best_ex:
            matched_exact += 1

    all_matched = matched_policy == len(required_gold)
    all_exact = matched_exact == len(required_gold)

    if all_matched:
        if historical.get("exact_match"):
            bucket = "exact_match_both"
        elif not all_exact:
            bucket = "matched_conclusion_rounding_or_unit_diff_in_historical"
        else:
            bucket = "matched_conclusion_extra_supporting_or_parser_diff_in_historical"
    elif matched_policy > 0 and matched_flags[-1][0]:
        bucket = "partial_series_final_year_matched"
    elif matched_policy > 0:
        bucket = "partial_numeric_mismatch"
    else:
        bucket = "financial_value_mismatch"

    return {
        "scored": True,
        "conclusion_match": all_matched,
        "exact_conclusion_match": all_exact,
        "matched_targets": matched_policy,
        "total_targets": len(required_gold),
        "failure_bucket": bucket,
        "historical_exact": historical.get("exact_match"),
        "historical_tp": historical.get("true_positive_count"),
        "historical_gold_n": historical.get("gold_numeric_count"),
        "historical_pred_n": historical.get("predicted_numeric_count"),
        "gold_quantities": [q.as_dict() for q in required_gold],
        "pred_quantities": [q.as_dict() for q in pred_qs],
        "required_derived_kinds": required_derived_kinds,
    }
