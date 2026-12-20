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


def test_workspace_reports_policy_availability_and_compare_validates_inputs(tmp_path) -> None:
    import numpy as np

    from src.agent.complexity_router import ComplexityRouter
    from src.research.corpus_map import CorpusMap
    from src.retrieval.frozen_dense import FrozenDenseRetriever
    from src.retrieval.pdf_page_cache import FrozenPdfPages
    from src.retrieval.canonical_json import sha256_file
    from src.retrieval.frozen_artifacts import corpus_fingerprint
    from src.retrieval.sparse_fts5 import SparseFts5Index, build_sparse_sidecar

    pages_path = tmp_path / "pages.jsonl"
    page_rows = [
        {
            "doc_name": "ACME_2025_10K",
            "page_number": 0,
            "text": "Consolidated Statements of Income\n(In millions)\nYears Ended December 31,\n2025 2024\nRevenues $ 500 $ 450\nOperating income 120 100\n",
        },
        {
            "doc_name": "ACME_2025_10K",
            "page_number": 1,
            "text": "Consolidated Statements of Cash Flows\n(In millions)\nYears Ended December 31,\n2025 2024\nDepreciation and amortization $ 30 $ 25\n",
        },
    ]
    pages_path.write_text("".join(json.dumps(r) + "\n" for r in page_rows), encoding="utf-8")
    chunks = [
        {
            "chunk_id": "acme-p0", "document_id": "ACME_2025_10K", "doc_name": "ACME_2025_10K",
            "company": "Acme Corp", "ticker": "ACME", "doc_type": "10-K", "reporting_periods": ["2025"],
            "page_number": 0, "section": "document", "source_url": "https://www.sec.gov/Archives/edgar/data/1/acme.pdf",
            "text": page_rows[0]["text"],
        },
        {
            "chunk_id": "acme-p1", "document_id": "ACME_2025_10K", "doc_name": "ACME_2025_10K",
            "company": "Acme Corp", "ticker": "ACME", "doc_type": "10-K", "reporting_periods": ["2025"],
            "page_number": 1, "section": "document", "source_url": "https://www.sec.gov/Archives/edgar/data/1/acme.pdf",
            "text": page_rows[1]["text"],
        },
    ]
    index_dir = tmp_path / "index"
    index_dir.mkdir()
    chunks_path = index_dir / "corpus_chunks.jsonl"
    chunks_path.write_text("".join(json.dumps(c) + "\n" for c in chunks), encoding="utf-8")
    fp = corpus_fingerprint(chunks)
    (index_dir / "index_manifest.json").write_text(json.dumps({
        "index_id": "acme-idx", "corpus_fingerprint": fp, "point_count": len(chunks),
    }), encoding="utf-8")
    sidecar_dir = tmp_path / "sparse"
    build_sparse_sidecar(index_dir, pages_path, sidecar_dir)
    sparse = SparseFts5Index(
        sidecar_dir, index_id="acme-idx", corpus_fingerprint_value=fp,
        chunks_sha256=sha256_file(chunks_path), pages_sha256=sha256_file(pages_path),
    )

    class _StubEmbedder:
        def embed_query(self, query: str):
            return [1.0, 0.0] if "operating" in query.casefold() else [0.0, 1.0]

    vectors = np.array([[1.0, 0.0], [0.0, 1.0]], dtype=np.float32)
    pages = FrozenPdfPages(pages_path, expected_sha256=sha256_file(pages_path))
    router = ComplexityRouter(CorpusMap.from_chunks(chunks))
    retriever = FrozenDenseRetriever(
        chunks, vectors, _StubEmbedder(), pdf_pages=pages,
        trusted_statement_documents=frozenset({"ACME_2025_10K"}),
    )
    graph = SpecialistResearchGraph(router=router, retriever=retriever)

    with LocalResearchServer(0, graph, lab_sparse_index=sparse, research_lab=True) as server:
        thread = Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            conn = HTTPConnection("127.0.0.1", server.server_port, timeout=5)
            try:
                conn.request("GET", "/api/workspace")
                ws_resp = conn.getresponse()
                assert ws_resp.status == 200
                ws = json.loads(ws_resp.read())
                avail = {item["policy"] for item in ws["available_policies"]}
                unavail = {item["policy"]: item["reason"] for item in ws["unavailable_policies"]}
                assert {"statement", "dense", "hybrid_statement"} <= avail
                assert "hybrid_statement_rerank" in unavail and "ResearchLab" in unavail["hybrid_statement_rerank"]
            finally:
                conn.close()

            # Reject unknown challenger and unavailable challenger cleanly.
            for body, expected_status in [
                ({"question": "What was Acme Corp's FY2025 unadjusted EBITDA?", "challenger": "statement"}, 400),
                ({"question": "What was Acme Corp's FY2025 unadjusted EBITDA?", "challenger": "hybrid_statement_rerank"}, 400),
            ]:
                conn = HTTPConnection("127.0.0.1", server.server_port, timeout=5)
                try:
                    conn.request("POST", "/api/research/compare", json.dumps(body), {
                        "Content-Type": "application/json",
                        "Origin": server.url,
                    })
                    resp = conn.getresponse()
                    assert resp.status == expected_status
                    assert "message" in json.loads(resp.read())
                finally:
                    conn.close()

            # Valid sequential comparison returns both arms, timings, and diff.
            conn = HTTPConnection("127.0.0.1", server.server_port, timeout=5)
            try:
                conn.request("POST", "/api/research/compare", json.dumps({
                    "question": "What was Acme Corp's FY2025 unadjusted EBITDA using operating income and depreciation and amortization from the cash flow statement in USD millions?",
                    "mode": "research",
                    "language": "en",
                    "challenger": "hybrid_statement",
                }), {
                    "Content-Type": "application/json",
                    "Origin": server.url,
                })
                resp = conn.getresponse()
                assert resp.status == 200
                comp = json.loads(resp.read())
                assert comp["baseline"]["policy"] == "statement"
                assert comp["challenger"]["policy"] == "hybrid_statement"
                assert comp["baseline"]["result"]["status"] == "VERIFIED"
                assert comp["challenger"]["result"]["status"] == "VERIFIED"
                assert "USD 150 million" in comp["baseline"]["result"]["answer"]
                assert comp["baseline"]["retrieval_invoked"] is True
                assert comp["challenger"]["retrieval_invoked"] is True
                assert comp["diff"]["same_answer"] is True
            finally:
                conn.close()
        finally:
            server.shutdown()
            thread.join(timeout=5)


def test_rate_limiter_enforces_429_and_security_headers() -> None:
    from scripts.run_local_research import SlidingWindowRateLimiter

    with LocalResearchServer(0, SpecialistResearchGraph()) as server:
        server.rate_limiter = SlidingWindowRateLimiter({"research": (2, 60), "assistant": (2, 60), "upload": (2, 60), "fetch": (2, 60)})
        thread = Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            # Verify /api/quota and hardened security headers
            conn = HTTPConnection("127.0.0.1", server.server_port, timeout=5)
            try:
                conn.request("GET", "/api/quota", headers={"Origin": server.url})
                resp = conn.getresponse()
                assert resp.status == 200
                assert resp.getheader("X-Frame-Options") == "DENY"
                assert "camera=()" in (resp.getheader("Permissions-Policy") or "")
                assert "default-src 'self'" in (resp.getheader("Content-Security-Policy") or "")
                qdata = json.loads(resp.read())
                assert qdata["buckets"]["assistant"]["limit"] == 2
                assert qdata["security"]["pdf_magic_validation"] is True
            finally:
                conn.close()

            # 2 allowed assistant requests, 3rd must return 429 with Retry-After
            for idx in range(3):
                conn = HTTPConnection("127.0.0.1", server.server_port, timeout=5)
                try:
                    conn.request(
                        "POST",
                        "/api/assistant",
                        json.dumps({"message": "cách dùng", "route": "/"}),
                        {"Content-Type": "application/json", "Origin": server.url},
                    )
                    resp = conn.getresponse()
                    payload = json.loads(resp.read())
                    if idx < 2:
                        assert resp.status == 200
                        assert payload["mode"] in {"local_copilot", "groq_copilot"}
                    else:
                        assert resp.status == 429
                        assert int(resp.getheader("Retry-After") or "0") >= 1
                        assert resp.getheader("X-RateLimit-Remaining") == "0"
                        assert payload["bucket"] == "assistant"
                finally:
                    conn.close()
        finally:
            server.shutdown()
            thread.join(timeout=5)


def test_frozen_aliases_stay_within_inventory_and_preserve_legal_name():
    from src.decision.company_catalog import expand_frozen_aliases

    rows = [('Cisco Systems, Inc.', 'CSCO'), ('The Procter & Gamble Company', 'PG')]

    question = "Compare Cisco and Apple"
    assert expand_frozen_aliases(question, rows) == "Compare CSCO and Apple"
    legal = "What were Cisco Systems, Inc.'s total assets in FY2026?"
    assert expand_frozen_aliases(legal, rows) == legal
    assert expand_frozen_aliases("P&G and Cisco", rows) == "PG and CSCO"
    rows.append(("Northstar Systems, Inc.", "NSTR"))
    assert expand_frozen_aliases("Northstar's assets", rows) == "NSTR's assets"
    rows.append(("Northstar Holdings", "NSH"))
    assert expand_frozen_aliases("Northstar's assets", rows) == "Northstar's assets"


def test_live_sec_dividends_exclude_per_share_and_ratio_questions():
    from src.runtime.live_sec_planner import extract_metrics_from_question

    for question in (
        "Tổng cổ tức chi trả của Apple trong FY2025 là bao nhiêu?",
        "How much did Apple pay in cash dividends in FY2025?",
        "What were Apple's total cash dividends paid in FY2025?",
    ):
        assert extract_metrics_from_question(question) == ("dividends_paid",)
    for question in ("Tỷ lệ cổ tức chi trả", "Cổ tức trả trên mỗi cổ phiếu", "Apple dividends paid per share"):
        assert "dividends_paid" not in extract_metrics_from_question(question)
