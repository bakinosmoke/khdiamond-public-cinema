"""SelectionService — smart media/episode filtering and range selection."""

from __future__ import annotations

import re
from collections.abc import Sequence
from dataclasses import dataclass

from khdiamon.core.models import (
    ContentType,
    Episode,
    EpisodeGrouping,
    JobStatus,
    MediaItem,
)
from khdiamon.storage.repositories import (
    AccountRepository,
    DownloadJobRepository,
    MediaFileRepository,
    MediaRepository,
)

_EP_TOKEN_RE = re.compile(r"^S(\d+)E(\d+)$", re.IGNORECASE)


@dataclass(frozen=True)
class SelectionTarget:
    """One concrete downloadable target selected by the user."""

    media: MediaItem
    episode: Episode | None = None

    @property
    def target_title(self) -> str:
        if self.episode is not None:
            ep_title = self.episode.title or self.episode.episode_label
            return f"{self.media.display_title} - {self.episode.identity_code} - {ep_title}"
        return self.media.display_title

    @property
    def source_url(self) -> str:
        if self.episode is not None and self.episode.canonical_url:
            return self.episode.canonical_url
        return self.media.canonical_url


def parse_episode_range(spec: str) -> tuple[tuple[int, int], tuple[int, int]]:
    """Parse ``S01E01-S01E12`` (or single ``S01E05``) into inclusive ``((s1, e1), (s2, e2))``."""
    cleaned = (spec or "").strip()
    if not cleaned:
        raise ValueError("episode range cannot be empty")
    if "-" in cleaned:
        left, right = cleaned.split("-", 1)
    else:
        left = right = cleaned
    m1 = _EP_TOKEN_RE.match(left.strip())
    m2 = _EP_TOKEN_RE.match(right.strip())
    if not m1 or not m2:
        raise ValueError(f"invalid episode range (expected S01E01-S01E12): {spec}")
    start = (int(m1.group(1)), int(m1.group(2)))
    end = (int(m2.group(1)), int(m2.group(2)))
    if start > end:
        raise ValueError(f"episode range start {start} exceeds end {end}")
    return start, end


class SelectionService:
    """Resolves user selection criteria into concrete Movie/Episode SelectionTargets."""

    def __init__(
        self,
        media_repo: MediaRepository,
        account_repo: AccountRepository,
        file_repo: MediaFileRepository,
        job_repo: DownloadJobRepository,
    ):
        self.media_repo = media_repo
        self.account_repo = account_repo
        self.file_repo = file_repo
        self.job_repo = job_repo

    def select_movies(
        self,
        *,
        query: str | None = None,
        year: int | None = None,
        genre_slug: str | None = None,
        since: str | None = None,
        confirmed_only: bool = False,
        not_downloaded_only: bool = False,
        limit: int = 500,
    ) -> list[SelectionTarget]:
        items = self.media_repo.list_media_items(
            content_type=ContentType.MOVIE,
            query=query,
            year=year,
            genre_slug=genre_slug,
            since=since,
            limit=limit,
        )
        targets: list[SelectionTarget] = []
        for item in items:
            if confirmed_only:
                if not self.account_repo.list_access_for_target(
                    item.id, episode_id=None, only_confirmed=True
                ):
                    continue
            if not_downloaded_only:
                if self.file_repo.find_verified(item.id, episode_id=None) is not None:
                    continue
            targets.append(SelectionTarget(media=item))
        return targets

    def select_series_episodes(
        self,
        series_identifier: str,
        *,
        season_number: int | None = None,
        episode_ids: Sequence[str] | None = None,
        episode_range: str | None = None,
        grouping: EpisodeGrouping | None = None,
        missing_only: bool = False,
        since: str | None = None,
        confirmed_only: bool = False,
    ) -> list[SelectionTarget]:
        media = self.media_repo.get_media_item(series_identifier)
        if media is None or media.content_type != ContentType.TV_SERIES:
            return []

        episodes = self.media_repo.list_episodes(
            media.id, season_number=season_number, grouping=grouping
        )
        wanted_ids = set(episode_ids) if episode_ids is not None else None
        ep_bounds = parse_episode_range(episode_range) if episode_range else None

        targets: list[SelectionTarget] = []
        for ep in episodes:
            if wanted_ids is not None and ep.id not in wanted_ids:
                continue
            if ep_bounds is not None:
                if ep.grouping != EpisodeGrouping.SEASON:
                    continue
                pos = (ep.season_number, ep.episode_number)
                if not (ep_bounds[0] <= pos <= ep_bounds[1]):
                    continue
            if since and ep.created_at < since:
                continue
            if missing_only:
                if self.file_repo.find_verified(media.id, episode_id=ep.id) is not None:
                    continue
            if confirmed_only:
                if not self.account_repo.list_access_for_target(
                    media.id, episode_id=ep.id, only_confirmed=True
                ):
                    continue
            targets.append(SelectionTarget(media=media, episode=ep))
        return targets

    def select_failed_jobs(self) -> list[SelectionTarget]:
        failed_jobs = self.job_repo.list_jobs(statuses=[JobStatus.FAILED])
        targets: list[SelectionTarget] = []
        seen = set()
        for job in failed_jobs:
            key = (job.media_item_id, job.episode_id)
            if key in seen:
                continue
            seen.add(key)
            media = self.media_repo.get_media_item(job.media_item_id)
            if media is None:
                continue
            episode = (
                self.media_repo.get_episode(job.episode_id)
                if job.episode_id
                else None
            )
            targets.append(SelectionTarget(media=media, episode=episode))
        return targets
