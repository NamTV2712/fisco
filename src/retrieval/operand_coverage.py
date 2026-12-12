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
    "revenue": (r"(?:total )?(?:revenue[s]?|net sales)", "net sales total revenues income statement"),
    "cogs": (r"cost of (?:goods sold|sales|revenues?)", "cost of goods sold cost of sales"),
    "inventories": (r"inventor(?:y|ies)", "balance sheet inventories"),
    "accounts_receivable": (r"accounts? receivable(?:,? net)?", "balance sheet accounts receivable net"),
    "accounts_payable": (r"accounts? payable", "balance sheet accounts payable"),
    "operating_income": (r"operating (?:income|profit)|income from operations", "operating income statement"),
    "ebit": (r"ebit|earnings before interest and taxes", "EBIT earnings before interest taxes"),
    "ebitda": (r"ebitda", "EBITDA reconciliation"),
    "ebitdax": (r"ebitdax(?: \(non-gaap\))?", "EBITDAX reconciliation"),
    "gross_interest": (r"(?:gross )?interest expense|interest based on debt outstanding|interest incurred",
                       "gross interest expense debt outstanding note"),
    "net_interest": (r"net financing costs?|financing costs?,? net|net interest expense", "net financing costs note"),
    "current_assets": (r"total current assets", "balance sheet total current assets"),
    "current_liabilities": (r"total current liabilities", "balance sheet total current liabilities"),
    "cash_from_operations": (r"net cash (?:provided by|from) operating activities", "cash from operating activities"),
    "capex": (r"capital expenditures|purchases of property,? plant and equipment", "cash flows capital expenditures"),
    "net_income": (r"net (?:income|earnings)", "net income earnings statement"),
    "total_assets": (r"total assets", "balance sheet total assets"),
    "equity": (r"total (?:shareholders.? |stockholders.? )?equity", "balance sheet stockholders equity"),
    "total_debt": (r"total debt", "total debt short term long term borrowings"),
    "cash": (r"cash and cash equivalents", "balance sheet cash cash equivalents"),
    "dividends": (r"(?:cash )?dividends paid", "cash flows dividends paid"),
    "repurchases": (r"(?:repurchase|purchase)s? of (?:treasury|common) stock", "cash flows repurchases common stock"),
    "pretax_income": (r"income before (?:income )?taxes", "earnings income before income taxes"),
    "tax_expense": (r"(?:total )?income tax expense|provision for income taxes", "provision income tax expense"),
    "depreciation": (r"depreciation(?:,? depletion)? and amortization", "depreciation depletion and amortization"),
    "gross_profit": (r"gross profit", "gross profit statement"),
    "purchases": (r"(?:total )?purchases", "inventory purchases"),
    "credit_sales": (r"(?:net )?credit sales", "credit sales"),
}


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
        (r"return on assets|roa", ["net_income", "total_assets"]),
        (r"return on equity|roe", ["net_income", "equity"]),
        (r"debt.to.equity", ["total_debt", "equity"]),
        (r"net debt|enterprise value|ev\s*/", ["total_debt", "cash"]),
        (r"effective tax rate|etr", ["tax_expense", "pretax_income"]),
        (r"working capital", ["current_assets", "current_liabilities"]),
        (r"capital expenditures?|capex", ["capex"]),
        (r"net income|net profit|loi nhuan sau thue", ["net_income"]),
        (r"net sales|revenues?|doanh thu", ["revenue"]),
        (r"cash flow from operations|operating cash flow|cfo", ["cash_from_operations"]),
        (r"cash dividends? paid|dividends? paid", ["dividends"]),
        (r"(?:share|stock) (?:buybacks?|repurchases?)", ["repurchases"]),
        (r"depreciation and amortization|dd&a", ["depreciation"]),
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
    years = plan.required_years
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


def bindings(required, page: dict[str, Any]) -> frozenset[Requirement]:
    """Only count evidence visible to the reader, never a number elsewhere on the PDF page."""
    text = page["excerpt"]
    if not re.search(r"\bconsolidated\b", text[:600], re.I) or re.search(
        r"\b(?:segment|standalone|parent.only|regional)\b", text[:600], re.I
    ):
        return frozenset()
    view = RecoveryPage(page["document_id"], page["page_0based"], text, "", {})
    matched = set()
    for need in required:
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


def select_evidence(required, pages, limit):
    """Select unique physical pages by marginal operand coverage, preserving rank on ties."""
    unique = {}
    for p in pages:
        unique.setdefault((p["document_id"], p["page_0based"]), p)
    pool = [(p, bindings(required, p)) for p in unique.values()] if required else [(p, ()) for p in unique.values()]
    selected = []
    missing = set(required)
    while pool and len(selected) < limit:
        best = max(range(len(pool)), key=lambda i: len(missing.intersection(pool[i][1])))
        page, hits = pool.pop(best)
        selected.append(page)
        missing.difference_update(hits)
    return selected, tuple(req for req in required if req in missing)


def merge_followup(required, current, extra, limit):
    """Keep evidence covering a need, give fresh pages unused slots before unbound repeats."""
    kept, _ = select_evidence(required, current, limit)
    protected = []
    missing = set(required)
    for page in kept:
        covered = bindings(required, page) & missing
        if covered:
            protected.append(page)
            missing.difference_update(covered)
    improved, after = select_evidence(required, [*protected, *extra, *kept], limit)
    if len(after) >= len(missing):
        return list(current[:limit]), tuple(r for r in required if r in missing)
    return improved, after
