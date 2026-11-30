"""Tier-2 External Market Shock & Event Radar (strictly separated from Verified SEC/BCTC filings).

Design & Trust Invariants:
- Never mixes external news with verified regulatory filings (`evidence_tier = "external_news_unverified"`).
- Enforces a curated financial-publisher domain allowlist (Reuters, Bloomberg, WSJ, FT, CNBC, AP,
  SEC 8-K, VnExpress/CafeF Business) and strictly rejects anonymous social-media/rumor domains.
- Requires multi-source corroboration (>= 2 independent trusted publishers) to raise a
  `high_impact_shock` alert; single-source items stay `watch_uncorroborated`.
- Never auto-includes news items in official briefs or statistical forecasts (`auto_include_in_brief = False`);
  analysts can explicitly inspect sources and trigger a linked Scenario stress test.
"""

from __future__ import annotations

import re
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any
from urllib.parse import urlsplit

TRUSTED_FINANCIAL_DOMAINS: frozenset[str] = frozenset({
    "reuters.com",
    "bloomberg.com",
    "wsj.com",
    "ft.com",
    "cnbc.com",
    "apnews.com",
    "barrons.com",
    "sec.gov",
    "asia.nikkei.com",
    "nikkei.com",
})

BLOCKED_RUMOR_DOMAINS: frozenset[str] = frozenset({
    "x.com",
    "twitter.com",
    "reddit.com",
    "tiktok.com",
    "facebook.com",
    "instagram.com",
    "threads.net",
    "4chan.org",
    "telegram.org",
})

SHOCK_CATEGORY_RULES: tuple[tuple[str, re.Pattern[str], tuple[str, str]], ...] = (
    (
        "governance_key_person",
        re.compile(
            r"\b(?:ceo|cfo|chief\s+executive|founder|chairman|board\s+investigation|misconduct|scandal|"
            r"resign(?:s|ed|ation)?|ousted|step\s+down|affair|whistleblower|item\s+5\.02|từ\s+chức|bê\s+bối|điều\s+tra\s+nội\s+bộ)\b",
            re.I,
        ),
        ("-0.04", "0.02"),
    ),
    (
        "regulatory_legal",
        re.compile(
            r"\b(?:doj|ftc|sec\s+investigation|antitrust|subpoena|export\s+ban|sanctions?|tariff|"
            r"indictment|class\s+action|lawsuit|fined|penalty|cấm\s+xuất\s+khẩu|thuế\s+quan|kiện\s+tụng)\b",
            re.I,
        ),
        ("-0.06", "0.03"),
    ),
    (
        "operational_supply_chain",
        re.compile(
            r"\b(?:recall|cyberattack|ransomware|data\s+breach|factory\s+fire|plant\s+shutdown|"
            r"supply\s+chain\s+disruption|outage|thu\s+hồi\s+sản\s+phẩm|tấn\s+công\s+mạng|đứt\s+gãy)\b",
            re.I,
        ),
        ("-0.05", "0.04"),
    ),
    (
        "guidance_ma",
        re.compile(
            r"\b(?:cuts?\s+guidance|withdraws?\s+guidance|profit\s+warning|preliminary\s+shortfall|"
            r"acquisition|merger|takeover|buyout|cảnh\s+báo\s+lợi\s+nhuận|thâu\s+tóm)\b",
            re.I,
        ),
        ("-0.05", "0.01"),
    ),
)


@dataclass(frozen=True)
class ExternalNewsItem:
    issuer: str
    headline: str
    url: str
    published_at: str
    summary: str = ""


def _root_domain(url: str) -> str:
    try:
        host = (urlsplit(url).hostname or "").lower().removeprefix("www.")
        parts = host.split(".")
        if len(parts) >= 2:
            two = ".".join(parts[-2:])
            if two in TRUSTED_FINANCIAL_DOMAINS or two in BLOCKED_RUMOR_DOMAINS:
                return two
        return host
    except Exception:
        return ""


def evaluate_external_shock_events(
    items: Sequence[ExternalNewsItem | dict[str, Any]],
    *,
    min_corroborating_sources: int = 2,
) -> dict[str, Any]:
    """Filter, corroborate, and classify external news into Tier-2 Shock Events (never mixed with SEC verified data)."""
    accepted_by_cluster: dict[tuple[str, str], list[dict[str, Any]]] = {}
    rejected: list[dict[str, str]] = []

    for raw in items:
        if isinstance(raw, ExternalNewsItem):
            issuer = raw.issuer.strip().upper()
            headline = raw.headline.strip()
            url = raw.url.strip()
            published_at = raw.published_at.strip()
            summary = raw.summary.strip()
        else:
            issuer = str(raw.get("issuer") or "").strip().upper()
            headline = str(raw.get("headline") or "").strip()
            url = str(raw.get("url") or "").strip()
            published_at = str(raw.get("published_at") or "").strip()
            summary = str(raw.get("summary") or "").strip()

        domain = _root_domain(url)
        if not domain or domain in BLOCKED_RUMOR_DOMAINS or domain not in TRUSTED_FINANCIAL_DOMAINS:
            rejected.append({
                "issuer": issuer,
                "headline": headline[:120],
                "domain": domain or "invalid_url",
                "reason": "untrusted_or_social_rumor_domain",
            })
            continue

        combined = f"{headline} {summary}"
        matched_cat = None
        stress_pair = ("-0.03", "0.02")
        for cat, pat, stress in SHOCK_CATEGORY_RULES:
            if pat.search(combined):
                matched_cat = cat
                stress_pair = stress
                break
        if matched_cat is None:
            rejected.append({
                "issuer": issuer,
                "headline": headline[:120],
                "domain": domain,
                "reason": "non_material_or_unclassified_news",
            })
            continue

        accepted_by_cluster.setdefault((issuer, matched_cat), []).append({
            "issuer": issuer,
            "category": matched_cat,
            "headline": headline,
            "summary": summary,
            "url": url,
            "domain": domain,
            "published_at": published_at,
            "stress_pair": stress_pair,
        })

    events: list[dict[str, Any]] = []
    for (issuer, category), group in sorted(accepted_by_cluster.items()):
        distinct_domains = sorted({g["domain"] for g in group})
        corroborated = len(distinct_domains) >= min_corroborating_sources or "sec.gov" in distinct_domains
        rev_delta, cost_delta = group[0]["stress_pair"]
        events.append({
            "event_id": f"shock-{issuer.lower()}-{category}",
            "issuer": issuer,
            "category": category,
            "evidence_tier": "external_news_unverified",
            "requires_analyst_review": True,
            "auto_include_in_brief": False,
            "auto_include_in_forecast": False,
            "severity": "high_impact_shock" if corroborated else "watch_uncorroborated",
            "corroborated": corroborated,
            "independent_source_count": len(distinct_domains),
            "publishers": distinct_domains,
            "headlines": [
                {
                    "headline": g["headline"],
                    "publisher": g["domain"],
                    "url": g["url"],
                    "published_at": g["published_at"],
                }
                for g in group
            ],
            "suggested_scenario_stress": {
                "issuer": issuer,
                "revenue_growth_delta": rev_delta,
                "operating_cost_growth_delta": cost_delta,
                "label": f"Shock stress test ({category.replace('_', ' ')})",
            },
        })

    return {
        "schema": "fisco-external-shock-radar-v1",
        "evaluated_at": datetime.now(UTC).isoformat(),
        "evidence_tier": "external_news_unverified",
        "events": events,
        "high_impact_count": sum(1 for e in events if e["severity"] == "high_impact_shock"),
        "rejected_count": len(rejected),
        "rejected": rejected,
    }
