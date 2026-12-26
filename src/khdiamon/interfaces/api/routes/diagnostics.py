"""Diagnostics and online SQLite backup endpoints (non-secret)."""

from __future__ import annotations

from dataclasses import asdict
from datetime import datetime, timezone
from typing import Any

from fastapi import APIRouter, Depends

from khdiamon.interfaces.api.deps import get_engine

router = APIRouter(tags=["diagnostics"])


@router.get("/diagnostics")
def get_diagnostics(engine=Depends(get_engine)) -> dict[str, Any]:
    report = engine.diagnostics.collect()
    return asdict(report)


@router.post("/diagnostics/backup")
def create_backup(engine=Depends(get_engine)) -> dict[str, Any]:
    """Create a consistent online SQLite backup inside the DB's backups/ directory."""
    now = datetime.now(timezone.utc)
    stamp = now.strftime("%Y%m%dT%H%M%SZ")
    backup_dir = engine.db_path.parent / "backups"
    backup_dir.mkdir(parents=True, exist_ok=True)
    dest = backup_dir / f"khdiamond-{stamp}.db"
    written = engine.db.backup_to(dest)
    return {
        "backup_path": str(written),
        "size_bytes": written.stat().st_size,
        "created_at": now.replace(microsecond=0).isoformat(),
    }
