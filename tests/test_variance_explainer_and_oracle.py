"""Tests for Milestone C (Cross-Market Metric Change & Verified Management Explanation Engine,
HTTP `/api/variance/explain`, MCP `explain_metric_change`) and Milestone B (FinanceBench Oracle Probe helpers).
"""

from __future__ import annotations

import io
import json
from datetime import date
from http.client import HTTPConnection
from pathlib import Path
from threading import Thread
from typing import Any

from scripts.run_financebench_oracle_probe import _classify_unsupported_bucket
from scripts.run_local_research import LocalResearchServer
from src.agent.specialist_graph import SpecialistResearchGraph
from src.mcp.sec_server import FilingScopeSecMcpServer
from src.runtime.live_sec import LiveSecService
from src.runtime.variance_explainer import (
    explain_metric_change,
    verify_management_explanation_passage,
)
from tests.test_live_sec_service import FakeSecClient, _base_fixtures


def test_verify_management_explanation_enforces_metric_direction_period_and_causal() -> None:
    # 1. Valid Vietnamese passage matching metric + increase + 2024 + causal driver
    ok, checks, reason = verify_management_explanation_passage(
        "Trong năm 2024, doanh thu thuần hợp nhất tăng trưởng 19,4% chủ yếu nhờ mảng CNTT nước ngoài mở rộng tại Nhật Bản.",
        metric_id="revenue",
        direction="increase",
        current_period="FY2024",
    )
    assert ok is True
    assert reason == "verified"
    assert all(checks.values())

    # 2. Opposite direction MUST fail
    ok_dir, checks_dir, reason_dir = verify_management_explanation_passage(
        "Trong năm 2024, doanh thu thuần giảm mạnh do nhu cầu tiêu dùng yếu.",
        metric_id="revenue",
        direction="increase",
        current_period="FY2024",
    )
    assert ok_dir is False
    assert checks_dir["direction"] is False
    assert "direction" in reason_dir

    # 3. Wrong year/period MUST fail
    ok_per, checks_per, _ = verify_management_explanation_passage(
        "Trong năm 2022, doanh thu thuần tăng trưởng nhờ mở rộng xuất khẩu.",
        metric_id="revenue",
        direction="increase",
        current_period="FY2024",
    )
    assert ok_per is False
    assert checks_per["period"] is False

    # 4. Missing causal driver MUST fail
    ok_c, checks_c, _ = verify_management_explanation_passage(
        "Năm 2024 doanh thu thuần tăng lên 62.848 tỷ đồng.",
        metric_id="revenue",
        direction="increase",
        current_period="FY2024",
    )
    assert ok_c is False
    assert checks_c["causal"] is False


class _VarianceVnStub:
    def answer_question(self, question: str, *, knowledge_as_of: str | None = None, language: str = "vi") -> dict[str, Any]:
        q = question.casefold()
        if "biên lợi nhuận gộp" in q:
            if "2023" in q:
                return {
                    "status": "VERIFIED",
                    "cells": [{"ticker": "FPT", "value": "0.3860", "value_kind": "ratio", "unit": "%", "display_value": "38.60%"}],
                    "sources": [{"source_id": "FPT_FY2024_ANNUAL", "page": 151}],
                }
            if "2024" in q:
                return {
                    "status": "VERIFIED",
                    "cells": [{"ticker": "FPT", "value": "0.3771", "value_kind": "ratio", "unit": "%", "display_value": "37.71%"}],
                    "sources": [{"source_id": "FPT_FY2024_ANNUAL", "page": 151}],
                }
        if "doanh thu thuần" in q:
            if "2023" in q:
                return {
                    "status": "VERIFIED",
                    "cells": [{"ticker": "FPT", "value": "52617900827385", "value_kind": "amount", "unit": "VND", "currency": "VND"}],
                    "sources": [{"source_id": "FPT_FY2024_ANNUAL", "page": 151}],
                }
            if "2024" in q:
                return {
                    "status": "VERIFIED",
                    "cells": [{"ticker": "FPT", "value": "62848794351367", "value_kind": "amount", "unit": "VND", "currency": "VND"}],
                    "sources": [{"source_id": "FPT_FY2024_ANNUAL", "page": 151}],
                }
        return {"status": "ABSTAIN", "cells": [], "sources": []}


class _VarianceSecStub:
    def answer_live_question(self, question: str, *, knowledge_as_of: str | None = None, language: str = "en") -> dict[str, Any]:
        if "FY2023" in question:
            return {
                "status": "VERIFIED",
                "cells": [{"ticker": "CSCO", "value": "0.6250", "value_kind": "ratio", "unit": "%", "display_value": "62.50%"}],
                "sources": [{"accession": "0000858877-24-000100"}],
            }
        if "FY2024" in question:
            return {
                "status": "VERIFIED",
                "cells": [{"ticker": "CSCO", "value": "0.6462", "value_kind": "ratio", "unit": "%", "display_value": "64.62%"}],
                "sources": [{"accession": "0000858877-24-000100"}],
            }
        return {"status": "ABSTAIN", "cells": [], "sources": []}

    def explain_margin_change(self, **kwargs: Any) -> dict[str, Any]:
        return {
            "drivers": [
                {
                    "accession": "0000858877-24-000100",
                    "quoted_span": "Gross margin increased in FY2024 primarily due to favorable product mix and lower component costs.",
                }
            ]
        }


def test_explain_metric_change_partial_without_explanation_and_verified_with_driver() -> None:
    # 1. VN gross margin change with stub (no cache -> no explanation found) => PARTIAL with exact -0.89 pp / -89 bps!
    vn_res = explain_metric_change(
        ticker="FPT",
        metric_id="gross_margin",
        prior_period="FY2023",
        current_period="FY2024",
        market="VN_HOSE",
        vn_provider=_VarianceVnStub(),
        language="vi",
        clock=lambda: date(2026, 6, 15),
    )
    assert vn_res["schema"] == "fisco-variance-explanation-v1"
    assert vn_res["status"] == "PARTIAL"
    assert vn_res["explanation_status"] == "withheld_unmatched"
    assert vn_res["knowledge_as_of"] == "2026-06-15"
    assert vn_res["change"]["value_kind"] == "percentage_point"
    assert vn_res["change"]["delta_raw"] == "-0.89"
    assert vn_res["change"]["delta_bps"] == -89
    assert vn_res["change"]["direction"] == "decrease"
    assert len(vn_res["sources"]) == 2

    # 2. VN revenue change => exact amount + YoY % (+19.44%)
    vn_rev = explain_metric_change(
        ticker="FPT",
        metric_id="revenue",
        prior_period="FY2023",
        current_period="FY2024",
        market="VN_HOSE",
        vn_provider=_VarianceVnStub(),
        language="en",
    )
    assert vn_rev["status"] == "PARTIAL"
    assert vn_rev["change"]["direction"] == "increase"
    assert vn_rev["change"]["pct_change_raw"] == "19.44"
    assert vn_rev["change"]["pct_change_display"] == "+19.44%"

    # 3. SEC gross margin with verified driver matching metric + increase + FY2024 + causal => VERIFIED!
    sec_res = explain_metric_change(
        ticker="CSCO",
        metric_id="gross_margin",
        prior_period="FY2023",
        current_period="FY2024",
        market="US_SEC",
        sec_service=_VarianceSecStub(),
        language="en",
    )
    assert sec_res["status"] == "VERIFIED"
    assert sec_res["explanation_status"] == "verified"
    assert sec_res["change"]["delta_raw"] == "2.12"
    assert sec_res["change"]["delta_bps"] == 212
    assert len(sec_res["management_explanations"]) == 1


def test_variance_explain_via_http_and_mcp(tmp_path: Path) -> None:
    sec_svc = LiveSecService(root=tmp_path / "sec", client=FakeSecClient(_base_fixtures()))
    vn_stub = _VarianceVnStub()

    # MCP JSON-RPC call
    mcp = FilingScopeSecMcpServer(sec_svc, vn_provider=vn_stub)
    req = {
        "jsonrpc": "2.0",
        "id": 1,
        "method": "tools/call",
        "params": {
            "name": "explain_metric_change",
            "arguments": {"ticker": "FPT", "metric_id": "revenue", "prior_period": "FY2023", "current_period": "FY2024", "market": "VN_HOSE"},
        },
    }
    out_buf = io.StringIO()
    mcp.serve_stdio(stdin=io.StringIO(json.dumps(req) + "\n"), stdout=out_buf)
    resp = json.loads(out_buf.getvalue().splitlines()[0])
    payload = resp["result"]["structuredContent"]
    assert payload["schema"] == "fisco-variance-explanation-v1"
    assert payload["change"]["pct_change_raw"] == "19.44"

    # HTTP POST /api/variance/explain
    with LocalResearchServer(0, SpecialistResearchGraph(), live_sec_service=sec_svc, vn_provider=vn_stub) as server:  # type: ignore[arg-type]
        thread = Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            conn = HTTPConnection("127.0.0.1", server.server_port, timeout=10)
            try:
                body = json.dumps({"ticker": "FPT", "metric_id": "gross_margin", "prior_period": "FY2023", "current_period": "FY2024", "market": "VN_HOSE"})
                conn.request("POST", "/api/variance/explain", body, {"Content-Type": "application/json", "Origin": server.url})
                r = conn.getresponse()
                assert r.status == 200
                data = json.loads(r.read())
                assert data["status"] == "PARTIAL"
                assert data["change"]["delta_bps"] == -89
            finally:
                conn.close()
        finally:
            server.shutdown()
            thread.join(timeout=5)


def test_financebench_unsupported_triage_buckets() -> None:
    assert _classify_unsupported_bucket("Has AMCOR's quick ratio improved between FY2023 and FY2022?") == "in_scope_candidate_quantitative_metric"
    assert _classify_unsupported_bucket("Is 3M a capital-intensive business based on FY2022 data?") == "out_of_scope_subjective_or_guidance"
    assert _classify_unsupported_bucket("What Was AMCOR's Adjusted Non GAAP EBITDA for FY 2023") == "out_of_scope_custom_nongaap_or_segment_exclusion"
    assert _classify_unsupported_bucket("What are the geographies that Pepsico primarily operates in?") == "in_scope_candidate_disclosure_or_8k"


def test_vn_unseen_validation_general_bug_regressions() -> None:
    from decimal import Decimal
    from src.ingestion.vn_pdf_parser import detect_vn_table_unit
    from src.ingestion.vn_table_extractor import _parse_statement_as_of_date
    from src.runtime.vietnam_provider import VietnamVasProvider

    # 1. PaddleOCR Latin recognizer dropping 'ệ' in 'Triệu VND' -> 'Triu VND' must still parse 1,000,000x
    unit, mult, disp = detect_vn_table_unit("Đơn vị tính: Triu VND")
    assert unit == "VND"
    assert mult == Decimal("1000000")
    assert disp == "triệu đồng"

    # 2. Big 4 Vietnam dot/hyphen balance-sheet date headers (31.12.2024, 30-06-2024)
    assert _parse_statement_as_of_date("31.12.2024 VND") == "2024-12-31"
    assert _parse_statement_as_of_date("30-06-2024") == "2024-06-30"
    assert _parse_statement_as_of_date("31/12/2023") == "2023-12-31"

    # 3. HCM ticker disambiguation: allow possessive/fiscal company mentions, block Ho Chi Minh City locations
    prov = VietnamVasProvider(auto_fetch_top50=False, auto_fetch_hose=False)
    assert [x.ticker for x in prov.extract_issuers_from_question("Tổng nợ phải trả năm 2024 của HCM là bao nhiêu?")] == ["HCM"]
    assert [x.ticker for x in prov.extract_issuers_from_question("Doanh thu năm 2024 của FPT tại TP. HCM là bao nhiêu?")] == ["FPT"]


def test_vn_validation_30_suite_split_manifest_hygiene() -> None:
    root = Path(__file__).resolve().parent.parent
    manifest = json.loads((root / "docs" / "VN_EVAL_SPLIT_MANIFEST.json").read_text(encoding="utf-8"))
    val_issuers = {tk for grp in manifest["splits"]["validation_reserved"]["issuers"].values() for tk in grp}
    dev_issuers = {tk for grp in manifest["splits"]["dev_regression"]["issuers"].values() for tk in grp}
    sealed_issuers = {tk for grp in manifest["splits"]["sealed_test_reserved"]["issuers"].values() for tk in grp}

    suite = json.loads((root / "tests" / "fixtures" / "vn_validation_30_suite.json").read_text(encoding="utf-8"))
    cases = suite["cases"]
    assert len(cases) == 30
    seen_issuers: set[str] = set()
    for c in cases:
        for tk in str(c["issuer"]).split(","):
            t = tk.strip().upper()
            assert t in val_issuers, f"Case {c['id']} references non-validation issuer {t}"
            assert t not in dev_issuers, f"Case {c['id']} leaks dev issuer {t}"
            assert t not in sealed_issuers, f"Case {c['id']} leaks SEALED test issuer {t}"
            seen_issuers.add(t)
    assert seen_issuers == val_issuers
