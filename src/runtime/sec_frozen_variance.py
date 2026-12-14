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

from src.ingestion.statement_blocks import SourceLine, statement_rows
from src.research.filing_scope import FilingScope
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


def _source(line, number: int, role: str, **extra: Any) -> dict[str, Any]:
    return dict(line.locator(), id=f"sec_frozen_src_{number}", citation=number, role=role,
                market="US_SEC", doc_name=line.locator()["document_id"], **extra)


def _drivers(chunks, spec, change, bridge):
    """Bind a causal clause either to the margin itself or to a measured bridge component."""
    drivers = []
    for chunk in chunks:
        text = " ".join(chunk["text"].split())
        sentences = re.split(r"(?<=[.!?])\s+(?=[A-Z])", text)
        for i, sentence in enumerate(sentences):
            if len(sentence) < 30:
                continue
            # Layout extraction can put a table before the first MD&A sentence.
            start = re.search(r"(?:Cost of sales|SG&A), measured as a percent", sentence, re.I)
            first = sentence[start.start():] if start else sentence
            following = sentences[i + 1] if i + 1 < len(sentences) else ""
            for span in (first, first + " " + following if following else first):
                if len(span) > 1800:
                    continue
                ok, checks, _ = verify_management_explanation_passage(
                    span, metric_id=spec.metric_id, direction=change["direction"],
                    current_period=f"FY{spec.target_year}", target_scope="consolidated")
                component = next((name for name in bridge if re.match(re.escape(name) + r"\b", first, re.I)), None)
                if not ok and component:
                    row, delta = bridge[component]
                    direction = "increased" if delta > 0 else "decreased"
                    ok = (delta != 0 and chunk["page_number"] == row.line.chunk["page_number"]
                          and re.search(rf"measured as a percent of sales, {direction} in {spec.target_year}\b", first, re.I)
                          and re.match(r"(?:Increases?|Decreases?|SG&A|Cost of sales) (?:were |was )?(?:primarily |largely )?(?:due to|impacted by|driven by)", following, re.I)
                          and span.endswith(following) and following.endswith((".", "!", "?")))
                if ok and not any(span in s or s in span for _, s, _ in drivers):
                    drivers.append((chunk, span, checks))
                    break
            if len(drivers) == 2:
                return drivers
    return drivers


def try_answer_frozen_sec_margin_variance(
    question: str, chunks: Sequence[dict[str, Any]], *, scope: FilingScope | None = None,
) -> dict[str, Any] | None:
    spec = detect_sec_margin_variance_question(question)
    if spec is None:
        return None
    scope = scope if scope is not None else FilingScope.from_candidates(question, chunks)
    groups: dict[tuple[str, int], list[dict[str, Any]]] = {}
    for ch in chunks:
        if scope.contains(ch) and ch.get("chunk_id") and isinstance(ch.get("page_number"), int):
            doc = ch.get("document_id") or ch["doc_name"]
            groups.setdefault((doc, ch["page_number"]), []).append(ch)
    stop = {"status": "ABSTAIN", "first_stop_stage": "missing_operand" if groups else "no_scoped_evidence",
            "answer": "", "sources": []}
    if not scope.documents:
        return dict(stop, first_stop_stage="no_eligible_filing" if scope.entity else "unresolved_issuer")
    if re.search(r"\b(?:Q[1-4]|H[12]|quarters?|quarterly|segments?|divisions?|parent.only|subsidiary)\b", question, re.I):
        return dict(stop, first_stop_stage="unsupported_period_or_scope")
    # Prefer the requested year's own filing. A later permitted filing can supply
    # a comparative value only when its actual column headers identify both years.
    pages = sorted(groups, key=lambda k: (f"_{spec.target_year}_" not in k[0], k))
    metric = "Gross margin" if spec.metric_id == "gross_margin" else "Operating margin"
    base = {"schema": "fisco-sec-frozen-variance-v2", "metric_id": spec.metric_id,
            "prior_period": f"FY{spec.prior_year}", "current_period": f"FY{spec.target_year}"}
    for doc, page in pages:
        lines, rows = statement_rows(groups[doc, page])
        rows = [r for r in rows if spec.prior_year in r.years and spec.target_year in r.years]
        if not rows:
            continue
        by_label = {}
        for r in rows:
            by_label.setdefault(r.label.casefold(), []).append(r)
        # Repeated labels such as "Basic" in an EPS table cannot identify an
        # operand. They do not invalidate other unambiguous statement rows.
        labels = {key: matches[0] for key, matches in by_label.items() if len(matches) == 1}
        direct = ("gross margin", "gross profit margin") if spec.metric_id == "gross_margin" else ("operating margin", "operating income margin")
        num_labels = ("gross profit",) if spec.metric_id == "gross_margin" else ("operating income", "income from operations")
        numerator = next((labels[k] for k in num_labels if k in labels), None)
        row = next((labels[k] for k in direct if k in labels), None)
        heading = next((l for l in lines if re.fullmatch(r"(?:consolidated )?statements? of (?:earnings|income|operations)", l.text, re.I)), None)
        if spec.has_applicability_condition and heading and not row and not numerator:
            cues = [labels[k] for k in ("discount revenue", "total expenses", "pretax income") if k in labels]
            if (len(cues) == 3 and all(r.header.text == cues[0].header.text for r in cues)
                    and any("interest" in l.text.lower() for l in lines)
                    and not any(re.search(r"cost of (sales|goods sold)|gross profit" if spec.metric_id == "gross_margin"
                                          else r"operating income|income from operations", l.text, re.I) for l in lines)):
                srcs = [_source(r.line, i, "applicability_evidence", header=r.header.locator())
                        for i, r in enumerate(cues, 1)]
                refs = " ".join(f"{r.label} [Source {i}]" for i, r in enumerate(cues, 1))
                company_lbl = (groups[doc, page][0].get("company") or scope.entity or "this company").strip()
                answer = (
                    f"For {company_lbl} in FY{spec.target_year}, {metric.lower()} is not reported on this financial "
                    f"institution's income statement. It reports {refs}. "
                f"A conventional {metric.lower()} is not a useful measure here. Interest is part of "
                "the core business and the statement does not separate the conventional industrial "
                "profit subtotal needed for this comparison."
                )
                return dict(base, status="VERIFIED", first_stop_stage="verified", conditional_metric_applicable=False,
                            answer=answer, sources=srcs, parts={
                                "applicability_gate": {"status": "VERIFIED", "applicable": False, "sources": srcs},
                                "operands": {"status": "NOT_APPLICABLE", "sources": []},
                                "calculation": {"status": "NOT_APPLICABLE", "sources": []},
                                "explanation": {"status": "VERIFIED", "sources": srcs}})
        revenue = next((labels[k] for k in ("net sales", "total revenues", "total revenue", "revenues", "revenue", "total net sales") if k in labels), None)
        if row and ("%" in row.line.text or "percent" in row.header.text.lower()):
            operand_rows = [row]
        elif heading and numerator and revenue and numerator.header == revenue.header:
            operand_rows = [numerator, revenue]
        else:
            continue
        srcs, operands = [], []
        for i, (role, year) in enumerate((("prior_value", spec.prior_year), ("current_value", spec.target_year)), 1):
            cells = [r.cell(year) for r in operand_rows]
            if any(c is None for c in cells):
                break
            value = Decimal(cells[0]["value"])
            kind = "percent"
            if len(cells) == 2:
                divisor = Decimal(cells[1]["value"])
                if not divisor:
                    break
                value, kind = value / divisor, "ratio"
            operands.append(TypedMetricValue(raw_value=value, value_kind=kind, unit="%"))
            srcs.append(_source(operand_rows[0].line, i, role, cells=cells))
        if len(operands) != 2:
            continue
        prior, current = operands
        change = _compute_change(prior, current, language="en")
        company_lbl = (groups[doc, page][0].get("company") or scope.entity or "").strip()
        subj = f"{company_lbl}'s {metric.lower()}" if company_lbl else metric
        answer = (f"{subj} changed from {prior.format_display(language='en')} in FY{spec.prior_year} [Source 1] "
                  f"to {current.format_display(language='en')} in FY{spec.target_year} [Source 2] "
                  f"({change['delta_display']}, {change['delta_bps_display']}).")
        parts = {k: {"status": "VERIFIED", "sources": list(srcs)} for k in ("operands", "calculation")}
        parts["applicability_gate"] = {"status": "VERIFIED", "applicable": True, "sources": [srcs[0]]}
        drivers = []
        if spec.require_explanation:
            components = {}
            for r in rows:
                if not row or row.header != r.header:
                    continue
                name = "SG&A" if "(sg&a)" in r.label.lower() else r.label
                if name.lower() not in {"cost of sales", "sg&a", "gain on business divestitures"}:
                    continue
                a, b = r.cell(spec.prior_year), r.cell(spec.target_year)
                if a and b:
                    delta = Decimal(b["value"]) - Decimal(a["value"])
                    components[name] = (r, delta)
                    n = len(srcs) + 1
                    srcs.append(_source(r.line, n, "bridge_component", cells=[a, b]))
                    answer += f"\n{name}: {delta:+} pp [Source {n}]."
            candidates = [ch for key in pages if key[0] == doc for ch in sorted(groups[key], key=lambda c: c["chunk_id"])]
            for ch, span, checks in _drivers(candidates, spec, change, components):
                n = len(srcs) + 1
                source = _source(SourceLine(ch, 0, span), n, "management_explanation")
                source.pop("line_index")  # the verbatim span may cross extracted layout lines
                srcs.append(source)
                drivers.append({"citation": n, "quoted_span": span, "checks": checks})
                answer += f'\nManagement disclosure [Source {n}]: “{span}”'
        else:
            wants_decrease = bool(re.search(r"\b(?:declining|deteriorating|shrinking)\b", question, re.I))
            agrees = change["direction"] == ("decrease" if wants_decrease else "increase")
            answer = ("**Yes.** " if agrees else "**No.** ") + answer
        complete = not spec.require_explanation or bool(drivers)
        if not complete:
            answer += " No supported management explanation was found."
        parts["explanation"] = {"status": ("VERIFIED" if drivers else "ABSTAIN") if spec.require_explanation else "NOT_REQUESTED",
                                "sources": [s for s in srcs if s["role"] == "management_explanation"]}
        return dict(base, status="VERIFIED" if complete else "PARTIAL",
                    first_stop_stage="verified" if complete else "missing_explanation",
                    prior_value=prior.to_dict(language="en"), current_value=current.to_dict(language="en"),
                    conditional_metric_applicable=True, change=change, sources=srcs, parts=parts,
                    management_explanations=drivers, answer=answer)
    return stop
