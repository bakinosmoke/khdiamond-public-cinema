"""Unauthenticated health endpoint."""

from __future__ import annotations

from fastapi import APIRouter

from khdiamon import __version__

router = APIRouter(tags=["health"])


@router.get("/health")
def health() -> dict:
    return {"status": "ok", "service": "khdiamond-vnext", "version": __version__}
