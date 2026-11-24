"""M9 & M10 acceptance tests: OIDC/RBAC workspace isolation, administrator-only hosted models, cross-process single EDGAR owner, durable job crash recovery, backup/restore onto fresh host, and M10 coverage/chaos/load harness."""

from __future__ import annotations

import json
import time
from pathlib import Path

import pytest

from src.enterprise.auth_rbac import (
    AuthenticationError,
    AuthorizationError,
    WorkspacePolicyStore,
    enforce_workspace_permission,
    sign_hs256_oidc_token,
    verify_oidc_id_token,
)
from src.enterprise.job_queue import SingleAcquisitionOwner
from src.evaluation.m10_harness import (
    REFERENCE_LABEL_INDEPENDENT,
    REFERENCE_LABEL_SCRIPT,
    build_exposure_register,
    evaluate_peer_grid_coverage,
    run_concurrent_warm_workload,
    run_simulated_freshness_and_recovery_suite,
)
from src.ingestion.sec_client import SECEdgarClient
from src.runtime.live_sec import LiveSecService
from src.runtime.weekly_brief import WeeklyBriefStore
from tests.test_live_sec_service import FakeSecClient, TICKER_MAP_FIXTURE
from tests.test_m7_peer_grid import (
    PEPSI_2024_FACTS,
    PEPSI_2024_SUBMISSIONS,
    PEPSI_Q1_2024_HTML,
    PEPSI_Q2_2024_HTML,
    PEPSI_Q2_2024_UNRELATED_AMEND_HTML,
    _build_12_quarter_issuer_fixtures,
)


def test_m9_oidc_rbac_workspace_isolation_and_admin_only_hosted_models(tmp_path: Path) -> None:
    secret = "test-oidc-hs256-secret-key"
    now = time.time()

    def _tok(role: str, ws: str, exp_offset: int = 3600) -> str:
        return sign_hs256_oidc_token(
            {
                "iss": "https://idp.acme.example",
                "aud": "filingscope-pilot",
                "sub": f"user-{role}-{ws}",
                "email": f"{role}@{ws}.example",
                "workspace_id": ws,
                "role": role,
                "exp": now + exp_offset,
            },
            secret=secret,
        )

    # Expired token & tampered token MUST fail authentication
    with pytest.raises(AuthenticationError):
        verify_oidc_id_token(_tok("analyst", "ws-a", exp_offset=-10), expected_issuer="https://idp.acme.example", expected_audience="filingscope-pilot", hs256_secret=secret, now_epoch=now)
    with pytest.raises(AuthenticationError):
        verify_oidc_id_token(_tok("analyst", "ws-a") + "tampered", expected_issuer="https://idp.acme.example", expected_audience="filingscope-pilot", hs256_secret=secret, now_epoch=now)

    viewer = verify_oidc_id_token(_tok("viewer", "ws-a"), expected_issuer="https://idp.acme.example", expected_audience="filingscope-pilot", hs256_secret=secret, now_epoch=now)
    analyst = verify_oidc_id_token(_tok("analyst", "ws-a"), expected_issuer="https://idp.acme.example", expected_audience="filingscope-pilot", hs256_secret=secret, now_epoch=now)
    reviewer = verify_oidc_id_token(_tok("reviewer", "ws-a"), expected_issuer="https://idp.acme.example", expected_audience="filingscope-pilot", hs256_secret=secret, now_epoch=now)
    admin = verify_oidc_id_token(_tok("administrator", "ws-a"), expected_issuer="https://idp.acme.example", expected_audience="filingscope-pilot", hs256_secret=secret, now_epoch=now)

    # RBAC matrix enforcement
    enforce_workspace_permission(viewer, action="brief:read_approved", target_workspace_id="ws-a")
    with pytest.raises(AuthorizationError):
        enforce_workspace_permission(viewer, action="brief:read_draft", target_workspace_id="ws-a")
    with pytest.raises(AuthorizationError):
        enforce_workspace_permission(analyst, action="brief:approve", target_workspace_id="ws-a")
    enforce_workspace_permission(reviewer, action="brief:approve", target_workspace_id="ws-a")
    # Cross-workspace isolation enforced even for administrator of ws-a!
    with pytest.raises(AuthorizationError):
        enforce_workspace_permission(admin, action="brief:read_approved", target_workspace_id="ws-b")

    # Hosted model setting is strictly administrator-only
    policy_store = WorkspacePolicyStore(tmp_path / "ws_cfg")
    assert policy_store.get_settings("ws-a")["hosted_models_enabled"] is False
    with pytest.raises(AuthorizationError):
        policy_store.set_hosted_models_enabled(analyst, workspace_id="ws-a", enabled=True)
    updated = policy_store.set_hosted_models_enabled(admin, workspace_id="ws-a", enabled=True)
    assert updated["hosted_models_enabled"] is True


def test_m9_single_acquisition_owner_dedupes_and_rate_limits(tmp_path: Path) -> None:
    owner = SingleAcquisitionOwner(tmp_path / "lock", min_interval_seconds=0.05)
    calls = 0

    def _fetch() -> bytes:
        nonlocal calls
        calls += 1
        return b"official-sec-html"

    # First acquisition fetches; duplicate accession is deduplicated!
    data1, dedup1 = owner.acquire_url(accession_key="0000858877-26-000185", fetch_fn=_fetch)
    data2, dedup2 = owner.acquire_url(accession_key="0000858877-26-000185", fetch_fn=_fetch)
    assert data1 == b"official-sec-html" and dedup1 is False
    assert data2 is None and dedup2 is True
    assert calls == 1

    # Second distinct accession enforces min_interval_seconds across calls
    t0 = time.monotonic()
    data3, dedup3 = owner.acquire_url(accession_key="0000858877-26-000132", fetch_fn=_fetch)
    elapsed = time.monotonic() - t0
    assert data3 == b"official-sec-html" and dedup3 is False
    assert calls == 2
    assert elapsed >= 0.04


def test_m9_m10_chaos_100_duplicates_interrupted_job_and_fresh_host_restore(tmp_path: Path) -> None:
    fixtures = {
        SECEdgarClient.TICKER_MAP_URL: json.dumps(TICKER_MAP_FIXTURE).encode("utf-8"),
        "https://data.sec.gov/submissions/CIK0000077476.json": json.dumps(PEPSI_2024_SUBMISSIONS).encode("utf-8"),
        "https://data.sec.gov/api/xbrl/companyfacts/CIK0000077476.json": json.dumps(PEPSI_2024_FACTS).encode("utf-8"),
        "https://www.sec.gov/Archives/edgar/data/77476/000007747624000017/pep-20240323.htm": PEPSI_Q1_2024_HTML,
        "https://www.sec.gov/Archives/edgar/data/77476/000007747624000042/pep-20240615.htm": PEPSI_Q2_2024_HTML,
        "https://www.sec.gov/Archives/edgar/data/77476/000007747624000055/pep-20240615_a.htm": PEPSI_Q2_2024_UNRELATED_AMEND_HTML,
    }

    def _setup_approved_brief(ws_dir: Path, _cache_dir: Path) -> dict:
        svc = LiveSecService(root=ws_dir, client=FakeSecClient(fixtures))
        grid = svc.build_peer_grid(["PEP"], kpis=["operating_cash_flow"], display_quarters=2, knowledge_as_of="2024-08-15")
        bstore = WeeklyBriefStore(ws_dir)
        draft = bstore.create_draft(
            title="Approved PepsiCo Brief",
            workspace_id="ws-pilot",
            author="analyst@acme.com",
            grid=grid,
            alerts=[],
            management_explanations=[],
        )
        bstore.approve_revision(draft["brief_id"], draft["revisions"][0]["revision_id"], reviewer="reviewer@acme.com")
        return draft

    report = run_simulated_freshness_and_recovery_suite(
        work_dir=tmp_path / "chaos",
        approved_brief_setup=_setup_approved_brief,
        duplicate_deliveries=100,
    )
    assert report["monitoring_mode"] == "simulated_arrival"
    assert report["duplicate_deliveries_sent"] == 100
    assert report["visible_alerts_created"] == 1
    assert report["single_visible_alert_passed"] is True
    assert report["interrupted_job_reclaimed"] is True
    assert report["completed_job_status"] == "COMPLETED"
    assert report["approved_briefs_restored"] == 1
    assert report["restore_all_checks_passed"] is True


def test_m10_exposure_register_coverage_stratification_and_concurrent_warm_load(tmp_path: Path) -> None:
    # Exposure register enforces clean separation and distinct script vs independent labels
    reg = build_exposure_register(
        benchmark_id="m10-pilot-2026-11",
        dev_issuers=["0000858877", "0000077476"],
        eval_issuers=["0000320193", "0000789019"],
        reference_label=REFERENCE_LABEL_SCRIPT,
    )
    assert reg["clean_separation"] is True
    assert reg["reference_label"] != REFERENCE_LABEL_INDEPENDENT

    reg_pfgc = build_exposure_register(
        benchmark_id="bad-pfgc",
        dev_issuers=["0001618673"],
        eval_issuers=["0000320193"],
    )
    assert reg_pfgc["clean_separation"] is False
    assert "0001618673" in reg_pfgc["overlap_sealed"]

    # Build a warm 2-issuer × 8-quarter × 8-KPI grid and test coverage stratification + concurrent warm load!
    fixtures = {
        SECEdgarClient.TICKER_MAP_URL: json.dumps(TICKER_MAP_FIXTURE).encode("utf-8"),
        **_build_12_quarter_issuer_fixtures(cik=858877, ticker="CSCO", title="CISCO SYSTEMS, INC.", quarter_days=91),
        **_build_12_quarter_issuer_fixtures(cik=77476, ticker="PEP", title="PEPSICO INC", quarter_days=84),
    }
    svc = LiveSecService(root=tmp_path / "m10_load", client=FakeSecClient(fixtures))
    warm_grid = svc.build_peer_grid(["CSCO", "PEP"], display_quarters=8, history_quarters=12, knowledge_as_of="2025-06-01")

    cov = evaluate_peer_grid_coverage([warm_grid], stratified_sample_size=40)
    assert cov["requested_cells_total"] == 128  # 2 issuers × 8 quarters × 8 KPIs
    assert cov["counts"]["released_total"] == 128
    assert cov["counts"]["derived"] > 0
    assert cov["stratified_audit_sample_size"] == 40
    assert cov["stratified_counts"]["q4_derived"] > 0
    assert cov["stratified_counts"]["cash_flow"] > 0

    offline_svc = LiveSecService(root=tmp_path / "m10_load", client=None)
    sample_sha = warm_grid["sources"][0]["content_sha256"][7:]
    blob_path = offline_svc.cache.root / "sha256" / f"{sample_sha}.blob"
    bstore = WeeklyBriefStore(tmp_path / "m10_load_briefs")

    load_rep = run_concurrent_warm_workload(
        warm_grid_fn=lambda: offline_svc.build_peer_grid(["CSCO", "PEP"], display_quarters=8, history_quarters=12, knowledge_as_of="2025-06-01"),
        open_evidence_fn=lambda: blob_path.read_bytes(),
        brief_fn=lambda: bstore.create_draft(
            title="Load Test Brief",
            workspace_id="ws-load",
            author="load@acme.com",
            grid=warm_grid,
            alerts=[],
            management_explanations=[],
        ),
        concurrency=4,
        total_grid_requests=8,
        total_brief_requests=4,
    )
    assert load_rep["failures"] == 0
    assert load_rep["warm_grid_under_2s_p95"] is True
    assert load_rep["provider_spend_usd"] == 0.0
