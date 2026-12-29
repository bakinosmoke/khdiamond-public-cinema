"""DownloadQueueService — persistent SQLite download queue state machine."""

from __future__ import annotations

from collections.abc import Sequence
from datetime import datetime, timedelta, timezone
from pathlib import Path

from khdiamon.core.accounts.service import AccessMappingService
from khdiamon.core.library_files.service import LibraryService
from khdiamon.core.models import (
    ACTIVE_JOB_STATUSES,
    ContentType,
    DownloadAttempt,
    DownloadEvent,
    DownloadJob,
    ErrorClass,
    JobStatus,
    MediaFile,
    utc_now,
)
from khdiamon.core.selection.planner import DownloadPlan
from khdiamon.storage.repositories import DownloadJobRepository

_TRANSIENT_ERRORS = frozenset({
    ErrorClass.NETWORK,
    ErrorClass.TIMEOUT,
    ErrorClass.RATE_LIMIT,
    ErrorClass.INVALID_RESPONSE,
})


class DownloadQueueService:
    """Manages persistent SQLite download jobs, attempts, events, and transitions.

    Invariants:
      * No duplicate active jobs for the same ``(media_item_id, episode_id, quality)``.
      * ``SESSION_EXPIRED`` -> ``NEEDS_REAUTH``; ``ENTITLEMENT_DENIED`` -> ``UNAVAILABLE``.
      * ``COMPLETED`` requires a real, verified local file via ``LibraryService``.
    """

    def __init__(
        self,
        job_repo: DownloadJobRepository,
        library_service: LibraryService,
        access_service: AccessMappingService | None = None,
    ):
        self.job_repo = job_repo
        self.library_service = library_service
        self.access_service = access_service

    def enqueue_item(
        self,
        *,
        media_item_id: str,
        content_type: ContentType,
        title: str,
        source_url: str,
        episode_id: str | None = None,
        requested_quality: str = "720",
        assigned_account_id: str | None = None,
        target_path: str | None = None,
        max_attempts: int = 3,
        priority: int = 0,
    ) -> tuple[DownloadJob, bool]:
        existing = self.job_repo.find_active_duplicate(
            media_item_id,
            episode_id=episode_id,
            requested_quality=requested_quality,
        )
        if existing is not None:
            return existing, False

        job = self.job_repo.create(
            DownloadJob(
                media_item_id=media_item_id,
                episode_id=episode_id,
                content_type=content_type,
                title=title,
                source_url=source_url,
                requested_quality=requested_quality,
                assigned_account_id=assigned_account_id,
                status=JobStatus.QUEUED,
                priority=priority,
                max_attempts=max(1, int(max_attempts)),
                target_path=target_path,
            )
        )
        self.job_repo.record_event(
            DownloadEvent(
                job_id=job.id,
                account_id=assigned_account_id,
                event_type="job_queued",
                from_status=None,
                to_status=JobStatus.QUEUED.value,
                message=f"queued {title} ({requested_quality})",
            )
        )
        return job, True

    def enqueue_plan(
        self, plan: DownloadPlan, *, confirmed_bulk: bool = False
    ) -> tuple[list[DownloadJob], int]:
        """Enqueue only ``ready`` items from a DownloadPlan."""
        if plan.requires_bulk_confirmation and not confirmed_bulk:
            raise ValueError(
                f"bulk plan with {plan.ready_count} ready items requires explicit confirmation"
            )
        created: list[DownloadJob] = []
        skipped_duplicates = 0
        for item in plan.ready_items:
            ep_id = item.target.episode.id if item.target.episode else None
            job, was_created = self.enqueue_item(
                media_item_id=item.target.media.id,
                episode_id=ep_id,
                content_type=item.target.media.content_type,
                title=item.target.target_title,
                source_url=item.target.source_url,
                requested_quality=item.requested_quality,
                assigned_account_id=item.assigned_account_id,
                target_path=item.target_path,
            )
            if was_created:
                created.append(job)
            else:
                skipped_duplicates += 1
        return created, skipped_duplicates

    def recover_on_startup(self) -> list[DownloadJob]:
        return self.job_repo.recover_in_flight()

    def pause_job(self, job_id: str) -> DownloadJob | None:
        job = self.job_repo.get(job_id)
        if job is None or job.status not in ACTIVE_JOB_STATUSES:
            return None
        updated = self.job_repo.update(job_id, status=JobStatus.PAUSED)
        self.job_repo.record_event(
            DownloadEvent(
                job_id=job_id,
                account_id=job.assigned_account_id,
                event_type="job_paused",
                from_status=job.status.value,
                to_status=JobStatus.PAUSED.value,
                message="paused by user",
            )
        )
        return updated

    def resume_job(self, job_id: str) -> DownloadJob | None:
        job = self.job_repo.get(job_id)
        if job is None or job.status not in (
            JobStatus.PAUSED,
            JobStatus.RETRY_WAIT,
            JobStatus.NEEDS_REAUTH,
        ):
            return None
        updated = self.job_repo.update(
            job_id, status=JobStatus.QUEUED, next_retry_at=None, last_error=None
        )
        self.job_repo.record_event(
            DownloadEvent(
                job_id=job_id,
                account_id=job.assigned_account_id,
                event_type="job_resumed",
                from_status=job.status.value,
                to_status=JobStatus.QUEUED.value,
                message="resumed to queue",
            )
        )
        return updated

    def cancel_job(self, job_id: str) -> DownloadJob | None:
        job = self.job_repo.get(job_id)
        if job is None or job.status in (JobStatus.COMPLETED, JobStatus.CANCELLED):
            return None
        updated = self.job_repo.update(
            job_id,
            status=JobStatus.CANCELLED,
            error_class=ErrorClass.CANCELLED,
            last_error="cancelled by user",
        )
        self.job_repo.record_event(
            DownloadEvent(
                job_id=job_id,
                account_id=job.assigned_account_id,
                event_type="job_cancelled",
                from_status=job.status.value,
                to_status=JobStatus.CANCELLED.value,
                message="cancelled by user",
            )
        )
        return updated

    def start_attempt(
        self, job_id: str, *, account_id: str | None = None
    ) -> tuple[DownloadJob, DownloadAttempt]:
        job = self.job_repo.get(job_id)
        if job is None:
            raise KeyError(f"job not found: {job_id}")
        next_attempt = job.attempt_count + 1
        effective_account = account_id or job.assigned_account_id
        now = utc_now()
        updated = self.job_repo.update(
            job_id,
            status=JobStatus.DOWNLOADING,
            attempt_count=next_attempt,
            assigned_account_id=effective_account,
            started_at=job.started_at or now,
            last_error=None,
            error_class=None,
        )
        assert updated is not None
        attempt = self.job_repo.record_attempt(
            DownloadAttempt(
                job_id=job_id,
                attempt_number=next_attempt,
                account_id=effective_account,
                outcome="running",
            )
        )
        self.job_repo.record_event(
            DownloadEvent(
                job_id=job_id,
                account_id=effective_account,
                event_type="attempt_started",
                from_status=job.status.value,
                to_status=JobStatus.DOWNLOADING.value,
                message=f"attempt {next_attempt}/{job.max_attempts}",
            )
        )
        return updated, attempt

    def record_failure(
        self,
        job_id: str,
        *,
        error_class: ErrorClass,
        message: str,
        account_id: str | None = None,
    ) -> DownloadJob:
        """Transition a failed attempt cleanly by error class without infinite retries."""
        job = self.job_repo.get(job_id)
        if job is None:
            raise KeyError(f"job not found: {job_id}")

        effective_account = account_id or job.assigned_account_id
        next_retry_at: str | None = None

        if error_class == ErrorClass.SESSION_EXPIRED:
            next_status = JobStatus.NEEDS_REAUTH
        elif error_class == ErrorClass.ENTITLEMENT_DENIED:
            next_status = JobStatus.UNAVAILABLE
            if self.access_service and effective_account:
                self.access_service.mark_entitlement_denied(
                    effective_account,
                    job.media_item_id,
                    episode_id=job.episode_id,
                    reason=message,
                )
        elif error_class == ErrorClass.UNSUPPORTED_MEDIA:
            next_status = JobStatus.UNAVAILABLE
        elif error_class == ErrorClass.DISK_SPACE:
            next_status = JobStatus.PAUSED
        elif error_class == ErrorClass.CANCELLED:
            next_status = JobStatus.CANCELLED
        elif error_class in _TRANSIENT_ERRORS and job.attempt_count < job.max_attempts:
            next_status = JobStatus.RETRY_WAIT
            backoff_seconds = min(300, 15 * (2 ** max(0, job.attempt_count - 1)))
            next_retry_at = (
                datetime.now(timezone.utc) + timedelta(seconds=backoff_seconds)
            ).replace(microsecond=0).isoformat()
        else:
            next_status = JobStatus.FAILED

        updated = self.job_repo.update(
            job_id,
            status=next_status,
            error_class=error_class,
            last_error=message,
            next_retry_at=next_retry_at,
        )
        assert updated is not None
        attempt_outcome = (
            "cancelled"
            if next_status == JobStatus.CANCELLED
            else "needs_reauth"
            if next_status == JobStatus.NEEDS_REAUTH
            else "unavailable"
            if next_status == JobStatus.UNAVAILABLE
            else "failed"
        )
        self.job_repo.finish_latest_attempt(
            job_id,
            outcome=attempt_outcome,
            error_class=error_class,
            error_message=message,
        )
        self.job_repo.record_event(
            DownloadEvent(
                job_id=job_id,
                account_id=effective_account,
                event_type="attempt_failed",
                from_status=job.status.value,
                to_status=next_status.value,
                message=f"[{error_class.value}] {message}",
            )
        )
        return updated

    def mark_completed(
        self,
        job_id: str,
        *,
        file_path: Path | str,
        resolved_quality: str | None = None,
        duration_seconds: float | None = None,
    ) -> tuple[DownloadJob, MediaFile]:
        """Complete a job ONLY after verifying that a real non-empty local file exists."""
        job = self.job_repo.get(job_id)
        if job is None:
            raise KeyError(f"job not found: {job_id}")

        media_file = self.library_service.verify_and_register(
            media_item_id=job.media_item_id,
            episode_id=job.episode_id,
            job_id=job.id,
            file_path=file_path,
            quality=resolved_quality or job.requested_quality,
            duration_seconds=duration_seconds,
        )
        now = utc_now()
        updated = self.job_repo.update(
            job_id,
            status=JobStatus.COMPLETED,
            resolved_quality=resolved_quality or job.requested_quality,
            target_path=media_file.file_path,
            bytes_downloaded=media_file.file_size_bytes,
            progress_percent=100.0,
            error_class=None,
            last_error=None,
            completed_at=now,
        )
        assert updated is not None
        self.job_repo.finish_latest_attempt(
            job_id,
            outcome="succeeded",
            bytes_transferred=media_file.file_size_bytes,
        )
        self.job_repo.record_event(
            DownloadEvent(
                job_id=job_id,
                account_id=job.assigned_account_id,
                event_type="job_completed",
                from_status=job.status.value,
                to_status=JobStatus.COMPLETED.value,
                message=f"verified file ({media_file.file_size_bytes} bytes)",
            )
        )
        return updated, media_file

    def get_job(self, job_id: str) -> DownloadJob | None:
        return self.job_repo.get(job_id)

    def list_jobs(
        self, *, statuses: Sequence[JobStatus] | None = None, limit: int = 200
    ) -> list[DownloadJob]:
        return self.job_repo.list_jobs(statuses=statuses, limit=limit)

    def list_attempts(self, job_id: str) -> list[DownloadAttempt]:
        return self.job_repo.list_attempts(job_id)

    def list_events(self, job_id: str) -> list[DownloadEvent]:
        return self.job_repo.list_events(job_id)

    def counts(self) -> dict[str, int]:
        return self.job_repo.counts_by_status()
