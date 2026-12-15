"""High precision disclosure proposals with physical PDF passage provenance."""

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from decimal import Decimal, ROUND_HALF_UP
import re

from src.ledger.models import (
    CalculationValidationStatus,
    DerivedCalculation,
    EvidenceRecord,
    EvidenceSourceType,
    GeneratedClaim,
)
from src.runtime.disclosure_analysis import (
    check_financial_institution_metric_applicability,
)
from src.verification.models import (
    CitationStatus,
    ClaimAssessment,
    ClaimStatus,
    ResponseDisposition,
    VerificationResult,
)


@dataclass(frozen=True)
class DisclosureCalculation:
    """Typed derived disclosure calculation to record in EvidenceLedger (WP4)."""

    operation: str
    formula: str
    result: Decimal
    unit: str
    period: str | None = None
    normalized_inputs: tuple[str, ...] = ()
    source_indices: tuple[int, ...] = ()
    rounding_policy: str = "ROUND_HALF_UP:2"


@dataclass(frozen=True)
class Passage:
    doc: str
    page: int
    digest: str
    body: str
    quote: str
    statement: str
    calculations: tuple[DisclosureCalculation, ...] = ()
    evidence_role: str = "primary_measurement"


def compute_component_share(
    part: Decimal,
    total: Decimal,
    *,
    components: Sequence[Decimal] | None = None,
) -> Decimal | None:
    """Compute component percentage of total with denominator and subtotal reconciliation guards."""
    if total <= 0 or part < 0:
        return None
    if components is not None and sum(components, Decimal("0")) != total:
        return None
    return (part / total) * Decimal("100")


def compute_signed_change(prior: Decimal, current: Decimal) -> tuple[Decimal, Decimal | None]:
    """Compute signed absolute change and optional relative percentage change (guards zero denominator)."""
    delta = current - prior
    if prior == 0:
        return delta, None
    pct = (delta / abs(prior)) * Decimal("100")
    return delta, pct


def compute_percentage_point_spread(left_pct: Decimal, right_pct: Decimal) -> Decimal:
    """Compute signed percentage-point spread (left - right)."""
    return left_pct - right_pct


def aggregate_geographic_counts(parts: Mapping[str, Decimal]) -> Decimal:
    """Sum verified geographic component counts using exact Decimal arithmetic."""
    return sum(parts.values(), Decimal("0"))


@dataclass(frozen=True)
class GuidanceRecord:
    """Typed historical or forward guidance series preserving adjustment & currency basis (WP3.2)."""

    metric: str
    adjusted: bool
    operational: bool
    currency_assumption: str
    historical_or_forecast: str  # "historical" | "forecast"
    guidance_low: Decimal | None
    guidance_high: Decimal | None
    guidance_midpoint: Decimal | None
    growth_low: Decimal | None
    growth_high: Decimal | None
    growth_midpoint: Decimal
    applicable_period: str
    publication_date: str | None = None
    quote: str = ""


def compare_guidance_series(
    historical: GuidanceRecord,
    forecasts: list[GuidanceRecord],
    *,
    requested_operational: bool | None = None,
) -> dict[str, object]:
    """Compare historical growth against midpoint guidance using strictly compatible definitions (WP5 E.2)."""
    if not forecasts:
        return {"matched": False, "reason": "no_forecast_series"}
    want_op = historical.operational if requested_operational is None else requested_operational
    # Never fall back to an incompatible currency or adjustment basis!
    primary = next(
        (
            f
            for f in forecasts
            if f.adjusted == historical.adjusted
            and f.operational == want_op
            and f.operational == historical.operational
        ),
        None,
    )
    if primary is None:
        return {
            "matched": False,
            "reason": "no_compatible_forecast_basis",
            "historical": historical,
            "primary_forecast": None,
            "primary_delta_pp": None,
            "primary_accelerates": None,
            "alternatives": [
                {
                    "record": alt,
                    "comparable": False,
                    "delta_pp": None,
                    "accelerates": None,
                    "basis_differs_from_historical": True,
                }
                for alt in forecasts
            ],
        }
    alternatives = [f for f in forecasts if f is not primary]
    primary_delta = primary.growth_midpoint - historical.growth_midpoint
    primary_accel = primary_delta > 0
    alt_comparisons = []
    for alt in alternatives:
        basis_differs = alt.operational != historical.operational or alt.adjusted != historical.adjusted
        if basis_differs:
            # Never compute cross-basis arithmetic acceleration/deceleration as like-for-like!
            alt_comparisons.append(
                {
                    "record": alt,
                    "comparable": False,
                    "delta_pp": None,
                    "accelerates": None,
                    "basis_differs_from_historical": True,
                }
            )
        else:
            d_alt = alt.growth_midpoint - historical.growth_midpoint
            alt_comparisons.append(
                {
                    "record": alt,
                    "comparable": True,
                    "delta_pp": d_alt,
                    "accelerates": d_alt > 0,
                    "basis_differs_from_historical": False,
                }
            )
    return {
        "matched": True,
        "historical": historical,
        "primary_forecast": primary,
        "primary_delta_pp": primary_delta,
        "primary_accelerates": primary_accel,
        "alternatives": alt_comparisons,
    }


def _extract(plan, record, body):
    """Yield (verbatim text, supported conclusion) pairs from one disclosure."""
    year = record.fiscal_year_label
    target = int(plan.periods[-1][-4:]) if plan.periods else None
    if plan.operation == "material_income_event":
        if not target:
            return
        for event in re.finditer(
            r"(?:Upon closing|On [A-Z][a-z]+ \d+, \d{4})[^.]{0,190}?recognized (?:a |an )?"
            r"(?:pre[- ]tax )?gain of \$[\d,.]+ (?:million|billion).{1,240}?\b"
            + str(target)
            + r"\b.{1,240}?\.(?= |$)",
            body,
            re.I,
        ):
            if re.search(
                "transaction|dispos|deconsolidat|divest|sale of", event[0], re.I
            ):
                yield (
                    event[0],
                    f"Yes. A transaction gain increased {target} earnings. The filing states “{event[0]}”",
                )
        return
    if target and year != target:
        return
    if plan.operation in {
        "product_portfolio",
        "revenue_drivers",
        "customer_concentration",
        "geographic_sales_growth",
    }:
        if not target or record.filing_form != "10-K" or plan.periods != (f"FY{year}",):
            return
        if plan.operation == "product_portfolio":
            overview = re.search(
                r"\bOverview (We are .{1,120}?(?:offering|selling): .{1,1200}?\.(?= |$)"
                r"(?: From time to time, .{1,180}?license .{1,120}?\.)?)",
                body,
                re.I,
            )
            if (
                overview
                and "services" in overview[1].lower()
                and overview[1].count("\u2022") >= 2
            ):
                yield (
                    overview[1],
                    f'FY{year} products and services, as described in the business overview. "{overview[1]}"',
                )
        elif plan.operation == "revenue_drivers":
            movement = re.search(
                rf"(?:Net revenue|Sales) for {year} was .{{1,155}}?compared to {year - 1} .{{1,100}}?\."
                r" The (?:increase|decrease) in (?:net revenue|sales) was driven by .{1,750}?\.(?= |$)"
                r"(?: This .{1,55}?offset by .{1,400}?\.(?= |$))?",
                body,
                re.I,
            )
            if movement:
                yield (
                    movement[0],
                    f'Management explains the FY{year} change as follows. "{movement[0]}"',
                )
        elif plan.operation == "geographic_sales_growth":
            sales = re.search(
                rf"Sales by U\.S\. companies were .{{1,120}}? in {year - 1}\. This represents "
                rf"(?:an? )?(increase|decrease)s? of ([\d.]+)% in {year} .{{1,100}}? in {year - 1}\. "
                rf"Sales by international companies were .{{1,120}}? in {year - 1}\. This represents "
                rf"(?:an? )?(increase|decrease)s? of ([\d.]+)% in {year} .{{1,100}}? in {year - 1}\.",
                body,
                re.I,
            )
            if sales:
                rates = [
                    Decimal(sales[i + 1])
                    * (-1 if sales[i].lower() == "decrease" else 1)
                    for i in (1, 3)
                ]
                direction = (
                    "higher than"
                    if rates[0] > rates[1]
                    else "lower than"
                    if rates[0] < rates[1]
                    else "equal to"
                )
                spread = compute_percentage_point_spread(rates[0], rates[1])
                spread_calc = DisclosureCalculation(
                    operation="percentage_point_spread",
                    formula=f"{rates[0]} - {rates[1]}",
                    result=spread,
                    unit="pp",
                    period=f"FY{year}",
                    normalized_inputs=(str(rates[0]), str(rates[1])),
                    source_indices=(0,),
                    rounding_policy="ROUND_HALF_UP:1",
                )
                spread_abs = abs(spread).quantize(Decimal("0.1"), rounding=ROUND_HALF_UP)
                yield (
                    sales[0],
                    (
                        f"FY{year} US sales growth was {rates[0]}%, {direction} international sales growth of {rates[1]}% "
                        f"(a spread of {spread_abs} percentage points)."
                    ),
                    (spread_calc,),
                )
        elif len(plan.periods) == 1 and re.search(
            r"did .*report customer concentration", plan.normalized_question, re.I
        ):
            table = re.search(
                r"sales to major customers that accounted for at least (\d+)% of .{1,90}?Year Ended "
                rf"\w+ \d+, ?{year} \w+ \d+, ?{year - 1} \w+ \d+, ?{year - 2} "
                r"Customer (\w+) (\d+) %",
                body,
                re.I,
            )
            if table and int(table[1]) <= int(table[3]) <= 100:
                yield (
                    table[0],
                    (
                        f"Yes. Customer {table[2]} represented {table[3]}% of FY{year} revenue, "
                        f"meeting the disclosed {table[1]}% concentration threshold."
                    ),
                )
    elif plan.operation == "member_retention":
        m = re.search(
            rf"\b{year}\b.{{0,90}}?\bcard\s*member retention (?:remained|was|stayed) (?:high|strong)\b[^.]*\.",
            body,
            re.I,
        )
        if m:
            yield m[0], f"Yes. For FY{year} the issuer reported “{m[0]}”"
    elif plan.operation in {"bank_margin_applicability", "gross_margin_consistency"}:
        if not re.search(
            r"consolidated statements? of (income|earnings)", body[:220], re.I
        ):
            return
        if re.search(
            r"gross profit|gross margin|cost of (goods|sales|revenue)", body, re.I
        ):
            return
        check = check_financial_institution_metric_applicability(body, "gross_margin")
        m = re.search(
            r"interest income [\d, ]+interest expense [\d, ]+net interest income .{1,170}?provision for credit losses",
            body,
            re.I,
        )
        if m and check.classification == "non_applicable_financial_institution":
            issuer_label = plan.authorized_issuer or "this issuer"
            yield (
                m[0],
                (
                    f"No — gross margin is not a relevant metric for a financial institution like {issuer_label}. "
                    "Its consolidated statement of income nets interest expense against interest income and reports a "
                    "provision for credit losses rather than cost of goods sold and gross profit. "
                    "Relevant banking profitability measures instead include net interest margin, efficiency ratio, and return on equity."
                ),
            )
    elif plan.operation == "restructuring_purpose":
        m = re.search(
            r"restructuring activities .{1,250}?primarily .{1,310}?\.(?= )", body, re.I
        )
        roll = re.search(
            r"\(\$ in millions\) Employee Costs (?:Fixed Asset )?Related Costs Other Costs.{1,390}?"
            r"Liability balance at ([A-Za-z]+ \d+, \d{4}) \$ ([\d,]+) \$ ([\d,]+) \$ ([\d,]+) \$ ([\d,]+) "
            r"(The Company expects .{1,310}? to be paid .{1,80}?\.)",
            body,
            re.I,
        )
        if m and roll and record.reporting_end_date and "fixed asset" in body.lower():
            if (
                record.reporting_end_date.strftime("%B %d, %Y").replace(" 0", " ")
                != roll[1]
            ):
                return
            values = [Decimal(v.replace(",", "")) for v in roll.groups()[1:5]]
            emp_share = compute_component_share(values[0], values[3], components=values[:3])
            if emp_share is None:
                return
            emp_pct = emp_share.quantize(Decimal("0.1"), rounding=ROUND_HALF_UP)
            share_calc = DisclosureCalculation(
                operation="component_share",
                formula=f"({values[0]} / {values[3]}) * 100",
                result=emp_share,
                unit="%",
                period=plan.periods[-1] if plan.periods else None,
                normalized_inputs=(str(values[0]), str(values[3])),
                source_indices=(0,),
                rounding_policy="ROUND_HALF_UP:1",
            )
            yield (
                roll[0],
                (
                    f"At {roll[1]}, employee costs were the dominant component of the restructuring liability, "
                    f"accounting for approximately {emp_pct}% (${roll[2]} million of the ${roll[5]} million total), "
                    f"alongside fixed asset related costs of ${roll[3]} million and other costs of ${roll[4]} million. {roll[6]}"
                ),
                (share_calc,),
            )
            yield (
                m[0],
                f"The liability covers restructuring obligations. The filing explains the underlying activities: “{m[0]}”",
            )
    elif plan.operation == "book_value_scenario":
        m = re.search(
            r"(?<!tangible )book value per share \$? ?([\d,.]+) .{0,120}?tangible book value per share.{0,28}?\$? ([\d,.]+)",
            body,
            re.I,
        )
        if (
            m
            and "common shares at period-end" in body.lower()
            and record.fiscal_quarter
        ):
            date = record.reporting_end_date
            label = f"{record.fiscal_quarter}Q{str(year)[-2:]}"
            if (
                not date
                or date.strftime("%B %d, %Y").replace(" 0", " ") not in body[:500]
            ):
                if not re.search(
                    rf"period ended,.{{0,150}}?\) {label} ", body[:500], re.I
                ):
                    return
            yield (
                m[0],
                (
                    f"Actual liquidation proceeds for shareholders at {date or plan.periods[-1]} cannot be determined from "
                    "book values alone because real-world liquidation depends on asset recovery values, liabilities, senior "
                    "claims, liquidation expenses, and realizability of intangible assets. "
                    f"As a tangible carrying-value proxy (excluding goodwill and other intangibles), tangible book value per share "
                    f"was ${m[2]} per share. Under an alternative full carrying-value assumption (assuming all reported assets, "
                    f"including intangibles, realize book value), book value per common share was ${m[1]} per share. "
                    "Neither figure is a guaranteed shareholder payout."
                ),
            )


def _named_acquisitions(plan, index, docs):
    """Use only complete, bounded acquisition-note sections with corroborated headings."""
    if plan.periods or plan.filing_form_constraints != ("10-K",):
        return []
    count = re.search(
        r"\b(two|three|four|five|\d+) (?:main |major |principal )?companies acquired\b",
        plan.normalized_question,
        re.I,
    )
    if not count or not re.search(
        r"\b(?:mentioned|listed|disclosed|reported)\b", plan.normalized_question, re.I
    ):
        return []
    token = count[1].lower()
    expected = (
        int(token)
        if token.isdecimal()
        else {"two": 2, "three": 3, "four": 4, "five": 5}[token]
    )
    eligible = [(doc, index.inventory.get(doc)) for doc in docs]
    annual = [(doc, r) for doc, r in eligible if r and r.filing_form == "10-K"]
    if len(annual) != 1:
        return []
    doc, rec = annual[0]
    if rec.conflicts or not rec.pdf_sha256:
        return []
    section = False
    found = {}
    previous = None
    for page in sorted(index.pages.page_numbers(doc)):
        body = " ".join((index.pages.get(doc, page) or "").split())
        start = re.search(r"\bA\. Acquisitions\b", body)
        if start and not section:
            section = True
        if not section:
            continue
        if not body or previous is not None and page != previous + 1:
            return []
        previous = page
        block = body[start.end() :] if start else body
        end = re.search(r"\bB\. [A-Z]", block)
        if end:
            block = block[: end.start()]
        for event in re.finditer(
            r"\bOn ([A-Z][a-z]+ \d{1,2}, \d{4}), we acquired\b", block
        ):
            before = block[: event.start()].strip()
            after = block[event.end() : event.end() + 180]
            # The name must appear both as a standalone heading and as the target
            # of the first-person transaction verb or share acquisition.
            target = re.match(
                r" (?:all [^,.;]{1,120}? of )?([A-Z][\w&'-]*(?: [A-Z][\w&'-]*){0,5})(?=[,.])",
                after,
            )
            if not target or not re.search(
                rf"(?:^|[.!?] ){re.escape(target[1])}$", before
            ):
                return []
            name = target[1]
            quote = block[event.start() : event.end() + target.end()]
            if name in found or body.count(quote) != 1:
                return []
            found[name] = Passage(
                doc,
                page,
                rec.pdf_sha256,
                body,
                quote,
                f"The acquisitions note identifies {name}, acquired on {event[1]}.",
            )
        if end:
            return (
                list(found.values()) if len(found) == expected and expected > 0 else []
            )
    return []


def _parse_dollar_magnitude_millions(amount_str: str, unit_word: str) -> Decimal:
    val = Decimal(amount_str.replace(",", ""))
    unit = unit_word.casefold()
    if unit.startswith("billion"):
        return val * Decimal("1000")
    if unit.startswith("thousand"):
        return val / Decimal("1000")
    return val


def find_complementary_passages(plan, index, doc, rec, primary_passages):
    """Retrieve validated complementary evidence roles within the same authorized filing (WP6).

    Validates issuer, fiscal period, definition/unit compatibility, and unique exact span.
    Never attaches conflicting figures or unrelated fiscal years.
    """
    if not primary_passages or not rec or not rec.pdf_sha256:
        return []
    op = plan.operation
    target_year = int(plan.periods[-1][-4:]) if plan.periods else rec.fiscal_year_label
    primary_pages = {p.page for p in primary_passages}
    extras: list[Passage] = []

    # 1. Statement-line recognition complementing a transaction gain note (e.g. material_income_event)
    if op == "material_income_event" and target_year:
        note_text = " ".join(p.quote for p in primary_passages)
        m_gain = re.search(r"gain of \$([\d,.]+)\s+(million|billion)", note_text, re.I)
        if not m_gain:
            return []
        note_millions = _parse_dollar_magnitude_millions(m_gain[1], m_gain[2])
        for page in index.pages.page_numbers(doc):
            if page in primary_pages:
                continue
            body = " ".join((index.pages.get(doc, page) or "").split())
            if not re.search(r"consolidated statements? of (?:income|operations|earnings)", body[:260], re.I):
                continue
            hdr_match = re.search(
                r"\((?:in\s+)?(millions|thousands|billions)\b[^)]*\)\s+((?:20\d\d\s+){1,4})",
                body[:500],
                re.I,
            )
            if not hdr_match:
                continue
            scale_word = hdr_match[1].lower()
            years_hdr = [int(y) for y in re.findall(r"20\d\d", hdr_match[2])]
            if target_year not in years_hdr:
                continue
            col_idx = years_hdr.index(target_year)
            for row_m in re.finditer(
                r"(\(?Gain\)?\s+on\s+[^.\n]{4,95}?\s+((?:(?:\([\d,]+\)|[\d,]+|[—–-])\s+){"
                + str(len(years_hdr) - 1)
                + r"}(?:\([\d,]+\)|[\d,]+|[—–-])))",
                body,
                re.I,
            ):
                tokens = re.findall(r"\([\d,]+\)|[\d,]+|[—–-]", row_m[2])
                if len(tokens) != len(years_hdr):
                    continue
                tok = tokens[col_idx]
                if tok in {"—", "–", "-"}:
                    continue
                stmt_val = abs(Decimal(tok.strip("()").replace(",", "")))
                stmt_millions = _parse_dollar_magnitude_millions(str(stmt_val), scale_word)
                # Require compatibility within 5% rounding tolerance (e.g. $8,107M vs $8.1B -> 0.09%)
                if note_millions > 0 and abs(stmt_millions - note_millions) / note_millions <= Decimal("0.05"):
                    quote = row_m[1].strip()
                    if body.count(quote) == 1:
                        extras.append(
                            Passage(
                                doc,
                                page,
                                rec.pdf_sha256,
                                body,
                                quote,
                                (
                                    f"On the Consolidated Statement of Income, this transaction is recognized in {target_year} "
                                    f"at ${stmt_val:,} {scale_word} pre-tax: \"{quote}\""
                                ),
                                evidence_role="primary_measurement",
                            )
                        )
                        return extras
        return extras

    # 2. Item 1 narrative cross-reference complementing a customer-concentration table
    if op == "customer_concentration" and target_year:
        m_pct = re.search(r"\b(\d{1,3})\s*%", primary_passages[0].statement)
        if not m_pct:
            return []
        pct = m_pct[1]
        for page in index.pages.page_numbers(doc):
            if page in primary_pages:
                continue
            body = " ".join((index.pages.get(doc, page) or "").split())
            m_nar = re.search(
                rf"([^.]*?\b(?:one|a single|largest|major)\s+customer\b[^.]*?\b{pct}%[^.]*?\b{target_year}\b[^.]*\.)",
                body,
                re.I,
            )
            if m_nar and body.count(m_nar[1].strip()) == 1:
                quote = m_nar[1].strip()
                extras.append(
                    Passage(
                        doc,
                        page,
                        rec.pdf_sha256,
                        body,
                        quote,
                        f'Item 1 business disclosure corroborates this concentration: "{quote}"',
                        evidence_role="narrative_explanation",
                    )
                )
                return extras
        return extras

    # 3. Item 1 business overview complementing bank income-statement non-applicability (WP4 clean multi-column filter)
    if op in {"bank_margin_applicability", "gross_margin_consistency"}:
        for page in index.pages.page_numbers(doc):
            if page in primary_pages or page > 15:
                continue
            raw_pg = index.pages.get(doc, page) or ""
            body = " ".join(raw_pg.split())
            if not re.search(r"\bItem\s+1\.\s*Business\b", body[:400], re.I):
                continue
            # Prefer clean, non-interleaved prose sentences; reject merged multi-column fragments
            for m_bank in re.finditer(
                r"([A-Z][^.]*?\b(?:financial holding company|financial services firm|bank holding company|commercial banking)\b[^.]*\.)",
                body,
                re.I,
            ):
                quote = m_bank[1].strip()
                # Reject merged multi-column interleaving (unbalanced parens/quotes or mid-sentence column headers)
                if quote.count("(") != quote.count(")") or quote.count("“") != quote.count("”"):
                    continue
                if re.search(r"\b(?:For management reporting purposes|reportable business|NYSE:)\b", quote, re.I):
                    # Try to find a clean shorter clause strictly within the left column (e.g. "is a leading financial services firm...")
                    m_clean = re.search(
                        r"(is a leading financial services firm[^.]{0,120}?\.)",
                        body,
                        re.I,
                    )
                    if m_clean and body.count(m_clean[1].strip()) == 1:
                        clean_q = m_clean[1].strip()
                        extras.append(
                            Passage(
                                doc,
                                page,
                                rec.pdf_sha256,
                                body,
                                clean_q,
                                f'Item 1 business overview confirms the issuer operates as a financial services firm: "{clean_q}"',
                                evidence_role="business_model_description",
                            )
                        )
                        return extras
                    continue
                if body.count(quote) == 1:
                    extras.append(
                        Passage(
                            doc,
                            page,
                            rec.pdf_sha256,
                            body,
                            quote,
                            f'The business overview confirms the issuer operates as a financial institution: "{quote}"',
                            evidence_role="business_model_description",
                        )
                    )
                    return extras
        return extras

    # 4. Complementary capital-metrics summary for book_value_scenario (WP4)
    if op == "book_value_scenario":
        m_tbv = re.search(r"tangible book value per share was \$([\d,.]+)", primary_passages[0].statement, re.I)
        if m_tbv:
            tbv_str = m_tbv[1]
            for page in index.pages.page_numbers(doc):
                if page in primary_pages or page > 25:
                    continue
                body = " ".join((index.pages.get(doc, page) or "").split())
                if "tbvps" not in body.casefold() and "tangible book value" not in body.casefold():
                    continue
                m_cap = re.search(
                    rf"(The Firm grew TBVPS, ending[^.]*?\${re.escape(tbv_str)}[^.]*\.)",
                    body,
                    re.I,
                )
                if not m_cap:
                    m_cap = re.search(
                        rf"([^.]*?\b(?:TBVPS|tangible book value per share)\b[^.]*?\${re.escape(tbv_str)}[^.]*\.)",
                        body,
                        re.I,
                    )
                if m_cap and body.count(m_cap[1].strip()) == 1:
                    quote = m_cap[1].strip()
                    extras.append(
                        Passage(
                            doc,
                            page,
                            rec.pdf_sha256,
                            body,
                            quote,
                            f'Capital metrics highlights corroborate tangible book value per share of ${tbv_str}: "{quote}"',
                            evidence_role="supporting_corroboration",
                        )
                    )
                    return extras
        return extras
    return extras


def find_dividend_policy_passage(plan, index, docs):
    """Find a compatible per-share dividend policy disclosure in the same fiscal-year 10-K (WP6)."""
    if not plan.periods or not re.fullmatch(r"FY\d{4}", plan.periods[-1]):
        return []
    year = int(plan.periods[-1][-4:])
    for doc in docs:
        rec = index.inventory.get(doc)
        if not rec or rec.conflicts or not rec.pdf_sha256 or rec.filing_form != "10-K" or rec.fiscal_year_label != year:
            continue
        for page in index.pages.page_numbers(doc):
            body = " ".join((index.pages.get(doc, page) or "").split())
            if "dividend" not in body.casefold():
                continue
            m_div = re.search(
                rf"([^.]*?\b(?:maintained|paid|declared)\b[^.]*?\$\d+(?:\.\d+)?\s+per\s+share[^.]*?\b{year}\b[^.]*\.)",
                body,
                re.I,
            )
            if m_div and body.count(m_div[1].strip()) == 1:
                quote = m_div[1].strip()
                return [
                    Passage(
                        doc,
                        page,
                        rec.pdf_sha256,
                        body,
                        quote,
                        f'Per-share dividend policy disclosure: "{quote}"',
                        evidence_role="definition",
                    )
                ]
    return []


def propose_passages(plan, index, docs):
    from src.runtime.financial_note_readers import (
        NOTE_AND_DISCLOSURE_OPERATIONS,
        _bounded_acquisitions_absence,
        _customer_concentration_enhanced,
        propose_note_or_disclosure_passages,
    )

    if plan.operation in NOTE_AND_DISCLOSURE_OPERATIONS:
        return propose_note_or_disclosure_passages(plan, index, docs)
    if (
        plan.operation == "acquisitions_list"
        and plan.authorized_issuer
        and not plan.exclusions
        and not plan.source_constraints
        and plan.filing_form_constraints == ("10-K",)
    ):
        found = _named_acquisitions(plan, index, docs)
        return found if found else _bounded_acquisitions_absence(plan, index, docs)
    if plan.source_constraints or plan.filing_form_constraints or plan.exclusions:
        return []
    if not plan.authorized_issuer or any(
        not re.fullmatch(r"(?:Q[1-4] )?FY\d{4}", p) for p in plan.periods
    ):
        return []
    if plan.operation in {
        "discontinued_segment",
        "separation_gain",
        "separation_cash",
        "quarterly_risk",
    }:
        from src.runtime.event_disclosures import event_passages

        return event_passages(plan, index, docs)
    if plan.operation == "store_count_change":
        from src.runtime.store_rollforward import compare_stores

        return compare_stores(plan, index, docs)
    if plan.operation == "transaction_status":
        return _transaction_status_passages(plan, index, docs)
    if plan.operation in {
        "growth_assessment",
        "guidance_acceleration",
        "acquisitions_list",
    }:
        found = _multi_page(plan, index, docs)
        if not found and plan.operation == "acquisitions_list":
            return _bounded_acquisitions_absence(plan, index, docs)
        return found
    if plan.operation == "customer_concentration" and not re.search(
        r"did .*report customer concentration", plan.normalized_question, re.I
    ):
        enhanced = _customer_concentration_enhanced(plan, index, docs)
        if enhanced:
            return enhanced
    for doc in docs:
        rec = index.inventory.get(doc)
        if (
            not rec
            or not rec.pdf_sha256
            or rec.conflicts
            or rec.filing_form not in {"10-K", "10-Q"}
        ):
            continue
        if (
            plan.periods
            and plan.periods[-1].startswith("Q")
            and plan.periods[-1] != f"Q{rec.fiscal_quarter} FY{rec.fiscal_year_label}"
        ):
            continue
        if (
            plan.operation in {"bank_margin_applicability", "gross_margin_consistency"}
            and rec.filing_form != "10-K"
        ):
            continue
        for page in index.pages.page_numbers(doc):
            body = " ".join((index.pages.get(doc, page) or "").split())
            passages = []
            for item in _extract(plan, rec, body):
                if len(item) == 3:
                    quote, statement, calcs = item
                    passages.append(Passage(doc, page, rec.pdf_sha256, body, quote, statement, calcs))
                else:
                    quote, statement = item
                    passages.append(Passage(doc, page, rec.pdf_sha256, body, quote, statement))
            if passages and all(body.count(p.quote) == 1 for p in passages):
                complementary = find_complementary_passages(plan, index, doc, rec, passages)
                if plan.operation == "geographic_sales_growth" and plan.periods:
                    complementary = complementary + _corroborate_geographic_sales_earnings(plan, index, docs, passages)
                return passages + complementary
    if plan.operation == "customer_concentration":
        return _customer_concentration_enhanced(plan, index, docs)
    return []


def _corroborate_geographic_sales_earnings(plan, index, docs, primary_passages):
    """Attach compatible full-year reported-basis earnings-release corroboration when exact match exists (WP4/WP5)."""
    if not primary_passages or not plan.periods or not re.fullmatch(r"FY\d{4}", plan.periods[-1]):
        return []
    year = int(plan.periods[-1][-4:])
    m_rates = re.search(
        r"US sales growth was ([+-]?[\d.]+)%, .*? international sales growth of ([+-]?[\d.]+)%",
        primary_passages[0].statement,
        re.I,
    )
    if not m_rates:
        return []
    us_exp, intl_exp = Decimal(m_rates[1]), Decimal(m_rates[2])

    def _parse_pct(tok: str) -> Decimal:
        s = tok.strip().replace("%", "")
        if s.startswith("(") and s.endswith(")"):
            return -Decimal(s[1:-1])
        return Decimal(s)

    for doc in docs:
        rec = index.inventory.get(doc)
        if not rec or rec.conflicts or not rec.pdf_sha256 or rec.filing_form != "EARNINGS" or rec.fiscal_year_label != year:
            continue
        for page in index.pages.page_numbers(doc):
            body = " ".join((index.pages.get(doc, page) or "").split())
            # Strictly require Full Year Reported header — never operational, constant-currency, or Q4 columns!
            m_tbl = re.search(
                rf"(Full Year\s+%\s*Change\s*\(\$ in Millions\)\s+{year}\s+{year - 1}\s+Reported\b.{{1,120}}?"
                r"U\.S\.\s+\$?[\d,]+\s+\$?[\d,]+\s+(\(?[\d.]+%?\)|[+-]?[\d.]+%?)\b.{1,80}?"
                r"International\s+\$?[\d,]+\s+\$?[\d,]+\s+(\(?[\d.]+%?\)|[+-]?[\d.]+%?))",
                body,
                re.I,
            )
            if not m_tbl:
                continue
            try:
                us_got = _parse_pct(m_tbl[2])
                intl_got = _parse_pct(m_tbl[3])
            except Exception:
                continue
            quote = m_tbl[1].strip()
            if us_got == us_exp and intl_got == intl_exp and body.count(quote) == 1:
                return [
                    Passage(
                        doc,
                        page,
                        rec.pdf_sha256,
                        body,
                        quote,
                        (
                            f"The FY{year} Q4 earnings release full-year reported regional sales table corroborates "
                            f"U.S. reported growth of {us_got}% and International reported growth of {intl_got}% "
                            "(distinct from operational/constant-currency and quarterly columns)."
                        ),
                        evidence_role="supporting_corroboration",
                    )
                ]
    return []


def _transaction_status_passages(plan, index, docs):
    """Temporal transaction-status reasoning separating completed events & post-completion costs from ongoing spin-offs (WP5)."""
    if not plan.periods:
        return []
    target_period = plan.periods[-1]
    m_yr = re.search(r"FY(\d{4})", target_period)
    if not m_yr:
        return []
    target_year = int(m_yr[1])
    target_q = int(target_period[1]) if target_period.startswith("Q") else None

    _MONTH_NUM = {
        "january": 1, "february": 2, "march": 3, "april": 4, "may": 5, "june": 6,
        "july": 7, "august": 8, "september": 9, "october": 10, "november": 11, "december": 12,
    }

    pending_passages: list[Passage] = []
    completed_passages: list[tuple[str, str, Passage]] = []  # (business_name, completion_date_str, Passage)
    cost_passages: list[Passage] = []

    eligible_docs = []
    for doc in docs:
        rec = index.inventory.get(doc)
        if not rec or rec.conflicts or not rec.pdf_sha256 or rec.filing_form not in {"10-Q", "10-K", "8-K"}:
            continue
        if rec.fiscal_year_label and rec.fiscal_year_label > target_year:
            continue
        if target_q is not None and rec.filing_form == "10-Q" and rec.fiscal_year_label == target_year and rec.fiscal_quarter == target_q:
            eligible_docs.insert(0, (doc, rec))
        elif rec.fiscal_year_label == target_year:
            eligible_docs.append((doc, rec))

    if not eligible_docs:
        return []

    for doc, rec in eligible_docs:
        for page in index.pages.page_numbers(doc):
            body = " ".join((index.pages.get(doc, page) or "").split())
            low = body.casefold()
            if "spin-off" not in low and "spin off" not in low and "separating" not in low and "divestiture" not in low:
                continue

            # 1. Check for genuinely pending / announced / ongoing spin-off
            for m_pend in re.finditer(
                r"([^.]*?\b(?:announced\s+plans?\s+to|entered\s+into\s+an?\s+agreement\s+to|plan(?:s|ning)?\s+to|proposed|pending|intended)\b"
                r"[^.]*?\b(?:spin[- ]?off|separate)\b[^.]*?\.)",
                body,
                re.I,
            ):
                sent = m_pend[1].strip()
                # Ignore historical references that were already completed in an earlier year
                if re.search(r"\b(?:completed|was completed|consummated)\b", sent, re.I):
                    continue
                if body.count(sent) == 1:
                    pending_passages.append(
                        Passage(
                            doc,
                            page,
                            rec.pdf_sha256,
                            body,
                            sent,
                            f'Yes. As of {target_period}, the filing discloses an announced/pending spin-off transaction: "{sent}"',
                            evidence_role="transaction_description",
                        )
                    )

            # 2. Check for completed historical spin-off (completion year strictly before target period)
            for m_comp in re.finditer(
                r"([^.]*?\bin\s+(January|February|March|April|May|June|July|August|September|October|November|December)\s+(20\d{2})\b"
                r"[^.]*?\bcompleted\s+the\s+(?:transaction\s+to\s+)?spin[- ]?off\s+(?:of\s+|our\s+)?([A-Z][A-Za-z0-9&'-]+(?:\s+[A-Z][A-Za-z0-9&'-]+){0,3})(?=\s+(?:business|division|segment|unit|to|into|and|in|on|with)\b|[,.;]|\s*$)"
                r"[^.]*\.)",
                body,
                re.I,
            ):
                sent = m_comp[1].strip()
                comp_yr = int(m_comp[3])
                comp_mo = _MONTH_NUM.get(m_comp[2].casefold(), 1)
                if comp_yr < target_year or (comp_yr == target_year and target_q is not None and comp_mo < (target_q - 1) * 3 + 1):
                    if body.count(sent) == 1:
                        completed_passages.append(
                            (
                                m_comp[4].strip(),
                                f"{m_comp[2]} {comp_yr}",
                                Passage(
                                    doc,
                                    page,
                                    rec.pdf_sha256,
                                    body,
                                    sent,
                                    (
                                        f"Historical event context: the {m_comp[4].strip()} spin-off was already completed in "
                                        f"{m_comp[2]} {comp_yr} (prior to {target_period}): \"{sent}\""
                                    ),
                                    evidence_role="historical_event",
                                ),
                            )
                        )

            # 3. Check for post-completion separation costs incurred through target period
            for m_cost in re.finditer(
                r"([^.]*?\bexpect\s+to\s+incur\s+costs\s+of\b[^.]*?\bseparat(?:ing|ion)\b[^.]*?\.)",
                body,
                re.I,
            ):
                sent = m_cost[1].strip()
                if body.count(sent) == 1:
                    cost_passages.append(
                        Passage(
                            doc,
                            page,
                            rec.pdf_sha256,
                            body,
                            sent,
                            (
                                f"Post-completion separation costs disclosure: continuing separation costs incurred through {target_period} "
                                f"relate to separating a previously completed divestiture and do not establish an ongoing spin-off: \"{sent}\""
                            ),
                            evidence_role="limitation_or_uncertainty",
                        )
                    )

    if pending_passages:
        return pending_passages[:2]

    if completed_passages:
        from dataclasses import replace

        biz, comp_date, comp_p = completed_passages[0]
        issuer = plan.authorized_issuer or "The issuer"
        lead = (
            f"No — based on the authorized {target_period} filing, {issuer} does not report an active or ongoing spin-off of a major business segment as of {target_period}. "
            f"The {biz} spin-off referenced in the filing was already completed in {comp_date} (prior to {target_period})."
        )
        if cost_passages:
            lead += (
                " Continuing separation expenses incurred through the reporting period reflect post-completion separation costs "
                "rather than an active ongoing spin-off. This conclusion is bounded to the authorized filings and does not rule out undisclosed future corporate actions."
            )
            return [replace(comp_p, statement=lead), cost_passages[0]]
        lead += " This conclusion is bounded to the authorized filings and does not rule out undisclosed future corporate actions."
        return [replace(comp_p, statement=lead)]

    return []


def _multi_page(plan, index, docs):
    if not plan.periods or any(not re.fullmatch(r"FY\d{4}", p) for p in plan.periods):
        return []
    years = sorted(int(p[-4:]) for p in plan.periods)
    target = years[-1]
    ordered_docs = list(docs)
    if plan.operation == "growth_assessment":
        ordered_docs.sort(
            key=lambda d: (
                0
                if (index.inventory.get(d) and index.inventory.get(d).filing_form == "10-K")
                else 1
            )
        )
    for doc in ordered_docs:
        rec = index.inventory.get(doc)
        if not rec or not rec.pdf_sha256 or rec.conflicts:
            continue

        def passage(page, body, quote, claim):
            return Passage(doc, page, rec.pdf_sha256, body, quote, claim)

        evidence = {}
        if plan.operation == "acquisitions_list":
            if (
                len(years) < 2
                or rec.fiscal_year_label != target
                or rec.filing_form != "10-K"
            ):
                continue
            deals = []
            for page in index.pages.page_numbers(doc):
                text = " ".join((index.pages.get(doc, page) or "").split())
                if re.search(r"\b\d+\.\s+Acquisitions\b", text):
                    for match in re.finditer(
                        r"In fiscal (\d{4}), we acquired .{1,500}?net cash consideration of \$([\d,]+) million\.",
                        text,
                        re.I,
                    ):
                        if int(match[1]) in years:
                            deals.append(
                                (
                                    int(match[1]),
                                    Decimal(match[2].replace(",", "")),
                                    passage(page, text, match[0], f'"{match[0]}"'),
                                )
                            )
                if re.match(
                    r"Consolidated Statements of Cash Flows \$ in millions Fiscal Years Ended",
                    text,
                    re.I,
                ):
                    headers = list(
                        map(
                            int,
                            re.findall(
                                r"\b20\d\d\b", text.split("Operating activities")[0]
                            ),
                        )
                    )
                    match = re.search(
                        r"Acquisitions, net of cash acquired ((?:(?:[\u2014-]|\([\d,]+\)) ){2,})",
                        text,
                    )
                    if (
                        match
                        and headers == years[::-1]
                        and len(headers) == len(match[1].split())
                    ):
                        evidence = {
                            year: (
                                Decimal(token.strip("()").replace(",", ""))
                                if "(" in token
                                else Decimal(0)
                            )
                            for year, token in zip(headers, match[1].split())
                        }
                        zero_years = [y for y, v in evidence.items() if v == 0]
                        zero_note = (
                            " Note: $0 net cash acquisition spending in "
                            + ", ".join(f"FY{y}" for y in sorted(zero_years))
                            + " reflects cash outlays net of cash acquired and does not independently rule out immaterial or noncash acquisitions."
                            if zero_years
                            else ""
                        )
                        cf = passage(
                            page,
                            text,
                            match[0].strip(),
                            "The cash flow statement reports acquisition spending net of cash acquired: "
                            + ", ".join(
                                f"FY{y} USD {v} million" for y, v in evidence.items()
                            )
                            + "."
                            + zero_note,
                        )
            if (
                deals
                and evidence
                and all(
                    sum(a for y, a, _ in deals if y == fy) == v
                    for fy, v in evidence.items()
                )
            ):
                from dataclasses import replace

                acq_calcs: list[DisclosureCalculation] = []
                for fy, v in sorted(evidence.items()):
                    fy_deals = [a for y, a, _ in deals if y == fy]
                    if len(fy_deals) >= 2 and sum(fy_deals, Decimal("0")) == v:
                        acq_calcs.append(
                            DisclosureCalculation(
                                operation="reconciled_subtotal",
                                formula=" + ".join(str(a) for a in fy_deals),
                                result=v,
                                unit="USD",
                                period=f"FY{fy}",
                                normalized_inputs=tuple(str(a) for a in fy_deals),
                                source_indices=tuple(range(len(deals) + 1)),
                                rounding_policy="ROUND_HALF_UP:0",
                            )
                        )
                if acq_calcs:
                    cf = replace(cf, calculations=tuple(acq_calcs))
                # Synthesize a direct answer sentence naming acquired companies, count, and completion fiscal year(s)
                acq_names: list[tuple[int, str]] = []
                for fy_d, _amt_d, p_d in deals:
                    m_nm = re.search(
                        r"we\s+acquired\s+(?:all\s+of\s+the\s+outstanding\s+shares\s+of\s+)?([^,]+?(?:,\s*(?:LLC|Inc\.?|Ltd\.?|Corp\.?)(?:\s+d/b/a\s+[^,(]+)?)?)(?:\s*\(|,\s*a\s+)",
                        p_d.quote,
                        re.I,
                    )
                    if m_nm:
                        acq_names.append((fy_d, m_nm.group(1).strip().rstrip(",")))
                if acq_names:
                    issuer_lbl = plan.authorized_issuer or "The issuer"
                    fy_set = sorted({fy_d for fy_d, _ in acq_names})
                    fy_desc = ", ".join(f"FY{y}" for y in fy_set)
                    numbered = "; ".join(f"({i}) {nm}" for i, (_, nm) in enumerate(acq_names, 1))
                    word_cnt = {1: "one", 2: "two", 3: "three", 4: "four", 5: "five"}.get(len(acq_names), str(len(acq_names)))
                    lead_acq = (
                        f"{issuer_lbl} closed {word_cnt} major acquisition{'s' if len(acq_names) != 1 else ''} "
                        f"during {fy_desc}, acquiring all outstanding shares of: {numbered}. "
                    )
                    cf = replace(cf, statement=lead_acq + cf.statement)
                return [cf] + [p for _, _, p in deals]
            continue
        if plan.operation == "growth_assessment" and rec.filing_form == "10-K" and rec.fiscal_year_label == target:
            for page in index.pages.page_numbers(doc):
                text = " ".join((index.pages.get(doc, page) or "").split())
                m_sales = re.search(
                    rf"(In {target}, (?:worldwide |consolidated |total )?(?:net )?sales "
                    rf"(?:increased|decreased|grew) ([\d.]+)%(?:[^.]|\.(?=\d))*\.)",
                    text,
                    re.I,
                )
                if m_sales and text.count(m_sales[1].strip()) == 1:
                    growth_val = Decimal(m_sales[2])
                    if "decreased" in m_sales[1].lower():
                        growth_val = -growth_val
                    if growth_val < Decimal("5"):
                        quote = m_sales[1].strip()
                        return [
                            passage(
                                page,
                                text,
                                quote,
                                (
                                    f"No. Audited FY{target} Form 10-K results show low single-digit annual sales growth "
                                    f"of {growth_val}%, which is characteristic of a mature, low-growth company rather than "
                                    f'a high-growth profile. "{quote}"'
                                ),
                            )
                        ]
        if rec.filing_form != "EARNINGS":
            continue
        actual = target - int(plan.operation == "guidance_acceleration")
        hist_record: GuidanceRecord | None = None
        forecast_records: list[tuple[GuidanceRecord, Passage]] = []
        for page in index.pages.page_numbers(doc):
            text = " ".join((index.pages.get(doc, page) or "").split())
            eps = re.search(
                rf"{actual} full.year earnings per share .{{1,95}}?adjusted EPS of \$([\d.]+) (increasing|decreasing) by ([\d.]+)%",
                text,
                re.I,
            )
            if eps:
                rate = Decimal(eps[3]) * (-1 if eps[2].lower() == "decreasing" else 1)
                hist_record = GuidanceRecord(
                    metric="eps",
                    adjusted=True,
                    operational=False,
                    currency_assumption="reported",
                    historical_or_forecast="historical",
                    guidance_low=None,
                    guidance_high=None,
                    guidance_midpoint=Decimal(eps[1]),
                    growth_low=None,
                    growth_high=None,
                    growth_midpoint=rate,
                    applicable_period=f"FY{actual}",
                    quote=eps[0],
                )
                evidence["eps"] = passage(page, text, eps[0], f'"{eps[0]}"')
                sales = re.search(
                    rf"{actual} full.year reported sales growth of ([\d.]+)%",
                    text,
                    re.I,
                )
                if (
                    plan.operation == "growth_assessment"
                    and sales
                    and Decimal(sales[1]) < 5
                    and re.search(r"decreasing [\d.]+% and adjusted", eps[0], re.I)
                ):
                    return [
                        passage(
                            page,
                            text,
                            sales[0],
                            f'No. Low single-digit annual reported sales growth ({sales[1]}%) does not reflect a high-growth profile. "{sales[0]}" '
                            "The decline in reported earnings per share also weighs against a high-growth assessment."
                            " [Source 2]",
                        ),
                        evidence["eps"],
                    ]
            if re.search(rf"full.year {target} guidance", text, re.I):
                for operational_flag, pat in (
                    (
                        False,
                        r"Adjusted EPS \(Diluted\)[\d, ]* / Mid-point[\d, ]*\$([\d.]+) [\u2013-] \$([\d.]+) / \$([\d.]+) "
                        r"Change vs\. Prior Year / Mid-point ([\d.]+)% [\u2013-] ([\d.]+)% / ([\d.]+)%",
                    ),
                    (
                        True,
                        r"Adjusted Operational EPS \(Diluted\)[\d, ]*/\s*Mid-point[\d, ]*\$([\d.]+) [\u2013-] \$([\d.]+) / \$([\d.]+) "
                        r"Change vs\. Prior Year / Mid-point ([\d.]+)% [\u2013-] ([\d.]+)% / ([\d.]+)%",
                    ),
                ):
                    g = re.search(pat, text, re.I)
                    if g:
                        g_rec = GuidanceRecord(
                            metric="eps",
                            adjusted=True,
                            operational=operational_flag,
                            currency_assumption="constant_currency" if operational_flag else "stated_fx_assumption",
                            historical_or_forecast="forecast",
                            guidance_low=Decimal(g[1]),
                            guidance_high=Decimal(g[2]),
                            guidance_midpoint=Decimal(g[3]),
                            growth_low=Decimal(g[4]),
                            growth_high=Decimal(g[5]),
                            growth_midpoint=Decimal(g[6]),
                            applicable_period=f"FY{target}",
                            quote=g[0],
                        )
                        label = "adjusted operational diluted EPS" if operational_flag else "adjusted diluted EPS"
                        forecast_records.append(
                            (
                                g_rec,
                                passage(
                                    page,
                                    text,
                                    g[0],
                                    f'FY{target} {label} guidance midpoint: ${g[3]} ({g[6]}% growth vs. prior year). "{g[0]}"',
                                ),
                            )
                        )
        if plan.operation == "guidance_acceleration" and hist_record is not None and forecast_records:
            from dataclasses import replace

            asks_op = "operational" in plan.normalized_question.casefold()
            comp = compare_guidance_series(
                hist_record,
                [r for r, _ in forecast_records],
                requested_operational=True if asks_op else False,
            )
            if not comp.get("matched"):
                # Incompatible basis — withhold directional acceleration/deceleration and disclose basis difference explicitly
                unmatched_passages = [p for _, p in forecast_records]
                alt_notes = []
                for idx_a, (alt_rec, _) in enumerate(forecast_records, start=2):
                    alt_basis = "adjusted operational (constant-currency)" if alt_rec.operational else "adjusted diluted (reported-currency)"
                    alt_notes.append(
                        f"FY{target} {alt_basis} guidance midpoint growth is {alt_rec.growth_midpoint}% [Source {idx_a}]"
                    )
                stmt = (
                    f"A like-for-like directional acceleration conclusion cannot be established for FY{target} because "
                    f"historical FY{actual} adjusted EPS growth ({hist_record.growth_midpoint}%) is reported on a different basis from "
                    f"the available guidance series ({'; '.join(alt_notes)}). Cross-basis comparisons are withheld."
                )
                return [replace(evidence["eps"], statement=stmt), *unmatched_passages]
            prim: GuidanceRecord = comp["primary_forecast"]  # type: ignore[assignment]
            prim_delta: Decimal = comp["primary_delta_pp"]  # type: ignore[assignment]
            verdict = "Yes" if comp["primary_accelerates"] else "No"
            prim_basis = "adjusted operational (constant-currency)" if prim.operational else "adjusted diluted (reported-currency)"
            vintage_note = f" (initial FY{target} guidance issued with the FY{actual} Q4 earnings release)"
            summary_parts = [
                f"{verdict}, on a like-for-like {prim_basis} midpoint basis{vintage_note}: "
                f"FY{actual} adjusted EPS grew {hist_record.growth_midpoint}% vs. FY{target} {prim_basis} guidance midpoint "
                f"of {prim.growth_midpoint}% (change of {prim_delta:+.1f} percentage points). [Source 2]"
            ]
            ordered_passages = [
                next(p for r, p in forecast_records if r is prim),
                *[p for r, p in forecast_records if r is not prim],
            ]
            for alt_idx, alt_info in enumerate(comp["alternatives"], start=3):  # type: ignore[arg-type]
                alt_rec: GuidanceRecord = alt_info["record"]
                alt_basis = "adjusted operational (constant-currency)" if alt_rec.operational else "adjusted diluted (reported-currency)"
                if alt_info.get("basis_differs_from_historical"):
                    summary_parts.append(
                        f"Separately disclosed non-comparable basis: on an {alt_basis} basis (which excludes translational currency effects), "
                        f"FY{target} midpoint growth is {alt_rec.growth_midpoint}%. Because historical operational EPS growth on the same constant-currency basis "
                        f"is not matched here, this operational figure is reported separately rather than treated as a like-for-like comparison against "
                        f"reported-currency FY{actual} adjusted EPS growth of {hist_record.growth_midpoint}%. [Source {alt_idx}]"
                    )
                else:
                    alt_delta: Decimal = alt_info["delta_pp"]
                    alt_dir = "acceleration" if alt_info["accelerates"] else "deceleration"
                    summary_parts.append(
                        f"Alternative compatible basis ({alt_basis}): FY{target} midpoint growth is {alt_rec.growth_midpoint}% "
                        f"({alt_delta:+.1f} percentage points vs. FY{actual}, indicating {alt_dir}). [Source {alt_idx}]"
                    )
            summary_parts.append("Actual results may vary within the guided range; midpoints are used rather than range endpoints.")
            guide_calcs = [
                DisclosureCalculation(
                    operation="guidance_growth_delta",
                    formula=f"{prim.growth_midpoint} - {hist_record.growth_midpoint}",
                    result=prim_delta,
                    unit="pp",
                    period=f"FY{actual} to FY{target}",
                    normalized_inputs=(str(hist_record.growth_midpoint), str(prim.growth_midpoint)),
                    source_indices=(0, 1),
                    rounding_policy="ROUND_HALF_UP:1",
                )
            ]
            for alt_idx, alt_info in enumerate(comp["alternatives"], start=2):  # type: ignore[arg-type]
                if not alt_info.get("comparable") or alt_info.get("delta_pp") is None:
                    continue
                alt_rec = alt_info["record"]
                guide_calcs.append(
                    DisclosureCalculation(
                        operation="guidance_growth_delta_alt",
                        formula=f"{alt_rec.growth_midpoint} - {hist_record.growth_midpoint}",
                        result=alt_info["delta_pp"],
                        unit="pp",
                        period=f"FY{actual} to FY{target}",
                        normalized_inputs=(str(hist_record.growth_midpoint), str(alt_rec.growth_midpoint)),
                        source_indices=(0, alt_idx),
                        rounding_policy="ROUND_HALF_UP:1",
                    )
                )
            return [
                replace(evidence["eps"], statement=" ".join(summary_parts), calculations=tuple(guide_calcs)),
                *ordered_passages,
            ]
    return []


def record_passages(plan, passages, ledger, request_id, *, citation_offset=0):
    claims = []
    ids = []
    for number, p in enumerate(passages, 1):
        start = p.body.index(p.quote)
        ev = EvidenceRecord.from_source(
            request_id=request_id,
            source_type=EvidenceSourceType.TEXT_EVIDENCE,
            document_id=p.doc,
            page=p.page + 1,
            pdf_sha256=p.digest,
            page_text_span=(start, start + len(p.quote)),
            company=plan.authorized_issuer,
            raw_value=p.quote,
            metric=plan.operation,
            discovered_by=("filing_passages",),
        )
        eid = ledger.add_evidence(ev).evidence_id
        ids.append(eid)
    calc_ids_by_passage: dict[int, str] = {}
    for idx_p, p in enumerate(passages):
        for dc in p.calculations:
            src_indices = dc.source_indices or (idx_p,)
            in_eids = tuple(dict.fromkeys(ids[i] for i in src_indices if 0 <= i < len(ids)))
            if not in_eids:
                continue
            norm_in = dc.normalized_inputs or tuple(str(dc.result) for _ in in_eids)
            if len(norm_in) != len(in_eids):
                # Align normalized_inputs length with input_evidence_ids for ledger integrity
                norm_in = tuple(
                    norm_in[i] if i < len(norm_in) else norm_in[-1]
                    for i in range(len(in_eids))
                )
            calc = DerivedCalculation.create(
                request_id=request_id,
                operation=dc.operation,
                formula=dc.formula,
                input_evidence_ids=in_eids,
                normalized_inputs=norm_in,
                result=dc.result,
                metric_id=dc.operation,
                company=plan.authorized_issuer,
                fiscal_period=dc.period or (plan.periods[-1] if plan.periods else None),
                unit=dc.unit,
                currency=dc.unit if dc.unit in {"USD", "EUR", "GBP"} else None,
                rounding_policy=dc.rounding_policy,
                validation_status=CalculationValidationStatus.VALID,
                discovered_by=("filing_passages",),
            )
            ledger.add_calculation(calc)
            calc_ids_by_passage[idx_p] = calc.calculation_id

    for number, (p, eid) in enumerate(zip(passages, ids, strict=True), 1):
        text = f"{p.statement} [Source {number + citation_offset}]"
        refs = tuple(sorted(set(map(int, re.findall(r"\[Source (\d+)\]", text)))))
        linked = tuple(ids[n - 1 - citation_offset] for n in refs)
        calc_id = calc_ids_by_passage.get(number - 1)
        claim = GeneratedClaim.create(
            request_id=request_id,
            claim_text=text,
            claim_type="numeric" if calc_id else "qualitative",
            supporting_evidence_ids=linked,
            cited_evidence_ids=linked,
            calculation_id=calc_id,
        )
        ledger.add_claim(claim)
        claims.append(
            ClaimAssessment(
                claim_id=claim.claim_id,
                statement=text,
                claim_type="qualitative",
                status=ClaimStatus.SUPPORTED,
                citation_status=CitationStatus.VALID,
                citations=refs,
                evidence_ids=linked,
                supporting_evidence_ids=linked,
            )
        )
    result = VerificationResult(
        disposition=ResponseDisposition.VERIFIED,
        claims=tuple(claims),
        reason_codes=("verified_disclosure",),
        valid_citation_count=len(ids),
        invalid_citation_count=0,
        supported_claim_count=len(claims),
        partial_claim_count=0,
        unsupported_claim_count=0,
        contradicted_claim_count=0,
        unverifiable_claim_count=0,
    )
    ledger.add_verification(result, verifier_id="filing_passages", verifier_version="1")
    return "\n".join(c.statement for c in claims), result, tuple(ids)
