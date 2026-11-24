import hashlib
import json
from types import SimpleNamespace

from scripts.bench import (
    _prediction_digest,
    _score_public_replay,
    _source_fingerprint,
    _zero_based_public_source_pages,
)
from src.retrieval.canonical_json import canonical_json_bytes, canonical_sha256, sha256_file


def test_source_fingerprint_tracks_dirty_code_but_not_documentation(tmp_path, monkeypatch):
    app = tmp_path / "src" / "application.py"
    documentation = tmp_path / "docs" / "implementation.md"
    app.parent.mkdir()
    documentation.parent.mkdir()
    app.write_text("value = 1\n", encoding="utf-8")
    documentation.write_text("first note\n", encoding="utf-8")
    monkeypatch.chdir(tmp_path)

    def run(command, **kwargs):
        if command[1:3] == ["rev-parse", "HEAD"]:
            return SimpleNamespace(stdout="1" * 40)
        assert command[1:3] == ["ls-files", "--cached"]
        return SimpleNamespace(stdout=b"src/application.py\0docs/implementation.md\0")

    monkeypatch.setattr("scripts.bench.subprocess.run", run)
    first, revision = _source_fingerprint()
    documentation.write_text("second note\n", encoding="utf-8")
    after_docs_change, _ = _source_fingerprint()
    assert after_docs_change == first

    app.write_text("value = 2\n", encoding="utf-8")
    after_code_change, _ = _source_fingerprint()
    assert after_code_change != first
    assert revision == "1" * 40


def test_public_source_pages_are_normalized_to_zero_based_physical_indices():
    sources = [
        {"document": "NETFLIX_2017_10K", "page": 45},
        {"document": "NETFLIX_2017_10K", "page": 1},
        {"document": "invalid-zero", "page": 0},
        {"document": "invalid-bool", "page": True},
    ]

    assert _zero_based_public_source_pages(sources) == {
        ("NETFLIX_2017_10K", 44),
        ("NETFLIX_2017_10K", 0),
    }
    assert _zero_based_public_source_pages(None) == set()


def test_score_public_replay_reports_separate_route_and_retriever_denominators(tmp_path):
    root = tmp_path / "fb"
    runtime = root / "runtime"
    scoring = root / "scoring"
    runtime.mkdir(parents=True)
    scoring.mkdir(parents=True)
    inputs_path = runtime / "inputs.json"
    inputs_path.write_text(json.dumps({"documents": ["DOC_A"]}), encoding="utf-8")
    workspace_path = runtime / "workspace.json"
    workspace_path.write_text(json.dumps({"inputs_sha256": sha256_file(inputs_path)}), encoding="utf-8")

    questions_path = runtime / "development.jsonl"
    questions = [
        {"case_id": "c1", "question": "What was revenue in FY2022?", "language": "en", "mode": "auto"},
        {"case_id": "c2", "question": "What was net income in FY2022?", "language": "en", "mode": "auto"},
        {"case_id": "c3", "question": "What is future guidance?", "language": "en", "mode": "auto"},
    ]
    questions_path.write_text("".join(json.dumps(row) + "\n" for row in questions), encoding="utf-8")
    labels = {
        "c1": {"split": "development", "answer": "$100 million", "evidence": [{"doc_name": "DOC_A", "evidence_page_num": 4}]},
        "c2": {"split": "development", "answer": "$20 million", "evidence": [{"doc_name": "DOC_A", "evidence_page_num": 5}]},
        "c3": {"split": "development", "answer": "N/A", "evidence": [{"doc_name": "DOC_A", "evidence_page_num": 6}]},
    }
    (scoring / "labels.json").write_text(json.dumps(labels), encoding="utf-8")

    manifest = {
        "type": "manifest",
        "schema": "filingscope-predictions-v2",
        "workspace_kind": "financebench",
        "workspace_sha256": sha256_file(workspace_path),
        "questions_sha256": sha256_file(questions_path),
        "answer_model_id": "filingscope-deterministic-report-writer",
    }
    cases = [
        ("c1", "FAST", "VERIFIED", "Revenue was $100 million.", [{"document": "DOC_A", "page": 5}], 0, 1, 10.0),
        ("c2", "RESEARCH", "ABSTAIN", "Insufficient evidence.", [{"document": "DOC_A", "page": 6}], 2, 3, 120.0),
        ("c3", "UNSUPPORTED", "UNSUPPORTED", "Unsupported.", [], 0, 0, 1.0),
    ]
    predictions_path = tmp_path / "predictions.jsonl"
    lines = [canonical_json_bytes(manifest) + b"\n"]
    record_bytes = b""
    for case_id, route, status, text, sources, r_calls, t_calls, wall in cases:
        answer = {
            "route": route,
            "status": status,
            "answer": text,
            "sources": sources,
            "usage": {"retrieval_calls": r_calls, "tool_calls": t_calls, "llm_calls": 0, "wall_time_ms": wall},
        }
        row = {
            "type": "prediction",
            "case_id": case_id,
            "question": next(q["question"] for q in questions if q["case_id"] == case_id),
            "language": "en",
            "answer": answer,
            "provider_usage": {},
            "wall_time_ms": wall,
            "answer_sha256": canonical_sha256(answer),
        }
        row["prediction_sha256"] = _prediction_digest(row)
        encoded = canonical_json_bytes(row) + b"\n"
        lines.append(encoded)
        record_bytes += encoded
    complete = {
        "type": "complete",
        "case_count": 3,
        "case_ids_sha256": canonical_sha256(["c1", "c2", "c3"]),
        "prediction_records_sha256": f"sha256:{hashlib.sha256(record_bytes).hexdigest()}",
    }
    lines.append(canonical_json_bytes(complete) + b"\n")
    predictions_path.write_bytes(b"".join(lines))

    output_path = tmp_path / "score-v4.json"
    _score_public_replay(SimpleNamespace(
        bundle=runtime, questions=questions_path, predictions=predictions_path, output=output_path,
    ))
    scored = json.loads(output_path.read_text(encoding="utf-8"))

    assert scored["schema"] == "filingscope-financebench-public-replay-v4"
    assert scored["groups"]["development"]["case_count"] == 3
    assert scored["groups"]["development"]["route_eligible_count"] == 2
    assert scored["groups"]["development"]["retriever_invoked_count"] == 1
    assert scored["groups"]["development"]["retrieval_call_total"] == 2
    assert scored["groups"]["development"]["tool_call_total"] == 4
    assert scored["groups"]["route_eligible"]["case_count"] == 2
    assert scored["groups"]["route_eligible"]["retrieval_call_total"] == 2
    assert scored["groups"]["route_eligible"]["tool_call_total"] == 4
    assert scored["groups"]["retriever_invoked"]["case_count"] == 1
    assert scored["groups"]["retriever_invoked"]["retrieval_call_total"] == 2
    assert scored["groups"]["retriever_invoked"]["tool_call_total"] == 3
    assert scored["groups"]["retriever_invoked"]["latency_ms"]["p95"] == 120.0
