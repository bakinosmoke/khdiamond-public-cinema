"""SQLite repository for download_jobs, download_attempts, and download_events."""

from __future__ import annotations

from collections.abc import Sequence

from khdiamon.core.models import (
    ACTIVE_JOB_STATUSES,
    IN_FLIGHT_JOB_STATUSES,
    ContentType,
    DownloadAttempt,
    DownloadEvent,
    DownloadJob,
    ErrorClass,
    JobStatus,
    new_id,
    utc_now,
)
from khdiamon.security import safe_error_text
from khdiamon.storage.database import Database


def _row_to_job(row) -> DownloadJob:
    return DownloadJob(
        id=str(row["id"]),
        media_item_id=str(row["media_item_id"]),
        episode_id=row["episode_id"],
        content_type=ContentType(row["content_type"]),
        title=str(row["title"]),
        source_url=str(row["source_url"]),
        requested_quality=str(row["requested_quality"]),
        resolved_quality=row["resolved_quality"],
        assigned_account_id=row["assigned_account_id"],
        status=JobStatus(row["status"]),
        priority=int(row["priority"] or 0),
        attempt_count=int(row["attempt_count"] or 0),
        max_attempts=int(row["max_attempts"] or 3),
        next_retry_at=row["next_retry_at"],
        progress_percent=float(row["progress_percent"] or 0.0),
        segments_done=int(row["segments_done"] or 0),
        segments_total=int(row["segments_total"] or 0),
        bytes_downloaded=int(row["bytes_downloaded"] or 0),
        estimated_bytes=row["estimated_bytes"],
        target_path=row["target_path"],
        staging_path=row["staging_path"],
        error_class=ErrorClass(row["error_class"]) if row["error_class"] else None,
        last_error=row["last_error"],
        created_at=str(row["created_at"]),
        updated_at=str(row["updated_at"]),
        started_at=row["started_at"],
        completed_at=row["completed_at"],
    )


def _row_to_attempt(row) -> DownloadAttempt:
    return DownloadAttempt(
        id=str(row["id"]),
        job_id=str(row["job_id"]),
        attempt_number=int(row["attempt_number"]),
        account_id=row["account_id"],
        started_at=str(row["started_at"]),
        finished_at=row["finished_at"],
        outcome=str(row["outcome"]),
        error_class=ErrorClass(row["error_class"]) if row["error_class"] else None,
        error_message=row["error_message"],
        bytes_transferred=int(row["bytes_transferred"] or 0),
    )


def _row_to_event(row) -> DownloadEvent:
    return DownloadEvent(
        id=str(row["id"]),
        job_id=str(row["job_id"]),
        account_id=row["account_id"],
        event_type=str(row["event_type"]),
        from_status=row["from_status"],
        to_status=row["to_status"],
        message=row["message"],
        created_at=str(row["created_at"]),
    )


class DownloadJobRepository:
    def __init__(self, db: Database):
        self.db = db

    def find_active_duplicate(
        self,
        media_item_id: str,
        *,
        episode_id: str | None = None,
        requested_quality: str = "720",
    ) -> DownloadJob | None:
        placeholders = ",".join("?" for _ in ACTIVE_JOB_STATUSES)
        ep_clause = "episode_id IS NULL" if episode_id is None else "episode_id = ?"
        params: list[object] = [media_item_id]
        if episode_id is not None:
            params.append(episode_id)
        params.append(requested_quality)
        params.extend(s.value for s in ACTIVE_JOB_STATUSES)
        row = self.db.fetchone(
            f"""
            SELECT * FROM download_jobs
            WHERE media_item_id = ? AND {ep_clause} AND requested_quality = ?
              AND status IN ({placeholders})
            ORDER BY created_at DESC LIMIT 1
            """,
            params,
        )
        return _row_to_job(row) if row else None

    def create(self, job: DownloadJob) -> DownloadJob:
        jid = job.id or new_id()
        now = utc_now()
        clean_err = safe_error_text(job.last_error, 300) if job.last_error else None
        with self.db.transaction() as conn:
            conn.execute(
                """
                INSERT INTO download_jobs (
                    id, media_item_id, episode_id, content_type, title, source_url,
                    requested_quality, resolved_quality, assigned_account_id, status,
                    priority, attempt_count, max_attempts, next_retry_at,
                    progress_percent, segments_done, segments_total, bytes_downloaded,
                    estimated_bytes, target_path, staging_path, error_class, last_error,
                    created_at, updated_at, started_at, completed_at
                ) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
                """,
                (
                    jid,
                    job.media_item_id,
                    job.episode_id,
                    job.content_type.value,
                    job.title,
                    job.source_url,
                    job.requested_quality,
                    job.resolved_quality,
                    job.assigned_account_id,
                    job.status.value,
                    job.priority,
                    job.attempt_count,
                    max(1, int(job.max_attempts)),
                    job.next_retry_at,
                    float(job.progress_percent),
                    int(job.segments_done),
                    int(job.segments_total),
                    int(job.bytes_downloaded),
                    job.estimated_bytes,
                    job.target_path,
                    job.staging_path,
                    job.error_class.value if job.error_class else None,
                    clean_err,
                    job.created_at or now,
                    now,
                    job.started_at,
                    job.completed_at,
                ),
            )
            row = conn.execute("SELECT * FROM download_jobs WHERE id = ?", (jid,)).fetchone()
            return _row_to_job(row)

    def get(self, job_id: str) -> DownloadJob | None:
        row = self.db.fetchone("SELECT * FROM download_jobs WHERE id = ?", (job_id,))
        return _row_to_job(row) if row else None

    def list_jobs(
        self,
        *,
        statuses: Sequence[JobStatus] | None = None,
        limit: int = 200,
    ) -> list[DownloadJob]:
        if statuses:
            placeholders = ",".join("?" for _ in statuses)
            rows = self.db.fetchall(
                f"""
                SELECT * FROM download_jobs
                WHERE status IN ({placeholders})
                ORDER BY priority DESC, created_at ASC LIMIT ?
                """,
                [*[s.value for s in statuses], max(1, min(int(limit), 1000))],
            )
        else:
            rows = self.db.fetchall(
                "SELECT * FROM download_jobs ORDER BY priority DESC, created_at DESC LIMIT ?",
                (max(1, min(int(limit), 1000)),),
            )
        return [_row_to_job(r) for r in rows]

    def update(self, job_id: str, **fields) -> DownloadJob | None:
        allowed = {
            "resolved_quality",
            "assigned_account_id",
            "status",
            "priority",
            "attempt_count",
            "next_retry_at",
            "progress_percent",
            "segments_done",
            "segments_total",
            "bytes_downloaded",
            "estimated_bytes",
            "target_path",
            "staging_path",
            "error_class",
            "last_error",
            "started_at",
            "completed_at",
        }
        unknown = set(fields) - allowed
        if unknown:
            raise ValueError(f"unsupported job update fields: {sorted(unknown)}")
        if not fields:
            return self.get(job_id)

        sets: list[str] = []
        params: list[object] = []
        for k, v in fields.items():
            if k == "status" and isinstance(v, JobStatus) or k == "error_class" and isinstance(v, ErrorClass):
                v = v.value
            elif k == "last_error" and v is not None:
                v = safe_error_text(v, 300)
            sets.append(f"{k} = ?")
            params.append(v)
        sets.append("updated_at = ?")
        params.append(utc_now())
        params.append(job_id)

        with self.db.transaction() as conn:
            cur = conn.execute(
                f"UPDATE download_jobs SET {', '.join(sets)} WHERE id = ?",
                params,
            )
            if cur.rowcount == 0:
                return None
            row = conn.execute("SELECT * FROM download_jobs WHERE id = ?", (job_id,)).fetchone()
            return _row_to_job(row)

    def active_count_by_account(self) -> dict[str, int]:
        placeholders = ",".join("?" for _ in IN_FLIGHT_JOB_STATUSES)
        rows = self.db.fetchall(
            f"""
            SELECT assigned_account_id, COUNT(*) AS cnt
            FROM download_jobs
            WHERE assigned_account_id IS NOT NULL AND status IN ({placeholders})
            GROUP BY assigned_account_id
            """,
            [s.value for s in IN_FLIGHT_JOB_STATUSES],
        )
        return {str(r["assigned_account_id"]): int(r["cnt"]) for r in rows}

    def counts_by_status(self) -> dict[str, int]:
        counts = {s.value: 0 for s in JobStatus}
        for row in self.db.fetchall(
            "SELECT status, COUNT(*) AS cnt FROM download_jobs GROUP BY status"
        ):
            counts[str(row["status"])] = int(row["cnt"])
        counts["total"] = sum(counts.values())
        return counts

    def recover_in_flight(self) -> list[DownloadJob]:
        """Reset interrupted in-flight jobs back to QUEUED on startup."""
        placeholders = ",".join("?" for _ in IN_FLIGHT_JOB_STATUSES)
        now = utc_now()
        recovered: list[DownloadJob] = []
        with self.db.transaction() as conn:
            rows = conn.execute(
                f"SELECT * FROM download_jobs WHERE status IN ({placeholders})",
                [s.value for s in IN_FLIGHT_JOB_STATUSES],
            ).fetchall()
            for r in rows:
                jid = str(r["id"])
                prev = str(r["status"])
                conn.execute(
                    """
                    UPDATE download_jobs SET
                        status = ?, last_error = 'interrupted on restart; queued for resume',
                        updated_at = ?
                    WHERE id = ?
                    """,
                    (JobStatus.QUEUED.value, now, jid),
                )
                conn.execute(
                    """
                    INSERT INTO download_events (
                        id, job_id, account_id, event_type, from_status, to_status, message, created_at
                    ) VALUES (?, ?, ?, 'crash_recovery', ?, ?, 'recovered interrupted job on startup', ?)
                    """,
                    (new_id(), jid, r["assigned_account_id"], prev, JobStatus.QUEUED.value, now),
                )
                updated = conn.execute(
                    "SELECT * FROM download_jobs WHERE id = ?", (jid,)
                ).fetchone()
                recovered.append(_row_to_job(updated))
        return recovered

    # ---- attempts & events -----------------------------------------------

    def record_attempt(self, attempt: DownloadAttempt) -> DownloadAttempt:
        aid = attempt.id or new_id()
        clean_err = (
            safe_error_text(attempt.error_message, 300)
            if attempt.error_message
            else None
        )
        with self.db.transaction() as conn:
            conn.execute(
                """
                INSERT INTO download_attempts (
                    id, job_id, attempt_number, account_id, started_at,
                    finished_at, outcome, error_class, error_message, bytes_transferred
                ) VALUES (?,?,?,?,?,?,?,?,?,?)
                """,
                (
                    aid,
                    attempt.job_id,
                    attempt.attempt_number,
                    attempt.account_id,
                    attempt.started_at or utc_now(),
                    attempt.finished_at,
                    attempt.outcome,
                    attempt.error_class.value if attempt.error_class else None,
                    clean_err,
                    int(attempt.bytes_transferred),
                ),
            )
            row = conn.execute(
                "SELECT * FROM download_attempts WHERE id = ?", (aid,)
            ).fetchone()
            return _row_to_attempt(row)

    def list_attempts(self, job_id: str) -> list[DownloadAttempt]:
        rows = self.db.fetchall(
            "SELECT * FROM download_attempts WHERE job_id = ? ORDER BY attempt_number ASC",
            (job_id,),
        )
        return [_row_to_attempt(r) for r in rows]

    def finish_latest_attempt(
        self,
        job_id: str,
        *,
        outcome: str,
        error_class: ErrorClass | None = None,
        error_message: str | None = None,
        bytes_transferred: int | None = None,
    ) -> DownloadAttempt | None:
        """Finalize the most recent running attempt for ``job_id``."""
        now = utc_now()
        clean_err = safe_error_text(error_message, 300) if error_message else None
        with self.db.transaction() as conn:
            row = conn.execute(
                """
                SELECT id FROM download_attempts
                WHERE job_id = ? AND finished_at IS NULL
                ORDER BY attempt_number DESC
                LIMIT 1
                """,
                (job_id,),
            ).fetchone()
            if row is None:
                return None
            aid = str(row["id"])
            if bytes_transferred is not None:
                conn.execute(
                    """
                    UPDATE download_attempts SET
                        finished_at = ?, outcome = ?, error_class = ?,
                        error_message = ?, bytes_transferred = ?
                    WHERE id = ?
                    """,
                    (
                        now,
                        outcome,
                        error_class.value if error_class else None,
                        clean_err,
                        int(bytes_transferred),
                        aid,
                    ),
                )
            else:
                conn.execute(
                    """
                    UPDATE download_attempts SET
                        finished_at = ?, outcome = ?, error_class = ?,
                        error_message = ?
                    WHERE id = ?
                    """,
                    (
                        now,
                        outcome,
                        error_class.value if error_class else None,
                        clean_err,
                        aid,
                    ),
                )
            updated = conn.execute(
                "SELECT * FROM download_attempts WHERE id = ?", (aid,)
            ).fetchone()
            return _row_to_attempt(updated) if updated else None

    def record_event(self, event: DownloadEvent) -> DownloadEvent:
        eid = event.id or new_id()
        clean_msg = safe_error_text(event.message, 300) if event.message else None
        with self.db.transaction() as conn:
            conn.execute(
                """
                INSERT INTO download_events (
                    id, job_id, account_id, event_type, from_status, to_status, message, created_at
                ) VALUES (?,?,?,?,?,?,?,?)
                """,
                (
                    eid,
                    event.job_id,
                    event.account_id,
                    event.event_type,
                    event.from_status,
                    event.to_status,
                    clean_msg,
                    event.created_at or utc_now(),
                ),
            )
            row = conn.execute(
                "SELECT * FROM download_events WHERE id = ?", (eid,)
            ).fetchone()
            return _row_to_event(row)

    def list_events(self, job_id: str, limit: int = 100) -> list[DownloadEvent]:
        rows = self.db.fetchall(
            "SELECT * FROM download_events WHERE job_id = ? ORDER BY created_at ASC LIMIT ?",
            (job_id, max(1, min(int(limit), 500))),
        )
        return [_row_to_event(r) for r in rows]
