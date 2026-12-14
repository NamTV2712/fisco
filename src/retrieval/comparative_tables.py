"""Bind repeated period columns only when the entire table block is identifiable."""

from decimal import Decimal
from hashlib import sha256
import re

from src.retrieval.financial_cell_index import FinancialCell

_AMOUNT = re.compile(r"(?<!\w)(?:\(\d[\d,]*\)|\d[\d,]*(?:\.\d+)?)(?!\w)")


def _cell(
    doc, rec, page, lines, row, col, label, metric, period, header, dimension=None
):
    text = lines[row]
    token = list(_AMOUNT.finditer(text))[col]
    raw = token[0]
    amount = Decimal(raw.replace(",", "").replace("(", "-").replace(")", ""))
    offset = sum(map(len, lines[:row]))
    key = f"{rec.pdf_sha256}|{page}|{row}|{col}|{period}|{metric}"
    return FinancialCell(
        cell_id="cell-" + sha256(key.encode()).hexdigest()[:20],
        document_id=doc,
        pdf_sha256=rec.pdf_sha256,
        page_0based=page,
        page_1based=page + 1,
        table_title=header,
        statement_family="segment_table" if dimension else "income_statement",
        row_label=label,
        canonical_metric=metric,
        printed_value=raw,
        decimal_value=amount,
        currency="USD",
        scale="millions",
        base_amount=amount * 1_000_000,
        fiscal_period=period,
        dimension=dimension,
        consolidation_basis="segment" if dimension else "consolidated",
        header_evidence=header,
        row_index=row,
        column_index=col,
        raw_span=(offset + token.start(), offset + token.end()),
        raw_row_text=text.strip(),
        extraction_method="comparative_table_v1",
    )


def _horizontal(lines, plain, doc, rec, page, metric, years):
    for n, line in enumerate(plain):
        if n < 2 or not re.match(r"^\(in millions", line, re.I):
            continue
        columns = list(re.finditer(r"\b20\d\d\b", lines[n]))
        if (
            len(columns) < 4
            or len(columns) % 2
            or [int(c[0]) for c in columns] != years * (len(columns) // 2)
        ):
            continue
        header = " ".join(plain[n - 2 : n + 1])
        if (
            "three months" not in header.lower()
            or "segment" not in " ".join(plain[:n]).lower()
        ):
            continue
        centers = [m.start() for m in columns[::2]]
        labels = [[] for _ in centers]
        for raw in lines[n - 2 : n]:
            for m in re.finditer(r"\S+(?: \S+)*", raw):
                nearest = min(
                    range(len(centers)), key=lambda x: abs(centers[x] - m.start())
                )
                if (
                    abs(centers[nearest] - m.start())
                    < min(b - a for a, b in zip(centers, centers[1:])) * 0.4
                ):
                    labels[nearest].append(m[0])
        names = [" ".join(parts) for parts in labels]
        if (
            not all(names)
            or len(set(names)) != len(names)
            or any(
                re.search(r"\b(?:total|reconciling|eliminations)\b", s, re.I)
                for s in names
            )
        ):
            continue
        row = "net income" if metric == "net_income" else "total net revenue"
        for k in range(n + 1, min(n + 16, len(lines))):
            if plain[k].lower().startswith(row):
                if len(_AMOUNT.findall(lines[k])) != len(columns) or "-" in lines[k]:
                    break
                return [
                    _cell(
                        doc,
                        rec,
                        page,
                        lines,
                        k,
                        2 * i,
                        name + " " + row,
                        metric,
                        f"Q{rec.fiscal_quarter} FY{years[0]}",
                        header,
                        name,
                    )
                    for i, name in enumerate(names)
                ]
    return []


def _vertical(lines, plain, doc, rec, page, years, product):
    start = "domestic:" if product else "net revenue:"
    end = "total domestic revenue" if product else "total net revenue"
    for n, line in enumerate(plain):
        if line.casefold() != start:
            continue
        header = " ".join(plain[max(0, n - 12) : n + 1])
        if not re.search("millions", header, re.I) or "segment" not in header.lower():
            continue
        if product:
            if not (
                "product category" in header.lower()
                and "three months ended" in header.lower()
                and rec.reporting_end_date
                and rec.reporting_end_date.strftime("%B %d, %Y").replace(" 0", " ")
                in header
            ):
                continue
        elif not re.search(rf"year ended.*{years[0]}.*{years[1]}", header, re.I):
            continue
        width = 4 if product else 2
        cells = []
        for k in range(n + 1, min(n + 32, len(lines))):
            if not plain[k]:
                continue
            tokens = list(_AMOUNT.finditer(lines[k]))
            if len(tokens) != width or "-" in plain[k]:
                break
            label = lines[k][: tokens[0].start()].strip(" $\t")
            total = label.casefold() == end
            for j in range(1 if product else 2):
                period = (
                    f"Q{rec.fiscal_quarter} FY{years[0]}"
                    if product
                    else f"FY{years[j]}"
                )
                cell = _cell(
                    doc, rec, page, lines, k, j, label, "revenue", period, header, label
                )
                if total:
                    if (
                        sum(c.base_amount for c in cells if c.fiscal_period == period)
                        != cell.base_amount
                    ):
                        return []
                else:
                    cells.append(cell)
            if total:
                return cells
    return []


def comparative_cells(index, docs, plan):
    """Return a single complete comparative block. Never splice unrelated tables."""
    for doc in docs:
        rec = index.inventory.get(doc)
        if not rec or rec.conflicts or not rec.pdf_sha256 or not rec.fiscal_year_label:
            continue
        years = [rec.fiscal_year_label, rec.fiscal_year_label - 1]
        current = f"FY{years[0]}"
        if rec.fiscal_quarter:
            current = f"Q{rec.fiscal_quarter} {current}"
        if current not in plan.periods:
            continue
        for page in index.pages.page_numbers(doc):
            text = index.pages.get(doc, page) or ""
            if "million" not in text.lower() or "$" not in text:
                continue
            lines = text.splitlines(keepends=True)
            plain = [" ".join(line.split()) for line in lines]
            if plan.operation == "quarterly_earnings_margin_change":
                header = " ".join(plain[:8])
                if not rec.fiscal_quarter:
                    continue
                quarter = ("first", "second", "third", "fourth")[rec.fiscal_quarter - 1]
                if not re.search(
                    rf"consolidated statement of earnings.*{quarter} quarter {years[0]} {years[1]}.*amount to sales amount to sales",
                    header,
                    re.I,
                ):
                    continue
                result = []
                for row in range(min(len(plain), 45)):
                    match = re.match(
                        r"(sales to customers|net earnings)\s+[\d$]", plain[row], re.I
                    )
                    if not match or len(_AMOUNT.findall(lines[row])) != 5:
                        continue
                    metric = (
                        "revenue"
                        if match[1].lower().startswith("sales")
                        else "net_income"
                    )
                    for j, year in enumerate(years):
                        result.append(
                            _cell(
                                doc,
                                rec,
                                page,
                                lines,
                                row,
                                j * 2,
                                match[1],
                                metric,
                                f"Q{rec.fiscal_quarter} FY{year}",
                                header,
                            )
                        )
                    if len({c.canonical_metric for c in result}) == 2:
                        if len(result) == 4 and set(plan.periods) == {
                            c.fiscal_period for c in result
                        }:
                            return result
                        break
                continue
            if plan.operation in {
                "business_line_max_income",
                "business_line_min_revenue",
            }:
                result = _horizontal(
                    lines,
                    plain,
                    doc,
                    rec,
                    page,
                    "net_income" if plan.operation.endswith("income") else "revenue",
                    years,
                )
            else:
                result = _vertical(
                    lines,
                    plain,
                    doc,
                    rec,
                    page,
                    years,
                    plan.operation == "domestic_category_revenue",
                )
            if result and set(plan.periods) == {c.fiscal_period for c in result}:
                return result
    return []
