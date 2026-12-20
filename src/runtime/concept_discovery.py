"""Milestone P2: Composable financial calculations (4Q rolling sums, mean-of-ratios) & dynamic XBRL concept discovery.

Enforces strict accounting invariants:
- Four-quarter rolling sums (`RollingSumNode`) require 4 consecutive standalone flow quarters
  (rejecting instant balance-sheet metrics, mixed currencies, incompatible scopes, and quarter gaps).
- Mean aggregations (`MeanNode`) explicitly distinguish 'mean_of_ratios' from 'ratio_of_totals'.
- Dynamic concept discovery searches the issuer's actual reported `companyfacts` taxonomy & labels,
  classifying instant vs duration and flagging ambiguous concept matches for clarification.
"""

from __future__ import annotations

import re
import time
from collections.abc import Callable, Sequence
from datetime import date
from decimal import Decimal, InvalidOperation
from typing import Any

from src.ingestion.company_facts import CompanyFactsResolver, INSTANT_METRICS, normalize_cik
from src.ingestion.sec_client import FilingMetadata, IssuerMatch
from src.ingestion.sec_corpus import discover_filings
from src.runtime.calc_tree import GrowthNode, LeafNode, MeanNode, RollingSumNode, evaluate_calc_tree, operand_key_for
from src.runtime.live_sec_planner import LiveSecPlan, compute_evidence_fingerprint
from src.runtime.sec_fact_engine import ResolvedCell, compute_duration_days, format_kpi_value

_WORD_RE = re.compile(r"[a-z0-9]+", re.I)
_CAMEL_RE = re.compile(r"(?<=[a-z0-9])(?=[A-Z])")
_FQ_RE = re.compile(r"^\s*Q([1-4])\s+FY(\d{4})\s*$", re.I)
_CONCEPT_BOILERPLATE_RE = re.compile(
    r"\b(?:what|were|was|is|are|show|give|find|report|tell|me|the|of|for|in|on|at|as|to|from|by|"
    r"originally|reported|latest|current|recent|fiscal|year|quarter|sec|filing|form|10-k|10-q|8-k|"
    r"usd|eur|gbp|jpy|dollars|millions|billions|company|inc|corp|corporation|co|ltd|plc|"
    r"của|là|bao|nhiêu|trong|tại|kỳ|quý|năm|báo|cáo|tài|chính|cho|biết|tính|đến)\b",
    re.I,
)
_PERIOD_STRIP_RE = re.compile(
    r"\b(?:Q[1-4]\s*FY\s*\d{4}|FY\s*\d{4}|Q[1-4]\s*\d{4}|20\d{2}|19\d{2}|10-[KQ](?:/A)?)\b",
    re.I,
)
_VI_CONCEPT_SYNONYMS: tuple[tuple[re.Pattern[str], str], ...] = (
    (re.compile(r"chi\s+phí\s+thưởng\s+cổ\s+phiếu|thưởng\s+bằng\s+cổ\s+phiếu", re.I), "share based compensation"),
    (re.compile(r"khấu\s+hao(?:\s+và\s+hao\s+mòn)?", re.I), "depreciation and amortization"),
    (re.compile(r"chi\s+phí\s+quảng\s+cáo", re.I), "advertising expense"),
    (re.compile(r"doanh\s+thu\s+chưa\s+thực\s+hiện", re.I), "deferred revenue"),
    (re.compile(r"chi\s+phí\s+lãi\s+vay", re.I), "interest expense"),
    (re.compile(r"thuế\s+thu\s+nhập\s+doanh\s+nghiệp", re.I), "income tax expense"),
)


def trailing_quarters(quarter: str, year: int) -> list[tuple[str, int]]:
    end = year * 4 + int(quarter[1]) - 1
    return [(f"Q{slot % 4 + 1}", slot // 4) for slot in range(end - 3, end + 1)]


def _next_fq(label: str | None) -> str | None:
    if not label:
        return None
    m = _FQ_RE.match(label)
    if not m:
        return None
    q, fy = int(m.group(1)), int(m.group(2))
    return f"Q{q + 1} FY{fy}" if q < 4 else f"Q1 FY{fy + 1}"


def _parse_iso(val: str | None) -> date | None:
    if not val:
        return None
    try:
        return date.fromisoformat(str(val)[:10])
    except ValueError:
        return None


def build_four_quarter_rolling_sum_cell(
    quarter_cells_oldest_to_newest: Sequence[ResolvedCell],
    *,
    metric_id: str,
    cell_id: str,
    formula_version: str = "rolling_4q_sum_v1",
) -> ResolvedCell:
    """Build a verified 4-quarter TTM sum cell ONLY from 4 consecutive standalone flow quarters."""
    if not quarter_cells_oldest_to_newest:
        return ResolvedCell(
            cell_id=cell_id, issuer_query="", cik=None, ticker=None, company=None,
            metric_id=metric_id, fiscal_period=None, status="missing",
            reason="four_consecutive_quarters_required",
        )
    last = quarter_cells_oldest_to_newest[-1]
    base_meta = dict(
        cell_id=cell_id,
        issuer_query=last.issuer_query,
        cik=last.cik,
        ticker=last.ticker,
        company=last.company,
        metric_id=metric_id,
        fiscal_period=f"TTM {last.fiscal_period}" if last.fiscal_period else None,
    )

    if len(quarter_cells_oldest_to_newest) != 4:
        return ResolvedCell(**base_meta, status="missing", reason="four_consecutive_quarters_required")

    missing_quarters = [
        c.fiscal_period or f"slot_{idx}"
        for idx, c in enumerate(quarter_cells_oldest_to_newest, start=1)
        if c.status != "verified" or c.value is None or c.calc_tree is None
    ]
    if missing_quarters:
        first_bad = next(
            c for c in quarter_cells_oldest_to_newest
            if c.status != "verified" or c.value is None or c.calc_tree is None
        )
        base_reason = first_bad.reason or "missing_quarter_operand"
        return ResolvedCell(
            **base_meta,
            status="missing",
            reason=f"missing_quarter_operand:{','.join(missing_quarters)}({base_reason})",
        )

    if len({(c.cik, c.metric_id, c.accounting_basis, c.formula_variant) for c in quarter_cells_oldest_to_newest}) != 1:
        return ResolvedCell(**base_meta, status="incomparable", reason="incompatible_quarter_operands")

    for c in quarter_cells_oldest_to_newest:
        if c.metric_id in INSTANT_METRICS:
            return ResolvedCell(**base_meta, status="incomparable", reason="cannot_sum_instant_balance_sheet_metric")
        if c.duration_days is None or not (70 <= c.duration_days <= 110):
            return ResolvedCell(**base_meta, status="incomparable", reason="non_standalone_quarter_operand")

    units = {c.unit for c in quarter_cells_oldest_to_newest}
    if len(units) != 1:
        return ResolvedCell(**base_meta, status="incomparable", reason="currency_mismatch")
    scopes = {c.reporting_scope for c in quarter_cells_oldest_to_newest}
    if len(scopes) != 1:
        return ResolvedCell(**base_meta, status="incomparable", reason="reporting_scope_mismatch")

    # Enforce strict consecutive fiscal quarters (no gaps!)
    for idx in range(1, 4):
        prev_c = quarter_cells_oldest_to_newest[idx - 1]
        cur_c = quarter_cells_oldest_to_newest[idx]
        expected_next = _next_fq(prev_c.fiscal_period)
        if expected_next is None or cur_c.fiscal_period != expected_next:
            return ResolvedCell(**base_meta, status="incomparable", reason="non_consecutive_quarters")
        d_prev = _parse_iso(prev_c.period_end)
        d_cur = _parse_iso(cur_c.period_end)
        start = _parse_iso(cur_c.period_start)
        if not d_prev or not d_cur or (start and (start - d_prev).days != 1) or not (70 <= (d_cur - d_prev).days <= 110) or (not start and (d_cur - d_prev).days != cur_c.duration_days):
            return ResolvedCell(**base_meta, status="incomparable", reason="non_consecutive_quarter_dates")

    unit = last.unit or "USD"
    tree = RollingSumNode(
        terms=tuple(c.calc_tree for c in quarter_cells_oldest_to_newest if c.calc_tree is not None),
        unit=unit,
        window_size=4,
    )
    total_val = evaluate_calc_tree(tree)
    all_ops = tuple(op for c in quarter_cells_oldest_to_newest for op in c.operands)
    first_c = quarter_cells_oldest_to_newest[0]
    return ResolvedCell(
        **base_meta,
        status="verified",
        reason=None,
        value=total_val,
        display_value=format_kpi_value(metric_id, total_val, unit),
        unit=unit,
        period_start=first_c.period_start,
        period_end=last.period_end,
        duration_days=sum(int(c.duration_days or 91) for c in quarter_cells_oldest_to_newest),
        derived=True,
        derivation_method="rolling_4q_sum",
        formula_expression=" + ".join(str(c.value) for c in quarter_cells_oldest_to_newest),
        formula_version=formula_version,
        formula_variant="four_consecutive_standalone_quarters_sum",
        operands=all_ops,
        calc_tree=tree,
        accounting_basis=last.accounting_basis,
        reporting_scope=last.reporting_scope,
    )


def build_cagr_cell(first: ResolvedCell, last: ResolvedCell) -> ResolvedCell:
    """Annualize comparable positive monetary facts over elapsed fiscal years."""
    base = dict(cell_id="cagr", issuer_query=last.issuer_query, cik=last.cik, ticker=last.ticker,
                company=last.company, metric_id=last.metric_id,
                fiscal_period=f"{first.fiscal_period}–{last.fiscal_period}")
    for cell in (first, last):
        if cell.status != "verified" or not cell.operands or cell.calc_tree is None or cell.value is None:
            return ResolvedCell(**base, status="missing", reason=cell.reason or "missing_cagr_endpoint")
        if (cell.value <= 0 or cell.derived or not cell.cik or not cell.period_end
                or not re.fullmatch(r"FY\d{4}", cell.fiscal_period or "")
                or not re.fullmatch("[A-Z]{3}", cell.unit or "")
                or (cell.period_start and not 350 <= (cell.duration_days or 0) <= 378)):
            return ResolvedCell(**base, status="incomparable", reason="invalid_cagr_endpoint")
    years = int(last.fiscal_period[-4:]) - int(first.fiscal_period[-4:])
    if (years <= 0 or first.period_end >= last.period_end or first.cik != last.cik
            or first.unit != last.unit or first.metric_id != last.metric_id
            or first.accounting_basis != last.accounting_basis or first.reporting_scope != last.reporting_scope):
        return ResolvedCell(**base, status="incomparable", reason="incompatible_cagr_endpoints")
    tree = GrowthNode(current=last.calc_tree, prior=first.calc_tree, annualization_years=years)
    value = evaluate_calc_tree(tree)
    return ResolvedCell(
        **base, status="verified", value=value, unit="percent",
        display_value=format_kpi_value(last.metric_id, value, "percent"),
        period_start=first.period_end, period_end=last.period_end,
        derived=True, derivation_method="cagr", formula_version="cagr_v1",
        formula_expression=f"({last.value} / {first.value}) ^ (1 / {years}) - 1",
        operands=first.operands + last.operands, calc_tree=tree,
        reporting_scope=last.reporting_scope, accounting_basis=last.accounting_basis,
    )


def build_mean_ratio_cell(
    period_cells: Sequence[ResolvedCell],
    *,
    metric_id: str,
    cell_id: str,
    aggregation_kind: str = "mean_of_ratios",
    formula_version: str = "mean_ratio_v1",
) -> ResolvedCell:
    """Compute an audited arithmetic mean over verified ratio cells, explicitly recording mean_of_ratios."""
    if not period_cells:
        return ResolvedCell(
            cell_id=cell_id, issuer_query="", cik=None, ticker=None, company=None,
            metric_id=metric_id, fiscal_period=None, status="missing",
            reason="no_periods_for_mean",
        )
    last = period_cells[-1]
    first = period_cells[0]
    label = f"Mean ({first.fiscal_period}..{last.fiscal_period})" if len(period_cells) > 1 else last.fiscal_period
    base_meta = dict(
        cell_id=cell_id,
        issuer_query=last.issuer_query,
        cik=last.cik,
        ticker=last.ticker,
        company=last.company,
        metric_id=metric_id,
        fiscal_period=label,
    )
    missing_periods = [
        c.fiscal_period or f"period_{idx}"
        for idx, c in enumerate(period_cells, start=1)
        if c.status != "verified" or c.value is None or c.calc_tree is None
    ]
    if missing_periods:
        first_bad = next(
            c for c in period_cells
            if c.status != "verified" or c.value is None or c.calc_tree is None
        )
        return ResolvedCell(
            **base_meta,
            status="missing",
            reason=f"missing_period_for_mean:{','.join(missing_periods)}({first_bad.reason or 'missing'})",
        )
    units = {c.unit for c in period_cells}
    if len(units) != 1:
        return ResolvedCell(**base_meta, status="incomparable", reason="unit_mismatch")
    scopes = {c.reporting_scope for c in period_cells}
    if len(scopes) != 1:
        return ResolvedCell(**base_meta, status="incomparable", reason="reporting_scope_mismatch")

    unit = last.unit or "percent"
    tree = MeanNode(
        terms=tuple(c.calc_tree for c in period_cells if c.calc_tree is not None),
        unit=unit,
        aggregation_kind=aggregation_kind,
    )
    val = evaluate_calc_tree(tree)
    all_ops = tuple(op for c in period_cells for op in c.operands)
    return ResolvedCell(
        **base_meta,
        status="verified",
        reason=None,
        value=val,
        display_value=format_kpi_value(metric_id, val, unit),
        unit=unit,
        period_start=first.period_start,
        period_end=last.period_end,
        duration_days=None,
        derived=True,
        derivation_method=aggregation_kind,
        formula_expression=f"({' + '.join(str(c.value) for c in period_cells)}) / {len(period_cells)}",
        formula_version=formula_version,
        formula_variant=aggregation_kind,
        operands=all_ops,
        calc_tree=tree,
        accounting_basis=last.accounting_basis,
        reporting_scope=last.reporting_scope,
    )


def _stem_token(tok: str) -> str:
    w = tok.casefold()
    if len(w) > 4 and w.endswith("ies"):
        return w[:-3] + "y"
    if len(w) > 4 and w.endswith("es") and not w.endswith(("ses", "xes", "zes")):
        return w[:-1]
    if len(w) > 3 and w.endswith("s") and not w.endswith("ss"):
        return w[:-1]
    return w


def _char_trigrams(text: str) -> dict[str, int]:
    cleaned = re.sub(r"[^a-z0-9]+", " ", (text or "").casefold()).strip()
    if len(cleaned) < 3:
        return {}
    padded = f" {cleaned} "
    counts: dict[str, int] = {}
    for i in range(len(padded) - 2):
        tri = padded[i : i + 3]
        counts[tri] = counts.get(tri, 0) + 1
    return counts


def _trigram_cosine(a: dict[str, int], b: dict[str, int]) -> float:
    if not a or not b:
        return 0.0
    dot = sum(v * b.get(k, 0) for k, v in a.items())
    if dot <= 0:
        return 0.0
    na = sum(v * v for v in a.values()) ** 0.5
    nb = sum(v * v for v in b.values()) ** 0.5
    return dot / (na * nb) if na > 0 and nb > 0 else 0.0


def discover_issuer_concepts(
    facts_payload: dict[str, Any],
    query: str,
    *,
    top_k: int = 5,
    cutoff: date | None = None,
) -> dict[str, Any]:
    """Search the issuer's actual reported Company Facts concepts, labels, and descriptions.

    Combines exact/stemmed token matching with pure-Python character-trigram similarity so natural
    financial line-item phrasing resolves dynamically without hardcoded concept synonym tables.
    Returns ranked candidate concepts with instant/duration classification and flags ambiguity
    when the top two candidates have close match scores and differing latest values.
    """
    q_tokens = [w.casefold() for w in _WORD_RE.findall(query) if len(w) >= 2]
    if not q_tokens:
        return {"query": query, "candidates": [], "ambiguity_detected": False}
    q_stems = [_stem_token(t) for t in q_tokens]
    q_trigrams = _char_trigrams(" ".join(q_tokens))

    facts_root = facts_payload.get("facts") or {}
    scored: list[tuple[float, dict[str, Any]]] = []

    for taxonomy in ("us-gaap", "ifrs-full"):
        tax_map = facts_root.get(taxonomy)
        if not isinstance(tax_map, dict):
            continue
        for tag, body in tax_map.items():
            if not isinstance(body, dict):
                continue
            label = str(body.get("label") or "")
            desc = str(body.get("description") or "")
            split_tag = _CAMEL_RE.sub(" ", tag).casefold()
            label_low = label.casefold()
            desc_low = desc.casefold()

            tag_words = split_tag.split()
            tag_stems = {_stem_token(w) for w in tag_words}
            label_words = [w.casefold() for w in _WORD_RE.findall(label_low)]
            label_stems = {_stem_token(w) for w in label_words}
            score = 0.0
            matched_tag_words = 0
            for tok, stem in zip(q_tokens, q_stems):
                if tok in tag_words or stem in tag_stems:
                    score += 3.0
                    matched_tag_words += 1
                elif tok in split_tag or stem in split_tag:
                    score += 1.5
                if tok in label_words or stem in label_stems:
                    score += 2.5
                elif tok in label_low or stem in label_low:
                    score += 1.2
                if tok in desc_low or stem in desc_low:
                    score += 0.4
            if score <= 0.0:
                continue
            if tag_words:
                score += 4.0 * (matched_tag_words / len(tag_words))
            sim = _trigram_cosine(q_trigrams, _char_trigrams(f"{split_tag} {label_low}"))
            if sim >= 0.35:
                score += 2.5 * sim

            units_map = body.get("units") or {}
            if not isinstance(units_map, dict) or not units_map:
                continue
            latest_obs: dict[str, Any] | None = None
            has_start = 0
            total_obs = 0
            for unit_name, obs_list in units_map.items():
                if not isinstance(obs_list, list):
                    continue
                for o in obs_list:
                    if cutoff and (not o.get("filed") or o["filed"] > cutoff.isoformat()):
                        continue
                    total_obs += 1
                    if o.get("start"):
                        has_start += 1
                    end_s = str(o.get("end") or "")
                    if latest_obs is None or end_s > str(latest_obs.get("end") or ""):
                        latest_obs = {**o, "_unit": unit_name}
            if latest_obs is None:
                continue

            period_kind = "duration" if has_start > (total_obs / 2) else "instant"
            scored.append(
                (
                    score,
                    {
                        "concept": f"{taxonomy}:{tag}",
                        "label": label or tag,
                        "description": desc[:300],
                        "period_kind": period_kind,
                        "units": sorted(units_map.keys()),
                        "latest_end": latest_obs.get("end"),
                        "latest_value": str(latest_obs.get("val")),
                        "latest_unit": latest_obs.get("_unit"),
                        "latest_accession": latest_obs.get("accn"),
                        "score": round(score, 3),
                    },
                )
            )

    scored.sort(key=lambda item: (item[0], str(item[1].get("latest_end") or "")), reverse=True)
    candidates = [item[1] for item in scored[:top_k]]

    ambiguity = False
    if len(candidates) >= 2:
        s0, s1 = candidates[0]["score"], candidates[1]["score"]
        if s0 > 0 and (s1 / s0) >= 0.85 and candidates[0]["latest_value"] != candidates[1]["latest_value"]:
            ambiguity = True

    return {
        "query": query,
        "candidates": candidates,
        "ambiguity_detected": ambiguity,
        "recommended_concept": None if ambiguity else (candidates[0]["concept"] if candidates else None),
    }


def extract_concept_query_phrase(
    question: str,
    *,
    entity_names: Sequence[str] = (),
) -> str | None:
    """Extract the unmapped financial concept phrase from a Chat question for dynamic XBRL discovery."""
    text = question
    for pat, repl in _VI_CONCEPT_SYNONYMS:
        text = pat.sub(f" {repl} ", text)
    for name in entity_names:
        if name and len(name.strip()) >= 2:
            text = re.sub(r"(?<!\w)" + re.escape(name.strip()) + r"(?:'s)?(?!\w)", " ", text, flags=re.I)
            for part in re.findall(r"[A-Za-z0-9]{3,}", name):
                if part.casefold() not in {"inc", "corp", "company", "holdings", "group"}:
                    text = re.sub(r"(?<!\w)" + re.escape(part) + r"(?:'s)?(?!\w)", " ", text, flags=re.I)
    text = _PERIOD_STRIP_RE.sub(" ", text)
    text = re.sub(r"['’]s\b", " ", text)
    text = re.sub(r"[^A-Za-z0-9\s-]", " ", text)
    text = text.replace("-", " ")
    text = _CONCEPT_BOILERPLATE_RE.sub(" ", text)
    tokens = [t.casefold() for t in _WORD_RE.findall(text) if len(t) >= 2]
    if not tokens:
        return None
    return " ".join(tokens[:8])


def resolve_discovered_concept_question(
    service: Any,
    *,
    question: str,
    plan: LiveSecPlan,
    issuer: IssuerMatch,
    cutoff: date,
    out_lang: str,
    started_perf: float,
    emit: Callable[[Any], None],
) -> dict[str, Any] | None:
    """Resolve an unmapped SEC financial line item via dynamic XBRL concept discovery.

    Returns None when the question does not match any credible XBRL concept in the issuer's
    Company Facts so the caller can fall back to standard unsupported handling.
    """
    from src.runtime.live_sec import PERIODIC_FORMS
    from src.runtime.peer_grid import _discover_quarter_slots

    phrase = plan.concept_query or extract_concept_query_phrase(
        question,
        entity_names=(issuer.ticker, issuer.title, *plan.entities),
    )
    if not phrase:
        return None

    sub_payload, _, hist_tables, _ = service._load_submissions(
        issuer.cik, force_revalidate=False, knowledge_as_of=cutoff, start_date=plan.submission_start,
    )
    facts_payload, _ = service._load_company_facts(issuer.cik, force_revalidate=False)
    discovery = discover_issuer_concepts(facts_payload, phrase, top_k=5, cutoff=cutoff)
    candidates = discovery.get("candidates") or []
    q_tokens = [t for t in _WORD_RE.findall(phrase) if len(t) >= 2]
    if not candidates:
        return None

    top = candidates[0]
    min_score = max(4.0, 2.0 * len(q_tokens))
    if float(top.get("score") or 0.0) < min_score:
        return None

    # Ambiguous concept match -> explicitly show competing XBRL concepts & values!
    if discovery.get("ambiguity_detected"):
        cand_summary = "; ".join(
            f"{c['concept']} ({c['label']}, latest={c['latest_value']} {c['latest_unit']})"
            for c in candidates[:3]
        )
        return service._abstain_result(
            question=question,
            status="ABSTAIN",
            cutoff=cutoff,
            freshness_outcome="ambiguous_xbrl_concept",
            reason_codes=("ambiguous_xbrl_concept",),
            message_en=(
                f"Multiple XBRL concepts in {issuer.ticker}'s SEC filings match '{phrase}' with differing values: "
                f"{cand_summary}. Please specify the exact line item."
            ),
            message_vi=(
                f"Nhiều chỉ tiêu XBRL trong hồ sơ SEC của {issuer.ticker} khớp với '{phrase}' nhưng có giá trị khác nhau: "
                f"{cand_summary}. Vui lòng chỉ rõ khoản mục cần tra cứu."
            ),
            elapsed_ms=int((time.perf_counter() - started_perf) * 1000),
            out_lang=out_lang,
            extra={"discovered_concepts": candidates, "concept_query": phrase},
            plan=plan.to_canonical_dict(),
        )

    rec_concept = str(discovery["recommended_concept"])
    tax, tag = rec_concept.split(":", 1)
    concept_body = ((facts_payload.get("facts") or {}).get(tax) or {}).get(tag) or {}
    units_map = concept_body.get("units") or {}
    period_kind = str(top.get("period_kind") or "duration")

    periodic_filings = discover_filings(
        sub_payload,
        cik=issuer.cik,
        ticker=issuer.ticker,
        cutoff=cutoff,
        forms=PERIODIC_FORMS,
        historical_tables=hist_tables,
    )
    filings_by_acc = {f.accession_number: f for f in periodic_filings}
    report_dates = {f.accession_number: f.report_date for f in periodic_filings if f.report_date}
    resolver = CompanyFactsResolver(facts_payload, expected_cik=issuer.cik, report_dates=report_dates)
    slots = _discover_quarter_slots(periodic_filings, resolver, cutoff=cutoff, history_quarters=24)

    explicit = [p for p in plan.periods if p.mode == "explicit" and p.year]
    target_quarter = explicit[0].quarter if explicit else None
    target_year = explicit[0].year if explicit else None
    target_label = explicit[0].fiscal_period if explicit else None
    want_ytd = bool(explicit[0].year_to_date) if explicit else False

    target_end: str | None = None
    if target_year is not None:
        want_q = target_quarter or "Q4"
        target_end = next((end_iso for q, fy, end_iso in slots if q == want_q and fy == int(target_year)), None)
    elif slots and any(p.mode == "latest" for p in plan.periods):
        q_last, fy_last, target_end = slots[-1]
        target_quarter = q_last
        target_year = fy_last
        target_label = f"{q_last} FY{fy_last}"

    if target_end is None:
        return service._abstain_result(
            question=question,
            status="ABSTAIN",
            cutoff=cutoff,
            freshness_outcome="requested_period_unavailable",
            reason_codes=("requested_period_unavailable",),
            message_en=(
                f"Discovered XBRL concept {rec_concept} ({top['label']}), but no eligible filing covers "
                f"{target_label or 'the requested period'} on or before {cutoff.isoformat()}."
            ),
            message_vi=(
                f"Đã nhận diện chỉ tiêu XBRL {rec_concept} ({top['label']}), nhưng không có hồ sơ hợp lệ cho kỳ "
                f"{target_label or 'được yêu cầu'} tính đến {cutoff.isoformat()}."
            ),
            elapsed_ms=int((time.perf_counter() - started_perf) * 1000),
            out_lang=out_lang,
            extra={"discovered_concepts": candidates, "concept_query": phrase},
            plan=plan.to_canonical_dict(),
        )

    # Filter observations for exact period_end, duration, cutoff, reporting_basis, and currency!
    available_units = {str(u).upper() for u in units_map.keys()}
    if plan.requested_currency and plan.requested_currency.upper() not in available_units:
        return service._abstain_result(
            question=question,
            status="ABSTAIN",
            cutoff=cutoff,
            freshness_outcome="currency_mismatch",
            reason_codes=("currency_mismatch", "requested_currency_unavailable"),
            message_en=(
                f"Discovered concept {rec_concept} reports in {', '.join(sorted(available_units))}, "
                f"not requested currency {plan.requested_currency}."
            ),
            message_vi=(
                f"Chỉ tiêu {rec_concept} được công bố bằng {', '.join(sorted(available_units))}, "
                f"không có theo đồng tiền {plan.requested_currency}."
            ),
            elapsed_ms=int((time.perf_counter() - started_perf) * 1000),
            out_lang=out_lang,
            extra={"discovered_concepts": candidates, "concept_query": phrase},
            plan=plan.to_canonical_dict(),
        )

    eligible_obs: list[tuple[str, dict[str, Any], FilingMetadata]] = []
    for unit_name, obs_list in units_map.items():
        if plan.requested_currency and unit_name.upper() != plan.requested_currency.upper():
            continue
        if not isinstance(obs_list, list):
            continue
        for o in obs_list:
            acc = str(o.get("accn") or "")
            fmeta = filings_by_acc.get(acc)
            if fmeta is None:
                continue
            if str(o.get("filed") or fmeta.filing_date) > cutoff.isoformat():
                continue
            if plan.reporting_basis == "as_originally_reported" and fmeta.form_type.endswith("/A"):
                continue
            if str(o.get("end") or "") != target_end:
                continue
            if period_kind == "duration":
                dur = compute_duration_days(o.get("start"), o.get("end"))
                if dur is None:
                    continue
                if target_quarter is None or (target_quarter == "Q4" and want_ytd):
                    if not (340 <= dur <= 385):
                        continue
                elif want_ytd:
                    lo, hi = {"Q1": (70, 110), "Q2": (155, 210), "Q3": (240, 295)}[target_quarter]
                    if not (lo <= dur <= hi):
                        continue
                else:
                    if not (70 <= dur <= 110):
                        continue
            eligible_obs.append((unit_name, o, fmeta))

    if not eligible_obs:
        return service._abstain_result(
            question=question,
            status="ABSTAIN",
            cutoff=cutoff,
            freshness_outcome="discovered_concept_period_unavailable",
            reason_codes=("requested_period_unavailable",),
            message_en=(
                f"Discovered XBRL concept {rec_concept} ({top['label']}), but {issuer.ticker} did not report a "
                f"standalone {target_label or target_end} observation on or before {cutoff.isoformat()}."
            ),
            message_vi=(
                f"Đã tìm thấy chỉ tiêu XBRL {rec_concept} ({top['label']}), nhưng {issuer.ticker} không công bố "
                f"số liệu đơn kỳ cho {target_label or target_end} tính đến {cutoff.isoformat()}."
            ),
            elapsed_ms=int((time.perf_counter() - started_perf) * 1000),
            out_lang=out_lang,
            extra={"discovered_concepts": candidates, "concept_query": phrase},
            plan=plan.to_canonical_dict(),
        )

    reverse_sort = plan.reporting_basis != "as_originally_reported"
    eligible_obs.sort(key=lambda item: (str(item[1].get("filed") or item[2].filing_date), item[2].accession_number), reverse=reverse_sort)
    chosen_unit, chosen_obs, chosen_filing = eligible_obs[0]
    try:
        val_dec = Decimal(str(chosen_obs["val"]))
    except (InvalidOperation, KeyError):
        return None

    norm_cik = normalize_cik(issuer.cik)
    metric_slug = "discovered_" + re.sub(r"[^a-z0-9]+", "_", tag.casefold()).strip("_")
    p_start = chosen_obs.get("start")
    p_end = str(chosen_obs.get("end") or target_end)
    dur_days = compute_duration_days(p_start, p_end) if p_start else None
    okey = operand_key_for(
        filing_id=chosen_filing.accession_number,
        metric_id=metric_slug,
        period_start=p_start,
        period_end=p_end,
        concept=rec_concept,
    )
    leaf = LeafNode(
        operand_key=okey,
        metric_id=metric_slug,
        fiscal_period=target_label or p_end,
        period_start=p_start,
        period_end=p_end,
        reporting_basis=plan.reporting_basis,
        unit=chosen_unit,
        value=val_dec,
        issuer_id=norm_cik,
        filing_id=chosen_filing.accession_number,
        cik=norm_cik,
        accession=chosen_filing.accession_number,
        accounting_basis=plan.accounting_basis,
        reporting_scope="consolidated",
        concept=rec_concept,
        locator_type="companyfacts_discovered_concept",
    )
    disp = format_kpi_value(metric_slug, val_dec, chosen_unit)
    src_dict = {
        "id": "disc_src_1",
        "citation": 1,
        "company": issuer.title,
        "ticker": issuer.ticker,
        "cik": norm_cik,
        "metric_id": metric_slug,
        "period": target_label or p_end,
        "start": p_start,
        "end": p_end,
        "normalized_value": str(val_dec),
        "raw_value": str(chosen_obs["val"]),
        "unit": chosen_unit,
        "accession": chosen_filing.accession_number,
        "original_accession": chosen_filing.accession_number,
        "form": chosen_filing.form_type,
        "filed": chosen_filing.filing_date,
        "locator_type": "companyfacts_discovered_concept",
        "section": f"SEC Company Facts ({rec_concept})",
        "row_label": str(top["label"]),
        "xbrl_concept": rec_concept,
        "reporting_scope": "consolidated",
        "operand_key": okey,
        "url": chosen_filing.filing_url,
    }
    cell_dict = {
        "cell_id": "disc_cell_1",
        "issuer_query": issuer.ticker,
        "cik": norm_cik,
        "ticker": issuer.ticker,
        "company": issuer.title,
        "metric_id": metric_slug,
        "fiscal_period": target_label or p_end,
        "status": "verified",
        "reason": None,
        "value": str(val_dec),
        "display_value": disp,
        "unit": chosen_unit,
        "period_start": p_start,
        "period_end": p_end,
        "duration_days": dur_days,
        "derived": False,
        "derivation_method": "dynamic_concept_discovery",
        "formula_version": "concept_discovery_v1",
        "formula_variant": rec_concept,
        "definition_basis": "reported_gaap",
        "accounting_basis": plan.accounting_basis,
        "reporting_scope": "consolidated",
        "xbrl_concept": rec_concept,
        "discovered_concept_label": top["label"],
        "calc_tree": leaf.to_dict(),
        "source_ids": ["disc_src_1"],
        "operand_accessions": [chosen_filing.accession_number],
        "comparability_flags": [],
        "revision_info": {
            "revision_kind": "AMENDED" if chosen_filing.form_type.endswith("/A") else "ORIGINAL",
            "revision_policy": plan.reporting_basis,
            "original_accession": chosen_filing.accession_number,
        },
    }
    if out_lang == "vi":
        answer_text = (
            f"Chỉ tiêu {top['label']} ({rec_concept}) của {issuer.title} ({issuer.ticker}) "
            f"trong kỳ {target_label or p_end} là {disp} [1] "
            f"(báo cáo {chosen_filing.form_type}, nộp ngày {chosen_filing.filing_date})."
        )
    else:
        answer_text = (
            f"{issuer.title} ({issuer.ticker}) {top['label']} ({rec_concept}) "
            f"for {target_label or p_end} was {disp} [1] "
            f"({chosen_filing.form_type}, filed {chosen_filing.filing_date})."
        )
    plan_dict = plan.to_canonical_dict()
    fp = compute_evidence_fingerprint(
        status="VERIFIED",
        plan=plan_dict,
        answer=answer_text,
        cells=[cell_dict],
        sources=[src_dict],
        knowledge_as_of=cutoff.isoformat(),
        policy="live_sec_dynamic_concept_discovery",
        revision_policy=plan.reporting_basis,
    )
    return {
        "schema": "filingscope-discovered-concept-v1",
        "status": "VERIFIED",
        "status_label": "VERIFIED · 1/1 cells",
        "verified_cells": 1,
        "requested_cells": 1,
        "request_coverage": {"verified": 1, "requested": 1},
        "answer": answer_text,
        "language": out_lang,
        "question": question,
        "knowledge_as_of": cutoff.isoformat(),
        "plan": plan_dict,
        "plan_sha256": plan.plan_sha256(),
        "cells": [cell_dict],
        "sources": [src_dict],
        "discovered_concepts": candidates,
        "evidence_fingerprint": fp,
        "verification": {
            "status": "VERIFIED",
            "reason_codes": ("dynamic_concept_discovered", "all_claims_supported"),
        },
        "telemetry": {
            "wall_time_ms": int((time.perf_counter() - started_perf) * 1000),
            "route": "dynamic_concept_discovery",
        },
    }
