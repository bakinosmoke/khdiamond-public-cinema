"""Media detail and metadata ingestion endpoints."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field

from khdiamon.interfaces.api.artwork_cache import pick_best_poster_url
from khdiamon.interfaces.api.auth import optional_admin_check, require_auth
from khdiamon.interfaces.api.deps import get_engine
from khdiamon.interfaces.api.routes.streaming import resolve_local_media_file_path

router = APIRouter(tags=["media"])


class FetchMetadataRequest(BaseModel):
    url: str = Field(min_length=8, max_length=2048)


def _serialize_detail_bundle(engine, bundle, *, unlocked: bool = False) -> dict[str, Any]:
    m = bundle.media
    poster_url = pick_best_poster_url(bundle.artwork)
    backdrop_url = None
    for art in bundle.artwork:
        if art.kind == "backdrop" and backdrop_url is None:
            backdrop_url = art.remote_url

    local_files = engine.library.list_files(media_item_id=m.id)

    site_raw = str(getattr(m, "source_site", "khdiamond") or "khdiamond").lower()
    provider_slug = "sabayflix" if "sabayflix" in site_raw else "khdiamond"
    return {
        "media": {
            "id": m.id,
            "content_type": getattr(m.content_type, "value", str(m.content_type)),
            "source_site": provider_slug,
            "source_id": m.source_id if unlocked else "",
            "canonical_url": m.canonical_url if unlocked else "",
            "title_khmer": m.title_khmer,
            "title_english": m.title_english,
            "title_original": m.title_original,
            "synopsis_khmer": m.synopsis_khmer,
            "synopsis_english": m.synopsis_english,
            "release_date": m.release_date,
            "year": m.year,
            "age_rating": m.age_rating,
            "khdiamond_rating": m.khdiamond_rating,
            "imdb_rating": m.imdb_rating,
            "tmdb_rating": m.tmdb_rating,
            "availability_state": getattr(
                m.availability_state, "value", str(m.availability_state)
            ),
            "metadata_synced_at": m.metadata_synced_at,
            "poster_url": poster_url,
            "backdrop_url": backdrop_url,
        },
        "movie": (
            {
                "runtime_minutes": bundle.movie.runtime_minutes,
                "tagline": bundle.movie.tagline,
            }
            if bundle.movie is not None
            else None
        ),
        "series": (
            {
                "first_air_date": bundle.series.first_air_date,
                "series_status": bundle.series.series_status,
                "season_count": len(bundle.seasons),
                "episode_count": len(bundle.episodes),
            }
            if bundle.series is not None
            else None
        ),
        "seasons": [
            {
                "id": s.id,
                "series_id": s.series_id,
                "grouping": getattr(s.grouping, "value", str(s.grouping)),
                "season_number": s.season_number,
                "title": s.title,
                "episode_count": s.episode_count,
            }
            for s in bundle.seasons
        ],
        "episodes": [
            {
                "id": ep.id,
                "series_id": ep.series_id,
                "season_id": ep.season_id,
                "grouping": getattr(ep.grouping, "value", str(ep.grouping)),
                "season_number": ep.season_number,
                "episode_number": ep.episode_number,
                "episode_label": ep.episode_label,
                "variant": ep.variant,
                "identity_code": ep.identity_code,
                "title": ep.title,
                "synopsis": ep.synopsis,
                "runtime_minutes": ep.runtime_minutes,
                "release_date": ep.release_date,
                "thumbnail_url": ep.thumbnail_url,
                "canonical_url": ep.canonical_url if unlocked else None,
            }
            for ep in bundle.episodes
        ],
        "directors": [
            {
                "name": p.name,
                "role": p.role,
                "character_name": p.character_name,
                "profile_url": p.profile_url,
            }
            for p in bundle.directors
        ],
        "cast": [
            {
                "name": p.name,
                "role": p.role,
                "character_name": p.character_name,
                "profile_url": p.profile_url,
            }
            for p in bundle.cast
        ],
        "genres": [
            {"id": g.id, "slug": g.slug, "name": g.name}
            for g in bundle.genres
        ],
        "artwork": [
            {
                "id": a.id,
                "kind": a.kind,
                "remote_url": a.remote_url if unlocked else "",
                "local_path": a.local_path if unlocked else None,
                "alt_text": a.alt_text,
                "width": a.width,
                "height": a.height,
            }
            for a in bundle.artwork
        ],
        "files": [
            {
                "id": lf.id,
                "media_item_id": lf.media_item_id,
                "episode_id": lf.episode_id,
                "file_path": lf.file_path if unlocked else "",
                "file_size_bytes": lf.file_size_bytes,
                "quality": lf.quality,
                "verification_status": getattr(
                    lf.verification_status, "value", str(lf.verification_status)
                ),
                "sha256": lf.sha256,
                "duration_seconds": lf.duration_seconds,
                "exists_on_disk": resolve_local_media_file_path(lf, engine.library_root)
                is not None,
                "stream_url": f"/api/v1/media-files/{lf.id}/stream",
                "download_url": f"/api/v1/media-files/{lf.id}/download",
            }
            for lf in local_files
        ],
    }


def _is_live_cffi() -> bool:
    try:
        import curl_cffi

        return getattr(curl_cffi, "__version__", "") != "1.0-stub"
    except Exception:
        return False


@router.get("/media/{media_id:path}")
def get_media(
    media_id: str,
    unlocked: bool = Depends(optional_admin_check),
    engine=Depends(get_engine),
) -> dict[str, Any]:
    bundle = engine.media.get_detail(media_id)
    if bundle is None:
        raise HTTPException(status_code=404, detail="Media not found")

    # Lazy auto-enrich episodes for TV Series that don't have episodes in SQLite yet
    m_type = getattr(bundle.media.content_type, "value", str(bundle.media.content_type))
    site_raw = str(getattr(bundle.media, "source_site", "") or "").lower()
    if m_type == "TV_SERIES" and len(bundle.episodes) == 0:
        if "sabayflix" in site_raw and bundle.media.source_id:
            try:
                from khdiamon.core.accounts.library_sync import ingest_sabayflix_series_detail
                from khdiamon.providers.sabayflix import SabayFlixClient

                for acct in engine.accounts.list_accounts(only_enabled=True):
                    if not acct.authorized or getattr(acct, "provider", "") != "sabayflix":
                        continue
                    creds = (
                        engine.vault.get_credentials(acct.vault_ref)
                        if (engine.vault is not None and acct.vault_ref)
                        else None
                    )
                    if not creds or not creds[0] or not creds[1]:
                        continue
                    with SabayFlixClient(timeout=15) as sf_client:
                        token = sf_client.login(creds[0], creds[1])
                        det_obj = sf_client.get_film_detail(token, bundle.media.source_id)
                    if isinstance(det_obj, dict):
                        ingest_sabayflix_series_detail(
                            engine.media_repo,
                            engine.access,
                            bundle.media,
                            det_obj,
                            account_id=acct.id,
                        )
                        refreshed = engine.media.get_detail(bundle.media.id)
                        if refreshed is not None:
                            bundle = refreshed
                    break
            except Exception:  # noqa: BLE001 — fail open with existing bundle if offline
                pass
        elif bundle.media.canonical_url and _is_live_cffi():
            try:
                from khdiamon.providers.khdiamond.client import KhDiamondMetadataClient

                pool_sess = None
                for acct in engine.accounts.list_accounts(only_enabled=True):
                    if acct.authorized and getattr(acct, "provider", "khdiamond") != "sabayflix":
                        try:
                            pool_sess = engine.session_pool.get_session(acct, account_id=acct.id)
                            break
                        except Exception:
                            continue
                client = KhDiamondMetadataClient(timeout=20, session=pool_sess)
                payload = client.fetch_and_parse(bundle.media.canonical_url)
                bundle = engine.metadata.ingest_payload(payload)
            except Exception:  # noqa: BLE001 — fail open with existing bundle if offline
                pass

    return _serialize_detail_bundle(engine, bundle, unlocked=unlocked)


@router.post("/metadata/fetch")
def fetch_metadata(
    body: FetchMetadataRequest,
    _auth: str = Depends(require_auth),
    engine=Depends(get_engine),
) -> dict[str, Any]:
    from khdiamon.providers.khdiamond import FetchError

    try:
        bundle = engine.metadata.fetch_and_ingest_url(body.url.strip())
    except (FetchError, ValueError) as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(status_code=502, detail=str(exc)) from exc
    return _serialize_detail_bundle(engine, bundle, unlocked=True)
