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
import os
import re
from threading import Lock
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from typing import Any

from src.ingestion.sec_client import RESERVED_ACCEPTANCE_CIKS, RESERVED_ACCEPTANCE_TICKERS
from src.runtime.live_sec_planner import (
    LiveSecPeriodSpec,
    METRIC_SPECS,
    extract_metrics_from_question,
    is_credit_facility_question,
)
from src.runtime.margin_bridge import FilingEvidenceUnit, MarginBridgeRequest

ALL_SUPPORTED_METRICS: frozenset[str] = frozenset(spec[0] for spec in METRIC_SPECS)
SUPPORTED_NARRATIVE_TOPICS: frozenset[str] = frozenset(
    {
        "tariff_risk",
        "legal_proceedings",
        "supply_chain_risk",
        "risk_factors",
        "management_outlook",
        "business_strategy",
        "gross_margin_drivers",
        "open_topic",
    }
)
SUPPORTED_DIMENSION_SCOPES: frozenset[str] = frozenset({"product_category", "segment", "geography"})
SUPPORTED_CURRENCIES: frozenset[str] = frozenset(
    {"USD", "EUR", "GBP", "JPY", "CNY", "CAD", "CHF", "AUD", "KRW", "TWD", "HKD", "SGD", "VND"}
)
SUPPORTED_AGGREGATIONS: frozenset[str] = frozenset({"rolling_4q_sum", "mean_of_ratios", "cagr"})
SUPPORTED_FORMS: frozenset[str] = frozenset({"10-K", "10-Q", "8-K", "10-K/A", "10-Q/A", "8-K/A"})

# Type alias for any pluggable LLM callable: (system_prompt, user_prompt) -> raw JSON/text response
LLMCompletionFn = Callable[[str, str], str]

_JSON_BLOCK_RE = re.compile(r"```(?:json)?\s*([\s\S]*?)```", re.I)
_PERIOD_STR_Q_RE = re.compile(r"^(Q[1-4])\s*(?:FY)?\s*(19\d{2}|20\d{2}|2100)$", re.I)
_PERIOD_STR_FY_RE = re.compile(r"^(?:FY)?\s*(19\d{2}|20\d{2}|2100)$", re.I)
_PERIOD_STR_YTD_RE = re.compile(r"^(?:9M|6M|YTD)\s*(?:FY)?\s*(19\d{2}|20\d{2}|2100)$", re.I)


def build_groq_intent_llm(
    *,
    api_key: str | None = None,
    model_id: str | None = None,
    client: Any = None,
    max_tokens: int = 1536,
    timeout: float = 20.0,
    reasoning_effort: str | None = None,
    max_calls: int | None = None,
) -> LLMCompletionFn:
    """Build a bounded, deterministic (temperature=0) Groq JSON completion callable for NLU compilation.

    Never logs or exposes the API key; raises on missing key only when invoked without an injected client.
    """
    from configs.end_to_end import GENERATOR_MODEL_ID

    resolved_model = (model_id or os.getenv("FISCO_INTENT_MODEL") or GENERATOR_MODEL_ID).strip()
    state: dict[str, Any] = {"client": client}

    remaining = max_calls
    budget_lock = Lock()

    def _reserve() -> None:
        nonlocal remaining
        with budget_lock:
            if remaining is not None:
                if remaining <= 0:
                    raise RuntimeError("intent_call_limit_reached")
                remaining -= 1

    def _get_client() -> Any:
        if state["client"] is not None:
            return state["client"]
        key = (api_key or "").strip()
        if not key:
            from configs.settings import settings

            key = settings.groq_api_key.get_secret_value().strip() or os.getenv("GROQ_API_KEY", "").strip()
        if not key:
            raise ValueError("GROQ_API_KEY is required for Groq NLU compilation")
        from groq import Groq

        state["client"] = Groq(api_key=key, max_retries=0, timeout=timeout)
        return state["client"]

    def _complete(system_prompt: str, user_prompt: str) -> str:
        cli = _get_client()
        kwargs: dict[str, Any] = {
            "model": resolved_model,
            "messages": [
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": user_prompt},
            ],
            "temperature": 0,
            "top_p": 1,
            "max_tokens": max_tokens,
        }
        if reasoning_effort:
            kwargs["reasoning_effort"] = reasoning_effort
        _reserve()
        try:
            resp = cli.chat.completions.create(response_format={"type": "json_object"}, **kwargs)
        except (TypeError, ValueError):
            _reserve()
            kwargs.pop("reasoning_effort", None)
            # Some hosted/mock clients do not accept response_format; retry once without it.
            resp = cli.chat.completions.create(**kwargs)
        usage = getattr(resp, "usage", None)
        _complete.last_usage = {  # type: ignore[attr-defined]
            "prompt_tokens": int(getattr(usage, "prompt_tokens", 0) or 0) if usage is not None else None,
            "completion_tokens": int(getattr(usage, "completion_tokens", 0) or 0) if usage is not None else None,
            "cache_hit": False,
        }
        content = resp.choices[0].message.content or ""
        return str(content)

    _complete.model_id = resolved_model  # type: ignore[attr-defined]
    _complete.provider = "groq"  # type: ignore[attr-defined]
    _complete.last_usage = None  # type: ignore[attr-defined]
    return _complete


def build_env_intent_llm(*, offline: bool = False, model_id: str | None = None) -> LLMCompletionFn | None:
    """Return a Groq NLU compiler when enabled and GROQ_API_KEY is configured, else None.

    Offline mode and CI environments without GROQ_API_KEY cleanly return None with zero network calls.
    """
    if offline:
        return None
    if os.getenv("FISCO_DISABLE_LLM_NLU", "").strip().lower() in {"1", "true", "yes"}:
        return None
    from configs.settings import settings

    key = settings.groq_api_key.get_secret_value().strip() or os.getenv("GROQ_API_KEY", "").strip()
    if not key:
        return None
    limit = os.getenv("FISCO_NLU_MAX_CALLS")
    return build_groq_intent_llm(api_key=key, model_id=model_id, max_calls=int(limit) if limit else None)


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


@dataclass(frozen=True)
class CompiledLiveIntent:
    """Validated, typed output from the Neuro-Symbolic Structured NLU Compiler.

    Downstream `LiveSecService` STILL resolves every issuer against official SEC directories,
    verifies every fact/dimension/citation against official filings, and fails closed on gaps.
    """

    status: str  # "compiled" | "unsupported" | "blocked_reserved" | "incomplete" | "llm_error"
    reason: str
    operation: str  # "lookup" | "compare" | "narrative_qa" | "disclosure_credit_facility" | "unsupported"
    issuers: tuple[str, ...] = ()
    metrics: tuple[str, ...] = ()
    concept_query: str | None = None
    dimensions: tuple[tuple[str, str], ...] = ()
    periods: tuple[LiveSecPeriodSpec, ...] = ()
    aggregation: str | None = None
    window_quarters: int = 1
    requested_currency: str | None = None
    definition_basis: str = "standardized"
    reporting_basis: str = "latest_known_by_cutoff"
    accounting_basis: str = "GAAP"
    requested_form: str | None = None
    narrative_topic: str | None = None
    narrative_query: str | None = None
    model_id: str | None = None


_STRUCTURED_INTENT_COMPILER_PROMPT = (
    "You are FiSco's strict bilingual (English & Vietnamese) financial query compiler for U.S. SEC EDGAR filings.\n"
    "Convert the user's natural-language question into strictly valid JSON matching this schema — NEVER answer the question, "
    "NEVER invent numbers, and NEVER guess missing periods or scopes:\n"
    "{\n"
    "  \"intent_type\": \"lookup\" | \"compare\" | \"narrative_qa\" | \"credit_facility\" | \"unsupported\",\n"
    "  \"issuers\": [\"<ticker or official company name, e.g. AAPL, MSFT, Apple, Microsoft>\"],\n"
    "  \"metrics\": [\"<ONLY from allowed canonical metrics below; leave [] if unmapped GAAP line item or narrative>\"],\n"
    "  \"concept_query\": \"<English GAAP line-item phrase if the question asks for a financial line item NOT in the canonical list, else null>\",\n"
    "  \"dimensions\": [{\"scope\": \"product_category\" | \"segment\" | \"geography\", \"label\": \"<English official segment/product/geography name>\"}],\n"
    "  \"periods\": [{\"mode\": \"explicit\" | \"latest\", \"quarter\": \"Q1\"|\"Q2\"|\"Q3\"|\"Q4\"|null, \"year\": 2025|null, \"year_to_date\": false}],\n"
    "  \"aggregation\": null | \"rolling_4q_sum\" | \"mean_of_ratios\" | \"cagr\",\n"
    "  \"window_quarters\": 1,\n"
    "  \"currency\": null | \"USD\" | \"EUR\" | \"GBP\" | \"JPY\" | \"CNY\" | \"CAD\",\n"
    "  \"definition_basis\": \"standardized\" | \"issuer_defined\",\n"
    "  \"reporting_basis\": \"latest_known_by_cutoff\" | \"as_originally_reported\",\n"
    "  \"accounting_basis\": \"GAAP\" | \"Non-GAAP\",\n"
    "  \"requested_form\": null | \"10-K\" | \"10-Q\" | \"8-K\",\n"
    "  \"narrative_topic\": null | \"tariff_risk\" | \"legal_proceedings\" | \"supply_chain_risk\" | \"risk_factors\" | \"management_outlook\" | \"business_strategy\" | \"gross_margin_drivers\" | \"open_topic\",\n"
    "  \"narrative_query_en\": \"<concise English SEC filing search keywords if intent_type is narrative_qa, else null>\"\n"
    "}\n"
    f"Allowed canonical metrics: {', '.join(sorted(ALL_SUPPORTED_METRICS))}.\n"
    "Rules:\n"
    "1. Preserve EVERY requested issuer, period, dimension/segment/geography, and currency explicitly. Never drop a region or quarter. "
    "When a question intersects two dimensions (e.g. 'Walmart U.S. Grocery' or 'Apple Services in Greater China'), split them into separate entries in dimensions "
    "(e.g. [{\"scope\":\"segment\",\"label\":\"Walmart U.S.\"}, {\"scope\":\"product_category\",\"label\":\"Grocery\"}]).\n"
    "2. Translate colloquial Vietnamese/English nicknames to official SEC tickers (e.g. 'Táo'/'nhà Táo' -> 'AAPL', 'AMEX' -> 'AXP', '3M' -> 'MMM', "
    "'biên lãi ròng' -> 'net_margin', 'biên lợi nhuận gộp' -> 'gross_margin', 'biên lợi nhuận hoạt động' -> 'operating_margin', "
    "'dòng tiền tự do' -> 'free_cash_flow', 'hệ số thanh toán nhanh' -> 'quick_ratio', 'quý cuối 2025' -> Q4 2025, 'cả năm 2024' -> FY2024, 'quý gần nhất'/'quý vừa rồi' -> mode='latest').\n"
    "3. If the user asks for an unmapped GAAP line item (e.g. 'chi phí bán hàng và quản lý', 'hàng tồn kho', 'doanh thu chưa thực hiện', "
    "'deferred revenue', 'stock-based compensation'), put [] in metrics and put the clean English GAAP name in concept_query. "
    "NEVER substitute a partial sub-metric for a composite formula (e.g. NEVER map EBITDA, EBITDA margin, EBITDA less capex, or Inventory Turnover to bare 'operating_income' or 'cost_of_revenue'; leave metrics=[] and put the exact requested formula in concept_query). "
    "NEVER map 'debt' / 'total debt' / 'long-term debt' / 'nợ vay' to 'total_liabilities' (Total Liabilities != Debt); leave metrics=[] and put 'total debt' or 'long term debt' in concept_query.\n"
    "4. If the user asks what management said/disclosed about ANY topic (tariffs, AI, buybacks, antitrust, debt, leases, litigation, guidance, etc.), "
    "set intent_type='narrative_qa', narrative_topic to the closest canonical topic or 'open_topic', and narrative_query_en to 3-8 focused English search terms.\n"
    "5. For trailing four-quarter / TTM free cash flow, set metrics=['ttm_free_cash_flow'], aggregation='rolling_4q_sum', window_quarters=4.\n"
    "6. For multi-year average margin/ratio (e.g. '3-year average operating margin ending FY2024'), expand ALL explicit years in periods and set aggregation='mean_of_ratios'.\n"
    "For compound annual growth use cagr with the two endpoint fiscal years and the base metric. "
    "For spending intensity identify the expense and its ratio to revenue when supported. "
    "For mixed strategy and financial questions preserve quantitative metrics as well as narrative_topic. "
    "For causes of gross margin movements use gross_margin_drivers. Never infer a cause from a ratio.\n"
    "7. If the user asks for stock price predictions, buy/sell investment advice, or non-SEC opinions, return "
    "{\"intent_type\": \"unsupported\", \"issuers\": [\"<any mentioned tickers or company names so FiSco can show verified historical SEC filings for self-evaluation>\"]}."
)


def _is_reserved_issuer_str(raw: str) -> bool:
    cleaned = (raw or "").strip()
    if not cleaned:
        return False
    if cleaned.upper() in RESERVED_ACCEPTANCE_TICKERS:
        return True
    if "performance food group" in cleaned.casefold():
        return True
    digits = re.sub(r"\D", "", cleaned)
    if digits and int(digits) in RESERVED_ACCEPTANCE_CIKS:
        return True
    return False


def _parse_single_proposed_period(item: Any) -> LiveSecPeriodSpec | None:
    if isinstance(item, dict):
        mode = str(item.get("mode") or "").strip().lower()
        if mode == "latest":
            return LiveSecPeriodSpec(mode="latest")
        raw_q = item.get("quarter")
        quarter: str | None = None
        if raw_q is not None and str(raw_q).strip():
            q_up = str(raw_q).strip().upper()
            if q_up in {"Q1", "Q2", "Q3", "Q4"}:
                quarter = q_up
            else:
                return None
        raw_y = item.get("year")
        if raw_y is None or raw_y == "":
            return LiveSecPeriodSpec(mode="latest") if mode != "explicit" else None
        try:
            year = int(raw_y)
        except (TypeError, ValueError):
            return None
        if not 1990 <= year <= 2100:
            return None
        ytd = bool(item.get("year_to_date", False))
        label = f"{quarter} FY{year}" if quarter else f"FY{year}"
        if ytd and quarter == "Q3":
            label = f"9M FY{year}"
        elif ytd and quarter == "Q2":
            label = f"6M FY{year}"
        return LiveSecPeriodSpec(
            mode="explicit",
            fiscal_period=label,
            quarter=quarter,
            year=year,
            year_to_date=ytd,
        )
    if isinstance(item, str):
        text = item.strip()
        if not text:
            return None
        if text.casefold() in {"latest", "most recent", "recent", "latest quarter"}:
            return LiveSecPeriodSpec(mode="latest")
        m_ytd = _PERIOD_STR_YTD_RE.match(text)
        if m_ytd:
            year = int(m_ytd.group(1))
            prefix = text[:2].upper()
            q = "Q3" if prefix == "9M" else ("Q2" if prefix == "6M" else "Q3")
            return LiveSecPeriodSpec(
                mode="explicit",
                fiscal_period=f"{prefix} FY{year}",
                quarter=q,
                year=year,
                year_to_date=True,
            )
        m_q = _PERIOD_STR_Q_RE.match(text)
        if m_q:
            q = m_q.group(1).upper()
            year = int(m_q.group(2))
            return LiveSecPeriodSpec(
                mode="explicit",
                fiscal_period=f"{q} FY{year}",
                quarter=q,
                year=year,
            )
        m_fy = _PERIOD_STR_FY_RE.match(text)
        if m_fy:
            year = int(m_fy.group(1))
            return LiveSecPeriodSpec(
                mode="explicit",
                fiscal_period=f"FY{year}",
                quarter=None,
                year=year,
            )
    return None


def _parse_proposed_periods(raw_periods: Any) -> tuple[LiveSecPeriodSpec, ...]:
    if not isinstance(raw_periods, list):
        return ()
    out: list[LiveSecPeriodSpec] = []
    seen: set[tuple[Any, ...]] = set()
    for item in raw_periods[:8]:
        spec = _parse_single_proposed_period(item)
        if spec is None:
            continue
        key = (spec.mode, spec.fiscal_period, spec.quarter, spec.year, spec.year_to_date)
        if key not in seen:
            seen.add(key)
            out.append(spec)
    return tuple(out)


def _parse_proposed_dimensions(raw_dims: Any) -> tuple[tuple[str, str], ...]:
    if not isinstance(raw_dims, list):
        return ()
    out: list[tuple[str, str]] = []
    seen: set[tuple[str, str]] = set()
    for item in raw_dims[:4]:
        if not isinstance(item, dict):
            continue
        scope = str(item.get("scope") or "").strip().lower()
        label = re.sub(r"\s+", " ", str(item.get("label") or "")).strip()
        if scope not in SUPPORTED_DIMENSION_SCOPES or not label or len(label) > 80:
            continue
        key = (scope, label.casefold())
        if key not in seen:
            seen.add(key)
            out.append((scope, label))
    return tuple(out)


def compile_structured_live_intent(
    question: str,
    *,
    llm_fn: LLMCompletionFn,
    knowledge_as_of: str,
    language: str = "auto",
) -> CompiledLiveIntent:
    """Compile a free-form EN/VI financial question into a strictly validated `CompiledLiveIntent`.

    The LLM acts purely as a semantic compiler; every output slot is allowlist-validated and
    re-verified downstream by deterministic SEC resolution, XBRL binding, CalcNode, and Verifier.
    """
    model_id = getattr(llm_fn, "model_id", None)
    if _is_reserved_issuer_str(question):
        return CompiledLiveIntent(
            status="blocked_reserved",
            reason="sealed_issuer_blocked",
            operation="unsupported",
            model_id=model_id,
        )

    user_payload = {
        "question": question,
        "knowledge_as_of": knowledge_as_of,
        "language_hint": language,
    }
    try:
        raw = llm_fn(_STRUCTURED_INTENT_COMPILER_PROMPT, json.dumps(user_payload, ensure_ascii=False))
    except Exception as exc:
        return CompiledLiveIntent(
            status="llm_error",
            reason=f"llm_error:{type(exc).__name__}",
            operation="unsupported",
            model_id=model_id,
        )

    parsed = _extract_json_payload(raw)
    if not isinstance(parsed, dict):
        return CompiledLiveIntent(
            status="incomplete",
            reason="llm_malformed_json",
            operation="unsupported",
            model_id=model_id,
        )

    for slot, limit in (("issuers", 6), ("periods", 8), ("metrics", len(ALL_SUPPORTED_METRICS)), ("dimensions", 8)):
        values = parsed.get(slot) or []
        if not isinstance(values, list) or len(values) > limit:
            return CompiledLiveIntent(status="incomplete", reason=f"invalid_{slot}", operation="unsupported", model_id=model_id)
    raw_issuers = [
        re.sub(r"\s+", " ", str(x)).strip()
        for x in (parsed.get("issuers") or [])
        if str(x).strip()
    ][:6]
    for iss in raw_issuers:
        if _is_reserved_issuer_str(iss):
            return CompiledLiveIntent(
                status="blocked_reserved",
                reason="sealed_issuer_blocked",
                operation="unsupported",
                model_id=model_id,
            )

    intent_type = str(parsed.get("intent_type") or "").strip().lower()
    if intent_type == "unsupported":
        return CompiledLiveIntent(
            status="unsupported",
            reason="llm_classified_unsupported",
            operation="unsupported",
            issuers=tuple(raw_issuers),
            model_id=model_id,
        )

    valid_metrics: list[str] = []
    for m in (parsed.get("metrics") or []):
        m_norm = str(m).strip().lower()
        if m_norm in ALL_SUPPORTED_METRICS and m_norm not in valid_metrics:
            valid_metrics.append(m_norm)

    concept_raw = parsed.get("concept_query")
    concept_query = re.sub(r"\s+", " ", str(concept_raw)).strip() if concept_raw else None
    if concept_query and (len(concept_query) < 2 or len(concept_query) > 120):
        concept_query = None

    dimensions = _parse_proposed_dimensions(parsed.get("dimensions"))
    periods = _parse_proposed_periods(parsed.get("periods"))

    agg_raw = str(parsed.get("aggregation") or "").strip().lower()
    if (agg_raw and agg_raw not in SUPPORTED_AGGREGATIONS
            or any(_parse_single_proposed_period(item) is None for item in parsed.get("periods") or [])
            or any(str(m).strip().lower() not in ALL_SUPPORTED_METRICS for m in parsed.get("metrics") or [])
            or len(dimensions) < len(parsed.get("dimensions") or [])):
        return CompiledLiveIntent(status="incomplete", reason="invalid_financial_plan", operation="unsupported", model_id=model_id)
    aggregation = agg_raw or None

    try:
        window_quarters = int(parsed.get("window_quarters") or 1)
    except (TypeError, ValueError):
        window_quarters = 1
    if not 1 <= window_quarters <= 12:
        window_quarters = 1

    if aggregation == "rolling_4q_sum" or "ttm_free_cash_flow" in valid_metrics:
        if not valid_metrics or "free_cash_flow" in valid_metrics or "ttm_free_cash_flow" in valid_metrics:
            valid_metrics = ["ttm_free_cash_flow"]
            aggregation = "rolling_4q_sum"
            window_quarters = 4

    ccy_raw = str(parsed.get("currency") or "").strip().upper()
    requested_currency = ccy_raw if ccy_raw in SUPPORTED_CURRENCIES else None

    def_basis = str(parsed.get("definition_basis") or "standardized").strip().lower()
    if def_basis not in {"standardized", "issuer_defined"}:
        def_basis = "standardized"

    rep_basis = str(
        parsed.get("reporting_basis") or parsed.get("revision_policy") or "latest_known_by_cutoff"
    ).strip().lower()
    if rep_basis not in {"as_originally_reported", "latest_known_by_cutoff"}:
        rep_basis = "latest_known_by_cutoff"

    acc_basis = str(parsed.get("accounting_basis") or "GAAP").strip()
    accounting_basis = "Non-GAAP" if acc_basis.casefold() in {"non-gaap", "nongaap"} else "GAAP"

    form_raw = str(parsed.get("requested_form") or "").strip().upper()
    requested_form = form_raw if form_raw in SUPPORTED_FORMS else None

    topic_raw = str(parsed.get("narrative_topic") or "").strip().lower()
    narrative_topic = topic_raw if topic_raw in SUPPORTED_NARRATIVE_TOPICS else None
    nquery_raw = parsed.get("narrative_query_en")
    narrative_query = re.sub(r"\s+", " ", str(nquery_raw)).strip() if nquery_raw else None
    if narrative_query and len(narrative_query) > 200:
        narrative_query = narrative_query[:200].strip()

    if intent_type == "credit_facility":
        operation = "disclosure_credit_facility"
        valid_metrics = ["credit_facility_commitment_change"]
    elif intent_type == "narrative_qa" or narrative_topic is not None:
        operation = "narrative_qa"
        if narrative_topic is None:
            narrative_topic = "open_topic" if narrative_query else None
        if narrative_topic == "open_topic" and not narrative_query:
            return CompiledLiveIntent(
                status="incomplete",
                reason="llm_open_topic_missing_query",
                operation="unsupported",
                model_id=model_id,
            )
    elif intent_type == "compare" or len(raw_issuers) > 1:
        operation = "compare"
    elif valid_metrics or concept_query:
        operation = "lookup"
    else:
        return CompiledLiveIntent(
            status="incomplete",
            reason="llm_missing_actionable_intent",
            operation="unsupported",
            model_id=model_id,
        )

    if not raw_issuers:
        return CompiledLiveIntent(
            status="incomplete",
            reason="llm_missing_issuer",
            operation="unsupported",
            model_id=model_id,
        )

    if not periods and operation in {"lookup", "compare", "narrative_qa"}:
        periods = (LiveSecPeriodSpec(mode="latest"),)

    return CompiledLiveIntent(
        status="compiled",
        reason="llm_structured_plan_compiled",
        operation=operation,
        issuers=tuple(raw_issuers),
        metrics=tuple(valid_metrics),
        concept_query=concept_query,
        dimensions=dimensions,
        periods=periods,
        aggregation=aggregation,
        window_quarters=window_quarters,
        requested_currency=requested_currency,
        definition_basis=def_basis,
        reporting_basis=rep_basis,
        accounting_basis=accounting_basis,
        requested_form=requested_form,
        narrative_topic=narrative_topic,
        narrative_query=narrative_query,
        model_id=model_id,
    )


_VN_INTENT_SYSTEM_PROMPT = (
    "You are FiSco's Vietnam Financial NLU Compiler. Convert a user's Vietnamese or English question "
    "about Vietnamese public companies (HOSE/HNX/UPCOM) into a strictly valid JSON execution plan. "
    "NEVER output financial numbers or guess answers. Return ONLY JSON with keys:\n"
    '{"intent_type": "direct_metric"|"peer_compare"|"version_diff"|"note_table"|"narrative_qa"|"unsupported", '
    '"issuers": [str], "metric_id": str|null, "period": str|null, "scope": "consolidated"|"parent"|null, '
    '"note_query": str|null, "narrative_query": str|null}\n'
    "Allowed metric_id values: revenue, cost_of_revenue, gross_profit, gross_margin, operating_income, "
    "operating_margin, pretax_income, net_income, net_income_parent (profit attributable to owners of the parent on consolidated statements), net_margin, total_assets, total_liabilities, total_equity, "
    "total_liabilities_and_equity, net_interest_income, total_operating_income, operating_expenses_bank, "
    "cir, nim, casa_ratio, npl_ratio, llr, fvtpl_assets, margin_loans, brokerage_revenue, headcount, avg_monthly_income.\n"
    "Period examples: 'FY2024', 'FY2023', 'H1 FY2024', '6M FY2024', null.\n"
    "If the user asks for stock recommendations, buy/sell advice, or price targets, return {\"intent_type\": \"unsupported\"}."
)

VN_ALLOWED_METRICS: frozenset[str] = frozenset({
    "revenue",
    "cost_of_revenue",
    "gross_profit",
    "gross_margin",
    "operating_income",
    "operating_margin",
    "pretax_income",
    "net_income",
    "net_income_parent",
    "net_margin",
    "total_assets",
    "total_liabilities",
    "total_equity",
    "total_liabilities_and_equity",
    "net_interest_income",
    "total_operating_income",
    "operating_expenses_bank",
    "cir",
    "nim",
    "casa_ratio",
    "npl_ratio",
    "llr",
    "fvtpl_assets",
    "margin_loans",
    "brokerage_revenue",
    "headcount",
    "avg_monthly_income",
})


def propose_vn_intent_fallback(
    question: str,
    *,
    llm_fn: LLMCompletionFn,
    known_tickers: Sequence[str] = (),
) -> dict[str, Any]:
    """Bounded Neuro-Symbolic NLU fallback for free-form Vietnamese questions.

    Strictly validates proposed tickers and metric IDs against FiSco's Vietnam allowlist;
    never generates or trusts numeric answers from the LLM.
    """
    try:
        raw = llm_fn(
            _VN_INTENT_SYSTEM_PROMPT,
            json.dumps(
                {"question": question, "known_tickers": sorted(set(t.upper() for t in known_tickers))},
                ensure_ascii=False,
            ),
        )
    except Exception as exc:
        return {"status": "error", "intent_type": "unsupported", "reason": f"vn_nlu_llm_error:{type(exc).__name__}"}

    parsed = _extract_json_payload(raw)
    if not isinstance(parsed, dict):
        return {"status": "invalid", "intent_type": "unsupported", "reason": "vn_nlu_invalid_json"}

    intent_type = str(parsed.get("intent_type") or "unsupported").strip().lower()
    if intent_type not in {"direct_metric", "peer_compare", "version_diff", "note_table", "narrative_qa"}:
        return {"status": "unsupported", "intent_type": "unsupported", "reason": "vn_nlu_classified_unsupported"}

    issuers = parsed.get("issuers") or []
    if not isinstance(issuers, list):
        return {"status": "invalid", "reason": "invalid_vn_issuers"}
    raw_issuers = [str(x).strip().upper() for x in issuers if str(x).strip()]
    if known_tickers and set(raw_issuers) - {t.upper() for t in known_tickers}:
        return {"status": "invalid", "reason": "unknown_vn_issuer"}
    metric_id_raw = parsed.get("metric_id")
    metric_id = str(metric_id_raw).strip() if metric_id_raw else None
    if metric_id and metric_id not in VN_ALLOWED_METRICS:
        metric_id = None

    scope_raw = parsed.get("scope")
    if scope_raw is not None and str(scope_raw) not in {"consolidated", "parent"}:
        return {"status": "invalid", "reason": "invalid_vn_scope"}
    scope = str(scope_raw) if scope_raw else None
    period_raw = parsed.get("period")
    period = str(period_raw).strip() if period_raw else None
    if period and not re.fullmatch(r"(?:(?:Q[1-4]|H1|6M|9M) )?FY20\d{2}", period):
        return {"status": "invalid", "reason": "invalid_vn_period"}

    return {
        "status": "compiled",
        "intent_type": intent_type,
        "issuers": raw_issuers,
        "metric_id": metric_id,
        "period": period,
        "scope": scope,
        "note_query": str(parsed.get("note_query") or "").strip() or None,
        "narrative_query": str(parsed.get("narrative_query") or "").strip() or None,
    }
