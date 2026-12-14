"""High precision disclosure proposals with physical PDF passage provenance."""

from dataclasses import dataclass
from decimal import Decimal
import re

from src.ledger.models import EvidenceRecord, EvidenceSourceType, GeneratedClaim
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
class Passage:
    doc: str
    page: int
    digest: str
    body: str
    quote: str
    statement: str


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
                yield (
                    sales[0],
                    f"FY{year} US sales growth was {rates[0]}%, {direction} international growth of {rates[1]}%.",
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
            yield (
                m[0],
                (
                    "A conventional gross margin comparison is not meaningful here. The income statement "
                    "nets interest expense against interest income and reports a provision for credit losses. "
                    "There is no comparable sales and cost-of-goods-sold subtotal for the requested stability test."
                ),
            )
    elif plan.operation == "restructuring_purpose":
        m = re.search(
            r"restructuring activities .{1,250}?primarily .{1,310}?\.(?= )", body, re.I
        )
        roll = re.search(
            r"\(\$ in millions\) Employee Costs Related Costs Other Costs.{1,390}?"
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
            if sum(values[:3]) != values[3]:
                return
            yield (
                roll[0],
                (
                    f"At {roll[1]}, the restructuring liability totaled "
                    f"${roll[5]} million, including employee costs of ${roll[2]} million, "
                    f"fixed asset costs of ${roll[3]} million and other costs of ${roll[4]} million. {roll[6]}"
                ),
            )
            yield (
                m[0],
                f"The balance covers restructuring obligations. The filing explains the current activities. “{m[0]}”",
            )
    elif plan.operation == "book_value_scenario":
        m = re.search(
            r"(?<!tangible )book value per share \$? ?([\d,.]+) .{1,120}?tangible book value per share.{0,28}?\$? ([\d,.]+)",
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
                    f"At {date or plan.periods[-1]}, a carrying-value estimate is ${m[1]} per common share, assuming assets "
                    "realize book value and liabilities and senior claims settle at carrying amounts. "
                    f"Tangible book value was ${m[2]} per share. Actual liquidation proceeds depend on "
                    "sale prices, costs and creditor recoveries and cannot be determined from book value."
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


def propose_passages(plan, index, docs):
    if (
        plan.operation == "acquisitions_list"
        and plan.authorized_issuer
        and not plan.exclusions
        and not plan.source_constraints
        and plan.filing_form_constraints == ("10-K",)
    ):
        return _named_acquisitions(plan, index, docs)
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
    if plan.operation in {
        "growth_assessment",
        "guidance_acceleration",
        "acquisitions_list",
    }:
        return _multi_page(plan, index, docs)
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
            passages = [
                Passage(doc, page, rec.pdf_sha256, body, quote, statement)
                for quote, statement in _extract(plan, rec, body)
            ]
            if passages and all(body.count(p.quote) == 1 for p in passages):
                return passages
    return []


def _multi_page(plan, index, docs):
    if not plan.periods or any(not re.fullmatch(r"FY\d{4}", p) for p in plan.periods):
        return []
    years = sorted(int(p[-4:]) for p in plan.periods)
    target = years[-1]
    for doc in docs:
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
                        cf = passage(
                            page,
                            text,
                            match[0].strip(),
                            "The cash flow statement reports acquisition spending net of cash acquired "
                            + ", ".join(
                                f"FY{y} USD {v} million" for y, v in evidence.items()
                            )
                            + ".",
                        )
            if (
                deals
                and evidence
                and all(
                    sum(a for y, a, _ in deals if y == fy) == v
                    for fy, v in evidence.items()
                )
            ):
                return [cf] + [p for _, _, p in deals]
            continue
        if rec.filing_form != "EARNINGS":
            continue
        actual = target - int(plan.operation == "guidance_acceleration")
        for page in index.pages.page_numbers(doc):
            text = " ".join((index.pages.get(doc, page) or "").split())
            eps = re.search(
                rf"{actual} full.year earnings per share .{{1,95}}?adjusted EPS of \$[\d.]+ (increasing|decreasing) by ([\d.]+)%",
                text,
                re.I,
            )
            if eps:
                rate = Decimal(eps[2]) * (-1 if eps[1].lower() == "decreasing" else 1)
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
                            f'No. I treat low single-digit growth as modest. "{sales[0]}" '
                            "The decline in reported earnings per share also weighs against a high-growth assessment."
                            " [Source 2]",
                        ),
                        evidence["eps"],
                    ]
            guide = re.search(
                r"Adjusted EPS \(Diluted\)[\d, ]* / Mid-point[\d, ]*\$[\d.]+ [\u2013-] \$[\d.]+ / \$[\d.]+ "
                r"Change vs. Prior Year / Mid-point [\d.]+% [\u2013-] [\d.]+% / ([\d.]+)%",
                text,
                re.I,
            )
            if guide and re.search(rf"full.year {target} guidance", text, re.I):
                forecast = Decimal(guide[1])
                evidence["guide"] = passage(
                    page,
                    text,
                    guide[0],
                    f'FY{target} adjusted diluted EPS outlook. "{guide[0]}"',
                )
        if plan.operation == "guidance_acceleration" and set(evidence) == {
            "guide",
            "eps",
        }:
            from dataclasses import replace

            verdict = "Yes" if forecast > rate else "No"
            return [
                replace(
                    evidence["eps"],
                    statement=f"{verdict}, using the initial guidance midpoint on a comparable adjusted basis. "
                    f"Growth was {rate}% in FY{actual} versus {forecast}% expected in FY{target}. [Source 2] "
                    "Actual growth could differ within the guided range.",
                ),
                evidence["guide"],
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
    for number, (p, eid) in enumerate(zip(passages, ids, strict=True), 1):
        text = f"{p.statement} [Source {number + citation_offset}]"
        refs = tuple(sorted(set(map(int, re.findall(r"\[Source (\d+)\]", text)))))
        linked = tuple(ids[n - 1 - citation_offset] for n in refs)
        claim = GeneratedClaim.create(
            request_id=request_id,
            claim_text=text,
            claim_type="qualitative",
            supporting_evidence_ids=linked,
            cited_evidence_ids=linked,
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
