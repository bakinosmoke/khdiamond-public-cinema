"""LibrarySyncService — build the account-to-content access map from authorized library pages.

This is the "account intelligence" step: after an account is enrolled and its
session is valid, we read the content the account is entitled to access and
record it as ``AccessState.IN_LIBRARY`` evidence per movie/series. Automatic
assignment then treats library membership as the eligibility signal (see
``AccessMappingService.select_eligible_account``).

The fetcher is provider-injectable so the service can be unit-tested offline;
the default KhDiamond provider is a best-effort parser and is explicitly
documented as unverified against the live site.
"""

from __future__ import annotations

from collections.abc import Callable, Sequence
from dataclasses import dataclass
from typing import Any
from urllib.parse import urlparse

from khdiamon.core.models import (
    AccessState,
    AccountStatus,
    Artwork,
    ContentType,
    MediaItem,
    MediaState,
    utc_now,
)
from khdiamon.network import AuthenticationError
from khdiamon.storage.repositories import AccountRepository, MediaRepository

LibraryFetcher = Callable[..., list]


def ingest_sabayflix_series_detail(
    media_repo: MediaRepository,
    access_service: Any,
    saved: MediaItem,
    det_obj: dict,
    *,
    account_id: str | None = None,
) -> int:
    """Persist seasons, episodes, genres, cast, and artwork from a SabayFlix ``/film`` detail payload."""
    from khdiamon.core.models import Episode, EpisodeGrouping, Person, Season
    from khdiamon.providers.sabayflix import normalize_sabayflix_film

    norm_det = normalize_sabayflix_film(det_obj)
    if norm_det:
        if norm_det.get("backdrop_url"):
            media_repo.upsert_artwork(
                Artwork(
                    media_item_id=saved.id,
                    kind="backdrop",
                    remote_url=norm_det["backdrop_url"],
                )
            )
        if norm_det.get("genres"):
            media_repo.set_genres(saved.id, norm_det["genres"])
        if norm_det.get("cast"):
            people = [
                Person(
                    media_item_id=saved.id,
                    name=c["name"],
                    role="cast",
                    profile_url=c.get("profile_url"),
                )
                for c in norm_det["cast"]
                if c.get("name")
            ]
            if people:
                media_repo.replace_people(saved.id, people)

    seasons_raw = det_obj.get("haveSeasons") if isinstance(det_obj, dict) else None
    if not isinstance(seasons_raw, list):
        return 0

    added_eps = 0
    for s_idx, s_raw in enumerate(seasons_raw, start=1):
        if not isinstance(s_raw, dict):
            continue
        try:
            s_num = max(1, int(s_raw.get("number") or s_idx))
        except (TypeError, ValueError):
            s_num = s_idx
        eps_raw = s_raw.get("haveEpisodes")
        ep_list = eps_raw if isinstance(eps_raw, list) else []
        saved_season = media_repo.upsert_season(
            Season(
                series_id=saved.id,
                grouping=EpisodeGrouping.SEASON,
                season_number=s_num,
                title=f"Season {s_num}",
                episode_count=len(ep_list),
            )
        )
        for e_idx, ep_raw in enumerate(ep_list, start=1):
            if not isinstance(ep_raw, dict):
                continue
            try:
                ep_num = max(1, int(ep_raw.get("number") or e_idx))
            except (TypeError, ValueError):
                ep_num = e_idx
            ep_hash = str(ep_raw.get("hash") or f"{saved.source_id}-s{s_num}e{ep_num}")
            ep_title = str(ep_raw.get("title") or "").strip() or f"Episode {ep_num}"
            ep_dur = None
            try:
                if ep_raw.get("duration"):
                    ep_dur = int(round(float(ep_raw["duration"])))
            except (TypeError, ValueError):
                ep_dur = None
            ep_thumb = str(ep_raw.get("poster_url") or "").strip() or None
            ep_url = (
                f"https://www.sabayflix.net/series/{saved.source_id}"
                f"?season={s_num}&episode={ep_num}"
            )
            saved_ep, _ = media_repo.upsert_episode(
                Episode(
                    series_id=saved.id,
                    season_id=saved_season.id,
                    grouping=EpisodeGrouping.SEASON,
                    season_number=s_num,
                    episode_number=ep_num,
                    episode_label=f"E{ep_num:02d}",
                    source_id=ep_hash,
                    canonical_url=ep_url,
                    title=ep_title,
                    runtime_minutes=ep_dur,
                    thumbnail_url=ep_thumb,
                    extraction_status="complete",
                    availability_state=MediaState.IN_ACCOUNT_LIBRARY,
                )
            )
            added_eps += 1
            if account_id and access_service is not None:
                access_service.record_access(
                    account_id,
                    saved.id,
                    episode_id=saved_ep.id,
                    access_state=AccessState.IN_LIBRARY,
                    evidence_source="sabayflix_sync",
                )
    return added_eps


def _slug_from_url(url: str) -> str:
    path = urlparse(url).path.strip("/")
    return path.split("/")[-1] if path else ""


@dataclass
class LibrarySyncResult:
    account_id: str
    synced_items: int
    access_mappings: int
    error: str | None = None


class LibrarySyncService:
    """Syncs an account's accessible library into the confirmed access map."""

    def __init__(
        self,
        account_repo: AccountRepository,
        media_repo: MediaRepository,
        access_service,
        session_pool,
        *,
        library_fetcher: LibraryFetcher | None = None,
        vault=None,
    ):
        self.account_repo = account_repo
        self.media_repo = media_repo
        self.access_service = access_service
        self.session_pool = session_pool
        self._library_fetcher = library_fetcher
        self.vault = vault

    def sync_account(
        self,
        account_id: str,
        *,
        pages: Sequence[str] | None = None,
        timeout: int = 30,
    ) -> LibrarySyncResult:
        account = self.account_repo.get(account_id)
        if account is None:
            return LibrarySyncResult(account_id, 0, 0, error="account not found")
        if not account.enabled or not account.authorized:
            return LibrarySyncResult(account_id, 0, 0, error="account not authorized")

        if getattr(account, "provider", "khdiamond") == "sabayflix":
            return self._sync_sabayflix_account(account, timeout=timeout)

        fetcher = self._library_fetcher or self._default_fetcher
        try:
            session = self.session_pool.get_session(account, account_id=account.id)
            entries = fetcher(session, pages=pages, timeout=timeout)
        except AuthenticationError as exc:
            try:
                self.session_pool.invalidate(account.id)
            except Exception:  # noqa: BLE001
                pass
            self.account_repo.record_auth_result(
                account.id, status=AccountStatus.NEEDS_REAUTH, error=str(exc)
            )
            return LibrarySyncResult(
                account_id, 0, 0, error=f"authentication failed: {exc}"
            )
        except Exception as exc:  # noqa: BLE001 — fail closed, never fabricate access
            return LibrarySyncResult(account_id, 0, 0, error=f"library sync failed: {type(exc).__name__}")

        self.account_repo.record_auth_result(account.id, status=AccountStatus.VALID)

        mappings = 0
        for entry in entries:
            url = getattr(entry, "url", None) or (entry.get("url") if isinstance(entry, dict) else None)
            if not url:
                continue
            content_type = getattr(entry, "content_type", None)
            if content_type is None and isinstance(entry, dict):
                raw = str(entry.get("content_type") or "").upper()
                content_type = ContentType(raw) if raw in {c.value for c in ContentType} else None
            if content_type is None:
                continue

            title = getattr(entry, "title", None) or (entry.get("title") if isinstance(entry, dict) else None) or ""
            english_title = getattr(entry, "english_title", None) or (
                entry.get("english_title") if isinstance(entry, dict) else None
            )
            year = getattr(entry, "year", None) or (
                entry.get("year") if isinstance(entry, dict) else None
            )
            poster = getattr(entry, "poster", None) or (
                entry.get("poster") if isinstance(entry, dict) else None
            )
            source_id = _slug_from_url(url)
            if not source_id:
                continue

            media = self._ensure_media_item(
                url,
                content_type,
                source_id,
                title,
                english_title=english_title,
                year=year,
                poster=poster,
            )
            if media is None:
                continue
            self.access_service.record_access(
                account.id,
                media.id,
                access_state=AccessState.IN_LIBRARY,
                evidence_source="account_library",
            )
            mappings += 1

        self.account_repo.record_library_sync(account.id)
        return LibrarySyncResult(account_id, len(entries), mappings)

    def _ensure_media_item(
        self,
        url: str,
        content_type: ContentType,
        source_id: str,
        title: str,
        *,
        english_title: str | None = None,
        year: int | None = None,
        poster: str | None = None,
    ) -> MediaItem | None:
        existing = self.media_repo.get_media_item(url)
        if existing is not None:
            promote_state = (
                MediaState.IN_ACCOUNT_LIBRARY
                if existing.availability_state == MediaState.DISCOVERED
                else existing.availability_state
            )
            needs_enrich = (
                (english_title and not existing.title_english)
                or (year and not existing.year)
                or (title and not existing.title_khmer)
                or (promote_state != existing.availability_state)
            )
            if needs_enrich:
                updated = MediaItem(
                    id=existing.id,
                    content_type=existing.content_type,
                    source_site=existing.source_site,
                    source_id=existing.source_id,
                    canonical_url=existing.canonical_url,
                    title_khmer=existing.title_khmer or (title or None),
                    title_english=existing.title_english or english_title,
                    title_original=existing.title_original,
                    synopsis_khmer=existing.synopsis_khmer,
                    synopsis_english=existing.synopsis_english,
                    release_date=existing.release_date,
                    year=existing.year or year,
                    age_rating=existing.age_rating,
                    khdiamond_rating=existing.khdiamond_rating,
                    imdb_rating=existing.imdb_rating,
                    tmdb_rating=existing.tmdb_rating,
                    availability_state=promote_state,
                    metadata_synced_at=utc_now(),
                )
                existing, _ = self.media_repo.upsert_media_item(updated)
            has_poster = any(
                a.kind == "poster" and a.remote_url
                for a in self.media_repo.list_artwork(existing.id)
            )
            if poster and not has_poster:
                self.media_repo.upsert_artwork(
                    Artwork(media_item_id=existing.id, kind="poster", remote_url=poster)
                )
            return existing

        item = MediaItem(
            content_type=content_type,
            source_site="khdiamond.net",
            source_id=source_id,
            canonical_url=url,
            title_khmer=title or None,
            title_english=english_title or None,
            year=year,
            availability_state=MediaState.IN_ACCOUNT_LIBRARY,
            metadata_synced_at=utc_now(),
        )
        saved, _created = self.media_repo.upsert_media_item(item)
        if poster:
            self.media_repo.upsert_artwork(
                Artwork(media_item_id=saved.id, kind="poster", remote_url=poster)
            )
        return saved

    def _default_fetcher(self, session, *, pages=None, timeout=30):
        from khdiamon.providers.khdiamond.library import fetch_account_library

        return fetch_account_library(session, pages=pages, timeout=timeout)

    def _sync_sabayflix_account(self, account, *, timeout: int = 30) -> LibrarySyncResult:
        """Sync an authorized SabayFlix account's catalogue metadata into SQLite."""
        from khdiamon.core.models import (
            Movie,
            Person,
            TVSeries,
        )
        from khdiamon.providers.sabayflix import (
            SabayFlixAuthError,
            SabayFlixClient,
            normalize_sabayflix_film,
        )

        vault = self.vault or getattr(self.session_pool, "vault", None)
        creds = (
            vault.get_credentials(account.vault_ref)
            if (vault is not None and account.vault_ref)
            else None
        )
        if not creds or not creds[0] or not creds[1]:
            self.account_repo.record_auth_result(
                account.id, status=AccountStatus.NEEDS_REAUTH, error="missing vault credentials"
            )
            return LibrarySyncResult(account.id, 0, 0, error="missing credentials")

        series_details_by_hash: dict[str, dict] = {}
        has_membership = True
        try:
            with SabayFlixClient(timeout=timeout) as client:
                token = client.login(creds[0], creds[1])
                try:
                    profile = client.get_profile(token)
                    if isinstance(profile, dict) and "membership" in profile:
                        has_membership = bool(str(profile.get("membership") or "").strip())
                except Exception:  # noqa: BLE001
                    has_membership = True
                raw_films = client.sync_all_films(token, max_pages=45, page_size=25, max_movies=1000)
                for rf in raw_films:
                    norm_probe = normalize_sabayflix_film(rf)
                    if norm_probe and norm_probe["content_type"] == ContentType.TV_SERIES:
                        f_hash = norm_probe["source_id"]
                        try:
                            det = client.get_film_detail(token, f_hash)
                            if isinstance(det, dict):
                                series_details_by_hash[f_hash] = det
                        except Exception:  # noqa: BLE001
                            pass
        except SabayFlixAuthError as exc:
            self.account_repo.record_auth_result(
                account.id, status=AccountStatus.NEEDS_REAUTH, error=str(exc)
            )
            return LibrarySyncResult(account.id, 0, 0, error=f"authentication failed: {exc}")
        except Exception as exc:  # noqa: BLE001
            return LibrarySyncResult(
                account.id, 0, 0, error=f"sabayflix sync failed: {type(exc).__name__}"
            )

        self.account_repo.record_auth_result(account.id, status=AccountStatus.VALID)
        mappings = 0
        synced = 0
        for raw in raw_films:
            norm = normalize_sabayflix_film(raw)
            if norm is None:
                continue

            sub_tier = norm.get("subscription")
            is_rented = bool(norm.get("is_rented"))
            # Pay-per-view 'rent' films that the account has not rented are not playable;
            # skip claiming library entitlement for them so every public catalog item streams cleanly.
            entitled = True
            if sub_tier == "rent" and not is_rented:
                entitled = False
            elif sub_tier == "member" and not has_membership and not is_rented:
                entitled = False

            if not entitled:
                existing_unentitled = self.media_repo.get_media_item(norm["canonical_url"]) or (
                    self.media_repo.get_media_item(norm["source_id"])
                )
                if existing_unentitled is not None and hasattr(
                    self.access_service, "mark_entitlement_denied"
                ):
                    self.access_service.mark_entitlement_denied(
                        account.id,
                        existing_unentitled.id,
                        reason=f"sabayflix_{sub_tier}_not_entitled",
                    )
                continue

            item = MediaItem(
                content_type=norm["content_type"],
                source_site="sabayflix",
                source_id=norm["source_id"],
                canonical_url=norm["canonical_url"],
                title_khmer=norm["title_khmer"],
                title_english=norm["title_english"],
                title_original=norm["title_original"],
                synopsis_khmer=norm["synopsis_khmer"],
                synopsis_english=norm["synopsis_english"],
                year=norm["year"],
                age_rating=norm["age_rating"],
                imdb_rating=norm["imdb_rating"],
                availability_state=MediaState.IN_ACCOUNT_LIBRARY,
                metadata_synced_at=utc_now(),
            )
            if norm["content_type"] == ContentType.MOVIE:
                saved_movie, _ = self.media_repo.upsert_movie(
                    Movie(media=item, runtime_minutes=norm["runtime_minutes"])
                )
                saved = saved_movie.media
            elif norm["content_type"] == ContentType.TV_SERIES:
                saved_series, _ = self.media_repo.upsert_series(TVSeries(media=item))
                saved = saved_series.media
            else:
                saved, _ = self.media_repo.upsert_media_item(item)

            if norm["poster_url"]:
                self.media_repo.upsert_artwork(
                    Artwork(media_item_id=saved.id, kind="poster", remote_url=norm["poster_url"])
                )
            if norm["backdrop_url"]:
                self.media_repo.upsert_artwork(
                    Artwork(
                        media_item_id=saved.id, kind="backdrop", remote_url=norm["backdrop_url"]
                    )
                )
            if norm["genres"]:
                self.media_repo.set_genres(saved.id, norm["genres"])
            if norm.get("cast"):
                people = [
                    Person(
                        media_item_id=saved.id,
                        name=c["name"],
                        role="cast",
                        profile_url=c.get("profile_url"),
                    )
                    for c in norm["cast"]
                    if c.get("name")
                ]
                if people:
                    self.media_repo.replace_people(saved.id, people)

            if norm["content_type"] == ContentType.TV_SERIES:
                det_obj = series_details_by_hash.get(norm["source_id"]) or raw
                if isinstance(det_obj, dict):
                    ingest_sabayflix_series_detail(
                        self.media_repo,
                        self.access_service,
                        saved,
                        det_obj,
                        account_id=account.id,
                    )

            self.access_service.record_access(
                account.id,
                saved.id,
                access_state=AccessState.IN_LIBRARY,
                evidence_source="sabayflix_sync",
            )
            synced += 1
            mappings += 1

        self.account_repo.record_library_sync(account.id)
        return LibrarySyncResult(account.id, synced_items=synced, access_mappings=mappings)
