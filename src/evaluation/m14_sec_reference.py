"""Resolve originally filed quarterly USD references directly from SEC JSON."""

from __future__ import annotations

import json
import re
from collections import defaultdict
from dataclasses import dataclass
from datetime import date, timedelta
from decimal import Decimal, InvalidOperation, localcontext
from typing import Any

from src.ingestion.sec_client import SECEdgarClient, assert_issuer_not_reserved
from src.ingestion.sec_corpus import MAX_ARCHIVE_BYTES, MAX_METADATA_BYTES, SourceCache


# Each tag must represent the same consolidated line item. Conflicting values are unresolved.
TAGS = {
    "revenue": ("RevenueFromContractWithCustomerExcludingAssessedTax", "SalesRevenueNet", "Revenues", "OperatingRevenue"),
    "cost_of_revenue": ("CostOfRevenue", "CostOfGoodsAndServicesSold", "CostOfGoodsSold", "CostOfServices"),
    "gross_profit": ("GrossProfit",),
    "operating_income": ("OperatingIncomeLoss",),
    "operating_cash_flow": ("NetCashProvidedByUsedInOperatingActivities",),
    "total_assets": ("Assets",),
}
QUARTER = re.compile(r"Q([1-4]) FY(\d{4})\Z")
REGULAR_FORMS = frozenset({"10-Q", "10-K"})


@dataclass(frozen=True)
class Filing:
    accession: str
    filed: str
    end: str
    form: str
    url: str


@dataclass(frozen=True)
class Operand:
    metric: str
    tag: str
    value: Decimal
    start: str | None
    filing: Filing

    def to_dict(self) -> dict[str, Any]:
        return {
            "metric_id": self.metric, "tag": self.tag, "value": str(self.value), "unit": "USD",
            "start": self.start, "end": self.filing.end, "accession": self.filing.accession,
            "filed": self.filing.filed, "filing_url": self.filing.url,
        }


@dataclass(frozen=True)
class Reference:
    value: Decimal
    unit: str
    start: str | None
    end: str
    operands: tuple[Operand, ...]

    def to_dict(self) -> dict[str, Any]:
        return {
            "value": str(self.value), "unit": self.unit, "start": self.start, "end": self.end,
            "operands": [operand.to_dict() for operand in self.operands],
        }


class ReferenceUnavailable(ValueError):
    """The reference could not establish a unique value in this reporting scope."""


class SecReference:
    def __init__(self, source_cache: SourceCache, cik: str):
        assert_issuer_not_reserved(cik=cik)
        self.cik = f"{int(cik):010d}"
        self.source_cache = source_cache
        self.document_digests: dict[str, str] = {}
        self.companyfacts_url = SECEdgarClient.COMPANY_FACTS_URL_TEMPLATE.format(cik=self.cik)
        submissions_url = SECEdgarClient.SUBMISSIONS_URL_TEMPLATE.format(cik=self.cik)
        facts, facts_record = source_cache.source(self.companyfacts_url, MAX_METADATA_BYTES)
        submissions, filings_record = source_cache.source(submissions_url, MAX_METADATA_BYTES)
        self.provenance: dict[str, Any] = {
            "companyfacts_url": self.companyfacts_url, "companyfacts_sha256": facts_record["sha256"],
            "submissions_url": submissions_url, "submissions_sha256": filings_record["sha256"],
        }
        company = json.loads(facts.read_bytes(), parse_float=Decimal)
        metadata = json.loads(submissions.read_bytes())
        if int(company["cik"]) != int(self.cik) or int(metadata["cik"]) != int(self.cik):
            raise ValueError("SEC metadata returned a different issuer.")
        self.filings: dict[str, Filing] = {}
        filing_tables = [metadata["filings"]["recent"]]
        historical_sources = {}
        for archive in metadata["filings"].get("files", ()):
            name = archive["name"]
            if archive["filingTo"] < "2022-01-01" or not re.fullmatch(rf"CIK{self.cik}-submissions-\d+\.json", name):
                continue
            url = SECEdgarClient.SUBMISSIONS_HISTORY_URL_TEMPLATE.format(name=name)
            try:
                path, receipt = source_cache.source(url, MAX_METADATA_BYTES)
            except FileNotFoundError:
                continue
            filing_tables.append(json.loads(path.read_bytes()))
            historical_sources[url] = receipt["sha256"]
        if historical_sources:
            self.provenance["historical_submissions_sha256"] = historical_sources
        for table in filing_tables:
            rows = zip(*(table[key] for key in ("accessionNumber", "filingDate", "reportDate", "form", "primaryDocument")), strict=True)
            for acc, filed, end, form, document in rows:
                if form not in REGULAR_FORMS or not end or not re.fullmatch(r"[0-9A-Za-z_.-]+\.html?", document or ""):
                    continue
                if not re.fullmatch(r"\d{10}-\d{2}-\d{6}", acc):
                    raise ValueError("Unexpected SEC accession format.")
                url = f"https://www.sec.gov/Archives/edgar/data/{int(self.cik)}/{acc.replace('-', '')}/{document}"
                self.filings[acc] = Filing(acc, filed, end, form, url)

        foci: dict[str, set[tuple[int, str]]] = defaultdict(set)
        self.values: dict[tuple[str, str, str | None, str], list[Operand]] = defaultdict(list)
        gaap = company["facts"]["us-gaap"]
        for metric, tags in TAGS.items():
            for tag in tags:
                for row in gaap.get(tag, {}).get("units", {}).get("USD", []):
                    filing = self.filings.get(row.get("accn"))
                    if filing is None or row.get("form") != filing.form or row.get("filed") != filing.filed:
                        continue
                    end = row["end"]
                    start = row.get("start")
                    self.values[(metric, filing.accession, start, end)].append(
                        Operand(metric, tag, Decimal(str(row["val"])), start, filing),
                    )
                    if end == filing.end and isinstance(row.get("fy"), int) and row.get("fp"):
                        foci[filing.accession].add((row["fy"], row["fp"]))

        self.periods: dict[tuple[int, int], list[Filing]] = defaultdict(list)
        for accession, labels in foci.items():
            if len(labels) != 1:
                continue
            year, focus = next(iter(labels))
            filing = self.filings[accession]
            if focus == "FY" and filing.form == "10-K":
                self.periods[(year, 4)].append(filing)
            if focus in {"Q1", "Q2", "Q3"} and filing.form == "10-Q":
                self.periods[(year, int(focus[1]))].append(filing)

    def filing(self, year: int, quarter: int, cutoff: str) -> Filing:
        options = [filing for filing in self.periods[(year, quarter)] if filing.filed <= cutoff]
        if not options or len({filing.end for filing in options}) != 1:
            raise ReferenceUnavailable("fiscal_period_missing_or_conflicting")
        return min(options, key=lambda filing: (filing.filed, filing.accession))

    @staticmethod
    def _next_day(day: str) -> str:
        return (date.fromisoformat(day) + timedelta(days=1)).isoformat()

    def _period_start(self, year: int, quarter: int, cutoff: str) -> str:
        prior_year, prior_quarter = (year - 1, 4) if quarter == 1 else (year, quarter - 1)
        return self._next_day(self.filing(prior_year, prior_quarter, cutoff).end)

    def _fact(self, metric: str, filing: Filing, start: str | None) -> Operand:
        matches = self.values.get((metric, filing.accession, start, filing.end), ())
        if not matches:
            raise ReferenceUnavailable(f"{metric}_unavailable_for_exact_interval")
        if len({operand.value for operand in matches}) != 1:
            raise ReferenceUnavailable(f"{metric}_conflicting_consolidated_facts")
        return matches[0]

    def _amount(self, metric: str, year: int, quarter: int, cutoff: str) -> Reference:
        filing = self.filing(year, quarter, cutoff)
        start = None if metric == "total_assets" else self._period_start(year, quarter, cutoff)
        try:
            direct = self._fact(metric, filing, start)
        except ReferenceUnavailable as exc:
            if start is None or quarter == 1 or "conflicting" in str(exc):
                raise
            year_start = self._period_start(year, 1, cutoff)
            current_ytd = self._fact(metric, filing, year_start)
            previous_ytd = self._fact(metric, self.filing(year, quarter - 1, cutoff), year_start)
            return Reference(current_ytd.value - previous_ytd.value, "USD", start, filing.end, (current_ytd, previous_ytd))
        return Reference(direct.value, "USD", start, filing.end, (direct,))

    def quarter(self, metric: str, period: str, cutoff: str) -> Reference:
        match = QUARTER.fullmatch(period)
        if match is None:
            raise ValueError(f"Expected an explicit quarter: {period}")
        quarter, year = map(int, match.groups())
        if metric in TAGS:
            return self._amount(metric, year, quarter, cutoff)
        if metric not in {"gross_margin", "operating_margin", "yoy_revenue_growth"}:
            raise ValueError(f"Unsupported reference metric: {metric}")
        revenue = self._amount("revenue", year, quarter, cutoff)
        if metric == "yoy_revenue_growth":
            prior = self._amount("revenue", year - 1, quarter, cutoff)
            numerator, denominator, other = revenue.value - prior.value, prior.value, prior
        else:
            other = self._amount("cost_of_revenue" if metric == "gross_margin" else "operating_income", year, quarter, cutoff)
            numerator = revenue.value - other.value if metric == "gross_margin" else other.value
            denominator = revenue.value
        if denominator == 0:
            raise ReferenceUnavailable("zero_denominator")
        with localcontext(prec=40):
            value = numerator / denominator
        return Reference(value, "percent", revenue.start, revenue.end, revenue.operands + other.operands)

    def document_digest(self, accession: str) -> str:
        if accession not in self.document_digests:
            filing = self.filings[accession]
            _, record = self.source_cache.source(filing.url, MAX_ARCHIVE_BYTES)
            self.document_digests[accession] = record["sha256"]
        return self.document_digests[accession]

    def supports_source(self, source: dict[str, Any], cutoff: str) -> bool:
        """Check the claimed raw fact and the primary filing digest, including the filing date."""
        accession = source.get("accession")
        filing = self.filings.get(accession)
        if not filing or filing.filed > cutoff or source.get("filed") != filing.filed:
            return False
        if source.get("url") != filing.url or source.get("cik") != self.cik or source.get("unit") != "USD":
            return False
        if source.get("locator_type") not in {"html_table_cell", "xbrl_fact"}:
            return False
        try:
            value = Decimal(str(source.get("normalized_value")))
            if source.get("content_sha256") != self.document_digest(accession):
                return False
        except (InvalidOperation, FileNotFoundError):
            return False
        key = (source.get("metric_id"), accession, source.get("start"), source.get("end"))
        return any(operand.value == value and operand.tag == source.get("tag") for operand in self.values.get(key, ()))


def matches_value(against: Reference, prediction: dict[str, Any]) -> bool:
    if (
        prediction.get("unit") != against.unit or prediction.get("period_end") != against.end
        or prediction.get("period_start") != against.start
    ):
        return False
    try:
        difference = abs(Decimal(str(prediction["value"])) - against.value)
        tolerance = Decimal("0.000000000001") if against.unit == "percent" else Decimal(0)
        return difference.is_finite() and difference <= tolerance
    except (InvalidOperation, KeyError):
        return False
