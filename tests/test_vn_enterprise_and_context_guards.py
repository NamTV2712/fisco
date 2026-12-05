"""Tests for strict scanned OCR unit/scope context provenance, Enterprise Pilot VN_HOSE
wiring (API market guard + worker audit trail), and versioned VN split manifest disjointness.
"""

from __future__ import annotations

import json
from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest

from src.ingestion.vn_pdf_parser import VnOcrBox, VnOcrPageResult
from src.ingestion.vn_sector_ocr_extractors import (
    _detect_scanned_unit,
    _detect_scope,
    parse_and_verify_scanned_banking_b03_page,
    resolve_statement_context,
)
from src.runtime.market_provider import UnsupportedMarketError


def test_empty_header_never_silently_defaults_unit_or_scope() -> None:
    """Empty or OCR-blank headers MUST return unresolved, NEVER silent 1 VND + consolidated."""
    assert _detect_scanned_unit("") == (None, None)
    assert _detect_scanned_unit("Báo cáo kết quả hoạt động kinh doanh năm 2024") == (None, None)
    assert _detect_scope("") is None
    assert _detect_scope("Đơn vị tính: triệu đồng") is None

    ctx = resolve_statement_context(header_text="")
    assert ctx.resolved is False
    assert "unit_missing" in ctx.conflicts
    assert "scope_missing" in ctx.conflicts


def test_conflicting_unit_or_scope_sources_fail_closed() -> None:
    ctx_unit_conflict = resolve_statement_context(
        header_text="Báo cáo kết quả hoạt động hợp nhất — Đơn vị tính: triệu đồng",
        official_unit=(Decimal("1"), "VND"),
        official_scope="consolidated",
    )
    assert ctx_unit_conflict.resolved is False
    assert any(c.startswith("unit_conflict:") for c in ctx_unit_conflict.conflicts)

    ctx_scope_conflict = resolve_statement_context(
        header_text="Báo cáo tài chính riêng — Đơn vị tính: VND",
        official_scope="consolidated",
    )
    assert ctx_scope_conflict.resolved is False
    assert any(c.startswith("scope_conflict:") for c in ctx_scope_conflict.conflicts)


def test_continuation_page_inherits_explicit_unit_and_scope_from_prior_page() -> None:
    ctx = resolve_statement_context(
        header_text="Báo cáo kết quả hoạt động (tiếp theo)",
        prior_page_unit=(Decimal("1000000"), "VND"),
        prior_page_scope="consolidated",
    )
    assert ctx.resolved is True
    assert ctx.unit_mult == Decimal("1000000")
    assert ctx.unit_label == "VND"
    assert ctx.unit_source == "prior_page_header"
    assert ctx.scope == "consolidated"
    assert ctx.scope_source == "prior_page_header"


def test_scanned_banking_extractor_refuses_blank_header_without_provenance() -> None:
    page = VnOcrPageResult(
        engine_id="stub",
        page_1based=13,
        page_width_pt=595.0,
        page_height_pt=842.0,
        rotation=0,
        image_width=1488,
        image_height=2105,
        dpi=180.0,
        boxes=(
            VnOcrBox(text="2024", bbox_px=(900, 300, 1025, 335), bbox_pdf=(360.0, 120.0, 410.0, 134.0), confidence=0.99),
            VnOcrBox(text="2023", bbox_px=(1150, 300, 1275, 335), bbox_pdf=(460.0, 120.0, 510.0, 134.0), confidence=0.99),
        ),
        model_fingerprint="stub_fp",
    )
    recs, eqs = parse_and_verify_scanned_banking_b03_page(
        page,
        full_pil_img=None,
        ocr_engine=None,
        content_sha256="deadbeef",
    )
    assert recs == []
    assert eqs == []


def test_enterprise_pilot_market_guard_accepts_us_sec_and_vn_hose_only() -> None:
    pytest.importorskip("authlib")
    pytest.importorskip("starlette")
    from src.enterprise.pilot_api import PILOT_SUPPORTED_MARKETS, _require_pilot_market

    assert "US_SEC" in PILOT_SUPPORTED_MARKETS
    assert "VN_HOSE" in PILOT_SUPPORTED_MARKETS
    assert _require_pilot_market(None) == "US_SEC"
    assert _require_pilot_market("US_SEC") == "US_SEC"
    assert _require_pilot_market("VN_HOSE") == "VN_HOSE"
    assert _require_pilot_market("VN") == "VN_HOSE"
    with pytest.raises(UnsupportedMarketError):
        _require_pilot_market("JP_EDINET")


def test_enterprise_pilot_worker_executes_vn_query_with_pdf_version_audit() -> None:
    pytest.importorskip("psycopg")
    from src.enterprise.pilot_worker import PilotWorker

    audit_calls: list[tuple[str, str, str, str, str]] = []

    class _FakeStore:
        def audit(self, db: Any, workspace: str, actor: str, role: str, action: str, target: str) -> None:
            audit_calls.append((workspace, actor, role, action, target))

    class _FakeService:
        root = Path(".local/filingscope/live-sec")

    class _FakeVnProvider:
        def answer_question(self, question: str, *, knowledge_as_of: str | None = None, language: str = "vi") -> dict[str, Any]:
            return {
                "status": "VERIFIED",
                "answer": "Doanh thu thuần FPT FY2024 là 62.848.794.351.367 VND [Source 1].",
                "cells": [{"ticker": "FPT", "value": "62848794351367", "unit": "VND"}],
                "sources": [
                    {
                        "source_id": "FPT_FY2024_ANNUAL",
                        "content_sha256": "sha256:041c5a2ac49f0e8f4a29f2b1fdb82aea00608579ad33c0606adf9ad06dd8da40",
                        "page": 151,
                    }
                ],
            }

    worker = PilotWorker(_FakeStore(), _FakeService(), "ws-vn-demo", vn_provider=_FakeVnProvider())  # type: ignore[arg-type]
    job = {
        "job_type": "vn_query",
        "workspace_id": "ws-vn-demo",
        "payload_json": {
            "question": "Doanh thu thuần hợp nhất năm 2024 của FPT là bao nhiêu?",
            "cutoff": "2025-12-31",
            "language": "vi",
            "actor": "analyst@company.vn",
            "role": "analyst",
        },
    }
    res, commit_fn = worker.process(job)
    assert res["status"] == "VERIFIED"
    assert res["market"] == "VN_HOSE"
    assert res["workspace_id"] == "ws-vn-demo"
    assert any("FPT_FY2024_ANNUAL" in pv for pv in res["pdf_versions"])
    assert commit_fn is not None
    commit_fn(None)  # type: ignore[arg-type]
    assert len(audit_calls) == 1
    ws, actor, role, action, target = audit_calls[0]
    assert ws == "ws-vn-demo"
    assert actor == "analyst@company.vn"
    assert action == "vn.query"
    assert "FPT_FY2024_ANNUAL" in target


def test_vn_eval_split_manifest_is_strictly_issuer_disjoint_and_in_top50() -> None:
    manifest_path = Path("docs/VN_EVAL_SPLIT_MANIFEST.json")
    catalog_path = Path("docs/examples/vn_top50_catalog.json")
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    catalog = json.loads(catalog_path.read_text(encoding="utf-8"))
    top50_tickers = {c["ticker"] for c in catalog["companies"]}

    def _flat(split_key: str) -> set[str]:
        iss = manifest["splits"][split_key]["issuers"]
        return {tk for grp in iss.values() for tk in grp}

    dev = _flat("dev_regression")
    val = _flat("validation_reserved")
    test = _flat("sealed_test_reserved")

    assert len(dev) == 9
    assert len(val) == 6
    assert len(test) == 6
    assert dev.isdisjoint(val)
    assert dev.isdisjoint(test)
    assert val.isdisjoint(test)
    # Every validation and sealed test issuer must exist in our official HOSE Top-50 catalog
    assert val <= top50_tickers
    assert test <= top50_tickers
