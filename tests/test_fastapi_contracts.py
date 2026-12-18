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
