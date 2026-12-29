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
from urllib.parse import urlparse

from khdiamon.core.models import (
    AccessState,
    Artwork,
    ContentType,
    MediaItem,
    MediaState,
    utc_now,
)
from khdiamon.storage.repositories import AccountRepository, MediaRepository

LibraryFetcher = Callable[..., list]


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
    ):
        self.account_repo = account_repo
        self.media_repo = media_repo
        self.access_service = access_service
        self.session_pool = session_pool
        self._library_fetcher = library_fetcher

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

        fetcher = self._library_fetcher or self._default_fetcher
        try:
            session = self.session_pool.get_session(account, account_id=account.id)
            entries = fetcher(session, pages=pages, timeout=timeout)
        except Exception as exc:  # noqa: BLE001 — fail closed, never fabricate access
            return LibrarySyncResult(account_id, 0, 0, error=f"library sync failed: {type(exc).__name__}")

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
            needs_enrich = (
                (english_title and not existing.title_english)
                or (year and not existing.year)
                or (title and not existing.title_khmer)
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
                    availability_state=existing.availability_state,
                    metadata_synced_at=utc_now(),
                )
                existing, _ = self.media_repo.upsert_media_item(updated)
            if poster and not self.media_repo.list_artwork(existing.id):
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
