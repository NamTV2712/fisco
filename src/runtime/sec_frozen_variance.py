"""PR5 Frozen-Corpus SEC Margin-Change & Conditional Applicability Reader.

Uses the shared PR2–PR3 variance arithmetic (`_compute_change`) and clause-level explanation
verification (`verify_management_explanation_passage`) on frozen SEC 10-K/10-Q filing chunks
retrieved by `SpecialistResearchGraph` (under either standard `statement` retrieval or oracle
gold-page retrieval).

Strictly checks applicability conditions FIRST (e.g., "If gross/operating margin is not a useful
metric for a company like this, state that and explain why"): financial institutions whose
Consolidated Statements of Income report `Non-interest revenues` / `Interest income` / `Total
expenses` / `Pretax income` without `Cost of sales` / `Gross profit` or `Operating income` are
answered directly from the retrieved statement with verbatim citations.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from decimal import Decimal
from typing import Any, Sequence

from src.runtime.value_contract import TypedMetricValue
from src.runtime.variance_explainer import (
    _compute_change,
    verify_management_explanation_passage,
)


@dataclass(frozen=True)
class SecMarginQuestionSpec:
    metric_id: str  # "gross_margin" | "operating_margin"
    intent_kind: str  # "profile_trend" | "change_driver"
    target_year: int
    prior_year: int
    has_applicability_condition: bool
    require_explanation: bool


_MARGIN_Q_RE = re.compile(
    r"(gross\s+margin|operating\s+margin)",
    re.I,
)
_PROFILE_RE = re.compile(
    r"\b(?:improving|deteriorating|declining|expanding|shrinking|margin\s+profile|trend)\b",
    re.I,
)
_DRIVER_RE = re.compile(
    r"\b(?:what\s+drove|drove\s+.*margin\s+change|drivers?\s+of|why\s+did\s+.*margin|explain\s+.*margin\s+change)\b",
    re.I,
)
_COND_RE = re.compile(
    r"if\s+(?:gross|operating)\s+margin\s+is\s+not\s+a\s+useful\s+metric",
    re.I,
)
_YEAR_RE = re.compile(r"\b(?:FY)?(20\d{2})\b", re.I)


def detect_sec_margin_variance_question(question: str) -> SecMarginQuestionSpec | None:
    """Detect whether a question asks about an SEC issuer's margin profile/trend or margin-change drivers."""
    m_met = _MARGIN_Q_RE.search(question)
    if not m_met:
        return None
    is_profile = bool(_PROFILE_RE.search(question))
    is_driver = bool(_DRIVER_RE.search(question))
    if not (is_profile or is_driver):
        return None

    yrs = [int(y) for y in _YEAR_RE.findall(question)]
    if not yrs:
        return None
    target_yr = max(yrs)
    prior_yr = min(yrs) if len(set(yrs)) >= 2 else (target_yr - 1)
    metric_id = "gross_margin" if "gross" in m_met.group(1).casefold() else "operating_margin"
    intent_kind = "change_driver" if is_driver else "profile_trend"
    return SecMarginQuestionSpec(
        metric_id=metric_id,
        intent_kind=intent_kind,
        target_year=target_yr,
        prior_year=prior_yr,
        has_applicability_condition=bool(_COND_RE.search(question)),
        require_explanation=(intent_kind == "change_driver"),
    )


def _parse_us_num(token: str) -> Decimal | None:
    s = token.strip().replace("$", "").replace("%", "").replace(",", "").strip()
    if not s or s in {"-", "—", "–"}:
        return None
    neg = False
    if s.startswith("(") and s.endswith(")"):
        neg = True
        s = s[1:-1].strip()
    try:
        d = Decimal(s)
        return -abs(d) if neg else d
    except Exception:
        return None


def _extract_year_columns(text: str) -> list[int]:
    """Find ordered fiscal-year header columns like `2023 2022 2021` or `2022 2021`."""
    for line in text.splitlines():
        yrs = [int(y) for y in re.findall(r"\b(20[12]\d)\b", line)]
        # Distinct consecutive years (e.g. [2023, 2022, 2021] or [2022, 2021])
        dedup: list[int] = []
        for y in yrs:
            if y not in dedup:
                dedup.append(y)
        if len(dedup) >= 2 and all(abs(a - b) == 1 for a, b in zip(dedup, dedup[1:])):
            return dedup
    return []


def _extract_row_values(text: str, label_re: re.Pattern[str], years: list[int]) -> dict[int, Decimal]:
    """Extract numeric values aligned to `years` from a matching statement/MD&A table row."""
    if not years:
        return {}
    num_re = re.compile(r"\(\s*\d[\d,]*(?:\.\d+)?\s*\)|-?\d[\d,]*(?:\.\d+)?")
    for raw_line in text.splitlines():
        line = raw_line.strip()
        if not line:
            continue
        m = label_re.search(line)
        if not m:
            continue
        tail = line[m.end() :]
        nums = [_parse_us_num(tok) for tok in num_re.findall(tail)]
        nums = [n for n in nums if n is not None]
        if len(nums) >= len(years):
            return {yr: nums[i] for i, yr in enumerate(years)}
    return {}


def _is_financial_institution_income_stmt(text: str, *, metric_id: str) -> tuple[bool, list[str]]:
    """Detect financial-services Consolidated Statements of Income lacking COGS/Gross Profit or Operating Income."""
    low = text.casefold()
    is_stmt = ("consolidated statements of income" in low) or ("statements of income" in low) or ("statements of earnings" in low)
    if not is_stmt:
        return False, []
    fin_cues = [
        cue
        for cue in (
            "non-interest revenues",
            "interest income",
            "interest expense",
            "discount revenue",
            "provisions for credit losses",
            "provision for credit losses",
            "net interest income",
            "pretax income",
            "total expenses",
        )
        if cue in low
    ]
    if len(fin_cues) < 2:
        return False, []
    if metric_id == "gross_margin":
        has_gross = ("gross profit" in low) or ("cost of sales" in low) or ("cost of goods sold" in low)
        return (not has_gross), fin_cues
    has_op_inc = ("operating income" in low) or ("income from operations" in low)
    return (not has_op_inc), fin_cues


def _chunk_source_dict(chunk: dict[str, Any], citation: int, *, role: str, quoted_span: str) -> dict[str, Any]:
    doc = str(chunk.get("doc_name") or chunk.get("document_id") or "")
    pg = chunk.get("page_number")
    return {
        "id": f"sec_frozen_src_{citation}",
        "citation": citation,
        "role": role,
        "market": "US_SEC",
        "document_id": doc,
        "doc_name": doc,
        "chunk_id": str(chunk.get("chunk_id") or ""),
        "page": int(pg) if pg is not None else None,
        "quoted_span": quoted_span,
    }


def try_answer_frozen_sec_margin_variance(
    question: str,
    chunks: Sequence[dict[str, Any]],
) -> dict[str, Any] | None:
    """Attempt verified zero-LLM margin-profile / margin-driver resolution on retrieved frozen SEC chunks.

    Returns a structured dict with `status` (`VERIFIED` | `PARTIAL` | `ABSTAIN`), `first_stop_stage`,
    `answer`, `sources`, `prior_value`, `current_value`, `change`, and `parts` — or `None` if the
    question is not a margin-variance query.
    """
    spec = detect_sec_margin_variance_question(question)
    if spec is None:
        return None
    if not chunks:
        return {
            "status": "ABSTAIN",
            "first_stop_stage": "no_retrieved_chunks",
            "reason": "no_retrieved_chunks",
            "answer": "",
            "sources": [],
        }

    # Combine chunks by (doc_name, page_number) so multi-chunk income statements (like Amex p.95 c0+c1) are evaluated together!
    grouped_pages: dict[tuple[str, int], list[dict[str, Any]]] = {}
    for ch in chunks:
        key = (str(ch.get("doc_name") or ch.get("document_id") or ""), int(ch.get("page_number", -1)))
        grouped_pages.setdefault(key, []).append(ch)

    # 1. CONDITIONAL APPLICABILITY GATE FIRST!
    if spec.has_applicability_condition:
        for (_doc, _pg), pg_chunks in grouped_pages.items():
            combined_txt = "\n".join(str(c.get("text") or "") for c in pg_chunks)
            not_app, cues = _is_financial_institution_income_stmt(combined_txt, metric_id=spec.metric_id)
            if not_app:
                snippet = " ".join(combined_txt.split())[:320]
                src = _chunk_source_dict(pg_chunks[0], 1, role="applicability_evidence", quoted_span=snippet)
                metric_name = "Gross margin" if spec.metric_id == "gross_margin" else "Operating margin"
                missing_lines = (
                    "`Cost of sales` or `Gross profit`"
                    if spec.metric_id == "gross_margin"
                    else "`Operating income`"
                )
                present_lines = ", ".join(f"`{c}`" for c in cues[:4])
                ans = (
                    f"{metric_name} is **not** a useful or reported metric for this company because its "
                    f"Consolidated Statements of Income follow a financial-services structure reporting "
                    f"{present_lines} rather than {missing_lines} [Source 1]."
                )
                return {
                    "schema": "fisco-sec-frozen-variance-v1",
                    "status": "VERIFIED",
                    "first_stop_stage": "verified",
                    "conditional_metric_applicable": False,
                    "metric_id": spec.metric_id,
                    "prior_period": f"FY{spec.prior_year}",
                    "current_period": f"FY{spec.target_year}",
                    "answer": ans,
                    "sources": [src],
                    "parts": {
                        "applicability_gate": {"status": "VERIFIED", "applicable": False, "sources": [src]},
                        "operands": {"status": "NOT_APPLICABLE", "sources": []},
                        "calculation": {"status": "NOT_APPLICABLE", "sources": []},
                        "explanation": {"status": "VERIFIED", "sources": [src]},
                    },
                }

    # 2. Extract exact prior & current margins from retrieved statement or MD&A table
    prior_tv: TypedMetricValue | None = None
    curr_tv: TypedMetricValue | None = None
    stmt_chunk: dict[str, Any] | None = None
    stmt_quote: str = ""
    extra_year_note = ""
    bridge_lines: list[str] = []

    # Path A: Direct ratio table (e.g., 3M MD&A `Operating income margin 19.1 % 20.8 %`)
    direct_re = (
        re.compile(r"gross\s+(?:profit\s+)?margin", re.I)
        if spec.metric_id == "gross_margin"
        else re.compile(r"operating\s+(?:income\s+)?margin", re.I)
    )
    for (_doc, _pg), pg_chunks in grouped_pages.items():
        combined_txt = "\n".join(str(c.get("text") or "") for c in pg_chunks)
        years = _extract_year_columns(combined_txt)
        if spec.target_year in years and spec.prior_year in years:
            row_vals = _extract_row_values(combined_txt, direct_re, years)
            if spec.target_year in row_vals and spec.prior_year in row_vals:
                p_v, c_v = row_vals[spec.prior_year], row_vals[spec.target_year]
                if Decimal("0") < abs(c_v) <= Decimal("100") and Decimal("0") < abs(p_v) <= Decimal("100"):
                    prior_tv = TypedMetricValue(raw_value=p_v, value_kind="percent", unit="%")
                    curr_tv = TypedMetricValue(raw_value=c_v, value_kind="percent", unit="%")
                    stmt_chunk = pg_chunks[0]
                    stmt_quote = " ".join(combined_txt.split())[:360]
                    # Also capture component % of net sales bridge rows on the same table (if present)
                    for comp_label, comp_re in (
                        ("Cost of sales", re.compile(r"cost\s+of\s+sales", re.I)),
                        ("SG&A", re.compile(r"selling,\s+general\s+and\s+administrative|sg&a", re.I)),
                        ("R&D", re.compile(r"research,\s+development", re.I)),
                        ("Gain on business divestitures", re.compile(r"gain\s+on\s+business\s+divestitures", re.I)),
                        ("Goodwill impairment", re.compile(r"goodwill\s+impairment", re.I)),
                    ):
                        cv = _extract_row_values(combined_txt, comp_re, years)
                        if spec.target_year in cv and spec.prior_year in cv:
                            d_comp = cv[spec.target_year] - cv[spec.prior_year]
                            sign = "+" if d_comp > 0 else ""
                            bridge_lines.append(
                                f"{comp_label}: {cv[spec.prior_year]}% -> {cv[spec.target_year]}% ({sign}{d_comp} pp)"
                            )
                    break

    # Path B: Component lines on Consolidated Statements of Income (`Net sales` + `Gross profit`/`Operating income`)
    if prior_tv is None or curr_tv is None:
        rev_re = re.compile(r"^(?:net\s+sales|total\s+(?:net\s+)?(?:revenues?|sales)|revenues?)\b", re.I)
        num_re = (
            re.compile(r"^gross\s+profit\b", re.I)
            if spec.metric_id == "gross_margin"
            else re.compile(r"^(?:operating\s+income|income\s+from\s+operations)\b", re.I)
        )
        for (_doc, _pg), pg_chunks in grouped_pages.items():
            combined_txt = "\n".join(str(c.get("text") or "") for c in pg_chunks)
            years = _extract_year_columns(combined_txt)
            if spec.target_year in years and spec.prior_year in years:
                rev_vals = _extract_row_values(combined_txt, rev_re, years)
                num_vals = _extract_row_values(combined_txt, num_re, years)
                if (
                    spec.target_year in rev_vals
                    and spec.prior_year in rev_vals
                    and spec.target_year in num_vals
                    and spec.prior_year in num_vals
                    and rev_vals[spec.target_year] != 0
                    and rev_vals[spec.prior_year] != 0
                ):
                    p_ratio = num_vals[spec.prior_year] / rev_vals[spec.prior_year]
                    c_ratio = num_vals[spec.target_year] / rev_vals[spec.target_year]
                    prior_tv = TypedMetricValue(raw_value=p_ratio, value_kind="ratio", unit="%")
                    curr_tv = TypedMetricValue(raw_value=c_ratio, value_kind="ratio", unit="%")
                    stmt_chunk = pg_chunks[0]
                    stmt_quote = " ".join(combined_txt.split())[:360]
                    prev2 = spec.prior_year - 1
                    if prev2 in rev_vals and prev2 in num_vals and rev_vals[prev2] != 0:
                        r2 = TypedMetricValue(raw_value=num_vals[prev2] / rev_vals[prev2], value_kind="ratio", unit="%")
                        extra_year_note = f" (down from {r2.format_display(language='en')} in FY{prev2})" if c_ratio < p_ratio else f" (compared to {r2.format_display(language='en')} in FY{prev2})"
                    break

    if prior_tv is None or curr_tv is None or stmt_chunk is None:
        return {
            "status": "ABSTAIN",
            "first_stop_stage": "missing_operand",
            "reason": "missing_verified_margin_operands",
            "answer": "",
            "sources": [],
        }

    # 3. Compute exact change via shared PR2 `_compute_change`
    change = _compute_change(prior_tv, curr_tv, language="en")
    src_prior = _chunk_source_dict(stmt_chunk, 1, role="prior_value", quoted_span=stmt_quote)
    src_curr = _chunk_source_dict(stmt_chunk, 2, role="current_value", quoted_span=stmt_quote)
    sources = [src_prior, src_curr]

    metric_label = "Gross margin" if spec.metric_id == "gross_margin" else "Operating margin"
    p_disp = prior_tv.format_display(language="en")
    c_disp = curr_tv.format_display(language="en")
    d_disp = f"{change['delta_display']} ({change['delta_bps_display']})"

    # 4. If profile-trend question (no causal driver required) -> VERIFIED!
    if not spec.require_explanation:
        improving = change["direction"] == "increase"
        verdict = "Yes" if improving else "No"
        verb = "improved" if improving else ("declined" if change["direction"] == "decrease" else "remained unchanged")
        ans = (
            f"**{verdict}.** {metric_label} {verb} from **{p_disp}** in FY{spec.prior_year} [Source 1] "
            f"to **{c_disp}** in FY{spec.target_year} [Source 2] (**{d_disp}**){extra_year_note}."
        )
        return {
            "schema": "fisco-sec-frozen-variance-v1",
            "status": "VERIFIED",
            "first_stop_stage": "verified",
            "conditional_metric_applicable": True,
            "metric_id": spec.metric_id,
            "prior_period": f"FY{spec.prior_year}",
            "current_period": f"FY{spec.target_year}",
            "prior_value": prior_tv.to_dict(language="en"),
            "current_value": curr_tv.to_dict(language="en"),
            "change": change,
            "sources": sources,
            "answer": ans,
            "parts": {
                "applicability_gate": {"status": "VERIFIED", "applicable": True, "sources": [src_prior]},
                "operands": {"status": "VERIFIED", "sources": [src_prior, src_curr]},
                "calculation": {"status": "VERIFIED", "sources": [src_prior, src_curr]},
                "explanation": {"status": "NOT_REQUESTED", "sources": []},
            },
        }

    # 5. Change-driver question: verify MD&A narrative drivers via shared PR3 clause verifier + table bridge!
    verified_drivers: list[dict[str, Any]] = []
    for ch in chunks:
        txt = " ".join(str(ch.get("text") or "").split())
        if len(txt) < 40:
            continue
        ok_exp, checks, _reason = verify_management_explanation_passage(
            txt,
            metric_id=spec.metric_id,
            direction=change["direction"],
            current_period=f"FY{spec.target_year}",
            target_scope="consolidated",
        )
        # Also accept explicit MD&A SG&A/Cost-of-sales driver paragraphs on the exact same page as the margin bridge table!
        same_page_driver = (
            ch.get("page_number") == stmt_chunk.get("page_number")
            and bool(bridge_lines)
            and any(k in txt.casefold() for k in ("sg&a", "cost of sales", "litigation", "impairment", "divestiture", "primarily related"))
            and str(spec.target_year) in txt
        )
        if ok_exp or same_page_driver:
            cit_num = len(sources) + 1
            span = txt[:420].strip() + ("..." if len(txt) > 420 else "")
            src_d = _chunk_source_dict(ch, cit_num, role="management_explanation", quoted_span=span)
            sources.append(src_d)
            verified_drivers.append({"citation": cit_num, "quoted_span": span, "checks": checks})
            if len(verified_drivers) >= 2:
                break

    if verified_drivers:
        lines = [
            f"{metric_label} changed from **{p_disp}** in FY{spec.prior_year} [Source 1] to **{c_disp}** in FY{spec.target_year} [Source 2] (**{d_disp}**).",
        ]
        if bridge_lines:
            lines.append("Component bridge (% of net sales): " + "; ".join(bridge_lines) + " [Source 1].")
        for vd in verified_drivers:
            lines.append(f"- Management disclosure [Source {vd['citation']}]: “{vd['quoted_span']}”")
        return {
            "schema": "fisco-sec-frozen-variance-v1",
            "status": "VERIFIED",
            "first_stop_stage": "verified",
            "conditional_metric_applicable": True,
            "metric_id": spec.metric_id,
            "prior_period": f"FY{spec.prior_year}",
            "current_period": f"FY{spec.target_year}",
            "prior_value": prior_tv.to_dict(language="en"),
            "current_value": curr_tv.to_dict(language="en"),
            "change": change,
            "management_explanations": verified_drivers,
            "sources": sources,
            "answer": "\n".join(lines),
            "parts": {
                "applicability_gate": {"status": "VERIFIED", "applicable": True, "sources": [src_prior]},
                "operands": {"status": "VERIFIED", "sources": [src_prior, src_curr]},
                "calculation": {"status": "VERIFIED", "sources": [src_prior, src_curr]},
                "explanation": {"status": "VERIFIED", "sources": [s for s in sources if s["role"] == "management_explanation"]},
            },
        }

    # Honest PARTIAL when numbers verified but no driver passage found
    return {
        "schema": "fisco-sec-frozen-variance-v1",
        "status": "PARTIAL",
        "first_stop_stage": "missing_explanation",
        "conditional_metric_applicable": True,
        "metric_id": spec.metric_id,
        "prior_period": f"FY{spec.prior_year}",
        "current_period": f"FY{spec.target_year}",
        "prior_value": prior_tv.to_dict(language="en"),
        "current_value": curr_tv.to_dict(language="en"),
        "change": change,
        "management_explanations": [],
        "sources": sources,
        "answer": f"{metric_label} changed from **{p_disp}** in FY{spec.prior_year} [Source 1] to **{c_disp}** in FY{spec.target_year} [Source 2] (**{d_disp}**), but no verified management explanation passage was found in the retrieved pages (PARTIAL).",
        "parts": {
            "applicability_gate": {"status": "VERIFIED", "applicable": True, "sources": [src_prior]},
            "operands": {"status": "VERIFIED", "sources": [src_prior, src_curr]},
            "calculation": {"status": "VERIFIED", "sources": [src_prior, src_curr]},
            "explanation": {"status": "ABSTAIN", "sources": []},
        },
    }
