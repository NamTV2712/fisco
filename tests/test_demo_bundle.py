from __future__ import annotations

import json
import threading
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest

import src.runtime.demo_bundle as demo_bundle
from src.runtime.demo_bundle import (
    ACTIVE_POINTER_SCHEMA,
    DEMO_RUNTIME_SCHEMA,
    EXPECTED_DEMO_FILINGS,
    ActiveDemoBundle,
    demo_generation_id,
    prepare_and_promote_demo_bundle,
    validate_demo_runtime_bundle,
)
from src.retrieval.canonical_json import sha256_file


def _corpus(fingerprint_character: str = "a") -> dict:
    return {
        "fingerprint": f"sha256:{fingerprint_character * 64}",
        "filings": [
            {
                key: expected[key]
                for key in ("document_id", "cik", "accession", "document_sha256", "filed", "form", "source_url")
            }
            for document_id, expected in sorted(EXPECTED_DEMO_FILINGS.items())
        ],
    }


def _write_bundle(
    path: Path,
    *,
    fingerprint_character: str = "a",
    cohort: str = "pg-cisco-demo",
    runtime: bool = True,
    qa: bool = False,
) -> Path:
    path.mkdir(parents=True, exist_ok=True)
    corpus = _corpus(fingerprint_character)
    (path / "corpus.json").write_text(json.dumps(corpus), encoding="utf-8")
    inventory = []
    for document_id, expected in sorted(EXPECTED_DEMO_FILINGS.items()):
        inventory.append({
            key: expected[key]
            for key in ("document_id", "cik", "accession", "document_sha256", "filed", "form", "source_url", "ticker", "company")
        })
        (path / "filings").mkdir(exist_ok=True)
        (path / "filings" / f"{document_id}.pdf").write_bytes(b"fixture PDF bytes")
    (path / "filing-inventory.json").write_text(json.dumps(inventory), encoding="utf-8")
    (path / "sec").mkdir(exist_ok=True)
    (path / "sec" / "manifest.json").write_text(json.dumps({
        "issuers": {"PG": {"cik": 80424}, "CSCO": {"cik": 858877}},
    }), encoding="utf-8")
    (path / "index").mkdir(exist_ok=True)
    (path / "pages.jsonl").write_text("", encoding="utf-8")
    if qa:
        (path / "questions.jsonl").write_text("{}\n", encoding="utf-8")
        (path / "scoring").mkdir(exist_ok=True)
        (path / "scoring" / "labels.jsonl").write_text("{}\n", encoding="utf-8")
    if runtime:
        corpus_sha256 = sha256_file(path / "corpus.json")
        (path / "runtime-inputs.json").write_text(json.dumps({
            "schema": DEMO_RUNTIME_SCHEMA,
            "cohort": cohort,
            "generation_id": demo_generation_id(corpus),
            "document_ids": sorted(EXPECTED_DEMO_FILINGS),
            "corpus_sha256": corpus_sha256,
            "source_corpus_sha256": corpus_sha256,
            "qa_questions_included": False,
            "qa_labels_included": False,
        }), encoding="utf-8")
    return path


def _store(tmp_path: Path) -> ActiveDemoBundle:
    return ActiveDemoBundle(tmp_path, pointer_path=Path(".local/active.json"),
                            generations_root=Path(".local/generations"))


def test_demo_runtime_requires_exact_pinned_pg_cisco_without_qa(tmp_path: Path) -> None:
    bundle = _write_bundle(tmp_path / "bundle", qa=True)

    with pytest.raises(ValueError, match="QA or PageIndex material"):
        validate_demo_runtime_bundle(bundle)


@pytest.mark.parametrize(
    "relative_path",
    ("index/scoring/labels.jsonl", "index/predictions-groq-120b.jsonl", "pageindex/tree.json"),
)
def test_demo_runtime_rejects_nested_qa_and_pageindex_paths(tmp_path: Path, relative_path: str) -> None:
    bundle = _write_bundle(tmp_path / "bundle")
    artifact = bundle / relative_path
    artifact.parent.mkdir(parents=True, exist_ok=True)
    artifact.write_text("{}\n", encoding="utf-8")

    with pytest.raises(ValueError, match="QA or PageIndex material"):
        validate_demo_runtime_bundle(bundle)


def test_final_receipt_and_renamed_pfgc_corpus_are_rejected(tmp_path: Path) -> None:
    final_receipt = _write_bundle(tmp_path / "final-receipt", cohort="final")
    with pytest.raises(ValueError, match="label-free PG/Cisco corpus"):
        validate_demo_runtime_bundle(final_receipt)

    renamed_pfgc = tmp_path / "pgcisco-aaaaaaaaaaaaaaaa"
    renamed_pfgc.mkdir()
    (renamed_pfgc / "corpus.json").write_text(json.dumps({
        "fingerprint": "sha256:" + "b" * 64,
        "filings": [{
            "document_id": "PFGC_FY2026_10K",
            "cik": 1618673,
            "accession": "0001193125-26-346886",
            "document_sha256": "sha256:" + "c" * 64,
            "filed": "2026-10-28",
            "form": "10-K",
            "source_url": "https://www.sec.gov/Archives/edgar/data/1618673/",
        }],
    }), encoding="utf-8")

    with pytest.raises(ValueError, match="only the pinned PG/Cisco filings"):
        validate_demo_runtime_bundle(renamed_pfgc)


def test_active_pointer_promotes_immutable_generation_and_resolves_by_hash(tmp_path: Path) -> None:
    active = _store(tmp_path)
    first = _write_bundle(active.generations_root / "pgcisco-aaaaaaaaaaaaaaaa", fingerprint_character="a")
    state = active.promote(first, validator=validate_demo_runtime_bundle)

    assert state["schema"] == ACTIVE_POINTER_SCHEMA
    assert state["current"]["generation_id"] == first.name
    assert state["previous"] is None
    assert active.resolve_current_bundle() == first.resolve()

    second = _write_bundle(active.generations_root / "pgcisco-bbbbbbbbbbbbbbbb", fingerprint_character="b")
    state = active.promote(second, validator=validate_demo_runtime_bundle)

    assert state["current"]["generation_id"] == second.name
    assert state["previous"]["generation_id"] == first.name
    assert active.resolve_current_bundle() == second.resolve()


def test_active_pointer_rejects_hash_drift_and_path_traversal(tmp_path: Path) -> None:
    active = _store(tmp_path)
    bundle = _write_bundle(active.generations_root / "pgcisco-aaaaaaaaaaaaaaaa")
    active.promote(bundle, validator=validate_demo_runtime_bundle)
    (bundle / "corpus.json").write_text("{}", encoding="utf-8")

    with pytest.raises(ValueError, match="corpus hash"):
        active.resolve_current_bundle()

    active.pointer_path.write_text(json.dumps({
        "schema": ACTIVE_POINTER_SCHEMA,
        "current": {
            "generation_id": "..\\outside",
            "corpus_sha256": "sha256:" + "a" * 64,
            "runtime_inputs_sha256": "sha256:" + "b" * 64,
        },
        "previous": None,
    }), encoding="utf-8")
    with pytest.raises(ValueError, match="malformed generation"):
        active.resolve_current_bundle()


def test_interrupted_write_before_replace_keeps_previous_pointer(monkeypatch, tmp_path: Path) -> None:
    active = _store(tmp_path)
    first = _write_bundle(active.generations_root / "pgcisco-aaaaaaaaaaaaaaaa", fingerprint_character="a")
    second = _write_bundle(active.generations_root / "pgcisco-bbbbbbbbbbbbbbbb", fingerprint_character="b")
    active.promote(first, validator=validate_demo_runtime_bundle)
    previous_bytes = active.pointer_path.read_bytes()

    def fail_before_replace(source, target):
        raise OSError("injected interruption before replace")

    monkeypatch.setattr(demo_bundle.os, "replace", fail_before_replace)
    with pytest.raises(OSError, match="before replace"):
        active.promote(second, validator=validate_demo_runtime_bundle)

    assert active.pointer_path.read_bytes() == previous_bytes
    assert active.resolve_current_bundle() == first.resolve()


def test_interrupted_write_after_replace_leaves_complete_new_pointer(monkeypatch, tmp_path: Path) -> None:
    active = _store(tmp_path)
    first = _write_bundle(active.generations_root / "pgcisco-aaaaaaaaaaaaaaaa", fingerprint_character="a")
    second = _write_bundle(active.generations_root / "pgcisco-bbbbbbbbbbbbbbbb", fingerprint_character="b")
    active.promote(first, validator=validate_demo_runtime_bundle)
    real_replace = demo_bundle.os.replace

    def replace_then_interrupt(source, target):
        real_replace(source, target)
        raise RuntimeError("injected interruption after replace")

    monkeypatch.setattr(demo_bundle.os, "replace", replace_then_interrupt)
    with pytest.raises(RuntimeError, match="after replace"):
        active.promote(second, validator=validate_demo_runtime_bundle)

    assert active.resolve_current_bundle() == second.resolve()
    state = active.status()
    assert state["previous"]["generation_id"] == first.name


def test_rollback_revalidates_previous_and_swaps_current_and_previous(tmp_path: Path) -> None:
    active = _store(tmp_path)
    first = _write_bundle(active.generations_root / "pgcisco-aaaaaaaaaaaaaaaa", fingerprint_character="a")
    second = _write_bundle(active.generations_root / "pgcisco-bbbbbbbbbbbbbbbb", fingerprint_character="b")
    active.promote(first, validator=validate_demo_runtime_bundle)
    active.promote(second, validator=validate_demo_runtime_bundle)

    state = active.rollback(validator=validate_demo_runtime_bundle)

    assert state["current"]["generation_id"] == first.name
    assert state["previous"]["generation_id"] == second.name
    assert active.resolve_current_bundle() == first.resolve()


def test_rollback_refuses_a_corrupt_previous_without_changing_pointer(tmp_path: Path) -> None:
    active = _store(tmp_path)
    first = _write_bundle(active.generations_root / "pgcisco-aaaaaaaaaaaaaaaa", fingerprint_character="a")
    second = _write_bundle(active.generations_root / "pgcisco-bbbbbbbbbbbbbbbb", fingerprint_character="b")
    active.promote(first, validator=validate_demo_runtime_bundle)
    active.promote(second, validator=validate_demo_runtime_bundle)
    previous_bytes = active.pointer_path.read_bytes()
    (first / "runtime-inputs.json").write_text("{}", encoding="utf-8")

    with pytest.raises(ValueError, match="receipt hash"):
        active.rollback(validator=validate_demo_runtime_bundle)

    assert active.pointer_path.read_bytes() == previous_bytes
    assert active.resolve_current_bundle() == second.resolve()


def test_concurrent_promotions_keep_a_valid_previous_generation(tmp_path: Path) -> None:
    active = _store(tmp_path)
    first = _write_bundle(active.generations_root / "pgcisco-aaaaaaaaaaaaaaaa", fingerprint_character="a")
    second = _write_bundle(active.generations_root / "pgcisco-bbbbbbbbbbbbbbbb", fingerprint_character="b")
    barrier = threading.Barrier(2)

    def validate_after_both_candidates_are_ready(bundle: Path) -> None:
        barrier.wait(timeout=5)
        validate_demo_runtime_bundle(bundle)

    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(
            lambda path: active.promote(path, validator=validate_after_both_candidates_are_ready),
            (first, second),
        ))

    state = active.status()
    assert {state["current"]["generation_id"], state["previous"]["generation_id"]} == {
        first.name, second.name,
    }
    assert all(result["schema"] == ACTIVE_POINTER_SCHEMA for result in results)


def test_generation_builder_strips_qa_and_promotes_only_runtime_files(tmp_path: Path) -> None:
    source = _write_bundle(tmp_path / "source", runtime=False, qa=True)
    (source / "index" / "index_manifest.json").write_text("{}", encoding="utf-8")
    (source / "pageindex").mkdir()
    (source / "pageindex" / "tree.json").write_text("{}", encoding="utf-8")
    active = _store(tmp_path)

    generation = prepare_and_promote_demo_bundle(
        source, active, validator=validate_demo_runtime_bundle,
    )

    assert validate_demo_runtime_bundle(generation)
    assert not (generation / "questions.jsonl").exists()
    assert not (generation / "scoring").exists()
    assert not (generation / "pageindex").exists()
    assert active.status()["current"]["generation_id"] == generation.name
    assert active.resolve_current_bundle() == generation.resolve()


def test_new_generation_id_changes_when_index_payload_changes(tmp_path: Path) -> None:
    source = _write_bundle(tmp_path / "source", runtime=False)
    active = _store(tmp_path)

    first = prepare_and_promote_demo_bundle(
        source, active, validator=validate_demo_runtime_bundle,
    )
    (source / "index" / "index_manifest.json").write_text('{"generation":2}', encoding="utf-8")
    second = prepare_and_promote_demo_bundle(
        source, active, validator=validate_demo_runtime_bundle,
    )

    assert first.name != second.name
    assert first.name.startswith("pgcisco-")
    assert second.name.startswith("pgcisco-")
    assert active.status()["previous"]["generation_id"] == first.name
    assert active.resolve_current_bundle() == second.resolve()


def test_payload_drift_is_rejected_and_failed_build_cleans_staging(tmp_path: Path) -> None:
    source = _write_bundle(tmp_path / "source", runtime=False)
    active = _store(tmp_path)
    generation = prepare_and_promote_demo_bundle(
        source, active, validator=validate_demo_runtime_bundle,
    )
    (generation / "index" / "index_manifest.json").write_text('{"tampered":true}', encoding="utf-8")

    with pytest.raises(ValueError, match="payload hash"):
        active.resolve_current_bundle()

    clean_source = _write_bundle(tmp_path / "clean-source", runtime=False)
    clean_active = _store(tmp_path / "failed-build")

    def fail_validation(_bundle: Path) -> None:
        raise ValueError("injected validation failure")

    with pytest.raises(ValueError, match="injected validation failure"):
        prepare_and_promote_demo_bundle(clean_source, clean_active, validator=fail_validation)

    assert not list(clean_active.generations_root.glob(".staging-*"))
    assert not clean_active.pointer_path.exists()
