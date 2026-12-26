"""CatalogService — persistent global catalog scanning, checkpoints, and incremental sync."""

from __future__ import annotations

from collections.abc import Callable, Sequence

from khdiamon.catalog import (
    CATALOG_URL,
    TVSHOWS_CATALOG_URL,
    CatalogError,
    Pagination,
    iter_catalog,
)
from khdiamon.catalog import (
    Movie as LegacyCatalogMovie,
)
from khdiamon.core.models import (
    Artwork,
    CatalogScan,
    ContentType,
    MediaItem,
    MediaState,
    Movie,
    ScanStatus,
    SourceRecord,
    TVSeries,
)
from khdiamon.storage.repositories import CatalogScanRepository, MediaRepository


class CatalogService:
    """Persists discovered catalog entries in SQLite with explicit scan checkpoints.

    Distinguishes discovered public catalog entries (``MediaState.DISCOVERED``)
    from items with confirmed download access. Never reports a capped or
    interrupted scan as ``ScanStatus.COMPLETE``.
    """

    def __init__(
        self,
        media_repo: MediaRepository,
        scan_repo: CatalogScanRepository,
    ):
        self.media_repo = media_repo
        self.scan_repo = scan_repo

    def start_scan(
        self,
        *,
        scan_scope: str = "public_movies",
        provider: str = "khdiamond",
        account_id: str | None = None,
    ) -> CatalogScan:
        return self.scan_repo.create(
            CatalogScan(
                provider=provider,
                scan_scope=scan_scope,
                account_id=account_id,
                status=ScanStatus.RUNNING,
            )
        )

    def ingest_catalog_movies(
        self, movies: Sequence[LegacyCatalogMovie]
    ) -> tuple[int, int]:
        """Persist legacy ``khdiamon.catalog.Movie`` objects; return ``(new_count, updated_count)``."""
        new_count = 0
        updated_count = 0
        with self.media_repo.db.transaction():
            for raw in movies:
                domain_movie = Movie.from_catalog_movie(raw)
                domain_movie.media.availability_state = MediaState.DISCOVERED
                saved, created = self.media_repo.upsert_movie(domain_movie)
                if created:
                    new_count += 1
                else:
                    updated_count += 1
                if getattr(raw, "poster", None):
                    self.media_repo.upsert_artwork(
                        Artwork(
                            media_item_id=saved.id,
                            kind="poster",
                            remote_url=str(raw.poster),
                        )
                    )
                self.media_repo.upsert_source_record(
                    SourceRecord(
                        media_item_id=saved.id,
                        provider="khdiamond",
                        source_id=saved.source_id,
                        slug=saved.source_id,
                        page_url=saved.canonical_url,
                        content_type=ContentType.MOVIE,
                    )
                )
        return new_count, updated_count

    def ingest_catalog_series(
        self, series_entries: Sequence[LegacyCatalogMovie]
    ) -> tuple[int, int]:
        """Persist ``/tvshows/`` catalog entries as ``TVSeries`` domain records."""
        new_count = 0
        updated_count = 0
        with self.media_repo.db.transaction():
            for raw in series_entries:
                yr = int(raw.year) if getattr(raw, "year", None) and str(raw.year).isdigit() else None
                media = MediaItem(
                    content_type=ContentType.TV_SERIES,
                    source_site="khdiamond.net",
                    source_id=raw.slug or raw.url.rstrip("/").rsplit("/", 1)[-1],
                    canonical_url=raw.url,
                    title_khmer=raw.title,
                    year=yr,
                    availability_state=MediaState.DISCOVERED,
                )
                saved, created = self.media_repo.upsert_series(TVSeries(media=media))
                if created:
                    new_count += 1
                else:
                    updated_count += 1
                if getattr(raw, "poster", None):
                    self.media_repo.upsert_artwork(
                        Artwork(
                            media_item_id=saved.id,
                            kind="poster",
                            remote_url=str(raw.poster),
                        )
                    )
                self.media_repo.upsert_source_record(
                    SourceRecord(
                        media_item_id=saved.id,
                        provider="khdiamond",
                        source_id=saved.source_id,
                        slug=saved.source_id,
                        page_url=saved.canonical_url,
                        content_type=ContentType.TV_SERIES,
                    )
                )
        return new_count, updated_count

    def _run_catalog_scan(
        self,
        session,
        *,
        scan: CatalogScan,
        start_url: str,
        is_series: bool,
        max_pages: int = 500,
        timeout: int = 30,
        delay: float = 0.0,
        on_page: Callable[[int, list[LegacyCatalogMovie], Pagination], None] | None = None,
    ) -> CatalogScan:
        discovered = scan.items_discovered
        new_total = scan.items_new
        updated_total = scan.items_updated
        last_pagination: Pagination | None = None
        last_page_num = scan.current_page

        def _hook(page_num: int, page_items: list[LegacyCatalogMovie], pag: Pagination) -> None:
            nonlocal last_pagination, last_page_num
            last_pagination = pag
            last_page_num = pag.current if pag.current is not None else (scan.current_page + page_num)
            if on_page is not None:
                on_page(page_num, page_items, pag)

        try:
            for page_items in iter_catalog(
                session,
                start_url=start_url,
                max_pages=max_pages,
                timeout=timeout,
                delay=delay,
                on_page=_hook,
            ):
                if is_series:
                    new_cnt, upd_cnt = self.ingest_catalog_series(page_items)
                else:
                    new_cnt, upd_cnt = self.ingest_catalog_movies(page_items)
                discovered += len(page_items)
                new_total += new_cnt
                updated_total += upd_cnt
                self.scan_repo.update_checkpoint(
                    scan.id,
                    current_page=last_page_num,
                    total_pages=last_pagination.total if last_pagination else scan.total_pages,
                    next_cursor_url=last_pagination.next_url if last_pagination else None,
                    items_discovered=discovered,
                    items_new=new_total,
                    items_updated=updated_total,
                )
        except CatalogError as exc:
            msg = str(exc)
            status = (
                ScanStatus.CAPPED
                if "safety limit" in msg.lower()
                else (ScanStatus.PARTIAL if discovered > 0 else ScanStatus.FAILED)
            )
            return self.scan_repo.finish(scan.id, status, error_summary=msg)
        except KeyboardInterrupt:
            return self.scan_repo.finish(
                scan.id, ScanStatus.INTERRUPTED, error_summary="scan interrupted by user"
            )
        except Exception as exc:  # noqa: BLE001
            status = ScanStatus.PARTIAL if discovered > 0 else ScanStatus.FAILED
            return self.scan_repo.finish(scan.id, status, error_summary=str(exc))

        if last_pagination and last_pagination.next_url:
            return self.scan_repo.finish(scan.id, ScanStatus.PARTIAL)
        return self.scan_repo.finish(scan.id, ScanStatus.COMPLETE)

    def scan_public_movies(
        self,
        session,
        *,
        start_url: str = CATALOG_URL,
        max_pages: int = 500,
        timeout: int = 30,
        delay: float = 0.0,
        on_page: Callable[[int, list[LegacyCatalogMovie], Pagination], None] | None = None,
    ) -> CatalogScan:
        """Scan public ``/movies/`` catalog pages using ``khdiamon.catalog.iter_catalog``."""
        scan = self.start_scan(scan_scope="public_movies")
        return self._run_catalog_scan(
            session,
            scan=scan,
            start_url=start_url,
            is_series=False,
            max_pages=max_pages,
            timeout=timeout,
            delay=delay,
            on_page=on_page,
        )

    def scan_public_tvshows(
        self,
        session,
        *,
        start_url: str = TVSHOWS_CATALOG_URL,
        max_pages: int = 500,
        timeout: int = 30,
        delay: float = 0.0,
        on_page: Callable[[int, list[LegacyCatalogMovie], Pagination], None] | None = None,
    ) -> CatalogScan:
        """Scan public ``/tvshows/`` catalog pages into SQLite with checkpoints."""
        scan = self.start_scan(scan_scope="public_tvshows")
        return self._run_catalog_scan(
            session,
            scan=scan,
            start_url=start_url,
            is_series=True,
            max_pages=max_pages,
            timeout=timeout,
            delay=delay,
            on_page=on_page,
        )

    def resume_scan(
        self,
        session,
        scan_id: str | None = None,
        *,
        scan_scope: str = "public_movies",
        max_pages: int = 500,
        timeout: int = 30,
        delay: float = 0.0,
    ) -> CatalogScan:
        """Resume a partial, capped, or interrupted scan from its ``next_cursor_url`` checkpoint."""
        target = (
            self.scan_repo.get(scan_id)
            if scan_id is not None
            else self.scan_repo.latest(scan_scope)
        )
        if target is None or not target.next_cursor_url:
            if scan_scope == "public_tvshows":
                return self.scan_public_tvshows(
                    session, max_pages=max_pages, timeout=timeout, delay=delay
                )
            return self.scan_public_movies(
                session, max_pages=max_pages, timeout=timeout, delay=delay
            )
        is_series = target.scan_scope == "public_tvshows" or "/tvshows" in target.next_cursor_url
        return self._run_catalog_scan(
            session,
            scan=target,
            start_url=target.next_cursor_url,
            is_series=is_series,
            max_pages=max_pages,
            timeout=timeout,
            delay=delay,
        )

    def latest_scan(self, scan_scope: str | None = None) -> CatalogScan | None:
        return self.scan_repo.latest(scan_scope)

    def recent_scans(self, limit: int = 20) -> list[CatalogScan]:
        return self.scan_repo.list_recent(limit=limit)
