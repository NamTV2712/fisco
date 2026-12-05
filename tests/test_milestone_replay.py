"""Unit tests for M0 unified milestone replay verification and split-exposure guarantees."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path

import pytest

from scripts.financebench_dev_pack import _select_rows
from scripts.run_milestone_replay import VN_SPLIT_MANIFEST_PATH, run_milestone_replay, verify_replay_inputs
from src.evaluation.filing_dev import development_inputs


def test_dev_provisioner_filters_raw_rows_before_decoding(tmp_path: Path) -> None:
    dev = b'{"financebench_id":"financebench_id_00001","question":"dev"}\n'
    mixed = dev + b'{"financebench_id":"financebench_id_00002","invalid_body":\xff\n'
    source = tmp_path / "combined.jsonl"
    target = tmp_path / "dev.jsonl"
    source.write_bytes(mixed)
    _select_rows(source, target, field="financebench_id", allowed={"financebench_id_00001"},
                 original_hash="sha256:" + hashlib.sha256(mixed).hexdigest())
    assert target.read_bytes() == dev


def test_development_inputs_reports_missing_source_by_name(tmp_path: Path) -> None:
    missing = tmp_path / "missing_financebench.jsonl"
    with pytest.raises(FileNotFoundError, match="missing_financebench.jsonl"):
        development_inputs(source_path=missing)


def test_verify_replay_inputs_reports_all_missing_inputs_by_name(tmp_path: Path) -> None:
    manifest, errors = verify_replay_inputs(
        "all",
        sec_source_path=tmp_path / "no_questions.jsonl",
        p1_run=tmp_path / "no_p1_run",
        p1_page_cache=tmp_path / "no_pages.jsonl",
        vn_fixture_path=tmp_path / "no_vn_fixture.json",
        check_models=False,
    )
    assert "grader_sha256" in manifest
    assert "source_sha256" in manifest
    joined = "\n".join(errors)
    assert "MISSING sec_question_source" in joined
    assert "MISSING sec_pdf_page_cache" in joined
    assert "MISSING sec_embedding_manifest" in joined
    assert "MISSING sec_index_manifest" in joined
    assert "MISSING sec_embedded_chunks" in joined
    assert "MISSING vn_question_fixture" in joined


def test_run_milestone_replay_preserves_existing_run_directory(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    out_dir = tmp_path / "m0-run"
    out_dir.mkdir()
    (out_dir / "scorecard.json").write_text('{"milestone": "M0"}\n', encoding="utf8")
    monkeypatch.setattr(
        "scripts.run_milestone_replay.verify_replay_inputs",
        lambda market, **kw: ({"grader_sha256": "abc", "source_sha256": "def"}, []),
    )
    with pytest.raises(FileExistsError, match="scorecard.json"):
        run_milestone_replay(milestone="M0", market="sec", out_dir=out_dir)


def test_vn_split_manifest_marks_opened_validation_issuers_as_development_exposed() -> None:
    doc = json.loads(VN_SPLIT_MANIFEST_PATH.read_bytes())
    val = doc["splits"]["validation_reserved"]
    sealed = doc["splits"]["sealed_test_reserved"]
    assert "development_exposed" in val["status"]
    val_tickers = {t for group in val["issuers"].values() for t in group}
    assert val_tickers == {"MSN", "GAS", "DGC", "MBB", "BID", "HCM"}
    assert sealed["status"] == "sealed_one_shot_blind_test"
    sealed_tickers = {t for group in sealed["issuers"].values() for t in group}
    assert sealed_tickers == {"SAB", "REE", "FRT", "CTG", "VPB", "VND"}
    assert val_tickers.isdisjoint(sealed_tickers)
