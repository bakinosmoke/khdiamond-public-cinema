"""Catalog browse, search, genres, stats, and public scan endpoints."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field

from khdiamon.core.models import ContentType
from khdiamon.interfaces.api.auth import require_auth
from khdiamon.interfaces.api.deps import get_engine
from khdiamon.interfaces.api.routes.streaming import resolve_local_media_file_path

router = APIRouter(tags=["catalog"])


class ScanRequest(BaseModel):
    scope: str = Field(default="movies", pattern="^(movies|tvshows)$")
    max_pages: int = Field(default=50, ge=1, le=500)
    timeout: int = Field(default=30, ge=5, le=120)


def _poster_for_media(engine, media_id: str) -> str | None:
    for art in engine.media_repo.list_artwork(media_id):
        if art.kind == "poster" and art.remote_url:
            return art.remote_url
    return None


def _media_item_summary(
    engine,
    item,
    *,
    local_file_by_media: dict[str, str] | None = None,
    has_pool_accounts: bool = False,
) -> dict[str, Any]:
    file_id = (
        local_file_by_media.get(item.id)
        if local_file_by_media is not None
        else None
    )
    avail = getattr(item.availability_state, "value", str(item.availability_state))
    return {
        "id": item.id,
        "content_type": getattr(item.content_type, "value", str(item.content_type)),
        "source_id": item.source_id,
        "canonical_url": item.canonical_url,
        "title_khmer": item.title_khmer,
        "title_english": item.title_english,
        "title_original": item.title_original,
        "year": item.year,
        "age_rating": item.age_rating,
        "khdiamond_rating": item.khdiamond_rating,
        "imdb_rating": item.imdb_rating,
        "tmdb_rating": item.tmdb_rating,
        "availability_state": avail,
        "metadata_synced_at": item.metadata_synced_at,
        "poster_url": _poster_for_media(engine, item.id),
        "has_local_file": file_id is not None,
        "local_file_id": file_id,
        "can_stream": bool(
            file_id is not None
            or (has_pool_accounts and item.canonical_url)
        ),
    }


def _scan_to_dict(sc) -> dict[str, Any]:
    return {
        "id": sc.id,
        "provider": sc.provider,
        "scan_scope": sc.scan_scope,
        "account_id": sc.account_id,
        "status": getattr(sc.status, "value", str(sc.status)),
        "started_at": sc.started_at,
        "finished_at": sc.finished_at,
        "current_page": sc.current_page,
        "total_pages": sc.total_pages,
        "next_cursor_url": sc.next_cursor_url,
        "items_discovered": sc.items_discovered,
        "items_new": sc.items_new,
        "items_updated": sc.items_updated,
        "error_summary": sc.error_summary,
    }


def _parse_content_type(raw: str | None) -> ContentType | None:
    if not raw or not raw.strip():
        return None
    normalized = raw.strip().upper()
    aliases = {
        "MOVIE": ContentType.MOVIE,
        "MOVIES": ContentType.MOVIE,
        "TV_SERIES": ContentType.TV_SERIES,
        "SERIES": ContentType.TV_SERIES,
        "TVSHOWS": ContentType.TV_SERIES,
        "SPECIAL": ContentType.SPECIAL,
        "OVA": ContentType.OVA,
    }
    if normalized in aliases:
        return aliases[normalized]
    raise HTTPException(status_code=400, detail=f"Unsupported content type: {raw}")


@router.get("/genres")
def list_genres(engine=Depends(get_engine)) -> dict[str, Any]:
    genres = engine.media.list_genres()
    return {
        "genres": [
            {"id": g.id, "slug": g.slug, "name": g.name}
            for g in genres
        ]
    }


@router.get("/catalog/stats")
def catalog_stats(engine=Depends(get_engine)) -> dict[str, int]:
    raw = engine.media.counts()
    return {
        "MOVIE": int(raw.get("MOVIE", 0)),
        "TV_SERIES": int(raw.get("TV_SERIES", 0)),
        "SPECIAL": int(raw.get("SPECIAL", 0)),
        "OVA": int(raw.get("OVA", 0)),
        "SEASONS": int(raw.get("SEASONS", 0)),
        "EPISODES": int(raw.get("EPISODES", 0)),
    }


@router.get("/catalog/scans")
def catalog_scans(
    limit: int = Query(default=20, ge=1, le=200),
    engine=Depends(get_engine),
) -> dict[str, Any]:
    scans = engine.catalog.recent_scans(limit=limit)
    return {"scans": [_scan_to_dict(s) for s in scans]}


@router.get("/catalog")
def list_catalog(
    type: str | None = Query(default=None),
    query: str | None = Query(default=None),
    q: str | None = Query(default=None),
    year: int | None = Query(default=None),
    genre: str | None = Query(default=None),
    limit: int = Query(default=24, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
    engine=Depends(get_engine),
) -> dict[str, Any]:
    content_type = _parse_content_type(type)
    search_query = query if query is not None else q
    # Fetch total count accurately across the same filter without truncating at limit
    all_matching = engine.media.list_media(
        content_type=content_type,
        query=search_query,
        year=year,
        genre_slug=genre,
        limit=10_000,
        offset=0,
    )
    total = len(all_matching)
    page_items = all_matching[offset : offset + limit]

    local_file_by_media: dict[str, str] = {}
    for mf in engine.library.list_files():
        if mf.episode_id is None and mf.media_item_id not in local_file_by_media:
            if resolve_local_media_file_path(mf, engine.library_root) is not None:
                local_file_by_media[mf.media_item_id] = mf.id

    has_pool = len(engine.accounts.list_accounts(only_enabled=True)) > 0

    return {
        "items": [
            _media_item_summary(
                engine,
                item,
                local_file_by_media=local_file_by_media,
                has_pool_accounts=has_pool,
            )
            for item in page_items
        ],
        "total": total,
        "limit": limit,
        "offset": offset,
    }


@router.post("/scan")
def run_public_scan(
    body: ScanRequest,
    _auth: str = Depends(require_auth),
    engine=Depends(get_engine),
) -> dict[str, Any]:
    from khdiamon.network import make_session

    # Post-2026 khdiamond.net redirects unauthenticated /movies/ requests to /my-account/?action=log-in.
    # Reuse a healthy authenticated session from the shared pool when available.
    pool_session = None
    for acct in engine.accounts.list_accounts(only_enabled=True):
        if not acct.authorized:
            continue
        try:
            pool_session = engine.session_pool.get_session(acct, account_id=acct.id)
            break
        except Exception:  # noqa: BLE001
            continue

    owns_session = pool_session is None
    session = pool_session if pool_session is not None else make_session()
    try:
        if body.scope == "tvshows":
            scan = engine.catalog.scan_public_tvshows(
                session, max_pages=body.max_pages, timeout=body.timeout
            )
        else:
            scan = engine.catalog.scan_public_movies(
                session, max_pages=body.max_pages, timeout=body.timeout
            )
    finally:
        if owns_session:
            close = getattr(session, "close", None)
            if callable(close):
                close()
    return _scan_to_dict(scan)
