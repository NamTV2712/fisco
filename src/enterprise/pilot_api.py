"""Authenticated HTTP entry point for the self-hosted FiSco pilot."""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Any, Literal
from urllib.parse import urlsplit

from authlib.integrations.base_client import OAuthError
from authlib.integrations.starlette_client import OAuth
from pydantic import BaseModel, ConfigDict, Field, StrictStr, ValidationError
from fastapi import FastAPI, Request
from starlette.concurrency import run_in_threadpool
from starlette.exceptions import HTTPException
from starlette.middleware.sessions import SessionMiddleware
from starlette.responses import FileResponse, HTMLResponse, JSONResponse, RedirectResponse, Response

from src.enterprise.auth_rbac import EnterprisePrincipal, ROLE_PERMISSIONS, enforce_workspace_permission
from src.enterprise.pilot_worker import grid_key
from src.enterprise.postgres import Conflict, PilotStore, content_key
from src.retrieval.canonical_json import sha256_file
from src.runtime.live_sec import parse_cutoff_date
from src.runtime.market_provider import DEFAULT_MARKET, UnsupportedMarketError, normalize_market_code
from src.runtime.peer_grid_export import export_peer_grid_xlsx
from src.runtime.scenarios import (
    build_filing_event_timeline,
    build_peer_trend_series,
    evaluate_operating_margin_scenario,
)
from src.runtime.weekly_brief import WeeklyBriefStore


_COOKIE = "filingscope_session"
_UI = Path(__file__).resolve().parents[1] / "research_ui" / "pilot"
_XLSX = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
_API = "/api/v1/workspaces/{workspace}"


@dataclass(frozen=True)
class PilotConfig:
    workspace: str
    public_origin: str
    oidc_issuer: str
    oidc_client_id: str
    oidc_client_secret: str
    session_secret: str
    cache_root: Path
    vn_cache_root: Path | None = None

    def __post_init__(self) -> None:
        for value in (self.public_origin, self.oidc_issuer):
            url = urlsplit(value)
            local = url.hostname in {"127.0.0.1", "localhost", "::1"}
            if not url.hostname or not (url.scheme == "https" or (local and url.scheme == "http")):
                raise ValueError("Use HTTPS for the public origin and OIDC issuer outside loopback.")
            if url.username or url.password or url.query or url.fragment:
                raise ValueError("Public origin and OIDC issuer must be plain service URLs.")
        if urlsplit(self.public_origin).path or len(self.session_secret) < 32:
            raise ValueError("Set a bare public origin and a session secret of at least 32 characters.")
        if not re.fullmatch(r"[a-zA-Z0-9_-]{1,80}", self.workspace):
            raise ValueError("Invalid pilot workspace identifier.")

    @property
    def secure(self) -> bool:
        return self.public_origin.startswith("https://")


class _Input(BaseModel):
    model_config = ConfigDict(extra="forbid", hide_input_in_errors=True)


class WatchlistInput(_Input):
    name: StrictStr = Field(min_length=1, max_length=100)
    issuers: list[StrictStr] = Field(min_length=1, max_length=10)
    market: StrictStr | None = Field(default=None, max_length=24)


class CutoffInput(_Input):
    knowledge_as_of: date | None = None
    market: StrictStr | None = Field(default=None, max_length=24)


class ComparisonInput(CutoffInput):
    issuers: list[StrictStr] = Field(min_length=1, max_length=10)
    kpis: list[StrictStr] | None = Field(default=None, max_length=16)
    display_quarters: int = Field(default=8, ge=1, le=12)
    revision_policy: Literal["latest_known_by_cutoff", "as_originally_reported"] = "latest_known_by_cutoff"
    requested_period: StrictStr | None = Field(default=None, max_length=40)
    language: Literal["en", "vi"] = "en"
    title: StrictStr | None = Field(default=None, max_length=160)


class SelectIssuerInput(_Input):
    query: StrictStr = Field(min_length=1, max_length=120)
    selected_cik: StrictStr = Field(min_length=1, max_length=20)


class ScenarioInput(CutoffInput):
    issuer: StrictStr = Field(min_length=1, max_length=120)
    base_period: StrictStr | None = Field(default=None, max_length=40)
    revenue_growth_assumption: float = Field(ge=-0.95, le=5.0)
    operating_cost_growth_assumption: float = Field(ge=-0.95, le=5.0)
    scenario_name: StrictStr = Field(default="Analyst scenario", min_length=1, max_length=100)


class MarginInput(CutoffInput):
    issuer: StrictStr = Field(min_length=1, max_length=120)
    accession: StrictStr | None = Field(default=None, pattern=r"^\d{10}-\d{2}-\d{6}$")
    metric_id: Literal["gross_margin", "operating_margin"] = "gross_margin"
    segment_scope: Literal["consolidated", "product", "services"] = "consolidated"
    period_scope: Literal["three_months", "six_months", "nine_months", "fiscal_year"] | None = None
    period_label: StrictStr | None = Field(default=None, max_length=40)
    language: Literal["en", "vi"] = "en"


class BriefInput(CutoffInput):
    title: StrictStr = Field(min_length=1, max_length=160)
    explanation_job_id: StrictStr | None = Field(default=None, pattern=r"^[a-f0-9]{32}$")


class EditedSentence(_Input):
    sentence_id: StrictStr = Field(min_length=1, max_length=60)
    text: StrictStr = Field(min_length=1, max_length=6000)


class EditInput(_Input):
    base_revision: StrictStr = Field(min_length=1, max_length=120)
    edits: list[EditedSentence] = Field(min_length=1, max_length=20)


class ApprovalInput(_Input):
    evidence_fingerprint: StrictStr = Field(pattern=r"^sha256:[0-9a-f]{64}$")


class VnQueryInput(CutoffInput):
    question: StrictStr = Field(min_length=3, max_length=1000)
    language: Literal["auto", "vi", "en"] = "vi"
    scope: Literal["consolidated", "parent"] = "consolidated"


class ResearchFeedbackInput(_Input):
    category: Literal["helpful", "wrong_value", "wrong_source", "incomplete"]


class ResearchQueryInput(VnQueryInput):
    market: Literal["US_SEC", "VN_HOSE"]
    scope: Literal["parent", "consolidated"] | None = None
    language: Literal["auto", "vi", "en"] = "auto"
    selected_source_id: StrictStr | None = Field(default=None, min_length=1, max_length=240)


class VnExportInput(CutoffInput):
    issuers: list[StrictStr] = Field(min_length=1, max_length=10)
    kpis: list[StrictStr] | None = Field(default=None, max_length=16)
    revision_policy: Literal["latest_known_by_cutoff", "as_originally_reported"] = "latest_known_by_cutoff"
    selected_source_id: StrictStr | None = Field(default=None, max_length=120)


PILOT_SUPPORTED_MARKETS: tuple[str, ...] = (DEFAULT_MARKET, "VN_HOSE")


def _require_pilot_market(market: str | None) -> str:
    raw = (market or "").strip().upper()
    if raw in {"VN", "VN_HOSE", "HOSE"}:
        return "VN_HOSE"
    code = normalize_market_code(market)
    if code not in PILOT_SUPPORTED_MARKETS:
        raise UnsupportedMarketError(code, available_markets=PILOT_SUPPORTED_MARKETS)
    return code


def _route_market(market: str | None, expected: str = "US_SEC") -> str:
    actual = _require_pilot_market(market or expected)
    if actual != expected:
        raise HTTPException(400, f"This endpoint only supports {expected}.")
    return actual


def _cutoff(value: str | date | None) -> str:
    result = parse_cutoff_date(value)
    if result > datetime.now(UTC).date():
        raise ValueError("Choose an information cutoff on or before today.")
    return result.isoformat()


def _job_reply(row: dict[str, Any]) -> JSONResponse:
    return JSONResponse({"job_id": row["job_id"], "status": row["status"]}, status_code=202)


async def _body(request: Request, model: type[_Input]) -> Any:
    limit = 128 * 1024
    buf = bytearray()
    async for data in request.stream():
        if len(buf) + len(data) > limit:
            raise HTTPException(413, "Request is too large.")
        buf.extend(data)
    return model.model_validate_json(buf)


def _key(request: Request) -> str:
    key = request.headers.get("Idempotency-Key")
    if key is None or not re.fullmatch(r"[a-zA-Z0-9._:-]{1,100}", key):
        raise HTTPException(400, "Supply an Idempotency-Key header.")
    return "user:" + key


def _location(source: dict[str, Any]) -> str | None:
    return source.get("official_url") or source.get("url")


def _source_records(brief: dict[str, Any]) -> list[dict[str, Any]]:
    sources = list(brief["grid"].get("sources") or [])
    for exp in brief["management_explanations"]:
        sources.extend(exp.get("drivers") or [])
        if exp.get("primary_evidence"):
            sources.append(exp["primary_evidence"])
    return sources


def _source_ids(source: dict[str, Any]) -> set[str]:
    return {source[k] for k in ("id", "unit_id", "locator", "accession") if source.get(k)}


def create_app(config: PilotConfig, store: PilotStore, *, vn_provider: Any | None = None) -> FastAPI:
    app = FastAPI(
        title="FiSco workspace API",
        # Keep the authenticated pilot's public surface limited to its existing routes.
        docs_url=None, redoc_url=None, openapi_url=None,
    )
    app.add_middleware(
        SessionMiddleware, secret_key=config.session_secret, session_cookie="filingscope_oauth",
        max_age=600, same_site="lax", https_only=config.secure,
    )
    watch = _API + "/watchlists/{watchlist_id}"
    brief = _API + "/briefs/{brief_id}"
    comp = _API + "/comparisons/{comparison_id}"

    def _get_vn_provider() -> Any:
        nonlocal vn_provider
        if vn_provider is None:
            from src.ingestion.vn_pdf_store import VnPilotCache
            from src.runtime.vietnam_provider import VietnamVasProvider

            vn_root = config.vn_cache_root if config.vn_cache_root is not None else (config.cache_root / "vn-pilot")
            vn_provider = VietnamVasProvider(cache=VnPilotCache.public_view(vn_root, read_only=True), auto_fetch_top50=False, auto_fetch_hose=False)
        return vn_provider

    oauth = OAuth()
    oidc = oauth.register(
        name="pilot", client_id=config.oidc_client_id, client_secret=config.oidc_client_secret,
        server_metadata_url=config.oidc_issuer.rstrip("/") + "/.well-known/openid-configuration",
        client_kwargs={"scope": "openid profile email", "code_challenge_method": "S256", "timeout": 10.0},
    )

    async def principal(request: Request, action: str | None = None) -> EnterprisePrincipal:
        workspace = request.path_params.get("workspace", config.workspace)
        token = request.cookies.get(_COOKIE)
        user = await run_in_threadpool(store.principal, token) if token and len(token) <= 128 else None
        if user is None:
            raise HTTPException(401, "Sign in to the FiSco workspace.")
        if workspace != user.workspace_id:
            raise HTTPException(404, "Workspace not found.")
        if request.method in {"POST", "PUT", "PATCH", "DELETE"} and request.headers.get("Origin") != config.public_origin:
            raise HTTPException(403, "The request origin does not match the workspace.")
        if action:
            enforce_workspace_permission(user, action=action, target_workspace_id=workspace)
        return user

    @app.get("/")
    @app.head("/", include_in_schema=False)
    async def home(request: Request) -> Response:
        return FileResponse(_UI / "index.html", headers={"Cache-Control": "no-store"})

    @app.get("/pilot/{name}")
    @app.head("/pilot/{name}", include_in_schema=False)
    async def asset(request: Request, name: str) -> Response:
        if name not in {"pilot.js", "pilot.css"}:
            raise HTTPException(404)
        return FileResponse(_UI / name)

    @app.get("/auth/login")
    @app.head("/auth/login", include_in_schema=False)
    async def login(request: Request) -> Response:
        return await oidc.authorize_redirect(request, config.public_origin + "/auth/callback")

    @app.get("/auth/callback")
    @app.head("/auth/callback", include_in_schema=False)
    async def callback(request: Request) -> Response:
        try:
            token = await oidc.authorize_access_token(request)
            identity = token.get("userinfo") or {}
            if identity.get("iss") != config.oidc_issuer or not identity.get("sub"):
                raise HTTPException(401, "The identity provider did not return a valid identity.")
            expiry = min(
                datetime.fromtimestamp(identity["exp"], UTC),
                datetime.now(UTC) + timedelta(hours=8),
            )
            session = await run_in_threadpool(
                store.open_session, config.workspace, config.oidc_issuer, identity["sub"],
                identity.get("email") or identity["sub"], expiry,
            )
        finally:
            request.session.clear()
        response = RedirectResponse("/", status_code=303)
        response.set_cookie(
            _COOKIE, session, httponly=True, secure=config.secure, samesite="lax",
            max_age=max(0, int((expiry - datetime.now(UTC)).total_seconds())),
        )
        return response

    @app.post("/auth/logout")
    async def logout(request: Request) -> Response:
        await principal(request)
        await run_in_threadpool(store.close_session, request.cookies[_COOKIE])
        response = Response(status_code=204)
        response.delete_cookie(_COOKIE, httponly=True, secure=config.secure, samesite="lax")
        return response

    @app.get("/api/v1/session")
    @app.head("/api/v1/session", include_in_schema=False)
    async def session_info(request: Request) -> Response:
        user = await principal(request)
        return JSONResponse({
            "workspace": user.workspace_id, "email": user.email, "role": user.role,
            "permissions": sorted(ROLE_PERMISSIONS[user.role]),
            "supported_markets": list(PILOT_SUPPORTED_MARKETS),
            "knowledge_as_of": _cutoff(None),
        })

    @app.get(_API + "/watchlists")
    @app.head(_API + "/watchlists", include_in_schema=False)
    @app.post(_API + "/watchlists")
    async def watchlists(request: Request, workspace: str) -> Response:
        action = "watchlist:write" if request.method == "POST" else "watchlist:read"
        user = await principal(request, action)
        if request.method != "POST":
            return JSONResponse(await run_in_threadpool(store.watchlists, user.workspace_id))
        payload = await _body(request, WatchlistInput)
        market = _route_market(payload.market)
        row = await run_in_threadpool(
            store.enqueue, user.workspace_id, "watchlist",
            {**payload.model_dump(exclude={"market"}), "market": market, "actor": user.email, "role": user.role}, _key(request),
        )
        return _job_reply(row)

    @app.post(_API + "/poll")
    async def poll(request: Request, workspace: str) -> Response:
        user = await principal(request, "watchlist:write")
        payload = await _body(request, CutoffInput)
        _route_market(payload.market)
        row = await run_in_threadpool(
            store.enqueue, user.workspace_id, "poll",
            {"force": True, "cutoff": _cutoff(payload.knowledge_as_of)}, _key(request),
        )
        return _job_reply(row)

    async def scoped_watchlist(request: Request, action: str) -> tuple[EnterprisePrincipal, dict[str, Any]]:
        user = await principal(request, action)
        wl = await run_in_threadpool(store.watchlist, user.workspace_id, request.path_params["watchlist_id"])
        return user, wl

    @app.get(watch + "/grid")
    @app.head(watch + "/grid", include_in_schema=False)
    @app.post(watch + "/grid")
    async def grid(request: Request, workspace: str, watchlist_id: str) -> Response:
        user, wl = await scoped_watchlist(request, "grid:run" if request.method == "POST" else "grid:read")
        if request.method == "POST":
            payload = await _body(request, CutoffInput)
            _route_market(payload.market)
            row = await run_in_threadpool(
                store.enqueue, user.workspace_id, "grid",
                {"watchlist": wl, "cutoff": _cutoff(payload.knowledge_as_of)}, _key(request),
            )
            return _job_reply(row)
        _route_market(request.query_params.get("market"))
        cutoff = _cutoff(request.query_params.get("knowledge_as_of"))
        version = await run_in_threadpool(store.grid_version, wl["ciks"], cutoff)
        result = await run_in_threadpool(store.grid, user.workspace_id, grid_key(wl, cutoff), version)
        if result is None:
            raise HTTPException(404, "No current grid for this cutoff. Ask an analyst to refresh it.")
        return JSONResponse(result)

    @app.get(watch + "/trends")
    @app.head(watch + "/trends", include_in_schema=False)
    async def trends(request: Request, workspace: str, watchlist_id: str) -> Response:
        from src.runtime.chart_spec import build_declarative_chart_spec

        user, wl = await scoped_watchlist(request, "grid:read")
        _route_market(request.query_params.get("market"))
        cutoff = _cutoff(request.query_params.get("knowledge_as_of"))
        version = await run_in_threadpool(store.grid_version, wl["ciks"], cutoff)
        result = await run_in_threadpool(store.grid, user.workspace_id, grid_key(wl, cutoff), version)
        if result is None:
            raise HTTPException(404, "No current grid for this cutoff. Ask an analyst to refresh it.")
        trend_payload = build_peer_trend_series(result)
        trend_payload["chart_spec"] = result.get("chart_spec") or build_declarative_chart_spec(result)
        return JSONResponse(trend_payload)

    @app.post(_API + "/comparisons")
    async def comparisons(request: Request, workspace: str) -> Response:
        user = await principal(request, "grid:run")
        payload = await _body(request, ComparisonInput)
        market = _route_market(payload.market)
        key = _key(request)
        # The comparison ID is part of the queue digest, so it must survive retries.
        comparison_id = "cmp-" + content_key([user.workspace_id, key])[:32]
        row = await run_in_threadpool(
            store.enqueue,
            user.workspace_id,
            "comparison",
            {
                "comparison_id": comparison_id,
                "issuers": list(payload.issuers),
                "kpis": list(payload.kpis) if payload.kpis else None,
                "cutoff": _cutoff(payload.knowledge_as_of),
                "display_quarters": payload.display_quarters,
                "revision_policy": payload.revision_policy,
                "requested_period": payload.requested_period,
                "language": payload.language,
                "title": payload.title,
                "market": market,
                "actor": user.email,
                "role": user.role,
            },
            key,
        )
        return _job_reply(row)

    @app.get(comp)
    @app.head(comp, include_in_schema=False)
    async def comparison_detail(request: Request, workspace: str, comparison_id: str) -> Response:
        user = await principal(request, "grid:read")
        rev = await run_in_threadpool(store.get_comparison_revision, user.workspace_id, comparison_id, None)
        return JSONResponse(rev)

    @app.get(comp + "/revisions/{revision_id}")
    @app.head(comp + "/revisions/{revision_id}", include_in_schema=False)
    async def comparison_revision(request: Request, workspace: str, comparison_id: str, revision_id: str) -> Response:
        user = await principal(request, "grid:read")
        rev = await run_in_threadpool(store.get_comparison_revision, user.workspace_id, comparison_id, revision_id)
        return JSONResponse(rev)

    @app.post(comp + "/select-issuer")
    async def comparison_select_issuer(request: Request, workspace: str, comparison_id: str) -> Response:
        user = await principal(request, "grid:run")
        cid = comparison_id
        payload = await _body(request, SelectIssuerInput)
        # Ensure comparison exists in this workspace before queueing disambiguation job.
        await run_in_threadpool(store.get_comparison_revision, user.workspace_id, cid, None)
        row = await run_in_threadpool(
            store.enqueue,
            user.workspace_id,
            "comparison_select_issuer",
            {
                "comparison_id": cid,
                "query": payload.query,
                "selected_cik": payload.selected_cik,
                "actor": user.email,
                "role": user.role,
            },
            _key(request),
        )
        return _job_reply(row)

    @app.get(comp + "/revisions/{revision_id}/export.xlsx")
    @app.head(comp + "/revisions/{revision_id}/export.xlsx", include_in_schema=False)
    async def comparison_export(request: Request, workspace: str, comparison_id: str, revision_id: str) -> Response:
        user = await principal(request, "grid:read")
        cid = comparison_id
        rev = await run_in_threadpool(store.get_comparison_revision, user.workspace_id, cid, revision_id)
        grid_payload = rev.get("result") or {}
        data = await run_in_threadpool(export_peer_grid_xlsx, grid_payload)
        return Response(
            data,
            media_type=_XLSX,
            headers={"Content-Disposition": f'attachment; filename="comparison-{cid}-{rev["revision_id"]}.xlsx"'},
        )

    @app.get(watch + "/timeline")
    @app.head(watch + "/timeline", include_in_schema=False)
    async def timeline(request: Request, workspace: str, watchlist_id: str) -> Response:
        user, wl = await scoped_watchlist(request, "watchlist:read")
        _route_market(request.query_params.get("market"))
        raw_alerts = await run_in_threadpool(store.alerts, user.workspace_id)
        tickers = {str(i.get("ticker") or "").upper() for i in (wl.get("issuers") or [])}
        ciks = set(wl.get("ciks") or [])
        scoped = [
            a for a in raw_alerts
            if (not tickers and not ciks)
            or str(a.get("ticker") or "").upper() in tickers
            or str(a.get("cik") or "") in ciks
        ]
        return JSONResponse({"events": build_filing_event_timeline(scoped)})

    @app.post(watch + "/scenarios")
    @app.post(watch + "/scenarios.xlsx")
    async def scenarios(request: Request, workspace: str, watchlist_id: str) -> Response:
        user, wl = await scoped_watchlist(request, "grid:read")
        payload = await _body(request, ScenarioInput)
        _route_market(payload.market)
        cutoff = _cutoff(payload.knowledge_as_of)
        version = await run_in_threadpool(store.grid_version, wl["ciks"], cutoff)
        grid_payload = await run_in_threadpool(store.grid, user.workspace_id, grid_key(wl, cutoff), version)
        if grid_payload is None:
            raise HTTPException(404, "No current grid for this cutoff. Refresh the grid before modeling scenarios.")
        issuer_upper = payload.issuer.strip().upper()
        cells = [
            c for c in (grid_payload.get("cells") or [])
            if c.get("status") == "verified"
            and c.get("value") is not None
            and (
                str(c.get("ticker") or "").upper() == issuer_upper
                or str(c.get("issuer_id") or "").upper() == issuer_upper
                or str(c.get("cik") or "") == payload.issuer.strip()
            )
        ]
        rev_cells = [c for c in cells if c.get("metric_id") == "revenue"]
        oi_cells = {str(c.get("fiscal_period") or ""): c for c in cells if c.get("metric_id") == "operating_income"}
        paired = [c for c in rev_cells if str(c.get("fiscal_period") or "") in oi_cells]
        if payload.base_period:
            paired = [c for c in paired if str(c.get("fiscal_period") or "") == payload.base_period]
        if not paired:
            raise HTTPException(404, "No verified revenue and operating income base period found for this issuer.")
        paired.sort(key=lambda c: str(c.get("period_end") or ""))
        rev_cell = paired[-1]
        oi_cell = oi_cells[str(rev_cell["fiscal_period"])]
        src_ids = set(rev_cell.get("source_ids") or []) | set(oi_cell.get("source_ids") or [])
        base_sources = [s for s in (grid_payload.get("sources") or []) if s.get("id") in src_ids]
        scenario = evaluate_operating_margin_scenario(
            issuer=str(rev_cell.get("ticker") or payload.issuer),
            base_period=str(rev_cell["fiscal_period"]),
            base_revenue=str(rev_cell["value"]),
            base_operating_income=str(oi_cell["value"]),
            revenue_growth_assumption=payload.revenue_growth_assumption,
            operating_cost_growth_assumption=payload.operating_cost_growth_assumption,
            currency=str(rev_cell.get("unit") or "USD"),
            market=str(grid_payload.get("market") or DEFAULT_MARKET),
            base_filing_id=(rev_cell.get("operand_accessions") or [None])[0],
            base_sources=base_sources,
            scenario_name=payload.scenario_name,
        )
        if request.url.path.endswith(".xlsx"):
            data = await run_in_threadpool(export_peer_grid_xlsx, grid_payload, scenario=scenario)
            return Response(data, media_type=_XLSX, headers={"Content-Disposition": 'attachment; filename="scenario.xlsx"'})
        return JSONResponse(scenario)

    @app.post(watch + "/explanations")
    async def explain(request: Request, workspace: str, watchlist_id: str) -> Response:
        user, wl = await scoped_watchlist(request, "grid:run")
        payload = await _body(request, MarginInput)
        _route_market(payload.market)
        row = await run_in_threadpool(
            store.enqueue, user.workspace_id, "explanation",
            {"watchlist": wl, "cutoff": _cutoff(payload.knowledge_as_of),
             "margin": payload.model_dump(exclude={"knowledge_as_of"})}, _key(request),
        )
        return _job_reply(row)

    @app.post(watch + "/briefs")
    async def new_brief(request: Request, workspace: str, watchlist_id: str) -> Response:
        user, wl = await scoped_watchlist(request, "brief:create_draft")
        payload = await _body(request, BriefInput)
        _route_market(payload.market)
        row = await run_in_threadpool(
            store.enqueue, user.workspace_id, "brief",
            {"watchlist": wl, "cutoff": _cutoff(payload.knowledge_as_of), "title": payload.title,
             "explanation_job_id": payload.explanation_job_id, "actor": user.email, "role": user.role},
            _key(request),
        )
        return _job_reply(row)

    @app.get(_API + "/jobs/{job_id}")
    @app.head(_API + "/jobs/{job_id}", include_in_schema=False)
    async def jobs(request: Request, workspace: str, job_id: str) -> Response:
        user = await principal(request, "job:read")
        result = await run_in_threadpool(store.job, user.workspace_id, job_id)
        if result is None:
            raise HTTPException(404, "Job not found.")
        return JSONResponse(result)

    @app.get(_API + "/alerts")
    @app.head(_API + "/alerts", include_in_schema=False)
    async def alerts(request: Request, workspace: str) -> Response:
        user = await principal(request, "watchlist:read")
        return JSONResponse(await run_in_threadpool(store.alerts, user.workspace_id))

    @app.get(_API + "/briefs")
    @app.head(_API + "/briefs", include_in_schema=False)
    async def briefs(request: Request, workspace: str) -> Response:
        user = await principal(request, "brief:read_approved")
        return JSONResponse(await run_in_threadpool(store.brief_ids, user.workspace_id, approved_only=user.role == "viewer"))

    async def selected_brief(request: Request, action: str) -> tuple[EnterprisePrincipal, dict[str, Any]]:
        user = await principal(request, action)
        only_approved = user.role == "viewer" or request.query_params.get("revision") == "approved"
        try:
            brief = await run_in_threadpool(
                store.brief, user.workspace_id, request.path_params["brief_id"], viewer_only=only_approved,
            )
        except PermissionError:
            raise HTTPException(404, "No approved revision is available.") from None
        return user, brief

    @app.get(brief)
    @app.head(brief, include_in_schema=False)
    async def brief_detail(request: Request, workspace: str, brief_id: str) -> Response:
        _, brief = await selected_brief(request, "brief:read_approved")
        return JSONResponse(brief)

    @app.post(brief + "/revisions")
    async def edit(request: Request, workspace: str, brief_id: str) -> Response:
        user = await principal(request, "brief:edit_draft")
        payload = await _body(request, EditInput)
        bid = brief_id
        brief = await run_in_threadpool(store.brief, user.workspace_id, bid, viewer_only=False)
        base = brief["active_revision"]
        if base["revision_id"] != payload.base_revision:
            raise Conflict("The displayed revision is no longer current.")
        edits = {item.sentence_id: item.text for item in payload.edits}
        if len(edits) != len(payload.edits) or not edits.keys() <= {row["sentence_id"] for row in base["sentences"]}:
            raise ValueError("Provide one edit per existing sentence.")
        sentences = [{**row, "text": edits.get(row["sentence_id"], row["text"])} for row in base["sentences"]]
        rev = await run_in_threadpool(store.edit_brief, user, bid, payload.base_revision, sentences)
        return JSONResponse(rev, status_code=201)

    @app.post(brief + "/revisions/{revision_id}/approve")
    async def approve(request: Request, workspace: str, brief_id: str, revision_id: str) -> Response:
        user = await principal(request, "brief:approve")
        payload = await _body(request, ApprovalInput)
        return JSONResponse(await run_in_threadpool(
            store.approve_brief, user, brief_id, revision_id,
            payload.evidence_fingerprint,
        ))

    @app.get(brief + "/evidence/{source_id}")
    @app.head(brief + "/evidence/{source_id}", include_in_schema=False)
    async def evidence(request: Request, workspace: str, brief_id: str, source_id: str) -> Response:
        _, brief = await selected_brief(request, "evidence:read_approved")
        identity = source_id
        records = [s for s in _source_records(brief) if identity in _source_ids(s)]
        if not records:
            raise HTTPException(404, "Evidence is unavailable for this brief.")
        for record in records:
            digest = str(record.get("content_sha256") or "")
            if not re.fullmatch(r"sha256:[0-9a-f]{64}", digest):
                raise HTTPException(409, "This evidence has no immutable source hash.")
            path = config.cache_root / "cache" / "sha256" / (digest[7:] + ".blob")
            if not path.is_file() or await run_in_threadpool(sha256_file, path) != digest:
                raise HTTPException(409, "The referenced filing could not be verified on this host.")
        return JSONResponse({"sources": [{**s, "official_url": _location(s)} for s in records]})

    @app.get(brief + "/export/{kind}")
    @app.head(brief + "/export/{kind}", include_in_schema=False)
    async def brief_export(request: Request, workspace: str, brief_id: str, kind: str) -> Response:
        user, brief = await selected_brief(request, "export:approved")
        rev = brief["active_revision"]
        if rev["status"] != "APPROVED":
            enforce_workspace_permission(user, action="export:draft", target_workspace_id=user.workspace_id)
        if kind == "xlsx":
            data = await run_in_threadpool(WeeklyBriefStore.export_brief_xlsx, brief, revision_id=rev["revision_id"])
            return Response(data, media_type=_XLSX, headers={"Content-Disposition": 'attachment; filename="brief.xlsx"'})
        if kind == "html":
            data = await run_in_threadpool(WeeklyBriefStore.export_print_ready_html, brief, revision_id=rev["revision_id"])
            return HTMLResponse(data)
        raise HTTPException(404)

    @app.get(watch + "/grid.xlsx")
    @app.head(watch + "/grid.xlsx", include_in_schema=False)
    async def grid_export(request: Request, workspace: str, watchlist_id: str) -> Response:
        result = await grid(request)
        import json

        data = await run_in_threadpool(export_peer_grid_xlsx, json.loads(result.body))
        return Response(data, media_type=_XLSX, headers={"Content-Disposition": 'attachment; filename="peer-grid.xlsx"'})

    @app.post(_API + "/research/query")
    async def research_query(request: Request, workspace: str) -> Response:
        user = await principal(request, "grid:run")
        payload = await _body(request, ResearchQueryInput)
        if payload.market == "US_SEC" and payload.scope:
            raise HTTPException(400, "Explicit reporting basis requires a VN filing on this route.")
        data = payload.model_dump(exclude={"knowledge_as_of"})
        data.update(cutoff=_cutoff(payload.knowledge_as_of), actor=user.email, role=user.role)
        job = await run_in_threadpool(store.enqueue, user.workspace_id, "research_query", data, _key(request))
        return _job_reply(job)

    @app.post(_API + "/research/{request_id}/feedback")
    async def research_feedback(request: Request, workspace: str, request_id: str) -> Response:
        user = await principal(request, "grid:run")
        payload = await _body(request, ResearchFeedbackInput)

        def record():
            result = store.research_snapshot(user.workspace_id, request_id)
            if not result or result.get("request_id") != request_id:
                raise HTTPException(404, "Unknown research request")
            with store.connection() as db:
                store.audit(db, user.workspace_id, user.email, user.role,
                            "research.feedback." + payload.category, request_id)

        await run_in_threadpool(record)
        return Response(status_code=204)

    @app.get(_API + "/research/{request_id}/evidence/{source_id}")
    @app.head(_API + "/research/{request_id}/evidence/{source_id}", include_in_schema=False)
    async def research_evidence(request: Request, workspace: str, request_id: str, source_id: str) -> Response:
        user = await principal(request, "grid:read")
        result = await run_in_threadpool(store.research_snapshot, user.workspace_id, request_id)
        if not result or result.get("request_id") != request_id:
            raise HTTPException(404, "Unknown research request")
        for index, source in enumerate(result.get("sources") or [], start=1):
            if str(index) == source_id:
                return JSONResponse({"request_id": request_id, "source": source})
        raise HTTPException(404, "Unknown evidence")

    @app.post(_API + "/vn/query")
    async def vn_query(request: Request, workspace: str) -> Response:
        user = await principal(request, "grid:run")
        payload = await _body(request, VnQueryInput)
        market = _route_market(payload.market, "VN_HOSE")
        row = await run_in_threadpool(
            store.enqueue,
            user.workspace_id,
            "vn_query",
            {
                "question": payload.question,
                "cutoff": _cutoff(payload.knowledge_as_of),
                "language": payload.language,
                "scope": payload.scope if "scope" in payload.model_fields_set else None,
                "market": market,
                "actor": user.email,
                "role": user.role,
            },
            _key(request),
        )
        return _job_reply(row)

    @app.get(_API + "/vn/evidence/{source_id}")
    @app.head(_API + "/vn/evidence/{source_id}", include_in_schema=False)
    async def vn_evidence(request: Request, workspace: str, source_id: str) -> Response:
        await principal(request, "grid:read")
        sid = source_id
        prov = _get_vn_provider()
        ver = prov.cache.get_version_by_source_id(sid) or prov.cache.get_version(sid)
        if ver is None:
            raise HTTPException(404, f"Vietnam filing not found: {sid}")
        local_path = prov.cache.cached_pdf_path(ver)
        if local_path is None or not local_path.is_file():
            raise HTTPException(404, f"Vietnam PDF not cached locally: {sid}")
        if ver.content_sha256:
            actual_digest = await run_in_threadpool(sha256_file, local_path)
            expected_digest = ver.content_sha256 if ver.content_sha256.startswith("sha256:") else f"sha256:{ver.content_sha256}"
            if actual_digest != expected_digest:
                raise HTTPException(409, "The referenced Vietnam PDF could not be verified on this host.")
        return JSONResponse({"version": {**ver.to_dict(), "local_path": None}, "verified_sha256": ver.content_sha256})

    @app.post(_API + "/vn/export.xlsx")
    async def vn_export(request: Request, workspace: str) -> Response:
        user = await principal(request, "export:draft")
        payload = await _body(request, VnExportInput)
        _route_market(payload.market, "VN_HOSE")
        prov = _get_vn_provider()
        kpis = tuple(payload.kpis or ("revenue", "gross_margin", "operating_income", "operating_margin", "net_income"))
        data = await run_in_threadpool(
            prov.export_xlsx,
            list(payload.issuers),
            kpis=kpis,
            knowledge_as_of=_cutoff(payload.knowledge_as_of),
            revision_policy=payload.revision_policy,
            selected_source_id=payload.selected_source_id,
        )
        return Response(
            data,
            media_type=_XLSX,
            headers={"Content-Disposition": f'attachment; filename="vn-{user.workspace_id}.xlsx"'},
        )

    @app.get("/health/ready")
    @app.head("/health/ready", include_in_schema=False)
    async def ready(request: Request) -> Response:
        try:
            await run_in_threadpool(store.watchlists, config.workspace)
        except Exception:
            return JSONResponse({"status": "unavailable"}, status_code=503)
        return JSONResponse({"status": "ready"})

    @app.exception_handler(HTTPException)
    async def http_error(request: Request, exc: HTTPException) -> Response:
        return JSONResponse({"error": str(exc.detail)}, status_code=exc.status_code)

    @app.exception_handler(ValueError)
    @app.exception_handler(ValidationError)
    @app.exception_handler(Conflict)
    async def invalid(request: Request, exc: Exception) -> Response:
        if isinstance(exc, UnsupportedMarketError):
            return JSONResponse(exc.to_error_payload(), status_code=400)
        if isinstance(exc, ValidationError):
            return JSONResponse({"error": "The request is invalid."}, status_code=422)
        if isinstance(exc, Conflict):
            return JSONResponse({"error": str(exc)}, status_code=409)
        return JSONResponse({"error": str(exc)}, status_code=400)

    @app.exception_handler(PermissionError)
    async def denied(request: Request, exc: Exception) -> Response:
        return JSONResponse({"error": "Workspace access denied."}, status_code=403)

    @app.exception_handler(KeyError)
    async def absent(request: Request, exc: Exception) -> Response:
        return JSONResponse({"error": "The requested workspace resource was not found."}, status_code=404)

    @app.exception_handler(OAuthError)
    async def login_failed(request: Request, exc: Exception) -> Response:
        return JSONResponse({"error": "The identity provider could not complete sign-in."}, status_code=401)

    return app
