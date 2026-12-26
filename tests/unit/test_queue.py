"""Offline tests for the persistent sequential movie queue.

The queue guarantees: one movie at a time, bounded retries, account fallback
without bypassing access controls, completion verification, duplicate
prevention, pause/resume/cancel, and recovery after interruption.
"""

from __future__ import annotations

import errno
import json
import os
import stat
import sys
import threading
import time
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from khdiamon.accounts import Account
from khdiamon.catalog import Movie
from khdiamon.queue import (
    AccessDeniedError,
    QueueRunner,
    QueueStore,
    RunSummary,
    UnavailableError,
    verify_output,
)
from khdiamon.store import History


def movie(slug: str, title: str | None = None) -> Movie:
    return Movie(
        title=title or slug.upper(),
        url=f"https://khdiamond.net/movies/{slug}/",
        slug=slug,
    )


def account(email: str, enabled: bool = True) -> Account:
    return Account(email=email, password="supersecret", enabled=enabled)


def episode(title: str) -> dict:
    return {"post": title, "title": title, "segments": ["https://stream/1.ts"]}


class FakeDownload:
    def __init__(self, write: bool = True):
        self.calls = []
        self.active = 0
        self.max_active = 0
        self.write = write

    def __call__(self, ep, dest: Path, account_email: str) -> float:
        self.calls.append((ep["title"], account_email, Path(dest)))
        self.active += 1
        self.max_active = max(self.max_active, self.active)
        time.sleep(0.01)
        if self.write:
            dest.parent.mkdir(parents=True, exist_ok=True)
            dest.write_bytes(b"video-bytes")
        self.active -= 1
        return float(dest.stat().st_size) if dest.exists() else 0.0


def make_runner(tmp_path, accounts, resolve=None, download=None, **kwargs):
    store = kwargs.pop("store", None) or QueueStore(tmp_path / "queue.json")
    if resolve is None:
        def resolve(session, url, quality):
            return episode(url.rsplit("/", 2)[-2])
    if download is None:
        download = FakeDownload()
    return QueueRunner(
        store,
        accounts,
        resolve,
        download,
        output_dir=tmp_path / "out",
        max_attempts=kwargs.pop("max_attempts", 2),
        retry_delay=0,
        **kwargs,
    )


# --------------------------------------------------------------------------- #
# QueueStore
# --------------------------------------------------------------------------- #


class TestQueueStore:
    def test_add_and_duplicate_prevention(self, tmp_path):
        store = QueueStore(tmp_path / "queue.json")
        first, created = store.add(movie("a"))
        second, duplicate = store.add(movie("a", "Different title"))
        assert created is True
        assert duplicate is False
        assert first is second
        assert len(store.items) == 1

    def test_persistence_and_paused_flag(self, tmp_path):
        path = tmp_path / "queue.json"
        store = QueueStore(path)
        store.add(movie("a"))
        store.add(movie("b"))
        store.pause()
        again = QueueStore(path)
        assert again.paused is True
        assert [i.movie_id for i in again.items] == ["a", "b"]

    def test_running_item_is_recovered_as_pending(self, tmp_path):
        path = tmp_path / "queue.json"
        store = QueueStore(path)
        item, _ = store.add(movie("a"))
        store.update(item, status="running", attempts=1, account="a@x.com")
        recovered = QueueStore(path)
        item = recovered.items[0]
        assert item.status == "pending"
        assert item.attempts == 0
        assert item.account is None
        assert "resume" in (item.error or "").lower()

    def test_corrupt_file_is_preserved_and_queue_starts_empty(self, tmp_path):
        path = tmp_path / "queue.json"
        path.write_text("{not json", encoding="utf-8")
        store = QueueStore(path)
        assert store.items == []
        assert list(tmp_path.glob("queue.corrupt-*"))

    def test_reset_failed_and_cancelled(self, tmp_path):
        store = QueueStore(tmp_path / "queue.json")
        item, _ = store.add(movie("a"))
        store.update(item, status="failed", attempts=2, error="boom")
        assert store.reset_failed() == 1
        assert item.status == "pending"
        assert item.attempts == 0

    def test_cancel_pending(self, tmp_path):
        store = QueueStore(tmp_path / "queue.json")
        store.add(movie("a"))
        store.add(movie("b"))
        assert store.cancel_pending() == 2
        assert {i.status for i in store.items} == {"cancelled"}

    def test_counts(self, tmp_path):
        store = QueueStore(tmp_path / "queue.json")
        a, _ = store.add(movie("a"))
        b, _ = store.add(movie("b"))
        store.update(a, status="completed")
        store.update(b, status="failed")
        assert store.counts()["completed"] == 1
        assert store.counts()["failed"] == 1
        assert store.counts()["pending"] == 0

    @pytest.mark.skipif(os.name != "posix", reason="POSIX mode bits only")
    def test_queue_file_permissions(self, tmp_path):
        path = tmp_path / "queue.json"
        store = QueueStore(path)
        store.add(movie("a"))
        assert stat.S_IMODE(path.stat().st_mode) == 0o600


# --------------------------------------------------------------------------- #
# QueueRunner
# --------------------------------------------------------------------------- #


class TestSequentialRunner:
    def test_downloads_one_at_a_time_in_order(self, tmp_path):
        store = QueueStore(tmp_path / "queue.json")
        for slug in ("a", "b", "c"):
            store.add(movie(slug))
        download = FakeDownload()
        runner = make_runner(tmp_path, [account("a@x.com")], download=download, store=store)
        summary = runner.run()
        assert summary.completed == 3
        assert download.max_active == 1
        assert [c[0] for c in download.calls] == ["a", "b", "c"]
        assert [i.status for i in store.items] == ["completed"] * 3
        assert all(i.size_mb > 0 for i in store.items)

    def test_verification_failure_is_bounded_and_continues(self, tmp_path):
        store = QueueStore(tmp_path / "queue.json")
        store.add(movie("bad"))
        store.add(movie("good"))
        download = FakeDownload()

        def maybe_write(ep, dest, email):
            if ep["title"] == "bad":
                return 0.0  # no file produced
            return download(ep, dest, email)

        runner = make_runner(
            tmp_path,
            [account("a@x.com")],
            download=maybe_write,
            store=store,
            max_attempts=2,
        )
        summary = runner.run()
        assert summary.failed == 1
        assert summary.completed == 1
        assert store.items[0].attempts == 2
        assert store.items[0].status == "failed"
        assert store.items[1].status == "completed"

    def test_account_fallback_without_bypass(self, tmp_path):
        store = QueueStore(tmp_path / "queue.json")
        store.add(movie("a"))
        seen = []

        def resolve(session, url, quality):
            seen.append(session)
            if session == "bad":
                raise AccessDeniedError("account cannot access this movie")
            return episode("a")

        def session_factory(acct):
            return "bad" if acct.email == "bad@x.com" else "good"

        def download(ep, dest, email):
            dest.parent.mkdir(parents=True, exist_ok=True)
            dest.write_bytes(b"ok")
            return 2.0

        runner = make_runner(
            tmp_path,
            [account("bad@x.com"), account("good@x.com")],
            resolve=resolve,
            download=download,
            session_factory=session_factory,
            store=store,
            max_attempts=2,
        )
        summary = runner.run()
        assert summary.completed == 1
        assert store.items[0].account == "good@x.com"
        assert seen == ["bad", "good"]

    def test_disabled_accounts_are_never_tried(self, tmp_path):
        store = QueueStore(tmp_path / "queue.json")
        store.add(movie("a"))
        tried = []

        def resolve(session, url, quality):
            tried.append(session)
            return episode("a")

        def session_factory(acct):
            return acct.email

        def download(ep, dest, email):
            dest.parent.mkdir(parents=True, exist_ok=True)
            dest.write_bytes(b"ok")
            return 1.0

        runner = make_runner(
            tmp_path,
            [account("off@x.com", enabled=False), account("on@x.com")],
            resolve=resolve,
            download=download,
            session_factory=session_factory,
            store=store,
            max_attempts=2,
        )
        runner.run()
        assert tried == ["on@x.com"]

    def test_unavailable_movie_retries_are_bounded(self, tmp_path):
        store = QueueStore(tmp_path / "queue.json")
        store.add(movie("a"))
        store.add(movie("b"))
        attempts = []

        def resolve(session, url, quality):
            attempts.append(url)
            raise UnavailableError("not playable")

        runner = make_runner(
            tmp_path,
            [account("a@x.com")],
            resolve=resolve,
            store=store,
            max_attempts=3,
        )
        summary = runner.run()
        assert summary.failed == 2
        assert len(attempts) == 6  # 2 movies x 3 bounded attempts
        assert all(i.attempts == 3 for i in store.items)

    def test_no_eligible_account_fails_cleanly(self, tmp_path):
        store = QueueStore(tmp_path / "queue.json")
        store.add(movie("a"))
        runner = make_runner(tmp_path, [], store=store)
        summary = runner.run()
        assert summary.failed == 1
        assert "eligible" in (store.items[0].error or "").lower()

    def test_already_done_callback_skips(self, tmp_path):
        store = QueueStore(tmp_path / "queue.json")
        store.add(movie("a"))
        runner = make_runner(
            tmp_path,
            [account("a@x.com")],
            store=store,
            already_done=lambda item: True,
        )
        summary = runner.run()
        assert summary.skipped == 1
        assert store.items[0].status == "skipped"

    def test_resume_after_pause(self, tmp_path):
        store = QueueStore(tmp_path / "queue.json")
        store.add(movie("a"))
        store.pause()
        download = FakeDownload()
        runner = make_runner(tmp_path, [account("a@x.com")], download=download, store=store)
        paused = runner.run()
        assert paused.paused is True
        assert download.calls == []
        store.resume()
        resumed = runner.run()
        assert resumed.completed == 1
        assert store.items[0].status == "completed"

    def test_cancel_stops_before_next_movie(self, tmp_path):
        store = QueueStore(tmp_path / "queue.json")
        store.add(movie("a"))
        store.add(movie("b"))
        cancel = threading.Event()

        def download(ep, dest, email):
            dest.parent.mkdir(parents=True, exist_ok=True)
            dest.write_bytes(b"ok")
            cancel.set()
            return 2.0

        runner = make_runner(
            tmp_path,
            [account("a@x.com")],
            download=download,
            store=store,
            cancel_event=cancel,
        )
        summary = runner.run()
        assert summary.completed == 1
        assert store.items[0].status == "completed"
        assert store.items[1].status == "pending"
        assert summary.remaining == 1

    def test_keyboard_interrupt_pauses_and_preserves_item(self, tmp_path):
        store = QueueStore(tmp_path / "queue.json")
        store.add(movie("a"))

        def interrupt(ep, dest, email):
            raise KeyboardInterrupt()

        runner = make_runner(
            tmp_path,
            [account("a@x.com")],
            download=interrupt,
            store=store,
            max_attempts=3,
        )
        summary = runner.run()
        assert summary.paused is True
        assert store.paused is True
        assert store.items[0].status == "pending"
        assert store.items[0].attempts == 0

    def test_request_pause_stops_between_movies(self, tmp_path):
        store = QueueStore(tmp_path / "queue.json")
        store.add(movie("a"))
        store.add(movie("b"))
        started = []

        def download(ep, dest, email):
            dest.parent.mkdir(parents=True, exist_ok=True)
            dest.write_bytes(b"ok")
            started.append(ep["title"])
            store.pause()
            return 1.0

        runner = make_runner(
            tmp_path,
            [account("a@x.com")],
            download=download,
            store=store,
        )
        summary = runner.run()
        assert summary.paused is True
        assert summary.completed == 1
        assert summary.remaining == 1
        assert started == ["a"]
        assert store.items[1].status == "pending"

    def test_active_download_cancellation_requeues_item(self, tmp_path):
        from khdiamon.download import DownloadCancelled

        store = QueueStore(tmp_path / "queue.json")
        store.add(movie("a"))
        cancel = threading.Event()

        def download(ep, dest, email):
            cancel.set()
            raise DownloadCancelled("stop now")

        runner = make_runner(
            tmp_path,
            [account("a@x.com")],
            download=download,
            store=store,
            cancel_event=cancel,
        )
        summary = runner.run()
        assert summary.cancelled == 1
        assert store.items[0].status == "pending"
        assert store.items[0].attempts == 0

    def test_completed_movie_is_not_downloaded_twice(self, tmp_path):
        store = QueueStore(tmp_path / "queue.json")
        store.add(movie("a"))
        download = FakeDownload()
        runner = make_runner(tmp_path, [account("a@x.com")], download=download, store=store)
        runner.run()
        runner.run()
        assert len(download.calls) == 1

    def test_history_is_account_isolated(self, tmp_path):
        store = QueueStore(tmp_path / "queue.json")
        store.add(movie("a"))
        history = History(tmp_path / "history.db")

        def resolve(session, url, quality):
            return episode("a")

        def session_factory(acct):
            return acct.email

        def download(ep, dest, email):
            dest.parent.mkdir(parents=True, exist_ok=True)
            dest.write_bytes(b"ok")
            return 1.0

        runner = make_runner(
            tmp_path,
            [account("a@x.com"), account("b@x.com")],
            resolve=resolve,
            download=download,
            session_factory=session_factory,
            history=history,
            store=store,
            max_attempts=1,
        )
        runner.run()
        assert history.is_done("a", "a@x.com") is True
        assert history.is_done("a", "b@x.com") is False
        history.close()

    def test_account_session_is_closed_after_attempt(self, tmp_path):
        closed = []

        class Session:
            def close(self):
                closed.append(True)

        store = QueueStore(tmp_path / "queue.json")
        store.add(movie("close-session"))
        runner = make_runner(
            tmp_path,
            [account("a@x.com")],
            session_factory=lambda _account: Session(),
            store=store,
            max_attempts=1,
        )
        summary = runner.run()
        assert summary.completed == 1
        assert closed == [True]

    def test_disk_usage_error_fails_closed(self, tmp_path, monkeypatch):
        store = QueueStore(tmp_path / "queue.json")
        store.add(movie("cannot-check-space"))

        def fail_disk_usage(_path):
            raise OSError("filesystem unavailable")

        monkeypatch.setattr("khdiamon.queue.shutil.disk_usage", fail_disk_usage)
        runner = make_runner(tmp_path, [account("a@x.com")], store=store, max_attempts=1)
        summary = runner.run()
        assert summary.fatal is not None
        assert store.paused is True
        assert store.items[0].status == "failed"

    def test_disk_full_pauses_the_queue(self, tmp_path, monkeypatch):
        store = QueueStore(tmp_path / "queue.json")
        store.add(movie("a"))

        def full(ep, dest, email):
            raise OSError(errno.ENOSPC, "No space left on device")

        runner = make_runner(
            tmp_path,
            [account("a@x.com")],
            download=full,
            store=store,
            max_attempts=3,
        )
        summary = runner.run()
        assert summary.fatal is not None
        assert "disk" in summary.fatal.lower()
        assert store.paused is True
        assert store.items[0].status == "failed"

    def test_events_and_queue_never_contain_passwords(self, tmp_path):
        store = QueueStore(tmp_path / "queue.json")
        store.add(movie("a"))
        events = []
        runner = make_runner(
            tmp_path,
            [account("a@x.com")],
            store=store,
            on_event=events.append,
        )
        runner.run()
        blob = json.dumps(events) + (tmp_path / "queue.json").read_text(encoding="utf-8")
        assert "supersecret" not in blob
        assert any(e["type"] == "movie_start" for e in events)
        assert any(e["type"] == "movie_done" for e in events)

    def test_summary_counts_are_reported(self, tmp_path):
        store = QueueStore(tmp_path / "queue.json")
        store.add(movie("ok1"))
        store.add(movie("ok2"))
        store.add(movie("bad"))

        def resolve(session, url, quality):
            if "bad" in url:
                raise UnavailableError("gone")
            return episode("ok")

        def download(ep, dest, email):
            dest.parent.mkdir(parents=True, exist_ok=True)
            dest.write_bytes(b"ok")
            return 1.0

        runner = make_runner(
            tmp_path,
            [account("a@x.com")],
            resolve=resolve,
            download=download,
            store=store,
            max_attempts=2,
        )
        summary = runner.run()
        assert summary.completed == 2
        assert summary.failed == 1
        assert summary.remaining == 0
        assert isinstance(summary, RunSummary)


class TestVerifyOutput:
    def test_existing_nonempty_file(self, tmp_path):
        path = tmp_path / "movie.ts"
        path.write_bytes(b"x")
        assert verify_output(path) is True

    def test_empty_or_missing_file(self, tmp_path):
        empty = tmp_path / "empty.ts"
        empty.write_bytes(b"")
        assert verify_output(empty) is False
        assert verify_output(tmp_path / "missing.ts") is False
