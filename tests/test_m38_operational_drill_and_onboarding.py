"""M38 Operational Drill (OIDC/RBAC, backup/restore, idempotency, retry-no-double-approve) & 6-Issuer Onboarding Rehearsal.

Strictly disjoint from ALL sealed sets (PFGC, CTG, FRT, REE, SAB, VND, VPB) and dev suites.
"""

from __future__ import annotations

import json
from pathlib import Path

import openpyxl  # type: ignore[import-untyped]
import pytest

from src.enterprise.auth_rbac import (
    AuthenticationError,
    AuthorizationError,
    WorkspacePolicyStore,
    enforce_workspace_permission,
    sign_hs256_oidc_token,
    verify_oidc_id_token,
)
from src.enterprise.backup_restore import create_verified_backup, restore_and_verify_backup
from src.research.corpus_map import CorpusMap
from src.research.filing_scope import FilingScope
from src.runtime.credit_review_memo import (
    CreditReviewMetricRow,
    CreditReviewRequest,
    ManagementReason,
    SourceLocator,
    approve_credit_review_memo,
    build_credit_review_memo,
    export_credit_review_workbook,
    verify_reopened_memo,
)

# Sealed sets that MUST NEVER be touched during M34-M40 onboarding or tuning
_SEALED_ISSUERS = frozenset({"PFGC", "CTG", "FRT", "REE", "SAB", "VND", "VPB"})
_ONBOARDING_6_ISSUERS = (
    # 3 new US_SEC issuers (disjoint from FinanceBench Dev60, FinRank DVN/EOG, and sealed PFGC)
    ("US_SEC", "AAPL", "Apple Inc.", "USD million", "FY2023", "FY2024", "383285", "391035", "en"),
    ("US_SEC", "WMT", "Walmart Inc.", "USD million", "FY2024", "FY2025", "648125", "680985", "en"),
    ("US_SEC", "COST", "Costco Wholesale Corp.", "USD million", "FY2023", "FY2024", "242290", "254453", "en"),
    # 3 new VN_HOSE issuers (disjoint from VN sealed CTG/FRT/REE/SAB/VND/VPB)
    ("VN_HOSE", "VNM", "Vinamilk", "VND billion", "FY2023", "FY2024", "60369", "61783", "vi"),
    ("VN_HOSE", "GAS", "PetroVietnam Gas", "VND billion", "FY2023", "FY2024", "89954", "103564", "vi"),
    ("VN_HOSE", "PNJ", "Phu Nhuan Jewelry", "VND billion", "FY2023", "FY2024", "33137", "37823", "vi"),
)


def test_m38_drill_01_oidc_rbac_and_hosted_policy_toggle(tmp_path: Path) -> None:
    secret = "m38-drill-hs256-secret-key-32bytes!"
    now = 1_800_000_000.0

    # Missing / malformed / expired token fails closed
    with pytest.raises(AuthenticationError):
        verify_oidc_id_token("", expected_issuer="https://idp.fisco.local", expected_audience="fisco-api", hs256_secret=secret, now_epoch=now)
    with pytest.raises(AuthenticationError):
        verify_oidc_id_token("Bearer not-a-jwt", expected_issuer="https://idp.fisco.local", expected_audience="fisco-api", hs256_secret=secret, now_epoch=now)

    analyst_tok = sign_hs256_oidc_token(
        {
            "iss": "https://idp.fisco.local",
            "aud": "fisco-api",
            "sub": "analyst_1",
            "email": "analyst1@bank.vn",
            "workspace_id": "ws_credit",
            "role": "analyst",
            "exp": now + 3600,
        },
        secret=secret,
    )
    admin_tok = sign_hs256_oidc_token(
        {
            "iss": "https://idp.fisco.local",
            "aud": "fisco-api",
            "sub": "admin_1",
            "email": "admin1@bank.vn",
            "workspace_id": "ws_credit",
            "role": "administrator",
            "exp": now + 3600,
        },
        secret=secret,
    )
    analyst = verify_oidc_id_token(
        f"Bearer {analyst_tok}",
        expected_issuer="https://idp.fisco.local",
        expected_audience="fisco-api",
        hs256_secret=secret,
        now_epoch=now,
    )
    admin = verify_oidc_id_token(
        f"Bearer {admin_tok}",
        expected_issuer="https://idp.fisco.local",
        expected_audience="fisco-api",
        hs256_secret=secret,
        now_epoch=now,
    )

    # Analyst CANNOT toggle hosted models or access another workspace
    store = WorkspacePolicyStore(tmp_path)
    assert store.get_settings("ws_credit")["hosted_models_enabled"] is False
    with pytest.raises(AuthorizationError):
        store.set_hosted_models_enabled(analyst, workspace_id="ws_credit", enabled=True)
    with pytest.raises(AuthorizationError):
        enforce_workspace_permission(analyst, action="brief:read_draft", target_workspace_id="ws_other")

    # Admin CAN toggle hosted models and state persists across reload
    store.set_hosted_models_enabled(admin, workspace_id="ws_credit", enabled=True)
    reloaded = WorkspacePolicyStore(tmp_path)
    assert reloaded.get_settings("ws_credit")["hosted_models_enabled"] is True


def test_m38_drill_02_backup_restore_integrity_and_tamper_detection(tmp_path: Path) -> None:
    ws_dir = tmp_path / "ws"
    cache_dir = tmp_path / "cache"
    backup_dir = tmp_path / "backup"
    restore_ws = tmp_path / "restore_ws"
    restore_cache = tmp_path / "restore_cache"
    ws_dir.mkdir()
    (cache_dir / "sha256").mkdir(parents=True)
    (cache_dir / "urls").mkdir(parents=True)

    (ws_dir / "workspace_config.json").write_text(json.dumps({"hosted_models_enabled": False}), encoding="utf-8")
    (ws_dir / "briefs.json").write_text(json.dumps({"briefs": {}}), encoding="utf-8")
    (cache_dir / "sha256" / ("a" * 64)).write_bytes(b"canonical filing bytes")

    manifest = create_verified_backup(workspace_dir=ws_dir, source_cache_dir=cache_dir, backup_dir=backup_dir)
    assert manifest["file_count"] >= 3

    restored = restore_and_verify_backup(
        backup_dir=backup_dir,
        target_workspace_dir=restore_ws,
        target_cache_dir=restore_cache,
    )
    assert restored["files_verified"] == manifest["file_count"]
    assert restored["all_checks_passed"] is True
    assert (restore_ws / "workspace_config.json").is_file()

    # Tampering with a backed-up state file MUST fail verification on restore!
    (backup_dir / "state" / "workspace_config.json").write_text('{"tampered": true}', encoding="utf-8")
    with pytest.raises(ValueError, match="integrity check failed"):
        restore_and_verify_backup(
            backup_dir=backup_dir,
            target_workspace_dir=tmp_path / "restore_ws_2",
            target_cache_dir=tmp_path / "restore_cache_2",
        )


def test_m38_drill_03_approval_retry_idempotency_and_reopen_stability(tmp_path: Path) -> None:
    req = CreditReviewRequest(
        market="US_SEC",
        issuer="AAPL",
        prior_period="FY2023",
        current_period="FY2024",
        knowledge_as_of="2025-03-01",
        language="en",
    )
    rows = (
        CreditReviewMetricRow(
            metric_id="revenue",
            label="Total Net Sales",
            prior_value="383285",
            current_value="391035",
            abs_delta="7750",
            pct_delta="2.02%",
            unit="USD million",
            scope="consolidated",
            status="VERIFIED",
            source_locators=(
                SourceLocator(role="current_operand", document_id="AAPL_2024_10K", page_1based=31, raw_value="391,035"),
            ),
        ),
    )
    memo_1 = build_credit_review_memo(req, rows)
    memo_2 = build_credit_review_memo(req, rows)
    assert memo_1.evidence_fingerprint == memo_2.evidence_fingerprint

    approved = approve_credit_review_memo(memo_1, reviewer_id="rev_01", approved_at="2025-03-02T10:00:00Z")
    # Simulated retry on the exact same approval payload must produce identical pinned fingerprint & decision
    approved_retry = approve_credit_review_memo(memo_1, reviewer_id="rev_01", approved_at="2025-03-02T10:00:00Z")
    assert approved == approved_retry
    ok, issues = verify_reopened_memo(approved, memo_2)
    assert ok is True and issues == []


def test_m38_onboarding_6_new_public_issuers_3_sec_3_vn_disjoint_from_sealed(tmp_path: Path) -> None:
    """Rehearse onboarding 3 new SEC + 3 new VN issuers (2 periods each) through normal product flow."""
    onboarding_tickers = {row[1] for row in _ONBOARDING_6_ISSUERS}
    assert onboarding_tickers.isdisjoint(_SEALED_ISSUERS), "Onboarding issuers MUST stay strictly disjoint from sealed sets!"
    assert len(_ONBOARDING_6_ISSUERS) == 6

    all_chunks = []
    for market, ticker, company, unit, prior_p, curr_p, prior_v, curr_v, _lang in _ONBOARDING_6_ISSUERS:
        for period, val, fdate in ((prior_p, prior_v, "2024-03-15"), (curr_p, curr_v, "2025-03-15")):
            doc_id = f"{ticker}_{period}_FILING"
            all_chunks.append({
                "chunk_id": f"{doc_id}_p1",
                "document_id": doc_id,
                "doc_name": doc_id,
                "company": company,
                "ticker": ticker,
                "form": "10-K" if market == "US_SEC" else "BCTC_HN",
                "filing_date": fdate,
                "page_number": 0,
                "text": f"{company} ({ticker}) {period} Revenue: {val} {unit}.",
            })

    corpus = CorpusMap.from_chunks(all_chunks)
    for market, ticker, company, unit, prior_p, curr_p, prior_v, curr_v, lang in _ONBOARDING_6_ISSUERS:
        scope = FilingScope.resolve(f"Review {company} ({ticker}) {curr_p} revenue", corpus)
        assert len(scope.documents) == 2, f"Expected 2 period filings for {ticker}, got {scope.documents}"

        req = CreditReviewRequest(
            market=market,  # type: ignore[arg-type]
            issuer=ticker,
            prior_period=prior_p,
            current_period=curr_p,
            knowledge_as_of="2025-04-01",
            language=lang,  # type: ignore[arg-type]
        )
        rows = (
            CreditReviewMetricRow(
                metric_id="revenue",
                label="Revenue",
                prior_value=prior_v,
                current_value=curr_v,
                unit=unit,
                scope="consolidated",
                status="VERIFIED",
                disclosed_reasons=(
                    ManagementReason(
                        source_id=f"{ticker}_{curr_p}_FILING",
                        source_role="filing",
                        page_1based=1,
                        scope="consolidated",
                        quoted_span=f"{company} ({ticker}) {curr_p} Revenue: {curr_v} {unit}.",
                    ),
                ),
                source_locators=(
                    SourceLocator(role="prior_operand", document_id=f"{ticker}_{prior_p}_FILING", page_1based=1, raw_value=prior_v),
                    SourceLocator(role="current_operand", document_id=f"{ticker}_{curr_p}_FILING", page_1based=1, raw_value=curr_v),
                ),
            ),
        )
        memo = build_credit_review_memo(req, rows)
        approved = approve_credit_review_memo(memo, reviewer_id="pilot_reviewer")
        ok, issues = verify_reopened_memo(approved, build_credit_review_memo(req, rows))
        assert ok is True and issues == []

        xlsx = tmp_path / f"{ticker}_memo.xlsx"
        export_credit_review_workbook(approved, xlsx)
        wb = openpyxl.load_workbook(xlsx, data_only=False)
        ws = wb["Credit_Review_Memo"]
        # Verify live Excel formulas (M34 zero/negative-base protected!)
        formulas = [str(cell.value) for row in ws.iter_rows(min_row=10, max_row=14) for cell in row if cell.value is not None]
        assert any(f.startswith("=D") and "-C" in f for f in formulas)
        assert any("N/A (prior=0)" in f for f in formulas)
        wb.close()
