"""DownloadWorker — executes persistent SQLite download jobs through the real transfer engine.

This is the missing link between the persisted :class:`DownloadQueueService`
state machine and the preserved 0.2.0 transfer primitives
(:func:`khdiamon.network.resolve_episode` and :func:`khdiamon.download.download_episode`).

It is a thin orchestrator, not a second downloader:

    QUEUED job
        -> resolve player/embed/HLS playlist (authenticated, reusable session)
        -> bounded segment download + SHA-256 verified resume + concat
        -> verify non-empty file + register SHA-256 in SQLite (mark_completed)
        or classify the failure (auth/entitlement/unsupported/transient) and
        transition the job without retrying auth/entitlement errors endlessly.

No secrets are logged; error strings are scrubbed by the repositories.
"""

from __future__ import annotations

import logging
import shutil
import threading
import time
from dataclasses import dataclass
from pathlib import Path

from khdiamon.core.models import (
    Account,
    AccountStatus,
    ErrorClass,
    JobStatus,
    utc_now,
)
from khdiamon.download import (
    DownloadCancelled,
    IncompleteDownloadError,
    download_episode,
)
from khdiamon.network import (
    BASE_URL,
    UA,
    AuthenticationError,
    EntitlementDeniedError,
    UnsupportedPlaylistError,
    resolve_episode,
)

logger = logging.getLogger("khdiamon.core.downloader.worker")


@dataclass
class WorkerConfig:
    """Transfer tunables for the download worker."""

    parallel: int = 8
    retries: int = 4
    timeout: int = 60
    use_ffmpeg_concat: bool = True
    keep_segments: bool = False
    min_free_mb: int = 100
    concurrency: int = 1


class DownloadWorker:
    """Processes QUEUED download jobs sequentially (or with bounded concurrency)."""

    def __init__(
        self,
        queue,
        account_repo,
        media_repo,
        library,
        session_pool,
        *,
        vault=None,
        config: WorkerConfig | None = None,
        cancel_event: threading.Event | None = None,
    ):
        self.queue = queue
        self.account_repo = account_repo
        self.media_repo = media_repo
        self.library = library
        self.session_pool = session_pool
        self.vault = vault
        self.config = config or WorkerConfig()
        self._cancel_event = cancel_event or threading.Event()
        self._running = False
        self._active_job_id: str | None = None
        self._lock = threading.RLock()
        self._claim_lock = threading.Lock()
        self._thread: threading.Thread | None = None

    # ---- lifecycle --------------------------------------------------------
    @property
    def is_running(self) -> bool:
        with self._lock:
            return self._running

    @property
    def active_job_id(self) -> str | None:
        with self._lock:
            return self._active_job_id

    def request_stop(self) -> None:
        self._cancel_event.set()

    def start(self, *, once: bool = False) -> bool:
        """Start a background run; returns False if a run is already active."""
        with self._lock:
            if self._running:
                return False
            self._running = True
            self._cancel_event.clear()
        self._thread = threading.Thread(
            target=self._run_thread, args=(once,), daemon=True, name="khd-download-worker"
        )
        self._thread.start()
        return True

    def _run_thread(self, once: bool) -> None:
        try:
            self.run(once=once)
        except Exception:
            logger.exception("download worker run failed")
        finally:
            with self._lock:
                self._running = False
                self._active_job_id = None

    # ---- promotion & claim ------------------------------------------------
    def _promote_due_retries(self) -> int:
        due = self.queue.job_repo.list_jobs(statuses=[JobStatus.RETRY_WAIT])
        now = utc_now()
        promoted = 0
        for job in due:
            if job.next_retry_at and job.next_retry_at <= now:
                self.queue.job_repo.update(
                    job.id, status=JobStatus.QUEUED, next_retry_at=None
                )
                promoted += 1
        return promoted

    def _next_queued_job(self):
        jobs = self.queue.job_repo.list_jobs(statuses=[JobStatus.QUEUED], limit=50)
        jobs.sort(key=lambda j: (-(j.priority or 0), j.created_at))
        return jobs[0] if jobs else None

    # ---- run loop ---------------------------------------------------------
    def run(self, *, once: bool = False) -> int:
        """Process queued jobs. Returns the number of jobs attempted this run."""
        processed = 0
        while not self._cancel_event.is_set():
            self._promote_due_retries()
            job = None
            with self._claim_lock:
                job = self._next_queued_job()
                if job is not None:
                    # Optimistically claim by transitioning to DOWNLOADING via
                    # start_attempt; a second worker can't pick it again.
                    try:
                        self.queue.start_attempt(job.id)
                    except KeyError:
                        job = None
            if job is None:
                break
            with self._lock:
                self._active_job_id = job.id
            try:
                self._process_job(job.id)
                processed += 1
            finally:
                with self._lock:
                    self._active_job_id = None
            if once:
                break
        return processed

    # ---- single job -------------------------------------------------------
    def _process_job(self, job_id: str) -> None:
        job = self.queue.job_repo.get(job_id)
        if job is None:
            return
        account_id = job.assigned_account_id
        if not account_id:
            self.queue.record_failure(
                job_id,
                error_class=ErrorClass.ENTITLEMENT_DENIED,
                message="no authorized account was assigned to this job",
            )
            return

        account = self.account_repo.get(account_id)
        if account is None:
            self.queue.record_failure(
                job_id,
                error_class=ErrorClass.ENTITLEMENT_DENIED,
                message="assigned account no longer exists",
            )
            return

        # Re-check account health and re-select eligibility conservatively.
        if not account.enabled or not account.authorized:
            self.queue.record_failure(
                job_id,
                error_class=ErrorClass.ENTITLEMENT_DENIED,
                message="assigned account is disabled or not authorized",
                account_id=account_id,
            )
            return

        try:
            episode, active_account = self._resolve_with_fallback(job, account)
            if episode is None:
                raise _ResolveError("could not resolve a playable source")
            account = active_account
            account_id = active_account.id
            if job.assigned_account_id != account_id:
                self.queue.job_repo.update(job_id, assigned_account_id=account_id)
            dest = self._target_path(job)
            self._ensure_disk_space(dest.parent)
            self._download(job, episode, dest, account)
            self.queue.mark_completed(
                job_id,
                file_path=dest,
                resolved_quality=episode.get("quality"),
                duration_seconds=episode.get("duration_seconds"),
            )
            self.account_repo.record_auth_result(account_id, status=AccountStatus.VALID)
        except AuthenticationError as exc:
            self.session_pool.invalidate(account_id)
            self.account_repo.record_auth_result(
                account_id, status=AccountStatus.NEEDS_REAUTH, error=str(exc)
            )
            self.queue.record_failure(
                job_id,
                error_class=ErrorClass.SESSION_EXPIRED,
                message=str(exc),
                account_id=account_id,
            )
        except EntitlementDeniedError as exc:
            self.queue.record_failure(
                job_id,
                error_class=ErrorClass.ENTITLEMENT_DENIED,
                message=str(exc),
                account_id=account_id,
            )
        except UnsupportedPlaylistError as exc:
            self.queue.record_failure(
                job_id,
                error_class=ErrorClass.UNSUPPORTED_MEDIA,
                message=str(exc),
                account_id=account_id,
            )
        except _DiskSpaceError as exc:
            self.queue.record_failure(
                job_id,
                error_class=ErrorClass.DISK_SPACE,
                message=str(exc),
                account_id=account_id,
            )
        except DownloadCancelled as exc:
            current = self.queue.job_repo.get(job_id)
            if current is not None and current.status == JobStatus.PAUSED:
                self.queue.job_repo.finish_latest_attempt(
                    job_id, outcome="cancelled", error_message="paused by user"
                )
            else:
                self.queue.record_failure(
                    job_id,
                    error_class=ErrorClass.CANCELLED,
                    message=str(exc) or "cancelled",
                    account_id=account_id,
                )
        except IncompleteDownloadError as exc:
            self.queue.record_failure(
                job_id,
                error_class=ErrorClass.NETWORK,
                message=str(exc),
                account_id=account_id,
            )
        except _ResolveError as exc:
            # Conservative classification: a resolver that returns no playable
            # source is treated as a transient invalid response (bounded retry).
            self.queue.record_failure(
                job_id,
                error_class=ErrorClass.INVALID_RESPONSE,
                message=str(exc),
                account_id=account_id,
            )
        except Exception as exc:  # noqa: BLE001 — classify unknown as transient NETWORK
            logger.warning("job %s failed unexpectedly: %s", job_id[:8], type(exc).__name__)
            self.queue.record_failure(
                job_id,
                error_class=ErrorClass.NETWORK,
                message=str(exc),
                account_id=account_id,
            )

    def _resolve_with_fallback(self, job, primary_account: Account):
        """Resolve playable source on assigned account, rotating across healthy pool accounts
        if the initial account lacks entitlement or its session expired."""
        media = self.media_repo.get_media_item(job.media_item_id)
        is_sf_job = (
            "sabayflix" in str(getattr(media, "source_site", "") or "").lower()
            or "sabayflix.net" in str(job.source_url or "").lower()
        )
        want_provider = "sabayflix" if is_sf_job else "khdiamond"

        def _matches_provider(acc: Account) -> bool:
            p = (getattr(acc, "provider", "khdiamond") or "khdiamond").lower()
            return (p == "sabayflix") if want_provider == "sabayflix" else (p != "sabayflix")

        candidates: list[Account] = []
        seen: set[str] = set()
        if _matches_provider(primary_account):
            candidates.append(primary_account)
            seen.add(primary_account.id)

        access_svc = getattr(self.queue, "access_service", None)
        if access_svc is not None:
            for mapping in access_svc.eligible_mappings(
                job.media_item_id, episode_id=job.episode_id
            ):
                if mapping.account_id not in seen:
                    acc = self.account_repo.get(mapping.account_id)
                    if (
                        acc is not None
                        and acc.enabled
                        and acc.authorized
                        and _matches_provider(acc)
                    ):
                        candidates.append(acc)
                        seen.add(acc.id)

        for acc in self.account_repo.list_accounts(only_enabled=True):
            if acc.id not in seen and acc.authorized and _matches_provider(acc):
                st = getattr(acc.status, "value", str(acc.status))
                if st not in (
                    AccountStatus.DISABLED.value,
                    AccountStatus.INVALID.value,
                    AccountStatus.NEEDS_REAUTH.value,
                ):
                    candidates.append(acc)
                    seen.add(acc.id)

        last_auth_exc: AuthenticationError | None = None
        last_ent_exc: EntitlementDeniedError | None = None

        for idx, cand in enumerate(candidates):
            try:
                if is_sf_job:
                    ep = self._resolve_sabayflix(job, cand, media)
                else:
                    session = self.session_pool.get_session(cand, account_id=cand.id)
                    ep = self._resolve(job, session)
                if ep is not None:
                    if idx > 0 and access_svc is not None:
                        from khdiamon.core.models import AccessState

                        access_svc.record_access(
                            cand.id,
                            job.media_item_id,
                            episode_id=job.episode_id,
                            access_state=AccessState.CONFIRMED,
                            evidence_source="worker_pool_fallback",
                        )
                    return ep, cand
            except AuthenticationError as exc:
                self.session_pool.invalidate(cand.id)
                self.account_repo.record_auth_result(
                    cand.id, status=AccountStatus.NEEDS_REAUTH, error=str(exc)
                )
                last_auth_exc = exc
                continue
            except EntitlementDeniedError as exc:
                if access_svc is not None:
                    access_svc.mark_entitlement_denied(
                        cand.id,
                        job.media_item_id,
                        episode_id=job.episode_id,
                        reason=str(exc),
                    )
                last_ent_exc = exc
                continue

        if last_ent_exc is not None:
            raise last_ent_exc
        if last_auth_exc is not None:
            raise last_auth_exc
        return None, primary_account

    def _resolve_sabayflix(self, job, account: Account, media):
        from khdiamon.core.models import ContentType
        from khdiamon.providers.sabayflix import resolve_sabayflix_episode

        vault = (
            self.vault
            or getattr(self.session_pool, "vault", None)
            or getattr(self.session_pool, "_vault", None)
        )
        creds = (
            vault.get_credentials(account.vault_ref)
            if (vault is not None and account.vault_ref)
            else None
        )
        if not creds:
            resolver = getattr(self.session_pool, "credential_resolver", None) or getattr(
                self.session_pool, "_resolver", None
            )
            if resolver is not None:
                creds = resolver.resolve(account)
        if not creds or not creds[0] or not creds[1]:
            raise _ResolveError("SabayFlix credentials unavailable in vault")
        film_hash = str(getattr(media, "source_id", "") or "").strip()
        if not film_hash and job.source_url:
            film_hash = job.source_url.rstrip("/").split("/")[-1].split("?")[0]
        ep_record = (
            self.media_repo.get_episode(job.episode_id) if job.episode_id else None
        )
        is_series = (
            ep_record is not None
            or getattr(media, "content_type", None) == ContentType.TV_SERIES
        )
        return resolve_sabayflix_episode(
            creds[0],
            creds[1],
            film_hash=film_hash,
            is_series=is_series,
            season_number=ep_record.season_number if ep_record else None,
            episode_number=ep_record.episode_number if ep_record else None,
            quality=job.requested_quality,
            timeout=self.config.timeout,
            cache_key=f"acct:{account.id}",
        )

    def _resolve(self, job, session):
        return resolve_episode(
            session,
            job.source_url,
            quality=job.requested_quality,
            timeout=self.config.timeout,
            strict=True,
        )

    def _target_path(self, job) -> Path:
        if job.target_path:
            return Path(job.target_path)
        media = self.media_repo.get_media_item(job.media_item_id)
        episode = (
            self.media_repo.get_episode(job.episode_id) if job.episode_id else None
        )
        if media is None:
            raise _ResolveError("media record missing for job")
        return self.library.target_path_for(media, episode)

    def _ensure_disk_space(self, directory: Path) -> None:
        directory.mkdir(parents=True, exist_ok=True)
        required = self.config.min_free_mb * 1024 * 1024
        if required <= 0:
            return
        try:
            free = shutil.disk_usage(directory).free
        except OSError as exc:
            raise _DiskSpaceError(f"cannot measure free space: {exc}") from exc
        if free < required:
            raise _DiskSpaceError(
                f"only {free // (1024 * 1024)} MB free; {self.config.min_free_mb} MB reserve required"
            )

    def _download(self, job, episode, dest: Path, account: Account) -> None:
        origin_url = episode.get("origin") or BASE_URL
        headers = {
            "Referer": episode.get("embed_referer") or (origin_url.rstrip("/") + "/"),
            "Origin": origin_url,
            "User-Agent": UA,
        }
        token = episode.get("stream_token")
        if token:
            headers["X-Stream-Token"] = str(token)

        last_db_progress_ts = 0.0
        progress_lock = threading.Lock()

        def on_seg(done: int, total: int) -> None:
            nonlocal last_db_progress_ts
            now_m = time.monotonic()
            with progress_lock:
                if done > 1 and done < total and (now_m - last_db_progress_ts) < 0.5:
                    return
                last_db_progress_ts = now_m
            percent = (done / total * 100.0) if total else 0.0
            try:
                self.queue.job_repo.update(
                    job.id,
                    segments_done=done,
                    segments_total=total,
                    progress_percent=round(percent, 1),
                )
            except Exception:  # noqa: BLE001 — progress is not critical path
                pass

        # A stable, unique, non-secret per-account key for the resume-state
        # directory. The account id is opaque and unique, unlike masked emails
        # which can collide for short local parts.
        account_email = account.id
        job_cancel = _JobCancelEvent(self._cancel_event, self.queue.job_repo, job.id)
        try:
            download_episode(
                episode,
                dest,
                account_email,
                headers=headers,
                parallel=self.config.parallel,
                retries=self.config.retries,
                timeout=self.config.timeout,
                on_seg=on_seg,
                cancel_event=job_cancel,
                use_ffmpeg_concat=self.config.use_ffmpeg_concat,
                keep_segments=self.config.keep_segments,
            )
        except OSError as exc:
            if getattr(exc, "errno", None) == 28:  # ENOSPC
                raise _DiskSpaceError(str(exc)) from exc
            raise


class _JobCancelEvent:
    """Cancel-event adapter that reacts to worker stop OR DB pause/cancel for a job."""

    def __init__(self, worker_event: threading.Event, job_repo, job_id: str):
        self._worker_event = worker_event
        self._job_repo = job_repo
        self._job_id = job_id

    def is_set(self) -> bool:
        if self._worker_event.is_set():
            return True
        try:
            current = self._job_repo.get(self._job_id)
            if current is not None and current.status in (
                JobStatus.PAUSED,
                JobStatus.CANCELLED,
            ):
                return True
        except Exception:  # noqa: BLE001
            pass
        return False


class _ResolveError(RuntimeError):
    """Resolution returned no playable source."""


class _DiskSpaceError(RuntimeError):
    """The destination filesystem lacks the required free space."""
