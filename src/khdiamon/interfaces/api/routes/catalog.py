"""Catalog browse, search, genres, stats, and public scan endpoints."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field

from khdiamon.core.models import ContentType
from khdiamon.interfaces.api.artwork_cache import pick_best_poster_url
from khdiamon.interfaces.api.auth import optional_admin_check, require_auth
from khdiamon.interfaces.api.deps import get_engine
from khdiamon.interfaces.api.routes.streaming import get_on_disk_files_snapshot

router = APIRouter(tags=["catalog"])


class ScanRequest(BaseModel):
    scope: str = Field(default="movies", pattern="^(movies|tvshows)$")
    max_pages: int = Field(default=50, ge=1, le=500)
    timeout: int = Field(default=30, ge=5, le=120)


def _poster_for_media(engine, media_id: str) -> str | None:
    return pick_best_poster_url(engine.media_repo.list_artwork(media_id))


def _media_item_summary(
    item,
    *,
    poster_url: str | None = None,
    local_file_by_media: dict[str, str] | None = None,
    has_pool_accounts: bool = False,
    unlocked: bool = False,
) -> dict[str, Any]:
    file_id = (
        local_file_by_media.get(item.id)
        if local_file_by_media is not None
        else None
    )
    avail = getattr(item.availability_state, "value", str(item.availability_state))
    backdrop_url = getattr(item, "_backdrop_url", None)
    site_raw = str(getattr(item, "source_site", "khdiamond") or "khdiamond").lower()
    provider_slug = "sabayflix" if "sabayflix" in site_raw else "khdiamond"
    return {
        "id": item.id,
        "content_type": getattr(item.content_type, "value", str(item.content_type)),
        "source_site": provider_slug,
        "source_id": item.source_id,
        "canonical_url": item.canonical_url if unlocked else "",
        "title_khmer": item.title_khmer,
        "title_english": item.title_english,
        "title_original": item.title_original,
        "synopsis_khmer": item.synopsis_khmer,
        "synopsis_english": item.synopsis_english,
        "countries": list(getattr(item, "countries", ()) or ()),
        "year": item.year,
        "age_rating": item.age_rating,
        "khdiamond_rating": item.khdiamond_rating,
        "imdb_rating": item.imdb_rating,
        "tmdb_rating": item.tmdb_rating,
        "availability_state": avail,
        "metadata_synced_at": item.metadata_synced_at,
        "poster_url": poster_url,
        "backdrop_url": backdrop_url,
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
def list_genres(
    type: str | None = Query(default=None),
    provider: str | None = Query(default=None),
    local_only: bool = Query(default=False),
    active_only: bool = Query(default=False),
    shared_only: bool | None = Query(default=None),
    unlocked: bool = Depends(optional_admin_check),
    engine=Depends(get_engine),
) -> dict[str, Any]:
    if type or provider or local_only or active_only or shared_only is not None:
        content_type = _parse_content_type(type)
        effective_shared = (not unlocked) if shared_only is None else bool(shared_only)
        disk_snap = get_on_disk_files_snapshot(engine)
        local_ids = tuple(disk_snap["by_media"].keys())
        pairs = engine.media_repo.list_filtered_genres(
            content_type=content_type,
            provider=provider,
            local_only_ids=local_ids if local_only else None,
            shared_only=effective_shared,
            extra_media_ids=local_ids,
        )
        return {
            "genres": [
                {"id": g.id, "slug": g.slug, "name": g.name, "count": cnt}
                for g, cnt in pairs
            ]
        }

    genres = engine.media.list_genres()
    return {
        "genres": [
            {"id": g.id, "slug": g.slug, "name": g.name}
            for g in genres
        ]
    }


@router.get("/catalog/stats")
def catalog_stats(
    shared_only: bool | None = Query(default=None),
    unlocked: bool = Depends(optional_admin_check),
    engine=Depends(get_engine),
) -> dict[str, int]:
    effective_shared = (not unlocked) if shared_only is None else bool(shared_only)
    if effective_shared:
        disk_snap = get_on_disk_files_snapshot(engine)
        raw = engine.media_repo.count_shared_by_type(
            extra_media_ids=tuple(disk_snap["by_media"].keys())
        )
    else:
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
    _auth: str = Depends(require_auth),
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
    provider: str | None = Query(default=None),
    min_rating: float | None = Query(default=None, ge=0, le=10),
    sort: str = Query(default="latest"),
    local_only: bool = Query(default=False),
    shared_only: bool | None = Query(default=None),
    limit: int = Query(default=24, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
    unlocked: bool = Depends(optional_admin_check),
    engine=Depends(get_engine),
) -> dict[str, Any]:
    content_type = _parse_content_type(type)
    search_query = query if query is not None else q
    # Public viewers ALWAYS see only titles owned by active shared accounts (or cached on disk).
    # Admin callers can pass shared_only=true/false explicitly.
    effective_shared = (not unlocked) if shared_only is None else bool(shared_only)

    disk_snap = get_on_disk_files_snapshot(engine)
    local_file_by_media: dict[str, str] = disk_snap["by_media"]

    page_pairs, total = engine.media_repo.query_catalog_page(
        content_type=content_type,
        query=search_query,
        year=year,
        genre_slug=genre,
        provider=provider,
        min_rating=min_rating,
        local_only_ids=tuple(local_file_by_media.keys()) if local_only else None,
        sort=sort,
        shared_only=effective_shared,
        extra_media_ids=tuple(local_file_by_media.keys()),
        limit=limit,
        offset=offset,
    )

    healthy_accounts = [
        a
        for a in engine.accounts.list_accounts(only_enabled=True)
        if a.authorized
        and getattr(a.status, "value", str(a.status))
        not in ("invalid", "needs_reauth", "disabled")
    ]
    has_kh_pool = any(
        (getattr(a, "provider", "khdiamond") or "khdiamond").lower() != "sabayflix"
        for a in healthy_accounts
    )
    has_sf_pool = any(
        (getattr(a, "provider", "khdiamond") or "khdiamond").lower() == "sabayflix"
        for a in healthy_accounts
    )

    return {
        "items": [
            _media_item_summary(
                item,
                poster_url=poster_url,
                local_file_by_media=local_file_by_media,
                has_pool_accounts=(
                    has_sf_pool
                    if "sabayflix" in str(getattr(item, "source_site", "") or "").lower()
                    else has_kh_pool
                ),
                unlocked=unlocked,
            )
            for item, poster_url in page_pairs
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
