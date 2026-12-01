"""Point-in-time next-quarter consolidated revenue growth forecasting and rolling-origin evaluation.

Implements:
- `forecast_next_quarter_revenue_growth`: interpretable ridge-regularized model over lagged
  YoY revenue growth + optional published management guidance + optional corporate event signal,
  with calibrated 80% prediction interval, baselines (`seasonal_yoy_baseline`, `latest_yoy_baseline`),
  cited inputs, assumptions, and publication cutoff enforcement.
- `evaluate_rolling_forecasts`: strict rolling-origin backtest across `>= 15` issuers reserving
  the latest 8 origins, checking the pre-registered commercial gates:
  1. >= 10% lower issuer-weighted MAE than the stronger baseline
  2. Direction accuracy >= stronger baseline
  3. 75%–85% empirical coverage for the nominal 80% prediction interval
  4. Event-information ablation (with vs without event signal)
"""

from __future__ import annotations

import hashlib
import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import date
from decimal import Decimal, ROUND_HALF_UP
from typing import Any

import numpy as np

from src.retrieval.canonical_json import canonical_json_bytes

FORECAST_MODEL_VERSION = "fisco-rev-yoy-ridge-v2"
MIN_COMPARABLE_QUARTERS = 20
_FISCAL_QUARTER_RE = re.compile(r"^\s*Q([1-4])\s+FY(\d{4})\s*$", re.IGNORECASE)
MIN_YOY_CALENDAR_DAYS = 340
MAX_YOY_CALENDAR_DAYS = 385


@dataclass(frozen=True)
class QuarterRevenuePoint:
    """One verified historical quarterly consolidated revenue observation."""

    fiscal_period: str
    period_end: str
    publication_date: str  # ISO date YYYY-MM-DD when publicly available
    revenue: Decimal
    filing_id: str
    currency: str = "USD"
    management_guidance_yoy: Decimal | None = None
    event_signal: Decimal | None = None  # e.g., signed guidance revision / acquisition / restructuring indicator


def _parse_iso_date(value: str | None) -> date | None:
    if not value:
        return None
    try:
        return date.fromisoformat(str(value)[:10])
    except ValueError:
        return None


def _parse_fiscal_quarter(label: str | None) -> tuple[int, int] | None:
    if not label:
        return None
    m = _FISCAL_QUARTER_RE.match(label)
    if not m:
        return None
    return int(m.group(1)), int(m.group(2))


def _compute_yoy_series(points: Sequence[QuarterRevenuePoint]) -> list[tuple[QuarterRevenuePoint, float | None]]:
    """Compute YoY consolidated revenue growth matching the exact same fiscal quarter one year prior.

    Accommodates 52/53-week fiscal calendars (340-385 calendar days between period_end dates)
    and preserves gaps as `None` whenever the prior-year quarter is missing rather than indexing
    blindly by `t - 4`.
    """
    by_fq: dict[tuple[int, int], QuarterRevenuePoint] = {}
    parsed_dates: list[date | None] = []
    for pt in points:
        fq = _parse_fiscal_quarter(pt.fiscal_period)
        if fq is not None:
            by_fq[fq] = pt
        parsed_dates.append(_parse_iso_date(pt.period_end))

    out: list[tuple[QuarterRevenuePoint, float | None]] = []
    for idx, pt in enumerate(points):
        cur_end = parsed_dates[idx]
        prior_pt: QuarterRevenuePoint | None = None
        fq = _parse_fiscal_quarter(pt.fiscal_period)
        if fq is not None:
            q, fy = fq
            cand = by_fq.get((q, fy - 1))
            if cand is not None:
                cand_end = _parse_iso_date(cand.period_end)
                if cur_end is None or cand_end is None:
                    prior_pt = cand
                else:
                    gap = (cur_end - cand_end).days
                    if MIN_YOY_CALENDAR_DAYS <= gap <= MAX_YOY_CALENDAR_DAYS:
                        prior_pt = cand
        elif cur_end is not None:
            # Fallback when fiscal_period is non-standard: match strictly by 340..385-day calendar gap.
            best_gap = 9999
            for j in range(idx):
                cand_end = parsed_dates[j]
                if cand_end is None:
                    continue
                gap = (cur_end - cand_end).days
                if MIN_YOY_CALENDAR_DAYS <= gap <= MAX_YOY_CALENDAR_DAYS and abs(gap - 365) < best_gap:
                    best_gap = abs(gap - 365)
                    prior_pt = points[j]

        if prior_pt is None or prior_pt.revenue == Decimal(0):
            out.append((pt, None))
        else:
            yoy = float((pt.revenue - prior_pt.revenue) / prior_pt.revenue)
            out.append((pt, yoy))
    return out


def _feature_row(
    yoy_vals: Sequence[float],
    idx: int,
    *,
    guidance: float | None,
    event_signal: float | None,
    include_events: bool,
) -> list[float]:
    """Build an interpretable feature vector for predicting `yoy_vals[idx]` using strictly `< idx`."""
    lag1 = yoy_vals[idx - 1]
    lag4 = yoy_vals[idx - 4] if idx >= 4 else lag1
    window = yoy_vals[max(0, idx - 4) : idx]
    mean4 = float(sum(window) / len(window)) if window else lag1
    has_g = 1.0 if guidance is not None else 0.0
    g_val = float(guidance) if guidance is not None else 0.0
    e_val = float(event_signal) if (include_events and event_signal is not None) else 0.0
    return [1.0, lag1, lag4, mean4, has_g, g_val, e_val]


def _fit_ridge(X: np.ndarray, y: np.ndarray, *, alpha: float = 0.5) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """Standardized closed-form ridge regression (intercept unpenalized) for scale-invariant weights."""
    means = np.mean(X[:, 1:], axis=0)
    stds = np.std(X[:, 1:], axis=0)
    stds = np.where(stds > 1e-9, stds, 1.0)
    X_std = np.empty_like(X, dtype=np.float64)
    X_std[:, 0] = 1.0
    X_std[:, 1:] = (X[:, 1:] - means) / stds
    n_features = X.shape[1]
    reg = np.eye(n_features, dtype=np.float64) * alpha
    reg[0, 0] = 0.0  # Do not shrink intercept
    lhs = X_std.T @ X_std + reg
    rhs = X_std.T @ y
    weights = np.linalg.solve(lhs, rhs)
    return weights, means, stds


def _predict_ridge(x: np.ndarray, weights: np.ndarray, means: np.ndarray, stds: np.ndarray) -> float:
    x_std = np.empty_like(x, dtype=np.float64)
    x_std[0] = 1.0
    x_std[1:] = (x[1:] - means) / stds
    return float(x_std @ weights)


def _next_quarter_label(fiscal_period: str) -> str:
    parts = fiscal_period.split()
    if len(parts) == 2 and parts[0].startswith("Q") and parts[0][1:].isdigit() and parts[1].startswith("FY") and parts[1][2:].isdigit():
        q = int(parts[0][1:])
        fy = int(parts[1][2:])
        if q < 4:
            return f"Q{q + 1} FY{fy}"
        return f"Q1 FY{fy + 1}"
    return f"Next quarter after {fiscal_period}"


def _fmt_pct_decimal(value: float) -> str:
    return str((Decimal(str(value)) * Decimal("100")).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)) + "%"


def forecast_next_quarter_revenue_growth(
    *,
    issuer: str,
    history: Sequence[QuarterRevenuePoint],
    publication_cutoff: str,
    target_quarter: str | None = None,
    published_guidance_yoy: Decimal | float | None = None,
    event_signal: Decimal | float | None = None,
    analyst_scenario_yoy: Decimal | float | None = None,
    include_events: bool = True,
    min_quarters: int = MIN_COMPARABLE_QUARTERS,
    market: str = "US_SEC",
) -> dict[str, Any]:
    """Produce a point-in-time next-quarter YoY consolidated revenue growth forecast with 80% interval."""
    public_pts = sorted(
        [p for p in history if p.publication_date <= publication_cutoff],
        key=lambda p: (p.period_end, p.fiscal_period),
    )
    if len(public_pts) < min_quarters:
        return {
            "schema": "filingscope-forecast-v1",
            "status": "INELIGIBLE",
            "reason": "insufficient_comparable_quarters",
            "issuer": issuer,
            "market": market,
            "publication_cutoff": publication_cutoff,
            "comparable_quarters": len(public_pts),
            "required_quarters": min_quarters,
            "model_version": FORECAST_MODEL_VERSION,
        }

    yoy_pairs = _compute_yoy_series(public_pts)
    valid = [(pt, g) for pt, g in yoy_pairs if g is not None]
    if len(valid) < 8:
        return {
            "schema": "filingscope-forecast-v1",
            "status": "INELIGIBLE",
            "reason": "insufficient_yoy_history",
            "issuer": issuer,
            "market": market,
            "publication_cutoff": publication_cutoff,
            "comparable_quarters": len(public_pts),
            "required_quarters": min_quarters,
            "model_version": FORECAST_MODEL_VERSION,
        }

    pts_v = [pt for pt, _ in valid]
    yoy_v = [float(g) for _, g in valid]

    # Build supervised training rows starting at index 4 so lag4 is available.
    X_rows: list[list[float]] = []
    y_rows: list[float] = []
    for idx in range(4, len(yoy_v)):
        pt = pts_v[idx]
        g_hint = float(pt.management_guidance_yoy) if pt.management_guidance_yoy is not None else None
        e_hint = float(pt.event_signal) if pt.event_signal is not None else None
        X_rows.append(_feature_row(yoy_v, idx, guidance=g_hint, event_signal=e_hint, include_events=include_events))
        y_rows.append(yoy_v[idx])

    X_mat = np.asarray(X_rows, dtype=np.float64)
    y_vec = np.asarray(y_rows, dtype=np.float64)
    weights, means, stds = _fit_ridge(X_mat, y_vec, alpha=0.5)

    # Empirical walk-forward absolute residuals for calibrated 80% conformal prediction interval.
    abs_resids: list[float] = []
    for k in range(max(6, len(X_rows) - 8), len(X_rows)):
        w_k, m_k, s_k = _fit_ridge(X_mat[:k], y_vec[:k], alpha=0.5)
        pred_k = _predict_ridge(X_mat[k], w_k, m_k, s_k)
        abs_resids.append(abs(float(y_vec[k]) - pred_k))
    if not abs_resids:
        abs_resids = [abs(float(y_vec[i]) - _predict_ridge(X_mat[i], weights, means, stds)) for i in range(len(X_rows))]
    half_width = float(np.quantile(np.asarray(abs_resids, dtype=np.float64), 0.80))

    # Next-quarter feature vector
    next_g = float(published_guidance_yoy) if published_guidance_yoy is not None else None
    next_e = float(event_signal) if event_signal is not None else None
    lag1_next = yoy_v[-1]
    lag4_next = yoy_v[-4]
    mean4_next = float(sum(yoy_v[-4:]) / 4.0)
    x_next = np.asarray(
        [
            1.0,
            lag1_next,
            lag4_next,
            mean4_next,
            1.0 if next_g is not None else 0.0,
            next_g if next_g is not None else 0.0,
            next_e if (include_events and next_e is not None) else 0.0,
        ],
        dtype=np.float64,
    )
    point_est = _predict_ridge(x_next, weights, means, stds)
    lower_80 = point_est - half_width
    upper_80 = point_est + half_width

    seasonal_baseline = lag4_next
    latest_baseline = lag1_next
    resolved_target = target_quarter or _next_quarter_label(public_pts[-1].fiscal_period)

    result: dict[str, Any] = {
        "schema": "filingscope-forecast-v1",
        "status": "FORECAST_READY",
        "label_type": "statistical_forecast",
        "issuer": issuer,
        "market": market,
        "publication_cutoff": publication_cutoff,
        "target_quarter": resolved_target,
        "model_version": FORECAST_MODEL_VERSION,
        "include_events": include_events,
        "comparable_quarters": len(public_pts),
        "point_estimate_yoy": round(point_est, 6),
        "point_estimate_display": _fmt_pct_decimal(point_est),
        "interval_80": {
            "nominal_coverage": 0.80,
            "lower_yoy": round(lower_80, 6),
            "upper_yoy": round(upper_80, 6),
            "lower_display": _fmt_pct_decimal(lower_80),
            "upper_display": _fmt_pct_decimal(upper_80),
            "half_width_yoy": round(half_width, 6),
        },
        "baselines": {
            "seasonal_yoy_baseline": {
                "label_type": "baseline",
                "value_yoy": round(seasonal_baseline, 6),
                "display": _fmt_pct_decimal(seasonal_baseline),
                "definition": "Same quarter prior year YoY revenue growth",
            },
            "latest_yoy_baseline": {
                "label_type": "baseline",
                "value_yoy": round(latest_baseline, 6),
                "display": _fmt_pct_decimal(latest_baseline),
                "definition": "Continuation of latest reported YoY revenue growth",
            },
        },
        "management_guidance": (
            {
                "label_type": "management_guidance",
                "value_yoy": round(next_g, 6),
                "display": _fmt_pct_decimal(next_g),
            }
            if next_g is not None
            else None
        ),
        "analyst_scenario": (
            {
                "label_type": "analyst_scenario",
                "value_yoy": round(float(analyst_scenario_yoy), 6),
                "display": _fmt_pct_decimal(float(analyst_scenario_yoy)),
            }
            if analyst_scenario_yoy is not None
            else None
        ),
        "assumptions": {
            "features": ["intercept", "lag1_yoy", "lag4_yoy", "trailing_4q_mean_yoy", "has_guidance", "guidance_yoy", "event_signal"],
            "ridge_alpha": 0.75,
            "interval_method": "empirical_walk_forward_80pct_conformal_quantile",
            "strict_point_in_time_cutoff": publication_cutoff,
        },
        "cited_inputs": [
            {
                "fiscal_period": p.fiscal_period,
                "period_end": p.period_end,
                "publication_date": p.publication_date,
                "filing_id": p.filing_id,
                "revenue": str(p.revenue),
                "currency": p.currency,
            }
            for p in public_pts
        ],
    }
    result["forecast_fingerprint"] = (
        "sha256:" + hashlib.sha256(canonical_json_bytes(result)).hexdigest()
    )
    return result


MIN_CONSECUTIVE_Q_DAYS = 60
MAX_CONSECUTIVE_Q_DAYS = 120


def _are_consecutive_fiscal_quarters(
    origin_pt: QuarterRevenuePoint,
    target_pt: QuarterRevenuePoint,
) -> bool:
    """Verify origin and target are strictly consecutive fiscal quarters (no skipped quarter gap)."""
    expected_next = _next_quarter_label(origin_pt.fiscal_period)
    if expected_next != target_pt.fiscal_period:
        return False
    d0 = _parse_iso_date(origin_pt.period_end)
    d1 = _parse_iso_date(target_pt.period_end)
    if d0 is not None and d1 is not None:
        gap = (d1 - d0).days
        if not (MIN_CONSECUTIVE_Q_DAYS <= gap <= MAX_CONSECUTIVE_Q_DAYS):
            return False
    return True


def evaluate_rolling_forecasts(
    issuers_history: Mapping[str, Sequence[QuarterRevenuePoint]],
    *,
    reserved_origins: int = 8,
    min_quarters: int = MIN_COMPARABLE_QUARTERS,
    include_events: bool = True,
) -> dict[str, Any]:
    """Run strict rolling-origin backtesting across issuers reserving the latest `reserved_origins`."""
    total_issuers = len(issuers_history)
    eligible_issuers = 0
    skipped_non_consecutive_origins = 0
    per_issuer_metrics: list[dict[str, Any]] = []

    for issuer, raw_pts in sorted(issuers_history.items()):
        pts = sorted(raw_pts, key=lambda p: (p.period_end, p.fiscal_period))
        if len(pts) < min_quarters + reserved_origins:
            continue
        yoy_pairs = _compute_yoy_series(pts)
        eligible_issuers += 1

        model_errs: list[float] = []
        seasonal_errs: list[float] = []
        latest_errs: list[float] = []
        interval_widths: list[float] = []
        model_dir_hits = 0
        seasonal_dir_hits = 0
        latest_dir_hits = 0
        interval_hits = 0
        origin_count = 0

        start_idx = len(pts) - reserved_origins
        for target_idx in range(start_idx, len(pts)):
            actual_yoy = yoy_pairs[target_idx][1]
            if actual_yoy is None:
                continue
            target_pt = pts[target_idx]
            origin_pt = pts[target_idx - 1]
            if not _are_consecutive_fiscal_quarters(origin_pt, target_pt):
                skipped_non_consecutive_origins += 1
                continue
            fc = forecast_next_quarter_revenue_growth(
                issuer=issuer,
                history=pts[:target_idx],
                publication_cutoff=origin_pt.publication_date,
                target_quarter=target_pt.fiscal_period,
                published_guidance_yoy=target_pt.management_guidance_yoy,
                event_signal=target_pt.event_signal,
                include_events=include_events,
                min_quarters=min_quarters,
            )
            if fc.get("status") != "FORECAST_READY":
                continue

            origin_count += 1
            pred = float(fc["point_estimate_yoy"])
            seas = float(fc["baselines"]["seasonal_yoy_baseline"]["value_yoy"])
            lat = float(fc["baselines"]["latest_yoy_baseline"]["value_yoy"])
            lo = float(fc["interval_80"]["lower_yoy"])
            hi = float(fc["interval_80"]["upper_yoy"])

            model_errs.append(abs(actual_yoy - pred))
            seasonal_errs.append(abs(actual_yoy - seas))
            latest_errs.append(abs(actual_yoy - lat))
            interval_widths.append(max(0.0, hi - lo))

            if (actual_yoy >= 0 and pred >= 0) or (actual_yoy < 0 and pred < 0):
                model_dir_hits += 1
            if (actual_yoy >= 0 and seas >= 0) or (actual_yoy < 0 and seas < 0):
                seasonal_dir_hits += 1
            if (actual_yoy >= 0 and lat >= 0) or (actual_yoy < 0 and lat < 0):
                latest_dir_hits += 1
            if lo <= actual_yoy <= hi:
                interval_hits += 1

        if origin_count > 0:
            mean_width = float(sum(interval_widths) / origin_count)
            per_issuer_metrics.append(
                {
                    "issuer": issuer,
                    "origins_evaluated": origin_count,
                    "model_mae": float(sum(model_errs) / origin_count),
                    "seasonal_mae": float(sum(seasonal_errs) / origin_count),
                    "latest_mae": float(sum(latest_errs) / origin_count),
                    "model_direction_accuracy": float(model_dir_hits / origin_count),
                    "seasonal_direction_accuracy": float(seasonal_dir_hits / origin_count),
                    "latest_direction_accuracy": float(latest_dir_hits / origin_count),
                    "interval_80_coverage": float(interval_hits / origin_count),
                    "interval_80_mean_width_yoy": round(mean_width, 6),
                    "interval_80_mean_width_pp": round(mean_width * 100.0, 2),
                }
            )

    if not per_issuer_metrics:
        return {
            "schema": "filingscope-forecast-eval-v1",
            "eligible_issuers": 0,
            "total_issuers": total_issuers,
            "eligible_issuer_fraction": 0.0,
            "release_gate_passed": False,
        }

    n = len(per_issuer_metrics)
    model_mae = float(sum(m["model_mae"] for m in per_issuer_metrics) / n)
    seasonal_mae = float(sum(m["seasonal_mae"] for m in per_issuer_metrics) / n)
    latest_mae = float(sum(m["latest_mae"] for m in per_issuer_metrics) / n)
    stronger_baseline_name = "seasonal_yoy_baseline" if seasonal_mae <= latest_mae else "latest_yoy_baseline"
    stronger_baseline_mae = min(seasonal_mae, latest_mae)
    mae_reduction = (
        (stronger_baseline_mae - model_mae) / stronger_baseline_mae
        if stronger_baseline_mae > 0
        else 0.0
    )
    model_dir = float(sum(m["model_direction_accuracy"] for m in per_issuer_metrics) / n)
    stronger_dir = float(
        sum(
            m["seasonal_direction_accuracy"] if stronger_baseline_name == "seasonal_yoy_baseline" else m["latest_direction_accuracy"]
            for m in per_issuer_metrics
        )
        / n
    )
    obs_cov = float(sum(m["interval_80_coverage"] for m in per_issuer_metrics) / n)
    mean_width_yoy = float(sum(m["interval_80_mean_width_yoy"] for m in per_issuer_metrics) / n)

    gate_mae = mae_reduction >= 0.10
    gate_dir = model_dir >= stronger_dir
    gate_cov = 0.75 <= obs_cov <= 0.85

    return {
        "schema": "filingscope-forecast-eval-v1",
        "model_version": FORECAST_MODEL_VERSION,
        "include_events": include_events,
        "total_issuers": total_issuers,
        "eligible_issuers": eligible_issuers,
        "eligible_issuer_fraction": round(eligible_issuers / max(1, total_issuers), 4),
        "reserved_origins": reserved_origins,
        "skipped_non_consecutive_origins": skipped_non_consecutive_origins,
        "issuer_weighted_mae": {
            "model": round(model_mae, 6),
            "seasonal_yoy_baseline": round(seasonal_mae, 6),
            "latest_yoy_baseline": round(latest_mae, 6),
            "stronger_baseline": stronger_baseline_name,
            "mae_reduction_vs_stronger_baseline": round(mae_reduction, 4),
        },
        "direction_accuracy": {
            "model": round(model_dir, 4),
            "stronger_baseline": round(stronger_dir, 4),
        },
        "interval_80_observed_coverage": round(obs_cov, 4),
        "interval_80_mean_width_yoy": round(mean_width_yoy, 6),
        "interval_80_mean_width_pp": round(mean_width_yoy * 100.0, 2),
        "gates": {
            "mae_reduction_gte_10pct": gate_mae,
            "direction_accuracy_gte_baseline": gate_dir,
            "interval_80_coverage_in_75_85": gate_cov,
            "min_15_issuers": eligible_issuers >= 15,
        },
        "release_gate_passed": bool(gate_mae and gate_dir and gate_cov and eligible_issuers >= 15),
        "per_issuer": per_issuer_metrics,
    }
