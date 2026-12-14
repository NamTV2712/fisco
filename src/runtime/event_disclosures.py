"""Date-bound current reports and comparative quarterly risk disclosures."""

import re
from datetime import datetime

from src.runtime.filing_passages import Passage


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
    if "gain" in question.lower():
        lead = (
            f"As announced on {date[0]}, the separation of {result[2]} ({result[1]}) "
            f"includes a disclosed gain of approximately {result[3]} in the {result[4]}."
        )
    else:
        lead = f"As announced on {date[0]}, the issuer identified {result[2]} as discontinued."
    summary = (
        result[0],
        f'{lead} "{result[0]}"',
    )
    if "cash proceeds" not in question.lower():
        return [summary]
    cash = re.search(
        rf"Company (?:secured|generated) \$[\d,.]+ (?:billion|million) in cash proceeds from the "
        rf"{re.escape(result[1])} debt offering and initial public offering",
        body,
        re.I,
    )
    if not cash:
        return []
    return [
        (
            cash[0],
            f'The disclosed proceeds were from the financing and IPO. "{cash[0]}"',
        ),
        summary,
    ]


def _risk(question, body, record):
    date = record.reporting_end_date
    q = record.fiscal_quarter
    if not date or not q or date.month != q * 3:
        return []
    ordinal = ("first", "second", "third", "fourth")[q - 1]
    if not re.search(
        rf"\b(?:{ordinal} (?:fiscal )?quarter (?:of )?|Q{q} (?:FY)?){date.year}\b",
        question,
        re.I,
    ):
        return []
    month = date.strftime("%B")
    table = re.search(
        rf"Total VaR Three months ended {month} {date.day}, {date.year} \w+ \d+, \d{{4}} "
        rf"{month} {date.day}, {date.year - 1} \(in millions\) (?:Avg\. Min Max ){{3}}"
        r".{1,1700}?Total VaR ((?:\$ [\d,]+ ){8}\$ [\d,]+)(?![\d,])",
        body,
        re.I,
    )
    if not table:
        return []
    nums = [int(n.replace(",", "")) for n in re.findall(r"\d[\d,]*", table[1])]
    if any(not nums[i + 1] <= nums[i] <= nums[i + 2] for i in (0, 3, 6)):
        return []
    verdict = "Yes" if nums[0] < nums[6] else "No"
    return [
        (
            table[0],
            f"{verdict}. Average total VaR for Q{q} {date.year} was "
            f"USD {nums[0]} million versus USD {nums[6]} million in the prior-year quarter "
            f"(change of {nums[0] - nums[6]:+d} million USD).",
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
            pairs = (
                _risk(plan.normalized_question, body, rec)
                if risk
                else _separation(plan.normalized_question, body, year)
            )
            if pairs and all(body.count(q) == 1 for q, _ in pairs):
                matches.append(
                    [Passage(doc, page, rec.pdf_sha256, body, q, s) for q, s in pairs]
                )
    return matches[0] if len(matches) == 1 else []
