"""Read-only assistant tools, conversational scope and guarded hosted help."""

from types import SimpleNamespace
from unittest.mock import Mock
from urllib.parse import unquote, urlsplit

import pytest
from fastapi.testclient import TestClient

from scripts.run_local_research import LocalResearchServer
from src.runtime.vietnam_provider import VietnamVasProvider
from src.runtime.workspace_assistant import AssistantInput, answer_assistant
from src.storage.metadata_store import resolve_metadata_postgres_dsn


@pytest.fixture
def workspace(tmp_path):
    row = SimpleNamespace(ticker="CSCO", company="Cisco Systems, Inc.", document_id="cisco",
                          form="10-K", fiscal_year=2026, source_url="https://www.sec.gov/")
    runtime = SimpleNamespace(filing_inventory={"cisco": row})
    vn = VietnamVasProvider(root=tmp_path)
    with LocalResearchServer(0, None, filing_runtime=runtime, vn_provider=vn) as server:
        with TestClient(server.app, base_url=server.url) as client:
            yield server, client


def test_workspace_uses_existing_planners_and_preserves_followup_period(workspace):
    server, client = workspace

    def plan(question, context=None):
        return client.post("/api/assistant", json={"message": question, "context": context}).json()

    initial = plan("What is Cisco FY2026 revenue?")
    assert initial["research"]["source_mode"] == "frozen"
    follow = plan("What about total assets?", initial["context"])
    assert "FY2026" in follow["research"]["question"] and "CSCO" in follow["research"]["question"]
    change = plan("And FY2025?", follow["context"])
    assert "FY2026" not in change["research"]["question"]
    assert change["context"]["metric"] == "total_assets"
    assert "research" not in plan("Microsoft FY2025 revenue?")
    server.live_sec_service = Mock()
    assert plan("Microsoft FY2025 revenue?")["research"]["source_mode"] == "live_sec"
    initial = plan("Doanh thu thuần riêng lẻ của FPT quý 3 năm 2025?")
    follow = plan("Còn lợi nhuận trước thuế thì sao?", initial["context"])
    assert follow["research"]["source_mode"] == "vn_filings"
    assert "Q3 FY2025" in follow["research"]["question"]
    assert follow["context"]["scope"] == "parent"
    next_q = plan("Còn quý 2?", follow["context"])
    assert next_q["context"]["period"] == "Q2 FY2025"
    assert "Q3" not in next_q["research"]["question"]
    assert "pretax_income" in next_q["research"]["question"]
    assert "research" not in plan("Giải thích EBITDA", follow["context"])


def test_catalog_filters_and_never_asks_model_for_figures(workspace):
    server, _ = workspace
    writer = Mock()
    result = answer_assistant(AssistantInput(message="Find Cisco filings"), server, writer)
    assert result["sources"][0]["local_pdf_url"] == "/api/filings/cisco.pdf"
    server.live_sec_service = Mock()
    server.live_sec_service.find_filings.return_value = {"filings": [
        dict(accession="xyz", form="10-K", filing_date="2025-11-01", report_date="2025-09-30",
             official_url="https://www.sec.gov/Archives/report.htm"),
    ]}
    result = answer_assistant(AssistantInput(message="Find Apple 10-K reports for 2025"), server, writer)
    assert result["sources"][0]["accession"] == "xyz"
    follow = answer_assistant(AssistantInput(message="What about revenue?", context=result["context"]), server, writer)
    assert follow["research"]["source_mode"] == "live_sec"
    assert "AAPL" in follow["research"]["question"] and "FY2025" in follow["research"]["question"]
    old = answer_assistant(AssistantInput(message="Cisco FY2023 revenue?"), server, writer)
    assert old["research"]["source_mode"] == "live_sec"
    assert server.live_sec_service.find_filings.call_args.kwargs["forms"] == ("10-K",)
    assert answer_assistant(AssistantInput(message="FPT revenue FY2025?"), server, writer)["mode"] == "research"
    writer.assist.assert_not_called()


def test_retrieved_help_is_bilingual_and_uses_bounded_prior_turns(workspace):
    server, client = workspace
    for q in ("Explain gross margin", "Biên lợi nhuận gộp là gì?"):
        body = client.post("/api/assistant", json={"message": q}).json()
        assert "Gross Profit" in body["reply"] and body["references"]
    writer = Mock()
    writer.assist.return_value = SimpleNamespace(model_id="test", answer="Open Documents")
    request = AssistantInput(message="How do I upload a PDF?", history=[{"role": "user", "text": "Hi"}])
    result = answer_assistant(request, server, writer)
    assert result["route"] == "documents"
    messages = writer.assist.call_args.args[0]
    assert "period end" in messages[0]["content"]
    assert [m["content"] for m in messages[1:]] == ["Hi", request.message]
    for bad in ({"message": []}, {"message": "  "}, {"message": "Hi", "history": [{"role": "system", "text": "x"}]}):
        assert client.post("/api/assistant", json=bad).status_code == 400


def test_compose_dsn_escapes_credentials(monkeypatch):
    for key in ("METADATA_POSTGRES_DSN", "FILINGSCOPE_DATABASE_URL"):
        monkeypatch.delenv(key, raising=False)
    for key, val in dict(PGUSER="fi@sco", PGPASSWORD=" a@b:x#%/! ", PGHOST="postgres", PGDATABASE="a/b").items():
        monkeypatch.setenv(key, val)
    parsed = urlsplit(resolve_metadata_postgres_dsn())
    assert parsed.hostname == "postgres" and unquote(parsed.password) == " a@b:x#%/! "
    assert unquote(parsed.username) == "fi@sco" and parsed.path == "/a%2Fb"


@pytest.mark.parametrize(("kind", "end", "expected"), [
    ("q3_financial_statements", "2026-09-30", "Q3 FY2026"),
    ("q4_financial_statements", "2026-12-31", "Q4 FY2026"),
    ("h1_reviewed_financial_statements", "2026-06-30", "6M FY2026"),
    ("annual_report", "2026-12-31", "FY2026"),
])
def test_cached_filings_keep_their_reporting_period(workspace, kind, end, expected):
    server, client = workspace
    from io import BytesIO

    from pypdf import PdfWriter

    pdf = PdfWriter()
    pdf.add_blank_page(width=612, height=792)
    stream = BytesIO()
    pdf.write(stream)
    server.vn_provider.cache.register_user_upload(
        stream.getvalue(), filename="statement.pdf", issuer="FPT", period_end=end,
        scope="parent", document_kind=kind,
    )
    server.vn_provider.auto_fetch_hose = False
    for period in ("FY2026", "Q3 FY2026", "Q4 FY2026", "6M FY2026"):
        result = client.post("/api/assistant", json={"message": f"Tìm báo cáo riêng lẻ FPT {period}"}).json()
        assert [x["period"] for x in result["sources"]] == ([expected] if period == expected else [])


def test_quarterly_request_uses_live_sec_and_retains_quarter(workspace):
    server, client = workspace
    server.live_sec_service = Mock()
    server.live_sec_service.find_filings.return_value = {"filings": []}
    for period in ("FY2026 Q3", "Q3 FY2026"):
        plan = client.post("/api/assistant", json={"message": f"Cisco {period} revenue?"}).json()
        assert plan["context"]["period"] == "Q3 FY2026"
        assert plan["research"]["source_mode"] == "live_sec"
    result = client.post("/api/assistant", json={"message": "Find Cisco filings for FY2026 Q3"}).json()
    assert not result["sources"]
    assert server.live_sec_service.find_filings.call_args.kwargs["forms"] == ("10-Q", "10-Q/A")
    result = client.post("/api/assistant", json={"message": "Find Cisco and Apple filings"}).json()
    assert not result["sources"] and "one company" in result["reply"]
