"""Disclosure-family retrieval, causal validation, and financial assessment guards (WP7).

Enforces filing-grounded distinctions for:
- Realized customer concentration vs prospective Risk Factors boilerplate
- Management-attributed causal drivers vs analyst inference
- Completed transactions vs continuing separation expenses
- Acquisition list completeness (excluding disposals and historical subsidiaries)
- Guidance comparisons across reporting bases (GAAP vs non-GAAP, operational vs reported)
- Non-applicability of conventional industrial metrics for financial institutions
"""

from __future__ import annotations

import re
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

DISCLOSURE_FAMILIES: dict[str, tuple[str, ...]] = {
    "business_products": ("item 1", "business", "products", "services", "segments", "principal products"),
    "acquisitions_divestitures": ("acquisitions", "business combinations", "divestitures", "acquired", "purchase consideration"),
    "customer_concentration": ("major customers", "customer concentration", "single customer", "10% of", "net sales"),
    "management_explanations": ("results of operations", "md&a", "primarily driven by", "primarily due to", "decreased due to", "increased due to"),
    "dividends_capital_allocation": ("dividends", "consecutive years", "capital allocation", "share repurchase", "dividend policy"),
    "financial_guidance": ("guidance", "outlook", "full-year", "operational", "adjusted eps", "constant currency"),
    "separations_discontinued": ("separation", "spin-off", "discontinued operations", "completed", "separation costs"),
    "regulatory_litigation": ("legal proceedings", "contingencies", "litigation", "regulatory", "settlement"),
    "risk_metrics": ("value-at-risk", "var", "market risk", "credit risk", "quantitative and qualitative disclosures"),
    "material_accounting_events": ("gain on completion", "joint venture", "restructuring", "impairment", "amortization"),
}

_RISK_FACTOR_BOILERPLATE_RE = re.compile(
    r"\b(?:item\s+1a|risk\s+factors|if\s+we\s+(?:lose|were\s+to\s+lose)|could\s+adversely\s+affect"
    r"|may\s+materially\s+and\s+adversely|loss\s+of\s+(?:any|one\s+or\s+more)\s+(?:of\s+our\s+)?(?:key|major|significant)\s+customers?)\b",
    re.I,
)
_REALIZED_CUSTOMER_PCT_RE = re.compile(
    r"\b(?:accounted\s+for|represented|comprised|exceeded)\s+(?:approximately\s+)?\d+(?:\.\d+)?%\s+of\s+"
    r"(?:our\s+)?(?:total\s+|consolidated\s+)?(?:net\s+)?(?:revenues?|sales)\b"
    r"|\bno\s+(?:single\s+)?customer\s+(?:accounted\s+for|represented)\s+(?:more\s+than\s+)?10%\b",
    re.I,
)
_CAUSAL_LINK_RE = re.compile(
    r"\b(?:primarily\s+)?(?:due\s+to|driven\s+by|attributable\s+to|resulted\s+from|reflecting|caused\s+by|"
    r"offset\s+by|primarily\s+related\s+to|impacted\s+by|primarily\s+as\s+a\s+result\s+of)\b",
    re.I,
)
_COMPLETED_TXN_RE = re.compile(
    r"\b(?:was\s+completed|completed\s+(?:the\s+)?(?:separation|spin[\s-]?off|combination|transaction|divestiture)|"
    r"consummated\s+on|closed\s+(?:on|in))\b",
    re.I,
)
_SEPARATION_COSTS_RE = re.compile(r"\b(?:remaining\s+)?separation[\s-]+(?:related\s+)?(?:costs?|expenses?)\b", re.I)
_BANK_INCOME_MARKERS = (
    re.compile(r"\bnet\s+interest\s+income\b", re.I),
    re.compile(r"\bnoninterest\s+(?:revenue|income)\b", re.I),
    re.compile(r"\bprovision\s+for\s+credit\s+losses\b", re.I),
)


class DisclosureCheckResult(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    valid: bool
    reason: str
    classification: str | None = None
    caveats: tuple[str, ...] = ()


class GuidanceBasis(BaseModel):
    """Explicit reporting basis for one management guidance disclosure."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    issuance_date: str = Field(min_length=1)
    metric_name: str = Field(min_length=1)
    reporting_basis: Literal["reported", "operational", "adjusted_operational"]
    gaap_basis: Literal["GAAP", "non-GAAP"]
    scope: Literal["consolidated", "continuing_post_separation", "discontinued_excluded"] = "consolidated"
    value_low: float | None = None
    value_high: float | None = None


def validate_customer_concentration_evidence(passage_text: str) -> DisclosureCheckResult:
    """Reject prospective Risk Factor boilerplate as proof of realized customer concentration."""
    text = " ".join((passage_text or "").split())
    if not text:
        return DisclosureCheckResult(valid=False, reason="empty_passage")
    has_realized = bool(_REALIZED_CUSTOMER_PCT_RE.search(text))
    has_risk_boilerplate = bool(_RISK_FACTOR_BOILERPLATE_RE.search(text))
    if has_realized:
        return DisclosureCheckResult(valid=True, reason="realized_customer_concentration_disclosed", classification="realized_disclosure")
    if has_risk_boilerplate:
        return DisclosureCheckResult(
            valid=False,
            reason="prospective_risk_factor_cannot_establish_realized_customer_concentration",
            classification="risk_factor_boilerplate",
        )
    return DisclosureCheckResult(valid=False, reason="no_realized_customer_concentration_evidence")


def validate_causal_attribution(
    *,
    outcome_terms: Sequence[str],
    driver_terms: Sequence[str],
    management_quote: str,
) -> DisclosureCheckResult:
    """Verify management text explicitly links the financial outcome to the claimed causal driver."""
    flat = " ".join((management_quote or "").split())
    low = flat.casefold()
    if not flat:
        return DisclosureCheckResult(valid=False, reason="empty_quote")
    if not _CAUSAL_LINK_RE.search(flat):
        return DisclosureCheckResult(valid=False, reason="missing_explicit_management_causal_link", classification="analyst_inference_only")
    outcome_hit = any(t.casefold() in low for t in outcome_terms if t.strip())
    driver_hit = any(t.casefold() in low for t in driver_terms if t.strip())
    if not outcome_hit:
        return DisclosureCheckResult(valid=False, reason="quote_does_not_reference_requested_outcome")
    if not driver_hit:
        return DisclosureCheckResult(valid=False, reason="quote_does_not_support_claimed_driver")
    return DisclosureCheckResult(valid=True, reason="management_attributed_causal_driver", classification="management_attribution")


def validate_transaction_status_claim(
    *,
    passage_text: str,
    claimed_pending_or_active: bool,
) -> DisclosureCheckResult:
    """Prevent continuing separation expenses from being mischaracterized as an active/pending spin-off."""
    flat = " ".join((passage_text or "").split())
    completed = bool(_COMPLETED_TXN_RE.search(flat))
    has_sep_costs = bool(_SEPARATION_COSTS_RE.search(flat))
    if completed and claimed_pending_or_active:
        return DisclosureCheckResult(
            valid=False,
            reason="completed_transaction_mischaracterized_as_pending",
            classification="completed_with_continuing_costs" if has_sep_costs else "completed",
            caveats=("Distinguish historical transaction completion date from continuing post-separation expenses.",),
        )
    if completed and has_sep_costs:
        return DisclosureCheckResult(
            valid=True,
            reason="completed_transaction_with_continuing_separation_costs_distinguished",
            classification="completed_with_continuing_costs",
        )
    return DisclosureCheckResult(valid=True, reason="transaction_status_consistent")


def validate_guidance_comparison(
    earlier: GuidanceBasis,
    later: GuidanceBasis,
) -> DisclosureCheckResult:
    """Detect incomparable guidance reporting bases (GAAP vs non-GAAP, operational vs reported, post-separation)."""
    mismatches: list[str] = []
    if earlier.reporting_basis != later.reporting_basis:
        mismatches.append(f"reporting_basis:{earlier.reporting_basis}!={later.reporting_basis}")
    if earlier.gaap_basis != later.gaap_basis:
        mismatches.append(f"gaap_basis:{earlier.gaap_basis}!={later.gaap_basis}")
    if earlier.scope != later.scope:
        mismatches.append(f"reporting_scope:{earlier.scope}!={later.scope}")
    if mismatches:
        return DisclosureCheckResult(
            valid=False,
            reason="incompatible_guidance_reporting_bases:" + ",".join(mismatches),
            classification="basis_mismatch_requires_qualification",
            caveats=(
                f"Earlier guidance ({earlier.issuance_date}) uses {earlier.gaap_basis} {earlier.reporting_basis} ({earlier.scope}) "
                f"while later guidance ({later.issuance_date}) uses {later.gaap_basis} {later.reporting_basis} ({later.scope}).",
            ),
        )
    return DisclosureCheckResult(valid=True, reason="guidance_bases_compatible", classification="directly_comparable")


def check_financial_institution_metric_applicability(
    filing_text: str,
    metric: str,
) -> DisclosureCheckResult:
    """Identify when industrial metrics (e.g. gross margin, inventory turnover) are not applicable to banks."""
    metric_low = (metric or "").casefold()
    if metric_low not in {"gross_margin", "gross_profit", "inventory_turnover", "cogs", "cost_of_revenue"}:
        return DisclosureCheckResult(valid=True, reason="metric_generally_applicable")
    bank_hits = sum(bool(pat.search(filing_text)) for pat in _BANK_INCOME_MARKERS)
    has_cogs = bool(re.search(r"\bcost\s+of\s+(?:goods|products|sales|revenue)\b", filing_text, re.I))
    if bank_hits >= 2 and not has_cogs:
        return DisclosureCheckResult(
            valid=False,
            reason="industrial_metric_not_applicable_to_financial_institution",
            classification="non_applicable_financial_institution",
            caveats=(
                "Financial institutions report net interest income, noninterest revenue, and provision for credit losses "
                "rather than cost of goods sold or industrial gross profit, so conventional gross margin is not meaningful.",
            ),
        )
    return DisclosureCheckResult(valid=True, reason="metric_applicable")


@dataclass(frozen=True)
class AcquisitionEntityCheck:
    entity: str
    supported_in_note: bool
    is_disposal_only: bool
    is_out_of_period: bool


def verify_acquisition_list_against_note(
    note_text: str,
    proposed_entities: Sequence[str],
    *,
    requested_years: Sequence[int] = (),
) -> tuple[bool, tuple[AcquisitionEntityCheck, ...]]:
    """Verify every proposed acquisition entity binds to an acquisition sentence (not disposal/unrelated text)."""
    sentences = [s.strip() for s in re.split(r"(?<=[.!?])\s+", " ".join((note_text or "").split())) if s.strip()]
    checks: list[AcquisitionEntityCheck] = []
    req_year_strs = {str(y) for y in requested_years}
    for entity in proposed_entities:
        ent_low = entity.strip().casefold()
        if not ent_low:
            continue
        ent_sents = [s for s in sentences if ent_low in s.casefold()]
        if not ent_sents:
            checks.append(AcquisitionEntityCheck(entity, False, False, False))
            continue
        has_acq = any(re.search(r"\b(?:acqui(?:red|sition)|purchased|completed\s+the\s+acquisition)\b", s, re.I) for s in ent_sents)
        is_disp_only = not has_acq and any(re.search(r"\b(?:divest\w*|dispos\w*|sold\s+its|sale\s+of)\b", s, re.I) for s in ent_sents)
        out_of_period = False
        if req_year_strs:
            mentioned_years = {y for s in ent_sents for y in re.findall(r"\b((?:19|20)\d{2})\b", s)}
            if mentioned_years and not mentioned_years.intersection(req_year_strs):
                out_of_period = True
        checks.append(AcquisitionEntityCheck(entity, has_acq and not out_of_period, is_disp_only, out_of_period))
    all_valid = bool(checks) and all(c.supported_in_note and not c.is_disposal_only and not c.is_out_of_period for c in checks)
    return all_valid, tuple(checks)
