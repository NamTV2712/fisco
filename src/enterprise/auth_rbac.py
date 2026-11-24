"""M9 OIDC Core token validation, workspace-scoped RBAC, and administrator-gated model settings."""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import time
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Callable

from src.ingestion.sec_corpus import SourceCache
from src.retrieval.canonical_json import canonical_json_bytes


VALID_ROLES = frozenset({"viewer", "analyst", "reviewer", "administrator"})

# Server-side RBAC permission matrix enforced on every API read, write, approval, export, and admin action.
ROLE_PERMISSIONS: dict[str, frozenset[str]] = {
    "viewer": frozenset({
        "brief:read_approved",
        "evidence:read_approved",
        "export:approved",
        "grid:read",
        "watchlist:read",
    }),
    "analyst": frozenset({
        "brief:read_approved",
        "brief:read_draft",
        "brief:create_draft",
        "brief:edit_draft",
        "evidence:read_approved",
        "evidence:read_draft",
        "export:approved",
        "export:draft",
        "grid:read",
        "grid:run",
        "watchlist:read",
        "watchlist:write",
        "job:read",
    }),
    "reviewer": frozenset({
        "brief:read_approved",
        "brief:read_draft",
        "brief:approve",
        "evidence:read_approved",
        "evidence:read_draft",
        "export:approved",
        "export:draft",
        "grid:read",
        "watchlist:read",
        "job:read",
    }),
    "administrator": frozenset({
        "brief:read_approved",
        "brief:read_draft",
        "brief:create_draft",
        "brief:edit_draft",
        "brief:approve",
        "evidence:read_approved",
        "evidence:read_draft",
        "export:approved",
        "export:draft",
        "grid:read",
        "grid:run",
        "watchlist:read",
        "watchlist:write",
        "job:read",
        "admin:configure_hosted_models",
        "admin:manage_roles",
        "admin:backup_restore",
    }),
}


class AuthenticationError(PermissionError):
    """OIDC token missing, malformed, expired, or signature-invalid."""


class AuthorizationError(PermissionError):
    """Authenticated principal lacks workspace access or required RBAC permission."""


@dataclass(frozen=True)
class EnterprisePrincipal:
    subject: str
    email: str
    workspace_id: str
    role: str
    issuer: str


def _b64url_encode(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


def _b64url_decode(segment: str) -> bytes:
    pad = "=" * ((4 - len(segment) % 4) % 4)
    return base64.urlsafe_b64decode(segment + pad)


def sign_hs256_oidc_token(claims: dict[str, Any], *, secret: str) -> str:
    """Create a standard JWT ID token signed with HS256 (for hermetic tests and local IdP simulation)."""
    header = {"alg": "HS256", "typ": "JWT"}
    h_seg = _b64url_encode(json.dumps(header, separators=(",", ":"), sort_keys=True).encode("utf-8"))
    p_seg = _b64url_encode(json.dumps(claims, separators=(",", ":"), sort_keys=True).encode("utf-8"))
    signing_input = f"{h_seg}.{p_seg}".encode("ascii")
    sig = hmac.new(secret.encode("utf-8"), signing_input, hashlib.sha256).digest()
    return f"{h_seg}.{p_seg}.{_b64url_encode(sig)}"


def verify_oidc_id_token(
    token: str,
    *,
    expected_issuer: str,
    expected_audience: str,
    hs256_secret: str | None = None,
    custom_verifier: Callable[[str], dict[str, Any]] | None = None,
    now_epoch: float | None = None,
) -> EnterprisePrincipal:
    """Verify an OIDC Core ID token (`iss`, `aud`, `exp`, `sub`, signature, workspace_id, role)."""
    if not token or not isinstance(token, str):
        raise AuthenticationError("Missing OIDC bearer token")
    raw = token.removeprefix("Bearer ").strip()

    if custom_verifier is not None:
        claims = custom_verifier(raw)
    else:
        parts = raw.split(".")
        if len(parts) != 3:
            raise AuthenticationError("Malformed JWT structure")
        h_seg, p_seg, s_seg = parts
        try:
            header = json.loads(_b64url_decode(h_seg))
            claims = json.loads(_b64url_decode(p_seg))
            sig_bytes = _b64url_decode(s_seg)
        except Exception as exc:
            raise AuthenticationError("Unable to decode OIDC JWT") from exc
        if header.get("alg") != "HS256" or not hs256_secret:
            raise AuthenticationError("Unsupported OIDC token algorithm or unconfigured verifier")
        expected_sig = hmac.new(
            hs256_secret.encode("utf-8"),
            f"{h_seg}.{p_seg}".encode("ascii"),
            hashlib.sha256,
        ).digest()
        if not hmac.compare_digest(sig_bytes, expected_sig):
            raise AuthenticationError("Invalid OIDC token signature")

    now = time.time() if now_epoch is None else now_epoch
    if str(claims.get("iss") or "") != expected_issuer:
        raise AuthenticationError("OIDC issuer mismatch")
    aud = claims.get("aud")
    aud_ok = (aud == expected_audience) or (isinstance(aud, list) and expected_audience in aud)
    if not aud_ok:
        raise AuthenticationError("OIDC audience mismatch")
    exp = claims.get("exp")
    if not isinstance(exp, (int, float)) or float(exp) <= now:
        raise AuthenticationError("OIDC token expired")
    sub = str(claims.get("sub") or "").strip()
    email = str(claims.get("email") or sub).strip()
    workspace_id = str(claims.get("workspace_id") or "").strip()
    role = str(claims.get("role") or "").strip().casefold()
    if not sub or not workspace_id or role not in VALID_ROLES:
        raise AuthenticationError("OIDC token missing required subject, workspace_id, or valid role")

    return EnterprisePrincipal(
        subject=sub,
        email=email,
        workspace_id=workspace_id,
        role=role,
        issuer=expected_issuer,
    )


def enforce_workspace_permission(
    principal: EnterprisePrincipal,
    *,
    action: str,
    target_workspace_id: str,
) -> None:
    """Enforce server-side workspace boundary AND RBAC permission for every read/write/export."""
    if principal.workspace_id != target_workspace_id:
        raise AuthorizationError(
            f"Cross-workspace access denied: principal workspace '{principal.workspace_id}' "
            f"cannot access '{target_workspace_id}'"
        )
    allowed = ROLE_PERMISSIONS.get(principal.role, frozenset())
    if action not in allowed:
        raise AuthorizationError(
            f"Role '{principal.role}' is not permitted to perform '{action}'"
        )


class WorkspacePolicyStore:
    """Private workspace settings (including administrator-only hosted model toggle) and audit log."""

    def __init__(self, root: Path):
        self.root = Path(root)
        self.path = self.root / "workspace_config.json"

    def _load(self) -> dict[str, Any]:
        if not self.path.is_file():
            return {"schema": "filingscope-workspace-config-v1", "workspaces": {}, "audit_log": []}
        try:
            return json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {"schema": "filingscope-workspace-config-v1", "workspaces": {}, "audit_log": []}

    def _save(self, data: dict[str, Any]) -> None:
        SourceCache._atomic_write(self.path, canonical_json_bytes(data))

    def get_settings(self, workspace_id: str) -> dict[str, Any]:
        data = self._load()
        cfg = data.get("workspaces", {}).get(workspace_id)
        if cfg is None:
            return {"workspace_id": workspace_id, "hosted_models_enabled": False}
        return dict(cfg)

    def set_hosted_models_enabled(
        self,
        principal: EnterprisePrincipal,
        *,
        workspace_id: str,
        enabled: bool,
    ) -> dict[str, Any]:
        enforce_workspace_permission(
            principal,
            action="admin:configure_hosted_models",
            target_workspace_id=workspace_id,
        )
        data = self._load()
        ts = datetime.now(UTC).isoformat()
        cfg = {
            "workspace_id": workspace_id,
            "hosted_models_enabled": bool(enabled),
            "updated_by": principal.email,
            "updated_at": ts,
        }
        data.setdefault("workspaces", {})[workspace_id] = cfg
        data.setdefault("audit_log", []).append({
            "event": "hosted_models_updated",
            "workspace_id": workspace_id,
            "actor": principal.email,
            "role": principal.role,
            "hosted_models_enabled": bool(enabled),
            "at": ts,
        })
        self._save(data)
        return cfg
