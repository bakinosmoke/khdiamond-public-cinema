"""SQLite repository for media_items, movies, series, seasons, episodes, artwork, people, genres, source_records."""

from __future__ import annotations

import json
from collections.abc import Sequence

from khdiamon.core.models import (
    OVA,
    Artwork,
    ContentType,
    Episode,
    EpisodeGrouping,
    Genre,
    MediaItem,
    MediaState,
    Movie,
    Person,
    Season,
    SourceRecord,
    Special,
    TVSeries,
    new_id,
    utc_now,
)
from khdiamon.storage.database import Database


def _row_to_media_item(row) -> MediaItem:
    countries = tuple(json.loads(row["countries_json"] or "[]"))
    return MediaItem(
        id=str(row["id"]),
        content_type=ContentType(row["content_type"]),
        source_site=str(row["source_site"]),
        source_id=str(row["source_id"]),
        canonical_url=str(row["canonical_url"]),
        title_khmer=row["title_khmer"],
        title_english=row["title_english"],
        title_original=row["title_original"],
        synopsis_khmer=row["synopsis_khmer"],
        synopsis_english=row["synopsis_english"],
        release_date=row["release_date"],
        year=row["year"],
        age_rating=row["age_rating"],
        khdiamond_rating=row["khdiamond_rating"],
        khdiamond_votes=row["khdiamond_votes"],
        imdb_rating=row["imdb_rating"],
        imdb_votes=row["imdb_votes"],
        tmdb_rating=row["tmdb_rating"],
        tmdb_votes=row["tmdb_votes"],
        countries=countries,
        availability_state=MediaState(row["availability_state"]),
        metadata_synced_at=row["metadata_synced_at"],
        created_at=str(row["created_at"]),
        updated_at=str(row["updated_at"]),
    )


def _row_to_season(row) -> Season:
    return Season(
        id=str(row["id"]),
        series_id=str(row["series_id"]),
        grouping=EpisodeGrouping(row["grouping"]),
        season_number=int(row["season_number"]),
        title=row["title"],
        episode_count=int(row["episode_count"] or 0),
        air_date=row["air_date"],
        poster_url=row["poster_url"],
        created_at=str(row["created_at"]),
        updated_at=str(row["updated_at"]),
    )


def _row_to_episode(row) -> Episode:
    return Episode(
        id=str(row["id"]),
        series_id=str(row["series_id"]),
        season_id=row["season_id"],
        grouping=EpisodeGrouping(row["grouping"]),
        season_number=int(row["season_number"]),
        episode_number=int(row["episode_number"]),
        episode_label=str(row["episode_label"]),
        variant=str(row["variant"] or ""),
        source_id=str(row["source_id"] or ""),
        canonical_url=row["canonical_url"],
        title=row["title"],
        synopsis=row["synopsis"],
        runtime_minutes=row["runtime_minutes"],
        release_date=row["release_date"],
        thumbnail_url=row["thumbnail_url"],
        extraction_status=str(row["extraction_status"]),
        availability_state=MediaState(row["availability_state"]),
        created_at=str(row["created_at"]),
        updated_at=str(row["updated_at"]),
    )


class MediaRepository:
    """Repository enforcing strict content-type, source-ID, and episode-variant identity."""

    def __init__(self, db: Database):
        self.db = db

    # ---- media_items / movies / tv_series --------------------------------

    def upsert_media_item(self, item: MediaItem) -> tuple[MediaItem, bool]:
        """Insert or update a MediaItem by stable source identity or canonical URL.

        NEVER merges distinct source IDs merely because titles match.
        Returns ``(persisted_item, created)``.
        """
        if not item.source_id:
            raise ValueError("MediaItem.source_id is required")
        if not item.canonical_url:
            raise ValueError("MediaItem.canonical_url is required")
        now = utc_now()
        with self.db.transaction() as conn:
            existing = conn.execute(
                """
                SELECT * FROM media_items
                WHERE (source_site = ? AND content_type = ? AND source_id = ?)
                   OR canonical_url = ?
                LIMIT 1
                """,
                (
                    item.source_site,
                    item.content_type.value,
                    item.source_id,
                    item.canonical_url,
                ),
            ).fetchone()
            if existing is not None:
                if existing["content_type"] != item.content_type.value:
                    raise ValueError(
                        f"cannot change content_type for {item.canonical_url} "
                        f"from {existing['content_type']} to {item.content_type.value}"
                    )
                existing_id = str(existing["id"])
                merged_countries = (
                    list(item.countries)
                    if item.countries
                    else json.loads(existing["countries_json"] or "[]")
                )
                state_rank = {
                    MediaState.DISCOVERED.value: 0,
                    MediaState.IN_ACCOUNT_LIBRARY.value: 1,
                    MediaState.ACCESS_CONFIRMED.value: 2,
                    MediaState.DOWNLOAD_READY.value: 3,
                    MediaState.DOWNLOADED.value: 4,
                    MediaState.FILE_VERIFIED.value: 5,
                }
                prev_state = str(existing["availability_state"] or MediaState.DISCOVERED.value)
                next_state = item.availability_state.value
                if (
                    next_state == MediaState.DISCOVERED.value
                    and state_rank.get(prev_state, 0) > 0
                ):
                    next_state = prev_state
                conn.execute(
                    """
                    UPDATE media_items SET
                        source_id = ?,
                        canonical_url = ?,
                        title_khmer = COALESCE(?, title_khmer),
                        title_english = COALESCE(?, title_english),
                        title_original = COALESCE(?, title_original),
                        synopsis_khmer = COALESCE(?, synopsis_khmer),
                        synopsis_english = COALESCE(?, synopsis_english),
                        release_date = COALESCE(?, release_date),
                        year = COALESCE(?, year),
                        age_rating = COALESCE(?, age_rating),
                        khdiamond_rating = COALESCE(?, khdiamond_rating),
                        khdiamond_votes = COALESCE(?, khdiamond_votes),
                        imdb_rating = COALESCE(?, imdb_rating),
                        imdb_votes = COALESCE(?, imdb_votes),
                        tmdb_rating = COALESCE(?, tmdb_rating),
                        tmdb_votes = COALESCE(?, tmdb_votes),
                        countries_json = ?,
                        availability_state = ?,
                        metadata_synced_at = COALESCE(?, metadata_synced_at),
                        updated_at = ?
                    WHERE id = ?
                    """,
                    (
                        item.source_id,
                        item.canonical_url,
                        item.title_khmer,
                        item.title_english,
                        item.title_original,
                        item.synopsis_khmer,
                        item.synopsis_english,
                        item.release_date,
                        item.year,
                        item.age_rating,
                        item.khdiamond_rating,
                        item.khdiamond_votes,
                        item.imdb_rating,
                        item.imdb_votes,
                        item.tmdb_rating,
                        item.tmdb_votes,
                        json.dumps(merged_countries, ensure_ascii=False),
                        next_state,
                        item.metadata_synced_at,
                        now,
                        existing_id,
                    ),
                )
                row = conn.execute(
                    "SELECT * FROM media_items WHERE id = ?", (existing_id,)
                ).fetchone()
                return _row_to_media_item(row), False

            item_id = item.id or new_id()
            conn.execute(
                """
                INSERT INTO media_items (
                    id, content_type, source_site, source_id, canonical_url,
                    title_khmer, title_english, title_original,
                    synopsis_khmer, synopsis_english, release_date, year, age_rating,
                    khdiamond_rating, khdiamond_votes, imdb_rating, imdb_votes,
                    tmdb_rating, tmdb_votes, countries_json, availability_state,
                    metadata_synced_at, created_at, updated_at
                ) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
                """,
                (
                    item_id,
                    item.content_type.value,
                    item.source_site,
                    item.source_id,
                    item.canonical_url,
                    item.title_khmer,
                    item.title_english,
                    item.title_original,
                    item.synopsis_khmer,
                    item.synopsis_english,
                    item.release_date,
                    item.year,
                    item.age_rating,
                    item.khdiamond_rating,
                    item.khdiamond_votes,
                    item.imdb_rating,
                    item.imdb_votes,
                    item.tmdb_rating,
                    item.tmdb_votes,
                    json.dumps(list(item.countries), ensure_ascii=False),
                    item.availability_state.value,
                    item.metadata_synced_at,
                    item.created_at or now,
                    now,
                ),
            )
            row = conn.execute(
                "SELECT * FROM media_items WHERE id = ?", (item_id,)
            ).fetchone()
            return _row_to_media_item(row), True

    def upsert_movie(self, movie: Movie) -> tuple[Movie, bool]:
        now = utc_now()
        with self.db.transaction() as conn:
            persisted_media, created = self.upsert_media_item(movie.media)
            conn.execute(
                """
                INSERT INTO movie_details (media_item_id, runtime_minutes, tagline, updated_at)
                VALUES (?, ?, ?, ?)
                ON CONFLICT(media_item_id) DO UPDATE SET
                    runtime_minutes = COALESCE(excluded.runtime_minutes, movie_details.runtime_minutes),
                    tagline = COALESCE(excluded.tagline, movie_details.tagline),
                    updated_at = excluded.updated_at
                """,
                (persisted_media.id, movie.runtime_minutes, movie.tagline, now),
            )
            details = conn.execute(
                "SELECT runtime_minutes, tagline FROM movie_details WHERE media_item_id = ?",
                (persisted_media.id,),
            ).fetchone()
            return (
                Movie(
                    media=persisted_media,
                    runtime_minutes=details["runtime_minutes"] if details else None,
                    tagline=details["tagline"] if details else None,
                ),
                created,
            )

    def upsert_series(self, series: TVSeries) -> tuple[TVSeries, bool]:
        now = utc_now()
        with self.db.transaction() as conn:
            persisted_media, created = self.upsert_media_item(series.media)
            conn.execute(
                """
                INSERT INTO series_details (
                    media_item_id, first_air_date, last_air_date, series_status,
                    season_count, episode_count, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(media_item_id) DO UPDATE SET
                    first_air_date = COALESCE(excluded.first_air_date, series_details.first_air_date),
                    last_air_date = COALESCE(excluded.last_air_date, series_details.last_air_date),
                    series_status = COALESCE(excluded.series_status, series_details.series_status),
                    season_count = MAX(excluded.season_count, series_details.season_count),
                    episode_count = MAX(excluded.episode_count, series_details.episode_count),
                    updated_at = excluded.updated_at
                """,
                (
                    persisted_media.id,
                    series.first_air_date,
                    series.last_air_date,
                    series.series_status,
                    series.season_count,
                    series.episode_count,
                    now,
                ),
            )
            details = conn.execute(
                "SELECT * FROM series_details WHERE media_item_id = ?",
                (persisted_media.id,),
            ).fetchone()
            return (
                TVSeries(
                    media=persisted_media,
                    first_air_date=details["first_air_date"] if details else None,
                    last_air_date=details["last_air_date"] if details else None,
                    series_status=details["series_status"] if details else None,
                    season_count=int(details["season_count"]) if details else 0,
                    episode_count=int(details["episode_count"]) if details else 0,
                ),
                created,
            )

    def get_media_item(self, media_id: str) -> MediaItem | None:
        row = self.db.fetchone(
            "SELECT * FROM media_items WHERE id = ? OR source_id = ? OR canonical_url = ? LIMIT 1",
            (media_id, media_id, media_id),
        )
        return _row_to_media_item(row) if row else None

    def get_movie(self, media_id: str) -> Movie | None:
        media = self.get_media_item(media_id)
        if media is None or media.content_type != ContentType.MOVIE:
            return None
        row = self.db.fetchone(
            "SELECT runtime_minutes, tagline FROM movie_details WHERE media_item_id = ?",
            (media.id,),
        )
        return Movie(
            media=media,
            runtime_minutes=row["runtime_minutes"] if row else None,
            tagline=row["tagline"] if row else None,
        )

    def get_series(self, media_id: str) -> TVSeries | None:
        media = self.get_media_item(media_id)
        if media is None or media.content_type != ContentType.TV_SERIES:
            return None
        row = self.db.fetchone(
            "SELECT * FROM series_details WHERE media_item_id = ?",
            (media.id,),
        )
        return TVSeries(
            media=media,
            first_air_date=row["first_air_date"] if row else None,
            last_air_date=row["last_air_date"] if row else None,
            series_status=row["series_status"] if row else None,
            season_count=int(row["season_count"]) if row else 0,
            episode_count=int(row["episode_count"]) if row else 0,
        )

    def list_media_items(
        self,
        *,
        content_type: ContentType | None = None,
        query: str | None = None,
        year: int | None = None,
        genre_slug: str | None = None,
        since: str | None = None,
        limit: int = 200,
        offset: int = 0,
    ) -> list[MediaItem]:
        clauses: list[str] = []
        params: list[object] = []
        join = ""
        if genre_slug:
            join = (
                " JOIN media_genres mg ON mg.media_item_id = m.id"
                " JOIN genres g ON g.id = mg.genre_id"
            )
            clauses.append("(g.slug = ? OR LOWER(g.name) = LOWER(?))")
            params.extend([genre_slug.strip().casefold(), genre_slug.strip()])
        if content_type is not None:
            clauses.append("m.content_type = ?")
            params.append(content_type.value)
        if year is not None:
            clauses.append("m.year = ?")
            params.append(int(year))
        if since:
            clauses.append("m.created_at >= ?")
            params.append(since)
        if query:
            like = f"%{query.strip()}%"
            clauses.append(
                "(COALESCE(m.title_khmer,'') LIKE ? OR COALESCE(m.title_english,'') LIKE ?"
                " OR COALESCE(m.title_original,'') LIKE ? OR m.source_id LIKE ?)"
            )
            params.extend([like, like, like, like])
        where = (" WHERE " + " AND ".join(clauses)) if clauses else ""
        sql = (
            f"SELECT DISTINCT m.* FROM media_items m{join}{where}"
            " ORDER BY m.updated_at DESC, m.id ASC LIMIT ? OFFSET ?"
        )
        params.extend([max(1, min(int(limit), 1000)), max(0, int(offset))])
        return [_row_to_media_item(r) for r in self.db.fetchall(sql, params)]

    def count_by_type(self) -> dict[str, int]:
        counts = {ct.value: 0 for ct in ContentType}
        for row in self.db.fetchall(
            "SELECT content_type, COUNT(*) AS cnt FROM media_items GROUP BY content_type"
        ):
            counts[str(row["content_type"])] = int(row["cnt"])
        ep_row = self.db.fetchone("SELECT COUNT(*) AS cnt FROM episodes")
        season_row = self.db.fetchone("SELECT COUNT(*) AS cnt FROM seasons")
        counts["SEASONS"] = int(season_row["cnt"]) if season_row else 0
        counts["EPISODES"] = int(ep_row["cnt"]) if ep_row else 0
        return counts

    @staticmethod
    def _shared_access_clause(extra_media_ids: Sequence[str] = ()) -> tuple[str, list[object]]:
        base_exists = (
            "EXISTS ("
            "SELECT 1 FROM account_media_access ama "
            "JOIN accounts a ON a.id = ama.account_id "
            "WHERE ama.media_item_id = m.id "
            "AND ama.access_state IN ('in_library', 'confirmed') "
            "AND a.enabled = 1 AND a.authorized = 1 "
            "AND a.status NOT IN ('invalid', 'needs_reauth', 'disabled')"
            ")"
        )
        clean_extra = [mid for mid in dict.fromkeys(extra_media_ids) if mid]
        if not clean_extra:
            return base_exists, []
        placeholders = ",".join("?" for _ in clean_extra)
        return f"({base_exists} OR m.id IN ({placeholders}))", list(clean_extra)

    def count_shared_by_type(
        self, *, extra_media_ids: Sequence[str] = ()
    ) -> dict[str, int]:
        """Count ONLY media items owned by active healthy shared accounts (or in extra_media_ids)."""
        counts = {ct.value: 0 for ct in ContentType}
        shared_sql, shared_params = self._shared_access_clause(extra_media_ids)
        for row in self.db.fetchall(
            f"SELECT m.content_type, COUNT(*) AS cnt FROM media_items m WHERE {shared_sql} GROUP BY m.content_type",
            shared_params,
        ):
            counts[str(row["content_type"])] = int(row["cnt"])
        ep_row = self.db.fetchone(
            f"SELECT COUNT(*) AS cnt FROM episodes e JOIN media_items m ON m.id = e.series_id WHERE {shared_sql}",
            shared_params,
        )
        season_row = self.db.fetchone(
            f"SELECT COUNT(*) AS cnt FROM seasons s JOIN media_items m ON m.id = s.series_id WHERE {shared_sql}",
            shared_params,
        )
        counts["SEASONS"] = int(season_row["cnt"]) if season_row else 0
        counts["EPISODES"] = int(ep_row["cnt"]) if ep_row else 0
        return counts

    def count_shared_by_provider(
        self, *, extra_media_ids: Sequence[str] = ()
    ) -> dict[str, int]:
        """Count visible shared/cached titles grouped by platform ('khdiamond', 'sabayflix')."""
        counts = {"khdiamond": 0, "sabayflix": 0}
        shared_sql, shared_params = self._shared_access_clause(extra_media_ids)
        for row in self.db.fetchall(
            f"SELECT m.source_site, COUNT(*) AS cnt FROM media_items m WHERE {shared_sql} GROUP BY m.source_site",
            shared_params,
        ):
            site = str(row["source_site"] or "khdiamond").lower()
            if "sabayflix" in site:
                counts["sabayflix"] += int(row["cnt"])
            else:
                counts["khdiamond"] += int(row["cnt"])
        return counts

    def query_catalog_page(
        self,
        *,
        content_type: ContentType | None = None,
        query: str | None = None,
        year: int | None = None,
        genre_slug: str | None = None,
        provider: str | None = None,
        min_rating: float | None = None,
        local_only_ids: Sequence[str] | None = None,
        sort: str = "latest",
        shared_only: bool = False,
        extra_media_ids: Sequence[str] = (),
        limit: int = 24,
        offset: int = 0,
    ) -> tuple[list[tuple[MediaItem, str | None, str | None]], int] | tuple[list[tuple[MediaItem, str | None]], int]:
        """Fast 2-query catalog pagination returning ``([(MediaItem, poster_url), ...], total)``.

        Eliminates N+1 ``list_artwork`` queries and avoids loading 10,000 rows per request.
        """
        clauses: list[str] = []
        params: list[object] = []
        join = ""
        if genre_slug:
            join = (
                " JOIN media_genres mg ON mg.media_item_id = m.id"
                " JOIN genres g ON g.id = mg.genre_id"
            )
            clauses.append("(g.slug = ? OR LOWER(g.name) = LOWER(?))")
            params.extend([genre_slug.strip().casefold(), genre_slug.strip()])
        if content_type is not None:
            clauses.append("m.content_type = ?")
            params.append(content_type.value)
        if year is not None:
            clauses.append("m.year = ?")
            params.append(int(year))
        if provider and provider.strip():
            prov = provider.strip().lower()
            if prov in ("sf", "sabay", "sabayflix"):
                clauses.append("LOWER(m.source_site) LIKE '%sabayflix%'")
            elif prov in ("kh", "khdiamond", "khdiamond.net"):
                clauses.append("LOWER(m.source_site) NOT LIKE '%sabayflix%'")
        if min_rating is not None and min_rating > 0:
            clauses.append(
                "COALESCE(m.imdb_rating, m.khdiamond_rating, m.tmdb_rating, 0) >= ?"
            )
            params.append(float(min_rating))
        if local_only_ids is not None:
            clean_local = [mid for mid in dict.fromkeys(local_only_ids) if mid]
            if not clean_local:
                return [], 0
            ph = ",".join("?" for _ in clean_local)
            clauses.append(f"m.id IN ({ph})")
            params.extend(clean_local)
        if query:
            like = f"%{query.strip()}%"
            clauses.append(
                "(COALESCE(m.title_khmer,'') LIKE ? OR COALESCE(m.title_english,'') LIKE ?"
                " OR COALESCE(m.title_original,'') LIKE ? OR m.source_id LIKE ?)"
            )
            params.extend([like, like, like, like])
        if shared_only:
            sh_clause, sh_params = self._shared_access_clause(extra_media_ids)
            clauses.append(sh_clause)
            params.extend(sh_params)

        where = (" WHERE " + " AND ".join(clauses)) if clauses else ""
        cnt_row = self.db.fetchone(
            f"SELECT COUNT(DISTINCT m.id) AS total FROM media_items m{join}{where}",
            params,
        )
        total = int(cnt_row["total"]) if cnt_row else 0
        if total == 0:
            return [], 0

        sort_key = (sort or "latest").strip().lower()
        if sort_key in ("rating", "top", "highest_rated"):
            order_sql = (
                "COALESCE(m.imdb_rating, m.khdiamond_rating, m.tmdb_rating, 0) DESC, "
                "COALESCE(m.year, 0) DESC, m.updated_at DESC, m.id ASC"
            )
        elif sort_key in ("year", "newest"):
            order_sql = "COALESCE(m.year, 0) DESC, m.updated_at DESC, m.id ASC"
        elif sort_key in ("title", "az"):
            order_sql = (
                "COALESCE(NULLIF(m.title_khmer,''), NULLIF(m.title_english,''), "
                "NULLIF(m.title_original,''), m.id) COLLATE NOCASE ASC, m.id ASC"
            )
        else:
            order_sql = "m.updated_at DESC, m.id ASC"

        page_sql = (
            "SELECT DISTINCT m.*, "
            "(SELECT art.remote_url FROM artwork art "
            " WHERE art.media_item_id = m.id AND art.kind = 'poster' AND art.remote_url IS NOT NULL "
            " ORDER BY CASE WHEN LOWER(art.remote_url) LIKE '%resized_%' THEN 0 ELSE 1 END, "
            " art.created_at ASC LIMIT 1) AS _poster_url, "
            "(SELECT art.remote_url FROM artwork art "
            " WHERE art.media_item_id = m.id AND art.kind = 'backdrop' AND art.remote_url IS NOT NULL "
            " ORDER BY art.created_at ASC LIMIT 1) AS _backdrop_url "
            f"FROM media_items m{join}{where} "
            f"ORDER BY {order_sql} LIMIT ? OFFSET ?"
        )
        page_rows = self.db.fetchall(
            page_sql, [*params, max(1, min(int(limit), 500)), max(0, int(offset))]
        )
        results: list[tuple[MediaItem, str | None]] = []
        for r in page_rows:
            item = _row_to_media_item(r)
            # Attach transient backdrop_url onto item for rich hero/landscape cards while keeping 2-tuple return
            object.__setattr__(item, "_backdrop_url", r["_backdrop_url"])
            results.append((item, r["_poster_url"]))
        return results, total

    def delete_media_item(self, media_id: str) -> bool:
        with self.db.transaction() as conn:
            cur = conn.execute("DELETE FROM media_items WHERE id = ?", (media_id,))
            return cur.rowcount > 0

    # ---- seasons & episodes (including Special & OVA) --------------------

    def upsert_season(self, season: Season) -> Season:
        now = utc_now()
        with self.db.transaction() as conn:
            existing = conn.execute(
                """
                SELECT id FROM seasons
                WHERE series_id = ? AND grouping = ? AND season_number = ?
                """,
                (season.series_id, season.grouping.value, season.season_number),
            ).fetchone()
            if existing is not None:
                sid = str(existing["id"])
                conn.execute(
                    """
                    UPDATE seasons SET
                        title = COALESCE(?, title),
                        episode_count = MAX(?, episode_count),
                        air_date = COALESCE(?, air_date),
                        poster_url = COALESCE(?, poster_url),
                        updated_at = ?
                    WHERE id = ?
                    """,
                    (
                        season.title,
                        season.episode_count,
                        season.air_date,
                        season.poster_url,
                        now,
                        sid,
                    ),
                )
            else:
                sid = season.id or new_id()
                conn.execute(
                    """
                    INSERT INTO seasons (
                        id, series_id, grouping, season_number, title,
                        episode_count, air_date, poster_url, created_at, updated_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        sid,
                        season.series_id,
                        season.grouping.value,
                        season.season_number,
                        season.title,
                        season.episode_count,
                        season.air_date,
                        season.poster_url,
                        season.created_at or now,
                        now,
                    ),
                )
            self._refresh_series_counts(conn, season.series_id, now)
            row = conn.execute("SELECT * FROM seasons WHERE id = ?", (sid,)).fetchone()
            return _row_to_season(row)

    def list_seasons(self, series_id: str) -> list[Season]:
        rows = self.db.fetchall(
            """
            SELECT * FROM seasons WHERE series_id = ?
            ORDER BY CASE grouping WHEN 'SEASON' THEN 0 WHEN 'SPECIAL' THEN 1 ELSE 2 END,
                     season_number ASC
            """,
            (series_id,),
        )
        return [_row_to_season(r) for r in rows]

    def upsert_episode(self, episode: Episode) -> tuple[Episode, bool]:
        """Insert or update an Episode. Variant ('A' vs 'B') is part of unique identity."""
        now = utc_now()
        with self.db.transaction() as conn:
            season_id = episode.season_id
            if season_id is None:
                s_row = conn.execute(
                    """
                    SELECT id FROM seasons
                    WHERE series_id = ? AND grouping = ? AND season_number = ?
                    """,
                    (episode.series_id, episode.grouping.value, episode.season_number),
                ).fetchone()
                if s_row is None:
                    season_title = (
                        f"Season {episode.season_number}"
                        if episode.grouping == EpisodeGrouping.SEASON
                        else episode.grouping.value.title()
                    )
                    season_id = new_id()
                    conn.execute(
                        """
                        INSERT INTO seasons (
                            id, series_id, grouping, season_number, title,
                            episode_count, created_at, updated_at
                        ) VALUES (?, ?, ?, ?, ?, 0, ?, ?)
                        """,
                        (
                            season_id,
                            episode.series_id,
                            episode.grouping.value,
                            episode.season_number,
                            season_title,
                            now,
                            now,
                        ),
                    )
                else:
                    season_id = str(s_row["id"])

            existing = conn.execute(
                """
                SELECT id FROM episodes
                WHERE series_id = ? AND grouping = ? AND season_number = ?
                  AND episode_number = ? AND variant = ?
                """,
                (
                    episode.series_id,
                    episode.grouping.value,
                    episode.season_number,
                    episode.episode_number,
                    episode.variant,
                ),
            ).fetchone()
            if existing is None and episode.canonical_url:
                existing = conn.execute(
                    "SELECT id FROM episodes WHERE canonical_url = ?",
                    (episode.canonical_url,),
                ).fetchone()

            if existing is not None:
                eid = str(existing["id"])
                conn.execute(
                    """
                    UPDATE episodes SET
                        season_id = COALESCE(?, season_id),
                        episode_label = ?,
                        source_id = CASE WHEN ? != '' THEN ? ELSE source_id END,
                        canonical_url = COALESCE(?, canonical_url),
                        title = COALESCE(?, title),
                        synopsis = COALESCE(?, synopsis),
                        runtime_minutes = COALESCE(?, runtime_minutes),
                        release_date = COALESCE(?, release_date),
                        thumbnail_url = COALESCE(?, thumbnail_url),
                        extraction_status = ?,
                        availability_state = ?,
                        updated_at = ?
                    WHERE id = ?
                    """,
                    (
                        season_id,
                        episode.episode_label,
                        episode.source_id,
                        episode.source_id,
                        episode.canonical_url,
                        episode.title,
                        episode.synopsis,
                        episode.runtime_minutes,
                        episode.release_date,
                        episode.thumbnail_url,
                        episode.extraction_status,
                        episode.availability_state.value,
                        now,
                        eid,
                    ),
                )
                created = False
            else:
                eid = episode.id or new_id()
                conn.execute(
                    """
                    INSERT INTO episodes (
                        id, series_id, season_id, grouping, season_number, episode_number,
                        episode_label, variant, source_id, canonical_url, title, synopsis,
                        runtime_minutes, release_date, thumbnail_url, extraction_status,
                        availability_state, created_at, updated_at
                    ) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
                    """,
                    (
                        eid,
                        episode.series_id,
                        season_id,
                        episode.grouping.value,
                        episode.season_number,
                        episode.episode_number,
                        episode.episode_label,
                        episode.variant,
                        episode.source_id,
                        episode.canonical_url,
                        episode.title,
                        episode.synopsis,
                        episode.runtime_minutes,
                        episode.release_date,
                        episode.thumbnail_url,
                        episode.extraction_status,
                        episode.availability_state.value,
                        episode.created_at or now,
                        now,
                    ),
                )
                created = True

            self._refresh_series_counts(conn, episode.series_id, now)
            row = conn.execute("SELECT * FROM episodes WHERE id = ?", (eid,)).fetchone()
            return _row_to_episode(row), created

    def upsert_special(self, special: Special) -> tuple[Episode | MediaItem, bool]:
        if special.series_id:
            return self.upsert_episode(special.to_episode())
        return self.upsert_media_item(special.to_media_item())

    def upsert_ova(self, ova: OVA) -> tuple[Episode | MediaItem, bool]:
        if ova.series_id:
            return self.upsert_episode(ova.to_episode())
        return self.upsert_media_item(ova.to_media_item())

    def get_episode(self, episode_id: str) -> Episode | None:
        row = self.db.fetchone(
            "SELECT * FROM episodes WHERE id = ? OR canonical_url = ? LIMIT 1",
            (episode_id, episode_id),
        )
        return _row_to_episode(row) if row else None

    def list_episodes(
        self,
        series_id: str,
        *,
        season_number: int | None = None,
        grouping: EpisodeGrouping | None = None,
    ) -> list[Episode]:
        clauses = ["series_id = ?"]
        params: list[object] = [series_id]
        if season_number is not None:
            clauses.append("season_number = ?")
            params.append(int(season_number))
        if grouping is not None:
            clauses.append("grouping = ?")
            params.append(grouping.value)
        sql = (
            f"SELECT * FROM episodes WHERE {' AND '.join(clauses)}"
            " ORDER BY CASE grouping WHEN 'SEASON' THEN 0 WHEN 'SPECIAL' THEN 1 ELSE 2 END,"
            " season_number ASC, episode_number ASC, variant ASC"
        )
        return [_row_to_episode(r) for r in self.db.fetchall(sql, params)]

    def _refresh_series_counts(self, conn, series_id: str, now: str) -> None:
        conn.execute(
            """
            UPDATE seasons SET episode_count = (
                SELECT COUNT(*) FROM episodes e WHERE e.season_id = seasons.id
            ), updated_at = ?
            WHERE series_id = ?
            """,
            (now, series_id),
        )
        s_cnt = conn.execute(
            "SELECT COUNT(*) FROM seasons WHERE series_id = ? AND grouping = 'SEASON'",
            (series_id,),
        ).fetchone()[0]
        e_cnt = conn.execute(
            "SELECT COUNT(*) FROM episodes WHERE series_id = ?", (series_id,)
        ).fetchone()[0]
        conn.execute(
            """
            INSERT INTO series_details (media_item_id, season_count, episode_count, updated_at)
            VALUES (?, ?, ?, ?)
            ON CONFLICT(media_item_id) DO UPDATE SET
                season_count = excluded.season_count,
                episode_count = excluded.episode_count,
                updated_at = excluded.updated_at
            """,
            (series_id, int(s_cnt), int(e_cnt), now),
        )

    # ---- artwork, people, genres, source_records -------------------------

    def upsert_artwork(self, art: Artwork) -> Artwork:
        now = utc_now()
        with self.db.transaction() as conn:
            existing = conn.execute(
                """
                SELECT id FROM artwork
                WHERE media_item_id = ? AND COALESCE(episode_id, '') = COALESCE(?, '')
                  AND kind = ? AND remote_url = ?
                """,
                (art.media_item_id, art.episode_id, art.kind, art.remote_url),
            ).fetchone()
            if existing is not None:
                aid = str(existing["id"])
                conn.execute(
                    """
                    UPDATE artwork SET
                        local_path = COALESCE(?, local_path),
                        alt_text = COALESCE(?, alt_text),
                        width = COALESCE(?, width),
                        height = COALESCE(?, height)
                    WHERE id = ?
                    """,
                    (art.local_path, art.alt_text, art.width, art.height, aid),
                )
            else:
                aid = art.id or new_id()
                conn.execute(
                    """
                    INSERT INTO artwork (
                        id, media_item_id, episode_id, kind, remote_url,
                        local_path, alt_text, width, height, created_at
                    ) VALUES (?,?,?,?,?,?,?,?,?,?)
                    """,
                    (
                        aid,
                        art.media_item_id,
                        art.episode_id,
                        art.kind,
                        art.remote_url,
                        art.local_path,
                        art.alt_text,
                        art.width,
                        art.height,
                        art.created_at or now,
                    ),
                )
            row = conn.execute("SELECT * FROM artwork WHERE id = ?", (aid,)).fetchone()
            return Artwork(
                id=str(row["id"]),
                media_item_id=str(row["media_item_id"]),
                episode_id=row["episode_id"],
                kind=str(row["kind"]),
                remote_url=str(row["remote_url"]),
                local_path=row["local_path"],
                alt_text=row["alt_text"],
                width=row["width"],
                height=row["height"],
                created_at=str(row["created_at"]),
            )

    def list_artwork(self, media_item_id: str) -> list[Artwork]:
        rows = self.db.fetchall(
            "SELECT * FROM artwork WHERE media_item_id = ? ORDER BY kind ASC, created_at ASC",
            (media_item_id,),
        )
        return [
            Artwork(
                id=str(r["id"]),
                media_item_id=str(r["media_item_id"]),
                episode_id=r["episode_id"],
                kind=str(r["kind"]),
                remote_url=str(r["remote_url"]),
                local_path=r["local_path"],
                alt_text=r["alt_text"],
                width=r["width"],
                height=r["height"],
                created_at=str(r["created_at"]),
            )
            for r in rows
        ]

    def replace_people(self, media_item_id: str, people: Sequence[Person]) -> list[Person]:
        with self.db.transaction() as conn:
            conn.execute("DELETE FROM people WHERE media_item_id = ?", (media_item_id,))
            saved: list[Person] = []
            for p in people:
                pid = p.id or new_id()
                conn.execute(
                    """
                    INSERT OR IGNORE INTO people (
                        id, media_item_id, name, role, character_name, profile_url
                    ) VALUES (?, ?, ?, ?, ?, ?)
                    """,
                    (pid, media_item_id, p.name.strip(), p.role, p.character_name, p.profile_url),
                )
            rows = conn.execute(
                "SELECT * FROM people WHERE media_item_id = ? ORDER BY role ASC, name ASC",
                (media_item_id,),
            ).fetchall()
            for r in rows:
                saved.append(
                    Person(
                        id=str(r["id"]),
                        media_item_id=str(r["media_item_id"]),
                        name=str(r["name"]),
                        role=str(r["role"]),
                        character_name=r["character_name"],
                        profile_url=r["profile_url"],
                    )
                )
            return saved

    def list_people(self, media_item_id: str, role: str | None = None) -> list[Person]:
        if role:
            rows = self.db.fetchall(
                "SELECT * FROM people WHERE media_item_id = ? AND role = ? ORDER BY name ASC",
                (media_item_id, role),
            )
        else:
            rows = self.db.fetchall(
                "SELECT * FROM people WHERE media_item_id = ? ORDER BY role ASC, name ASC",
                (media_item_id,),
            )
        return [
            Person(
                id=str(r["id"]),
                media_item_id=str(r["media_item_id"]),
                name=str(r["name"]),
                role=str(r["role"]),
                character_name=r["character_name"],
                profile_url=r["profile_url"],
            )
            for r in rows
        ]

    def set_genres(self, media_item_id: str, genres: Sequence[Genre | str]) -> list[Genre]:
        with self.db.transaction() as conn:
            conn.execute(
                "DELETE FROM media_genres WHERE media_item_id = ?", (media_item_id,)
            )
            for g in genres:
                genre = g if isinstance(g, Genre) else Genre(name=str(g).strip())
                if not genre.name:
                    continue
                row = conn.execute(
                    "SELECT id FROM genres WHERE slug = ?", (genre.slug,)
                ).fetchone()
                if row is None:
                    gid = genre.id or new_id()
                    conn.execute(
                        "INSERT INTO genres (id, slug, name) VALUES (?, ?, ?)",
                        (gid, genre.slug, genre.name),
                    )
                else:
                    gid = str(row["id"])
                conn.execute(
                    "INSERT OR IGNORE INTO media_genres (media_item_id, genre_id) VALUES (?, ?)",
                    (media_item_id, gid),
                )
        return self.list_genres(media_item_id)

    def list_genres(self, media_item_id: str | None = None) -> list[Genre]:
        if media_item_id is None:
            rows = self.db.fetchall("SELECT * FROM genres ORDER BY name ASC")
        else:
            rows = self.db.fetchall(
                """
                SELECT g.* FROM genres g
                JOIN media_genres mg ON mg.genre_id = g.id
                WHERE mg.media_item_id = ?
                ORDER BY g.name ASC
                """,
                (media_item_id,),
            )
        return [Genre(id=str(r["id"]), slug=str(r["slug"]), name=str(r["name"])) for r in rows]

    def list_filtered_genres(
        self,
        *,
        content_type: ContentType | None = None,
        provider: str | None = None,
        local_only_ids: Sequence[str] | None = None,
        shared_only: bool = False,
        extra_media_ids: Sequence[str] = (),
    ) -> list[tuple[Genre, int]]:
        """List only genres that have >= 1 matching media items under the active filters."""
        clauses: list[str] = []
        params: list[object] = []
        if content_type is not None:
            clauses.append("m.content_type = ?")
            params.append(content_type.value)
        if provider and provider.strip():
            prov = provider.strip().lower()
            if prov in ("sf", "sabay", "sabayflix"):
                clauses.append("LOWER(m.source_site) LIKE '%sabayflix%'")
            elif prov in ("kh", "khdiamond", "khdiamond.net"):
                clauses.append("LOWER(m.source_site) NOT LIKE '%sabayflix%'")
        if local_only_ids is not None:
            clean_local = [mid for mid in dict.fromkeys(local_only_ids) if mid]
            if not clean_local:
                return []
            ph = ",".join("?" for _ in clean_local)
            clauses.append(f"m.id IN ({ph})")
            params.extend(clean_local)
        if shared_only:
            sh_clause, sh_params = self._shared_access_clause(extra_media_ids)
            clauses.append(sh_clause)
            params.extend(sh_params)

        where = (" WHERE " + " AND ".join(clauses)) if clauses else ""
        sql = (
            "SELECT g.id, g.slug, g.name, COUNT(DISTINCT m.id) AS cnt "
            "FROM genres g "
            "JOIN media_genres mg ON mg.genre_id = g.id "
            "JOIN media_items m ON m.id = mg.media_item_id"
            f"{where} "
            "GROUP BY g.id, g.slug, g.name "
            "HAVING COUNT(DISTINCT m.id) > 0 "
            "ORDER BY cnt DESC, g.name ASC"
        )
        rows = self.db.fetchall(sql, params)
        return [
            (Genre(id=str(r["id"]), slug=str(r["slug"]), name=str(r["name"])), int(r["cnt"]))
            for r in rows
        ]

    def upsert_source_record(self, rec: SourceRecord) -> SourceRecord:
        now = utc_now()
        with self.db.transaction() as conn:
            existing = conn.execute(
                """
                SELECT id FROM source_records
                WHERE (provider = ? AND content_type = ? AND source_id = ?)
                   OR (provider = ? AND page_url = ?)
                LIMIT 1
                """,
                (rec.provider, rec.content_type.value, rec.source_id, rec.provider, rec.page_url),
            ).fetchone()
            if existing is not None:
                rid = str(existing["id"])
                conn.execute(
                    """
                    UPDATE source_records SET
                        media_item_id = COALESCE(?, media_item_id),
                        episode_id = COALESCE(?, episode_id),
                        slug = COALESCE(?, slug),
                        extraction_status = ?,
                        raw_hash = COALESCE(?, raw_hash),
                        last_seen_at = ?,
                        last_synced_at = COALESCE(?, last_synced_at)
                    WHERE id = ?
                    """,
                    (
                        rec.media_item_id,
                        rec.episode_id,
                        rec.slug,
                        rec.extraction_status,
                        rec.raw_hash,
                        now,
                        rec.last_synced_at,
                        rid,
                    ),
                )
            else:
                rid = rec.id or new_id()
                conn.execute(
                    """
                    INSERT INTO source_records (
                        id, media_item_id, episode_id, provider, source_id, slug,
                        page_url, content_type, extraction_status, raw_hash,
                        last_seen_at, last_synced_at
                    ) VALUES (?,?,?,?,?,?,?,?,?,?,?,?)
                    """,
                    (
                        rid,
                        rec.media_item_id,
                        rec.episode_id,
                        rec.provider,
                        rec.source_id,
                        rec.slug,
                        rec.page_url,
                        rec.content_type.value,
                        rec.extraction_status,
                        rec.raw_hash,
                        rec.last_seen_at or now,
                        rec.last_synced_at,
                    ),
                )
            row = conn.execute(
                "SELECT * FROM source_records WHERE id = ?", (rid,)
            ).fetchone()
            return SourceRecord(
                id=str(row["id"]),
                media_item_id=row["media_item_id"],
                episode_id=row["episode_id"],
                provider=str(row["provider"]),
                source_id=str(row["source_id"]),
                slug=row["slug"],
                page_url=str(row["page_url"]),
                content_type=ContentType(row["content_type"]),
                extraction_status=str(row["extraction_status"]),
                raw_hash=row["raw_hash"],
                last_seen_at=str(row["last_seen_at"]),
                last_synced_at=row["last_synced_at"],
            )

    def list_source_records(self, media_item_id: str) -> list[SourceRecord]:
        rows = self.db.fetchall(
            "SELECT * FROM source_records WHERE media_item_id = ? ORDER BY last_seen_at DESC",
            (media_item_id,),
        )
        return [
            SourceRecord(
                id=str(r["id"]),
                media_item_id=r["media_item_id"],
                episode_id=r["episode_id"],
                provider=str(r["provider"]),
                source_id=str(r["source_id"]),
                slug=r["slug"],
                page_url=str(r["page_url"]),
                content_type=ContentType(r["content_type"]),
                extraction_status=str(r["extraction_status"]),
                raw_hash=r["raw_hash"],
                last_seen_at=str(r["last_seen_at"]),
                last_synced_at=r["last_synced_at"],
            )
            for r in rows
        ]
