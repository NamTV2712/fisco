"""Bind repeated period columns only when the entire table block is identifiable."""

from dataclasses import dataclass
from decimal import Decimal
from hashlib import sha256
import re

from src.retrieval.financial_cell_index import FinancialCell
from src.runtime.segment_comparison import classify_dimension_kind
from src.verification.citation_resolver import canonical_fold, map_raw_span_to_normalized


@dataclass(frozen=True)
class StructuredNarrativeEvidence:
    """Structured narrative disclosure evidence with physical page provenance (WP4)."""

    document_id: str
    pdf_sha256: str
    page_0based: int
    page_1based: int
    raw_span: tuple[int, int] | None
    normalized_span: tuple[int, int]
    verbatim_quote: str
    evidence_role: str = "management_explanation"
    fiscal_period: str | None = None
    entity_scope: str | None = None
    financial_basis: str | None = None

_AMOUNT = re.compile(r"(?<!\w)(?:\(\d[\d,]*(?:\.\d+)?\)|(?<!\d)[-\u2212]\d[\d,]*(?:\.\d+)?|\d[\d,]*(?:\.\d+)?)(?!\w)")
_CELL_TOKEN = re.compile(
    r"(?<!\w)(?:\(\d[\d,]*(?:\.\d+)?\)|(?<!\d)[-\u2212]\d[\d,]*(?:\.\d+)?|\d[\d,]*(?:\.\d+)?|[—–]|NA|NM)(?!\w)"
)
_FOOTNOTE_SUFFIX = re.compile(r"(?:\s*\([a-z0-9]\))+$", re.I)
_PERIOD_PREFIX = re.compile(
    r"^(?:as of or for|three months|six months|nine months|ended\b|for the\b|segment results|\(in )",
    re.I,
)
_SCALE_FACTORS = {
    "units": Decimal("1"),
    "thousands": Decimal("1000"),
    "millions": Decimal("1000000"),
    "billions": Decimal("1000000000"),
}


def _cell_from_token(
    doc,
    rec,
    page,
    lines,
    row,
    col,
    token,
    label,
    metric,
    period,
    header,
    dimension=None,
    dimension_kind=None,
    scale="millions",
    full_text=None,
):
    text = lines[row]
    raw = token[0]
    cleaned = raw.replace(",", "").replace("\u2212", "-").replace("(", "-").replace(")", "")
    amount = Decimal(cleaned)
    offset = sum(map(len, lines[:row]))
    raw_span = (offset + token.start(), offset + token.end())
    page_text = full_text if full_text is not None else "".join(lines)
    norm_span = map_raw_span_to_normalized(page_text, raw_span)
    if norm_span is None:
        raise ValueError(
            f"Unable to map comparative cell raw_span {raw_span} to normalized coordinates on {doc} p.{page + 1}"
        )
    factor = _SCALE_FACTORS.get(scale, Decimal("1000000"))
    key = f"{rec.pdf_sha256}|{page}|{row}|{col}|{period}|{metric}|{dimension or ''}"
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
        scale=scale,
        base_amount=amount * factor,
        fiscal_period=period,
        dimension=dimension,
        dimension_kind=dimension_kind,
        consolidation_basis="segment" if dimension else "consolidated",
        header_evidence=header,
        row_index=row,
        column_index=col,
        raw_span=raw_span,
        normalized_span=norm_span,
        raw_row_text=text.strip(),
        extraction_method="comparative_table_v1",
    )


def _cell(
    doc, rec, page, lines, row, col, label, metric, period, header, dimension=None, full_text=None
):
    token = list(_AMOUNT.finditer(lines[row]))[col]
    return _cell_from_token(
        doc,
        rec,
        page,
        lines,
        row,
        col,
        token,
        label,
        metric,
        period,
        header,
        dimension=dimension,
        dimension_kind=classify_dimension_kind(dimension) if dimension else None,
        full_text=full_text,
    )


def _horizontal(lines, plain, doc, rec, page, metric, years, full_text=None):
    """Collect all compatible horizontal segment blocks on a page and verify completeness."""
    page_text = full_text if full_text is not None else "".join(lines)
    blocks: list[tuple[str, list[FinancialCell], list[FinancialCell]]] = []
    seen_scales: set[str] = set()
    seen_dims: set[str] = set()

    for n, line in enumerate(plain):
        scale_match = re.match(r"^\(in\s+(millions|thousands|billions)\b", line, re.I)
        if n < 1 or not scale_match:
            continue
        scale = scale_match.group(1).lower()
        columns = list(re.finditer(r"\b20\d\d\b", lines[n]))
        if (
            len(columns) < 4
            or len(columns) % 2
            or [int(c[0]) for c in columns] != years * (len(columns) // 2)
        ):
            continue
        header_start = max(0, n - 2)
        header = " ".join(plain[header_start : n + 1])
        low_header = header.lower()
        if "three months" not in low_header:
            continue
        if "six months" in low_header or "nine months" in low_header or "year ended" in low_header:
            continue
        if "segment" not in " ".join(plain[:n]).lower() and not blocks:
            continue

        group_count = len(columns) // 2
        change_cols = len(re.findall(r"\bchange\b", lines[n], re.I))
        stride = 3 if change_cols == group_count else 2

        centers = [m.start() for m in columns[::2]]
        min_gap = min(b - a for a, b in zip(centers, centers[1:])) if len(centers) >= 2 else 40
        labels: list[list[str]] = [[] for _ in centers]
        for raw in lines[header_start:n]:
            # Never pull numeric/percentage data rows (e.g., ROE % from a preceding block) into column headers
            if re.search(r"(?:\b\d+\s*%|\$\s*[\d(]|\b(?:roe|overhead ratio)\b)", raw, re.I):
                continue
            for m in re.finditer(r"\S+(?: \S+)*", raw):
                frag = m[0].strip()
                if (
                    not frag
                    or _PERIOD_PREFIX.match(frag)
                    or re.fullmatch(r"\([a-z0-9]\)", frag, re.I)
                    or re.search(r"^\d|\b\d+\s*%", frag)
                ):
                    continue
                nearest = min(range(len(centers)), key=lambda x: abs(centers[x] - m.start()))
                if abs(centers[nearest] - m.start()) < min_gap * 0.48:
                    labels[nearest].append(frag)
        names = [_FOOTNOTE_SUFFIX.sub("", " ".join(parts)).strip() for parts in labels]
        if not all(names):
            continue
        if len({nm.casefold() for nm in names}) != len(names):
            return []

        row_prefix = "net income" if metric == "net_income" else "total net revenue"
        matched_row: tuple[list[FinancialCell], list[FinancialCell]] | None = None
        for k in range(n + 1, min(n + 18, len(lines))):
            if plain[k].lower().startswith(row_prefix):
                tokens = list(_CELL_TOKEN.finditer(lines[k]))
                if len(tokens) != group_count * stride:
                    break
                comp_cells: list[FinancialCell] = []
                tot_cells: list[FinancialCell] = []
                valid_row = True
                for i, name in enumerate(names):
                    tok = tokens[stride * i]
                    kind = classify_dimension_kind(name)
                    if not _AMOUNT.fullmatch(tok[0]):
                        # Em-dash / blank allowed for reconciling items (treated as 0)
                        if kind == "elimination_reconciliation" and tok[0] in {"—", "–"}:
                            continue
                        valid_row = False
                        break
                    cell = _cell_from_token(
                        doc,
                        rec,
                        page,
                        lines,
                        k,
                        stride * i,
                        tok,
                        name + " " + row_prefix,
                        metric,
                        f"Q{rec.fiscal_quarter} FY{years[0]}",
                        header,
                        dimension=name,
                        dimension_kind=kind,
                        scale=scale,
                        full_text=page_text,
                    )
                    if kind == "consolidated_total":
                        tot_cells.append(cell)
                    else:
                        comp_cells.append(cell)
                if valid_row and (comp_cells or tot_cells):
                    matched_row = (comp_cells, tot_cells)
                break
        if matched_row is None:
            continue
        comp_cells, tot_cells = matched_row
        # Reject mixed scales or duplicate dimensions across continuation blocks
        seen_scales.add(scale)
        if len(seen_scales) > 1:
            return []
        for c in comp_cells:
            dim_key = (c.dimension or "").casefold()
            if dim_key in seen_dims:
                return []
            seen_dims.add(dim_key)
        blocks.append((scale, comp_cells, tot_cells))

    if not blocks:
        return []

    all_components = [c for _, comps, _ in blocks for c in comps]
    all_totals = [t for _, _, tots in blocks for t in tots]
    if all_totals:
        total_cell = all_totals[-1]
        comp_sum = sum((c.base_amount for c in all_components), Decimal("0"))
        unit_tol = _SCALE_FACTORS.get(total_cell.scale, Decimal("1000000")) * Decimal(max(1, len(all_components)))
        if abs(comp_sum - total_cell.base_amount) > unit_tol:
            return []
    return all_components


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
            if not re.search(r"\b(?:millions?|thousands?|billions?)\b", text, re.I) or "$" not in text:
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
                                full_text=text,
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
                    full_text=text,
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


_PCT_TOKEN = re.compile(
    r"(?<!\w)(?:\(\d+(?:\.\d+)?\)|(?<!\d)[-\u2212+]?\d+(?:\.\d+)?)(?:\s*%)?(?!\w)"
)


def domestic_category_comp_sales(index, docs, plan):
    """Extract domestic product-category comparable-sales growth and revenue-mix cells (WP3.1)."""
    if not plan.periods:
        return [], None
    target_period = plan.periods[-1]
    for doc in docs:
        rec = index.inventory.get(doc)
        if not rec or rec.conflicts or not rec.pdf_sha256 or not rec.fiscal_year_label or not rec.fiscal_quarter:
            continue
        current = f"Q{rec.fiscal_quarter} FY{rec.fiscal_year_label}"
        if current != target_period:
            continue
        end_date_str = (
            rec.reporting_end_date.strftime("%B %d, %Y").replace(" 0", " ")
            if rec.reporting_end_date
            else None
        )
        for page in index.pages.page_numbers(doc):
            text = index.pages.get(doc, page) or ""
            low_text = text.lower()
            if "comparable sales" not in low_text or "revenue mix" not in low_text:
                continue
            lines = text.splitlines(keepends=True)
            plain = [" ".join(line.split()) for line in lines]
            for n, line in enumerate(plain):
                if "domestic" not in line.lower() or "revenue mix" not in line.lower() or "comparable sales" not in line.lower():
                    continue
                header = " ".join(plain[n : min(n + 5, len(plain))])
                if "three months ended" not in header.lower():
                    continue
                if end_date_str and end_date_str not in header:
                    continue
                # Find the date/column header row right below the heading
                start_k = n + 1
                while start_k < min(n + 6, len(plain)) and (
                    "revenue mix" in plain[start_k].lower()
                    or "three months" in plain[start_k].lower()
                    or re.search(r"\b20\d\d\b", plain[start_k])
                ):
                    start_k += 1
                comp_cells: list[FinancialCell] = []
                mix_cells: list[FinancialCell] = []
                reconciled = False
                for k in range(start_k, min(start_k + 20, len(lines))):
                    if not plain[k]:
                        continue
                    tokens = list(_PCT_TOKEN.finditer(lines[k]))
                    if len(tokens) != 4:
                        break
                    label = lines[k][: tokens[0].start()].strip(" \t")
                    if not label:
                        break
                    if label.casefold() == "total":
                        mix_sum = sum((c.decimal_value for c in mix_cells), Decimal("0"))
                        tot_mix_raw = tokens[0][0].replace("%", "").strip()
                        if abs(mix_sum - Decimal(tot_mix_raw)) <= Decimal("1"):
                            reconciled = True
                        break
                    # Col 0: current Revenue Mix %, Col 2: current Comparable Sales %
                    for col_idx, metric_name, bucket in (
                        (0, "revenue_share", mix_cells),
                        (2, "comp_sales_growth", comp_cells),
                    ):
                        tok = tokens[col_idx]
                        raw_str = tok[0].strip()
                        cleaned = (
                            raw_str.replace("%", "")
                            .replace(",", "")
                            .replace("\u2212", "-")
                            .replace("(", "-")
                            .replace(")", "")
                            .strip()
                        )
                        amount = Decimal(cleaned)
                        offset = sum(map(len, lines[:k]))
                        raw_span = (offset + tok.start(), offset + tok.end())
                        norm_span = map_raw_span_to_normalized(text, raw_span)
                        if norm_span is None:
                            continue
                        key = f"{rec.pdf_sha256}|{page}|{k}|{col_idx}|{current}|{metric_name}|{label}"
                        bucket.append(
                            FinancialCell(
                                cell_id="cell-" + sha256(key.encode()).hexdigest()[:20],
                                document_id=doc,
                                pdf_sha256=rec.pdf_sha256,
                                page_0based=page,
                                page_1based=page + 1,
                                table_title=header,
                                statement_family="segment_table",
                                row_label=f"{label} ({metric_name.replace('_', ' ')})",
                                canonical_metric=metric_name,
                                printed_value=raw_str,
                                decimal_value=amount,
                                currency="%",
                                scale="percent",
                                base_amount=amount,
                                fiscal_period=current,
                                dimension=label,
                                dimension_kind="product_category",
                                consolidation_basis="segment",
                                header_evidence=header,
                                row_index=k,
                                column_index=col_idx,
                                raw_span=raw_span,
                                normalized_span=norm_span,
                                raw_row_text=lines[k].strip(),
                                extraction_method="comparative_table_v1",
                            )
                        )
                if reconciled and len(comp_cells) >= 2:
                    # Check same or adjacent page for structured narrative driver of top comp category (WP4)
                    best_comp = max(comp_cells, key=lambda c: c.decimal_value)
                    driver_ev: StructuredNarrativeEvidence | None = None
                    drv_pat = re.compile(
                        rf"{re.escape(best_comp.dimension or '')}:\s*The\s+{re.escape(str(abs(best_comp.decimal_value)))}%\s+comparable sales (?:growth|decline) was driven primarily by [^.]+?\.",
                        re.I,
                    )
                    for adj in (page, page + 1):
                        raw_adj = index.pages.get(doc, adj)
                        if not raw_adj:
                            continue
                        norm_adj = canonical_fold(raw_adj)
                        m_drv = drv_pat.search(norm_adj)
                        if not m_drv:
                            continue
                        quote = m_drv.group(0).strip()
                        if norm_adj.count(quote) != 1:
                            continue
                        norm_span = (m_drv.start(), m_drv.end())
                        # Locate exact raw span on unnormalized page when possible
                        raw_pat = re.compile(r"\s+".join(re.escape(tok) for tok in quote.split()), re.I)
                        m_raw = raw_pat.search(raw_adj)
                        raw_span = (m_raw.start(), m_raw.end()) if m_raw else None
                        if raw_span is not None:
                            mapped = map_raw_span_to_normalized(raw_adj, raw_span)
                            if mapped is not None:
                                norm_span = mapped
                        driver_ev = StructuredNarrativeEvidence(
                            document_id=doc,
                            pdf_sha256=rec.pdf_sha256,
                            page_0based=adj,
                            page_1based=adj + 1,
                            raw_span=raw_span,
                            normalized_span=norm_span,
                            verbatim_quote=quote,
                            evidence_role="management_explanation",
                            fiscal_period=current,
                            entity_scope="domestic",
                            financial_basis="comparable_sales",
                        )
                        break
                    return comp_cells + mix_cells, driver_ev
    return [], None
