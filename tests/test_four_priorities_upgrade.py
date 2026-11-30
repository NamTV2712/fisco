"""Tests for the 4 priority upgrades:
1. Neuro-Symbolic V2 (LLM Tool-Calling Intent Fallback & Verified MD&A Driver Proposer)
2. Inline XBRL (ix:nonFraction) + Multi-level Table & Footnote Extractor
3. Unified PostgreSQL 17 Migration Parity Verifier & Production E2E Benchmark
4. Tier-2 External Shock & Event Radar (allowlist, corroboration, strict separation from SEC) + Expanded Sector Commercial Suite
"""

from __future__ import annotations

import json
import sqlite3
from decimal import Decimal
from http.client import HTTPConnection
from pathlib import Path
from threading import Thread

from configs.commercial_acceptance_suite import (
    COMMERCIAL_ACCEPTANCE_CASES,
    validate_commercial_suite,
)
from scripts.run_local_research import LocalResearchServer
from src.agent.specialist_graph import SpecialistResearchGraph
from src.enterprise.postgres import (
    export_legacy_state_for_postgres,
    verify_postgres_migration_parity,
)
from src.ingestion.ixbrl_table_extractor import (
    extract_ixbrl_facts_from_html,
    extract_multilevel_tables_and_footnotes,
    resolve_standalone_quarter_from_ixbrl,
)
from src.runtime.margin_bridge import (
    FilingEvidenceUnit,
    MarginBridgeRequest,
    explain_margin_change_from_units,
)
from src.runtime.neuro_symbolic import (
    build_verified_driver_proposer,
    propose_canonical_live_plan_fallback,
)
from src.runtime.shock_radar import evaluate_external_shock_events


def test_neuro_symbolic_driver_proposer_passes_verified_and_blocks_hallucination() -> None:
    unit = FilingEvidenceUnit(
        unit_id="u-mda-1",
        accession="0000858877-26-000185",
        form="10-Q",
        filing_date="2026-11-17",
        report_date="2026-10-24",
        part="Part I",
        item="Item 2",
        heading_hierarchy=("Item 2", "Operating Margin"),
        section_path="Item 2 / Operating Margin",
        unit_type="paragraph",
        text=(
            "Consolidated operating margin decreased by 150 basis points in Q1 FY2027, "
            "primarily driven by higher R&D investment in AI infrastructure (-120 basis points) "
            "and increased component costs (-30 basis points)."
        ),
        official_url="https://www.sec.gov/Archives/edgar/data/858877/doc.htm",
        content_sha256="sha256:" + "a" * 64,
        period_scope="three_months",
        is_mda=True,
        is_risk_factor=False,
    )

    # Fake LLM returns 1 grounded driver + 1 fabricated hallucinated span
    def _fake_llm(system: str, user: str) -> str:
        return json.dumps({
            "drivers": [
                {
                    "driver": "Higher R&D investment in AI infrastructure",
                    "direction": "unfavorable",
                    "impact_bp": -120,
                    "unit_id": "u-mda-1",
                    "quoted_span": "primarily driven by higher R&D investment in AI infrastructure (-120 basis points)",
                    "kind": "observed_driver",
                },
                {
                    "driver": "Fabricated tariff shock",
                    "direction": "unfavorable",
                    "impact_bp": -500,
                    "unit_id": "u-mda-1",
                    "quoted_span": "this text does not exist in the SEC filing",
                    "kind": "observed_driver",
                },
            ]
        })

    proposer = build_verified_driver_proposer(_fake_llm)
    req = MarginBridgeRequest(
        issuer="CSCO",
        metric_id="operating_margin",
        segment_scope="consolidated",
        period_scope="three_months",
        reporting_basis="GAAP",
        period_label="Q1 FY2027",
        language="en",
    )
    res = explain_margin_change_from_units(
        units=[unit],
        request=req,
        prior_period="Q1 FY2026",
        current_period="Q1 FY2027",
        observed_prior_margin_pct=Decimal("24.50"),
        observed_current_margin_pct=Decimal("23.00"),
        policy="lexical",
        driver_proposer=proposer,
        allow_neural_models=False,
    )
    assert res["status"] == "VERIFIED"
    assert len(res["drivers"]) == 1
    assert res["drivers"][0]["impact_bp"] == -120
    assert res["residual_bp"] == -30
    assert any(r["reason"] == "span_not_verbatim_in_unit" for r in res["rejected_candidates"])


def test_neuro_symbolic_intent_fallback_and_pfgc_block() -> None:
    def _llm_ok(system: str, user: str) -> str:
        return json.dumps({
            "issuers": ["MSFT"],
            "metrics": ["free_cash_flow"],
            "periods": ["Q2 FY2026"],
            "revision_policy": "as_originally_reported",
            "intent_type": "lookup",
        })

    out = propose_canonical_live_plan_fallback(
        "How much surplus owner liquidity did Microsoft produce in Q2 FY2026?",
        llm_fn=_llm_ok,
        knowledge_as_of="2026-03-31",
    )
    assert out["used_llm_fallback"] is True
    assert out["fallback_reason"] == "llm_structured_intent_verified"
    assert "free_cash_flow" in out["metrics"]

    # Sealed PFGC must be strictly blocked even if LLM proposes it
    def _llm_pfgc(system: str, user: str) -> str:
        return json.dumps({
            "issuers": ["PFGC"],
            "metrics": ["revenue"],
            "periods": ["FY2025"],
            "intent_type": "lookup",
        })

    blocked = propose_canonical_live_plan_fallback(
        "Tell me about the food distributor sales last year",
        llm_fn=_llm_pfgc,
        knowledge_as_of="2026-03-31",
    )
    assert blocked["fallback_reason"] == "sealed_issuer_blocked"


def test_inline_xbrl_and_multilevel_table_footnote_extraction() -> None:
    sample_ixbrl = b"""
    <html xmlns:ix="http://www.xbrl.org/2013/inlineXBRL" xmlns:xbrli="http://www.xbrl.org/2003/instance" xmlns:xbrldi="http://xbrl.org/2006/xbrldi">
      <head>
        <xbrli:context id="c_q2_2025">
          <xbrli:period><xbrli:startDate>2025-04-01</xbrli:startDate><xbrli:endDate>2025-06-30</xbrli:endDate></xbrli:period>
        </xbrli:context>
        <xbrli:context id="c_q2_2025_seg">
          <xbrli:period><xbrli:startDate>2025-04-01</xbrli:startDate><xbrli:endDate>2025-06-30</xbrli:endDate></xbrli:period>
          <xbrli:entity><xbrli:segment><xbrldi:explicitMember>us-gaap:ProductMember</xbrldi:explicitMember></xbrli:segment></xbrli:entity>
        </xbrli:context>
        <xbrli:unit id="u_usd"><xbrli:measure>iso4217:USD</xbrli:measure></xbrli:unit>
      </head>
      <body>
        <table>
          <tr><th rowspan="2">Metric ($M)</th><th colspan="2">Three Months Ended</th></tr>
          <tr><th>June 30, 2025</th><th>June 30, 2024</th></tr>
          <tr>
            <td>Total Revenue</td>
            <td><ix:nonFraction name="us-gaap:Revenues" contextRef="c_q2_2025" unitRef="u_usd" scale="6">14,500</ix:nonFraction></td>
            <td>13,200</td>
          </tr>
          <tr>
            <td>Product Segment Revenue</td>
            <td><ix:nonFraction name="us-gaap:Revenues" contextRef="c_q2_2025_seg" unitRef="u_usd" scale="6">9,100</ix:nonFraction></td>
            <td>8,400</td>
          </tr>
        </table>
        <h3>Note 12 - Segment Information</h3>
        <p>The Company operates in three geographic segments: Americas, EMEA, and APJC with distinct hardware and software revenue streams.</p>
      </body>
    </html>
    """
    facts = extract_ixbrl_facts_from_html(sample_ixbrl, accession="0000858877-25-000100", consolidated_only=True)
    assert len(facts) == 1
    assert facts[0].metric_id == "revenue"
    assert facts[0].value == Decimal("14500000000")
    assert facts[0].unit == "USD"
    assert facts[0].duration_days == 90

    rescued = resolve_standalone_quarter_from_ixbrl(
        sample_ixbrl,
        metric_id="revenue",
        target_end_date="2025-06-30",
        currency="USD",
    )
    assert rescued is not None
    assert rescued.value == Decimal("14500000000")

    parsed = extract_multilevel_tables_and_footnotes(sample_ixbrl)
    assert parsed["table_count"] == 1
    assert "Three Months Ended | June 30, 2025" in parsed["tables"][0]["headers"]
    assert parsed["footnote_count"] == 1
    assert "segments" in parsed["footnotes"][0]["topics"]


def test_postgres_migration_export_and_parity_verification(tmp_path: Path) -> None:
    db_path = tmp_path / "legacy.sqlite"
    conn = sqlite3.connect(str(db_path))
    conn.execute("CREATE TABLE watchlists (id TEXT, ticker TEXT)")
    conn.execute("INSERT INTO watchlists VALUES ('w1', 'CSCO'), ('w2', 'PEP')")
    conn.commit()
    conn.close()

    cache_dir = tmp_path / "cache"
    (cache_dir / "urls").mkdir(parents=True)
    (cache_dir / "urls" / "abc.json").write_text(
        json.dumps({"url": "https://www.sec.gov/Archives/edgar/data/858877/doc.htm", "sha256": "sha256:" + "1" * 64}),
        encoding="utf-8",
    )

    bundle = export_legacy_state_for_postgres(sqlite_path=db_path, source_cache_dir=cache_dir)
    assert bundle["table_counts"]["watchlists"] == 2
    assert bundle["source_hash_count"] == 1

    parity_ok = verify_postgres_migration_parity(
        legacy_bundle=bundle,
        migrated_counts={"watchlists": 2},
        migrated_source_hashes={"https://www.sec.gov/Archives/edgar/data/858877/doc.htm": "sha256:" + "1" * 64},
        approved_revision_digests_before={"b1": "sha256:aaa"},
        approved_revision_digests_after={"b1": "sha256:aaa"},
        search_top_k_before={"q1": ["u1", "u2", "u3", "u4"]},
        search_top_k_after={"q1": ["u1", "u2", "u3", "u4"]},
    )
    assert parity_ok["ready_to_retire_sqlite_and_qdrant"] is True

    parity_fail = verify_postgres_migration_parity(
        legacy_bundle=bundle,
        migrated_counts={"watchlists": 1},
        migrated_source_hashes={},
        approved_revision_digests_before={"b1": "sha256:aaa"},
        approved_revision_digests_after={"b1": "sha256:bbb"},
        search_top_k_before={"q1": ["u1", "u2"]},
        search_top_k_after={"q1": ["u9"]},
    )
    assert parity_fail["ready_to_retire_sqlite_and_qdrant"] is False
    assert parity_fail["source_hash_mismatches"]


def test_external_shock_radar_corroboration_and_social_rumor_rejection() -> None:
    res = evaluate_external_shock_events([
        # Corroborated regulatory shock across 2 trusted publishers
        {
            "issuer": "NVDA",
            "headline": "US tightens AI chip export ban affecting Nvidia data center shipments",
            "url": "https://www.reuters.com/technology/nvda-export-ban",
            "published_at": "2026-03-10T14:00:00Z",
        },
        {
            "issuer": "NVDA",
            "headline": "Nvidia faces new export sanctions on advanced accelerators",
            "url": "https://www.bloomberg.com/news/articles/nvda-sanctions",
            "published_at": "2026-03-10T14:30:00Z",
        },
        # Unverified social rumor MUST be rejected
        {
            "issuer": "NVDA",
            "headline": "Unconfirmed CEO scandal rumor going viral",
            "url": "https://x.com/random_rumor/status/123",
            "published_at": "2026-03-10T15:00:00Z",
        },
        # Single trusted source stays watch_uncorroborated
        {
            "issuer": "AAPL",
            "headline": "DOJ antitrust lawsuit intensifies against Apple services",
            "url": "https://www.wsj.com/articles/aapl-antitrust",
            "published_at": "2026-03-10T16:00:00Z",
        },
    ])
    assert res["evidence_tier"] == "external_news_unverified"
    assert res["rejected_count"] == 1
    assert res["rejected"][0]["reason"] == "untrusted_or_social_rumor_domain"
    by_id = {e["event_id"]: e for e in res["events"]}
    assert by_id["shock-nvda-regulatory_legal"]["severity"] == "high_impact_shock"
    assert by_id["shock-nvda-regulatory_legal"]["auto_include_in_brief"] is False
    assert by_id["shock-nvda-regulatory_legal"]["auto_include_in_forecast"] is False
    assert by_id["shock-aapl-regulatory_legal"]["severity"] == "watch_uncorroborated"


def test_expanded_commercial_suite_and_shock_radar_http_endpoint() -> None:
    meta = validate_commercial_suite(COMMERCIAL_ACCEPTANCE_CASES)
    assert meta["total_cases"] == 16
    assert meta["categories"]["sector_cohort"] == 3
    assert meta["categories"]["footnotes"] == 1
    assert meta["pfgc_excluded"] is True

    with LocalResearchServer(0, SpecialistResearchGraph()) as server:
        thread = Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            conn = HTTPConnection("127.0.0.1", server.server_port, timeout=10)
            payload = json.dumps({
                "items": [
                    {"issuer": "CSCO", "headline": "Cisco announces major acquisition", "url": "https://www.reuters.com/tech/csco", "published_at": "2026-03-10"},
                    {"issuer": "CSCO", "headline": "Cisco acquisition deal confirmed", "url": "https://www.cnbc.com/2026/csco", "published_at": "2026-03-10"},
                ]
            }).encode("utf-8")
            conn.request(
                "POST",
                "/api/shock-radar/analyze",
                body=payload,
                headers={"Content-Type": "application/json", "Origin": f"http://127.0.0.1:{server.server_port}"},
            )
            resp = conn.getresponse()
            body = json.loads(resp.read())
            assert resp.status == 200
            assert body["high_impact_count"] == 1
            conn.close()
        finally:
            server.shutdown()
