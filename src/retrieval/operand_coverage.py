"""Annual statement retrieval hints. Coverage never grants release or replaces the Ledger."""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any

from src.ingestion.vn_pdf_parser import strip_vietnamese_diacritics
from src.runtime.offline_recovery import RecoveryPage, _find_table_value_on_pages, plan_output_requirements


@dataclass(frozen=True)
class Requirement:
    metric: str
    year: str | None

    @property
    def key(self):
        return f"{self.metric}@{self.year or 'unresolved'}"

    @property
    def query(self):
        return " ".join(filter(None, ("consolidated", self.year, _ROWS[self.metric][1])))


# A search alias is broader than a binding pattern. Never treat these hints as facts.
_ROWS = {
    "revenue": (r"(?:total )?(?:net )?(?:operating )?(?:revenue[s]?|net sales|sales to customers)", "net sales total revenues sales to customers income statement"),
    "cogs": (r"cost of (?:goods sold|sales|revenues?|products sold)", "cost of goods sold cost of sales cost of products sold"),
    "inventories": (r"(?:merchandise )?inventor(?:y|ies)(?:,?\s*net)?", "balance sheet merchandise inventories"),
    "accounts_receivable": (r"(?:trade )?accounts? receivable(?: trade)?(?:,?\s*net)?|receivables,?\s*net", "balance sheet accounts receivable net"),
    "accounts_payable": (r"(?:trade )?(?:accounts? )?payables?", "balance sheet accounts payable trade payables"),
    "operating_income": (r"operating (?:income|profit)(?:\s*\(loss\))?|income from operations", "operating income statement"),
    "ebit": (r"ebit|earnings before interest and taxes", "EBIT earnings before interest taxes"),
    "ebitda": (r"ebitda", "EBITDA reconciliation"),
    "ebitdax": (r"ebitdax(?: \(non-gaap\))?", "EBITDAX reconciliation"),
    "gross_interest": (r"(?:gross )?interest expense|interest based on debt outstanding|interest incurred",
                       "gross interest expense debt outstanding note"),
    "net_interest": (r"net financing costs?|financing costs?,? net|net interest expense", "net financing costs note"),
    "current_assets": (r"total current assets", "balance sheet total current assets"),
    "current_liabilities": (r"total current liabilities", "balance sheet total current liabilities"),
    "cash_from_operations": (r"(?:net )?cash (?:flows? )?(?:provided by|from) (?:operating activities|operations)", "cash from operating activities"),
    "capex": (r"capital expenditures|(?:purchases|payments|additions) (?:of|for|to) property(?:,? plant)? and equipment", "cash flows capital expenditures property equipment"),
    "net_income": (r"(?:consolidated )?net (?:income|earnings)(?:\s+attributable to [^\n]+)?", "net income earnings statement attributable"),
    "total_assets": (r"total assets", "balance sheet total assets"),
    "equity": (r"total (?:shareholders.? |stockholders.? )?equity", "balance sheet stockholders equity"),
    "total_debt": (r"total debt", "total debt short term long term borrowings"),
    "cash": (r"cash and cash equivalents", "balance sheet cash cash equivalents"),
    "dividends": (r"(?:cash )?dividends(?: paid)?(?: to (?:shareholders|shareowners))?|payments? of dividends", "cash flows dividends paid"),
    "repurchases": (r"(?:repurchase|purchase)s? of (?:treasury|common) stock", "cash flows repurchases common stock"),
    "pretax_income": (r"(?:income|earnings) before (?:provision for )?(?:income )?taxes", "earnings income before income taxes"),
    "tax_expense": (r"(?:total )?income tax expense|provision for (?:income )?taxes", "provision income tax expense"),
    "depreciation": (r"depreciation(?:,? depletion)? and amortization", "depreciation depletion and amortization"),
    "gross_profit": (r"gross profit", "gross profit statement"),
    "purchases": (r"(?:total )?purchases", "inventory purchases"),
    "credit_sales": (r"(?:net )?credit sales", "credit sales"),
}


def passage_queries(question: str) -> tuple[str, ...]:
    """Bilingual disclosure cues for scoped follow-up. They never count as bound financial facts."""
    core = question.partition("Filing context:")[0].strip()
    q = strip_vietnamese_diacritics(core).casefold()
    cues = (
        (r"why|drove|drivers?|reasons?|due to|tai sao|nguyen nhan|vi sao", "management discussion results of operations drivers"),
        (r"acquisitions?|acquired|mergers?", "business combinations acquisition consideration purchase price"),
        (r"customer concentration|major customers?", "major customers concentration net sales receivables"),
        (r"discontinued operations?|spin[ -]?off|separation", "discontinued operations separation transaction proceeds"),
        (r"product categor(?:y|ies)|business segments?|reporting segments?", "segment information net revenues operating earnings"),
        (r"litigation|legal (?:issues|proceedings)|lawsuits?|tranh chap|kien tung", "legal proceedings contingencies"),
        (r"hedg\w+|derivatives?|phong ngua rui ro|phai sinh", "hedging derivative instruments market risk"),
        (r"risk[s]?|exposure|rui ro", "risk factors uncertainties"),
        (r"strategy|strategic|chien luoc", "business strategy management discussion"),
        (r"buybacks?|repurchases?|mua lai co phieu", "share repurchase authorization capital allocation"),
        (r"dividends?|co tuc", "dividends capital allocation policy"),
        (r"competition|competitive|canh tranh", "competition competitive conditions"),
        (r"regulat\w+|compliance|tuan thu", "regulation compliance impact"),
    )
    return tuple(f"{core[:100]} {cue}" for pattern, cue in cues if re.search(rf"\b(?:{pattern})\b", q))[:2]


def requirements(question: str) -> tuple[Requirement, ...]:
    core = question.split("Filing context:", 1)[0]
    plan = plan_output_requirements(core)
    q = strip_vietnamese_diacritics(core).casefold()
    if plan.scope_mode != "consolidated" or re.search(
        r"\b(?:q[1-4]|quarter\w*|quy|ytd|ttm|ltm|segment|standalone|parent.only|rieng le)\b", q
    ):
        return ()
    metrics = []
    if plan.is_ccc_query or "chu ky chuyen doi tien" in q:
        metrics.extend(["inventories", "accounts_receivable", "accounts_payable",
                        "credit_sales" if "credit sales" in q else "revenue", "cogs"])
        if "purchases" in q:
            metrics.append("purchases")
    if plan.is_interest_coverage_query or "kha nang thanh toan lai vay" in q:
        metrics.append(next((m for m in ("ebitdax", "ebitda", "ebit") if re.search(rf"\b{m}\b", q)),
                            "operating_income"))
        metrics.append("net_interest" if plan.interest_basis == "net_explicit" else "gross_interest")
    if re.search(r"\b(?:quick ratio|current ratio|thanh toan nhanh|thanh toan hien hanh)\b", q):
        metrics.extend(["current_assets", "current_liabilities"])
        if "quick" in q or "nhanh" in q:
            metrics.append("inventories")
    if re.search(r"\b(?:free cash flow|fcf|dong tien tu do)\b", q) and not re.search(
        r"\b(?:equity|firm|fcfe|fcff|adjusted|levered|unlevered|issuer.defined)\b", q
    ):
        metrics.extend(["cash_from_operations", "capex"])
    for margin, numerator in (("operating", "operating_income"), ("gross", "gross_profit"), ("net", "net_income")):
        if re.search(rf"\b{margin} (?:profit )?margin\b", q):
            metrics.extend([numerator, "revenue"])
    # Cross-statement requirements are hints, including only filing operands (never a market price).
    for pattern, fields in (
        (r"gross profit|loi nhuan gop", ["gross_profit"]),
        (r"operating income|operating profit|loi nhuan hoat dong", ["operating_income"]),
        (r"total assets|tong tai san", ["total_assets"]),
        (r"total debt|tong no vay", ["total_debt"]),
        (r"cash and cash equivalents|tien va (?:cac khoan )?tuong duong tien", ["cash"]),
        (r"inventories|inventory|hang ton kho", ["inventories"]),
        (r"accounts? receivable|phai thu khach hang", ["accounts_receivable"]),
        (r"accounts? payable|phai tra nguoi ban", ["accounts_payable"]),
        (r"cost of goods sold|cogs|gia von hang ban", ["cogs"]),
        (r"bien loi nhuan gop|gross profit (?:&|and) margin", ["gross_profit", "revenue"]),
        (r"bien loi nhuan rong", ["net_income", "revenue"]),
        (r"bien loi nhuan hoat dong", ["operating_income", "revenue"]),
        (r"return on assets|roa", ["net_income", "total_assets"]),
        (r"return on equity|roe", ["net_income", "equity"]),
        (r"debt.to.equity", ["total_debt", "equity"]),
        (r"net debt|enterprise value|ev\s*/", ["total_debt", "cash"]),
        (r"effective tax rate|etr", ["tax_expense", "pretax_income"]),
        (r"working capital", ["current_assets", "current_liabilities"]),
        (r"capital expenditures?|capex", ["capex"]),
        (r"net income|net profit|loi nhuan sau thue", ["net_income"]),
        (r"net sales|revenues?|doanh thu", ["revenue"]),
        (r"cash flow from operations|operating cash flow|cfo|dong tien (?:thuan )?tu hoat dong kinh doanh", ["cash_from_operations"]),
        (r"cash dividends? paid|dividends? paid|dividend payout amount|total dividend payout|co tuc da tra", ["dividends"]),
        (r"(?:share|stock) (?:buybacks?|repurchases?)", ["repurchases"]),
        (r"depreciation and amortization|dd&a", ["depreciation"]),
    ):
        if re.search(rf"\b(?:{pattern})\b", q):
            metrics.extend(fields)
    for pattern, fields in (
        (r"inventor(?:y|ies)", ("inventories",)),
        (r"liquidity profile|working capital ratio", ("current_assets", "current_liabilities")),
        (r"cash (?:and|&) cash equivalents", ("cash",)),
        (r"dividend payout ratio", ("dividends", "net_income")),
        (r"(?:depreciation and amortization|d&a)[^?]{0,80}(?:%|percent(?:age)?)\s+margin", ("depreciation", "revenue")),
        (r"cogs (?:% |percent )?margin", ("cogs", "revenue")),
        (r"gross margins?", ("gross_profit", "revenue")),
        (r"cash flows? from operating activities", ("cash_from_operations",)),
    ):
        if re.search(rf"\b(?:{pattern})\b", q):
            metrics.extend(fields)
    for acronym in ("ebit", "ebitda", "ebitdax"):
        if re.search(rf"\b{acronym}\b", q):
            metrics.append(acronym)
    if not metrics and plan.output_kind == "period_series":
        for metric in ("operating_income", "net_income", "revenue", "ebit", "ebitda", "ebitdax", "capex"):
            if re.search(rf"\b(?:{_ROWS[metric][0]})\b", q):
                metrics.append(metric)
    # Keep balance dates distinct from the income or cash-flow interval.
    normalized = re.sub(r"\bfy\s*['\u2019]?(\d{2})\b", r"FY20\1", q)
    years = plan_output_requirements(normalized).required_years
    annual = re.search(r"\bfy\s*(20\d{2})\b", normalized, re.I)
    if annual and re.search(r"\b(?:defined? as|defined? \w+(?: \w+){0,4} as|formula)\b", q):
        target = annual[1]
        prior = str(int(target) - 1)
        dates = set(re.findall(r"\b(?:fy\s*)?(20\d{2})\b", normalized, re.I))
        if dates <= {target, prior} and len(dates) <= 2:
            for pattern, flows, balances in (
                (r"inventory turnover", ("cogs",), ("inventories",)),
                (r"return on assets|roa", ("net_income",), ("total_assets",)),
                (r"return on equity|roe", ("net_income",), ("equity",)),
                (r"operating cash flow ratio", ("cash_from_operations",), ("current_liabilities",)),
                (r"working capital ratio|current ratio", (), ("current_assets", "current_liabilities")),
                (r"days payable outstanding|dpo", ("cogs",), ("accounts_payable",)),
            ):
                if not re.search(rf"\b(?:{pattern})\b", q):
                    continue
                items = [Requirement(m, target) for m in (*flows, *balances)]
                if re.search(r"\b(?:average|avg|opening)\b", q):
                    items.extend(Requirement(m, prior) for m in balances)
                if re.search(r"\bchange in inventor(?:y|ies)\b", q):
                    items.extend(Requirement("inventories", y) for y in (target, prior))
                return tuple(items)
    if re.search(r"\b(?:inventory turnover|days payable outstanding|dpo)\b", q):
        metrics.extend(["cogs", "inventories" if "inventory turnover" in q else "accounts_payable"])
    if "working capital ratio" in q:
        metrics.extend(["current_assets", "current_liabilities"])
    if re.search(r"\b(?:[2-8][ -]year average|annual average)\b", q) and len(years) == 2:
        first, last = sorted(map(int, years))
        if last - first < 8:
            years = tuple(str(y) for y in range(first, last + 1))
    if len(years) == 2 and re.search(r"\b(?:each year|annually|every year|tung nam|hang nam|range)\b", q):
        first, last = sorted(map(int, years))
        if last - first < 8:
            years = tuple(str(y) for y in range(first, last + 1))
    # An explicit filing context can suggest a search period, never authorize a claim.
    if not years and not re.search(r"\b(?:previous|prior|before|last|yoy|cagr|since)\b", q):
        context = question.partition("Filing context:")[2]
        hints = set(re.findall(r"\bFY\s*(20\d{2})\b", context, re.I))
        if len(hints) == 1:
            years = tuple(hints)
    if len(years) > 8:
        return ()
    result = []
    for metric in dict.fromkeys(metrics):
        for year in years or (None,):
            result.append(Requirement(metric, year))
            if year and plan.is_ccc_query and re.search(r"\b(?:average|avg|opening|binh quan)\b", q) and metric in {
                "inventories", "accounts_receivable", "accounts_payable"
            }:
                result.append(Requirement(metric, str(int(year)-1)))
    return tuple(dict.fromkeys(result))


_REQ_TO_CELL_METRICS: dict[str, tuple[str, ...]] = {
    "revenue": ("revenue",),
    "cogs": ("cost_of_revenue",),
    "inventories": ("net_inventory",),
    "accounts_receivable": ("current_net_accounts_receivable",),
    "accounts_payable": ("accounts_payable",),
    "operating_income": ("operating_income",),
    "current_assets": ("current_assets",),
    "current_liabilities": ("current_liabilities",),
    "cash_from_operations": ("operating_cash_flow",),
    "capex": ("capital_expenditures",),
    "net_income": ("net_income", "net_income_attributable"),
    "total_assets": ("total_assets",),
    "equity": ("stockholders_equity",),
    "cash": ("cash_and_equivalents",),
    "dividends": ("dividends",),
    "depreciation": ("depreciation_and_amortization",),
    "gross_profit": ("gross_profit",),
}


def bindings(required, page: dict[str, Any], *, cell_index: Any = None) -> frozenset[Requirement]:
    """Count evidence visible to the reader via verified FinancialCells first, then row-level fallback."""
    text = page["excerpt"]
    matched: set[Requirement] = set()

    # 1. Verified FinancialCell bindings on this exact physical page (ensuring value is visible in excerpt)
    if cell_index is not None and required:
        doc_id = page.get("document_id")
        pg_0 = page.get("page_0based")
        if isinstance(doc_id, str) and type(pg_0) is int:
            page_cells = [c for c in cell_index.cells_for_document(doc_id) if c.page_0based == pg_0]
            if page_cells:
                norm_excerpt = " ".join(text.split())
                for need in required:
                    target_metrics = _REQ_TO_CELL_METRICS.get(need.metric, (need.metric,))
                    want_period = f"FY{need.year}" if need.year else None
                    for cell in page_cells:
                        if cell.canonical_metric not in target_metrics:
                            continue
                        if want_period is not None and cell.fiscal_period != want_period:
                            continue
                        if cell.printed_value in text or cell.printed_value in norm_excerpt:
                            matched.add(need)
                            break

    remaining = [need for need in required if need not in matched]
    if not remaining:
        return frozenset(matched)
    if not re.search(r"\bconsolidated\b", text[:600], re.I) or re.search(
        r"\b(?:segment|standalone|parent.only|regional)\b", text[:600], re.I
    ):
        return frozenset(matched)
    view = RecoveryPage(page["document_id"], page["page_0based"], text, "", {})
    for need in remaining:
        if not need.year:
            continue
        if need.metric in {"current_assets", "current_liabilities", "total_assets", "equity", "cash"} and not re.search(
            r"balance sheets?|statements? of financial position", text[:600], re.I
        ):
            continue
        operand = _find_table_value_on_pages(
            [view], row_pattern=re.compile(rf"^(?:{_ROWS[need.metric][0]})$", re.I),
            target_year=need.year, label=need.metric,
        )
        if operand is not None:
            matched.add(need)
    return frozenset(matched)


def select_evidence(required, pages, limit, *, cell_index: Any = None):
    """Select unique physical pages by marginal operand coverage, preserving rank on ties."""
    unique = {}
    for p in pages:
        unique.setdefault((p["document_id"], p["page_0based"]), p)
    pool = [
        (p, bindings(required, p, cell_index=cell_index)) for p in unique.values()
    ] if required else [(p, frozenset()) for p in unique.values()]
    selected = []
    missing = set(required)
    while pool and len(selected) < limit:
        best = max(range(len(pool)), key=lambda i: len(missing.intersection(pool[i][1])))
        page, hits = pool.pop(best)
        selected.append(page)
        missing.difference_update(hits)
    return selected, tuple(req for req in required if req in missing)


def merge_followup(required, current, extra, limit, *, cell_index: Any = None):
    """Keep evidence covering a need, give fresh pages unused slots before unbound repeats."""
    kept, _ = select_evidence(required, current, limit, cell_index=cell_index)
    protected = []
    missing = set(required)
    for page in kept:
        covered = bindings(required, page, cell_index=cell_index) & missing
        if covered:
            protected.append(page)
            missing.difference_update(covered)
    improved, after = select_evidence(required, [*protected, *extra, *kept], limit, cell_index=cell_index)
    if not set(after).issubset(missing) or len(after) >= len(missing):
        return list(current[:limit]), tuple(r for r in required if r in missing)
    return improved, after


def statement_candidates(retriever, documents, needs):
    """Rank registered statement pages using verified FinancialCellIndex first, then label matching."""
    if not needs:
        return []
    ranked: dict[tuple[str, int], tuple[int, int, int]] = {}
    cell_index = getattr(retriever, "cell_index", None)
    if cell_index is not None:
        for doc_idx, doc in enumerate(documents):
            for cell in cell_index.cells_for_document(doc):
                key = (doc, cell.page_0based)
                prev_cells, prev_hits, prev_rank = ranked.get(key, (0, 0, -doc_idx))
                for need in needs:
                    target_metrics = _REQ_TO_CELL_METRICS.get(need.metric, (need.metric,))
                    want_period = f"FY{need.year}" if need.year else None
                    if cell.canonical_metric in target_metrics and (want_period is None or cell.fiscal_period == want_period):
                        prev_cells += 1
                        break
                if prev_cells:
                    ranked[key] = (prev_cells, prev_hits, -doc_idx)
    tables = getattr(getattr(retriever, "pdf_pages", None), "statements", {})
    terms = {n.metric: re.compile(rf"\b(?:{_ROWS[n.metric][0]})\b", re.I) for n in needs if n.metric in _ROWS}
    for doc_idx, doc in enumerate(documents):
        for pg, _ in tables.get(doc, ()):
            body = retriever.get_source_page(doc, pg) or ""
            hits = sum(bool(pattern.search(body)) for pattern in terms.values())
            if hits:
                years = sum(y in body for y in {n.year for n in needs if n.year})
                prev = ranked.get((doc, pg), (0, 0, -doc_idx))
                ranked[(doc, pg)] = (prev[0], max(prev[1], hits + years), -doc_idx)
    return sorted(ranked, key=ranked.get, reverse=True)[:24]


def row_context(raw, needs, limit, fallback):
    """Retain the original title, column header and complete matched row windows on long pages (never clip mid-row)."""
    if not needs or len(raw) <= limit or limit < 1200:
        return fallback
    lines = raw.splitlines(keepends=True)
    patterns = [re.compile(rf"\b(?:{_ROWS[m][0]})\b", re.I) for m in dict.fromkeys(n.metric for n in needs) if m in _ROWS]
    if not patterns:
        return fallback
    hits = [i for i, line in enumerate(lines) if re.search(r"\d", line) and any(p.search(line) for p in patterns)]
    if not hits:
        return fallback
    # Preserve full table header (title, unit declaration, column headers) up to first 1100 chars
    head_limit = min(1100, limit // 3)
    head = raw[:head_limit].rsplit("\n", 1)[0]
    if "\n" not in head or not re.search(r"\b20\d{2}\b", head):
        head = "".join(lines[:min(12, len(lines))])
    if not re.search(r"\b20\d{2}\b", head):
        return fallback
    result = head
    end = len(head.splitlines())
    for i in hits:
        if i < end:
            continue
        start = max(end, i - 1)
        block = "".join(lines[start:i + 2])
        # Never drop a matched row just because neighboring context was slightly tight; try exact row first
        if len(result) + len(block) + 7 > limit:
            block = lines[i]
            if len(result) + len(block) + 7 > limit:
                continue
        result += "\n[...]\n" + block
        end = i + 2
    return result if len(result) > len(head) else fallback
