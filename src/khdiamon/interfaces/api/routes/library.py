"""Library browse and reconciliation endpoints for the vNext dashboard API."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel

from khdiamon.interfaces.api.auth import require_auth
from khdiamon.interfaces.api.deps import get_engine
from khdiamon.interfaces.api.routes.streaming import resolve_local_media_file_path

router = APIRouter(tags=["library"])


class _ReconcileRequest(BaseModel):
    checksums: bool = False


def _file_to_dict(engine: Any, f: Any) -> dict[str, Any]:
    media = engine.media_repo.get_media_item(f.media_item_id)
    title = media.display_title if media is not None else None
    poster_url = None
    if media is not None:
        for art in engine.media_repo.list_artwork(media.id):
            if art.kind == "poster" and art.remote_url:
                poster_url = art.remote_url
                break
    resolved = resolve_local_media_file_path(f, engine.library_root)
    return {
        "id": f.id,
        "media_item_id": f.media_item_id,
        "episode_id": f.episode_id,
        "title": title,
        "poster_url": poster_url,
        "file_path": f.file_path,
        "file_size_bytes": int(f.file_size_bytes),
        "quality": f.quality,
        "container": f.container,
        "width": f.width,
        "height": f.height,
        "duration_seconds": f.duration_seconds,
        "sha256": f.sha256,
        "verification_status": getattr(
            f.verification_status, "value", str(f.verification_status)
        ),
        "verified_at": f.verified_at,
        "exists_on_disk": resolved is not None,
        "stream_url": f"/api/v1/media-files/{f.id}/stream",
        "download_url": f"/api/v1/media-files/{f.id}/download",
    }


@router.get("/library")
def list_library(
    limit: int = Query(50, ge=1, le=500),
    offset: int = Query(0, ge=0),
    engine=Depends(get_engine),
) -> dict[str, Any]:
    all_files = engine.library.list_files()
    page_files = all_files[offset : offset + limit]
    stats = engine.library.stats()
    return {
        "files": [_file_to_dict(engine, f) for f in page_files],
        "stats": stats,
        "total": len(all_files),
        "limit": limit,
        "offset": offset,
    }


@router.post("/library/reconcile")
def reconcile_library(
    req: _ReconcileRequest | None = None,
    _auth: str = Depends(require_auth),
    engine=Depends(get_engine),
) -> dict[str, Any]:
    checksums = bool(req.checksums) if req is not None else False
    result = engine.library.reconcile_disk(verify_checksums=checksums)
    return {
        "checked": result.checked,
        "verified": result.verified,
        "missing": result.missing,
        "corrupt": result.corrupt,
    }
