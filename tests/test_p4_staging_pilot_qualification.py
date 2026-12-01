"""Priority 4 (P4-4) Reproducible Pilot Qualification & Staging Integration Tests:
1. Frozen 60-intent × 12-issuer EN/VI qualification suite (zero dev/acceptance overlap,
   PFGC excluded, ZERO false VERIFIED on independent acceptance set, 100% EN/VI parity,
   paired 95% issuer-cluster CI vs baseline).
2. Staging pilot journey covering cold SEC retrieval, ambiguous issuer selection preserving
   period/language/cutoff/window, chart-to-source navigation, reopening saved Revision 1 vs
   Revision 2 (persisted in PostgreSQL when FILINGSCOPE_TEST_DATABASE_URL is set), pilot UI
   wiring, and native headless LibreOffice Excel recalculation.
"""

from __future__ import annotations

import hashlib
import json
import os
import uuid
from datetime import UTC, datetime, timedelta
from pathlib import Path

from scripts.run_llamaindex_benchmark import verify_reopenable_evidence
from scripts.run_pilot_qualification import DEFAULT_SUITE_PATH, run_pilot_qualification
from src.ingestion.sec_client import SECEdgarClient
from src.runtime.comparison_service import InMemoryComparisonStore
from src.runtime.live_sec import LiveSecService
from src.runtime.peer_grid_export import export_peer_grid_xlsx
from src.runtime.xlsx_recalc import verify_workbook_against_grid
from tests.fixtures.pilot_qualification import (
    ACCEPTANCE_ISSUERS,
    DEV_ISSUERS,
    RESERVED_EXCLUDED,
    build_pinned_12_issuer_corpus,
)
from tests.test_live_sec_service import FakeSecClient


def test_p4_4_frozen_60_intent_12_issuer_en_vi_qualification_zero_false_verified():
    """Verify frozen 60-intent × 12-issuer EN/VI suite integrity, clean dev/acceptance separation,
    ZERO false VERIFIED on independent acceptance cohort, 100% EN/VI parity, and paired lift vs baseline."""
    assert DEFAULT_SUITE_PATH.is_file(), f"Missing frozen suite: {DEFAULT_SUITE_PATH}"
    suite = json.loads(DEFAULT_SUITE_PATH.read_text(encoding="utf-8"))

    # Verify suite integrity hash
    saved_sha = suite["suite_sha256"]
    body_without_sha = {k: v for k, v in suite.items() if k != "suite_sha256"}
    computed_sha = "sha256:" + hashlib.sha256(
        json.dumps(body_without_sha, sort_keys=True, ensure_ascii=False).encode("utf-8")
    ).hexdigest()
    assert saved_sha == computed_sha

    # Verify strict dev vs acceptance separation and PFGC exclusion
    reg = suite["exposure_register"]
    assert reg["clean_separation"] is True
    assert reg["overlap"] == []
    assert set(reg["development_issuers"]) == set(DEV_ISSUERS)
    assert set(reg["acceptance_issuers"]) == set(ACCEPTANCE_ISSUERS)
    assert not (set(reg["development_issuers"]) & set(reg["acceptance_issuers"]))
    all_iss = set(reg["development_issuers"]) | set(reg["acceptance_issuers"])
    assert not (RESERVED_EXCLUDED & all_iss)
    assert suite["intent_count"] == 60
    assert suite["bilingual_request_count"] == 120

    report = run_pilot_qualification(suite)
    assert report["release_gate_passed"] is True
    assert report["en_vi_plan_parity"]["rate"] == 1.0
    assert report["en_vi_plan_parity"]["matched"] == 60

    # Zero false VERIFIED on BOTH independent acceptance and development sets!
    acc = report["fisco"]["acceptance"]
    dev = report["fisco"]["development"]
    assert acc["false_verified_count"] == 0
    assert dev["false_verified_count"] == 0
    assert acc["correct_evidence_backed_rate"] == 1.0
    assert dev["correct_evidence_backed_rate"] == 1.0
    assert acc["justified_abstentions"] >= 14
    assert acc["alce_mean_citation_precision"] == 1.0
    assert acc["alce_mean_claim_coverage"] == 1.0
    assert acc["p95_latency_ms"] is not None
    assert acc["estimated_cost_usd"] == 0.0

    # Paired issuer-cluster 95% CI strictly positive over document-matched chunk-RAG baseline!
    delta = report["paired_acceptance_delta_fully_supported_correct"]
    assert delta["clusters"] == 6
    assert delta["mean_delta"] > 0.5
    assert delta["ci_95"][0] > 0.5


def _staging_fixtures_with_ambiguous_delta() -> dict[str, bytes]:
    """Pinned fixtures including AAPL + two 'Delta' SEC issuers (DAL and DLT) to exercise cold SEC lookup
    and ambiguous issuer selection in staging without any live network calls."""
    base = build_pinned_12_issuer_corpus()
    tickers = json.loads(base[SECEdgarClient.TICKER_MAP_URL].decode("utf-8"))
    next_i = len(tickers)
    tickers[str(next_i)] = {"cik_str": 27904, "ticker": "DAL", "title": "DELTA AIR LINES, INC."}
    tickers[str(next_i + 1)] = {"cik_str": 1234567, "ticker": "DLT", "title": "DELTA APPAREL, INC."}
    base[SECEdgarClient.TICKER_MAP_URL] = json.dumps(tickers, sort_keys=True).encode("utf-8")

    dal_acc_q1 = "0000027904-25-000010"
    dal_acc_q2 = "0000027904-25-000042"
    dal_sub = {
        "cik": "0000027904",
        "name": "DELTA AIR LINES, INC.",
        "tickers": ["DAL"],
        "filings": {
            "recent": {
                "accessionNumber": [dal_acc_q2, dal_acc_q1],
                "filingDate": ["2025-07-10", "2025-04-10"],
                "reportDate": ["2025-06-30", "2025-03-31"],
                "acceptanceDateTime": ["2025-07-10T16:00:00.000Z", "2025-04-10T16:00:00.000Z"],
                "form": ["10-Q", "10-Q"],
                "primaryDocument": ["dal-20250630.htm", "dal-20250331.htm"],
                "items": [[], []],
                "primaryDocDescription": ["10-Q", "10-Q"],
            },
            "files": [],
        },
    }
    dal_facts = {
        "cik": 27904,
        "entityName": "DELTA AIR LINES, INC.",
        "facts": {
            "us-gaap": {
                "RevenueFromContractWithCustomerExcludingAssessedTax": {
                    "label": "Operating Revenue",
                    "units": {
                        "USD": [
                            {"start": "2025-01-01", "end": "2025-03-31", "val": 14040000000, "accn": dal_acc_q1, "fy": 2025, "fp": "Q1", "form": "10-Q", "filed": "2025-04-10"},
                            {"start": "2025-04-01", "end": "2025-06-30", "val": 16648000000, "accn": dal_acc_q2, "fy": 2025, "fp": "Q2", "form": "10-Q", "filed": "2025-07-10"},
                        ]
                    },
                },
                "OperatingIncomeLoss": {
                    "label": "Operating Income",
                    "units": {
                        "USD": [
                            {"start": "2025-01-01", "end": "2025-03-31", "val": 569000000, "accn": dal_acc_q1, "fy": 2025, "fp": "Q1", "form": "10-Q", "filed": "2025-04-10"},
                            {"start": "2025-04-01", "end": "2025-06-30", "val": 2100000000, "accn": dal_acc_q2, "fy": 2025, "fp": "Q2", "form": "10-Q", "filed": "2025-07-10"},
                        ]
                    },
                },
                "NetCashProvidedByUsedInOperatingActivities": {
                    "label": "Operating Cash Flow",
                    "units": {
                        "USD": [
                            {"start": "2025-01-01", "end": "2025-03-31", "val": 2400000000, "accn": dal_acc_q1, "fy": 2025, "fp": "Q1", "form": "10-Q", "filed": "2025-04-10"},
                            {"start": "2025-01-01", "end": "2025-06-30", "val": 4280000000, "accn": dal_acc_q2, "fy": 2025, "fp": "Q2", "form": "10-Q", "filed": "2025-07-10"},
                        ]
                    },
                },
                "PaymentsToAcquirePropertyPlantAndEquipment": {
                    "label": "Capital Expenditures",
                    "units": {
                        "USD": [
                            {"start": "2025-01-01", "end": "2025-03-31", "val": 1100000000, "accn": dal_acc_q1, "fy": 2025, "fp": "Q1", "form": "10-Q", "filed": "2025-04-10"},
                            {"start": "2025-01-01", "end": "2025-06-30", "val": 2250000000, "accn": dal_acc_q2, "fy": 2025, "fp": "Q2", "form": "10-Q", "filed": "2025-07-10"},
                        ]
                    },
                },
            }
        },
    }
    base["https://data.sec.gov/submissions/CIK0000027904.json"] = json.dumps(dal_sub, sort_keys=True).encode("utf-8")
    base["https://data.sec.gov/api/xbrl/companyfacts/CIK0000027904.json"] = json.dumps(dal_facts, sort_keys=True).encode("utf-8")
    base[f"https://www.sec.gov/Archives/edgar/data/27904/{dal_acc_q1.replace('-', '')}/dal-20250331.htm"] = b"<html><body><p>Delta Q1</p></body></html>"
    base[f"https://www.sec.gov/Archives/edgar/data/27904/{dal_acc_q2.replace('-', '')}/dal-20250630.htm"] = b"<html><body><p>Delta Q2</p></body></html>"
    return base


def test_p4_4_staging_cold_retrieval_ambiguous_issuer_chart_nav_reopen_revision_and_excel_recalc(tmp_path: Path):
    """Full staging pilot journey:
    1. Cold SEC retrieval (empty cache -> populated immutable sha256 blobs).
    2. Ambiguous issuer 'Delta' -> PARTIAL rev 1 -> select DAL -> VERIFIED rev 2 preserving period/lang/cutoff/window.
    3. Chart-to-source navigation via chart_spec['why_this_number'] with reopenable locators.
    4. Reopening earlier Revision 1 vs Revision 2 (persisted in PostgreSQL when FILINGSCOPE_TEST_DATABASE_URL is set).
    5. Native headless LibreOffice recalculation when FILINGSCOPE_REQUIRE_LIBREOFFICE=1.
    """
    cache_root = tmp_path / "cold_sec"
    assert not (cache_root / "cache" / "sha256").exists()

    svc = LiveSecService(root=cache_root, client=FakeSecClient(_staging_fixtures_with_ambiguous_delta()))
    store = InMemoryComparisonStore()

    # 1. Cold SEC retrieval + ambiguous issuer ("Delta") in Vietnamese for Q2 FY2025!
    rev1 = store.create_comparison(
        svc,
        issuers=["AAPL", "Delta"],
        kpis=("free_cash_flow", "operating_margin"),
        knowledge_as_of="2026-03-31",
        display_quarters=4,
        revision_policy="AS_REPORTED",
        requested_period="Q2 FY2025",
        language="vi",
    )
    # Cold cache is now populated with verified sha256 blobs
    blobs_after_cold = list((cache_root / "cache" / "sha256").glob("*.blob"))
    assert len(blobs_after_cold) >= 2
    assert rev1["status"] == "PARTIAL"
    assert rev1["revision_number"] == 1
    assert rev1["requested_cells"] == 4
    assert rev1["verified_cells"] == 2
    assert rev1["status_label"] == "PARTIAL · 2/4 cells"
    assert len(rev1["pending_disambiguations"]) == 1
    cand_ciks = {c["cik"] for c in rev1["pending_disambiguations"][0]["candidates"]}
    assert "0000027904" in cand_ciks

    # 2. Ambiguous issuer selection -> creates Revision 2 preserving period, language, cutoff, and window!
    rev2 = store.select_issuer(svc, rev1["comparison_id"], query="Delta", selected_cik="0000027904")
    assert rev2["revision_number"] == 2
    assert rev2["status"] == "VERIFIED"
    assert rev2["verified_cells"] == 4
    assert rev2["requested_cells"] == 4
    assert rev2["status_label"] == "VERIFIED · 4/4 cells"
    assert rev2["requested_period"] == "Q2 FY2025"
    assert rev2["language"] == "vi"
    assert rev2["knowledge_as_of"] == "2026-03-31"
    assert rev2["display_quarters"] == 4

    # 3. Chart-to-source navigation: every verified cell in rev2 resolves in chart_spec['why_this_number'] to reopenable filings!
    grid2 = rev2["grid"]
    why_map = grid2["chart_spec"]["why_this_number"]
    verified_cells = [c for c in grid2["cells"] if c.get("status") == "verified"]
    assert len(verified_cells) == 4
    for vc in verified_cells:
        why = why_map[vc["cell_id"]]
        assert why["operands"], f"Missing operands in why_this_number for {vc['cell_id']}"
        assert all(op.get("accession") and op.get("url") for op in why["operands"])
    ok_src, miss_src = verify_reopenable_evidence(grid2["sources"])
    assert ok_src and not miss_src

    # 4. Reopen Revision 1 from memory AND persist + reopen both revisions in real PostgreSQL when configured!
    reopened_mem = store.get_comparison(rev1["comparison_id"], revision_number=1)
    assert reopened_mem is not None
    assert reopened_mem["status"] == "PARTIAL"
    assert reopened_mem["evidence_fingerprint"] == rev1["evidence_fingerprint"]

    dsn = os.getenv("FILINGSCOPE_TEST_DATABASE_URL")
    if dsn:
        from starlette.testclient import TestClient

        from src.enterprise.auth_rbac import EnterprisePrincipal
        from src.enterprise.pilot_api import PilotConfig, create_app
        from src.enterprise.postgres import PilotStore

        pg_store = PilotStore(dsn)
        workspace = "staging-" + uuid.uuid4().hex[:12]
        pg_store.migrate(workspace)
        principal = EnterprisePrincipal(
            subject="staging-analyst",
            email="staging@fisco.test",
            workspace_id=workspace,
            role="analyst",
            issuer="http://127.0.0.1:19080",
        )
        try:
            payload1 = {**rev1, "cells": rev1["grid"]["cells"], "sources": rev1["grid"]["sources"]}
            payload2 = {**rev2, "cells": rev2["grid"]["cells"], "sources": rev2["grid"]["sources"]}
            saved1 = pg_store.save_comparison_revision(
                principal,
                comparison_id=rev1["comparison_id"],
                title="Staging Comparison",
                knowledge_as_of=rev1["knowledge_as_of"],
                requested_issuers=rev1["requested_issuers"],
                kpis=rev1["kpis"],
                status=rev1["status"],
                evidence_fingerprint=rev1["evidence_fingerprint"],
                issuer_statuses=rev1["issuer_statuses"],
                result_payload=payload1,
                chart_spec=rev1["grid"]["chart_spec"],
            )
            saved2 = pg_store.save_comparison_revision(
                principal,
                comparison_id=rev2["comparison_id"],
                title="Staging Comparison",
                knowledge_as_of=rev2["knowledge_as_of"],
                requested_issuers=rev2["requested_issuers"],
                kpis=rev2["kpis"],
                status=rev2["status"],
                evidence_fingerprint=rev2["evidence_fingerprint"],
                issuer_statuses=rev2["issuer_statuses"],
                result_payload=payload2,
                chart_spec=rev2["grid"]["chart_spec"],
            )
            # Reopen BOTH Revision 1 and Revision 2 via Pilot HTTP API over PostgreSQL!
            pg_store.grant_membership(workspace, "http://127.0.0.1:19080", "analyst", "analyst")
            token = pg_store.open_session(
                workspace,
                "http://127.0.0.1:19080",
                "analyst",
                "analyst@fisco.test",
                datetime.now(UTC) + timedelta(minutes=10),
            )
            cfg = PilotConfig(
                workspace, "http://127.0.0.1:8765", "http://127.0.0.1:19080",
                "staging-client", "staging-secret", "f" * 48, cache_root,
            )
            with TestClient(
                create_app(cfg, pg_store),
                base_url=cfg.public_origin,
                headers={"Origin": cfg.public_origin},
            ) as client:
                client.cookies.set("filingscope_session", token)

                r_ui = client.get("/")
                assert r_ui.status_code == 200
                r_js = client.get("/pilot/pilot.js")
                assert r_js.status_code == 200
                api_base = f"/api/v1/workspaces/{workspace}/comparisons/{rev1['comparison_id']}"
                r_get1 = client.get(f"{api_base}/revisions/{saved1['revision_id']}")
                assert r_get1.status_code == 200
                assert r_get1.json()["status"] == "PARTIAL"
                assert r_get1.json()["evidence_fingerprint"] == rev1["evidence_fingerprint"]

                r_get2 = client.get(f"{api_base}/revisions/{saved2['revision_id']}")
                assert r_get2.status_code == 200
                assert r_get2.json()["status"] == "VERIFIED"
                assert r_get2.json()["evidence_fingerprint"] == rev2["evidence_fingerprint"]

                r_xlsx = client.get(f"{api_base}/revisions/{saved2['revision_id']}/export.xlsx")
                assert r_xlsx.status_code == 200
                assert r_xlsx.content.startswith(b"PK")
        finally:
            with pg_store.connection() as db:
                db.execute("DELETE FROM comparison_revisions WHERE workspace_id=%s", (workspace,))
                db.execute("DELETE FROM comparisons WHERE workspace_id=%s", (workspace,))
                db.execute("DELETE FROM evidence_ledgers WHERE workspace_id=%s", (workspace,))
                db.execute("DELETE FROM audit_log WHERE workspace_id=%s", (workspace,))
                db.execute("DELETE FROM workspaces WHERE workspace_id=%s", (workspace,))

    # 5. Export Revision 2 to Excel & recalculate (enforcing native headless LibreOffice when FILINGSCOPE_REQUIRE_LIBREOFFICE=1!)
    req_lo = os.environ.get("FILINGSCOPE_REQUIRE_LIBREOFFICE") == "1"
    xlsx_bytes = export_peer_grid_xlsx(grid2)
    recalc = verify_workbook_against_grid(xlsx_bytes, grid2, require_libreoffice=req_lo)
    assert recalc["passed"] is True, f"Staging Excel recalc mismatches: {recalc['mismatches']}"
    assert recalc["mismatch_count"] == 0
    assert recalc["formulas_evaluated"] == 4

    # 6. Verify pilot UI assets expose 'Why this number?' / 'Vì sao ra số này?' & revision controls
    pilot_js = Path("src/research_ui/pilot/pilot.js").read_text(encoding="utf-8")
    assert "why_this_number" in pilot_js or "Vì sao" in pilot_js or "Why this number" in pilot_js
