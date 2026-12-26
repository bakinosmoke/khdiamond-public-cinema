"""Shared domain enums, identity helpers, and UTC timestamp utilities."""

from __future__ import annotations

import hashlib
import uuid
from datetime import datetime, timezone
from enum import Enum


def utc_now() -> str:
    """Return a consistent ISO-8601 UTC timestamp with second precision."""
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


def new_id() -> str:
    """Generate an opaque, URL-safe unique identifier."""
    return uuid.uuid4().hex


def hash_identifier(value: str) -> str:
    """Hash a normalized identifier (e.g., email) for privacy-safe unique keys."""
    normalized = (value or "").strip().casefold()
    return hashlib.sha256(normalized.encode("utf-8")).hexdigest()


class ContentType(str, Enum):
    MOVIE = "MOVIE"
    TV_SERIES = "TV_SERIES"
    SPECIAL = "SPECIAL"
    OVA = "OVA"


class EpisodeGrouping(str, Enum):
    SEASON = "SEASON"
    SPECIAL = "SPECIAL"
    OVA = "OVA"


class MediaState(str, Enum):
    DISCOVERED = "discovered"
    IN_ACCOUNT_LIBRARY = "in_account_library"
    ACCESS_CONFIRMED = "access_confirmed"
    DOWNLOAD_READY = "download_ready"
    DOWNLOADED = "downloaded"
    FILE_VERIFIED = "file_verified"


class AccountStatus(str, Enum):
    UNKNOWN = "unknown"
    VALID = "valid"
    INVALID = "invalid"
    NEEDS_REAUTH = "needs_reauth"
    DISABLED = "disabled"


class SessionStatus(str, Enum):
    ACTIVE = "active"
    EXPIRED = "expired"
    REVOKED = "revoked"
    INVALID = "invalid"
    UNKNOWN = "unknown"


class AccessState(str, Enum):
    IN_LIBRARY = "in_library"
    CONFIRMED = "confirmed"
    DENIED = "denied"
    UNAVAILABLE = "unavailable"
    STALE = "stale"
    UNKNOWN = "unknown"


class ScanStatus(str, Enum):
    RUNNING = "running"
    COMPLETE = "complete"
    PARTIAL = "partial"
    CAPPED = "capped"
    INTERRUPTED = "interrupted"
    FAILED = "failed"


class JobStatus(str, Enum):
    DISCOVERED = "discovered"
    PLANNED = "planned"
    QUEUED = "queued"
    WAITING = "waiting"
    DOWNLOADING = "downloading"
    PROCESSING = "processing"
    VERIFYING = "verifying"
    COMPLETED = "completed"
    RETRY_WAIT = "retry_wait"
    PAUSED = "paused"
    CANCELLED = "cancelled"
    FAILED = "failed"
    UNAVAILABLE = "unavailable"
    NEEDS_REAUTH = "needs_reauth"


ACTIVE_JOB_STATUSES = frozenset({
    JobStatus.PLANNED,
    JobStatus.QUEUED,
    JobStatus.WAITING,
    JobStatus.DOWNLOADING,
    JobStatus.PROCESSING,
    JobStatus.VERIFYING,
    JobStatus.RETRY_WAIT,
    JobStatus.PAUSED,
})

IN_FLIGHT_JOB_STATUSES = frozenset({
    JobStatus.DOWNLOADING,
    JobStatus.PROCESSING,
    JobStatus.VERIFYING,
})


class ErrorClass(str, Enum):
    NETWORK = "network"
    TIMEOUT = "timeout"
    RATE_LIMIT = "rate_limit"
    SESSION_EXPIRED = "session_expired"
    ENTITLEMENT_DENIED = "entitlement_denied"
    UNSUPPORTED_MEDIA = "unsupported_media"
    INVALID_RESPONSE = "invalid_response"
    DISK_SPACE = "disk_space"
    VERIFICATION_FAILED = "verification_failed"
    CANCELLED = "cancelled"
    UNKNOWN = "unknown"


class FileVerificationStatus(str, Enum):
    UNVERIFIED = "unverified"
    VERIFIED = "verified"
    MISSING = "missing"
    CORRUPT = "corrupt"
