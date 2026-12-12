"""PostgreSQL pilot integration contract. Uses a disposable PostgreSQL database."""

from __future__ import annotations

import hashlib
import os
import uuid
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

pytest.importorskip("psycopg")
pytest.importorskip("authlib")

from starlette.testclient import TestClient

from src.enterprise.pilot_api import PilotConfig, create_app
from src.enterprise.postgres import Conflict, LostLease, PilotStore


@pytest.fixture()
def pilot(tmp_path: Path):
    dsn = os.getenv("FILINGSCOPE_TEST_DATABASE_URL")
    if not dsn:
        pytest.skip("FILINGSCOPE_TEST_DATABASE_URL is required for PostgreSQL integration")
    store = PilotStore(dsn)
    workspace = "test-" + uuid.uuid4().hex[:16]
    store.migrate(workspace)
    config = PilotConfig(
        workspace, "http://127.0.0.1:8765", "http://127.0.0.1:19080", "test-client",
        "test-secret", "f" * 48, tmp_path,
    )
    try:
        yield store, config
    finally:
        with store.connection() as db:
            db.execute("DELETE FROM audit_log WHERE workspace_id=%s", (workspace,))
            db.execute("DELETE FROM workspaces WHERE workspace_id=%s", (workspace,))


def test_postgres_deduplicates_and_fences_an_expired_lease(pilot) -> None:
    store, config = pilot
    workspace = config.workspace
    with ThreadPoolExecutor(max_workers=8) as pool:
        ids = list(pool.map(lambda _: store.enqueue(workspace, "grid", {"cik": "0000858877"}, "same")["job_id"], range(32)))
    assert len(set(ids)) == 1
    with pytest.raises(Conflict):
        store.enqueue(workspace, "grid", {"cik": "0000077476"}, "same")
    first = store.claim(workspace, "old-worker", lease_seconds=0)
    replacement = store.claim(workspace, "new-worker")
    assert first["job_id"] == replacement["job_id"] and first["lease_token"] != replacement["lease_token"]
    assert not store.renew(first)
    assert store.renew(replacement)
    with pytest.raises(LostLease):
        store.finish(first, {"wrong": True}, {})
    assert not store.fail(first, "expired owner", retry=False)
    store.finish(replacement, {"value": "correct"}, {"trace_id": replacement["job_id"]})
    assert store.job(workspace, ids[0])["result_json"] == {"value": "correct"}


def _browser(store: PilotStore, config: PilotConfig, role: str) -> TestClient:
    store.grant_membership(config.workspace, config.oidc_issuer, role, role)
    token = store.open_session(
        config.workspace, config.oidc_issuer, role, f"{role}@example.test",
        datetime.now(UTC) + timedelta(minutes=10),
    )
    transport = TestClient(create_app(config, store), base_url=config.public_origin,
                           headers={"Origin": config.public_origin})
    transport.cookies.set("filingscope_session", token)
    return transport


def test_http_review_persists_approval_and_blocks_mismatched_edits(pilot) -> None:
    store, config = pilot
    root = config.cache_root
    raw = b"official-cached-development-fixture"
    digest = hashlib.sha256(raw).hexdigest()
    blob = root / "cache" / "sha256" / f"{digest}.blob"
    blob.parent.mkdir(parents=True)
    blob.write_bytes(raw)
    main_source = {"id": "assets-cell", "accession": "0000858877-26-000185",
                   "content_sha256": "sha256:" + digest,
                   "url": "https://www.sec.gov/Archives/edgar/data/858877/example.htm"}
    grid = {
        "cells": [{
            "cell_id": "c1", "cik": "0000858877", "ticker": "CSCO", "company": "Cisco Systems",
            "metric_id": "total_assets", "fiscal_period": "Q1 FY2027", "display_value": "USD 129,458 million",
            "value": "129458000000", "unit": "USD", "status": "verified", "source_ids": ["assets-cell"],
        }],
        "sources": [main_source], "knowledge_as_of": "2026-11-24", "evidence_fingerprint": "sha256:fixture",
    }
    brief = store.prepare_brief(title="Peer review", workspace_id=config.workspace,
                                author="analyst", grid=grid, alerts=[], management_explanations=[])
    with store.connection() as db:
        store.save_brief(db, brief)
    path = f"/api/v1/workspaces/{config.workspace}/briefs/{brief['brief_id']}"
    with _browser(store, config, "analyst") as analyst, _browser(store, config, "reviewer") as reviewer, _browser(store, config, "viewer") as viewer:
        original = analyst.get(path).json()["active_revision"]
        assert viewer.get(path).status_code == 404
        approval = path + f"/revisions/{original['revision_id']}/approve"
        body = {"evidence_fingerprint": original["evidence_fingerprint"]}
        assert analyst.post(approval, json=body).status_code == 403
        assert reviewer.post(approval, json=body, headers={"Origin": "http://127.0.0.1:9999"}).status_code == 403
        assert reviewer.post(approval, json=body).status_code == 200
        assert reviewer.post(approval, json=body).status_code == 200
        editing = analyst.post(path + "/revisions", json={
            "base_revision": original["revision_id"],
            "edits": [{"sentence_id": "s_1", "text": "Cisco Systems total assets were USD 700 million."}],
        })
        assert editing.status_code == 201
        bad = editing.json()
        assert bad["status"] == "RECHECK_FAILED"
        assert reviewer.post(path + f"/revisions/{bad['revision_id']}/approve", json={
            "evidence_fingerprint": bad["evidence_fingerprint"],
        }).status_code == 400
        visible = viewer.get(path).json()
        assert visible["active_revision"]["revision_id"] == original["revision_id"]
        assert viewer.get(path + "/evidence/assets-cell").json()["sources"][0]["content_sha256"] == "sha256:" + digest
        assert viewer.get(path + "/export/xlsx").content.startswith(b"PK")
        assert viewer.get(path + "/export/html").status_code == 200
        other = path.replace(config.workspace, "another-workspace")
        assert viewer.get(other).status_code == 404
        assert len(store.alerts(config.workspace)) == 1


def test_research_request_ledger_and_basis(pilot):
    from types import SimpleNamespace

    from src.enterprise.pilot_worker import PilotWorker

    store, config = pilot
    store.migrate(config.workspace)
    received = []

    def answer(question, **kwargs):
        received.append(kwargs)
        return {"status": "VERIFIED", "answer": question, "sources": [{"value": "100"}]}

    service = SimpleNamespace(client=None, answer_live_question=answer)
    worker = PilotWorker(store, service, config.workspace, vn_provider=SimpleNamespace(answer_question=answer))
    base = f"/api/v1/workspaces/{config.workspace}"
    with _browser(store, config, "analyst") as client:
        for market in ("VN_HOSE", "US_SEC"):
            body = {"market": market, "question": "Revenue FY2023?", "language": "en"}
            if market == "VN_HOSE":
                body["scope"] = "parent"
            result = client.post(base + "/research/query", json=body, headers={"Idempotency-Key": market})
            assert result.status_code == 202, result.text
            job = result.json()["job_id"]
            assert worker.run_one()
            row = client.get(base + "/jobs/" + job).json()["result_json"]
            assert row["request_id"] == job
            assert store.get_evidence_ledger(config.workspace, row["evidence_fingerprint"])["request_id"] == job
            path = base + f"/research/{job}/evidence/1"
            assert client.get(path).json()["source"]["value"] == "100"
            assert client.get(path.replace(config.workspace, "other")).status_code == 404
    assert received[0]["requested_scope"] == "parent"
