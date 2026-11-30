"""M12.3 Independent Attribution & Basis-Point Margin-Bridge Verifier.

Explains why a company's margin changed, by how many basis points, and where management disclosed it:
- Supports three real SEC disclosure patterns out of the box:
  1. Table-based bridges (e.g., Cisco Q1 FY2027 Product Gross Margin Percentage: 64.5% -> 61.8%, -270 bp:
     Productivity -190, Product pricing +260, Mix of products sold -420, Intangible amortization +60, Other +20 bp)
     with exact table-row locators and linked footnotes.
  2. Narrative + bullet-list bridges spanning `"partially offset by:"` clauses (e.g., P&G Q2 FY2026
     quarter ended Dec 31, 2025: -340 bp adverse + 220 bp offsets = -120 bp), strictly excluding six-month
     YTD figures (`-90 bp`) from quarterly answers.
  3. Qualitative-only disclosures (e.g., Cisco Q1 FY2027 Services Gross Margin +250 bp driven by
     productivity benefits in support services and cost efficiencies), leaving individual driver
     basis points explicitly `None` (unquantified — zero fabricated allocation).
- Independently verifies every driver claim on:
  issuer, metric, segment_scope, reporting_basis, period_scope, direction, attribution_kind
  (`observed_driver` | `offset` — strictly rejecting `management_guidance` and `hypothetical_risk`),
  exact Decimal `pp -> bp` conversion, and signed basis-point reconciliation.
- Provides EN/VI query normalization & bilingual summary rendering producing identical financial
  results, driver values, and evidence IDs.
"""

from __future__ import annotations

import hashlib
import json
import re
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
from typing import Any

from src.generation.translation_common import is_vietnamese
from src.ingestion.sec_mda_indexer import FilingEvidenceUnit
from src.runtime.mda_driver_rag import retrieve_margin_evidence


# --- Bilingual Plan Normalization ---

_PRODUCT_SCOPE_RE = re.compile(r"\b(?:product(?:s)?|mảng\s+sản\s+phẩm|sản\s+phẩm)\b", re.I)
_SERVICES_SCOPE_RE = re.compile(r"\b(?:services?|mảng\s+dịch\s+vụ|dịch\s+vụ)\b", re.I)
_CONSOLIDATED_SCOPE_RE = re.compile(r"\b(?:total|consolidated|overall|hợp\s+nhất|tổng\s+thể)\b", re.I)
_GROSS_MARGIN_RE = re.compile(r"\b(?:gross\s+margin|biên\s+lợi\s+nhuận\s+gộp|biên\s+gộp)\b", re.I)
_OPERATING_MARGIN_RE = re.compile(r"\b(?:operating\s+margin|biên\s+lợi\s+nhuận\s+hoạt\s+động|biên\s+hoạt\s+động)\b", re.I)
_YTD_QUERY_RE = re.compile(r"\b(?:six\s+months?|6[- ]?months?|first\s+half|ytd|year[- ]to[- ]date|6\s+tháng|nửa\s+năm)\b", re.I)
_QUARTER_QUERY_RE = re.compile(r"\b(?:q[1-4]|first\s+quarter|second\s+quarter|third\s+quarter|fourth\s+quarter|three\s+months?|quarter|quý\s*[1-4])\b", re.I)
_FY_QUERY_RE = re.compile(r"\b(?:fy\s*\d{2,4}|fiscal\s+year\s+\d{4}|năm\s+tài\s+chính\s+\d{4})\b", re.I)
_NON_GAAP_RE = re.compile(r"\b(?:non-?gaap|adjusted|core)\b", re.I)

# --- Attribution & Guidance / Risk Classification ---

_GUIDANCE_RE = re.compile(
    r"\b(?:we\s+expect|expected\s+to|will\s+continue|we\s+anticipate|guidance|outlook|forecast|"
    r"projected\s+to|in\s+future\s+periods|next\s+quarter|for\s+fiscal\s+20\d{2}\s+we\s+expect)\b",
    re.I,
)
_HYPOTHETICAL_RISK_RE = re.compile(
    r"\b(?:could\s+(?:decline|decrease|adversely|negatively)|may\s+(?:decline|decrease|not\s+be\s+sustainable|adversely)|"
    r"remain\s+significant\s+risks?|risk\s+factors?|if\s+there\s+were\s+to\s+be|could\s+result\s+in|"
    r"adversely\s+affected\s+if|cannot\s+be\s+assured)\b",
    re.I,
)
_HISTORICAL_MARGIN_RE = re.compile(
    r"\b(?:decreased|increased|declined|rose|fell|improved|expanded|contracted|changed|was\s+due\s+to|"
    r"primarily\s+driven\s+by|driven\s+by|summarizes\s+the\s+key\s+factors)\b",
    re.I,
)

# --- Numeric Parsing Patterns ---

_SIGNED_PCT_RE = re.compile(r"^(?P<neg>\()?\s*(?P<sign>[+\-])?\s*(?P<num>\d+(?:\.\d+)?)\s*%?\s*(?P<neg_close>\))?%?$")
_MARGIN_CHANGE_BP_RE = re.compile(
    r"(?P<metric>(?:product|services|total|consolidated)?\s*(?:gross|operating)\s+margin(?:\s+percentage)?)\s+"
    r"(?P<dir>decreased|declined|fell|increased|improved|expanded|rose)\s+(?:by\s+)?"
    r"(?P<num>\d+(?:\.\d+)?)\s*(?P<unit>basis\s+points?|bps?\b|percentage\s+points?|pp\b)",
    re.I,
)
_END_MARGIN_TO_RE = re.compile(r"\bto\s+(\d+(?:\.\d+)?)\s*%", re.I)
_BULLET_BP_RE = re.compile(
    r"(?P<num>\d+(?:\.\d+)?)\s*(?P<unit>basis\s+points?|bps?|percentage\s+points?)\s+"
    r"(?:of\s+)?(?P<desc>.+)",
    re.I,
)
_QUALITATIVE_DRIVER_RE = re.compile(
    r"(?:primarily\s+)?(?:driven\s+by|due\s+to|reflecting|attributable\s+to)\s+(?P<clause>[^.;]+)",
    re.I,
)
_FISCAL_ROW_RE = re.compile(r"^(?:fiscal\s+(?:year\s+)?20\d{2}|fy\s*20\d{2}|q[1-4]\s*fy\s*20\d{2}|three\s+months|20\d{2})$", re.I)


@dataclass(frozen=True)
class MarginBridgeRequest:
    issuer: str
    metric_id: str  # "gross_margin" | "operating_margin"
    segment_scope: str  # "consolidated" | "product" | "services"
    period_scope: str  # "three_months" | "six_months" | "fiscal_year"
    reporting_basis: str  # "GAAP" | "Non-GAAP"
    period_label: str | None
    language: str  # "en" | "vi"


@dataclass(frozen=True)
class VerifiedMarginDriver:
    driver: str
    impact_bp: Decimal | None
    direction: str  # "favorable" | "unfavorable" | "neutral" | "qualitative"
    kind: str  # "observed_driver" | "offset"
    quantified: bool
    accession: str
    unit_id: str
    locator: str
    quoted_span: str
    footnote: str | None
    official_url: str
    content_sha256: str

    def to_dict(self) -> dict[str, Any]:
        return {
            "driver": self.driver,
            "impact_bp": _json_bp(self.impact_bp),
            "direction": self.direction,
            "kind": self.kind,
            "quantified": self.quantified,
            "accession": self.accession,
            "unit_id": self.unit_id,
            "locator": self.locator,
            "quoted_span": self.quoted_span,
            "footnote": self.footnote,
            "official_url": self.official_url,
            "content_sha256": self.content_sha256,
        }


def parse_margin_bridge_question(
    question: str,
    *,
    issuer: str | None = None,
    metric_id: str | None = None,
    segment_scope: str | None = None,
    period_scope: str | None = None,
    period_label: str | None = None,
    reporting_basis: str | None = None,
    language: str = "auto",
) -> MarginBridgeRequest:
    """Normalize an English or Vietnamese margin-explanation question into a canonical typed request."""
    q = question.strip()
    lang = ("vi" if is_vietnamese(q) else "en") if language == "auto" else language

    resolved_metric = metric_id
    if not resolved_metric:
        if _OPERATING_MARGIN_RE.search(q) and not _GROSS_MARGIN_RE.search(q):
            resolved_metric = "operating_margin"
        else:
            resolved_metric = "gross_margin"

    resolved_segment = segment_scope
    if not resolved_segment:
        if _SERVICES_SCOPE_RE.search(q) and not _PRODUCT_SCOPE_RE.search(q):
            resolved_segment = "services"
        elif _PRODUCT_SCOPE_RE.search(q) and not _CONSOLIDATED_SCOPE_RE.search(q):
            resolved_segment = "product"
        else:
            resolved_segment = "consolidated"

    resolved_period_scope = period_scope
    if not resolved_period_scope:
        if _YTD_QUERY_RE.search(q):
            resolved_period_scope = "six_months"
        elif _QUARTER_QUERY_RE.search(q):
            resolved_period_scope = "three_months"
        elif _FY_QUERY_RE.search(q) and not _QUARTER_QUERY_RE.search(q):
            resolved_period_scope = "fiscal_year"
        else:
            resolved_period_scope = "three_months"

    resolved_basis = reporting_basis or ("Non-GAAP" if _NON_GAAP_RE.search(q) else "GAAP")
    resolved_issuer = (issuer or "").strip()
    if not resolved_issuer:
        if re.search(r"\b(?:cisco|csco)\b", q, re.I):
            resolved_issuer = "CSCO"
        elif re.search(r"\b(?:procter|p&g|pg)\b", q, re.I):
            resolved_issuer = "PG"
        elif re.search(r"\b(?:pepsico|pep)\b", q, re.I):
            resolved_issuer = "PEP"

    return MarginBridgeRequest(
        issuer=resolved_issuer,
        metric_id=resolved_metric,
        segment_scope=resolved_segment,
        period_scope=resolved_period_scope,
        reporting_basis=resolved_basis,
        period_label=period_label,
        language=lang,
    )


def pp_to_bp(pp: Decimal) -> Decimal:
    """Exact Decimal conversion from percentage points (pp) to basis points (1 pp == 100 bp)."""
    return pp * Decimal(100)


def _json_bp(value: Decimal | None) -> int | float | None:
    if value is None:
        return None
    return int(value) if value == value.to_integral_value() else float(value)


def _parse_signed_pct_cell(raw: str) -> Decimal | None:
    cleaned = raw.strip().replace(",", "")
    if not cleaned:
        return None
    m = _SIGNED_PCT_RE.match(cleaned)
    if not m:
        return None
    try:
        val = Decimal(m.group("num"))
    except InvalidOperation:
        return None
    is_neg = bool(m.group("neg") and m.group("neg_close")) or (m.group("sign") == "-")
    return -val if is_neg else val


def classify_attribution_kind(unit: FilingEvidenceUnit) -> str:
    """Distinguish historical observed explanation from management guidance or hypothetical risk."""
    if unit.is_risk_factor:
        return "hypothetical_risk"
    txt = unit.text
    has_hist = bool(_HISTORICAL_MARGIN_RE.search(txt)) or unit.unit_type == "table_group"
    has_risk = bool(_HYPOTHETICAL_RISK_RE.search(txt))
    has_guid = bool(_GUIDANCE_RE.search(txt))
    if has_risk and not has_hist:
        return "hypothetical_risk"
    if has_guid and not has_hist:
        return "management_guidance"
    # Even if a risk paragraph mentions a historical quarter in passing ("has declined in prior periods and could decline in future periods")
    if has_risk and re.search(r"\b(?:could\s+decline|may\s+not\s+be\s+sustainable|significant\s+risks?)\b", txt, re.I):
        return "hypothetical_risk"
    return "observed_driver"


def _unit_segment_scope(unit: FilingEvidenceUnit) -> str:
    txt_low = unit.text.casefold()
    cap_low = (unit.caption or "").casefold()
    head_low = " ".join(unit.column_headers).casefold()
    first_line = txt_low.splitlines()[0] if txt_low else ""
    if "product gross margin" in head_low or "product gross margin" in cap_low or first_line.startswith("product gross margin"):
        return "product"
    if "services gross margin" in head_low or "services gross margin" in cap_low or "our services gross margin" in first_line:
        return "services"
    if "total gross margin" in first_line or "consolidated gross margin" in first_line:
        return "consolidated"
    if "gross margin" in first_line and "product" not in first_line and "services" not in first_line:
        return "consolidated"
    if "operating margin" in first_line:
        return "consolidated"
    return "unspecified"


def _unit_metric_id(unit: FilingEvidenceUnit) -> str:
    head = ((unit.caption or "") + " " + " ".join(unit.column_headers) + " " + (unit.text.splitlines()[0] if unit.text else "")).casefold()
    if "gross margin" in head:
        return "gross_margin"
    if "operating margin" in head:
        return "operating_margin"
    txt_low = unit.text.casefold()
    if "gross margin" in txt_low and "operating margin" not in txt_low:
        return "gross_margin"
    if "operating margin" in txt_low and "gross margin" not in txt_low:
        return "operating_margin"
    return "other"


def _match_footnote_for_label(label: str, footnotes: Sequence[str]) -> str | None:
    m = re.search(r"\(\s*(\d{1,2})\s*\)", label)
    if not m:
        return None
    fnum = m.group(1)
    for fn in footnotes:
        if re.match(rf"^\(\s*{re.escape(fnum)}\s*\)", fn.strip()):
            return fn
    return None


def _extract_table_bridge(
    unit: FilingEvidenceUnit,
    *,
    metric_id: str,
    segment_scope: str,
) -> dict[str, Any] | None:
    """Parse a structured percentage-point margin bridge table (e.g., Cisco Product Gross Margin Percentage)."""
    if unit.unit_type != "table_group" or len(unit.rows) < 4:
        return None
    if _unit_metric_id(unit) != metric_id:
        return None
    unit_seg = _unit_segment_scope(unit)
    if segment_scope != "unspecified" and unit_seg != "unspecified" and unit_seg != segment_scope:
        return None

    # Identify start-period margin row, driver rows, and end-period margin row
    parsed_rows: list[tuple[dict[str, Any], Decimal]] = []
    for r in unit.rows:
        if r.get("is_header"):
            continue
        cells = r.get("cells") or []
        if len(cells) < 2:
            continue
        val = _parse_signed_pct_cell(str(cells[-1]))
        if val is not None:
            parsed_rows.append((r, val))

    if len(parsed_rows) < 4:
        return None

    first_row, start_pct = parsed_rows[0]
    last_row, end_pct = parsed_rows[-1]
    # Verify start and end rows look like period totals (e.g., "Fiscal 2026" ... "Fiscal 2027") and have margin magnitudes (5%..99%)
    if not (Decimal("1") <= start_pct <= Decimal("99") and Decimal("1") <= end_pct <= Decimal("99")):
        return None
    if not (_FISCAL_ROW_RE.match(str(first_row["label"]).strip()) and _FISCAL_ROW_RE.match(str(last_row["label"]).strip())):
        return None

    observed_net_bp = pp_to_bp(end_pct - start_pct)
    drivers: list[VerifiedMarginDriver] = []
    for r, delta_pp in parsed_rows[1:-1]:
        impact_bp = pp_to_bp(delta_pp)
        label_raw = str(r["label"]).strip()
        fn = _match_footnote_for_label(label_raw, unit.footnotes)
        direction = "favorable" if impact_bp > 0 else ("unfavorable" if impact_bp < 0 else "neutral")
        # Opposite sign to overall net change is an offset; same sign is an observed primary driver
        is_offset = (observed_net_bp < 0 and impact_bp > 0) or (observed_net_bp > 0 and impact_bp < 0)
        kind = "offset" if is_offset else "observed_driver"
        drivers.append(
            VerifiedMarginDriver(
                driver=label_raw,
                impact_bp=impact_bp,
                direction=direction,
                kind=kind,
                quantified=True,
                accession=unit.accession,
                unit_id=unit.unit_id,
                locator=f"{unit.section_path} [Table {unit.table_index}, row {r['row_index']}]",
                quoted_span=str(r["raw_text"])[:320],
                footnote=fn,
                official_url=unit.official_url,
                content_sha256=unit.content_sha256,
            )
        )

    if not drivers:
        return None

    return {
        "source_type": "table_bridge",
        "start_label": str(first_row["label"]).strip(),
        "end_label": str(last_row["label"]).strip(),
        "start_margin_pct": start_pct,
        "end_margin_pct": end_pct,
        "net_change_bp": observed_net_bp,
        "rounding_bound_bp": sum(
            (Decimal(10) ** (value.as_tuple().exponent + 2)) / 2 for _, value in parsed_rows
        ),
        "drivers": drivers,
        "primary_unit": unit,
    }


def _extract_narrative_bullet_bridge(
    unit: FilingEvidenceUnit,
    *,
    metric_id: str,
    segment_scope: str,
) -> dict[str, Any] | None:
    """Parse a narrative lead-in + bullet bridge across `'partially offset by:'` (e.g., P&G Q2 FY2026)."""
    if unit.unit_type != "narrative_group" or not unit.bullets:
        return None
    if _unit_metric_id(unit) != metric_id:
        return None
    unit_seg = _unit_segment_scope(unit)
    if segment_scope != "unspecified" and unit_seg != "unspecified" and unit_seg != segment_scope:
        return None

    lead_in = unit.text.splitlines()[0]
    m_hdr = _MARGIN_CHANGE_BP_RE.search(lead_in)
    if not m_hdr:
        return None
    hdr_num = Decimal(m_hdr.group("num"))
    hdr_unit = m_hdr.group("unit").casefold()
    mag_bp = hdr_num if "basis" in hdr_unit or "bp" in hdr_unit else pp_to_bp(hdr_num)
    hdr_dir = m_hdr.group("dir").casefold()
    net_is_negative = hdr_dir in {"decreased", "declined", "fell"}
    observed_net_bp = -mag_bp if net_is_negative else mag_bp

    m_end = _END_MARGIN_TO_RE.search(lead_in)
    end_pct = Decimal(m_end.group(1)) if m_end else None
    start_pct = (end_pct - (Decimal(observed_net_bp) / Decimal("100"))) if end_pct is not None else None

    drivers: list[VerifiedMarginDriver] = []
    for idx, b in enumerate(unit.bullets):
        btxt = str(b.get("text") or "").strip()
        pol = str(b.get("polarity_group") or "primary")
        m_b = _BULLET_BP_RE.search(btxt)
        if not m_b:
            continue
        b_num = Decimal(m_b.group("num"))
        b_unit = m_b.group("unit").casefold()
        b_bp_mag = b_num if "basis" in b_unit or "bp" in b_unit else pp_to_bp(b_num)
        # Primary group matches net change sign; offset group has opposite sign!
        if pol == "offset":
            signed_bp = b_bp_mag if net_is_negative else -b_bp_mag
            kind = "offset"
        else:
            signed_bp = -b_bp_mag if net_is_negative else b_bp_mag
            kind = "observed_driver"
        direction = "favorable" if signed_bp > 0 else ("unfavorable" if signed_bp < 0 else "neutral")
        desc = m_b.group("desc").strip().rstrip(".,;").strip()
        desc = re.sub(r"^(?:decline\s+from|increase\s+due\s+to|decrease\s+from)\s+", "", desc, flags=re.I)
        desc = re.sub(r"\s+and$", "", desc, flags=re.I).strip()
        drivers.append(
            VerifiedMarginDriver(
                driver=desc[:140],
                impact_bp=signed_bp,
                direction=direction,
                kind=kind,
                quantified=True,
                accession=unit.accession,
                unit_id=unit.unit_id,
                locator=f"{unit.section_path} [{unit.unit_id}, bullet {idx + 1} ({pol})]",
                quoted_span=btxt[:320],
                footnote=None,
                official_url=unit.official_url,
                content_sha256=unit.content_sha256,
            )
        )

    if not drivers:
        return None

    return {
        "source_type": "narrative_bullet_bridge",
        "start_label": "Prior Year Comparable Period",
        "end_label": "Current Reporting Period",
        "start_margin_pct": start_pct,
        "end_margin_pct": end_pct,
        "net_change_bp": observed_net_bp,
        "drivers": drivers,
        "primary_unit": unit,
    }


def _extract_qualitative_explanation(
    unit: FilingEvidenceUnit,
    *,
    metric_id: str,
    segment_scope: str,
    table_summary_margins: dict[str, tuple[Decimal, Decimal]] | None = None,
) -> dict[str, Any] | None:
    """Extract a qualitative-only management explanation without fabricating driver basis points."""
    if unit.unit_type not in {"narrative", "narrative_group"}:
        return None
    if _unit_metric_id(unit) != metric_id:
        return None
    unit_seg = _unit_segment_scope(unit)
    if segment_scope != "unspecified" and unit_seg != "unspecified" and unit_seg != segment_scope:
        return None

    # Reject generic structural boilerplate ("normally experiences some fluctuations due to various factors")
    if re.search(r"\b(?:normally\s+experiences|typically|various\s+factors\s+such\s+as|may\s+result\s+from)\b", unit.text, re.I):
        if not re.search(r"\b(?:increased|decreased|declined|rose|fell|improved)\s+by\s+\d", unit.text, re.I):
            return None

    m_hdr = _MARGIN_CHANGE_BP_RE.search(unit.text)
    observed_net_bp: Decimal | None = None
    if m_hdr:
        # Make sure the matched metric matches our requested segment scope!
        matched_metric_phrase = m_hdr.group("metric").casefold()
        if segment_scope == "services" and "services" not in matched_metric_phrase:
            return None
        if segment_scope == "product" and "product" not in matched_metric_phrase:
            return None
        if segment_scope == "consolidated" and ("product" in matched_metric_phrase or "services" in matched_metric_phrase):
            return None
        hdr_num = Decimal(m_hdr.group("num"))
        hdr_unit = m_hdr.group("unit").casefold()
        mag_bp = hdr_num if "basis" in hdr_unit or "bp" in hdr_unit else pp_to_bp(hdr_num)
        net_is_negative = m_hdr.group("dir").casefold() in {"decreased", "declined", "fell"}
        observed_net_bp = -mag_bp if net_is_negative else mag_bp
    elif not re.search(r"\b(?:increased|decreased|declined|rose|fell|improved|contracted|expanded)\b", unit.text, re.I):
        # Without a historical change verb, do not treat generic commentary as a period explanation.
        return None

    m_qual = _QUALITATIVE_DRIVER_RE.search(unit.text)
    if not m_qual:
        return None
    clause = m_qual.group("clause").strip()
    # Split qualitative factors cleanly on ", partially offset by " or " and "
    parts = re.split(r",?\s+partially\s+offset\s+by\s+", clause, flags=re.I)
    drivers: list[VerifiedMarginDriver] = []
    for p_idx, part in enumerate(parts):
        kind = "offset" if p_idx > 0 else "observed_driver"
        drivers.append(
            VerifiedMarginDriver(
                driver=part.strip().rstrip(".")[:180],
                impact_bp=None,  # Explicitly unquantified — NEVER fabricate basis-point allocations!
                direction="qualitative",
                kind=kind,
                quantified=False,
                accession=unit.accession,
                unit_id=unit.unit_id,
                locator=f"{unit.section_path} [{unit.unit_id}]",
                quoted_span=unit.text[:360],
                footnote=None,
                official_url=unit.official_url,
                content_sha256=unit.content_sha256,
            )
        )

    start_pct = None
    end_pct = None
    if table_summary_margins and segment_scope in table_summary_margins:
        start_pct, end_pct = table_summary_margins[segment_scope]
        if observed_net_bp is None:
            observed_net_bp = pp_to_bp(end_pct - start_pct)

    return {
        "source_type": "qualitative_narrative",
        "start_label": "Prior Year Comparable Period",
        "end_label": "Current Reporting Period",
        "start_margin_pct": start_pct,
        "end_margin_pct": end_pct,
        "net_change_bp": observed_net_bp,
        "drivers": drivers,
        "primary_unit": unit,
    }


def _scan_summary_margin_table(
    units: Sequence[FilingEvidenceUnit], request: MarginBridgeRequest,
) -> dict[str, tuple[Decimal, Decimal]]:
    """Scan MD&A summary gross-margin tables (e.g., Cisco Table 79) for (prior_pct, current_pct) by segment."""
    found: dict[str, tuple[Decimal, Decimal]] = {}
    for u in units:
        if u.unit_type != "table_group" or not u.is_mda or u.period_scope != request.period_scope:
            continue
        if request.metric_id.replace("_", " ") not in u.text.casefold() or _unit_basis(u) != request.reporting_basis:
            continue
        for r in u.rows:
            lbl = str(r.get("label") or "").strip().casefold()
            pcts = [_parse_signed_pct_cell(c) for c in (r.get("cells") or []) if "%" in str(c)]
            pcts_clean = [p for p in pcts if p is not None and Decimal("1") <= p <= Decimal("99")]
            if len(pcts_clean) >= 2:
                # Standard SEC ordering: [current_period_pct, prior_period_pct]
                curr_p, prior_p = pcts_clean[0], pcts_clean[1]
                if lbl == "product":
                    found["product"] = (prior_p, curr_p)
                elif lbl == "services":
                    found["services"] = (prior_p, curr_p)
                elif lbl in {"total", "consolidated"}:
                    found["consolidated"] = (prior_p, curr_p)
    return found


def _unit_basis(unit: FilingEvidenceUnit) -> str:
    context = " ".join((*unit.heading_hierarchy, unit.caption or "", *unit.column_headers))
    lead = unit.text.split("\n", 1)[0].split(" due to ", 1)[0]
    return "Non-GAAP" if _NON_GAAP_RE.search(context) or _NON_GAAP_RE.search(lead) else "GAAP"


def _normalize_ws(text: str) -> str:
    return re.sub(r"\s+", " ", text or "").strip()


_EXPLICIT_ATTRIBUTION_RE = re.compile(
    r"\b(?:driven\s+by|due\s+to|primarily|reflecting|attributable\s+to|offset\s+by|"
    r"impacted\s+by|resulted\s+from|favorable|unfavorable|higher|lower|increased|decreased|"
    r"productivity|pricing|mix|leverage|restructuring|amortization|cost\s+efficiencies?)\b",
    re.I,
)


def _plain_decimal_str(val: Decimal) -> str:
    s = format(val, "f")
    return (s.rstrip("0").rstrip(".") or "0") if "." in s else s


def _impact_bp_grounded_in_span(impact_bp: Decimal, quoted_span: str) -> bool:
    """Confirm the absolute magnitude of `impact_bp` is explicitly stated in `quoted_span` (as bp or pp)."""
    abs_bp = abs(impact_bp)
    bp_str = _plain_decimal_str(abs_bp)
    if re.search(rf"(?<!\d){re.escape(bp_str)}\s*(?:bps?|basis\s+points?)\b", quoted_span, re.I):
        return True
    pp_val = abs_bp / Decimal(100)
    pp_plain = _plain_decimal_str(pp_val)
    pp_candidates = {pp_plain, f"{pp_val:.1f}", f"{pp_val:.2f}"}
    for pp_str in pp_candidates:
        if re.search(rf"(?<!\d){re.escape(pp_str)}\s*(?:%|pp\b|percentage\s+points?)", quoted_span, re.I):
            return True
    return False


_SPAN_FAVORABLE_RE = re.compile(
    r"\b(?:favorabl[ey]|improv(?:ed|ing|ement)|benefited|benefit|tailwind|increas(?:ed|ing)|expand(?:ed|ing)|"
    r"positiv(?:e|ely)|higher\s+(?:margin|mix)|lower\s+cost|productivity\s+(?:savings?|gains?)|"
    r"offset\s+by\s+(?:favorabl|improv|higher|lower\s+cost))\b",
    re.I,
)
_SPAN_UNFAVORABLE_RE = re.compile(
    r"\b(?:unfavorabl[ey]|adverse(?:ly)?|headwind|decreas(?:ed|ing)|declin(?:ed|ing)|compress(?:ed|ing)|"
    r"negativ(?:e|ely)|higher\s+(?:cost|expense|r&d|investment|memory|component|tariff)|"
    r"increased\s+(?:cost|expense|r&d|component|memory)|lower\s+(?:margin|volume|pricing))\b",
    re.I,
)
_DRIVER_STOPWORDS = frozenset({
    "the", "and", "for", "from", "with", "into", "that", "this", "effect", "impact", "driver",
    "change", "margin", "basis", "points", "higher", "lower", "increased", "decreased", "other",
})


def _driver_topic_grounded_in_span(driver_name: str, quoted_span: str) -> bool:
    """Ensure the named driver shares substantive domain tokens with the cited verbatim span."""
    d_tokens = [
        tok
        for tok in re.findall(r"[a-z0-9&]{3,}", driver_name.casefold())
        if tok not in _DRIVER_STOPWORDS
    ]
    if not d_tokens:
        return True
    s_low = quoted_span.casefold()
    return any(tok in s_low for tok in d_tokens)


def verify_proposed_margin_drivers(
    proposals: Sequence[dict[str, Any]],
    *,
    units_by_id: dict[str, FilingEvidenceUnit],
    request: MarginBridgeRequest,
) -> tuple[list[VerifiedMarginDriver], list[dict[str, Any]], FilingEvidenceUnit | None]:
    """Independently verify LLM-proposed margin drivers against retrieved SEC filing units.

    Enforces verbatim span matching, scope/basis alignment, management attribution (rejecting
    guidance/hypothetical risk), direction/sign consistency, and exact Decimal grounding.
    """
    verified: list[VerifiedMarginDriver] = []
    rejected: list[dict[str, Any]] = []
    primary_unit: FilingEvidenceUnit | None = None

    for raw in proposals:
        uid = str(raw.get("unit_id") or "").strip()
        span = str(raw.get("quoted_span") or "").strip()
        driver_name = str(raw.get("driver") or "").strip()
        direction = str(raw.get("direction") or "qualitative").strip().casefold()
        kind = str(raw.get("kind") or "observed_driver").strip().casefold()

        unit = units_by_id.get(uid)
        if unit is None:
            rejected.append({"unit_id": uid, "driver": driver_name, "reason": "unknown_unit_id"})
            continue
        if not span or _normalize_ws(span).casefold() not in _normalize_ws(unit.text).casefold():
            rejected.append({"unit_id": uid, "driver": driver_name, "reason": "span_not_verbatim_in_unit"})
            continue
        if _unit_basis(unit) != request.reporting_basis:
            rejected.append({"unit_id": uid, "driver": driver_name, "reason": "reporting_basis_mismatch"})
            continue
        attr_kind = classify_attribution_kind(unit)
        if attr_kind in {"hypothetical_risk", "management_guidance"} or _GUIDANCE_RE.search(span) or _HYPOTHETICAL_RISK_RE.search(span):
            rejected.append({"unit_id": uid, "driver": driver_name, "reason": f"rejected_{attr_kind}"})
            continue
        if (
            request.period_scope != "unspecified"
            and unit.period_scope != "unspecified"
            and unit.period_scope != request.period_scope
        ):
            rejected.append({"unit_id": uid, "driver": driver_name, "reason": "period_scope_mismatch"})
            continue
        u_seg = _unit_segment_scope(unit)
        if (
            request.segment_scope != "unspecified"
            and u_seg != "unspecified"
            and u_seg != request.segment_scope
        ):
            rejected.append({"unit_id": uid, "driver": driver_name, "reason": "segment_scope_mismatch"})
            continue
        if not _EXPLICIT_ATTRIBUTION_RE.search(span):
            rejected.append({"unit_id": uid, "driver": driver_name, "reason": "missing_explicit_management_attribution"})
            continue

        raw_impact = raw.get("impact_bp")
        impact_dec: Decimal | None = None
        quantified = False
        if raw_impact is not None and str(raw_impact).strip() != "":
            try:
                impact_dec = Decimal(str(raw_impact).strip())
            except InvalidOperation:
                rejected.append({"unit_id": uid, "driver": driver_name, "reason": "invalid_impact_bp_decimal"})
                continue
            if not _impact_bp_grounded_in_span(impact_dec, span):
                rejected.append({"unit_id": uid, "driver": driver_name, "reason": "ungrounded_impact_bp"})
                continue
            if direction == "unfavorable" and impact_dec > 0:
                rejected.append({"unit_id": uid, "driver": driver_name, "reason": "direction_sign_mismatch"})
                continue
            if direction == "favorable" and impact_dec < 0:
                rejected.append({"unit_id": uid, "driver": driver_name, "reason": "direction_sign_mismatch"})
                continue
            if direction not in {"favorable", "unfavorable", "neutral"}:
                direction = "favorable" if impact_dec > 0 else ("unfavorable" if impact_dec < 0 else "neutral")
            quantified = True
        else:
            direction = "qualitative" if direction not in {"favorable", "unfavorable", "neutral"} else direction

        if driver_name and not _driver_topic_grounded_in_span(driver_name, span):
            rejected.append({"unit_id": uid, "driver": driver_name, "reason": "driver_topic_not_in_span"})
            continue

        span_fav = bool(_SPAN_FAVORABLE_RE.search(span))
        span_unfav = bool(_SPAN_UNFAVORABLE_RE.search(span))
        if direction == "favorable" and span_unfav and not span_fav:
            rejected.append({"unit_id": uid, "driver": driver_name, "reason": "span_direction_contradiction"})
            continue
        if direction == "unfavorable" and span_fav and not span_unfav:
            rejected.append({"unit_id": uid, "driver": driver_name, "reason": "span_direction_contradiction"})
            continue
        if not quantified:
            direction = "qualitative"

        if kind not in {"observed_driver", "offset"}:
            kind = "offset" if "offset" in span.casefold() else "observed_driver"

        if primary_unit is None:
            primary_unit = unit
        verified.append(
            VerifiedMarginDriver(
                driver=driver_name or span[:80],
                impact_bp=impact_dec,
                direction=direction,
                kind=kind,
                quantified=quantified,
                accession=unit.accession,
                unit_id=unit.unit_id,
                locator=unit.locator_label(),
                quoted_span=span[:480],
                footnote=unit.footnotes[0] if unit.footnotes else None,
                official_url=unit.official_url,
                content_sha256=unit.content_sha256,
            )
        )
    return verified, rejected, primary_unit


def explain_margin_change_from_units(
    *,
    units: Sequence[FilingEvidenceUnit],
    request: MarginBridgeRequest,
    prior_period: str = "Prior Period",
    current_period: str = "Current Period",
    observed_prior_margin_pct: Decimal | None = None,
    observed_current_margin_pct: Decimal | None = None,
    endpoint_sources: Sequence[dict[str, Any]] | None = None,
    policy: str = "hybrid_minilm",
    context_budget: int = 5,
    rerank_cap: int = 4,
    reviewer_selected_ids: Sequence[str] | None = None,
    embedder: Any | None = None,
    reranker_fn: Callable[[list[tuple[str, str]]], list[float]] | None = None,
    llm_selector_fn: Callable[[str, list[dict[str, Any]]], list[str]] | None = None,
    driver_proposer: Callable[[MarginBridgeRequest, Sequence[FilingEvidenceUnit]], Sequence[dict[str, Any]]] | None = None,
    allow_neural_models: bool = True,
    force_rerank: bool = False,
) -> dict[str, Any]:
    """Run scoped retrieval + independent attribution & basis-point verification over indexed SEC filing units."""
    metric_words = "gross margin" if request.metric_id == "gross_margin" else "operating margin"
    seg_words = "" if request.segment_scope == "consolidated" else f"{request.segment_scope} "
    period_words = (
        "three months quarter" if request.period_scope == "three_months"
        else ("six months year to date" if request.period_scope == "six_months" else "fiscal year")
    )
    retrieval_query = (
        f"{request.issuer} {seg_words}{metric_words} change basis points percentage points "
        f"{period_words} productivity pricing mix offset driven by"
    )

    retrieval = retrieve_margin_evidence(
        units,
        query=retrieval_query,
        metric_id=request.metric_id,
        segment_scope=request.segment_scope,
        period_scope=request.period_scope,
        policy=policy,
        context_budget=context_budget,
        rerank_cap=rerank_cap,
        reviewer_selected_ids=reviewer_selected_ids,
        embedder=embedder,
        reranker_fn=reranker_fn,
        allow_neural_models=allow_neural_models,
        force_rerank=force_rerank,
    )
    selected_units: list[FilingEvidenceUnit] = list(retrieval["selected_units"])
    trace = dict(retrieval["trace"])

    # Optional bounded 1-call LLM evidence-ID selector (NEVER allowed to write unverified numbers;
    # only reorders/filters retrieved unit IDs before the deterministic local verifier runs!).
    llm_calls = 0
    if llm_selector_fn is not None and selected_units:
        llm_calls = 1
        brief_items = [
            {"unit_id": u.unit_id, "section_path": u.section_path, "period_scope": u.period_scope, "text": u.text[:600]}
            for u in selected_units
        ]
        chosen_ids = list(llm_selector_fn(retrieval_query, brief_items) or [])
        by_id = {u.unit_id: u for u in selected_units}
        reordered = [by_id[uid] for uid in chosen_ids if uid in by_id]
        if reordered:
            selected_units = reordered + [u for u in selected_units if u not in reordered]
    trace["llm_selector_calls"] = llm_calls

    summary_margins = _scan_summary_margin_table(units, request)

    # --- Independent Attribution & Scope Verifier ---
    rejected_candidates: list[dict[str, Any]] = []
    excluded_out_of_scope: list[dict[str, Any]] = []
    verified_table: dict[str, Any] | None = None
    verified_bullets: dict[str, Any] | None = None
    verified_qual: dict[str, Any] | None = None

    for u in selected_units:
        if _unit_basis(u) != request.reporting_basis:
            excluded_out_of_scope.append({
                "unit_id": u.unit_id, "section_path": u.section_path,
                "reason": f"reporting_basis_mismatch:{_unit_basis(u)}!={request.reporting_basis}",
                "quoted_span": u.text[:220],
            })
            continue
        attr_kind = classify_attribution_kind(u)
        if attr_kind in {"hypothetical_risk", "management_guidance"}:
            rejected_candidates.append(
                {
                    "unit_id": u.unit_id,
                    "section_path": u.section_path,
                    "reason": f"rejected_{attr_kind}",
                    "quoted_span": u.text[:220],
                }
            )
            continue

        # Enforce period scope (e.g. strictly exclude 6-month -90 bp YTD from quarterly -120 bp answer!)
        if (
            request.period_scope != "unspecified"
            and u.period_scope != "unspecified"
            and u.period_scope != request.period_scope
        ):
            excluded_out_of_scope.append(
                {
                    "unit_id": u.unit_id,
                    "section_path": u.section_path,
                    "reason": f"period_scope_mismatch:{u.period_scope}!={request.period_scope}",
                    "quoted_span": u.text[:220],
                }
            )
            continue

        # Enforce segment scope (e.g. separate Cisco consolidated -180 bp from product -270 bp!)
        u_seg = _unit_segment_scope(u)
        if (
            request.segment_scope != "unspecified"
            and u_seg != "unspecified"
            and u_seg != request.segment_scope
        ):
            excluded_out_of_scope.append(
                {
                    "unit_id": u.unit_id,
                    "section_path": u.section_path,
                    "reason": f"segment_scope_mismatch:{u_seg}!={request.segment_scope}",
                    "quoted_span": u.text[:220],
                }
            )
            continue

        if verified_table is None:
            cand_tbl = _extract_table_bridge(u, metric_id=request.metric_id, segment_scope=request.segment_scope)
            if cand_tbl is not None:
                verified_table = cand_tbl
                continue

        if verified_bullets is None:
            cand_bul = _extract_narrative_bullet_bridge(u, metric_id=request.metric_id, segment_scope=request.segment_scope)
            if cand_bul is not None:
                verified_bullets = cand_bul
                continue

        if verified_qual is None:
            cand_qual = _extract_qualitative_explanation(
                u,
                metric_id=request.metric_id,
                segment_scope=request.segment_scope,
                table_summary_margins=summary_margins,
            )
            if cand_qual is not None:
                verified_qual = cand_qual

    # Also record any out-of-scope consolidated/YTD disclosures present in the filing so reviewers can see
    # explicitly why they were excluded (e.g. Cisco consolidated -180 bp or P&G six-month -90 bp).
    seen_excl = {e["unit_id"] for e in excluded_out_of_scope}
    for u in units:
        if u.unit_id in seen_excl or not u.is_mda or u.is_risk_factor:
            continue
        if _unit_metric_id(u) != request.metric_id:
            continue
        u_seg = _unit_segment_scope(u)
        if request.period_scope != "unspecified" and u.period_scope not in {"unspecified", request.period_scope}:
            if _MARGIN_CHANGE_BP_RE.search(u.text):
                excluded_out_of_scope.append(
                    {
                        "unit_id": u.unit_id,
                        "section_path": u.section_path,
                        "reason": f"period_scope_mismatch:{u.period_scope}!={request.period_scope}",
                        "quoted_span": u.text[:200],
                    }
                )
                seen_excl.add(u.unit_id)
        elif request.segment_scope != "unspecified" and u_seg not in {"unspecified", request.segment_scope}:
            if _MARGIN_CHANGE_BP_RE.search(u.text):
                excluded_out_of_scope.append(
                    {
                        "unit_id": u.unit_id,
                        "section_path": u.section_path,
                        "reason": f"segment_scope_mismatch:{u_seg}!={request.segment_scope}",
                        "quoted_span": u.text[:200],
                    }
                )
                seen_excl.add(u.unit_id)

    chosen = verified_table or verified_bullets or verified_qual

    # Optional structured driver proposal (LLM or pluggable proposer) strictly gated by independent verification.
    if chosen is None and driver_proposer is not None and selected_units:
        units_by_id = {u.unit_id: u for u in selected_units}
        proposed = list(driver_proposer(request, selected_units) or [])
        prop_verified, prop_rejected, prop_primary = verify_proposed_margin_drivers(
            proposed,
            units_by_id=units_by_id,
            request=request,
        )
        rejected_candidates.extend(prop_rejected)
        if prop_verified:
            chosen = {
                "source_type": "verified_proposed_drivers",
                "primary_unit": prop_primary,
                "drivers": prop_verified,
                "start_margin_pct": observed_prior_margin_pct,
                "end_margin_pct": observed_current_margin_pct,
                "net_change_bp": None,
                "rounding_bound_bp": Decimal(10),
            }

    # Compute observed arithmetic & signed reconciliation
    start_pct = observed_prior_margin_pct
    end_pct = observed_current_margin_pct
    net_change_bp: Decimal | None = None
    drivers: list[VerifiedMarginDriver] = []
    primary_unit: FilingEvidenceUnit | None = None
    source_type = "none"

    if chosen is not None:
        source_type = str(chosen["source_type"])
        primary_unit = chosen["primary_unit"]
        drivers = list(chosen["drivers"])
        if chosen.get("start_margin_pct") is not None:
            start_pct = chosen.get("start_margin_pct")
        if chosen.get("end_margin_pct") is not None:
            end_pct = chosen.get("end_margin_pct")
        if chosen.get("net_change_bp") is not None:
            net_change_bp = chosen["net_change_bp"]
    if net_change_bp is None and start_pct is not None and end_pct is not None:
        net_change_bp = pp_to_bp(end_pct - start_pct)
    if start_pct is not None and end_pct is not None and net_change_bp is not None:
        arithmetic = pp_to_bp(end_pct - start_pct)
        endpoint_bound = sum(Decimal(10) ** (v.as_tuple().exponent + 2) / 2 for v in (start_pct, end_pct))
        if abs(net_change_bp - arithmetic) > endpoint_bound:
            drivers = []
            rejected_candidates.append({
                "unit_id": primary_unit.unit_id if primary_unit else None,
                "reason": "reported_change_disagrees_with_margin_endpoints",
            })
            net_change_bp = arithmetic

    quantified_drivers = [d for d in drivers if d.quantified and d.impact_bp is not None]
    signed_impacts = [d.impact_bp for d in quantified_drivers if d.impact_bp is not None]
    sum_quantified_bp = sum(signed_impacts, Decimal(0)) if signed_impacts else None
    residual_bp: Decimal | None = None
    if net_change_bp is not None and sum_quantified_bp is not None:
        residual_bp = net_change_bp - sum_quantified_bp

    if quantified_drivers and net_change_bp is not None and residual_bp is not None:
        if residual_bp == 0:
            reconciliation_status = "reconciled_exact"
        elif chosen is not None and abs(residual_bp) <= chosen.get("rounding_bound_bp", 0):
            reconciliation_status = "reconciled_within_rounding"
        else:
            reconciliation_status = "partially_quantified"
        status = "VERIFIED"
    elif drivers and not quantified_drivers:
        reconciliation_status = "qualitative_only"
        status = "VERIFIED" if net_change_bp is not None else "PARTIAL"
    elif net_change_bp is not None:
        reconciliation_status = "arithmetic_only_no_verified_driver"
        status = "PARTIAL"
    else:
        reconciliation_status = "unverified"
        status = "ABSTAIN"

    # Build EN / VI summary strictly from verified fields
    summary_en = _render_summary_en(
        request=request,
        prior_period=prior_period,
        current_period=current_period,
        start_pct=start_pct,
        end_pct=end_pct,
        net_change_bp=net_change_bp,
        drivers=drivers,
        sum_quantified_bp=sum_quantified_bp,
        residual_bp=residual_bp,
        reconciliation_status=reconciliation_status,
        primary_unit=primary_unit,
    )
    summary_vi = _render_summary_vi(
        request=request,
        prior_period=prior_period,
        current_period=current_period,
        start_pct=start_pct,
        end_pct=end_pct,
        net_change_bp=net_change_bp,
        drivers=drivers,
        sum_quantified_bp=sum_quantified_bp,
        residual_bp=residual_bp,
        reconciliation_status=reconciliation_status,
        primary_unit=primary_unit,
    )
    summary = summary_vi if request.language == "vi" else summary_en

    # Build stable evidence fingerprint (excludes latency/telemetry!)
    fp_payload = {
        "issuer": request.issuer,
        "metric_id": request.metric_id,
        "segment_scope": request.segment_scope,
        "period_scope": request.period_scope,
        "reporting_basis": request.reporting_basis,
        "current_period": current_period,
        "prior_period": prior_period,
        "primary_source": [primary_unit.accession, primary_unit.unit_id, primary_unit.content_sha256] if primary_unit else None,
        "start_margin_pct": str(start_pct) if start_pct is not None else None,
        "end_margin_pct": str(end_pct) if end_pct is not None else None,
        "net_change_bp": _json_bp(net_change_bp),
        "sum_quantified_bp": _json_bp(sum_quantified_bp),
        "residual_bp": _json_bp(residual_bp),
        "reconciliation_status": reconciliation_status,
        "drivers": [
            {
                "driver": d.driver,
                "impact_bp": _json_bp(d.impact_bp),
                "kind": d.kind,
                "accession": d.accession,
                "unit_id": d.unit_id,
                "content_sha256": d.content_sha256,
            }
            for d in drivers
        ],
    }
    evidence_fingerprint = "sha256:" + hashlib.sha256(
        json.dumps(fp_payload, sort_keys=True, ensure_ascii=False).encode("utf-8")
    ).hexdigest()
    net_pp = (net_change_bp / Decimal(100)).normalize() if net_change_bp is not None else None
    places = max(2, -net_pp.as_tuple().exponent) if net_pp is not None else 2

    primary_evidence_dict: dict[str, Any] | None = None
    if primary_unit is not None:
        primary_evidence_dict = {
            "accession": primary_unit.accession,
            "form": primary_unit.form,
            "filing_date": primary_unit.filing_date,
            "report_date": primary_unit.report_date,
            "unit_id": primary_unit.unit_id,
            "section_path": primary_unit.section_path,
            "locator": primary_unit.locator_label(),
            "official_url": primary_unit.official_url,
            "content_sha256": primary_unit.content_sha256,
            "footnotes": list(primary_unit.footnotes),
        }
    elif status == "PARTIAL" and endpoint_sources:
        first_ep = next((s for s in endpoint_sources if s.get("accession") and s.get("content_sha256")), endpoint_sources[0])
        primary_evidence_dict = {
            "accession": first_ep.get("accession"),
            "form": first_ep.get("form"),
            "filing_date": first_ep.get("filed") or first_ep.get("filing_date"),
            "report_date": first_ep.get("end") or first_ep.get("report_date"),
            "unit_id": f"sec_fact_engine:{request.metric_id}:{current_period}",
            "section_path": "Consolidated Financial Statements (SEC Company Facts)",
            "locator": f"{first_ep.get('form') or 'SEC'} {first_ep.get('accession') or ''} ({request.metric_id})",
            "official_url": first_ep.get("url") or first_ep.get("official_url"),
            "content_sha256": first_ep.get("content_sha256"),
            "footnotes": [],
        }

    return {
        "schema": "filingscope-margin-bridge-v1",
        "status": status,
        "issuer": request.issuer,
        "metric_id": request.metric_id,
        "segment_scope": request.segment_scope,
        "period_scope": request.period_scope,
        "reporting_basis": request.reporting_basis,
        "prior_period": prior_period,
        "current_period": current_period,
        "start_margin_pct": str(start_pct) if start_pct is not None else None,
        "end_margin_pct": str(end_pct) if end_pct is not None else None,
        "net_change_bp": _json_bp(net_change_bp),
        "net_change_pp": f"{net_pp:+.{places}f} pp" if net_pp is not None else None,
        "sum_quantified_bp": _json_bp(sum_quantified_bp),
        "residual_bp": _json_bp(residual_bp),
        "reconciliation_status": reconciliation_status,
        "source_type": source_type,
        "drivers": [d.to_dict() for d in drivers],
        "adverse_total_bp": _json_bp(sum((v for v in signed_impacts if v < 0), Decimal(0))) if signed_impacts else None,
        "favorable_total_bp": _json_bp(sum((v for v in signed_impacts if v > 0), Decimal(0))) if signed_impacts else None,
        "primary_evidence": primary_evidence_dict,
        "endpoint_evidence": list(endpoint_sources or ()),
        "excluded_out_of_scope": excluded_out_of_scope,
        "rejected_candidates": rejected_candidates,
        "summary": summary,
        "summary_en": summary_en,
        "summary_vi": summary_vi,
        "evidence_fingerprint": evidence_fingerprint,
        "retrieval_trace": trace,
    }


def _fmt_bp(val: Decimal) -> str:
    normalized = val.normalize() if val else Decimal(0)
    return f"{normalized:+f} bp" if normalized > 0 else f"{normalized:f} bp"


def _render_summary_en(
    *,
    request: MarginBridgeRequest,
    prior_period: str,
    current_period: str,
    start_pct: Decimal | None,
    end_pct: Decimal | None,
    net_change_bp: Decimal | None,
    drivers: list[VerifiedMarginDriver],
    sum_quantified_bp: Decimal | None,
    residual_bp: Decimal | None,
    reconciliation_status: str,
    primary_unit: FilingEvidenceUnit | None,
) -> str:
    metric_label = "gross margin" if request.metric_id == "gross_margin" else "operating margin"
    scope_prefix = "" if request.segment_scope == "consolidated" else f"{request.segment_scope} "
    if net_change_bp is None:
        return (
            f"FiSco could not verify a {scope_prefix}{metric_label} change for {request.issuer} "
            f"within the requested {request.period_scope.replace('_', ' ')} scope."
        )
    range_txt = (
        f" from {start_pct}% to {end_pct}%"
        if start_pct is not None and end_pct is not None
        else (f" to {end_pct}%" if end_pct is not None else "")
    )
    head = (
        f"{request.issuer} {scope_prefix}{metric_label} changed by {_fmt_bp(net_change_bp)}{range_txt} "
        f"({prior_period} to {current_period}, {request.reporting_basis})."
    )
    if reconciliation_status in {"reconciled_exact", "reconciled_within_rounding", "partially_quantified"}:
        parts = [f"{d.driver} ({_fmt_bp(d.impact_bp)})" for d in drivers if d.impact_bp is not None]
        rec_note = (
            f"Quantified drivers sum to {_fmt_bp(sum_quantified_bp)} "
            f"(residual {residual_bp} bp, status: {reconciliation_status})."
            if sum_quantified_bp is not None
            else ""
        )
        cite = f" Source: Form {primary_unit.form} accession {primary_unit.accession}, {primary_unit.locator_label()}." if primary_unit else ""
        return f"{head} Management disclosed drivers: {', '.join(parts)}. {rec_note}{cite}".strip()
    if reconciliation_status == "qualitative_only":
        parts = [d.driver for d in drivers]
        cite = f" Source: Form {primary_unit.form} accession {primary_unit.accession}, {primary_unit.locator_label()}." if primary_unit else ""
        return (
            f"{head} Management provided a qualitative explanation without quantifying individual driver basis points: "
            f"{'; '.join(parts)}. Individual driver contributions remain unquantified.{cite}"
        )
    return f"{head} No verified management driver explanation matched the requested scope."


def _render_summary_vi(
    *,
    request: MarginBridgeRequest,
    prior_period: str,
    current_period: str,
    start_pct: Decimal | None,
    end_pct: Decimal | None,
    net_change_bp: Decimal | None,
    drivers: list[VerifiedMarginDriver],
    sum_quantified_bp: Decimal | None,
    residual_bp: Decimal | None,
    reconciliation_status: str,
    primary_unit: FilingEvidenceUnit | None,
) -> str:
    metric_label = "biên lợi nhuận gộp" if request.metric_id == "gross_margin" else "biên lợi nhuận hoạt động"
    scope_vi = {"product": "mảng sản phẩm ", "services": "mảng dịch vụ ", "consolidated": ""}.get(request.segment_scope, "")
    if net_change_bp is None:
        return (
            f"FiSco không thể xác minh thay đổi {metric_label} {scope_vi}của {request.issuer} "
            f"trong phạm vi kỳ báo cáo được yêu cầu."
        )
    range_txt = (
        f" từ {start_pct}% xuống/lên {end_pct}%"
        if start_pct is not None and end_pct is not None
        else (f" còn {end_pct}%" if end_pct is not None else "")
    )
    head = f"{metric_label.capitalize()} {scope_vi}của {request.issuer} thay đổi {_fmt_bp(net_change_bp)}{range_txt} ({prior_period} → {current_period}, {request.reporting_basis})."
    if reconciliation_status in {"reconciled_exact", "reconciled_within_rounding", "partially_quantified"}:
        parts = [f"{d.driver} ({_fmt_bp(d.impact_bp)})" for d in drivers if d.impact_bp is not None]
        rec_note = (
            f"Tổng các yếu tố định lượng đạt {_fmt_bp(sum_quantified_bp)} (chênh lệch {residual_bp} bp, trạng thái: {reconciliation_status})."
            if sum_quantified_bp is not None
            else ""
        )
        cite = f" Nguồn: Form {primary_unit.form}, accession {primary_unit.accession}, {primary_unit.locator_label()}." if primary_unit else ""
        return f"{head} Các yếu tố ban lãnh đạo công bố: {', '.join(parts)}. {rec_note}{cite}".strip()
    if reconciliation_status == "qualitative_only":
        parts = [d.driver for d in drivers]
        cite = f" Nguồn: Form {primary_unit.form}, accession {primary_unit.accession}, {primary_unit.locator_label()}." if primary_unit else ""
        return (
            f"{head} Ban lãnh đạo giải thích định tính mà không phân bổ điểm cơ bản cho từng yếu tố: "
            f"{'; '.join(parts)}. Đóng góp điểm cơ bản của từng yếu tố không được định lượng trong hồ sơ.{cite}"
        )
    return f"{head} Không tìm thấy đoạn giải thích MD&A đã xác minh phù hợp với phạm vi yêu cầu."


def run_margin_bridge_4arm_experiment(
    *,
    units: Sequence[FilingEvidenceUnit],
    request: MarginBridgeRequest,
    reviewer_selected_ids: Sequence[str],
    expected_net_bp: int | None = None,
    expected_driver_count: int | None = None,
    prior_period: str = "Prior Period",
    current_period: str = "Current Period",
    context_budget: int = 5,
    rerank_cap: int = 4,
    embedder: Any | None = None,
    reranker_fn: Callable[[list[tuple[str, str]]], list[float]] | None = None,
    allow_neural_models: bool = True,
) -> dict[str, Any]:
    """Run the controlled 4-arm retrieval experiment (`lexical`, `nomic_bm25`, `hybrid_minilm`, `reviewer_selected`)."""
    arms: dict[str, dict[str, Any]] = {}
    summary_rows: list[dict[str, Any]] = []
    for arm in ("lexical", "nomic_bm25", "hybrid_minilm", "reviewer_selected"):
        res = explain_margin_change_from_units(
            units=units,
            request=request,
            prior_period=prior_period,
            current_period=current_period,
            policy=arm,
            context_budget=context_budget,
            rerank_cap=rerank_cap,
            reviewer_selected_ids=reviewer_selected_ids if arm == "reviewer_selected" else None,
            embedder=embedder,
            reranker_fn=reranker_fn,
            allow_neural_models=allow_neural_models,
            force_rerank=(arm == "hybrid_minilm"),
        )
        selected_ids = set(res["retrieval_trace"]["selected_evidence_ids"])
        complete_evidence = all(uid in selected_ids for uid in reviewer_selected_ids)
        net_ok = (expected_net_bp is None) or (res["net_change_bp"] == expected_net_bp)
        drv_ok = (expected_driver_count is None) or (len(res["drivers"]) >= expected_driver_count)
        attribution_ok = bool(res["status"] == "VERIFIED" and net_ok and drv_ok)
        incorrect_release = bool(res["status"] == "VERIFIED" and not (net_ok and drv_ok))
        arms[arm] = res
        summary_rows.append(
            {
                "arm": arm,
                "actual_model_ran": res["retrieval_trace"]["actual_model_ran"],
                "embedding_model_id": res["retrieval_trace"]["embedding_model_id"],
                "reranker_model_id": res["retrieval_trace"]["reranker_model_id"],
                "reranker_pairs": res["retrieval_trace"]["reranker_pairs"],
                "complete_evidence_retrieved": complete_evidence,
                "driver_attribution_correct": attribution_ok,
                "incorrect_release": incorrect_release,
                "reconciliation_status": res["reconciliation_status"],
                "net_change_bp": res["net_change_bp"],
                "driver_count": len(res["drivers"]),
                "latency_ms": res["retrieval_trace"]["latency_ms"],
                "cost_usd": "0.000000",
            }
        )
    return {
        "schema": "filingscope-m12-retrieval-experiment-v1",
        "issuer": request.issuer,
        "metric_id": request.metric_id,
        "segment_scope": request.segment_scope,
        "period_scope": request.period_scope,
        "arms": arms,
        "summary": summary_rows,
    }
