"""Download job, attempt, event, and verified local media-file domain models."""

from __future__ import annotations

from dataclasses import dataclass, field

from khdiamon.core.models.common import (
    ContentType,
    ErrorClass,
    FileVerificationStatus,
    JobStatus,
    new_id,
    utc_now,
)


@dataclass
class DownloadJob:
    """Persistent download job for a Movie, Episode, Special, or OVA."""

    media_item_id: str
    content_type: ContentType
    title: str
    source_url: str
    id: str = field(default_factory=new_id)
    episode_id: str | None = None
    requested_quality: str = "720"
    resolved_quality: str | None = None
    assigned_account_id: str | None = None
    status: JobStatus = JobStatus.QUEUED
    priority: int = 0
    attempt_count: int = 0
    max_attempts: int = 3
    next_retry_at: str | None = None
    progress_percent: float = 0.0
    segments_done: int = 0
    segments_total: int = 0
    bytes_downloaded: int = 0
    estimated_bytes: int | None = None
    target_path: str | None = None
    staging_path: str | None = None
    error_class: ErrorClass | None = None
    last_error: str | None = None
    created_at: str = field(default_factory=utc_now)
    updated_at: str = field(default_factory=utc_now)
    started_at: str | None = None
    completed_at: str | None = None


@dataclass
class DownloadAttempt:
    """Sanitized record of a single execution attempt for a DownloadJob."""

    job_id: str
    attempt_number: int
    id: str = field(default_factory=new_id)
    account_id: str | None = None
    started_at: str = field(default_factory=utc_now)
    finished_at: str | None = None
    outcome: str = "running"  # running | succeeded | failed | cancelled | needs_reauth | unavailable
    error_class: ErrorClass | None = None
    error_message: str | None = None
    bytes_transferred: int = 0


@dataclass
class DownloadEvent:
    """Redacted audit/state-transition event for a DownloadJob."""

    job_id: str
    event_type: str
    id: str = field(default_factory=new_id)
    account_id: str | None = None
    from_status: str | None = None
    to_status: str | None = None
    message: str | None = None
    created_at: str = field(default_factory=utc_now)


@dataclass
class MediaFile:
    """Verified local file record linked to a Movie or Episode."""

    media_item_id: str
    file_path: str
    file_size_bytes: int
    id: str = field(default_factory=new_id)
    episode_id: str | None = None
    job_id: str | None = None
    quality: str | None = None
    container: str | None = None
    video_codec: str | None = None
    audio_codec: str | None = None
    width: int | None = None
    height: int | None = None
    duration_seconds: float | None = None
    sha256: str | None = None
    verification_status: FileVerificationStatus = FileVerificationStatus.UNVERIFIED
    verified_at: str | None = None
    created_at: str = field(default_factory=utc_now)
    updated_at: str = field(default_factory=utc_now)
