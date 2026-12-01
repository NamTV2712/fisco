"""Resolve issuer-defined FCF from a dated SEC earnings exhibit with an exact reconciliation."""
from __future__ import annotations

import re
from datetime import date
from decimal import Decimal
from urllib.parse import urlsplit

from lxml import html

from src.ingestion.sec_client import EdgarClientError
from src.ingestion.sec_corpus import discover_filings
from src.runtime.calc_tree import AddNode, LeafNode, SubtractNode, evaluate_calc_tree, operand_key_for
from src.runtime.dimensional_facts import verify_nongaap_reconciliation
from src.runtime.sec_fact_engine import format_kpi_value

_AMOUNT = r"\$\s*(\(?-?[\d,]+(?:\.\d+)?\)?)\s+million"
_FCF = re.compile(r"(?:generated|reported)\s+" + _AMOUNT + r"\s+of free cash flow\b[^.]*\.\s*"
                  r"Free cash flow includes net cash provided by operating activities of " + _AMOUNT
                  + r" adjusted for net investments in leases from integrated financing of " + _AMOUNT
                  + r" and net investments in property, plant, equipment and purchased intangible of " + _AMOUNT, re.I)
_QUARTERS = ("first", "second", "third", "fourth")


def reconcile_exhibit(raw, *, period, start, end, filing, url, digest, issuer, reporting_basis):
    if not period.quarter or not period.year or period.year_to_date:
        return None
    root = html.fromstring(raw)
    text = " ".join(" ".join(root.itertext()).split())
    q = _QUARTERS[int(period.quarter[1]) - 1]
    header = re.compile(rf"reports fiscal {period.year} {q} quarter results", re.I)
    if not header.search(text[:3500]):
        return None
    span = _FCF.search(text)
    if not span or not re.search(rf"in the {q} quarter", span[0], re.I):
        return None
    def amount(token):
        return Decimal(token.replace(",", "").replace("(", "-").replace(")", "")) * 1_000_000
    reported, ocf, lease, capex = map(amount, span.groups())
    rec = verify_nongaap_reconciliation(
        issuer_definition=span[0], gaap_metric_id="operating_cash_flow", gaap_value=ocf,
        nongaap_metric_label="Issuer-defined free cash flow", nongaap_value=reported,
        reconciliation_adjustments=(("net investment in leases", lease), ("capital investment", -capex)),
    )
    if not rec["verified"]:
        return None
    sources, leaves = [], []
    cik = str(issuer.cik).zfill(10)
    for n, (metric, value) in enumerate((("operating_cash_flow", ocf), ("lease_investment_adjustment", lease),
                                          ("capital_expenditures", capex)), 1):
        key = operand_key_for(filing_id=filing.accession_number, metric_id=metric, period_start=start, period_end=end)
        leaves.append(LeafNode(operand_key=key, metric_id=metric, fiscal_period=period.fiscal_period, period_start=start,
                               period_end=end, reporting_basis=reporting_basis, unit="USD", value=value, cik=cik,
                               accession=filing.accession_number, locator_type="earnings_exhibit_span"))
        sources.append({"id": f"ex_{n}", "citation": n, "cik": cik, "ticker": issuer.ticker, "company": issuer.title,
                        "metric_id": metric, "unit": "USD", "normalized_value": str(value), "start": start, "end": end,
                        "period": period.fiscal_period, "accession": filing.accession_number, "form": filing.form_type,
                        "filed": filing.filing_date, "url": url, "content_sha256": digest, "operand_key": key,
                        "section": "Earnings release", "quoted_span": span[0], "locator_type": "earnings_exhibit_span"})
    tree = SubtractNode(left=AddNode(left=leaves[0], right=leaves[1], unit="USD"), right=leaves[2], unit="USD")
    value = evaluate_calc_tree(tree)
    return {"cell_id": "issuer_fcf", "ticker": issuer.ticker, "cik": cik, "company": issuer.title,
            "issuer_query": issuer.ticker, "metric_id": "free_cash_flow", "fiscal_period": period.fiscal_period,
            "period_start": start, "period_end": end, "status": "verified", "reason": None,
            "value": str(value), "display_value": format_kpi_value("free_cash_flow", value, "USD"), "unit": "USD",
            "accounting_basis": "Non-GAAP", "reporting_scope": "consolidated", "derived": True,
            "formula_version": "issuer_fcf_lease_v1", "formula_variant": "issuer_ocf_plus_leases_minus_capex",
            "formula_expression": f"{ocf} + {lease} - {capex}", "definition_basis": "issuer_defined",
            "source_ids": [s["id"] for s in sources], "calc_tree": tree.to_dict(), "reconciliation": rec}, sources


def find_issuer_fcf(service, issuer, period, standard_cell, cutoff, reporting_basis):
    if standard_cell.get("unit") != "USD" or not period.quarter:
        return None
    payload, _, hist, _ = service._load_submissions(issuer.cik, force_revalidate=False, knowledge_as_of=cutoff)
    filings = discover_filings(payload, cik=issuer.cik, ticker=issuer.ticker, forms={"8-K", "8-K/A"},
                               historical_tables=hist, cutoff=cutoff)
    end = date.fromisoformat(standard_cell["period_end"])
    eligible = sorted((f for f in filings if "2.02" in f.items and
                       0 <= (date.fromisoformat(f.filing_date) - end).days <= 90),
                      key=lambda f: f.filing_date, reverse=reporting_basis != "as_originally_reported")
    for filing in eligible[:4]:
        if reporting_basis == "as_originally_reported" and filing.form_type.endswith("/A"):
            continue
        try:
            primary, _, _ = service._acquire_filing_document(filing)
            for anchor in html.fromstring(primary).xpath("//a[@href]"):
                path = anchor.get("href", "")
                if not re.fullmatch(r"[a-zA-Z0-9_.-]+\.html?", path) or not re.search(
                    r"99[._-]?1(?:\D|$)|press release|earnings release", path + " " + anchor.text_content(), re.I
                ):
                    continue
                data, record, url = service._acquire_filing_document(filing, document_name=urlsplit(path).path)
                result = reconcile_exhibit(data, period=period, start=standard_cell["period_start"], end=end.isoformat(),
                                           filing=filing, url=url, digest=record["sha256"], issuer=issuer,
                                           reporting_basis=reporting_basis)
                if result:
                    return result
        except (EdgarClientError, OSError, ValueError):
            continue
    return None
