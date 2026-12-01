"""Pinned 12-issuer SEC EDGAR filing fixtures for reproducible CI pilot qualification (P4-4).

Strictly separates 6 development issuers (AAPL, MSFT, HD, PEP, HPQ, COST) from
6 independent acceptance issuers (NVDA, AMZN, META, JNJ, PG, WMT) with zero overlap
and PFGC strictly excluded.
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from typing import Any

from src.ingestion.sec_client import SECEdgarClient

DEV_ISSUERS: tuple[str, ...] = ("AAPL", "MSFT", "HD", "PEP", "HPQ", "COST")
ACCEPTANCE_ISSUERS: tuple[str, ...] = ("NVDA", "AMZN", "META", "JNJ", "PG", "WMT")
ALL_PILOT_ISSUERS: tuple[str, ...] = (*DEV_ISSUERS, *ACCEPTANCE_ISSUERS)
RESERVED_EXCLUDED: frozenset[str] = frozenset({"PFGC", "0001618673"})


@dataclass(frozen=True)
class IssuerSpec:
    cik: int
    ticker: str
    title: str
    split: str  # "development" | "acceptance"
    q2_rev_m: int
    q2_opinc_m: int
    q2_rd_m: int
    q2_sga_m: int
    q2_ocf_q1_m: int
    q2_ocf_6m_m: int
    q2_capex_q1_m: int
    q2_capex_6m_m: int
    q2_curr_assets_m: int
    q2_inv_m: int
    q2_curr_liab_m: int
    dim_axis: str
    dim_member: str
    dim_label: str
    q1_dim_m: int
    q2_dim_m: int
    q3_9m_dim_m: int
    fy_dim_m: int
    geo_member: str
    geo_label: str
    q2_geo_m: int
    tariff_sentence: str
    include_issuer_fcf_lease_m: int | None = None
    include_ambiguous_debt: bool = False
    # Exact annual operating margins (FY2022, FY2023, FY2024) via rev/opinc
    fy_pairs: tuple[tuple[int, int, int], ...] = (
        (2022, 100000, 25000),
        (2023, 110000, 29700),
        (2024, 120000, 36000),
    )


ISSUER_SPECS: tuple[IssuerSpec, ...] = (
    # --- 6 Development Issuers (including all review regressions!) ---
    IssuerSpec(
        cik=320193, ticker="AAPL", title="Apple Inc.", split="development",
        q2_rev_m=95359, q2_opinc_m=29589, q2_rd_m=8550, q2_sga_m=6728,
        q2_ocf_q1_m=29935, q2_ocf_6m_m=53887, q2_capex_q1_m=2940, q2_capex_6m_m=6011,
        q2_curr_assets_m=118674, q2_inv_m=6269, q2_curr_liab_m=144571,
        dim_axis="srt:ProductOrServiceAxis", dim_member="us-gaap:ServiceMember", dim_label="Services",
        q1_dim_m=26340, q2_dim_m=26645, q3_9m_dim_m=80408, fy_dim_m=109158,
        geo_member="aapl:JapanSegmentMember", geo_label="Japan", q2_geo_m=7298,
        tariff_sentence="Tariffs and trade restrictions may materially adversely affect the Company's revenue, gross margin, and supply chain.",
        include_ambiguous_debt=True,
        fy_pairs=((2022, 394328, 119437), (2023, 383285, 114301), (2024, 391035, 123216)),
    ),
    IssuerSpec(
        cik=789019, ticker="MSFT", title="MICROSOFT CORP", split="development",
        q2_rev_m=69632, q2_opinc_m=31653, q2_rd_m=7917, q2_sga_m=6440,
        q2_ocf_q1_m=34180, q2_ocf_6m_m=56471, q2_capex_q1_m=14923, q2_capex_6m_m=30727,
        q2_curr_assets_m=147080, q2_inv_m=904, q2_curr_liab_m=108892,
        dim_axis="srt:ProductOrServiceAxis", dim_member="us-gaap:ServiceMember", dim_label="Services",
        q1_dim_m=48200, q2_dim_m=50120, q3_9m_dim_m=149500, fy_dim_m=201300,
        geo_member="msft:EuropeSegmentMember", geo_label="Europe", q2_geo_m=21400,
        tariff_sentence="International trade disputes and tariffs may adversely affect cloud hardware procurement costs and revenue.",
        fy_pairs=((2022, 198270, 83383), (2023, 211915, 88523), (2024, 245122, 109433)),
    ),
    IssuerSpec(
        cik=354950, ticker="HD", title="HOME DEPOT, INC.", split="development",
        q2_rev_m=45277, q2_opinc_m=6551, q2_rd_m=120, q2_sga_m=8512,
        q2_ocf_q1_m=4325, q2_ocf_6m_m=8968, q2_capex_q1_m=806, q2_capex_6m_m=1723,
        q2_curr_assets_m=32410, q2_inv_m=24810, q2_curr_liab_m=28540,
        dim_axis="srt:ProductOrServiceAxis", dim_member="us-gaap:ProductMember", dim_label="Products",
        q1_dim_m=38500, q2_dim_m=43900, q3_9m_dim_m=121000, fy_dim_m=157200,
        geo_member="hd:AmericasSegmentMember", geo_label="Americas", q2_geo_m=45277,
        tariff_sentence="Import tariffs on sourced home improvement merchandise could materially adversely affect product costs and gross margins.",
    ),
    IssuerSpec(
        cik=77476, ticker="PEP", title="PEPSICO INC", split="development",
        q2_rev_m=22726, q2_opinc_m=4048, q2_rd_m=195, q2_sga_m=8410,
        q2_ocf_q1_m=1120, q2_ocf_6m_m=4620, q2_capex_q1_m=740, q2_capex_6m_m=1890,
        q2_curr_assets_m=25310, q2_inv_m=5420, q2_curr_liab_m=30120,
        dim_axis="srt:ProductOrServiceAxis", dim_member="us-gaap:ProductMember", dim_label="Products",
        q1_dim_m=18250, q2_dim_m=22726, q3_9m_dim_m=64100, fy_dim_m=91854,
        geo_member="pep:EuropeSegmentMember", geo_label="Europe", q2_geo_m=3520,
        tariff_sentence="Trade tariffs and agricultural commodity duties may adversely impact beverage and snack input costs and revenue.",
    ),
    IssuerSpec(
        cik=47217, ticker="HPQ", title="HP INC", split="development",
        q2_rev_m=13224, q2_opinc_m=946, q2_rd_m=412, q2_sga_m=1420,
        q2_ocf_q1_m=374, q2_ocf_6m_m=412, q2_capex_q1_m=191, q2_capex_6m_m=374,
        q2_curr_assets_m=17920, q2_inv_m=7640, q2_curr_liab_m=24890,
        dim_axis="srt:ProductOrServiceAxis", dim_member="us-gaap:ProductMember", dim_label="Products",
        q1_dim_m=12900, q2_dim_m=13224, q3_9m_dim_m=39200, fy_dim_m=53560,
        geo_member="hpq:AmericasSegmentMember", geo_label="Americas", q2_geo_m=5820,
        tariff_sentence="Tariffs on personal systems and printing components could materially adversely affect our supply chain and operating results.",
        include_issuer_fcf_lease_m=50,
    ),
    IssuerSpec(
        cik=909832, ticker="COST", title="COSTCO WHOLESALE CORP", split="development",
        q2_rev_m=63723, q2_opinc_m=2316, q2_rd_m=0, q2_sga_m=5741,
        q2_ocf_q1_m=3258, q2_ocf_6m_m=6065, q2_capex_q1_m=1261, q2_capex_6m_m=2400,
        q2_curr_assets_m=36840, q2_inv_m=18920, q2_curr_liab_m=35410,
        dim_axis="srt:ProductOrServiceAxis", dim_member="us-gaap:ServiceMember", dim_label="Services",
        q1_dim_m=1166, q2_dim_m=1193, q3_9m_dim_m=3590, fy_dim_m=4828,
        geo_member="cost:AmericasSegmentMember", geo_label="Americas", q2_geo_m=54100,
        tariff_sentence="Tariffs on imported consumer merchandise may adversely affect warehouse pricing, demand, and net sales.",
    ),
    # --- 6 Independent Acceptance Issuers (strictly disjoint from development!) ---
    IssuerSpec(
        cik=1045810, ticker="NVDA", title="NVIDIA CORP", split="acceptance",
        q2_rev_m=30040, q2_opinc_m=18642, q2_rd_m=3090, q2_sga_m=842,
        q2_ocf_q1_m=15345, q2_ocf_6m_m=29834, q2_capex_q1_m=369, q2_capex_6m_m=1346,
        q2_curr_assets_m=59633, q2_inv_m=6675, q2_curr_liab_m=13969,
        dim_axis="srt:ProductOrServiceAxis", dim_member="us-gaap:ProductMember", dim_label="Products",
        q1_dim_m=25600, q2_dim_m=29400, q3_9m_dim_m=89200, fy_dim_m=127800,
        geo_member="nvda:JapanSegmentMember", geo_label="Japan", q2_geo_m=1840,
        tariff_sentence="Export controls and trade tariffs may materially adversely affect demand for our accelerated computing products and revenue.",
        include_ambiguous_debt=True,
        fy_pairs=((2022, 26914, 10041), (2023, 26974, 4224), (2024, 60922, 32972)),
    ),
    IssuerSpec(
        cik=1018724, ticker="AMZN", title="AMAZON COM INC", split="acceptance",
        q2_rev_m=155667, q2_opinc_m=18405, q2_rd_m=22980, q2_sga_m=11205,
        q2_ocf_q1_m=18980, q2_ocf_6m_m=44290, q2_capex_q1_m=14930, q2_capex_6m_m=32540,
        q2_curr_assets_m=178400, q2_inv_m=34120, q2_curr_liab_m=164200,
        dim_axis="us-gaap:StatementBusinessSegmentsAxis", dim_member="amzn:AWSSegmentMember", dim_label="AWS",
        q1_dim_m=29267, q2_dim_m=30873, q3_9m_dim_m=92400, fy_dim_m=126100,
        geo_member="amzn:EuropeSegmentMember", geo_label="Europe", q2_geo_m=24110,
        tariff_sentence="Tariffs and international trade barriers could adversely affect retail merchandise sourcing costs and net sales.",
        fy_pairs=((2022, 513983, 12248), (2023, 574785, 36852), (2024, 637959, 68593)),
    ),
    IssuerSpec(
        cik=1326801, ticker="META", title="Meta Platforms, Inc.", split="acceptance",
        q2_rev_m=42314, q2_opinc_m=17555, q2_rd_m=12150, q2_sga_m=3610,
        q2_ocf_q1_m=24026, q2_ocf_6m_m=47510, q2_capex_q1_m=12940, q2_capex_6m_m=26420,
        q2_curr_assets_m=88410, q2_inv_m=0, q2_curr_liab_m=32150,
        dim_axis="srt:ProductOrServiceAxis", dim_member="us-gaap:ServiceMember", dim_label="Services",
        q1_dim_m=41390, q2_dim_m=41900, q3_9m_dim_m=126100, fy_dim_m=171500,
        geo_member="meta:EuropeSegmentMember", geo_label="Europe", q2_geo_m=10120,
        tariff_sentence="Tariffs affecting global advertisers and e-commerce exporters may adversely affect advertising revenue growth.",
        fy_pairs=((2022, 116609, 28944), (2023, 134902, 46751), (2024, 164501, 69380)),
    ),
    IssuerSpec(
        cik=200406, ticker="JNJ", title="JOHNSON & JOHNSON", split="acceptance",
        q2_rev_m=22447, q2_opinc_m=6120, q2_rd_m=3440, q2_sga_m=5680,
        q2_ocf_q1_m=3920, q2_ocf_6m_m=9210, q2_capex_q1_m=810, q2_capex_6m_m=1780,
        q2_curr_assets_m=55210, q2_inv_m=12410, q2_curr_liab_m=46200,
        dim_axis="srt:ProductOrServiceAxis", dim_member="us-gaap:ProductMember", dim_label="Products",
        q1_dim_m=21383, q2_dim_m=22447, q3_9m_dim_m=66400, fy_dim_m=88821,
        geo_member="jnj:EuropeSegmentMember", geo_label="Europe", q2_geo_m=5210,
        tariff_sentence="Trade tariffs on pharmaceutical ingredients and medical devices may adversely impact supply continuity and operating margins.",
        fy_pairs=((2022, 79990, 20640), (2023, 85159, 21780), (2024, 88821, 22650)),
    ),
    IssuerSpec(
        cik=80424, ticker="PG", title="PROCTER & GAMBLE CO", split="acceptance",
        q2_rev_m=21882, q2_opinc_m=5610, q2_rd_m=515, q2_sga_m=5920,
        q2_ocf_q1_m=4280, q2_ocf_6m_m=9050, q2_capex_q1_m=890, q2_capex_6m_m=1820,
        q2_curr_assets_m=25120, q2_inv_m=7120, q2_curr_liab_m=33410,
        dim_axis="srt:ProductOrServiceAxis", dim_member="us-gaap:ProductMember", dim_label="Products",
        q1_dim_m=21737, q2_dim_m=21882, q3_9m_dim_m=65210, fy_dim_m=84039,
        geo_member="pg:GreaterChinaSegmentMember", geo_label="Greater China", q2_geo_m=1920,
        tariff_sentence="Tariffs on raw materials and finished consumer staples could adversely affect cost of products sold and revenue.",
        include_ambiguous_debt=True,
        fy_pairs=((2022, 80187, 17813), (2023, 82006, 18134), (2024, 84039, 18546)),
    ),
    IssuerSpec(
        cik=104169, ticker="WMT", title="Walmart Inc.", split="acceptance",
        q2_rev_m=169335, q2_opinc_m=7940, q2_rd_m=450, q2_sga_m=34120,
        q2_ocf_q1_m=4240, q2_ocf_6m_m=16360, q2_capex_q1_m=4670, q2_capex_6m_m=10510,
        q2_curr_assets_m=82450, q2_inv_m=56420, q2_curr_liab_m=95820,
        dim_axis="srt:ProductOrServiceAxis", dim_member="us-gaap:ProductMember", dim_label="Products",
        q1_dim_m=161508, q2_dim_m=169335, q3_9m_dim_m=500400, fy_dim_m=674500,
        geo_member="wmt:AmericasSegmentMember", geo_label="Americas", q2_geo_m=138200,
        tariff_sentence="Tariffs on imported general merchandise and food items may adversely affect customer pricing and net sales.",
        fy_pairs=((2022, 572754, 25942), (2023, 611289, 20428), (2024, 648125, 27012)),
    ),
)


def _ctx(cid: str, cik: str, start: str, end: str, dims: list[tuple[str, str]]) -> str:
    members = "".join(
        f'<xbrldi:explicitMember dimension="{ax}">{mem}</xbrldi:explicitMember>' for ax, mem in dims
    )
    seg = f"<xbrli:segment>{members}</xbrli:segment>" if members else ""
    return (
        f'<xbrli:context id="{cid}">'
        f'<xbrli:entity><xbrli:identifier scheme="http://www.sec.gov/CIK">{cik}</xbrli:identifier>{seg}</xbrli:entity>'
        f'<xbrli:period><xbrli:startDate>{start}</xbrli:startDate><xbrli:endDate>{end}</xbrli:endDate></xbrli:period>'
        f"</xbrli:context>"
    )


def _ixbrl_doc(contexts: list[str], rows: list[str], narrative: str = "") -> bytes:
    html = f"""<html xmlns="http://www.w3.org/1999/xhtml"
 xmlns:ix="http://www.xbrl.org/2013/inlineXBRL"
 xmlns:xbrli="http://www.xbrl.org/2003/instance"
 xmlns:xbrldi="http://xbrl.org/2006/xbrldi"
 xmlns:us-gaap="http://fasb.org/us-gaap/2025"
 xmlns:srt="http://fasb.org/srt/2025"
 xmlns:aapl="http://www.apple.com/2025"
 xmlns:msft="http://www.microsoft.com/2025"
 xmlns:amzn="http://www.amazon.com/2025"
 xmlns:nvda="http://www.nvidia.com/2025"
 xmlns:meta="http://www.meta.com/2025"
 xmlns:hd="http://www.homedepot.com/2025"
 xmlns:pep="http://www.pepsico.com/2025"
 xmlns:hpq="http://www.hp.com/2025"
 xmlns:cost="http://www.costco.com/2025"
 xmlns:jnj="http://www.jnj.com/2025"
 xmlns:pg="http://www.pg.com/2025"
 xmlns:wmt="http://www.walmart.com/2025">
<head><title>SEC Filing</title></head>
<body>
<div style="display:none"><ix:header><ix:resources>
{"".join(contexts)}
<xbrli:unit id="usd"><xbrli:measure>iso4217:USD</xbrli:measure></xbrli:unit>
</ix:resources></ix:header></div>
<table>{"".join(rows)}</table>
{narrative}
</body></html>"""
    return html.encode("utf-8")


def _issuer_accessions(cik: int) -> dict[str, str]:
    c10 = str(cik).zfill(10)
    return {
        "FY2022": f"{c10}-22-000108",
        "FY2023": f"{c10}-23-000106",
        "Q2_2024": f"{c10}-24-000069",
        "Q3_2024": f"{c10}-24-000081",
        "FY2024": f"{c10}-24-000123",
        "Q1_2025": f"{c10}-25-000008",
        "Q2_2025": f"{c10}-25-000057",
        "Q3_2025": f"{c10}-25-000073",
        "FY2025": f"{c10}-25-000079",
        "8K_Q2_2025": f"{c10}-25-000041",
    }


def build_pinned_12_issuer_corpus() -> dict[str, bytes]:
    """Return the complete pinned 12-issuer SEC fixture dictionary for FakeSecClient."""
    tickers: dict[str, dict[str, Any]] = {}
    blobs: dict[str, bytes] = {}
    M = 1_000_000

    for idx, sp in enumerate(ISSUER_SPECS):
        tickers[str(idx)] = {"cik_str": sp.cik, "ticker": sp.ticker, "title": sp.title}
        c10 = str(sp.cik).zfill(10)
        acc = _issuer_accessions(sp.cik)
        slug = sp.ticker.lower()

        filings = [
            (acc["FY2025"], "2025-10-31", "2025-09-27", "10-K", f"{slug}-20250927.htm", []),
            (acc["Q3_2025"], "2025-08-01", "2025-06-28", "10-Q", f"{slug}-20250628.htm", []),
            (acc["Q2_2025"], "2025-05-02", "2025-03-29", "10-Q", f"{slug}-20250329.htm", []),
            (acc["Q1_2025"], "2025-01-31", "2024-12-28", "10-Q", f"{slug}-20241228.htm", []),
            (acc["FY2024"], "2024-11-01", "2024-09-28", "10-K", f"{slug}-20240928.htm", []),
            (acc["Q3_2024"], "2024-08-02", "2024-06-29", "10-Q", f"{slug}-20240629.htm", []),
            (acc["Q2_2024"], "2024-05-03", "2024-03-30", "10-Q", f"{slug}-20240330.htm", []),
            (acc["FY2023"], "2023-11-03", "2023-09-30", "10-K", f"{slug}-20230930.htm", []),
            (acc["FY2022"], "2022-10-28", "2022-09-24", "10-K", f"{slug}-20220924.htm", []),
        ]
        if sp.include_issuer_fcf_lease_m is not None:
            filings.insert(3, (acc["8K_Q2_2025"], "2025-05-01", "2025-05-01", "8-K", f"{slug}-20250501.htm", ["2.02", "9.01"]))

        sub = {
            "cik": c10,
            "name": sp.title,
            "tickers": [sp.ticker],
            "filings": {
                "recent": {
                    "accessionNumber": [f[0] for f in filings],
                    "filingDate": [f[1] for f in filings],
                    "reportDate": [f[2] for f in filings],
                    "acceptanceDateTime": [f"{f[1]}T16:30:00.000Z" for f in filings],
                    "form": [f[3] for f in filings],
                    "primaryDocument": [f[4] for f in filings],
                    "items": [f[5] for f in filings],
                    "primaryDocDescription": [f[3] for f in filings],
                },
                "files": [],
            },
        }

        # Build FY2024 Q2/Q3/FY cash flows so TTM Q2 FY2025 FCF resolves cleanly for every issuer!
        q2_ocf = sp.q2_ocf_6m_m - sp.q2_ocf_q1_m
        q2_capex = sp.q2_capex_6m_m - sp.q2_capex_q1_m
        q3_24_ocf_standalone = max(500, sp.q2_ocf_q1_m - 200)
        q4_24_ocf_standalone = max(500, sp.q2_ocf_q1_m - 100)
        q3_24_capex_standalone = max(100, sp.q2_capex_q1_m - 50)
        q4_24_capex_standalone = max(100, sp.q2_capex_q1_m - 25)
        ocf_6m_24 = sp.q2_ocf_6m_m
        ocf_9m_24 = ocf_6m_24 + q3_24_ocf_standalone
        ocf_fy_24 = ocf_9m_24 + q4_24_ocf_standalone
        capex_6m_24 = sp.q2_capex_6m_m
        capex_9m_24 = capex_6m_24 + q3_24_capex_standalone
        capex_fy_24 = capex_9m_24 + q4_24_capex_standalone

        fy_dates = {
            2022: ("2021-09-26", "2022-09-24", acc["FY2022"], "2022-10-28"),
            2023: ("2022-09-25", "2023-09-30", acc["FY2023"], "2023-11-03"),
            2024: ("2023-10-01", "2024-09-28", acc["FY2024"], "2024-11-01"),
        }
        rev_obs = [
            {"start": fy_dates[yr][0], "end": fy_dates[yr][1], "val": r * M, "accn": fy_dates[yr][2], "fy": yr, "fp": "FY", "form": "10-K", "filed": fy_dates[yr][3]}
            for yr, r, _ in sp.fy_pairs
        ] + [
            {"start": "2024-09-29", "end": "2024-12-28", "val": (sp.q2_rev_m + 1000) * M, "accn": acc["Q1_2025"], "fy": 2025, "fp": "Q1", "form": "10-Q", "filed": "2025-01-31"},
            {"start": "2024-12-29", "end": "2025-03-29", "val": sp.q2_rev_m * M, "accn": acc["Q2_2025"], "fy": 2025, "fp": "Q2", "form": "10-Q", "filed": "2025-05-02"},
            {"start": "2025-03-30", "end": "2025-06-28", "val": (sp.q2_rev_m + 500) * M, "accn": acc["Q3_2025"], "fy": 2025, "fp": "Q3", "form": "10-Q", "filed": "2025-08-01"},
            {"start": "2024-09-29", "end": "2025-09-27", "val": (sp.q2_rev_m * 4 + 3000) * M, "accn": acc["FY2025"], "fy": 2025, "fp": "FY", "form": "10-K", "filed": "2025-10-31"},
        ]
        opinc_obs = [
            {"start": fy_dates[yr][0], "end": fy_dates[yr][1], "val": oi * M, "accn": fy_dates[yr][2], "fy": yr, "fp": "FY", "form": "10-K", "filed": fy_dates[yr][3]}
            for yr, _, oi in sp.fy_pairs
        ] + [
            {"start": "2024-12-29", "end": "2025-03-29", "val": sp.q2_opinc_m * M, "accn": acc["Q2_2025"], "fy": 2025, "fp": "Q2", "form": "10-Q", "filed": "2025-05-02"},
        ]

        us_gaap: dict[str, Any] = {
            "RevenueFromContractWithCustomerExcludingAssessedTax": {"label": "Revenues", "units": {"USD": rev_obs}},
            "OperatingIncomeLoss": {"label": "Operating Income", "units": {"USD": opinc_obs}},
            "NetCashProvidedByUsedInOperatingActivities": {
                "label": "Operating Cash Flow",
                "units": {
                    "USD": [
                        {"start": "2023-10-01", "end": "2024-03-30", "val": ocf_6m_24 * M, "accn": acc["Q2_2024"], "fy": 2024, "fp": "Q2", "form": "10-Q", "filed": "2024-05-03"},
                        {"start": "2023-10-01", "end": "2024-06-29", "val": ocf_9m_24 * M, "accn": acc["Q3_2024"], "fy": 2024, "fp": "Q3", "form": "10-Q", "filed": "2024-08-02"},
                        {"start": "2023-10-01", "end": "2024-09-28", "val": ocf_fy_24 * M, "accn": acc["FY2024"], "fy": 2024, "fp": "FY", "form": "10-K", "filed": "2024-11-01"},
                        {"start": "2024-09-29", "end": "2024-12-28", "val": sp.q2_ocf_q1_m * M, "accn": acc["Q1_2025"], "fy": 2025, "fp": "Q1", "form": "10-Q", "filed": "2025-01-31"},
                        {"start": "2024-09-29", "end": "2025-03-29", "val": sp.q2_ocf_6m_m * M, "accn": acc["Q2_2025"], "fy": 2025, "fp": "Q2", "form": "10-Q", "filed": "2025-05-02"},
                    ]
                },
            },
            "PaymentsToAcquirePropertyPlantAndEquipment": {
                "label": "Capital Expenditures",
                "units": {
                    "USD": [
                        {"start": "2023-10-01", "end": "2024-03-30", "val": capex_6m_24 * M, "accn": acc["Q2_2024"], "fy": 2024, "fp": "Q2", "form": "10-Q", "filed": "2024-05-03"},
                        {"start": "2023-10-01", "end": "2024-06-29", "val": capex_9m_24 * M, "accn": acc["Q3_2024"], "fy": 2024, "fp": "Q3", "form": "10-Q", "filed": "2024-08-02"},
                        {"start": "2023-10-01", "end": "2024-09-28", "val": capex_fy_24 * M, "accn": acc["FY2024"], "fy": 2024, "fp": "FY", "form": "10-K", "filed": "2024-11-01"},
                        {"start": "2024-09-29", "end": "2024-12-28", "val": sp.q2_capex_q1_m * M, "accn": acc["Q1_2025"], "fy": 2025, "fp": "Q1", "form": "10-Q", "filed": "2025-01-31"},
                        {"start": "2024-09-29", "end": "2025-03-29", "val": sp.q2_capex_6m_m * M, "accn": acc["Q2_2025"], "fy": 2025, "fp": "Q2", "form": "10-Q", "filed": "2025-05-02"},
                    ]
                },
            },
            "AssetsCurrent": {
                "label": "Current Assets",
                "units": {"USD": [{"end": "2025-03-29", "val": sp.q2_curr_assets_m * M, "accn": acc["Q2_2025"], "fy": 2025, "fp": "Q2", "form": "10-Q", "filed": "2025-05-02"}]},
            },
            "InventoryNet": {
                "label": "Inventory",
                "units": {"USD": [{"end": "2025-03-29", "val": sp.q2_inv_m * M, "accn": acc["Q2_2025"], "fy": 2025, "fp": "Q2", "form": "10-Q", "filed": "2025-05-02"}]},
            },
            "LiabilitiesCurrent": {
                "label": "Current Liabilities",
                "units": {"USD": [{"end": "2025-03-29", "val": sp.q2_curr_liab_m * M, "accn": acc["Q2_2025"], "fy": 2025, "fp": "Q2", "form": "10-Q", "filed": "2025-05-02"}]},
            },
            "SellingGeneralAndAdministrativeExpense": {
                "label": "Selling, General and Administrative Expense",
                "description": "Aggregate selling, general and administrative expenses.",
                "units": {
                    "USD": [
                        {"start": "2024-12-29", "end": "2025-03-29", "val": sp.q2_sga_m * M, "accn": acc["Q2_2025"], "fy": 2025, "fp": "Q2", "form": "10-Q", "filed": "2025-05-02"},
                    ]
                },
            },
        }
        if sp.q2_rd_m > 0:
            us_gaap["ResearchAndDevelopmentExpense"] = {
                "label": "Research and Development Expense",
                "units": {
                    "USD": [
                        {"start": "2024-12-29", "end": "2025-03-29", "val": sp.q2_rd_m * M, "accn": acc["Q2_2025"], "fy": 2025, "fp": "Q2", "form": "10-Q", "filed": "2025-05-02"},
                    ]
                },
            }
        if sp.include_ambiguous_debt:
            us_gaap["CommercialPaperDebtCurrent"] = {
                "label": "Commercial Paper Debt",
                "description": "Current commercial paper debt obligation.",
                "units": {"USD": [{"end": "2025-03-29", "val": 5982 * M, "accn": acc["Q2_2025"], "fy": 2025, "fp": "Q2", "form": "10-Q", "filed": "2025-05-02"}]},
            }
            us_gaap["CommercialPaperDebtNoncurrent"] = {
                "label": "Commercial Paper Debt",
                "description": "Noncurrent commercial paper debt obligation.",
                "units": {"USD": [{"end": "2025-03-29", "val": 12450 * M, "accn": acc["Q2_2025"], "fy": 2025, "fp": "Q2", "form": "10-Q", "filed": "2025-05-02"}]},
            }

        facts = {"cik": sp.cik, "entityName": sp.title, "facts": {"us-gaap": us_gaap}}

        # Inline XBRL filing HTMLs (Q1, Q2, Q3 9M, FY2025 + placeholders for historical filings)
        q1_html = _ixbrl_doc(
            [_ctx("c_q1_dim", c10, "2024-09-29", "2024-12-28", [(sp.dim_axis, sp.dim_member)])],
            [f'<tr><td>{sp.dim_label}</td><td><ix:nonFraction id="q1_dim" name="us-gaap:RevenueFromContractWithCustomerExcludingAssessedTax" contextRef="c_q1_dim" unitRef="usd" scale="6">{sp.q1_dim_m:,}</ix:nonFraction></td></tr>'],
        )
        q2_html = _ixbrl_doc(
            [
                _ctx("c_q2_dim", c10, "2024-12-29", "2025-03-29", [(sp.dim_axis, sp.dim_member)]),
                _ctx("c_q2_geo", c10, "2024-12-29", "2025-03-29", [("us-gaap:StatementBusinessSegmentsAxis", sp.geo_member)]),
            ],
            [
                f'<tr><td>{sp.dim_label}</td><td><ix:nonFraction id="q2_dim" name="us-gaap:RevenueFromContractWithCustomerExcludingAssessedTax" contextRef="c_q2_dim" unitRef="usd" scale="6">{sp.q2_dim_m:,}</ix:nonFraction></td></tr>',
                f'<tr><td>{sp.geo_label}</td><td><ix:nonFraction id="q2_geo" name="us-gaap:RevenueFromContractWithCustomerExcludingAssessedTax" contextRef="c_q2_geo" unitRef="usd" scale="6">{sp.q2_geo_m:,}</ix:nonFraction></td></tr>',
            ],
            narrative=f"<h2>PART II</h2><h3>Item 1A. Risk Factors</h3><p>{sp.tariff_sentence}</p>",
        )
        q3_html = _ixbrl_doc(
            [_ctx("c_9m_dim", c10, "2024-09-29", "2025-06-28", [(sp.dim_axis, sp.dim_member)])],
            [f'<tr><td>{sp.dim_label} (9M)</td><td><ix:nonFraction id="q3_9m_dim" name="us-gaap:RevenueFromContractWithCustomerExcludingAssessedTax" contextRef="c_9m_dim" unitRef="usd" scale="6">{sp.q3_9m_dim_m:,}</ix:nonFraction></td></tr>'],
        )
        fy_html = _ixbrl_doc(
            [_ctx("c_fy_dim", c10, "2024-09-29", "2025-09-27", [(sp.dim_axis, sp.dim_member)])],
            [f'<tr><td>{sp.dim_label} (FY)</td><td><ix:nonFraction id="fy_dim" name="us-gaap:RevenueFromContractWithCustomerExcludingAssessedTax" contextRef="c_fy_dim" unitRef="usd" scale="6">{sp.fy_dim_m:,}</ix:nonFraction></td></tr>'],
        )

        blobs[f"https://data.sec.gov/submissions/CIK{c10}.json"] = json.dumps(sub, sort_keys=True).encode("utf-8")
        blobs[f"https://data.sec.gov/api/xbrl/companyfacts/CIK{c10}.json"] = json.dumps(facts, sort_keys=True).encode("utf-8")
        base_arch = f"https://www.sec.gov/Archives/edgar/data/{sp.cik}"
        blobs[f"{base_arch}/{acc['Q1_2025'].replace('-', '')}/{slug}-20241228.htm"] = q1_html
        blobs[f"{base_arch}/{acc['Q2_2025'].replace('-', '')}/{slug}-20250329.htm"] = q2_html
        blobs[f"{base_arch}/{acc['Q3_2025'].replace('-', '')}/{slug}-20250628.htm"] = q3_html
        blobs[f"{base_arch}/{acc['FY2025'].replace('-', '')}/{slug}-20250927.htm"] = fy_html
        for key, doc in [
            ("FY2024", f"{slug}-20240928.htm"),
            ("Q3_2024", f"{slug}-20240629.htm"),
            ("Q2_2024", f"{slug}-20240330.htm"),
            ("FY2023", f"{slug}-20230930.htm"),
            ("FY2022", f"{slug}-20220924.htm"),
        ]:
            blobs[f"{base_arch}/{acc[key].replace('-', '')}/{doc}"] = f"<html><body><p>{sp.title} {key}</p></body></html>".encode("utf-8")

        if sp.include_issuer_fcf_lease_m is not None:
            reported_fcf = q2_ocf + sp.include_issuer_fcf_lease_m - q2_capex
            rep_tok = f"({abs(reported_fcf)})" if reported_fcf < 0 else str(reported_fcf)
            blobs[f"{base_arch}/{acc['8K_Q2_2025'].replace('-', '')}/{slug}-20250501.htm"] = (
                f'<html><body><p>Item 2.02</p><a href="{slug}ex991q225.htm">Exhibit 99.1 Earnings Release</a></body></html>'.encode("utf-8")
            )
            blobs[f"{base_arch}/{acc['8K_Q2_2025'].replace('-', '')}/{slug}ex991q225.htm"] = (
                f"<html><body><h1>{sp.title} Reports Fiscal 2025 Second Quarter Results</h1>"
                f"<p>{sp.title} generated ${rep_tok} million of free cash flow in the second quarter. "
                f"Free cash flow includes net cash provided by operating activities of ${q2_ocf} million "
                f"adjusted for net investments in leases from integrated financing of ${sp.include_issuer_fcf_lease_m} million "
                f"and net investments in property, plant, equipment and purchased intangible of ${q2_capex} million.</p>"
                f"</body></html>"
            ).encode("utf-8")

    blobs[SECEdgarClient.TICKER_MAP_URL] = json.dumps(tickers, sort_keys=True).encode("utf-8")
    return blobs


def compute_corpus_sha256(fixtures: dict[str, bytes]) -> str:
    h = hashlib.sha256()
    for url in sorted(fixtures.keys()):
        h.update(url.encode("utf-8"))
        h.update(b"\0")
        h.update(fixtures[url])
        h.update(b"\0")
    return "sha256:" + h.hexdigest()
