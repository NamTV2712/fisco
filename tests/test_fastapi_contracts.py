"""Public HTTP contracts shared with the UI and the deployment probes."""

import json
from http.client import HTTPConnection
from threading import Event, Thread

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from scripts.run_local_research import LocalResearchServer
from src.agent.research_progress import ResearchProgress
from src.local_api import MAX_REQUEST_BYTES


def test_local_schema_and_boundary():
    with LocalResearchServer(0, None) as server, TestClient(server.app, base_url=server.url) as client:
        assert isinstance(server.app, FastAPI)
        schema = client.get("/openapi.json").json()
        research = schema["paths"]["/api/research"]["post"]
        assert "application/x-ndjson" in research["responses"]["200"]["content"]
        assert client.get("/openapi.json", headers={"Host": "other.example"}).status_code == 403
        assert client.post("/api/research", content="text").status_code == 415
        for payload in ({"question": "x", "knowledge_as_of": "2026-02-30"},
                        {"question": "private", "extra": 1}, {"question": "x" * MAX_REQUEST_BYTES}):
            response = client.post("/api/research", json=payload)
            assert response.status_code == 400
            assert "message" in response.json() and "private" not in response.text
            assert response.headers["cache-control"] == "no-store"
        # Chunked clients can omit Content-Length.
        response = client.post("/api/research", headers={"Content-Type": "application/json"},
                               content=iter([b" " * MAX_REQUEST_BYTES, b'{"question":"x"}']))
        assert response.status_code == 400


def test_public_origin_and_healthz_boundary():
    with LocalResearchServer(0, None, public_origin="https://d1234.cloudfront.net") as server:
        with TestClient(server.app, base_url="https://d1234.cloudfront.net") as client:
            assert client.get("/healthz", headers={"Host": "10.42.2.15:18765"}).json() == {"status": "ok"}
            assert client.head("/healthz", headers={"Host": "10.42.2.15:18765"}).status_code == 200
            assert client.get("/openapi.json", headers={"Host": "d1234.cloudfront.net"}).status_code == 200
            assert client.get(
                "/openapi.json",
                headers={"Host": "d1234.cloudfront.net", "Origin": "https://d1234.cloudfront.net"},
            ).status_code == 200
            assert client.get(
                "/openapi.json",
                headers={"Host": "d1234.cloudfront.net", "Origin": "https://evil.example"},
            ).status_code == 403
            assert client.get("/openapi.json", headers={"Host": "10.42.2.15:18765"}).status_code == 403
    with pytest.raises(ValueError):
        LocalResearchServer(0, None, public_origin="http://insecure.example")


def test_progress_is_streamed_before_worker_finishes_and_busy_slot_is_shared():
    release = Event()

    class Live:
        def answer_live_question(self, question, *, on_progress, **kwargs):
            on_progress(ResearchProgress.UNDERSTANDING_QUESTION)
            assert release.wait(10)
            return {"status": "ABSTAIN"}

    with LocalResearchServer(0, None, live_sec_service=Live()) as server:
        thread = Thread(target=server.serve_forever, daemon=True)
        thread.start()
        first = HTTPConnection("127.0.0.1", server.server_port, timeout=5)
        second = HTTPConnection("127.0.0.1", server.server_port, timeout=5)
        body = json.dumps({"question": "Cash flow?", "source_mode": "live_sec"})
        headers = {"Content-Type": "application/json"}
        try:
            first.request("POST", "/api/research", body, headers)
            response = first.getresponse()
            assert json.loads(response.readline())["type"] == "progress"
            second.request("POST", "/api/research", body, headers)
            busy = second.getresponse()
            assert busy.status == 409 and "message" in json.loads(busy.read())
            release.set()
            assert json.loads(response.read())["result"]["status"] == "ABSTAIN"
        finally:
            release.set()
            first.close()
            second.close()
            server.shutdown()
            thread.join(5)


def test_pilot_readiness_and_access_checks_precede_body_parsing(tmp_path):
    pytest.importorskip("authlib")
    pytest.importorskip("psycopg")
    from src.enterprise.pilot_api import PilotConfig, create_app

    class Store:
        def watchlists(self, workspace):
            assert workspace == "pilot"
            return []

    config = PilotConfig("pilot", "http://localhost", "http://localhost", "id", "secret", "x" * 48, tmp_path)
    app = create_app(config, Store())
    assert isinstance(app, FastAPI)
    with TestClient(app) as client:
        assert client.get("/health/ready").json() == {"status": "ready"}
        assert client.head("/health/ready").status_code == 200
        for path in ("/docs", "/openapi.json", "/api/research"):
            assert client.get(path).status_code == 404
        response = client.post("/api/v1/workspaces/pilot/research/query", content=b"{")
        assert response.status_code == 401
        assert response.json() == {"error": "Sign in to the FiSco workspace."}


def test_live_request_forwards_pinned_accession():
    from types import SimpleNamespace

    received = {}

    def answer(question, **kw):
        received.update(kw)
        return {"status": "ABSTAIN"}

    service = SimpleNamespace(answer_live_question=answer)
    with LocalResearchServer(0, None, live_sec_service=service) as server:
        with TestClient(server.app, base_url=server.url) as client:
            response = client.post("/api/research", json={
                "question": "Total assets FY2024?", "source_mode": "live_sec",
                "selected_source_id": "0000080424-26-000103",
            })
            assert response.status_code == 200
            assert received["selected_source_id"] == "0000080424-26-000103"


def test_live_hose_fetch_respects_selected_source_and_rejects_invalid_input(tmp_path, monkeypatch):
    from io import BytesIO
    from unittest.mock import Mock

    from pypdf import PdfWriter

    from src.ingestion.vn_hose_client import HoseLiveClient, parse_hose_financial_filename
    from src.runtime.vietnam_provider import VietnamVasProvider

    session = Mock()
    hose = HoseLiveClient(cache_root=tmp_path, session=session)
    provider = VietnamVasProvider(root=tmp_path, hose_client=hose, enable_pdf_extraction=False)
    with pytest.raises(ValueError, match="Invalid HOSE ticker"):
        hose.list_financial_filings("bad ticker")
    entries = []
    for scope in ("hop nhat", "rieng"):
        name = f"20261028 - FPT - BCTC {scope} Quy 3 nam 2026.pdf"
        entry = parse_hose_financial_filename(
            name, f"~/Uploads/UploadDocuments/2508914/{name}",
            ticker="FPT", hose_id=2129, company_name="FPT", sector="corporate",
        )
        assert entry is not None
        entries.append(entry)
    monkeypatch.setattr(hose, "list_financial_filings", lambda ticker, **kwargs: entries)
    with LocalResearchServer(0, None, vn_provider=provider) as server:
        with TestClient(server.app, base_url=server.url) as client:
            listed = client.get("/api/vn/hose/filings?ticker=FPT").json()["filings"]
            payload = {"source_id": listed[1]["source_id"], "ticker": "FPT", "fiscal_year": 2026}
            for year in (2025, "invalid", [], 2026.5):
                assert client.post("/api/vn/fetch", json={**payload, "fiscal_year": year}).status_code == 400
            unknown = {**payload, "source_id": "FPT_UNKNOWN_HOSE"}
            assert client.post("/api/vn/fetch", json=unknown).status_code == 400
            session.get.assert_not_called()
            session.get.return_value.content = b"%PDF-1.7 truncated"
            assert client.post("/api/vn/fetch", json=payload).status_code == 400
            assert not list(provider.cache.raw_dir.glob("*.pdf"))
            assert provider.cache.get_version_by_source_id(payload["source_id"]) is None
            pdf = PdfWriter()
            pdf.add_blank_page(width=100, height=100)
            buf = BytesIO()
            pdf.write(buf)
            session.get.return_value.content = buf.getvalue()
            response = client.post("/api/vn/fetch", json=payload)
            assert response.status_code == 200
            assert session.get.call_args.args[0] == entries[1].pdf_url
            assert response.json()["event"]["scope"] == "parent"
            assert response.json()["version"]["source_id"] == entries[1].source_id
            assert client.get(response.json()["local_pdf_url"]).content == buf.getvalue()


def test_upload_validation_and_failed_metadata_write_leave_no_partial_registration(tmp_path, monkeypatch):
    import base64
    from io import BytesIO
    from types import SimpleNamespace

    from pypdf import PdfWriter

    from src.ingestion.vn_pdf_store import VnPilotCache

    pdf = PdfWriter()
    pdf.add_blank_page(width=100, height=100)
    buf = BytesIO()
    pdf.write(buf)
    data = {"issuer": "FPT", "period_end": "2024-12-31", "pdf_base64": base64.b64encode(buf.getvalue()).decode()}

    def fail(records):
        raise OSError("temporary metadata outage")

    def uploads(cache):
        return [v.source_id for v in cache.versions if v.source_id.startswith("UPLOAD_")]

    cache = VnPilotCache(tmp_path)
    store = SimpleNamespace(upsert_filings=fail)
    with LocalResearchServer(0, None, vn_provider=SimpleNamespace(cache=cache), metadata_store=store) as server:
        with TestClient(server.app, base_url=server.url) as client:
            with monkeypatch.context() as patch:
                patch.setattr("scripts.run_local_research.MAX_UPLOAD_PDF_BYTES", len(buf.getvalue()) - 1)
                assert client.post("/api/vn/upload", json=data).status_code == 413
                assert not uploads(cache)
            for override in ({"period_end": "2025-02-30"}, {"scope": "invalid"}, {"published_on_vn": "2023-01-01"},
                             {"pdf_base64": base64.b64encode(b"%PDF-1.7 broken").decode()}):
                assert client.post("/api/vn/upload", json={**data, **override}).status_code == 400
            assert client.post("/api/vn/upload", json=data).status_code == 503
            assert not uploads(cache) and not uploads(VnPilotCache(tmp_path))
            assert not list(cache.raw_dir.glob("*.pdf"))
            store.upsert_filings = lambda records: 1
            result = client.post("/api/vn/upload", json=data)
            assert result.status_code == 201
            original = result.json()["version"]["source_id"]
            store.upsert_filings = fail
            assert client.post("/api/vn/upload", json={**data, "scope": "parent"}).status_code == 503
            assert uploads(VnPilotCache(tmp_path)) == [original]
            assert client.get(result.json()["local_pdf_url"]).content == buf.getvalue()


def test_assistant_requires_enabled_writer_and_charges_same_budget(monkeypatch):
    from decimal import Decimal
    from types import SimpleNamespace
    from unittest.mock import Mock

    from src.generation.answer_generator import GroqAnswerGenerator
    from src.generation.grounded_writer import OptionalProviderWriter, ProviderLimits

    monkeypatch.delenv("FISCO_ASSISTANT_MODEL", raising=False)
    monkeypatch.setenv("FISCO_ASSISTANT_LLM", "1")
    # A short prompt can exceed the plain-text estimate plus its percentage margin.
    monkeypatch.setattr("src.generation.grounded_writer.estimate_prompt_tokens", lambda messages: 233)
    fake = Mock()
    fake.chat.completions.create.return_value = SimpleNamespace(
        choices=[SimpleNamespace(message=SimpleNamespace(content="Workspace help"))],
        usage=SimpleNamespace(prompt_tokens=297, completion_tokens=8),
    )
    generator = GroqAnswerGenerator(api_key="fixture", client=fake, max_output_tokens=128)
    limits = ProviderLimits(max_calls=1, max_input_tokens=8000, max_output_tokens=1024, max_cost_usd=Decimal("1"))
    writer = OptionalProviderWriter(generator, limits)
    graph = SimpleNamespace(provider_writer=writer)
    with LocalResearchServer(0, graph) as server, TestClient(server.app, base_url=server.url) as client:
        payload = {"message": "Where are my documents?"}
        assert client.post("/api/assistant", json=payload).json()["reply"] == "Workspace help"
        assert client.post("/api/assistant", json=payload).json()["mode"] == "local_copilot"
        assert writer.usage.attempted_calls == fake.chat.completions.create.call_count == 1
        assert writer.usage.observed_output_tokens == 8
        assert writer.usage.observed_input_tokens == 297 and not writer.usage.budget_breached
        assert writer.usage.reserved_input_tokens >= writer.usage.observed_input_tokens
        monkeypatch.setenv("FISCO_ASSISTANT_LLM", "0")
        assert not client.get("/api/quota").json()["security"]["assistant_llm_configured"]
