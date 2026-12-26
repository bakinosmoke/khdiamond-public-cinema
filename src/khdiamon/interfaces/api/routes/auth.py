"""Public status and admin-password (1122) unlock endpoints."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, Field

from khdiamon.interfaces.api.auth import (
    issue_admin_token,
    optional_admin_check,
    verify_admin_password,
)
from khdiamon.interfaces.api.deps import get_engine

router = APIRouter(tags=["auth"])


class AdminUnlockRequest(BaseModel):
    password: str = Field(min_length=1, max_length=128)


@router.post("/auth/admin/unlock")
def unlock_admin(body: AdminUnlockRequest) -> dict[str, Any]:
    """Verify the admin password and return a signed 24h admin session token."""
    if not verify_admin_password(body.password):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Incorrect admin password",
        )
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
    """Safe public overview (no emails, no credentials, no secrets)."""
    media_counts = engine.media.counts()
    lib_stats = engine.library.stats()
    enabled_accounts = engine.accounts.list_accounts(only_enabled=True)
    valid_count = sum(
        1
        for a in enabled_accounts
        if getattr(a.status, "value", str(a.status)) == "valid"
    )
    return {
        "movies": int(media_counts.get("MOVIE", 0)),
        "series": int(media_counts.get("TV_SERIES", 0)),
        "episodes": int(media_counts.get("EPISODES", 0)),
        "playable_files": int(lib_stats.get("verified", 0)),
        "total_library_bytes": int(lib_stats.get("total_bytes", 0)),
        "shared_accounts_enabled": len(enabled_accounts),
        "shared_accounts_valid": valid_count,
    }
