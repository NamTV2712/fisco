"""Milestone P3: Dimensional Inline XBRL (Segment / Product Category / Geography) & Non-GAAP verification.

Extracts accession-bound Inline XBRL facts preserving full `(axis, member)` dimensions
directly from official SEC HTML filings (e.g. Apple Services $26,645M on
`srt:ProductOrServiceAxis=us-gaap:ServiceMember`, Amazon AWS on
`us-gaap:StatementBusinessSegmentsAxis`, and geographic breakdowns), builds
dimension-aware `LeafNode` / `ResolvedCell` objects whose Excel formulas never
collide, and enforces SEC Non-GAAP reconciliation checks separately from
original-vs-revised filing policy.
"""

from __future__ import annotations

import re
import time
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from datetime import date, timedelta
from decimal import Decimal, InvalidOperation
from typing import Any

from lxml import etree

from src.ingestion.company_facts import CompanyFactsResolver, METRIC_CONCEPTS, normalize_cik
from src.ingestion.sec_client import EdgarClientError, FilingMetadata, IssuerMatch
from src.ingestion.sec_corpus import discover_filings
from src.runtime.calc_tree import LeafNode, SubtractNode, evaluate_calc_tree, canonicalize_dimensions, operand_key_for
from src.runtime.live_sec_planner import LiveSecPlan, compute_evidence_fingerprint
from src.runtime.sec_fact_engine import compute_duration_days, format_kpi_value

DIMENSIONAL_SCHEMA = "filingscope-dimensional-fact-v1"

_SCOPE_MEMBER_HINTS: dict[str, tuple[str, ...]] = {
    "services": ("servicemember", "servicesmember", "servicessegmentmember"),
    "products": ("productmember", "productsmember", "productssegmentmember"),
    "iphone": ("iphonemember",),
    "mac": ("macmember",),
    "ipad": ("ipadmember",),
    "aws": ("awsmember", "amazonwebservicesmember", "awssegmentmember"),
    "greater china": ("greaterchinasegmentmember", "greaterchinamember"),
    "japan": ("japansegmentmember", "japanmember"),
    "americas": ("americassegmentmember", "americasmember"),
    "europe": ("europesegmentmember", "europemember"),
    "rest of asia pacific": ("restofasiapacificsegmentmember", "restofasiapacificmember"),
}

_SCOPE_AXIS_PREFERENCE: dict[str, tuple[str, ...]] = {
    "product_category": ("productorserviceaxis", "subsegmentsaxis", "statementbusinesssegmentsaxis"),
    "segment": ("statementbusinesssegmentsaxis", "productorserviceaxis"),
    "geography": ("statementgeographicalaxis", "statementbusinesssegmentsaxis"),
}


@dataclass(frozen=True)
class DimensionalFact:
    concept: str
    value: Decimal
    unit: str
    scale: int
    period_start: str | None
    period_end: str
    duration_days: int | None
    dimensions: tuple[tuple[str, str], ...]
    row_label: str
    raw_text: str
    accession: str
    form: str
    filing_date: str
    report_date: str
    official_url: str
    content_sha256: str


def _parse_scaled_number(raw_text: str, *, scale: int, sign: str | None) -> Decimal | None:
    cleaned = re.sub(r"[\s$,]", "", raw_text or "").strip()
    if not cleaned or cleaned in {"-", "—", "–"}:
        return None
    neg = False
    if cleaned.startswith("(") and cleaned.endswith(")"):
        neg = True
        cleaned = cleaned[1:-1]
    if sign and sign.strip() == "-":
        neg = True
    try:
        base = Decimal(cleaned)
    except InvalidOperation:
        return None
    if not base.is_finite():
        return None
    scaled = base * (Decimal(10) ** scale)
    return -abs(scaled) if neg else scaled


def _nearest_row_label(el: etree._Element) -> str:
    cur: etree._Element | None = el
    for _ in range(8):
        if cur is None:
            break
        tag = cur.tag.lower() if isinstance(cur.tag, str) else ""
        if tag == "tr":
            cells = ["".join(td.itertext()).strip() for td in cur if isinstance(td.tag, str) and td.tag.lower() in {"td", "th"}]
            for cell_txt in cells:
                norm = re.sub(r"\s+", " ", cell_txt).strip()
                if norm and not re.fullmatch(r"[\d,.$()%—–\-\s]+", norm):
                    return norm[:120]
            break
        cur = cur.getparent()
    return ""


def extract_dimensional_ixbrl_facts(
    html_bytes: bytes,
    *,
    accession: str,
    form: str,
    filing_date: str,
    report_date: str,
    official_url: str,
    content_sha256: str,
) -> list[DimensionalFact]:
    """Extract all numeric Inline XBRL facts carrying explicit `(axis, member)` dimensions."""
    root = etree.fromstring(html_bytes, parser=etree.HTMLParser(huge_tree=True))
    contexts: dict[str, tuple[str | None, str | None, tuple[tuple[str, str], ...]]] = {}
    units: dict[str, str] = {}
    non_fractions: list[etree._Element] = []

    for el in root.iter():
        tag = el.tag if isinstance(el.tag, str) else ""
        low = tag.lower()
        if low.endswith(":context") or low == "context":
            cid = el.get("id")
            if not cid:
                continue
            start: str | None = None
            end: str | None = None
            dims: list[tuple[str, str]] = []
            for sub in el.iter():
                st = sub.tag.lower() if isinstance(sub.tag, str) else ""
                if st.endswith(":startdate") or st == "startdate":
                    start = (sub.text or "").strip() or None
                elif st.endswith(":enddate") or st == "enddate" or st.endswith(":instant") or st == "instant":
                    end = (sub.text or "").strip() or None
                elif st.endswith(":explicitmember") or st == "explicitmember":
                    ax = (sub.get("dimension") or "").strip()
                    mem = (sub.text or "").strip()
                    if ax and mem:
                        dims.append((ax, mem))
            if not any(str(sub.tag).lower().endswith("typedmember") for sub in el.iter()):
                contexts[cid] = (start, end, canonicalize_dimensions(dims))
        elif low.endswith(":unit") or low == "unit":
            uid = el.get("id")
            if not uid:
                continue
            measures = [(sub.text or "").strip() for sub in el.iter() if str(sub.tag).lower().split(":")[-1] == "measure"]
            if len(measures) == 1 and measures[0]:
                units[uid] = measures[0].split(":")[-1].upper()
        elif low.endswith(":nonfraction") or low == "nonfraction":
            non_fractions.append(el)

    out: list[DimensionalFact] = []
    for nf in non_fractions:
        cid = nf.get("contextref") or nf.get("contextRef")
        if not cid or cid not in contexts:
            continue
        start, end, dims = contexts[cid]
        if not dims or not end:
            continue
        concept = (nf.get("name") or "").strip()
        if not concept:
            continue
        raw_txt = "".join(nf.itertext()).strip()
        try:
            scale_int = int(nf.get("scale") or "0")
        except ValueError:
            continue
        if not -30 <= scale_int <= 30:
            continue
        val = _parse_scaled_number(raw_txt, scale=scale_int, sign=nf.get("sign"))
        if val is None:
            continue
        uid = nf.get("unitref") or nf.get("unitRef") or ""
        unit = units.get(uid)
        if not unit:
            continue
        dur = compute_duration_days(start, end)
        out.append(
            DimensionalFact(
                concept=concept,
                value=val,
                unit=unit,
                scale=10**scale_int if scale_int >= 0 else 1,
                period_start=start,
                period_end=end,
                duration_days=dur,
                dimensions=dims,
                row_label=_nearest_row_label(nf),
                raw_text=raw_txt,
                accession=accession,
                form=form,
                filing_date=filing_date,
                report_date=report_date,
                official_url=(official_url + "#" + nf.get("id")) if nf.get("id") else official_url,
                content_sha256=content_sha256,
            )
        )
    return out


_MEMBER_CAMEL_RE = re.compile(r"(?<=[a-z0-9])(?=[A-Z])")
_MEMBER_SUFFIX_RE = re.compile(
    r"(?:operatingsegment|businesssegment|reportablesegment|geographic|geographical|segment|product|country|division|region)?member$",
    re.I,
)


def _normalize_dimension_tokens(text: str) -> tuple[str, ...]:
    compact_abbrev = re.sub(r"\b([A-Za-z])\.([A-Za-z])\.", r"\1\2", text or "")
    spaced = _MEMBER_CAMEL_RE.sub(" ", compact_abbrev)
    cleaned = re.sub(r"[^a-z0-9]+", " ", spaced.casefold()).strip()
    return tuple(tok for tok in cleaned.split() if tok and tok not in {"and", "the", "of"})


def _member_matches_label(member_qname: str, label: str) -> bool:
    local = member_qname.split(":")[-1]
    local_low = local.casefold()
    stem = re.sub(r"[^a-z0-9]", "", label.casefold())
    hints = _SCOPE_MEMBER_HINTS.get(
        label.casefold(),
        (
            stem + "member",
            stem + "segmentmember",
            stem + "productmember",
            stem + "geographicmember",
            stem + "countrymember",
            stem + "regionmember",
        ),
    )
    if local_low in hints:
        return True
    stripped_local = _MEMBER_SUFFIX_RE.sub("", local)
    member_tokens = _normalize_dimension_tokens(stripped_local)
    label_tokens = _normalize_dimension_tokens(label)
    if member_tokens and label_tokens and member_tokens == label_tokens:
        return True
    return False


def _matches_dimensions(fact: DimensionalFact, requested: tuple[tuple[str, str], ...]) -> bool:
    if not requested or len(fact.dimensions) != len(requested):
        return False
    unmatched = set(fact.dimensions)
    for scope, label in requested:
        allowed_axes = _SCOPE_AXIS_PREFERENCE.get(scope, ())
        matches = {
            (axis, member)
            for axis, member in unmatched
            if axis.split(":")[-1].casefold() in allowed_axes
            and _member_matches_label(member, label)
        }
        if len(matches) != 1:
            return False
        unmatched -= matches
    return not unmatched


def verify_nongaap_reconciliation(
    *,
    issuer_definition: str | None,
    gaap_metric_id: str | None,
    gaap_value: Decimal | None,
    nongaap_metric_label: str,
    nongaap_value: Decimal | None,
    reconciliation_adjustments: Sequence[tuple[str, Decimal]],
    tolerance: Decimal = Decimal(0),
) -> dict[str, Any]:
    """Enforce SEC Non-GAAP disclosure rules: issuer definition + comparable GAAP measure + exact reconciliation."""
    reasons: list[str] = []
    if not issuer_definition or not issuer_definition.strip():
        reasons.append("missing_issuer_nongaap_definition")
    if not gaap_metric_id or gaap_value is None:
        reasons.append("missing_comparable_gaap_measure")
    if nongaap_value is None:
        reasons.append("missing_nongaap_value")
    if not reconciliation_adjustments:
        reasons.append("missing_gaap_to_nongaap_reconciliation")

    reconciled_total: Decimal | None = None
    residual: Decimal | None = None
    amounts = [v for v in (gaap_value, nongaap_value, tolerance) if v is not None]
    amounts.extend(amt for _, amt in reconciliation_adjustments)
    if not all(v.is_finite() for v in amounts) or tolerance < 0:
        reasons.append("invalid_reconciliation_amount")
    elif gaap_value is not None and nongaap_value is not None and reconciliation_adjustments:
        adj_sum = sum((amt for _, amt in reconciliation_adjustments), Decimal(0))
        reconciled_total = gaap_value + adj_sum
        residual = nongaap_value - reconciled_total
        if abs(residual) > tolerance:
            reasons.append("nongaap_reconciliation_mismatch")

    return {
        "schema": "filingscope-nongaap-reconciliation-v1",
        "accounting_basis": "Non-GAAP",
        "nongaap_metric_label": nongaap_metric_label,
        "issuer_definition": issuer_definition,
        "comparable_gaap_metric_id": gaap_metric_id,
        "comparable_gaap_value": str(gaap_value) if gaap_value is not None else None,
        "nongaap_value": str(nongaap_value) if nongaap_value is not None else None,
        "reconciliation_adjustments": [
            {"item": name, "amount": str(amt)} for name, amt in reconciliation_adjustments
        ],
        "reconciled_total": str(reconciled_total) if reconciled_total is not None else None,
        "residual": str(residual) if residual is not None else None,
        "verified": len(reasons) == 0,
        "reasons": reasons,
    }


def resolve_dimensional_metric_question(
    service: Any,
    *,
    question: str,
    plan: LiveSecPlan,
    issuer: IssuerMatch,
    cutoff: date,
    out_lang: str,
    started_perf: float,
    emit: Callable[[Any], None],
) -> dict[str, Any]:
    """Resolve a scoped dimensional question (e.g. Apple Services revenue, Amazon AWS) from Inline XBRL."""
    from src.runtime.live_sec import PERIODIC_FORMS
    from src.runtime.peer_grid import _discover_quarter_slots

    norm_cik = normalize_cik(issuer.cik)
    metric_id = plan.metrics[0] if plan.metrics else "revenue"
    allowed_concepts = {c.casefold() for c in METRIC_CONCEPTS.get(metric_id, ())}
    if not allowed_concepts:
        return service._abstain_result(
            question=question,
            status="UNSUPPORTED",
            cutoff=cutoff,
            freshness_outcome="dimensional_metric_unsupported",
            reason_codes=("dimensional_metric_unsupported",),
            message_en=f"Dimensional breakdown for metric '{metric_id}' is not supported.",
            message_vi=f"Chưa hỗ trợ phân tách theo mảng/chiều cho chỉ tiêu '{metric_id}'.",
            elapsed_ms=int((time.perf_counter() - started_perf) * 1000),
            out_lang=out_lang,
            plan=plan.to_canonical_dict(),
        )

    sub_payload, _sub_rec, hist_tables, _ = service._load_submissions(
        issuer.cik, force_revalidate=False, knowledge_as_of=cutoff, start_date=plan.submission_start,
    )
    facts_payload, _ = service._load_company_facts(issuer.cik, force_revalidate=False)
    periodic_filings = discover_filings(
        sub_payload,
        cik=issuer.cik,
        ticker=issuer.ticker,
        cutoff=cutoff,
        forms=PERIODIC_FORMS,
        historical_tables=hist_tables,
    )
    report_dates = {f.accession_number: f.report_date for f in periodic_filings if f.report_date}
    resolver = CompanyFactsResolver(facts_payload, expected_cik=issuer.cik, report_dates=report_dates)
    slots = _discover_quarter_slots(periodic_filings, resolver, cutoff=cutoff, history_quarters=24)

    explicit = [p for p in plan.periods if p.mode == "explicit" and p.year]
    target_quarter = explicit[0].quarter if explicit else None
    target_year = explicit[0].year if explicit else None
    target_period_label = explicit[0].fiscal_period if explicit else None
    want_ytd = bool(explicit[0].year_to_date) if explicit else False

    target_end: str | None = None
    if target_year is not None:
        want_q = target_quarter or "Q4"
        target_end = next((end_iso for q, fy, end_iso in slots if q == want_q and fy == int(target_year)), None)
    elif slots and any(p.mode == "latest" for p in plan.periods):
        q_last, fy_last, target_end = slots[-1]
        target_quarter = q_last
        target_year = fy_last
        target_period_label = f"{q_last} FY{fy_last}"

    def filing_for(end: str | None, form: str) -> FilingMetadata | None:
        matches = [f for f in periodic_filings if end and f.report_date == end and f.form_type.removesuffix("/A") == form]
        if plan.reporting_basis == "as_originally_reported":
            matches = [f for f in matches if not f.form_type.endswith("/A")]
        return max(matches, key=lambda f: (f.filing_date, f.accession_number), default=None)

    want_form = "10-K" if target_quarter in {None, "Q4"} else "10-Q"
    target_filing = filing_for(target_end, want_form)
    if plan.requested_form and target_filing and plan.requested_form not in {want_form, target_filing.form_type}:
        target_filing = None

    if target_filing is None or target_end is None:
        return service._abstain_result(
            question=question,
            status="ABSTAIN",
            cutoff=cutoff,
            freshness_outcome="dimensional_filing_unavailable",
            reason_codes=("requested_period_unavailable",),
            message_en=f"No eligible SEC filing found for {issuer.ticker} {target_period_label or ''} on or before {cutoff.isoformat()}.",
            message_vi=f"Không tìm thấy hồ sơ SEC hợp lệ của {issuer.ticker} kỳ {target_period_label or ''} tính đến {cutoff.isoformat()}.",
            elapsed_ms=int((time.perf_counter() - started_perf) * 1000),
            out_lang=out_lang,
            plan=plan.to_canonical_dict(),
        )

    requested = plan.dimensions or ((plan.scope, plan.scope_label or ""),)
    scope_name = " × ".join(f"{kind}:{label}" for kind, label in requested)
    scope_label = " × ".join(label for _, label in requested)

    def read_candidates(filing: FilingMetadata, *, ignore_currency: bool = False) -> list[DimensionalFact]:
        html, record, url = service._acquire_filing_document(filing)
        facts = extract_dimensional_ixbrl_facts(
            html, accession=filing.accession_number, form=filing.form_type, filing_date=filing.filing_date,
            report_date=filing.report_date, official_url=url, content_sha256=record["sha256"],
        )
        return [f for f in facts if f.concept.casefold() in allowed_concepts and f.period_end == filing.report_date
                and _matches_dimensions(f, requested)
                and (ignore_currency or not plan.requested_currency or f.unit == plan.requested_currency)]

    def unique(candidates: list[DimensionalFact]) -> DimensionalFact | None:
        identities = {(f.value, f.unit, f.concept, f.period_start, f.dimensions) for f in candidates}
        return candidates[0] if len(identities) == 1 else None

    def duration(fact: DimensionalFact, lower: int, upper: int) -> bool:
        return fact.duration_days is not None and lower <= fact.duration_days <= upper

    operands: list[DimensionalFact] = []
    available_currencies: set[str] = set()
    matched: list[DimensionalFact] = []
    try:
        all_dim_candidates = read_candidates(target_filing, ignore_currency=True)
        available_currencies = {f.unit for f in all_dim_candidates if f.unit}
        candidates = (
            [f for f in all_dim_candidates if f.unit == plan.requested_currency]
            if plan.requested_currency
            else all_dim_candidates
        )
        lo, hi = (70, 110)
        if target_quarter is None or (target_quarter == "Q4" and want_ytd):
            lo, hi = 340, 385
        elif want_ytd:
            lo, hi = {"Q1": (70, 110), "Q2": (155, 210), "Q3": (240, 295)}[target_quarter]
        matched = [f for f in candidates if duration(f, lo, hi)]
        direct = unique(matched)
        if direct:
            operands = [direct]
        if not matched and target_quarter == "Q4" and not want_ytd:
            annual = unique([f for f in candidates if duration(f, 340, 385)])
            prior_end = next((end for q, fy, end in slots if q == "Q3" and fy == target_year), None)
            prior_filing = filing_for(prior_end, "10-Q")
            if annual and prior_filing:
                ytd = unique([f for f in read_candidates(prior_filing) if duration(f, 240, 295)
                              and f.period_start == annual.period_start and f.concept == annual.concept
                              and f.unit == annual.unit and f.dimensions == annual.dimensions])
                if ytd and 70 <= (date.fromisoformat(target_end) - date.fromisoformat(ytd.period_end)).days <= 110:
                    operands = [annual, ytd]
    except (EdgarClientError, OSError, ValueError, RuntimeError) as exc:
        return service._abstain_result(
            question=question, status="UNAVAILABLE", cutoff=cutoff, freshness_outcome="dimensional_html_unavailable",
            reason_codes=("filing_document_unavailable",), message_en=f"Filing unavailable ({type(exc).__name__}).",
            message_vi="Chưa đọc được hồ sơ cần thiết.", elapsed_ms=int((time.perf_counter() - started_perf) * 1000),
            out_lang=out_lang, plan=plan.to_canonical_dict(),
        )

    if not operands:
        if plan.requested_currency and available_currencies and plan.requested_currency not in available_currencies:
            reported_ccy = ", ".join(sorted(available_currencies))
            return service._abstain_result(
                question=question,
                status="ABSTAIN",
                cutoff=cutoff,
                freshness_outcome="currency_mismatch",
                reason_codes=("currency_mismatch", "requested_currency_unavailable"),
                message_en=(
                    f"Requested currency {plan.requested_currency} is unavailable for {issuer.ticker} {scope_label} "
                    f"{metric_id}; filing {target_filing.accession_number} reports in {reported_ccy}."
                ),
                message_vi=(
                    f"Không có dữ liệu theo đồng tiền {plan.requested_currency} cho {scope_label} ({metric_id}) của "
                    f"{issuer.ticker}; hồ sơ {target_filing.accession_number} công bố bằng {reported_ccy}."
                ),
                elapsed_ms=int((time.perf_counter() - started_perf) * 1000),
                out_lang=out_lang,
                plan=plan.to_canonical_dict(),
            )
        return service._abstain_result(
            question=question,
            status="ABSTAIN",
            cutoff=cutoff,
            freshness_outcome="dimensional_fact_not_disclosed",
            reason_codes=(("conflicting_dimensional_facts" if matched else "scoped_dimension_fact_unavailable"),),
            message_en=(
                f"No Inline XBRL fact matching {scope_name} for {metric_id} "
                f"was found in {issuer.ticker}'s {target_filing.form_type} ({target_filing.accession_number})."
            ),
            message_vi=(
                f"Không tìm thấy dữ liệu Inline XBRL cho phạm vi {scope_name} ({metric_id}) "
                f"trong báo cáo {target_filing.form_type} ({target_filing.accession_number}) của {issuer.ticker}."
            ),
            elapsed_ms=int((time.perf_counter() - started_perf) * 1000),
            out_lang=out_lang,
            plan=plan.to_canonical_dict(),
        )

    leaves = []
    sources = []
    for idx, chosen in enumerate(operands, 1):
        okey = operand_key_for(
            filing_id=chosen.accession,
            metric_id=metric_id,
            period_start=chosen.period_start,
            period_end=chosen.period_end,
            dimensions=chosen.dimensions,
            reporting_scope=scope_name,
            concept=chosen.concept,
        )
        leaf = LeafNode(
            operand_key=okey,
            metric_id=metric_id,
            fiscal_period=f"{chosen.period_start}..{chosen.period_end}",
            period_start=chosen.period_start,
            period_end=chosen.period_end,
            reporting_basis=plan.reporting_basis,
            unit=chosen.unit,
            value=chosen.value,
            issuer_id=norm_cik,
            filing_id=chosen.accession,
            cik=norm_cik,
            accession=chosen.accession,
            accounting_basis=plan.accounting_basis,
            reporting_scope=scope_name,
            dimensions=chosen.dimensions,
            concept=chosen.concept,
            scale=chosen.scale,
            locator_type="inline_xbrl_dimensional_fact",
        )
        sid = f"dim_src_{idx}"
        dim_pairs_json = [[ax, mem] for ax, mem in chosen.dimensions]
        source_dict = {
            "id": sid,
            "citation": idx,
            "company": issuer.title,
            "ticker": issuer.ticker,
            "cik": norm_cik,
            "metric_id": metric_id,
            "period": f"{chosen.period_start}..{chosen.period_end}",
            "start": chosen.period_start,
            "end": chosen.period_end,
            "normalized_value": str(chosen.value),
            "raw_value": chosen.raw_text,
            "unit": chosen.unit,
            "original_scale": chosen.scale,
            "accession": chosen.accession,
            "original_accession": chosen.accession,
            "form": chosen.form,
            "filed": chosen.filing_date,
            "locator_type": "inline_xbrl_dimensional_fact",
            "section": f"{plan.scope}: {plan.scope_label}",
            "row_label": chosen.row_label or str(plan.scope_label or ""),
            "cell_text": chosen.raw_text,
            "xbrl_concept": chosen.concept,
            "reporting_scope": scope_name,
            "dimensions": dim_pairs_json,
            "operand_key": okey,
            "url": chosen.official_url,
            "content_sha256": chosen.content_sha256,
        }
        leaves.append(leaf)
        sources.append(source_dict)

    chosen = operands[0]
    derived = len(leaves) == 2
    tree = SubtractNode(left=leaves[0], right=leaves[1], unit=chosen.unit) if derived else leaves[0]
    value = evaluate_calc_tree(tree)
    start = (date.fromisoformat(operands[1].period_end) + timedelta(days=1)).isoformat() if derived else chosen.period_start
    disp = format_kpi_value(metric_id, value, chosen.unit)
    cell_dict = {
        "cell_id": "dim_cell_1",
        "issuer_query": issuer.ticker,
        "cik": norm_cik,
        "ticker": issuer.ticker,
        "company": issuer.title,
        "metric_id": metric_id,
        "fiscal_period": target_period_label or target_end,
        "status": "verified",
        "reason": None,
        "value": str(value),
        "display_value": disp,
        "unit": chosen.unit,
        "period_start": start,
        "period_end": chosen.period_end,
        "duration_days": compute_duration_days(start, chosen.period_end),
        "derived": derived,
        "derivation_method": "annual_minus_nine_months" if derived else "inline_xbrl_dimensional_fact",
        "formula_version": None,
        "formula_variant": None,
        "accounting_basis": plan.accounting_basis,
        "reporting_scope": scope_name,
        "dimensions": dim_pairs_json,
        "xbrl_concept": chosen.concept,
        "calc_tree": tree.to_dict(),
        "source_ids": [src["id"] for src in sources],
        "operand_accessions": [op.accession for op in operands],
        "comparability_flags": [],
        "revision_info": {
            "revision_kind": "AMENDED" if chosen.form.endswith("/A") else "ORIGINAL",
            "revision_policy": plan.reporting_basis,
            "original_accession": chosen.accession,
        },
    }

    citations = "[1] − [2]" if derived else "[1]"
    if out_lang == "vi":
        answer_text = (
            f"Doanh thu mảng/nhóm {scope_label} của {issuer.title} ({issuer.ticker}) "
            f"trong {target_period_label or target_end} ({start} → {chosen.period_end}) là {disp} {citations} "
            f"(nguồn Inline XBRL: {chosen.concept}, chiều {chosen.dimensions[0][0]}={chosen.dimensions[0][1]}, "
            f"báo cáo {chosen.form} nộp ngày {chosen.filing_date})."
        )
    else:
        answer_text = (
            f"{issuer.title} ({issuer.ticker}) {scope_label} {metric_id} "
            f"for {target_period_label or target_end} ({start} to {chosen.period_end}) was {disp} {citations} "
            f"(Inline XBRL {chosen.concept}, dimension {chosen.dimensions[0][0]}={chosen.dimensions[0][1]}, "
            f"{chosen.form} filed {chosen.filing_date})."
        )

    plan_dict = plan.to_canonical_dict()
    fp = compute_evidence_fingerprint(
        status="VERIFIED",
        plan=plan_dict,
        answer=answer_text,
        cells=[cell_dict],
        sources=sources,
        knowledge_as_of=cutoff.isoformat(),
        policy="live_sec_dimensional_ixbrl",
        revision_policy=plan.reporting_basis,
    )
    return {
        "schema": DIMENSIONAL_SCHEMA,
        "status": "VERIFIED",
        "answer": answer_text,
        "language": out_lang,
        "question": question,
        "knowledge_as_of": cutoff.isoformat(),
        "plan": plan_dict,
        "plan_sha256": plan.plan_sha256(),
        "cells": [cell_dict],
        "sources": sources,
        "evidence_fingerprint": fp,
        "verification": {
            "status": "VERIFIED",
            "reason_codes": ("dimensional_ixbrl_fact_verified", "all_claims_supported"),
        },
        "telemetry": {
            "wall_time_ms": int((time.perf_counter() - started_perf) * 1000),
            "route": "dimensional_ixbrl",
        },
    }
