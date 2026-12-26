"""Bearer-token and admin-password (1122) auth for the KhDiamond API.

Public viewers can browse the catalog, view movie details, watch movies, and
download movies without logging in. Account management and server mutations
require either the configured API bearer token or a signed admin session token
obtained by unlocking with the admin password (default ``1122``, overridable
via ``KHDIAMOND_ADMIN_PASSWORD``).
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import os
import secrets
import time

from fastapi import Depends, HTTPException, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer

DEFAULT_API_TOKEN = "khdiamond-dev-token"
DEFAULT_ADMIN_PASSWORD = "1122"
ADMIN_TOKEN_TTL_SECONDS = 60 * 60 * 24  # 24 hours

_EPHEMERAL_SIGNING_KEY = secrets.token_bytes(32)
_bearer_scheme = HTTPBearer(auto_error=False)


def get_explicit_token() -> str | None:
    """Return an explicitly configured API bearer token, or None if unset."""
    try:
        from khdiamon.interfaces.api.deps import get_runtime

        runtime = get_runtime()
        token = getattr(runtime, "token", None)
        if isinstance(token, str) and token.strip():
            return token.strip()
    except Exception:  # noqa: BLE001
        pass
    for var in ("KHDIAMOND_API_TOKEN", "KHDIAMON_API_TOKEN", "KHD_API_TOKEN"):
        env = os.environ.get(var, "").strip()
        if env:
            return env
    return None


def get_configured_token() -> str:
    """Return the active API token (falls back to DEFAULT_API_TOKEN for legacy callers)."""
    return get_explicit_token() or DEFAULT_API_TOKEN


def get_admin_password() -> str:
    """Return the configured admin unlock password (default ``1122``)."""
    env = os.environ.get("KHDIAMOND_ADMIN_PASSWORD", "").strip()
    return env if env else DEFAULT_ADMIN_PASSWORD


def verify_admin_password(password: str | None) -> bool:
    """Constant-time check against the admin password."""
    if not password:
        return False
    expected = get_admin_password().encode("utf-8")
    provided = str(password).strip().encode("utf-8")
    return hmac.compare_digest(provided, expected)


def _signing_key() -> bytes:
    configured = get_configured_token()
    if configured and configured != DEFAULT_API_TOKEN:
        return hashlib.sha256(f"khd-admin:{configured}".encode("utf-8")).digest()
    return _EPHEMERAL_SIGNING_KEY


def issue_admin_token(ttl_seconds: int = ADMIN_TOKEN_TTL_SECONDS) -> tuple[str, int]:
    """Create a signed, expiring admin session token."""
    expires_at = int(time.time()) + max(60, int(ttl_seconds))
    payload = f"admin.{expires_at}".encode("ascii")
    sig = hmac.new(_signing_key(), payload, hashlib.sha256).digest()
    b64_payload = base64.urlsafe_b64encode(payload).rstrip(b"=").decode("ascii")
    b64_sig = base64.urlsafe_b64encode(sig).rstrip(b"=").decode("ascii")
    return f"adm_{b64_payload}.{b64_sig}", expires_at


def verify_admin_token(token: str | None) -> bool:
    """Return True if *token* is a valid, unexpired signed admin token."""
    if not token or not token.startswith("adm_"):
        return False
    raw = token[4:]
    parts = raw.split(".", 1)
    if len(parts) != 2:
        return False
    b64_payload, b64_sig = parts
    try:
        pad_p = "=" * (-len(b64_payload) % 4)
        pad_s = "=" * (-len(b64_sig) % 4)
        payload = base64.urlsafe_b64decode(b64_payload + pad_p)
        sig = base64.urlsafe_b64decode(b64_sig + pad_s)
    except Exception:  # noqa: BLE001
        return False
    expected_sig = hmac.new(_signing_key(), payload, hashlib.sha256).digest()
    if not hmac.compare_digest(sig, expected_sig):
        return False
    try:
        text = payload.decode("ascii")
        kind, exp_str = text.split(".", 1)
        if kind != "admin":
            return False
        expires_at = int(exp_str)
    except Exception:  # noqa: BLE001
        return False
    return time.time() < expires_at


def is_authorized_token(provided: str | None) -> bool:
    """True if *provided* matches an explicit API bearer token or a valid 1122 admin token."""
    if not provided:
        return False
    explicit = get_explicit_token()
    if explicit and hmac.compare_digest(provided.encode("utf-8"), explicit.encode("utf-8")):
        return True
    return verify_admin_token(provided)


def require_bearer_token(
    credentials: HTTPAuthorizationCredentials | None = Depends(_bearer_scheme),
) -> str:
    """FastAPI dependency — raises 401 when the bearer/admin token is wrong/missing."""
    provided = credentials.credentials if credentials else ""
    if not provided:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Admin password required (unlock with password to edit accounts or settings)",
            headers={"WWW-Authenticate": "Bearer"},
        )
    if not is_authorized_token(provided):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid or expired admin session / API token",
            headers={"WWW-Authenticate": "Bearer"},
        )
    return provided


def optional_admin_check(
    credentials: HTTPAuthorizationCredentials | None = Depends(_bearer_scheme),
) -> bool:
    """Non-throwing check used by public endpoints to report admin unlock status."""
    provided = credentials.credentials if credentials else ""
    return is_authorized_token(provided)


# Backwards-compatible alias used by app/router wiring.
require_auth = require_bearer_token
