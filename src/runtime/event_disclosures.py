"""Date-bound current reports and comparative quarterly risk disclosures."""

from datetime import datetime
from decimal import Decimal
import re

from src.runtime.filing_passages import DisclosureCalculation, Passage


def _separation(question, body, year):
    date = re.search(rf"\b[A-Z][a-z]+ \d{{1,2}},? {year}\b", question, re.I)
    if not date:
        return []
    try:
        stamp = datetime.strptime(date[0].replace(",", ""), "%B %d %Y")
    except ValueError:
        return []
    if stamp.strftime("%B %d, %Y").replace(" 0", " ").lower() not in body.lower():
        return []
    result = re.search(
        r"completed an exchange offer to finalize the separation of ([\w-]+).{1,180}? "
        r"will now present its (.{2,70}?) business financial results as discontinued operations, "
        rf"including a gain of approximately (\$[\d,.]+ (?:billion|million)) in the (\w+ quarter of {year})\.",
        body,
        re.I,
    )
    if not result:
        return []
    if "separation" in question.lower() and not any(
        re.search(rf"\b{re.escape(name)}\b", question, re.I) for name in result.groups()[:2]
    ):
        return []
    q_low = question.lower()
    wants_gain = "gain" in q_low
    wants_cash = "cash proceeds" in q_low
    if wants_gain:
        lead = (
            f"As announced on {date[0]}, the separation of {result[2]} ({result[1]}) "
            f"includes a disclosed gain of approximately {result[3]} in the {result[4]}."
        )
    else:
        lead = f"As announced on {date[0]}, the issuer identified {result[2]} as discontinued."
    summary = (
        result[0],
        f'{lead} "{result[0]}"',
        (),
    )
    if not wants_cash:
        return [summary]
    cash = re.search(
        rf"Company (?:secured|generated) (\$[\d,.]+ (?:billion|million)) in cash proceeds from the "
        rf"{re.escape(result[1])} debt offering and initial public offering",
        body,
        re.I,
    )
    if not cash:
        return []
    cash_item = (
        cash[0],
        (
            f'As of {date[0]}, the issuer realized {cash[1]} in cash proceeds from the {result[1]} '
            f'({result[2]}) debt offering and initial public offering. "{cash[0]}"'
        ),
        (),
    )
    # WP5A: Keep cash proceeds as the sole primary monetary result unless gain/reconciliation is also requested.
    if wants_gain or "reconcil" in q_low:
        return [cash_item, summary]
    return [cash_item]


def _risk(question, body, record):
    date = record.reporting_end_date
    q = record.fiscal_quarter
    year = date.year if date else record.fiscal_year_label
    if not q or not year or q not in {1, 2, 3, 4}:
        return []
    if date and date.month != q * 3:
        return []
    ordinal = ("first", "second", "third", "fourth")[q - 1]
    if not re.search(
        rf"\b(?:{ordinal} (?:fiscal )?quarter (?:of )?|Q{q} (?:FY)?){year}\b",
        question,
        re.I,
    ):
        return []
    if date:
        month = date.strftime("%B")
        day_pat = str(date.day)
    else:
        month = ("March", "June", "September", "December")[q - 1]
        day_pat = r"\d{1,2}"
    table = re.search(
        rf"Total VaR Three months ended ({month}) ({day_pat}), {year} \w+ \d+, \d{{4}} "
        rf"\1 \2, {year - 1} \(in millions\) (?:Avg\. Min Max ){{3}}"
        r".{0,1700}?Total VaR ((?:\$ [\d,]+ ){8}\$ [\d,]+)(?![\d,])",
        body,
        re.I,
    )
    if not table:
        return []
    nums = [int(n.replace(",", "")) for n in re.findall(r"\d[\d,]*", table[3])]
    if any(not nums[i + 1] <= nums[i] <= nums[i + 2] for i in (0, 3, 6)):
        return []
    cur_avg, prior_avg = Decimal(nums[0]), Decimal(nums[6])
    delta = cur_avg - prior_avg
    q_low = question.lower()
    asks_decrease = any(w in q_low for w in ("decrease", "decline", "lower", "drop", "fell", "fall"))
    if asks_decrease:
        verdict = "Yes" if cur_avg < prior_avg else "No"
    else:
        verdict = "Yes" if cur_avg > prior_avg else "No"
    verb = "decreased" if delta < 0 else ("increased" if delta > 0 else "was unchanged")
    calc = DisclosureCalculation(
        operation="var_yoy_change",
        formula=f"{cur_avg} - {prior_avg}",
        result=delta,
        unit="USD",
        period=f"Q{q} FY{year - 1} to Q{q} FY{year}",
        normalized_inputs=(str(cur_avg), str(prior_avg)),
        source_indices=(0,),
        rounding_policy="ROUND_HALF_UP:0",
    )
    change_desc = (
        f"a decline of ${abs(int(delta))} million ({int(delta):+d} million USD)"
        if delta < 0
        else f"a change of {int(delta):+d} million USD"
    )
    return [
        (
            table[0],
            (
                f"{verdict}. Average total VaR {verb} from ${int(prior_avg)} million in Q{q} FY{year - 1} "
                f"to ${int(cur_avg)} million in Q{q} FY{year}, {change_desc}."
            ),
            (calc,),
        )
    ]


def event_passages(plan, index, docs):
    if len(plan.periods) != 1:
        return []
    year = int(plan.periods[0][-4:])
    risk = plan.operation == "quarterly_risk"
    matches = []
    for doc in docs:
        rec = index.inventory.get(doc)
        if (
            not rec
            or rec.conflicts
            or not rec.pdf_sha256
            or rec.filing_form != ("10-Q" if risk else "8-K")
        ):
            continue
        if rec.fiscal_year_label and rec.fiscal_year_label != year:
            continue
        for page in index.pages.page_numbers(doc):
            body = " ".join((index.pages.get(doc, page) or "").split())
            items = (
                _risk(plan.normalized_question, body, rec)
                if risk
                else _separation(plan.normalized_question, body, year)
            )
            if items and all(body.count(item[0]) == 1 for item in items):
                matches.append(
                    [
                        Passage(doc, page, rec.pdf_sha256, body, q, s, calcs)
                        for q, s, calcs in items
                    ]
                )
    return matches[0] if len(matches) == 1 else []
