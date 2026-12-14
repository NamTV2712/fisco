"""Reconcile domestic and international store roll-forwards before comparing dates."""

from dataclasses import replace
from decimal import Decimal, ROUND_HALF_UP
import re

from src.runtime.filing_passages import (
    DisclosureCalculation,
    Passage,
    aggregate_geographic_counts,
    compute_signed_change,
)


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
    reg_cur: dict[str, Decimal] = {}
    reg_pri: dict[str, Decimal] = {}
    reg_ann: dict[str, Decimal] = {}
    for region in regions:
        (current_r, prior_r), qp = groups[True][region]
        (_, annual_r), yp = groups[False][region]
        d_cur, d_pri, d_ann = Decimal(current_r), Decimal(prior_r), Decimal(annual_r)
        reg_cur[region], reg_pri[region], reg_ann[region] = d_cur, d_pri, d_ann
        yoy_delta, yoy_pct = compute_signed_change(d_pri, d_cur)
        seq_delta, seq_pct = compute_signed_change(d_ann, d_cur)
        yoy_pct_str = (
            f" ({yoy_pct.quantize(Decimal('0.01'), rounding=ROUND_HALF_UP):+.2f}%)"
            if yoy_pct is not None
            else ""
        )
        seq_pct_str = (
            f" ({seq_pct.quantize(Decimal('0.01'), rounding=ROUND_HALF_UP):+.2f}%)"
            if seq_pct is not None
            else ""
        )
        reg_calcs: list[DisclosureCalculation] = []
        if yoy_pct is not None:
            reg_calcs.append(
                DisclosureCalculation(
                    operation=f"{region}_store_yoy_pct_change",
                    formula=f"({d_cur} - {d_pri}) / {d_pri} * 100",
                    result=yoy_pct,
                    unit="%",
                    period=f"Q{q} FY{year} to {periods[1]}",
                    normalized_inputs=(str(d_cur), str(d_pri)),
                    source_indices=(len(passages),),
                    rounding_policy="ROUND_HALF_UP:2",
                )
            )
        passages.extend(
            [
                replace(
                    qp,
                    statement=(
                        f"{region.title()} stores at {periods[1]} close numbered {current_r} versus {prior_r} "
                        f"at Q{q} FY{year} close ({int(yoy_delta):+d} stores{yoy_pct_str}) and {annual_r} at FY{year} "
                        f"year-end ({int(seq_delta):+d} stores{seq_pct_str})."
                    ),
                    calculations=tuple(reg_calcs),
                ),
                replace(
                    yp,
                    statement=f"{region.title()} stores at FY{year} end numbered {annual_r}.",
                ),
            ]
        )
    current = aggregate_geographic_counts(reg_cur)
    prior = aggregate_geographic_counts(reg_pri)
    annual = aggregate_geographic_counts(reg_ann)
    seq_delta, seq_pct = compute_signed_change(annual, current)
    yoy_delta, yoy_pct = compute_signed_change(prior, current)
    seq_pct_str = (
        f", or {seq_pct.quantize(Decimal('0.01'), rounding=ROUND_HALF_UP):+.2f}%"
        if seq_pct is not None
        else ""
    )
    yoy_pct_str = (
        f", or {yoy_pct.quantize(Decimal('0.01'), rounding=ROUND_HALF_UP):+.2f}%"
        if yoy_pct is not None
        else ""
    )
    cons_calcs: list[DisclosureCalculation] = [
        DisclosureCalculation(
            operation="consolidated_store_change_vs_fy_end",
            formula=f"{current} - {annual}",
            result=seq_delta,
            unit="stores",
            period=f"FY{year} to {periods[1]}",
            normalized_inputs=(str(current), str(annual)),
            source_indices=(0, 1, 2, 3),
            rounding_policy="ROUND_HALF_UP:0",
        ),
        DisclosureCalculation(
            operation="consolidated_store_change_yoy",
            formula=f"{current} - {prior}",
            result=yoy_delta,
            unit="stores",
            period=f"Q{q} FY{year} to {periods[1]}",
            normalized_inputs=(str(current), str(prior)),
            source_indices=(0, 2),
            rounding_policy="ROUND_HALF_UP:0",
        ),
    ]
    if yoy_pct is not None:
        cons_calcs.append(
            DisclosureCalculation(
                operation="consolidated_store_yoy_pct_change",
                formula=f"({current} - {prior}) / {prior} * 100",
                result=yoy_pct,
                unit="%",
                period=f"Q{q} FY{year} to {periods[1]}",
                normalized_inputs=(str(current), str(prior)),
                source_indices=(0, 2),
                rounding_policy="ROUND_HALF_UP:2",
            )
        )
    verdict = "Yes" if (current != annual or current != prior) else "No"
    passages[0] = replace(
        passages[0],
        statement=(
            f"{verdict}. On a consolidated basis (Domestic plus International), total stores were {int(current)} at "
            f"{periods[1]} close versus {int(annual)} at FY{year} year-end ({int(seq_delta):+d} stores{seq_pct_str}) "
            f"and versus {int(prior)} at Q{q} FY{year} close ({int(yoy_delta):+d} stores{yoy_pct_str}). "
            f"[Source 2] [Source 3] [Source 4] "
            + passages[0].statement
        ),
        calculations=tuple(cons_calcs) + passages[0].calculations,
    )
    return passages
