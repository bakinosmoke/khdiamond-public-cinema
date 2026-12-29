"""LibraryService — local library path organization, file verification, and disk reconciliation."""

from __future__ import annotations

import hashlib
import shutil
from dataclasses import dataclass
from pathlib import Path

from khdiamon.core.models import (
    ContentType,
    Episode,
    EpisodeGrouping,
    FileVerificationStatus,
    MediaFile,
    MediaItem,
    utc_now,
)
from khdiamon.ffmpeg import ffprobe_meta
from khdiamon.storage.repositories import MediaFileRepository
from khdiamon.util import sanitize


def build_library_path(
    library_root: Path | str,
    media: MediaItem,
    episode: Episode | None = None,
    *,
    extension: str = ".mp4",
) -> Path:
    """Compute a sanitized, deterministic local library path within ``library_root``."""
    root = Path(library_root).expanduser()
    ext = extension if extension.startswith(".") else f".{extension}"
    title_clean = sanitize(media.display_title, max_len=100)

    if media.content_type == ContentType.MOVIE and episode is None:
        folder_name = f"{title_clean} ({media.year})" if media.year else title_clean
        return root / "Movies" / folder_name / f"{folder_name}{ext}"

    series_dir = root / "Series" / title_clean
    if episode is None:
        folder = "Specials" if media.content_type == ContentType.SPECIAL else "OVA"
        return root / folder / f"{title_clean}{ext}"

    ep_title = sanitize(episode.title or episode.episode_label, max_len=80)
    code = episode.identity_code
    if episode.grouping == EpisodeGrouping.SPECIAL:
        return series_dir / "Specials" / f"{title_clean} - {code} - {ep_title}{ext}"
    if episode.grouping == EpisodeGrouping.OVA:
        return series_dir / "OVA" / f"{title_clean} - {code} - {ep_title}{ext}"
    season_dir = f"Season {episode.season_number:02d}"
    return series_dir / season_dir / f"{title_clean} - {code} - {ep_title}{ext}"


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


@dataclass(frozen=True)
class ReconciliationSummary:
    checked: int
    verified: int
    missing: int
    corrupt: int


class LibraryService:
    """Manages local media files, verification (size + SHA-256 + FFprobe), and reconciliation."""

    def __init__(self, file_repo: MediaFileRepository, library_root: Path | str):
        self.file_repo = file_repo
        self.library_root = Path(library_root).expanduser()

    def target_path_for(
        self,
        media: MediaItem,
        episode: Episode | None = None,
        *,
        extension: str = ".mp4",
    ) -> Path:
        return build_library_path(
            self.library_root, media, episode, extension=extension
        )

    def verify_and_register(
        self,
        *,
        media_item_id: str,
        file_path: Path | str,
        episode_id: str | None = None,
        job_id: str | None = None,
        quality: str | None = None,
        duration_seconds: float | None = None,
    ) -> MediaFile:
        """Verify that a real non-empty file exists, compute SHA-256 & optional FFprobe meta, and persist."""
        path = Path(file_path).expanduser().resolve()
        if not path.is_file():
            raise FileNotFoundError(f"media file does not exist: {path}")
        size = path.stat().st_size
        if size <= 0:
            raise ValueError(f"media file is empty: {path}")

        checksum = _sha256_file(path)
        container = path.suffix.lstrip(".").lower() or None
        width: int | None = None
        height: int | None = None
        duration: float | None = (
            float(duration_seconds)
            if (duration_seconds is not None and float(duration_seconds) > 0)
            else None
        )

        if shutil.which("ffprobe"):
            meta = ffprobe_meta(str(path))
            if meta:
                width = meta.get("width") or None
                height = meta.get("height") or None
                dur = meta.get("duration")
                if dur:
                    duration = float(dur)

        now = utc_now()
        record = MediaFile(
            media_item_id=media_item_id,
            episode_id=episode_id,
            job_id=job_id,
            file_path=str(path),
            file_size_bytes=size,
            quality=quality,
            container=container,
            width=width,
            height=height,
            duration_seconds=duration,
            sha256=checksum,
            verification_status=FileVerificationStatus.VERIFIED,
            verified_at=now,
        )
        return self.file_repo.upsert(record)

    def reconcile_disk(self, *, verify_checksums: bool = False) -> ReconciliationSummary:
        """Compare every DB media_file record against actual disk state."""
        files = self.file_repo.list_files(limit=2000)
        verified = missing = corrupt = 0
        for mf in files:
            path = Path(mf.file_path)
            if not path.is_file():
                self.file_repo.update_status(mf.id, FileVerificationStatus.MISSING)
                missing += 1
                continue
            size = path.stat().st_size
            if size <= 0:
                self.file_repo.update_status(mf.id, FileVerificationStatus.CORRUPT)
                corrupt += 1
                continue
            if verify_checksums and mf.sha256:
                if _sha256_file(path) != mf.sha256:
                    self.file_repo.update_status(mf.id, FileVerificationStatus.CORRUPT)
                    corrupt += 1
                    continue
            if mf.verification_status != FileVerificationStatus.VERIFIED:
                self.file_repo.update_status(mf.id, FileVerificationStatus.VERIFIED)
            verified += 1
        return ReconciliationSummary(
            checked=len(files),
            verified=verified,
            missing=missing,
            corrupt=corrupt,
        )

    def list_files(
        self,
        *,
        media_item_id: str | None = None,
        status: FileVerificationStatus | None = None,
    ) -> list[MediaFile]:
        return self.file_repo.list_files(media_item_id=media_item_id, status=status)

    def stats(self) -> dict[str, int]:
        files = self.file_repo.list_files(limit=2000)
        return {
            "total": len(files),
            "verified": sum(
                1 for f in files if f.verification_status == FileVerificationStatus.VERIFIED
            ),
            "missing": sum(
                1 for f in files if f.verification_status == FileVerificationStatus.MISSING
            ),
            "corrupt": sum(
                1 for f in files if f.verification_status == FileVerificationStatus.CORRUPT
            ),
            "total_bytes": sum(
                f.file_size_bytes
                for f in files
                if f.verification_status == FileVerificationStatus.VERIFIED
            ),
        }
