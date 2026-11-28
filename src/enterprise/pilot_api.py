"""Authenticated HTTP entry point for the self-hosted FilingScope pilot."""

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
from starlette.applications import Starlette
from starlette.concurrency import run_in_threadpool
from starlette.exceptions import HTTPException
from starlette.middleware.sessions import SessionMiddleware
from starlette.requests import Request
from starlette.responses import FileResponse, HTMLResponse, JSONResponse, RedirectResponse, Response
from starlette.routing import Route

from src.enterprise.auth_rbac import EnterprisePrincipal, ROLE_PERMISSIONS, enforce_workspace_permission
from src.enterprise.pilot_worker import grid_key
from src.enterprise.postgres import Conflict, PilotStore
from src.retrieval.canonical_json import sha256_file
from src.runtime.live_sec import parse_cutoff_date
from src.runtime.peer_grid_export import export_peer_grid_xlsx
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


class CutoffInput(_Input):
    knowledge_as_of: date | None = None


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


def create_app(config: PilotConfig, store: PilotStore) -> Starlette:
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
            raise HTTPException(401, "Sign in to the FilingScope workspace.")
        if workspace != user.workspace_id:
            raise HTTPException(404, "Workspace not found.")
        if request.method in {"POST", "PUT", "PATCH", "DELETE"} and request.headers.get("Origin") != config.public_origin:
            raise HTTPException(403, "The request origin does not match the workspace.")
        if action:
            enforce_workspace_permission(user, action=action, target_workspace_id=workspace)
        return user

    async def home(request: Request) -> Response:
        return FileResponse(_UI / "index.html", headers={"Cache-Control": "no-store"})

    async def asset(request: Request) -> Response:
        name = request.path_params["name"]
        if name not in {"pilot.js", "pilot.css"}:
            raise HTTPException(404)
        return FileResponse(_UI / name)

    async def login(request: Request) -> Response:
        return await oidc.authorize_redirect(request, config.public_origin + "/auth/callback")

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

    async def logout(request: Request) -> Response:
        await principal(request)
        await run_in_threadpool(store.close_session, request.cookies[_COOKIE])
        response = Response(status_code=204)
        response.delete_cookie(_COOKIE, httponly=True, secure=config.secure, samesite="lax")
        return response

    async def session_info(request: Request) -> Response:
        user = await principal(request)
        return JSONResponse({
            "workspace": user.workspace_id, "email": user.email, "role": user.role,
            "permissions": sorted(ROLE_PERMISSIONS[user.role]), "knowledge_as_of": _cutoff(None),
        })

    async def watchlists(request: Request) -> Response:
        action = "watchlist:read" if request.method == "GET" else "watchlist:write"
        user = await principal(request, action)
        if request.method == "GET":
            return JSONResponse(await run_in_threadpool(store.watchlists, user.workspace_id))
        payload = await _body(request, WatchlistInput)
        row = await run_in_threadpool(
            store.enqueue, user.workspace_id, "watchlist",
            {**payload.model_dump(), "actor": user.email, "role": user.role}, _key(request),
        )
        return _job_reply(row)

    async def poll(request: Request) -> Response:
        user = await principal(request, "watchlist:write")
        payload = await _body(request, CutoffInput)
        row = await run_in_threadpool(
            store.enqueue, user.workspace_id, "poll",
            {"force": True, "cutoff": _cutoff(payload.knowledge_as_of)}, _key(request),
        )
        return _job_reply(row)

    async def scoped_watchlist(request: Request, action: str) -> tuple[EnterprisePrincipal, dict[str, Any]]:
        user = await principal(request, action)
        wl = await run_in_threadpool(store.watchlist, user.workspace_id, request.path_params["watchlist_id"])
        return user, wl

    async def grid(request: Request) -> Response:
        user, wl = await scoped_watchlist(request, "grid:read" if request.method == "GET" else "grid:run")
        if request.method == "POST":
            payload = await _body(request, CutoffInput)
            row = await run_in_threadpool(
                store.enqueue, user.workspace_id, "grid",
                {"watchlist": wl, "cutoff": _cutoff(payload.knowledge_as_of)}, _key(request),
            )
            return _job_reply(row)
        cutoff = _cutoff(request.query_params.get("knowledge_as_of"))
        version = await run_in_threadpool(store.grid_version, wl["ciks"], cutoff)
        result = await run_in_threadpool(store.grid, user.workspace_id, grid_key(wl, cutoff), version)
        if result is None:
            raise HTTPException(404, "No current grid for this cutoff. Ask an analyst to refresh it.")
        return JSONResponse(result)

    async def explain(request: Request) -> Response:
        user, wl = await scoped_watchlist(request, "grid:run")
        payload = await _body(request, MarginInput)
        row = await run_in_threadpool(
            store.enqueue, user.workspace_id, "explanation",
            {"watchlist": wl, "cutoff": _cutoff(payload.knowledge_as_of),
             "margin": payload.model_dump(exclude={"knowledge_as_of"})}, _key(request),
        )
        return _job_reply(row)

    async def new_brief(request: Request) -> Response:
        user, wl = await scoped_watchlist(request, "brief:create_draft")
        payload = await _body(request, BriefInput)
        row = await run_in_threadpool(
            store.enqueue, user.workspace_id, "brief",
            {"watchlist": wl, "cutoff": _cutoff(payload.knowledge_as_of), "title": payload.title,
             "explanation_job_id": payload.explanation_job_id, "actor": user.email, "role": user.role},
            _key(request),
        )
        return _job_reply(row)

    async def jobs(request: Request) -> Response:
        user = await principal(request, "job:read")
        result = await run_in_threadpool(store.job, user.workspace_id, request.path_params["job_id"])
        if result is None:
            raise HTTPException(404, "Job not found.")
        return JSONResponse(result)

    async def alerts(request: Request) -> Response:
        user = await principal(request, "watchlist:read")
        return JSONResponse(await run_in_threadpool(store.alerts, user.workspace_id))

    async def briefs(request: Request) -> Response:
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

    async def brief_detail(request: Request) -> Response:
        _, brief = await selected_brief(request, "brief:read_approved")
        return JSONResponse(brief)

    async def edit(request: Request) -> Response:
        user = await principal(request, "brief:edit_draft")
        payload = await _body(request, EditInput)
        bid = request.path_params["brief_id"]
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

    async def approve(request: Request) -> Response:
        user = await principal(request, "brief:approve")
        payload = await _body(request, ApprovalInput)
        return JSONResponse(await run_in_threadpool(
            store.approve_brief, user, request.path_params["brief_id"], request.path_params["revision_id"],
            payload.evidence_fingerprint,
        ))

    async def evidence(request: Request) -> Response:
        _, brief = await selected_brief(request, "evidence:read_approved")
        identity = request.path_params["source_id"]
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

    async def brief_export(request: Request) -> Response:
        user, brief = await selected_brief(request, "export:approved")
        rev = brief["active_revision"]
        if rev["status"] != "APPROVED":
            enforce_workspace_permission(user, action="export:draft", target_workspace_id=user.workspace_id)
        if request.path_params["kind"] == "xlsx":
            data = await run_in_threadpool(WeeklyBriefStore.export_brief_xlsx, brief, revision_id=rev["revision_id"])
            return Response(data, media_type=_XLSX, headers={"Content-Disposition": 'attachment; filename="brief.xlsx"'})
        if request.path_params["kind"] == "html":
            data = await run_in_threadpool(WeeklyBriefStore.export_print_ready_html, brief, revision_id=rev["revision_id"])
            return HTMLResponse(data)
        raise HTTPException(404)

    async def grid_export(request: Request) -> Response:
        result = await grid(request)
        import json

        data = await run_in_threadpool(export_peer_grid_xlsx, json.loads(result.body))
        return Response(data, media_type=_XLSX, headers={"Content-Disposition": 'attachment; filename="peer-grid.xlsx"'})

    async def ready(request: Request) -> Response:
        try:
            await run_in_threadpool(store.watchlists, config.workspace)
        except Exception:
            return JSONResponse({"status": "unavailable"}, status_code=503)
        return JSONResponse({"status": "ready"})

    async def http_error(request: Request, exc: HTTPException) -> Response:
        return JSONResponse({"error": str(exc.detail)}, status_code=exc.status_code)

    async def invalid(request: Request, exc: Exception) -> Response:
        if isinstance(exc, ValidationError):
            return JSONResponse({"error": "The request is invalid."}, status_code=422)
        if isinstance(exc, Conflict):
            return JSONResponse({"error": str(exc)}, status_code=409)
        return JSONResponse({"error": str(exc)}, status_code=400)

    async def denied(request: Request, exc: Exception) -> Response:
        return JSONResponse({"error": "Workspace access denied."}, status_code=403)

    async def absent(request: Request, exc: Exception) -> Response:
        return JSONResponse({"error": "The requested workspace resource was not found."}, status_code=404)

    async def login_failed(request: Request, exc: Exception) -> Response:
        return JSONResponse({"error": "The identity provider could not complete sign-in."}, status_code=401)

    watch = _API + "/watchlists/{watchlist_id}"
    brief = _API + "/briefs/{brief_id}"
    app = Starlette(
        routes=[
            Route("/", home), Route("/pilot/{name}", asset), Route("/health/ready", ready),
            Route("/auth/login", login), Route("/auth/callback", callback), Route("/auth/logout", logout, methods=["POST"]),
            Route("/api/v1/session", session_info),
            Route(_API + "/watchlists", watchlists, methods=["GET", "POST"]),
            Route(_API + "/poll", poll, methods=["POST"]),
            Route(watch + "/grid", grid, methods=["GET", "POST"]),
            Route(watch + "/grid.xlsx", grid_export),
            Route(watch + "/explanations", explain, methods=["POST"]),
            Route(watch + "/briefs", new_brief, methods=["POST"]),
            Route(_API + "/jobs/{job_id}", jobs),
            Route(_API + "/alerts", alerts),
            Route(_API + "/briefs", briefs),
            Route(brief, brief_detail),
            Route(brief + "/revisions", edit, methods=["POST"]),
            Route(brief + "/revisions/{revision_id}/approve", approve, methods=["POST"]),
            Route(brief + "/evidence/{source_id}", evidence),
            Route(brief + "/export/{kind}", brief_export),
        ],
        exception_handlers={
            HTTPException: http_error, ValueError: invalid, Conflict: invalid, ValidationError: invalid,
            PermissionError: denied, KeyError: absent, OAuthError: login_failed,
        },
    )
    app.add_middleware(
        SessionMiddleware, secret_key=config.session_secret, session_cookie="filingscope_oauth",
        max_age=600, same_site="lax", https_only=config.secure,
    )
    return app
