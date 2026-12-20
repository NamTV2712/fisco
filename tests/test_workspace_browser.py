"""Browser regressions for the single-user research composer. No server or provider calls."""

import json
import os
import re
from pathlib import Path
from urllib.parse import urlsplit

import pytest

playwright = pytest.importorskip("playwright.sync_api")
ASSETS = Path(__file__).resolve().parents[1] / "src/research_ui"


@pytest.mark.skipif(not os.getenv("FILINGSCOPE_TEST_BROWSER_PATH"), reason="Browser executable required")
def test_workspace_scope_busy_retry_and_comparison():
    requests = []
    errors = []
    workspace = {"companies": ["Cisco Systems, Inc."], "live_sec_enabled": True, "vn_enabled": True}
    workspace["filings"] = [{
        "id": "test-doc", "company": "Cisco Systems, Inc.", "ticker": "CSCO", "period": "FY2026",
        "form": "10-K", "filed": "2026-09-01", "accession": "test-accession", "url": "https://www.sec.gov/",
        "figures": [{"metric": "total_assets", "amount": "123456789012345678", "currency": "USD", "tag": "Assets"}],
    }]
    catalog = {"companies": [
        {"ticker": "VCB", "name": "Vietcombank", "sector": "banking"},
        {"ticker": "TCB", "name": "Techcombank", "sector": "banking"},
        {"ticker": "VNM", "name": "Vinamilk", "sector": "corporate"},
        {"ticker": "FPT", "name": "FPT Corporation", "sector": "corporate"},
    ]}

    for company in catalog["companies"]:
        company["filings"] = [
            {"fiscal_year": year, "source_id": f"{company['ticker']}-{year}", "cached_locally": True}
            for year in (2023, 2024, 2025)
        ]

    def respond(route):
        path = urlsplit(route.request.url).path
        if path in {"/", "/research.js", "/research.css"}:
            return route.fulfill(path=ASSETS / (path[1:] or "index.html"))
        if path == "/api/research":
            requests.append(route.request.post_data_json)
            if len(requests) in {1, 3, 4}:
                return route.fulfill(status=409, json={"message": "Another question is running. Try again when it finishes."})
            if len(requests) >= 5:
                banks = len(requests) == 5
                tickers = ["VCB", "TCB"] if banks else ["FPT", "VNM"]
                return route.fulfill(content_type="application/x-ndjson", body=json.dumps({
                    "type": "result", "result": {
                        "status": "VERIFIED", "answer": "Peer comparison",
                        "sources": [{"id": tk, "ticker": tk, "period": "FY2024", "page": 13} for tk in tickers],
                        "cells": [{"ticker": tk, "metric_id": "pretax_income" if banks else "revenue", "value": "42000000",
                                   "unit": "VND", "status": "verified", "fiscal_period": "FY2024",
                                   "reporting_scope": "consolidated"} for tk in tickers],
                    },
                }) + "\n")
            return route.fulfill(content_type="application/x-ndjson", body=json.dumps({
                "type": "result", "result": {"status": "ABSTAIN", "answer": "Test reply", "sources": []},
            }) + "\n")
        return route.fulfill(json={"/api/workspace": workspace, "/api/vn/top50": catalog}.get(path, {}))

    with playwright.sync_playwright() as pw:
        browser = pw.chromium.launch(headless=True, executable_path=os.environ["FILINGSCOPE_TEST_BROWSER_PATH"])
        page = browser.new_page()
        page.set_default_timeout(7000)
        page.route("**/*", respond)
        page.on("pageerror", lambda error: errors.append(str(error)))
        page.add_init_script("""localStorage.setItem("fisco.ui.prefs.v3", JSON.stringify({lang:"vi", onboardingDone:true}))""")
        page.goto("http://127.0.0.1:8765/#/workspace/research")
        box = page.locator("#research-question-input")
        company = page.get_by_label("Chọn doanh nghiệp", exact=True)
        period = page.get_by_label("Kỳ báo cáo", exact=True)
        source = page.locator("#composer-source-select")
        run = page.locator("#run-research-btn")
        company.click()
        page.get_by_role("button", name=re.compile("CSCO.*Cisco")).first.click()
        period.select_option("FY2026")
        source.select_option("vn_filings")
        assert "Cisco" not in company.inner_text() and not period.input_value()
        assert period.locator("option[value=FY2026]").count() == 0
        period.select_option("FY2025")
        question = "Doanh thu thuần năm 2024 của FPT là bao nhiêu?"
        box.fill(question)
        # Two synchronous submits, before the running state is painted.
        run.evaluate("(button) => { button.click(); button.click(); }")
        page.get_by_text(re.compile("Đang chờ tác vụ trước")).first.wait_for()
        page.get_by_text("Test reply", exact=True).first.wait_for()
        assert len(requests) == 2 and requests[0] == requests[1]
        assert requests[0]["question"] == question and requests[0]["source_mode"] == "vn_filings"
        box.fill("Doanh thu thuần năm 2024 là bao nhiêu?")
        company.click()
        page.get_by_role("button", name=re.compile("FPT.*FPT Corporation")).first.click()
        run.click()
        page.get_by_text(re.compile("Đang chờ tác vụ trước")).first.wait_for()
        page.get_by_role("button", name="Dừng", exact=True).first.click()
        page.wait_for_timeout(1200)
        assert len(requests) == 3 and requests[-1]["question"].startswith("FPT: ")
        assert not box.input_value().startswith("FPT: ")
        box.fill("")
        company.click()
        page.get_by_role("button", name=re.compile("CSCO.*Cisco")).first.click()
        period.select_option("FY2026")
        page.evaluate("location.hash = '/workspace/compare'")
        peer_b = page.get_by_label("Doanh nghiệp B")
        assert peer_b.locator('option[value="VCB"]').is_disabled()
        assert page.get_by_label("Chỉ tiêu tài chính").locator('option[value="doanh thu thuần"]').is_disabled()
        compare = page.get_by_role("button", name="So sánh & mở biểu đồ")
        compare.click()
        page.get_by_text(re.compile("Đang chờ tác vụ trước")).first.wait_for()
        question = "So sánh lợi nhuận trước thuế năm 2024 giữa VCB và TCB"
        page.get_by_role("img", name=question).locator("canvas").wait_for()
        assert page.url.endswith("/workspace/compare")
        assert len(requests) == 5 and requests[3] == requests[4]
        assert requests[4]["question"] == question and requests[4]["source_mode"] == "vn_filings"
        page.get_by_role("button", name=re.compile("Nguồn 2 .*TCB")).wait_for()
        page.get_by_role("combobox", name="Năm", exact=True).select_option("2023")
        assert not page.get_by_role("img", name=question).count()
        sample = "So sánh doanh thu thuần năm 2024 giữa FPT và VNM"
        page.get_by_role("button", name=sample).click()
        page.get_by_role("img", name=sample).locator("canvas").wait_for()
        assert peer_b.input_value() == "VNM" and page.get_by_role("combobox", name="Năm", exact=True).input_value() == "2024"
        assert page.url.endswith("/workspace/compare") and requests[-1]["question"] == sample
        page.evaluate("location.hash = '/workspace/research'")
        assert "Cisco" in company.inner_text() and period.input_value() == "FY2026"
        box.fill("Tổng cổ tức chi trả của Apple trong FY2025 là bao nhiêu?")
        assert source.input_value() == "live_sec" and not period.input_value()
        box.fill("What was FPT's net revenue in 2025?")
        assert source.input_value() == "vn_filings"
        box.fill("What were Cisco's total assets in FY2026?")
        assert source.input_value() == "frozen"
        page.evaluate("location.hash = '/workspace/companies'")
        page.get_by_role("row").filter(has_text="CSCO").get_by_role("button", name="Hồ sơ").first.click()
        page.get_by_text("123.456.789.012.345.678 USD", exact=True).wait_for()
        assert page.get_by_role("link", name="test-accession").get_attribute("href") == "https://www.sec.gov/"
        assert not errors
        browser.close()
