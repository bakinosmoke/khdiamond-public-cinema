"""Public status and admin-password (1122) unlock endpoints."""

from __future__ import annotations

import threading
import time
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Request, status
from pydantic import BaseModel, Field

from khdiamon.interfaces.api.auth import (
    issue_admin_token,
    optional_admin_check,
    verify_admin_password,
)
from khdiamon.interfaces.api.deps import get_engine

router = APIRouter(tags=["auth"])

_UNLOCK_WINDOW_SECONDS = 300.0
_UNLOCK_MAX_FAILURES = 5
_unlock_failures: dict[str, list[float]] = {}
_unlock_lock = threading.Lock()


def _client_key(request: Request) -> str:
    return (request.client.host if request.client else "local") or "local"


def _check_unlock_rate_limit(client_ip: str) -> int | None:
    now = time.monotonic()
    with _unlock_lock:
        hist = [t for t in _unlock_failures.get(client_ip, []) if (now - t) < _UNLOCK_WINDOW_SECONDS]
        if hist:
            _unlock_failures[client_ip] = hist
        else:
            _unlock_failures.pop(client_ip, None)
        if len(hist) >= _UNLOCK_MAX_FAILURES:
            retry_after = max(1, int(_UNLOCK_WINDOW_SECONDS - (now - hist[0])))
            return retry_after
    return None


def _record_unlock_failure(client_ip: str) -> None:
    now = time.monotonic()
    with _unlock_lock:
        hist = [t for t in _unlock_failures.get(client_ip, []) if (now - t) < _UNLOCK_WINDOW_SECONDS]
        hist.append(now)
        _unlock_failures[client_ip] = hist


def _clear_unlock_failures(client_ip: str) -> None:
    with _unlock_lock:
        _unlock_failures.pop(client_ip, None)


class AdminUnlockRequest(BaseModel):
    password: str = Field(min_length=1, max_length=128)


@router.post("/auth/admin/unlock")
def unlock_admin(body: AdminUnlockRequest, request: Request) -> dict[str, Any]:
    """Verify the admin password with brute-force rate limiting and return a signed 24h token."""
    client_ip = _client_key(request)
    retry_after = _check_unlock_rate_limit(client_ip)
    if retry_after is not None:
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail="Too many failed attempts. Please wait and try again.",
            headers={"Retry-After": str(retry_after)},
        )
    if not verify_admin_password(body.password):
        _record_unlock_failure(client_ip)
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Unauthorized",
        )
    _clear_unlock_failures(client_ip)
    token, expires_at = issue_admin_token()
    return {
        "unlocked": True,
        "token": token,
        "expires_at": expires_at,
    }


@router.get("/auth/admin/status")
def admin_status(
    unlocked: bool = Depends(optional_admin_check),
    engine=Depends(get_engine),
) -> dict[str, Any]:
    """Public check reporting unlock status and safe aggregate pool counts."""
    enabled_accounts = engine.accounts.list_accounts(only_enabled=True)
    valid_count = sum(
        1
        for a in enabled_accounts
        if getattr(a.status, "value", str(a.status)) == "valid"
    )
    return {
        "unlocked": bool(unlocked),
        "public_mode": True,
        "shared_accounts_enabled": len(enabled_accounts),
        "shared_accounts_valid": valid_count,
    }


@router.get("/public/summary")
def public_summary(engine=Depends(get_engine)) -> dict[str, Any]:
    """Safe public overview showing ONLY titles owned by active shared accounts (or cached on disk)."""
    from khdiamon.interfaces.api.routes.streaming import get_on_disk_files_snapshot

    disk_snap = get_on_disk_files_snapshot(engine)
    shared_counts = engine.media_repo.count_shared_by_type(
        extra_media_ids=tuple(disk_snap["by_media"].keys())
    )
    by_provider = engine.media_repo.count_shared_by_provider(
        extra_media_ids=tuple(disk_snap["by_media"].keys())
    )
    enabled_accounts = engine.accounts.list_accounts(only_enabled=True)
    valid_count = sum(
        1
        for a in enabled_accounts
        if getattr(a.status, "value", str(a.status))
        not in ("invalid", "needs_reauth", "disabled")
    )
    return {
        "movies": int(shared_counts.get("MOVIE", 0)),
        "series": int(shared_counts.get("TV_SERIES", 0)),
        "episodes": int(shared_counts.get("EPISODES", 0)),
        "playable_files": int(disk_snap["count"]),
        "total_library_bytes": int(disk_snap["total_bytes"]),
        "by_provider": by_provider,
        "shared_accounts_enabled": len(enabled_accounts),
        "shared_accounts_valid": valid_count,
    }
