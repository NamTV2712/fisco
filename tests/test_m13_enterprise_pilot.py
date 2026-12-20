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
                body["selected_source_id"] = "public-version"
            result = client.post(base + "/research/query", json=body, headers={"Idempotency-Key": market})
            assert result.status_code == 202, result.text
            job = result.json()["job_id"]
            assert worker.run_one()
            receipt = client.get(base + "/jobs/" + job).json()
            assert receipt["trace_json"]["source_mode"] == ("vn_filings" if market == "VN_HOSE" else "offline_replay")
            row = receipt["result_json"]
            assert row["request_id"] == job
            assert store.get_evidence_ledger(config.workspace, row["evidence_fingerprint"])["request_id"] == job
            path = base + f"/research/{job}/evidence/1"
            assert client.get(path).json()["source"]["value"] == "100"
            assert client.get(path.replace(config.workspace, "other")).status_code == 404
            feedback = base + f"/research/{job}/feedback"
            assert client.post(feedback, json={"category": "wrong_source"}).status_code == 204
            assert client.post(feedback, json={"category": "approve"}).status_code in {400, 422}
            assert client.post(feedback.replace(config.workspace, "other"), json={"category": "helpful"}).status_code == 404
            assert client.get(path).json()["source"]["value"] == "100"
            with store.connection() as db:
                assert db.execute(
                    "SELECT 1 FROM audit_log WHERE workspace_id=%s AND target_id=%s AND action=%s",
                    (config.workspace, job, "research.feedback.wrong_source"),
                ).fetchone()
    assert received[0]["requested_scope"] == "parent"
    assert received[0]["selected_source_id"] == "public-version"


def test_search_requires_a_matching_workspace_generation_and_hash(pilot):
    store, config = pilot
    chunk = uuid.uuid4().hex
    with store.connection() as db:
        db.execute("""INSERT INTO filing_chunks
                   (chunk_id, issuer_id, filing_id, content_sha256, chunk_text)
                   VALUES (%s, 'issuer', 'filing', 'first', 'Revenue statement')""", (chunk,))
        db.execute("INSERT INTO filing_chunk_grants VALUES (%s, 'g1', %s, 'first')",
                   (config.workspace, chunk))

    def search(workspace, generation):
        return store.search_filing_chunks_fts(
            workspace=workspace, generation=generation, market="US_SEC", issuer_id="issuer", query="revenue",
        )

    try:
        assert [r["chunk_id"] for r in search(config.workspace, "g1")] == [chunk]
        assert not search(config.workspace, "g2")
        assert not search("another", "g1")
        with store.connection() as db:
            db.execute("UPDATE filing_chunks SET content_sha256='changed' WHERE chunk_id=%s", (chunk,))
        assert not search(config.workspace, "g1")
    finally:
        with store.connection() as db:
            db.execute("DELETE FROM filing_chunks WHERE chunk_id=%s", (chunk,))


@pytest.mark.skipif(not os.getenv("FISCO_DISPOSABLE_CONTAINER"), reason="Local Docker restore only")
def test_restore_postgres_and_public_filings(pilot, tmp_path, monkeypatch):
    import subprocess
    from dataclasses import replace

    from src.enterprise import pilot_backup
    from src.ingestion.vn_pdf_store import VnPilotCache

    store, config = pilot
    # Exercise actual pg_dump/pg_restore in the dedicated local container.
    container = os.getenv("FISCO_DISPOSABLE_CONTAINER")
    assert container
    restored_db = "restore_" + uuid.uuid4().hex
    docker = ["docker", "exec", container]
    subprocess.run([*docker, "createdb", "-U", "postgres", restored_db], check=True)

    def pg(command, args, store):
        database = store.dsn.rsplit("/", 1)[1]
        if command == "pg_dump":
            with open(args[-1], "wb") as out:
                subprocess.run([*docker, command, "-U", "postgres", *args[:-2], database], stdout=out, check=True)
        else:
            with open(args[-1], "rb") as stream:
                subprocess.run(["docker", "exec", "-i", container, command, "-U", "postgres", "-d",
                                database, *args[:-1]], stdin=stream, check=True)

    monkeypatch.setattr(pilot_backup, "_pg", pg)
    root = tmp_path / "source"
    cache = VnPilotCache(root / "vn-pilot")
    version = cache.versions[0]
    data = b"%PDF-1.4 synthetic backup test"
    _, digest = cache.store_verified_pdf_bytes(data)
    cache.register_official_version(cache.get_event(version.event_id), replace(version, content_sha256=digest))
    sec = root / "cache" / "sha256" / (hashlib.sha256(data).hexdigest() + ".blob")
    sec.parent.mkdir(parents=True)
    sec.write_bytes(data)
    store.save_evidence_ledger(config.workspace, request_id="req", evidence_fingerprint="fp",
                               knowledge_as_of="2024-01-01", snapshot={"source": digest})
    backup = tmp_path / "backup"
    pilot_backup.create_backup(store, root, backup)
    destination = tmp_path / "restored"
    new_store = PilotStore(store.dsn.rsplit("/", 1)[0] + "/" + restored_db)
    pilot_backup.restore_backup(new_store, destination, backup)
    assert new_store.get_evidence_ledger(config.workspace, "fp")["snapshot_json"]["source"] == digest
    assert (destination / sec.relative_to(root)).read_bytes() == data
    view = VnPilotCache.public_view(destination / "vn-pilot")
    assert view.cached_pdf_path(view.get_version(version.version_id)).read_bytes() == data


def test_pilot_market_is_checked_before_enqueue_and_comparison_retries_are_stable(pilot):
    store, config = pilot
    base = f"/api/v1/workspaces/{config.workspace}"
    with _browser(store, config, "analyst") as client:
        headers = {"Idempotency-Key": "compare-1"}
        for path, data in (
            ("/vn/query", {"question": "Revenue?", "market": "US_SEC"}),
            ("/vn/export.xlsx", {"issuers": ["MSFT"], "market": "US_SEC"}),
            ("/comparisons", {"issuers": ["FPT", "VCB"], "market": "VN_HOSE"}),
        ):
            assert client.post(base + path, json=data, headers=headers).status_code == 400
        assert client.get(base + "/vn/evidence/unknown").status_code == 404
        assert not (config.cache_root / "vn-pilot").exists()
        body = {"market": "US_SEC", "issuers": ["CSCO", "MSFT"]}
        first = client.post(base + "/comparisons", json=body, headers=headers)
        retry = client.post(base + "/comparisons", json=body, headers=headers)
        assert first.status_code == retry.status_code == 202
        assert first.json()["job_id"] == retry.json()["job_id"]
        body["issuers"] = ["CSCO", "AAPL"]
        assert client.post(base + "/comparisons", json=body, headers=headers).status_code == 409


def test_comparison_without_title_and_candidate_selection_commit_with_job(pilot):
    from types import SimpleNamespace

    from src.enterprise.pilot_worker import PilotWorker

    store, config = pilot
    workspace = config.workspace
    base = f"/api/v1/workspaces/{workspace}/comparisons"
    match = SimpleNamespace(cik="123", ticker="ABC", title="ABC Inc")

    def resolve(query, **_):
        return SimpleNamespace(status="ambiguous", matches=[match], reason_code="multiple") if query == "ABC" else (
            SimpleNamespace(status="unresolved", reason_code="no_cached_facts")
        )

    worker = PilotWorker(store, SimpleNamespace(client=None, resolve_issuer=resolve), workspace)
    with _browser(store, config, "analyst") as client:
        first = client.post(base, json={"issuers": ["ABC", "XYZ"]}, headers={"Idempotency-Key": "untitled"})
        assert first.status_code == 202
        job_id = first.json()["job_id"]
        assert worker.run_one()
        job = store.job(workspace, job_id)
        assert job["status"] == "COMPLETED"
        result = job["result_json"]
        cid = result["comparison_id"]
        assert result["revision_number"] == 1
        assert store.get_comparison_revision(workspace, cid)["revision_id"] == result["revision_id"]
        url = f"{base}/{cid}/select-issuer"
        for i, (query, cik) in enumerate([("ABC", "999"), ("XYZ", "123"), ("Other", "123")]):
            bad = client.post(url, json={"query": query, "selected_cik": cik}, headers={"Idempotency-Key": f"bad-{i}"})
            assert bad.status_code == 400
        data = {"query": "ABC", "selected_cik": "123"}
        select = client.post(url, json=data, headers={"Idempotency-Key": "select"})
        assert select.status_code == 202
        expired = store.claim(workspace, "expired", lease_seconds=0)
        output, persist = worker.process(expired)
        with pytest.raises(LostLease):
            store.finish(expired, output, {}, persist)
        assert store.get_comparison_revision(workspace, cid)["revision_number"] == 1
        assert worker.run_one()
        saved = store.job(workspace, select.json()["job_id"])
        assert saved["status"] == "COMPLETED"
        assert saved["result_json"]["requested_issuers"] == ["0000000123", "XYZ"]
        assert saved["result_json"]["revision_number"] == 2
        assert store.get_comparison_revision(workspace, cid)["revision_id"] == saved["result_json"]["revision_id"]
        retry = client.post(url, json=data, headers={"Idempotency-Key": "select"})
        assert retry.json()["job_id"] == select.json()["job_id"]
