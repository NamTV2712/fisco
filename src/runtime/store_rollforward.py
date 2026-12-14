"""Reconcile domestic and international store roll-forwards before comparing dates."""

import re
from dataclasses import replace

from src.runtime.filing_passages import Passage


def closing_counts(row, quarterly):
    tokens = row.split()
    if len(tokens) != (8 if quarterly else 7):
        return None
    values = []
    for token in tokens:
        if token in {"-", "—", "–"}:
            values.append(0)
        elif re.fullmatch(r"\d+|\(\d+\)", token.replace(",", "")):
            values.append(int(token.replace(",", "").replace("(", "-").rstrip(")")))
        else:
            return None
    for offset in (0, 4 if quarterly else 3):
        opening, opened, closed, ending = values[offset : offset + 4]
        if (
            min(opening, opened, ending) < 0
            or closed > 0
            or opening + opened + closed != ending
        ):
            return None
    return values[3], values[-1]


def _segments(index, doc, rec, quarter):
    year = rec.fiscal_year_label
    if quarter:
        heading = rf"Fiscal {year} Fiscal {year - 1} Total Stores"
        label = "Total"
    else:
        heading = rf"{year - 2} {year - 1} {year} Total Stores"
        label = r"Total (Domestic|International) segment stores"
    result = {}
    for page in index.pages.page_numbers(doc):
        body = " ".join((index.pages.get(doc, page) or "").split())
        for m in re.finditer(
            rf"({heading}.{{1,850}}?\b{label} )((?:(?:[\d,()]+|[-—–]) ){{{8 if quarter else 7}}})(?![\d,]+ )",
            body + " ",
            re.I,
        ):
            if "opened closed" not in m[1].lower():
                continue
            if quarter:
                region = re.search(
                    r"(Domestic|International) segment stores open .{1,160}?were as follows: $",
                    body[max(0, m.start() - 200) : m.start()],
                    re.I,
                )
                if not region:
                    continue
                name = region[1].lower()
            else:
                name = m[2].lower()
            counts = closing_counts(m.groups()[-1], quarter)
            quote = (region[0] if quarter else "") + m[0].strip()
            if not counts or name in result or body.count(quote) != 1:
                return {}
            result[name] = (counts, Passage(doc, page, rec.pdf_sha256, body, quote, ""))
    return result


def compare_stores(plan, index, docs):
    periods = sorted(plan.periods)
    if (
        len(periods) != 2
        or not re.fullmatch(r"FY\d{4}", periods[0])
        or not re.fullmatch(r"Q[1-3] FY\d{4}", periods[1])
    ):
        return []
    year = int(periods[0][-4:])
    q = int(periods[1][1])
    if int(periods[1][-4:]) != year + 1:
        return []
    groups = {}
    for doc in docs:
        rec = index.inventory.get(doc)
        if not rec or rec.conflicts or not rec.pdf_sha256:
            continue
        quarter = rec.filing_form == "10-Q"
        if (
            (quarter and rec.fiscal_quarter != q)
            or rec.filing_form not in {"10-K", "10-Q"}
            or rec.fiscal_year_label != year + int(quarter)
        ):
            continue
        if quarter in groups:
            return []
        groups[quarter] = _segments(index, doc, rec, quarter)
    regions = ("domestic", "international")
    if len(groups) != 2 or any(set(g) != set(regions) for g in groups.values()):
        return []
    passages = []
    totals = [0, 0, 0]
    for region in regions:
        (current, prior), qp = groups[True][region]
        (_, annual), yp = groups[False][region]
        totals = [a + b for a, b in zip(totals, (current, prior, annual), strict=True)]
        passages.extend(
            [
                replace(
                    qp,
                    statement=f"{region.title()} stores at {periods[1]} close numbered {current} versus {prior} at Q{q} FY{year} close.",
                ),
                replace(
                    yp,
                    statement=f"{region.title()} stores at FY{year} end numbered {annual}.",
                ),
            ]
        )
    current, prior, annual = totals
    verdict = "Yes" if current != annual else "No"
    passages[0] = replace(
        passages[0],
        statement=(
            f"{verdict}, comparing with year-end. Adding domestic and international stores gives {current} at {periods[1]} end "
            f"versus {annual} at FY{year} end ({current - annual:+d} stores). Compared with Q{q} FY{year} ({prior}), "
            f"the change was {current - prior:+d} stores. [Source 2] [Source 3] [Source 4] "
            + passages[0].statement
        ),
    )
    return passages
