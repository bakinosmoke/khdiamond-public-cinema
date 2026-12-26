"""MediaService and MetadataService — canonical media queries and metadata ingestion."""

from __future__ import annotations

import hashlib
import json
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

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
    utc_now,
)
from khdiamon.storage.repositories import MediaRepository


@dataclass
class MediaDetailBundle:
    """Complete read projection for a Movie or TVSeries detail view."""

    media: MediaItem
    movie: Movie | None = None
    series: TVSeries | None = None
    seasons: tuple[Season, ...] = ()
    episodes: tuple[Episode, ...] = ()
    artwork: tuple[Artwork, ...] = ()
    directors: tuple[Person, ...] = ()
    cast: tuple[Person, ...] = ()
    genres: tuple[Genre, ...] = ()
    source_records: tuple[SourceRecord, ...] = ()


class MediaService:
    """Canonical domain service for Movies, TV Series, Seasons, Episodes, Specials, and OVAs."""

    def __init__(self, media_repo: MediaRepository):
        self.media_repo = media_repo

    def save_movie(self, movie: Movie) -> tuple[Movie, bool]:
        return self.media_repo.upsert_movie(movie)

    def save_series(self, series: TVSeries) -> tuple[TVSeries, bool]:
        return self.media_repo.upsert_series(series)

    def save_season(self, season: Season) -> Season:
        return self.media_repo.upsert_season(season)

    def save_episode(self, episode: Episode) -> tuple[Episode, bool]:
        return self.media_repo.upsert_episode(episode)

    def save_special(self, special: Special) -> tuple[Episode | MediaItem, bool]:
        return self.media_repo.upsert_special(special)

    def save_ova(self, ova: OVA) -> tuple[Episode | MediaItem, bool]:
        return self.media_repo.upsert_ova(ova)

    def get_media(self, identifier: str) -> MediaItem | None:
        return self.media_repo.get_media_item(identifier)

    def get_movie(self, identifier: str) -> Movie | None:
        return self.media_repo.get_movie(identifier)

    def get_series(self, identifier: str) -> TVSeries | None:
        return self.media_repo.get_series(identifier)

    def get_episode(self, identifier: str) -> Episode | None:
        return self.media_repo.get_episode(identifier)

    def get_detail(self, identifier: str) -> MediaDetailBundle | None:
        media = self.media_repo.get_media_item(identifier)
        if media is None:
            return None
        movie = (
            self.media_repo.get_movie(media.id)
            if media.content_type == ContentType.MOVIE
            else None
        )
        series = (
            self.media_repo.get_series(media.id)
            if media.content_type == ContentType.TV_SERIES
            else None
        )
        seasons = (
            tuple(self.media_repo.list_seasons(media.id))
            if media.content_type == ContentType.TV_SERIES
            else ()
        )
        episodes = (
            tuple(self.media_repo.list_episodes(media.id))
            if media.content_type == ContentType.TV_SERIES
            else ()
        )
        people = self.media_repo.list_people(media.id)
        directors = tuple(p for p in people if p.role == "director")
        cast = tuple(p for p in people if p.role == "cast")
        return MediaDetailBundle(
            media=media,
            movie=movie,
            series=series,
            seasons=seasons,
            episodes=episodes,
            artwork=tuple(self.media_repo.list_artwork(media.id)),
            directors=directors,
            cast=cast,
            genres=tuple(self.media_repo.list_genres(media.id)),
            source_records=tuple(self.media_repo.list_source_records(media.id)),
        )

    def list_media(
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
        return self.media_repo.list_media_items(
            content_type=content_type,
            query=query,
            year=year,
            genre_slug=genre_slug,
            since=since,
            limit=limit,
            offset=offset,
        )

    def list_episodes(
        self,
        series_id: str,
        *,
        season_number: int | None = None,
        grouping: EpisodeGrouping | None = None,
    ) -> list[Episode]:
        return self.media_repo.list_episodes(
            series_id, season_number=season_number, grouping=grouping
        )

    def list_genres(self, media_item_id: str | None = None) -> list[Genre]:
        return self.media_repo.list_genres(media_item_id)

    def counts(self) -> dict[str, int]:
        return self.media_repo.count_by_type()


def _slug_from_url(url: str) -> str:
    path = urlparse(url).path.strip("/")
    return path.split("/")[-1] if path else ""


def _parse_year(value: Any) -> int | None:
    if value is None:
        return None
    text = str(value).strip()
    if len(text) >= 4 and text[:4].isdigit():
        yr = int(text[:4])
        if 1880 <= yr <= 2100:
            return yr
    match = re.search(r"\b(18\d{2}|19\d{2}|20\d{2})\b", text)
    if match:
        return int(match.group(1))
    return None


def _parse_runtime_minutes(value: Any) -> int | None:
    if value is None:
        return None
    if isinstance(value, int):
        return value if value > 0 else None
    text = str(value).strip()
    if text.isdigit():
        val = int(text)
        return val if val > 0 else None
    parts = text.split(":")
    if all(p.isdigit() for p in parts):
        if len(parts) == 3:
            mins = int(parts[0]) * 60 + int(parts[1]) + (1 if int(parts[2]) >= 30 else 0)
            return mins if mins > 0 else None
        if len(parts) == 2:
            mins = int(parts[0]) + (1 if int(parts[1]) >= 30 else 0)
            return mins if mins > 0 else None
    return None


def _classify_episode_grouping(raw: dict[str, Any]) -> EpisodeGrouping:
    label = " ".join(
        str(raw.get(k) or "") for k in ("grouping", "title", "episode_number_label")
    ).casefold()
    if "ova" in label:
        return EpisodeGrouping.OVA
    if "special" in label or raw.get("season_number") == 0:
        return EpisodeGrouping.SPECIAL
    return EpisodeGrouping.SEASON


class MetadataService:
    """Ingests structured metadata (e.g. khdiamond_fetcher schema 1.0) into SQLite.

    Never invents missing metadata: absent fields stay ``None`` or empty lists.
    """

    def __init__(self, media_repo: MediaRepository):
        self.media_repo = media_repo

    def fetch_and_ingest_url(
        self,
        url: str,
        *,
        session: Any = None,
        save_html_to: Path | None = None,
        debug: bool = False,
    ) -> MediaDetailBundle:
        from khdiamon.providers.khdiamond import KhDiamondMetadataClient

        client = KhDiamondMetadataClient(session=session)
        payload = client.fetch_and_parse(url, save_html_to=save_html_to, debug=debug)
        return self.ingest_payload(payload)

    def ingest_html(self, html: str, page_url: str) -> MediaDetailBundle:
        from khdiamon.providers.khdiamond import parse_page

        payload = parse_page(html, page_url)
        return self.ingest_payload(payload)

    def ingest_html_file(
        self,
        html_path: Path | str,
        page_url: str = "https://khdiamond.net/movies/local-fixture/",
    ) -> MediaDetailBundle:
        from khdiamon.providers.khdiamond import KhDiamondMetadataClient

        client = KhDiamondMetadataClient()
        payload = client.parse_from_html_file(Path(html_path), page_url=page_url)
        return self.ingest_payload(payload)

    def ingest_payload(self, payload: dict[str, Any]) -> MediaDetailBundle:
        source = payload.get("source") or {}
        content = payload.get("content") or {}
        page_url = str(source.get("page_url") or "").strip()
        if not page_url:
            raise ValueError("metadata payload missing source.page_url")

        raw_type = str(content.get("type") or source.get("content_type") or "MOVIE").upper()
        if raw_type == "EPISODE" and isinstance(payload.get("episode"), dict):
            ep_data = dict(payload["episode"])
            parent_url = str(source.get("parent_series_url") or page_url).strip()
            parent_title = str(
                source.get("parent_series_title")
                or (content.get("titles") or {}).get("khmer")
                or _slug_from_url(parent_url)
            ).strip()
            wrapped_payload: dict[str, Any] = {
                "schema_version": payload.get("schema_version", "1.0"),
                "source": {
                    "site": source.get("site") or "khdiamond.net",
                    "page_url": parent_url,
                    "content_type": "TV_SERIES",
                    "source_id": _slug_from_url(parent_url),
                },
                "content": {
                    "type": "TV_SERIES",
                    "titles": {"khmer": parent_title, "english": None, "original": None},
                    "release_date": content.get("release_date"),
                    "year": content.get("year"),
                    "synopsis": content.get("synopsis"),
                    "artwork": content.get("artwork"),
                },
                "series": {
                    "seasons": [
                        {
                            "season_number": int(ep_data.get("season_number") or 1),
                            "title": f"Season {int(ep_data.get('season_number') or 1)}",
                            "episode_count": 1,
                        }
                    ],
                    "episodes": [ep_data],
                    "season_count": 1,
                    "episode_count": 1,
                },
            }
            return self.ingest_payload(wrapped_payload)

        type_map = {
            "MOVIE": ContentType.MOVIE,
            "TV_SERIES": ContentType.TV_SERIES,
            "SERIES": ContentType.TV_SERIES,
            "SPECIAL": ContentType.SPECIAL,
            "OVA": ContentType.OVA,
        }
        content_type = type_map.get(raw_type)
        if content_type is None:
            raise ValueError(f"unsupported content type in metadata payload: {raw_type}")

        site = str(source.get("site") or "khdiamond.net")
        source_id = str(source.get("source_id") or _slug_from_url(page_url)).strip()
        if not source_id:
            raise ValueError("cannot derive source_id from source.page_url")

        titles = content.get("titles") or {}
        synopsis = content.get("synopsis") or {}
        rating = content.get("rating") or {}
        countries = tuple(
            str(c).strip()
            for c in (content.get("countries") or content.get("countries_or_categories") or [])
            if str(c).strip()
        )
        now = utc_now()

        media_item = MediaItem(
            content_type=content_type,
            source_site=site,
            source_id=source_id,
            canonical_url=page_url,
            title_khmer=titles.get("khmer") or None,
            title_english=titles.get("english") or None,
            title_original=(
                titles.get("original") or content.get("original_language_title") or None
            ),
            synopsis_khmer=synopsis.get("khmer") or synopsis.get("khmer_or_page") or None,
            synopsis_english=(
                synopsis.get("english") or synopsis.get("structured_description") or None
            ),
            release_date=content.get("release_date") or None,
            year=_parse_year(content.get("year") or content.get("release_date")),
            age_rating=content.get("age_rating") or rating.get("age_rating") or None,
            khdiamond_rating=rating.get("khdiamond")
            if rating.get("khdiamond") is not None
            else rating.get("site_rating"),
            khdiamond_votes=rating.get("khdiamond_votes")
            if rating.get("khdiamond_votes") is not None
            else rating.get("site_vote_count"),
            imdb_rating=rating.get("imdb")
            if rating.get("imdb") is not None
            else rating.get("imdb_rating"),
            imdb_votes=rating.get("imdb_votes")
            if rating.get("imdb_votes") is not None
            else rating.get("imdb_vote_count"),
            tmdb_rating=rating.get("tmdb")
            if rating.get("tmdb") is not None
            else rating.get("tmdb_rating"),
            tmdb_votes=rating.get("tmdb_votes")
            if rating.get("tmdb_votes") is not None
            else rating.get("tmdb_vote_count"),
            countries=countries,
            availability_state=MediaState.DISCOVERED,
            metadata_synced_at=now,
        )

        with self.media_repo.db.transaction():
            if content_type == ContentType.MOVIE:
                saved_movie, _ = self.media_repo.upsert_movie(
                    Movie(
                        media=media_item,
                        runtime_minutes=_parse_runtime_minutes(
                            content.get("runtime_minutes")
                        ),
                        tagline=content.get("tagline") or None,
                    )
                )
                persisted_media = saved_movie.media
            elif content_type == ContentType.TV_SERIES:
                saved_series, _ = self.media_repo.upsert_series(
                    TVSeries(
                        media=media_item,
                        first_air_date=content.get("release_date") or None,
                        series_status=content.get("status") or None,
                    )
                )
                persisted_media = saved_series.media
            else:
                persisted_media, _ = self.media_repo.upsert_media_item(media_item)

            # Genres
            raw_genres = content.get("genres") or []
            if raw_genres:
                self.media_repo.set_genres(
                    persisted_media.id, [str(g).strip() for g in raw_genres if str(g).strip()]
                )

            # People (keep Director and Cast strictly separate)
            people: list[Person] = []
            for d in content.get("director") or []:
                name = d.get("name") if isinstance(d, dict) else str(d)
                if name and str(name).strip():
                    people.append(
                        Person(
                            media_item_id=persisted_media.id,
                            name=str(name).strip(),
                            role="director",
                            profile_url=d.get("url") if isinstance(d, dict) else None,
                        )
                    )
            for c in content.get("cast") or []:
                name = c.get("name") if isinstance(c, dict) else str(c)
                if name and str(name).strip():
                    people.append(
                        Person(
                            media_item_id=persisted_media.id,
                            name=str(name).strip(),
                            role="cast",
                            character_name=c.get("role") if isinstance(c, dict) else None,
                            profile_url=c.get("url") if isinstance(c, dict) else None,
                        )
                    )
            if people:
                self.media_repo.replace_people(persisted_media.id, people)

            # Artwork
            art_block = content.get("artwork") or {}
            if art_block.get("poster_url"):
                self.media_repo.upsert_artwork(
                    Artwork(
                        media_item_id=persisted_media.id,
                        kind="poster",
                        remote_url=str(art_block["poster_url"]),
                        local_path=art_block.get("poster_local"),
                        alt_text=art_block.get("poster_alt"),
                    )
                )
            if art_block.get("backdrop_url"):
                self.media_repo.upsert_artwork(
                    Artwork(
                        media_item_id=persisted_media.id,
                        kind="backdrop",
                        remote_url=str(art_block["backdrop_url"]),
                        local_path=art_block.get("backdrop_local"),
                    )
                )
            for g_item in art_block.get("gallery") or []:
                if isinstance(g_item, dict) and g_item.get("url"):
                    self.media_repo.upsert_artwork(
                        Artwork(
                            media_item_id=persisted_media.id,
                            kind="gallery",
                            remote_url=str(g_item["url"]),
                            local_path=g_item.get("local_path"),
                            alt_text=g_item.get("alt"),
                            width=g_item.get("width"),
                            height=g_item.get("height"),
                        )
                    )

            # Seasons & Episodes (preserving A/B variants & Specials/OVA)
            series_block = payload.get("series")
            if content_type == ContentType.TV_SERIES and isinstance(series_block, dict):
                season_map: dict[tuple[EpisodeGrouping, int], str] = {}
                for s_raw in series_block.get("seasons") or []:
                    s_num = int(s_raw.get("season_number") or 0)
                    grouping = (
                        EpisodeGrouping.SPECIAL
                        if s_num == 0
                        else EpisodeGrouping.SEASON
                    )
                    saved_s = self.media_repo.upsert_season(
                        Season(
                            series_id=persisted_media.id,
                            season_number=s_num,
                            grouping=grouping,
                            title=s_raw.get("title"),
                            episode_count=int(s_raw.get("episode_count") or 0),
                        )
                    )
                    season_map[(grouping, s_num)] = saved_s.id

                for e_raw in series_block.get("episodes") or []:
                    grouping = _classify_episode_grouping(e_raw)
                    s_num = 0 if grouping != EpisodeGrouping.SEASON else int(e_raw.get("season_number") or 1)
                    ep_num = int(e_raw.get("episode_number") or 0)
                    variant = str(e_raw.get("variant") or "").strip().upper()
                    detail_url = e_raw.get("detail_url") or e_raw.get("source_url") or None
                    ep_source_id = (
                        _slug_from_url(detail_url)
                        if detail_url
                        else f"{source_id}:{grouping.value}:s{s_num:02d}e{ep_num:02d}{('-' + variant) if variant else ''}"
                    )
                    saved_ep, _ = self.media_repo.upsert_episode(
                        Episode(
                            series_id=persisted_media.id,
                            season_id=season_map.get((grouping, s_num)),
                            grouping=grouping,
                            season_number=s_num,
                            episode_number=ep_num,
                            episode_label=str(e_raw.get("identity") or ""),
                            variant=variant,
                            source_id=ep_source_id,
                            canonical_url=detail_url,
                            title=e_raw.get("title") or None,
                            synopsis=e_raw.get("description") or e_raw.get("synopsis") or None,
                            runtime_minutes=_parse_runtime_minutes(e_raw.get("runtime")),
                            release_date=e_raw.get("release_date") or e_raw.get("release_date_text") or None,
                            thumbnail_url=e_raw.get("thumbnail_url") or e_raw.get("thumbnail") or None,
                            extraction_status=str(e_raw.get("extraction_status") or "extracted"),
                        )
                    )
                    if detail_url:
                        self.media_repo.upsert_source_record(
                            SourceRecord(
                                media_item_id=persisted_media.id,
                                episode_id=saved_ep.id,
                                provider="khdiamond",
                                source_id=ep_source_id,
                                slug=_slug_from_url(detail_url) or None,
                                page_url=detail_url,
                                content_type=ContentType.TV_SERIES,
                                last_synced_at=now,
                            )
                        )

            raw_hash = hashlib.sha256(
                json.dumps(payload, sort_keys=True, ensure_ascii=False).encode("utf-8")
            ).hexdigest()
            self.media_repo.upsert_source_record(
                SourceRecord(
                    media_item_id=persisted_media.id,
                    provider="khdiamond",
                    source_id=source_id,
                    slug=_slug_from_url(page_url) or None,
                    page_url=page_url,
                    content_type=content_type,
                    raw_hash=raw_hash,
                    last_synced_at=now,
                )
            )

        bundle = MediaService(self.media_repo).get_detail(persisted_media.id)
        assert bundle is not None
        return bundle
