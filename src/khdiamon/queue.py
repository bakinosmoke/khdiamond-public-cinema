"""Persistent sequential download queue.

One movie is processed at a time.  Each movie is resolved and downloaded with
a bounded number of attempts; when an account cannot access a movie, the next
configured/enabled account is tried.  Nothing here bypasses the site's access
controls: only credentials the user configured are used.

Queue state is stored atomically as JSON (no passwords).  A ``running`` item
found on startup is recovered to ``pending`` so an interrupted download can be
resumed from the engine's per-account segment state.
"""

from __future__ import annotations

import json
import logging
import shutil
import threading
import time
from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any

from khdiamon.catalog import Movie, movie_from_url
from khdiamon.download import DownloadCancelled
from khdiamon.security import (
    atomic_write_text,
    mask_email,
    safe_error_text,
    secure_permissions,
)
from khdiamon.util import sanitize

logger = logging.getLogger("khdiamon.queue")

PENDING = "pending"
RUNNING = "running"
COMPLETED = "completed"
FAILED = "failed"
SKIPPED = "skipped"
CANCELLED = "cancelled"
STATUSES = (PENDING, RUNNING, COMPLETED, FAILED, SKIPPED, CANCELLED)

EventHook = Callable[[dict], None]
AccountResultHook = Callable[[str, bool], None]


class QueueError(RuntimeError):
    """Base class for queue/download failures."""


class AccessDeniedError(QueueError):
    """The current account is not entitled to this movie."""


class UnavailableError(QueueError):
    """The movie has no playable source for the current account."""


class IncompleteDownloadError(QueueError):
    """A file was produced but failed completion verification."""


class DiskSpaceError(QueueError):
    """The destination filesystem ran out of space."""


class QueueCancelled(QueueError):
    """Cancellation was requested while a movie was in flight."""


def _now() -> str:
    return datetime.now().isoformat(timespec="seconds")


def verify_output(path: str | Path) -> bool:
    """A completed download must exist and contain at least one byte."""
    try:
        candidate = Path(path)
        return candidate.is_file() and candidate.stat().st_size > 0
    except OSError:
        return False


@dataclass
class QueueItem:
    movie_id: str
    title: str
    url: str
    status: str = PENDING
    attempts: int = 0
    account: str | None = None
    error: str | None = None
    output: str | None = None
    size_mb: float = 0.0
    updated: str = field(default_factory=_now)

    def to_dict(self) -> dict[str, Any]:
        return {
            "movie_id": self.movie_id,
            "title": self.title,
            "url": self.url,
            "status": self.status,
            "attempts": self.attempts,
            "account": self.account,
            "error": self.error,
            "output": self.output,
            "size_mb": self.size_mb,
            "updated": self.updated,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> QueueItem:
        return cls(
            movie_id=str(data.get("movie_id") or ""),
            title=str(data.get("title") or ""),
            url=str(data.get("url") or ""),
            status=str(data.get("status") or PENDING),
            attempts=int(data.get("attempts") or 0),
            account=data.get("account"),
            error=data.get("error"),
            output=data.get("output"),
            size_mb=float(data.get("size_mb") or 0.0),
            updated=str(data.get("updated") or _now()),
        )


class QueueStore:
    """Atomic JSON-backed queue with duplicate prevention and recovery."""

    VERSION = 1

    def __init__(self, path: str | Path):
        self._path = Path(path)
        self._path.parent.mkdir(parents=True, exist_ok=True)
        secure_permissions(self._path.parent, 0o700)
        self.items: list[QueueItem] = []
        self.paused = False
        self.recoveries = 0
        self._load()
        self._recover()
        self.save()

    # -- persistence ------------------------------------------------------
    def _load(self) -> None:
        if not self._path.exists():
            return
        try:
            raw = json.loads(self._path.read_text(encoding="utf-8"))
        except Exception as exc:  # noqa: BLE001 - preserve corrupt user data
            backup = self._path.with_name(
                f"{self._path.stem}.corrupt-{datetime.now():%Y%m%d%H%M%S}"
            )
            try:
                self._path.replace(backup)
                secure_permissions(backup, 0o600)
                logger.warning("queue JSON was corrupt; preserved at %s", backup.name)
            except OSError:
                logger.warning("queue JSON was corrupt (%s); starting empty", exc)
            return
        if not isinstance(raw, dict):
            return
        self.paused = bool(raw.get("paused", False))
        items = raw.get("items") or []
        if isinstance(items, list):
            self.items = [
                QueueItem.from_dict(item) for item in items if isinstance(item, dict)
            ]

    def save(self) -> None:
        raw = {
            "version": self.VERSION,
            "paused": self.paused,
            "updated": _now(),
            "items": [item.to_dict() for item in self.items],
        }
        atomic_write_text(
            self._path,
            json.dumps(raw, indent=2, ensure_ascii=False) + "\n",
            0o600,
        )

    def _recover(self) -> None:
        changed = False
        for item in self.items:
            if item.status == RUNNING:
                item.status = PENDING
                item.attempts = max(0, item.attempts - 1)
                item.account = None
                item.error = "interrupted; will resume"
                item.updated = _now()
                self.recoveries += 1
                changed = True
        if changed:
            logger.info("recovered %d interrupted queue item(s)", self.recoveries)

    # -- queue operations -------------------------------------------------
    def add(self, movie: Movie | str) -> tuple[QueueItem, bool]:
        if isinstance(movie, str):
            parsed = movie_from_url(movie)
            if parsed is None:
                raise ValueError("not an authorized KhDiamond movie URL")
            movie = parsed
        for existing in self.items:
            if existing.url == movie.url:
                return existing, False
        item = QueueItem(
            movie_id=movie.slug or movie.url.rstrip("/").rsplit("/", 1)[-1],
            title=movie.title,
            url=movie.url,
        )
        self.items.append(item)
        self.save()
        return item, True

    def add_many(self, movies: Iterable[Movie]) -> tuple[list[QueueItem], int]:
        added: list[QueueItem] = []
        duplicates = 0
        for movie in movies:
            item, created = self.add(movie)
            if created:
                added.append(item)
            else:
                duplicates += 1
        return added, duplicates

    def update(self, item: QueueItem, **changes: Any) -> QueueItem:
        for key, value in changes.items():
            if not hasattr(item, key):
                raise AttributeError(f"unknown queue field: {key}")
            setattr(item, key, value)
        item.updated = _now()
        self.save()
        return item

    def get(self, movie_id: str) -> QueueItem | None:
        for item in self.items:
            if item.movie_id == movie_id or item.url == movie_id:
                return item
        return None

    def remove(self, movie_id: str) -> bool:
        before = len(self.items)
        self.items = [
            i for i in self.items if i.movie_id != movie_id and i.url != movie_id
        ]
        if len(self.items) != before:
            self.save()
            return True
        return False

    def clear_completed(self) -> int:
        before = len(self.items)
        self.items = [
            i for i in self.items if i.status not in (COMPLETED, SKIPPED)
        ]
        removed = before - len(self.items)
        if removed:
            self.save()
        return removed

    def reset_failed(self) -> int:
        reset = 0
        for item in self.items:
            if item.status in (FAILED, CANCELLED):
                item.status = PENDING
                item.attempts = 0
                item.error = None
                item.account = None
                item.updated = _now()
                reset += 1
        if reset:
            self.save()
        return reset

    def cancel_pending(self) -> int:
        cancelled = 0
        for item in self.items:
            if item.status == PENDING:
                item.status = CANCELLED
                item.updated = _now()
                cancelled += 1
        if cancelled:
            self.save()
        return cancelled

    def pause(self) -> None:
        self.paused = True
        self.save()

    def resume(self) -> None:
        self.paused = False
        self.save()

    def counts(self) -> dict[str, int]:
        counts = {status: 0 for status in STATUSES}
        for item in self.items:
            counts[item.status] = counts.get(item.status, 0) + 1
        counts["total"] = len(self.items)
        counts["remaining"] = counts[PENDING] + counts[RUNNING]
        return counts

    def __len__(self) -> int:
        return len(self.items)


@dataclass
class RunSummary:
    completed: int = 0
    failed: int = 0
    skipped: int = 0
    cancelled: int = 0
    remaining: int = 0
    paused: bool = False
    fatal: str | None = None


class QueueRunner:
    """Process pending queue items sequentially with account fallback."""

    def __init__(
        self,
        store: QueueStore,
        accounts: Sequence[Any],
        resolve: Callable[[Any, str, str], dict | None],
        download: Callable[[dict, Path, str], float],
        *,
        output_dir: str | Path,
        quality: str = "720",
        max_attempts: int = 3,
        retry_delay: float = 0.0,
        session_factory: Callable[[Any], Any] | None = None,
        history: Any | None = None,
        verify: Callable[[Path], bool] = verify_output,
        on_event: EventHook | None = None,
        account_result: AccountResultHook | None = None,
        already_done: Callable[[QueueItem], bool] | None = None,
        cancel_event: threading.Event | None = None,
        min_free_mb: int = 100,
    ):
        if max_attempts < 1:
            raise ValueError("max_attempts must be >= 1")
        self.store = store
        # Participation is opt-in: enabled and holding a configured credential.
        self.accounts = [
            a for a in accounts
            if getattr(a, "enabled", True) and getattr(a, "password", "")
        ]
        self.resolve = resolve
        self.download = download
        self.output_dir = Path(output_dir)
        self.output_dir.mkdir(parents=True, exist_ok=True)
        self.quality = quality
        self.max_attempts = max_attempts
        self.retry_delay = max(0.0, retry_delay)
        self.session_factory = session_factory
        self.history = history
        self.verify = verify
        self.on_event = on_event
        self.account_result = account_result
        self.already_done = already_done
        self.cancel_event = cancel_event or threading.Event()
        self.min_free_bytes = max(0, int(min_free_mb)) * 1024 * 1024

    # -- controls ---------------------------------------------------------
    def request_pause(self) -> None:
        self.store.pause()

    def request_resume(self) -> None:
        self.store.resume()

    def request_cancel(self) -> None:
        self.cancel_event.set()

    # -- event helpers ----------------------------------------------------
    def _emit(self, event: dict) -> None:
        if self.on_event is None:
            return
        try:
            self.on_event(event)
        except Exception:
            logger.debug("queue event hook failed", exc_info=True)

    def _account_result(self, account: Any, ok: bool) -> None:
        if self.account_result is None:
            return
        try:
            self.account_result(getattr(account, "email", ""), ok)
        except Exception:
            logger.debug("account-result hook failed", exc_info=True)

    # -- main loop --------------------------------------------------------
    def run(self) -> RunSummary:
        summary = RunSummary()
        if self.store.paused:
            summary.paused = True
            summary.remaining = self.store.counts()["pending"]
            self._emit({"type": "queue_paused", "reason": "queue is paused"})
            return summary

        for item in list(self.store.items):
            if item.status != PENDING:
                continue
            if self.store.paused:
                summary.paused = True
                self._emit({"type": "queue_paused", "reason": "queue is paused"})
                break
            if self.cancel_event.is_set():
                break
            if self.already_done is not None:
                try:
                    done = bool(self.already_done(item))
                except Exception:  # noqa: BLE001
                    done = False
                if done:
                    self.store.update(
                        item, status=SKIPPED, error="already downloaded"
                    )
                    summary.skipped += 1
                    self._emit({
                        "type": "movie_skipped", "title": item.title,
                        "movie_id": item.movie_id,
                    })
                    continue

            self.store.update(item, status=RUNNING, error=None)
            self._emit({
                "type": "movie_start",
                "index": self.store.items.index(item) + 1,
                "total": len(self.store.items),
                "title": item.title,
                "movie_id": item.movie_id,
            })
            try:
                account, dest, size_mb = self._process_item(item)
            except KeyboardInterrupt:
                self.store.update(
                    item,
                    status=PENDING,
                    attempts=max(0, item.attempts - 1),
                    account=None,
                    error="interrupted; will resume",
                )
                self.store.pause()
                summary.paused = True
                self._emit({"type": "queue_paused", "reason": "interrupted"})
                break
            except QueueCancelled:
                self.store.update(
                    item,
                    status=PENDING,
                    attempts=max(0, item.attempts - 1),
                    error="cancelled; will resume",
                )
                summary.cancelled += 1
                self._emit({"type": "queue_cancelled", "title": item.title})
                break
            except DiskSpaceError as exc:
                self.store.update(
                    item, status=FAILED, error=f"disk space: {safe_error_text(exc)}"
                )
                self.store.pause()
                summary.failed += 1
                summary.fatal = "insufficient disk space; queue paused"
                self._emit({"type": "queue_error", "error": summary.fatal})
                break
            except Exception as exc:  # noqa: BLE001 - one movie never stops the queue
                self.store.update(
                    item, status=FAILED, error=safe_error_text(exc, 500)
                )
                summary.failed += 1
                self._emit({
                    "type": "movie_failed", "title": item.title,
                    "movie_id": item.movie_id, "error": safe_error_text(exc, 200),
                })
                continue

            self.store.update(
                item,
                status=COMPLETED,
                account=account.email,
                output=str(dest),
                size_mb=size_mb,
                error=None,
            )
            summary.completed += 1
            if self.history is not None:
                try:
                    self.history.mark(
                        item.movie_id, account.email, item.title,
                        self.quality, size_mb, "OK",
                    )
                except Exception:  # noqa: BLE001 - history is not critical path
                    logger.warning("could not record history for queue item")
            self._emit({
                "type": "movie_done",
                "title": item.title,
                "movie_id": item.movie_id,
                "account": mask_email(account.email),
                "size_mb": size_mb,
                "path": str(dest),
                "index": self.store.items.index(item) + 1,
                "total": len(self.store.items),
            })

        counts = self.store.counts()
        summary.remaining = counts["pending"]
        summary.paused = summary.paused or self.store.paused
        return summary

    # -- per-movie work ---------------------------------------------------
    def _destination(self, item: QueueItem) -> Path:
        quality = sanitize(str(self.quality), max_len=24).replace(" ", "_")
        name = (
            f"{sanitize(item.title, max_len=120)} "
            f"[{sanitize(item.movie_id, max_len=60)}] [{quality}].ts"
        )
        return self.output_dir / name

    def _check_disk(self, estimated_bytes: int = 0) -> None:
        required_bytes = self.min_free_bytes + max(0, int(estimated_bytes))
        if required_bytes <= 0:
            return
        try:
            free = shutil.disk_usage(self.output_dir).free
        except OSError as exc:
            raise DiskSpaceError(
                f"cannot verify free space for {self.output_dir}: {exc}"
            ) from exc
        if free < required_bytes:
            raise DiskSpaceError(
                f"only {free // (1024 * 1024)} MB free in {self.output_dir}; "
                f"about {required_bytes // (1024 * 1024)} MB required including reserve"
            )

    @staticmethod
    def _estimate_episode_bytes(episode: dict) -> int:
        """Estimate transfer size from playlist bitrate and duration."""
        try:
            bandwidth = max(0, int(episode.get("bandwidth") or 0))
            duration = max(0.0, float(episode.get("duration_seconds") or 0))
        except (TypeError, ValueError):
            return 0
        if duration <= 0:
            duration = max(0, len(episode.get("segments") or [])) * 6.0
        # HLS BANDWIDTH is bits/second.  Add 20% for container/bitrate variance.
        return int((bandwidth / 8.0) * duration * 1.20) if bandwidth else 0

    def _process_item(self, item: QueueItem) -> tuple[Any, Path, float]:
        if not self.accounts:
            raise UnavailableError("no eligible account configured")
        last_error: BaseException | None = None
        for _ in range(self.max_attempts):
            if self.cancel_event.is_set():
                raise QueueCancelled("cancelled")
            account = self.accounts[item.attempts % len(self.accounts)]
            self.store.update(item, attempts=item.attempts + 1, account=account.email)
            self._emit({
                "type": "movie_attempt",
                "title": item.title,
                "movie_id": item.movie_id,
                "attempt": item.attempts,
                "max_attempts": self.max_attempts,
                "account": mask_email(account.email),
            })
            session = None
            try:
                if self.session_factory is not None:
                    session = self.session_factory(account)
                episode = self.resolve(session, item.url, self.quality)
                if not episode:
                    raise UnavailableError("could not resolve a playable source")
                title = str(episode.get("title") or item.title).strip()
                if title and title != item.title:
                    self.store.update(item, title=title)
                self._check_disk(self._estimate_episode_bytes(episode))
                dest = self._destination(item)
                self.download(episode, dest, account.email)
                if not self.verify(dest):
                    try:
                        dest.unlink()
                    except OSError:
                        pass
                    raise IncompleteDownloadError(
                        "download did not pass completion verification"
                    )
                size_mb = dest.stat().st_size / 1_048_576
                self._account_result(account, True)
                return account, dest, size_mb
            except DiskSpaceError:
                raise
            except KeyboardInterrupt:
                raise
            except (QueueCancelled, DownloadCancelled) as exc:
                raise QueueCancelled(str(exc)) from exc
            except OSError as exc:
                if getattr(exc, "errno", None) == 28:  # ENOSPC (portable value)
                    raise DiskSpaceError(str(exc)) from exc
                last_error = exc
            except Exception as exc:  # noqa: BLE001 - classify and fall back
                last_error = exc
            finally:
                # A session is created for one account attempt.  Always close
                # it, including resolver failures, cancellations and retries.
                close = getattr(session, "close", None)
                if callable(close):
                    try:
                        close()
                    except Exception:  # session cleanup must not mask the result
                        logger.debug("account session cleanup failed", exc_info=True)
            self._emit({
                "type": "movie_retry",
                "title": item.title,
                "movie_id": item.movie_id,
                "attempt": item.attempts,
                "max_attempts": self.max_attempts,
                "account": mask_email(account.email),
                "error": safe_error_text(last_error, 200) if last_error else "unknown error",
            })
            if self.retry_delay > 0:
                time.sleep(self.retry_delay)
        raise QueueError(
            f"failed after {self.max_attempts} attempt(s): {safe_error_text(last_error or 'unknown error', 300)}"
        )
