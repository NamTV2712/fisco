"""Neuro-Symbolic V2: Pluggable LLM Tool-Calling Intent Fallback & Verified MD&A Driver Proposer.

Design invariant:
- Neural proposers (LLM structured outputs) ONLY propose candidates.
- Every proposed intent is re-validated against canonical allowlists, PFGC blocks, and point-in-time cutoffs.
- Every proposed MD&A margin driver MUST pass deterministic `verify_proposed_margin_drivers`
  (exact unit_id, verbatim quoted_span, issuer/period/direction, causal attribution, and Decimal math).
- Zero unverified LLM claim or number can ever bypass the deterministic verifier.
"""

from __future__ import annotations

import json
import re
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from typing import Any

from src.ingestion.sec_client import RESERVED_ACCEPTANCE_CIKS, RESERVED_ACCEPTANCE_TICKERS
from src.runtime.live_sec_planner import (
    METRIC_SPECS,
    extract_metrics_from_question,
    is_credit_facility_question,
)
from src.runtime.margin_bridge import FilingEvidenceUnit, MarginBridgeRequest

ALL_SUPPORTED_METRICS: frozenset[str] = frozenset(spec[0] for spec in METRIC_SPECS)

# Type alias for any pluggable LLM callable: (system_prompt, user_prompt) -> raw JSON/text response
LLMCompletionFn = Callable[[str, str], str]

_JSON_BLOCK_RE = re.compile(r"```(?:json)?\s*([\s\S]*?)```", re.I)


def _extract_json_payload(raw_text: str) -> Any:
    """Safely extract the first JSON object or array from an LLM response."""
    text = (raw_text or "").strip()
    if not text:
        return None
    m = _JSON_BLOCK_RE.search(text)
    if m:
        text = m.group(1).strip()
    try:
        return json.loads(text)
    except json.JSONDecodeError:
        # Try locating outermost {...} or [...]
        for open_ch, close_ch in (("{", "}"), ("[", "]")):
            start = text.find(open_ch)
            end = text.rfind(close_ch)
            if start != -1 and end > start:
                try:
                    return json.loads(text[start : end + 1])
                except json.JSONDecodeError:
                    continue
    return None


@dataclass(frozen=True)
class ProposerBudget:
    """Hard per-request ceiling for Neuro-Symbolic LLM fallback calls."""

    max_calls: int = 1
    max_units_in_prompt: int = 6
    max_chars_per_unit: int = 900


_DRIVER_SYSTEM_PROMPT = (
    "You are a financial filing evidence extractor. "
    "Given retrieved SEC MD&A filing units and a verified margin change, propose ONLY drivers explicitly "
    "attributed by management in the provided units. "
    "Return strictly valid JSON: {\"drivers\": [{\"driver\": str, \"direction\": \"favorable\"|\"unfavorable\", "
    "\"impact_bp\": number|null, \"unit_id\": str, \"quoted_span\": str, \"kind\": \"observed_driver\"|\"offset\"}]}. "
    "quoted_span MUST be an exact verbatim substring of the cited unit text. "
    "Never invent numbers or extrapolate beyond the text. If no explicit attribution exists, return {\"drivers\": []}."
)


def build_verified_driver_proposer(
    llm_fn: LLMCompletionFn,
    *,
    budget: ProposerBudget | None = None,
) -> Callable[[MarginBridgeRequest, Sequence[FilingEvidenceUnit]], list[dict[str, Any]]]:
    """Build a bounded `driver_proposer` callback compatible with `explain_margin_change_from_units`.

    All returned proposals are strictly verified afterwards by `verify_proposed_margin_drivers`.
    """
    cfg = budget or ProposerBudget()

    def _propose(
        request: MarginBridgeRequest,
        units: Sequence[FilingEvidenceUnit],
    ) -> list[dict[str, Any]]:
        if not units or cfg.max_calls < 1:
            return []
        selected = list(units)[: cfg.max_units_in_prompt]
        formatted_units = []
        for u in selected:
            formatted_units.append(
                {
                    "unit_id": u.unit_id,
                    "section_path": u.section_path,
                    "unit_type": u.unit_type,
                    "text": (u.text or "")[: cfg.max_chars_per_unit],
                }
            )
        user_payload = {
            "issuer": request.issuer,
            "metric_id": request.metric_id,
            "segment_scope": request.segment_scope,
            "period_scope": request.period_scope,
            "reporting_basis": request.reporting_basis,
            "units": formatted_units,
        }
        try:
            raw = llm_fn(_DRIVER_SYSTEM_PROMPT, json.dumps(user_payload, ensure_ascii=False))
        except Exception:
            return []
        parsed = _extract_json_payload(raw)
        if isinstance(parsed, dict) and isinstance(parsed.get("drivers"), list):
            return [d for d in parsed["drivers"] if isinstance(d, dict)]
        if isinstance(parsed, list):
            return [d for d in parsed if isinstance(d, dict)]
        return []

    return _propose


_INTENT_SYSTEM_PROMPT = (
    "You normalize a user's financial research question (English or Vietnamese) into a canonical FiSco query JSON. "
    "Return strictly valid JSON: {\"issuers\": [str], \"metrics\": [str], \"periods\": [str], "
    "\"revision_policy\": \"as_originally_reported\"|\"latest_known_by_cutoff\", \"intent_type\": \"lookup\"|\"compare\"|\"margin_bridge\"|\"unsupported\"}. "
    f"Allowed metrics: {', '.join(sorted(ALL_SUPPORTED_METRICS))}. "
    "Period examples: 'FY2024', 'Q1 FY2026', 'latest'. "
    "If the request asks for stock advice, price predictions, or unsupported non-GAAP metrics without reconciliation, "
    "return {\"intent_type\": \"unsupported\"}."
)


def propose_canonical_live_plan_fallback(
    question: str,
    *,
    llm_fn: LLMCompletionFn,
    knowledge_as_of: str,
    language: str = "auto",
) -> dict[str, Any]:
    """Use bounded LLM structured output ONLY when deterministic extraction cannot resolve metrics/intent.

    The proposed structured JSON is strictly re-validated against FiSco's canonical allowlist,
    PFGC seal, and re-verified through deterministic `extract_metrics_from_question` so downstream
    `plan_live_question` preserves canonical `plan_sha256` invariants.
    """
    from src.runtime.live_sec_planner import (
        assess_question_accounting,
        extract_accounting_basis,
        extract_narrative_topic,
        extract_scope_from_question,
        extract_window_quarters,
    )

    base_metrics = extract_metrics_from_question(question)
    scope, _scope_label = extract_scope_from_question(question)
    topic = extract_narrative_topic(question)
    window_q = extract_window_quarters(question)
    acc_basis = extract_accounting_basis(question)
    fully_accounted, unaccounted = assess_question_accounting(
        question,
        metrics=base_metrics,
        scope=scope,
        topic=topic,
        window_quarters=window_q,
        accounting_basis=acc_basis,
    )
    if (base_metrics and fully_accounted) or is_credit_facility_question(question):
        return {
            "used_llm_fallback": False,
            "metrics": base_metrics,
            "canonical_question": question,
            "fallback_reason": None,
            "unaccounted_clauses": (),
        }

    try:
        raw = llm_fn(
            _INTENT_SYSTEM_PROMPT,
            json.dumps({"question": question, "knowledge_as_of": knowledge_as_of}, ensure_ascii=False),
        )
    except Exception as exc:
        return {
            "used_llm_fallback": True,
            "metrics": (),
            "canonical_question": question,
            "fallback_reason": f"llm_error:{type(exc).__name__}",
        }

    parsed = _extract_json_payload(raw)
    if not isinstance(parsed, dict) or parsed.get("intent_type") == "unsupported":
        return {
            "used_llm_fallback": True,
            "metrics": (),
            "canonical_question": question,
            "fallback_reason": "llm_classified_unsupported",
        }

    raw_issuers = [str(x).strip() for x in (parsed.get("issuers") or []) if str(x).strip()]
    # Strictly enforce PFGC seal even on LLM-proposed issuers
    for iss in raw_issuers:
        if iss.upper() in RESERVED_ACCEPTANCE_TICKERS:
            return {
                "used_llm_fallback": True,
                "metrics": (),
                "canonical_question": question,
                "fallback_reason": "sealed_issuer_blocked",
            }
        digits = re.sub(r"\D", "", iss)
        if digits and int(digits) in RESERVED_ACCEPTANCE_CIKS:
            return {
                "used_llm_fallback": True,
                "metrics": (),
                "canonical_question": question,
                "fallback_reason": "sealed_issuer_blocked",
            }

    valid_metrics = [
        str(m).strip().lower()
        for m in (parsed.get("metrics") or [])
        if str(m).strip().lower() in ALL_SUPPORTED_METRICS
    ]
    raw_periods = [str(p).strip() for p in (parsed.get("periods") or []) if str(p).strip()]
    rev_pol = str(parsed.get("revision_policy") or "as_originally_reported").strip()
    if rev_pol not in {"as_originally_reported", "latest_known_by_cutoff"}:
        rev_pol = "as_originally_reported"

    if not raw_issuers or not valid_metrics:
        return {
            "used_llm_fallback": True,
            "metrics": (),
            "canonical_question": question,
            "fallback_reason": "llm_missing_allowlisted_metric_or_issuer",
        }

    # Re-synthesize a canonical English question and re-verify through deterministic extractors
    metric_words = " and ".join(m.replace("_", " ") for m in valid_metrics[:3])
    issuer_words = " and ".join(raw_issuers[:4])
    period_phrase = f" in {' and '.join(raw_periods[:2])}" if raw_periods else " in the latest quarter"
    rev_phrase = " as originally reported" if rev_pol == "as_originally_reported" else " as revised in later filings"
    verb = "Compare" if len(raw_issuers) > 1 or parsed.get("intent_type") == "compare" else "What was"
    canonical_q = f"{verb} {issuer_words} {metric_words}{period_phrase}{rev_phrase}?"
    compiled_metrics = extract_metrics_from_question(canonical_q)

    return {
        "used_llm_fallback": True,
        "metrics": compiled_metrics,
        "canonical_question": canonical_q,
        "fallback_reason": "llm_structured_intent_verified" if compiled_metrics else "canonical_compile_failed",
        "proposed_json": {
            "issuers": raw_issuers,
            "metrics": valid_metrics,
            "periods": raw_periods,
            "revision_policy": rev_pol,
        },
    }
