from __future__ import annotations

import json
import subprocess
import sys
from http.client import HTTPConnection
from threading import Thread

import pytest

from scripts.run_local_research import LocalResearchServer, ResearchHandler, _resolve_demo_bundle_arg
from src.agent.research_progress import ResearchProgress
from src.agent.specialist_graph import SpecialistResearchGraph
from src.local_research import _public_url, public_result


def test_runtime_startup_does_not_import_benchmark_labels_or_oracles() -> None:
    check = """
import sys
from scripts.run_local_research import main
sys.argv = ["run_local_research", "--help"]
try:
    main()
except SystemExit as error:
    assert error.code == 0
assert {
    "configs.multi_agent_ablation", "configs.hard_negatives", "configs.retrieval_utility",
    "src.evaluation.oracle_interventions", "src.evaluation.m13_failure_replay",
    "configs.local_model", "src.generation.local_model_process", "src.generation.local_translator",
}.isdisjoint(sys.modules)
"""
    subprocess.run([sys.executable, "-c", check], capture_output=True, check=True, timeout=15)


def test_explicit_pfgc_bundle_is_rejected_before_runtime_loading(tmp_path) -> None:
    renamed_bundle = tmp_path / "pgcisco-aaaaaaaaaaaaaaaa"
    renamed_bundle.mkdir()
    (renamed_bundle / "corpus.json").write_text(json.dumps({
        "fingerprint": "sha256:" + "a" * 64,
        "filings": [{
            "document_id": "PFGC_FY2026_10K",
            "cik": 1618673,
            "accession": "0001193125-26-346886",
            "document_sha256": "sha256:" + "b" * 64,
            "filed": "2026-10-28",
            "form": "10-K",
            "source_url": "https://www.sec.gov/Archives/edgar/data/1618673/",
        }],
    }), encoding="utf-8")

    with pytest.raises(ValueError, match="only the pinned PG/Cisco filings"):
        _resolve_demo_bundle_arg(renamed_bundle, None)


def test_local_provider_flag_requires_all_budgets_before_opening_the_server() -> None:
    completed = subprocess.run([sys.executable, "-m", "scripts.run_local_research", "--provider-run"],
                               capture_output=True, text=True, timeout=15)
    assert completed.returncode == 2
    assert "requires positive call, input, output, and finite cost limits" in completed.stderr


def test_source_links_accept_only_credential_free_http() -> None:
    assert _public_url("https://www.sec.gov/Archives/") == "https://www.sec.gov/Archives/"
    for value in ("file:///C:/fixture.pdf", "javascript:alert(1)", "//example.com",
                  "https://[", "https://user:pass@example.com", "https://example.com/\n"):
        assert _public_url(value) is None


def test_rejected_answer_does_not_publish_the_draft() -> None:
    result = SpecialistResearchGraph().run("What was Apple revenue in FY2024?")
    rejected = result.model_copy(update={"status": "REJECTED", "answer": "DO NOT RELEASE"})
    assert "DO NOT RELEASE" not in json.dumps(public_result(rejected))


def test_public_result_preserves_the_localized_safe_abstention() -> None:
    result = SpecialistResearchGraph().run("What was Apple revenue in FY2024?")
    abstention = result.model_copy(update={
        "status": "ABSTAIN",
        "answer": "Tài liệu hiện có chưa cung cấp đủ bằng chứng để trả lời câu hỏi này một cách tin cậy.",
    })
    assert public_result(abstention)["answer"] == abstention.answer


def test_loopback_stream_and_request_validation() -> None:
    with LocalResearchServer(0, SpecialistResearchGraph()) as server:
        thread = Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            for body, origin, expected in [
                ('{"question": "What was Apple revenue in FY2024?"}', "https://unrelated.example", 403),
                ('{"question": "  "}', server.url, 400),
                ('{"question": "What was Apple revenue in FY2024?", "oracle": "G"}', server.url, 400),
                ('{"question": "What was Apple revenue in FY2024?", "mode": "oracle"}', server.url, 400),
                ('{"question": "What was Apple revenue in FY2024?", "language": "fr"}', server.url, 400),
                ('{"question": "What stock should I buy?", "mode": "research"}', server.url, 200),
                ('{"question": "What stock should I buy?", "mode": "research", "language": "vi"}', server.url, 200),
            ]:
                connection = HTTPConnection("127.0.0.1", server.server_port, timeout=5)
                try:
                    connection.request("POST", "/api/research", body, {
                        "Content-Type": "application/json",
                        "Origin": origin,
                    })
                    response = connection.getresponse()
                    assert response.status == expected
                    if expected != 200:
                        assert "message" in json.loads(response.read())
                        continue
                    assert response.getheader("Content-Type").startswith("application/x-ndjson")
                    events = [json.loads(line) for line in response]
                    assert events[0] == {"type": "progress", "stage": "understanding_question"}
                    assert events[-2] == {"type": "progress", "stage": "finalizing_answer"}
                    assert events[-1]["result"]["status"] == "UNSUPPORTED"
                    assert events[-1]["result"]["attempts"] == []
                finally:
                    connection.close()
        finally:
            server.shutdown()
            thread.join(timeout=5)


def test_runtime_timeout_emits_terminal_ndjson_error() -> None:
    class TimeoutGraph:
        def run(self, question, *, force_research=False, on_progress=None, on_stage_trace=None):
            raise TimeoutError("injected runtime timeout")

    with LocalResearchServer(0, TimeoutGraph()) as server:
        thread = Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            connection = HTTPConnection("127.0.0.1", server.server_port, timeout=5)
            try:
                connection.request("POST", "/api/research", json.dumps({"question": "What stock should I buy?"}), {
                    "Content-Type": "application/json",
                })
                response = connection.getresponse()
                assert response.status == 200
                events = [json.loads(line) for line in response]
                assert events[-1] == {"type": "error", "message": "Research could not finish. Retry the question."}
                assert sum(event.get("type") in {"result", "error"} for event in events) == 1
            finally:
                connection.close()
        finally:
            server.shutdown()
            thread.join(timeout=5)


def test_progress_disconnect_releases_request_slot(monkeypatch) -> None:
    class DisconnectGraph:
        def run(self, question, *, force_research=False, on_progress=None, on_stage_trace=None):
            assert on_progress is not None
            on_progress(ResearchProgress.UNDERSTANDING_QUESTION)
            raise AssertionError("the disconnected request must stop at its failed progress write")

    original_event = ResearchHandler._event
    disconnect_next = True
    attempted_events = []

    def disconnect_on_first_progress(handler, record):
        nonlocal disconnect_next
        attempted_events.append(record)
        if disconnect_next and record.get("type") == "progress":
            disconnect_next = False
            raise ConnectionResetError("injected client disconnect")
        original_event(handler, record)

    monkeypatch.setattr(ResearchHandler, "_event", disconnect_on_first_progress)
    with LocalResearchServer(0, DisconnectGraph()) as server:
        thread = Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            connection = HTTPConnection("127.0.0.1", server.server_port, timeout=5)
            try:
                connection.request("POST", "/api/research", json.dumps({"question": "What stock should I buy?"}), {
                    "Content-Type": "application/json",
                })
                response = connection.getresponse()
                assert response.status == 200
                assert response.read() == b""
            finally:
                connection.close()

            assert attempted_events == [{
                "type": "progress", "stage": ResearchProgress.UNDERSTANDING_QUESTION.value,
            }]
            server.graph = SpecialistResearchGraph()
            connection = HTTPConnection("127.0.0.1", server.server_port, timeout=5)
            try:
                connection.request("POST", "/api/research", json.dumps({"question": "What stock should I buy?"}), {
                    "Content-Type": "application/json",
                })
                response = connection.getresponse()
                assert response.status == 200
                events = [json.loads(line) for line in response]
                assert events[-1]["type"] == "result"
                assert events[-1]["result"]["status"] == "UNSUPPORTED"
            finally:
                connection.close()
        finally:
            server.shutdown()
            thread.join(timeout=5)
