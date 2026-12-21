"""Transport rules for the single-user FastAPI workspace."""

from __future__ import annotations

import asyncio
from datetime import date
from typing import Literal
from urllib.parse import urlparse

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field, field_validator
from starlette.datastructures import Headers, MutableHeaders
from starlette.exceptions import HTTPException
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from src.runtime.policy_compare import CHALLENGER_POLICIES

MAX_REQUEST_BYTES = 8192
MAX_UPLOAD_PDF_BYTES = 38 * 1024 * 1024
# The JSON request carries four base64 characters per three PDF bytes plus metadata.
MAX_UPLOAD_BYTES = 4 * ((MAX_UPLOAD_PDF_BYTES + 2) // 3) + MAX_REQUEST_BYTES
MAX_QUESTION_LENGTH = 1000


class Question(BaseModel):
    model_config = ConfigDict(extra="forbid", hide_input_in_errors=True)

    question: str = Field(min_length=1, max_length=MAX_QUESTION_LENGTH)
    mode: Literal["auto", "research"] = "auto"
    language: Literal["auto", "vi", "en"] = "auto"

    @field_validator("question", mode="before")
    @classmethod
    def trim_question(cls, value: object) -> object:
        return value.strip() if isinstance(value, str) else value


class ResearchInput(Question):
    source_mode: Literal["frozen", "live_sec", "vn_filings", "archive"] = "frozen"
    knowledge_as_of: str | None = None
    selected_source_id: str | None = None

    @field_validator("knowledge_as_of", "selected_source_id")
    @classmethod
    def normalize_optional(cls, value: str | None) -> str | None:
        return (value or "").strip() or None

    @field_validator("knowledge_as_of")
    @classmethod
    def validate_cutoff(cls, value: str | None) -> str | None:
        if value:
            date.fromisoformat(value)
        return value


class ComparisonInput(Question):
    challenger: str = Field(json_schema_extra={"enum": list(CHALLENGER_POLICIES)})

    @field_validator("challenger")
    @classmethod
    def allowlisted_policy(cls, value: str) -> str:
        if value not in CHALLENGER_POLICIES:
            raise ValueError("Unknown policy")
        return value


def error(status: int, message: str) -> JSONResponse:
    return JSONResponse({"message": message}, status_code=status)


def _normalize_public_origin(raw: str) -> str:
    value = raw.strip().rstrip("/")
    parsed = urlparse(value)
    if (parsed.scheme != "https" or not parsed.netloc
            or parsed.path or parsed.params or parsed.query or parsed.fragment
            or parsed.username or parsed.password):
        raise ValueError("FISCO_PUBLIC_ORIGIN must be a bare https://<host> origin.")
    return f"https://{parsed.netloc}"


class LoopbackBoundary:
    """Reject cross-origin traffic and cap the body before FastAPI parses JSON."""

    def __init__(
        self,
        app: ASGIApp,
        *,
        origin: str,
        headers: dict[str, str],
        allowed_origins: tuple[str, ...] = (),
    ):
        self.app = app
        self.origin = origin
        self.headers = headers
        host_to_origin: dict[str, str] = {origin.removeprefix("http://"): origin}
        for candidate in allowed_origins:
            normalized = _normalize_public_origin(candidate)
            host_to_origin[urlparse(normalized).netloc] = normalized
        self.host_to_origin = host_to_origin

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        async def send_secure(message: Message) -> None:
            if message["type"] == "http.response.start":
                MutableHeaders(scope=message).update(self.headers)
            await send(message)

        headers = Headers(scope=scope)
        path = scope["path"]
        # Allow AWS ALB / container health probes on /healthz without exposing workspace data.
        if (path == "/healthz" and scope["method"] in {"GET", "HEAD"}
                and headers.getlist("origin") == []):
            await self.app(scope, receive, send_secure)
            return

        host_headers = headers.getlist("host")
        expected_origin = self.host_to_origin.get(host_headers[0]) if len(host_headers) == 1 else None
        if (expected_origin is None
                or headers.getlist("origin") not in ([], [expected_origin])):
            await error(403, "Open the workspace at its configured origin.")(scope, receive, send_secure)
            return

        if scope["method"] != "POST" or path in {"/evaluation", "/api/evaluation/scorecard"}:
            await self.app(scope, receive, send_secure)
            return

        limit = MAX_UPLOAD_BYTES if path == "/api/vn/upload" else MAX_REQUEST_BYTES
        if headers.get("content-type", "").partition(";")[0].strip().lower() != "application/json":
            await error(415, "Send the request as JSON.")(scope, receive, send_secure)
            return
        try:
            size = int(headers.get("content-length", "0"))
        except ValueError:
            size = -1
        if not 0 <= size <= limit:
            await error(400, "Invalid request body size.")(scope, receive, send_secure)
            return

        remaining = limit
        finished = False

        async def bounded_receive() -> Message:
            nonlocal remaining, finished
            if finished:
                return await receive()
            try:
                message = await asyncio.wait_for(receive(), timeout=15)
            except TimeoutError:
                raise HTTPException(400, "Request body timed out.") from None
            finished = not message.get("more_body", False)
            remaining -= len(message.get("body", b""))
            if remaining < 0:
                raise HTTPException(400, "Invalid request body size.")
            return message

        await self.app(scope, bounded_receive, send_secure)


def workspace_app(
    origin: str,
    headers: dict[str, str],
    *,
    allowed_origins: tuple[str, ...] = (),
) -> FastAPI:
    normalized_origins = tuple(_normalize_public_origin(candidate) for candidate in allowed_origins)
    app = FastAPI(
        title="FiSco local workspace", docs_url=None, redoc_url=None, redirect_slashes=False,
        responses={"4XX": {"description": "Workspace request error with a message"}},
    )
    app.add_middleware(
        LoopbackBoundary,
        origin=origin,
        headers=headers,
        allowed_origins=normalized_origins,
    )

    @app.api_route("/healthz", methods=["GET", "HEAD"], include_in_schema=False)
    async def healthz() -> JSONResponse:
        return JSONResponse({"status": "ok"})

    @app.exception_handler(RequestValidationError)
    async def invalid(request: Request, exc: RequestValidationError) -> JSONResponse:
        # Keep the UI contract and never echo submitted financial data.
        messages = {
            "/api/research": "Enter a question of 1–1,000 characters, a valid search mode, and an optional ISO cutoff date (YYYY-MM-DD).",
            "/api/research/compare": "Enter a question of 1–1,000 characters, a valid search mode, and an allowlisted challenger policy.",
        }
        return error(400, messages.get(request.url.path, "Invalid JSON request body."))

    @app.exception_handler(HTTPException)
    async def http_error(request: Request, exc: HTTPException) -> JSONResponse:
        return error(exc.status_code, "Page not found." if exc.status_code == 404 else str(exc.detail))

    return app
