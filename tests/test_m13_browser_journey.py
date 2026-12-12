"""Browser rehearsal with a disposable OIDC provider and real PostgreSQL."""

from __future__ import annotations

import base64
import hashlib
import os
import secrets
import socket
import time
from contextlib import contextmanager
from pathlib import Path
from threading import Event, Thread
from urllib.parse import parse_qs, urlencode

import pytest

playwright = pytest.importorskip("playwright.sync_api")
pytest.importorskip("psycopg")
pytest.importorskip("authlib")

import uvicorn
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from joserfc import jwt
from joserfc.jwk import RSAKey
from starlette.applications import Starlette
from starlette.responses import JSONResponse, RedirectResponse
from starlette.routing import Route

from src.enterprise.pilot_api import PilotConfig, create_app
from src.enterprise.pilot_worker import PilotWorker
from src.enterprise.postgres import PilotStore
from src.ingestion.sec_corpus import SourceCache
from src.runtime.live_sec import LiveSecService


@contextmanager
def _listener():
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        sock.listen()
        yield sock, f"http://127.0.0.1:{sock.getsockname()[1]}"


@contextmanager
def _serve(app, sock):
    server = uvicorn.Server(uvicorn.Config(app, log_level="warning", access_log=False))
    thread = Thread(target=server.run, kwargs={"sockets": [sock]}, daemon=True)
    thread.start()
    try:
        for _ in range(200):
            if server.started:
                break
            time.sleep(.025)
        assert server.started
        yield
    finally:
        server.should_exit = True
        thread.join(timeout=10)


def _issuer(origin: str, callback: str):
    private_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    key = RSAKey.import_key(private_key.private_bytes(
        serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption(),
    ))
    codes = {}
    key_id = "pilot-test-key"

    async def metadata(request):
        return JSONResponse({
            "issuer": origin, "authorization_endpoint": origin + "/login", "token_endpoint": origin + "/token",
            "jwks_uri": origin + "/jwks", "id_token_signing_alg_values_supported": ["RS256"],
            "response_types_supported": ["code"], "code_challenge_methods_supported": ["S256"],
        })

    async def authorize(request):
        fields = request.query_params
        subject = request.cookies.get("test_identity")
        if (
            subject not in {"analyst", "reviewer", "viewer"} or fields.get("client_id") != "test-client"
            or fields.get("redirect_uri") != callback or fields.get("code_challenge_method") != "S256"
            or not fields.get("state") or not fields.get("nonce") or not fields.get("code_challenge")
        ):
            return JSONResponse({"error": "invalid_request"}, status_code=400)
        code = secrets.token_urlsafe(25)
        codes[code] = (subject, fields["nonce"], fields["code_challenge"])
        return RedirectResponse(callback + "?" + urlencode({"code": code, "state": fields["state"]}))

    async def redeem(request):
        auth = b"Basic " + base64.b64encode(b"test-client:test-secret")
        if request.headers.get("Authorization", "").encode() != auth:
            return JSONResponse({"error": "invalid_client"}, status_code=401)
        params = parse_qs((await request.body()).decode())
        code = params.get("code", [""])[0]
        verifier = params.get("code_verifier", [""])[0]
        sample = codes.pop(code, None)
        challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).decode().rstrip("=")
        if sample is None or sample[2] != challenge:
            return JSONResponse({"error": "invalid_grant"}, status_code=400)
        subject, nonce, _ = sample
        now = int(time.time())
        id_token = jwt.encode({"alg": "RS256", "kid": key_id}, {
            "iss": origin, "aud": "test-client", "sub": subject, "nonce": nonce, "iat": now,
            "exp": now + 600, "email": subject + "@example.test",
        }, key)
        return JSONResponse({"access_token": "local-fixture", "token_type": "Bearer", "id_token": id_token})

    async def keys(request):
        return JSONResponse({"keys": [{**key.as_dict(private=False), "kid": key_id}]})

    return Starlette(routes=[
        Route("/.well-known/openid-configuration", metadata),
        Route("/login", authorize), Route("/token", redeem, methods=["POST"]), Route("/jwks", keys),
    ])


def test_analyst_reviewer_and_viewer_browser_journey(tmp_path: Path) -> None:
    dsn = os.getenv("FILINGSCOPE_TEST_DATABASE_URL")
    browser_path = os.getenv("FILINGSCOPE_TEST_BROWSER_PATH")
    cached = os.getenv("FILINGSCOPE_TEST_SEC_CACHE")
    if not dsn or not browser_path or not cached or not (Path(cached) / "cache").is_dir():
        pytest.skip("Requires a disposable PostgreSQL URL, browser executable, and a cached Cisco filing workspace")
    workspace = "browser-" + secrets.token_hex(8)
    store = PilotStore(dsn)
    store.migrate(workspace)
    with _listener() as (app_sock, origin), _listener() as (idp_sock, issuer):
        config = PilotConfig(
            workspace, origin, issuer, "test-client", "test-secret", secrets.token_hex(24), Path(cached),
        )
        for role in ("analyst", "reviewer", "viewer"):
            store.grant_membership(workspace, issuer, role, role)
        service = LiveSecService(root=tmp_path, client=None)
        service.cache = SourceCache(Path(cached) / "cache", None)
        worker = PilotWorker(store, service, workspace)
        stop = Event()

        def run_worker():
            while not stop.is_set():
                if not worker.run_one():
                    stop.wait(.1)

        work = Thread(target=run_worker, daemon=True)
        work.start()
        try:
            with _serve(_issuer(issuer, origin + "/auth/callback"), idp_sock), _serve(create_app(config, store), app_sock):
                with playwright.sync_playwright() as p:
                    browser = p.chromium.launch(headless=True, executable_path=browser_path)

                    def login(role):
                        ctx = browser.new_context(accept_downloads=True)
                        ctx.add_cookies([{"name": "test_identity", "value": role, "url": issuer}])
                        page = ctx.new_page()
                        page.goto(origin)
                        page.get_by_role("link", name="Sign in", exact=True).click()
                        playwright.expect(page.locator("#workspace")).to_be_visible(timeout=10_000)
                        return page

                    analyst = login("analyst")
                    analyst.locator("#cutoff").fill("2026-11-24")
                    research = analyst.locator("#research-form")
                    research.locator("input[name=question]").fill("What was Cisco revenue in FY2025?")
                    research.locator("button").click()
                    playwright.expect(analyst.locator("#research-result strong")).to_have_text(
                        "VERIFIED", timeout=30_000,
                    )
                    analyst.locator("#research-result summary").first.click()
                    playwright.expect(analyst.locator("#research-result details p").first).to_be_visible()
                    analyst.locator("[data-feedback=helpful]").click()
                    playwright.expect(analyst.locator("#research-result fieldset")).to_have_text("Feedback saved")
                    analyst.locator("#research-result details button").first.click()
                    pin = research.locator("[name=selected_source_id]")
                    assert pin.input_value()
                    research.locator("button").click()
                    playwright.expect(analyst.locator("#research-result strong")).to_have_text(
                        "ABSTAIN", timeout=30_000,
                    )
                    playwright.expect(analyst.locator("#research-result p").first).to_contain_text("original period")
                    research.locator("input[name=question]").fill("What was Cisco free cash flow in FY2026?")
                    research.locator("button").click()
                    playwright.expect(analyst.locator("#research-result strong")).to_have_text(
                        "VERIFIED", timeout=30_000,
                    )
                    operands = analyst.locator("#research-result section button")
                    playwright.expect(operands).to_have_count(2)
                    operands.nth(1).click()
                    playwright.expect(analyst.locator("#research-result details[open] p")).to_be_visible()
                    pin.fill("0000000000-00-000000")
                    research.locator("button").click()
                    playwright.expect(analyst.locator("#research-result strong")).to_have_text(
                        "ABSTAIN", timeout=30_000,
                    )
                    playwright.expect(analyst.locator("#research-result summary")).to_have_count(0)
                    research.locator("[name=market]").select_option("VN_HOSE")
                    research.locator("[name=selected_source_id]").fill("public-report")
                    research.locator("[name=market]").select_option("US_SEC")
                    playwright.expect(research.locator("[name=selected_source_id]")).to_have_value("")
                    analyst.get_by_label("Name", exact=True).fill("Cisco quarterly review")
                    analyst.get_by_label("Tickers or CIKs").fill("CSCO")
                    analyst.get_by_role("button", name="Save watchlist").click()
                    playwright.expect(analyst.locator("#watchlist option")).to_have_count(1, timeout=30_000)
                    analyst.get_by_role("button", name="Check filings").click()
                    playwright.expect(analyst.locator("#status")).to_have_text("Ready.", timeout=90_000)
                    with store.connection() as db:
                        recorded = db.execute("SELECT payload_json FROM filing_events WHERE accession=%s", (
                            "0000858877-26-000170",
                        )).fetchone()["payload_json"]
                    assert recorded["disclosed_period_end"] == "2026-10-24"
                    assert recorded["period_evidence"]["content_sha256"].startswith("sha256:")
                    analyst.get_by_role("button", name="Refresh grid").click()
                    playwright.expect(analyst.locator("#grid table")).to_be_visible(timeout=90_000)
                    analyst.locator("#explain select[name=segment_scope]").select_option("product")
                    analyst.get_by_label("Fiscal period").fill("Q1 FY2027")
                    analyst.locator("#explain").get_by_role("button", name="Explain change").click()
                    playwright.expect(analyst.locator("#explanation")).to_contain_text("-270 bp", timeout=60_000)
                    analyst.get_by_label("Title", exact=True).fill("Cisco product margin")
                    analyst.get_by_role("button", name="Create draft").click()
                    playwright.expect(analyst.locator("#brief-content")).to_contain_text("DRAFT", timeout=60_000)
                    analyst.get_by_role("button", name="Edit sentence").first.click()
                    field = analyst.get_by_role("textbox", name="Edited sentence")
                    field.fill(field.input_value() + " ")
                    analyst.get_by_role("button", name="Save revision").click()
                    playwright.expect(analyst.locator("#brief-content")).to_contain_text("Revision 2")

                    reviewer = login("reviewer")
                    playwright.expect(reviewer.locator("#brief option")).to_have_count(1)
                    reviewer.get_by_role("button", name="Open brief", exact=True).click()
                    reviewer.get_by_role("button", name="Approve revision").click()
                    playwright.expect(reviewer.locator("#brief-content")).to_contain_text("APPROVED")

                    viewer = login("viewer")
                    playwright.expect(viewer.locator("#brief option")).to_have_count(1)
                    viewer.get_by_role("button", name="Open brief", exact=True).click()
                    playwright.expect(viewer.locator("#brief-content")).to_contain_text("-270 bp")
                    viewer.get_by_role("button", name="Open source", exact=True).last.click()
                    playwright.expect(viewer.locator("#brief-content a[href^='https://www.sec.gov']").first).to_be_visible()
                    with viewer.expect_download() as download:
                        viewer.get_by_role("link", name="Download approved workbook").click()
                    assert Path(download.value.path()).read_bytes().startswith(b"PK")
                    browser.close()
        finally:
            stop.set()
            work.join(timeout=15)
