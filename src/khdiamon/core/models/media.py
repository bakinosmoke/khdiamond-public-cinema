"""Canonical media, metadata, and catalog-scan domain models."""

from __future__ import annotations

from dataclasses import dataclass, field

from khdiamon.core.models.common import (
    ContentType,
    EpisodeGrouping,
    MediaState,
    ScanStatus,
    new_id,
    utc_now,
)


@dataclass
class MediaItem:
    """Canonical media identity. Movies, TV Series, Specials, and OVAs stay distinct."""

    content_type: ContentType
    source_site: str = "khdiamond.net"
    source_id: str = ""
    canonical_url: str = ""
    id: str = field(default_factory=new_id)
    title_khmer: str | None = None
    title_english: str | None = None
    title_original: str | None = None
    synopsis_khmer: str | None = None
    synopsis_english: str | None = None
    release_date: str | None = None
    year: int | None = None
    age_rating: str | None = None
    khdiamond_rating: float | None = None
    khdiamond_votes: int | None = None
    imdb_rating: float | None = None
    imdb_votes: int | None = None
    tmdb_rating: float | None = None
    tmdb_votes: int | None = None
    countries: tuple[str, ...] = ()
    availability_state: MediaState = MediaState.DISCOVERED
    metadata_synced_at: str | None = None
    created_at: str = field(default_factory=utc_now)
    updated_at: str = field(default_factory=utc_now)

    @property
    def display_title(self) -> str:
        return (
            self.title_khmer
            or self.title_english
            or self.title_original
            or self.source_id
            or self.id
        )


@dataclass
class Movie:
    """Movie aggregate combining canonical MediaItem with movie-specific details."""

    media: MediaItem
    runtime_minutes: int | None = None
    tagline: str | None = None

    def __post_init__(self) -> None:
        if self.media.content_type != ContentType.MOVIE:
            raise ValueError(
                f"Movie requires ContentType.MOVIE, got {self.media.content_type}"
            )

    @property
    def id(self) -> str:
        return self.media.id

    @property
    def source_id(self) -> str:
        return self.media.source_id

    @property
    def canonical_url(self) -> str:
        return self.media.canonical_url

    @property
    def display_title(self) -> str:
        return self.media.display_title

    @classmethod
    def from_catalog_movie(cls, legacy_movie) -> Movie:
        """Reconcile a legacy ``khdiamon.catalog.Movie`` into a vNext Movie."""
        year_val: int | None = None
        raw_year = getattr(legacy_movie, "year", None)
        if raw_year is not None and str(raw_year).isdigit():
            year_val = int(str(raw_year))
        media = MediaItem(
            content_type=ContentType.MOVIE,
            source_site="khdiamond.net",
            source_id=str(getattr(legacy_movie, "slug", "") or ""),
            canonical_url=str(getattr(legacy_movie, "url", "") or ""),
            title_khmer=str(getattr(legacy_movie, "title", "") or "") or None,
            year=year_val,
            availability_state=MediaState.DISCOVERED,
        )
        return cls(media=media)


@dataclass
class TVSeries:
    """TV Series / Anime series aggregate."""

    media: MediaItem
    first_air_date: str | None = None
    last_air_date: str | None = None
    series_status: str | None = None
    season_count: int = 0
    episode_count: int = 0

    def __post_init__(self) -> None:
        if self.media.content_type != ContentType.TV_SERIES:
            raise ValueError(
                f"TVSeries requires ContentType.TV_SERIES, got {self.media.content_type}"
            )

    @property
    def id(self) -> str:
        return self.media.id

    @property
    def source_id(self) -> str:
        return self.media.source_id

    @property
    def canonical_url(self) -> str:
        return self.media.canonical_url

    @property
    def display_title(self) -> str:
        return self.media.display_title


@dataclass
class Season:
    """A season or special/OVA grouping belonging to a TVSeries."""

    series_id: str
    season_number: int
    id: str = field(default_factory=new_id)
    grouping: EpisodeGrouping = EpisodeGrouping.SEASON
    title: str | None = None
    episode_count: int = 0
    air_date: str | None = None
    poster_url: str | None = None
    created_at: str = field(default_factory=utc_now)
    updated_at: str = field(default_factory=utc_now)


@dataclass
class Episode:
    """An individual episode record. Variants such as 'A' and 'B' remain separate."""

    series_id: str
    season_number: int
    episode_number: int
    id: str = field(default_factory=new_id)
    season_id: str | None = None
    grouping: EpisodeGrouping = EpisodeGrouping.SEASON
    episode_label: str = ""
    variant: str = ""
    source_id: str = ""
    canonical_url: str | None = None
    title: str | None = None
    synopsis: str | None = None
    runtime_minutes: int | None = None
    release_date: str | None = None
    thumbnail_url: str | None = None
    extraction_status: str = "extracted"
    availability_state: MediaState = MediaState.DISCOVERED
    created_at: str = field(default_factory=utc_now)
    updated_at: str = field(default_factory=utc_now)

    def __post_init__(self) -> None:
        self.variant = (self.variant or "").strip().upper()
        if not self.episode_label:
            self.episode_label = self.identity_code

    @property
    def identity_code(self) -> str:
        suffix = f"-{self.variant}" if self.variant else ""
        if self.grouping == EpisodeGrouping.SPECIAL:
            return f"SP{self.episode_number:02d}{suffix}"
        if self.grouping == EpisodeGrouping.OVA:
            return f"OVA{self.episode_number:02d}{suffix}"
        return f"S{self.season_number:02d}E{self.episode_number:02d}{suffix}"


@dataclass
class Special:
    """Special entry linked to a series or standalone special item."""

    title: str | None
    episode_number: int = 1
    series_id: str | None = None
    season_id: str | None = None
    id: str = field(default_factory=new_id)
    variant: str = ""
    source_id: str = ""
    canonical_url: str | None = None
    synopsis: str | None = None
    runtime_minutes: int | None = None
    release_date: str | None = None
    thumbnail_url: str | None = None
    extraction_status: str = "extracted"
    availability_state: MediaState = MediaState.DISCOVERED
    created_at: str = field(default_factory=utc_now)
    updated_at: str = field(default_factory=utc_now)

    def to_episode(self) -> Episode:
        if not self.series_id:
            raise ValueError("Special requires series_id to convert to an Episode")
        return Episode(
            id=self.id,
            series_id=self.series_id,
            season_id=self.season_id,
            season_number=0,
            episode_number=self.episode_number,
            grouping=EpisodeGrouping.SPECIAL,
            variant=self.variant,
            source_id=self.source_id,
            canonical_url=self.canonical_url,
            title=self.title,
            synopsis=self.synopsis,
            runtime_minutes=self.runtime_minutes,
            release_date=self.release_date,
            thumbnail_url=self.thumbnail_url,
            extraction_status=self.extraction_status,
            availability_state=self.availability_state,
            created_at=self.created_at,
            updated_at=self.updated_at,
        )

    def to_media_item(self) -> MediaItem:
        return MediaItem(
            id=self.id,
            content_type=ContentType.SPECIAL,
            source_id=self.source_id,
            canonical_url=self.canonical_url or "",
            title_khmer=self.title,
            synopsis_khmer=self.synopsis,
            release_date=self.release_date,
            availability_state=self.availability_state,
            created_at=self.created_at,
            updated_at=self.updated_at,
        )


@dataclass
class OVA:
    """OVA entry linked to a series or standalone OVA item."""

    title: str | None
    episode_number: int = 1
    series_id: str | None = None
    season_id: str | None = None
    id: str = field(default_factory=new_id)
    variant: str = ""
    source_id: str = ""
    canonical_url: str | None = None
    synopsis: str | None = None
    runtime_minutes: int | None = None
    release_date: str | None = None
    thumbnail_url: str | None = None
    extraction_status: str = "extracted"
    availability_state: MediaState = MediaState.DISCOVERED
    created_at: str = field(default_factory=utc_now)
    updated_at: str = field(default_factory=utc_now)

    def to_episode(self) -> Episode:
        if not self.series_id:
            raise ValueError("OVA requires series_id to convert to an Episode")
        return Episode(
            id=self.id,
            series_id=self.series_id,
            season_id=self.season_id,
            season_number=0,
            episode_number=self.episode_number,
            grouping=EpisodeGrouping.OVA,
            variant=self.variant,
            source_id=self.source_id,
            canonical_url=self.canonical_url,
            title=self.title,
            synopsis=self.synopsis,
            runtime_minutes=self.runtime_minutes,
            release_date=self.release_date,
            thumbnail_url=self.thumbnail_url,
            extraction_status=self.extraction_status,
            availability_state=self.availability_state,
            created_at=self.created_at,
            updated_at=self.updated_at,
        )

    def to_media_item(self) -> MediaItem:
        return MediaItem(
            id=self.id,
            content_type=ContentType.OVA,
            source_id=self.source_id,
            canonical_url=self.canonical_url or "",
            title_khmer=self.title,
            synopsis_khmer=self.synopsis,
            release_date=self.release_date,
            availability_state=self.availability_state,
            created_at=self.created_at,
            updated_at=self.updated_at,
        )


@dataclass
class Artwork:
    """Poster, backdrop, gallery image, or episode thumbnail metadata."""

    media_item_id: str
    kind: str  # poster | backdrop | gallery | thumbnail
    remote_url: str
    id: str = field(default_factory=new_id)
    episode_id: str | None = None
    local_path: str | None = None
    alt_text: str | None = None
    width: int | None = None
    height: int | None = None
    created_at: str = field(default_factory=utc_now)


@dataclass
class Person:
    """Cast or crew member linked to a media item."""

    name: str
    role: str = "cast"  # director | cast | crew
    id: str = field(default_factory=new_id)
    media_item_id: str | None = None
    character_name: str | None = None
    profile_url: str | None = None


@dataclass
class Genre:
    """Normalized genre entity."""

    name: str
    slug: str = ""
    id: str = field(default_factory=new_id)

    def __post_init__(self) -> None:
        if not self.slug:
            self.slug = "-".join(self.name.strip().casefold().split())


@dataclass
class SourceRecord:
    """Provider provenance record linking a site URL/source ID to a canonical entity."""

    provider: str
    source_id: str
    page_url: str
    content_type: ContentType
    id: str = field(default_factory=new_id)
    media_item_id: str | None = None
    episode_id: str | None = None
    slug: str | None = None
    extraction_status: str = "ok"
    raw_hash: str | None = None
    last_seen_at: str = field(default_factory=utc_now)
    last_synced_at: str | None = None


@dataclass
class CatalogScan:
    """Persistent checkpoint and outcome of a public or account-library catalog scan."""

    provider: str = "khdiamond"
    scan_scope: str = "public_movies"  # public_movies | public_tvshows | account_library
    id: str = field(default_factory=new_id)
    account_id: str | None = None
    status: ScanStatus = ScanStatus.RUNNING
    started_at: str = field(default_factory=utc_now)
    finished_at: str | None = None
    current_page: int = 0
    total_pages: int | None = None
    next_cursor_url: str | None = None
    items_discovered: int = 0
    items_new: int = 0
    items_updated: int = 0
    error_summary: str | None = None
