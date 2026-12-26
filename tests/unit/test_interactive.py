"""Interactive-shell helpers and CLI masking tests (offline)."""

from __future__ import annotations

import configparser
import io
import subprocess
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from khdiamon.accounts import Account, AccountManager
from khdiamon.catalog import Movie
from khdiamon.cli.interactive import (
    InteractiveApp,
    SelectionError,
    account_line,
    build_runner,
    help_text,
    movie_line,
    page_slice,
    parse_selection,
    queue_event_printer,
    summary_text,
    urls_to_movies,
)
from khdiamon.cli.main import main as cli_main
from khdiamon.network import parse_search_results
from khdiamon.queue import QueueStore, RunSummary
from khdiamon.store import History


def test_parse_search_results_returns_movie_titles_and_absolute_urls():
    html = '''
    <article>
      <a href="/movies/example/">
        <img src="/poster.jpg" alt="Example Movie">
        <h3>Example Movie</h3>
      </a>
    </article>
    <a href="/movies/example/"><span>Example Movie</span></a>
    <a href="/tvshows/show/"><img alt="Example Show"></a>
    <a href="https://outside.invalid/movies/nope/"><b>Not from Khdiamond</b></a>
    '''
    assert parse_search_results(html) == [
        {"title": "Example Movie", "url": "https://khdiamond.net/movies/example/"}
    ]


# --------------------------------------------------------------------------- #
# selection parsing
# --------------------------------------------------------------------------- #


class TestSelection:
    def test_empty_and_none(self):
        assert parse_selection("", 5) == []
        assert parse_selection("none", 5) == []

    def test_all(self):
        assert parse_selection("all", 3) == [1, 2, 3]
        assert parse_selection("*", 3) == [1, 2, 3]
        assert parse_selection("all", 0) == []

    def test_ranges_lists_and_deduplication(self):
        assert parse_selection("1,3-4", 5) == [1, 3, 4]
        assert parse_selection("5 2 2 1", 5) == [1, 2, 5]
        assert parse_selection("2-3, 1", 3) == [1, 2, 3]

    @pytest.mark.parametrize("spec", ["0", "6", "3-1", "abc", "1-x", "1,,a"])
    def test_invalid_selection_raises(self, spec):
        with pytest.raises(SelectionError):
            parse_selection(spec, 5)


class TestPaging:
    def test_slices_and_clamps(self):
        items = list(range(23))
        assert page_slice(items, 1, 10)[0] == list(range(10))
        assert page_slice(items, 3, 10)[0] == [20, 21, 22]
        assert page_slice(items, 99, 10)[1] == 3
        assert page_slice(items, -4, 10)[1] == 1

    def test_empty(self):
        assert page_slice([], 1, 10) == ([], 1, 1)


# --------------------------------------------------------------------------- #
# formatting / masking
# --------------------------------------------------------------------------- #


class TestFormatting:
    def test_account_line_masks_email_and_password(self):
        acc = Account(
            email="alice@example.com",
            password="topsecret",
            enabled=False,
            status="valid",
        )
        line = account_line(7, acc, active_email="alice@example.com")
        assert "alice@" not in line
        assert "topsecret" not in line
        assert "al***@example.com" in line
        assert "pool=off" in line
        assert "status=valid" in line
        assert "[  7]*" in line

    def test_movie_line_has_year(self):
        movie = Movie(
            title="A & B",
            url="https://khdiamond.net/movies/a/",
            year="2024",
        )
        line = movie_line(2, movie)
        assert "[   2]" in line
        assert "A & B (2024)" in line

    def test_help_mentions_safety_and_no_secret(self):
        text = help_text()
        assert "/help" in text
        assert "one at a time" in text
        assert "plaintext" in text
        assert "never" in text.lower()
        assert "password" in text.lower()

    def test_summary_text(self):
        text = summary_text(
            RunSummary(completed=2, failed=1, remaining=3, paused=True)
        )
        assert "completed=2" in text
        assert "failed=1" in text
        assert "remaining=3" in text
        assert "paused=yes" in text


class TestUrlSelection:
    def test_canonicalizes_dedupes_and_rejects(self):
        movies, rejected = urls_to_movies([
            "https://khdiamond.net/movies/a/",
            "/movies/b/",
            "https://khdiamond.net/movies/a/",
            "https://evil.example/movies/x/",
            "https://khdiamond.net/movies/gone__trashed/",
        ])
        assert [m.slug for m in movies] == ["a", "b"]
        assert len(rejected) == 2

    def test_event_printer_uses_supplied_masked_account(self):
        stream = io.StringIO()
        handler = queue_event_printer(stream)
        handler({
            "type": "movie_attempt",
            "attempt": 1,
            "max_attempts": 2,
            "account": "al***@example.com",
        })
        handler({"type": "movie_done", "size_mb": 12.5, "path": "/tmp/x.ts"})
        text = stream.getvalue()
        assert "al***@example.com" in text
        assert "alice@example.com" not in text
        assert "12.5 MB" in text


# --------------------------------------------------------------------------- #
# CLI output masking
# --------------------------------------------------------------------------- #


def _cfg(tmp_path: Path) -> configparser.ConfigParser:
    cfg = configparser.ConfigParser()
    cfg.read_dict({
        "general": {
            "output_dir": str(tmp_path / "downloads"),
            "quality": "720",
            "accounts_file": "accounts.txt",
        },
        "network": {
            "retry_attempts": "3",
            "parallel_segments": "4",
            "timeout_seconds": "5",
        },
    })
    return cfg


class TestCliMasking:
    def test_status_masks_emails(self, tmp_path, monkeypatch, capsys):
        mgr = AccountManager(tmp_path / "accounts")
        mgr.add("alice@example.com", "topsecret")
        monkeypatch.setattr("khdiamon.cli.main._mgr", lambda: mgr)
        monkeypatch.setattr("khdiamon.cli.main.BASE_DIR", tmp_path)
        rc = cli_main(["status"])
        out = capsys.readouterr().out
        assert rc == 0
        assert "alice@example.com" not in out
        assert "topsecret" not in out
        assert "al***@example.com" in out
        assert "Active account" in out
        assert "enabled in pool" in out

    def test_accounts_add_and_list_mask_email_and_password(self, tmp_path, monkeypatch, capsys):
        mgr = AccountManager(tmp_path / "accounts")
        monkeypatch.setattr("khdiamon.cli.main._mgr", lambda: mgr)
        rc = cli_main(["accounts", "--add", "alice@example.com:topsecret"])
        first = capsys.readouterr().out
        assert rc == 0
        assert "alice@example.com" not in first
        assert "topsecret" not in first
        assert "al***@example.com" in first

        rc = cli_main(["accounts"])
        second = capsys.readouterr().out
        assert rc == 0
        assert "alice@example.com" not in second
        assert "topsecret" not in second
        assert "al***@example.com" in second

    def test_manager_attaches_plaintext_file_without_copying_password(
        self, tmp_path, monkeypatch
    ):
        import khdiamon.cli.main as main_mod

        monkeypatch.setattr(main_mod, "BASE_DIR", tmp_path)
        (tmp_path / "accounts.txt").write_text(
            "bob@example.com:file-secret\n", encoding="utf-8"
        )
        mgr = main_mod._mgr()
        assert [a.email for a in mgr.list()] == ["bob@example.com"]
        assert mgr.list()[0].password == "file-secret"
        persisted = (tmp_path / ".accounts" / "accounts.json").read_text(encoding="utf-8")
        assert "file-secret" not in persisted


# --------------------------------------------------------------------------- #
# runner wiring / interactive menu
# --------------------------------------------------------------------------- #


class TestRunnerWiring:
    def test_disabled_accounts_do_not_join_the_pool(self, tmp_path):
        mgr = AccountManager(tmp_path / "accounts")
        mgr.add("on@example.com", "pw1")
        mgr.add("off@example.com", "pw2")
        mgr.set_enabled("off@example.com", False)
        history = History(tmp_path / "history.db")
        store = QueueStore(tmp_path / "queue.json")
        runner = build_runner(
            _cfg(tmp_path), mgr, history, store, output_dir=tmp_path / "out"
        )
        assert [a.email for a in runner.accounts] == ["on@example.com"]
        assert runner.max_attempts >= 1
        assert runner.max_attempts <= 3
        history.close()

    def test_bad_account_login_is_marked_and_queue_rotates(self, tmp_path):
        from khdiamon.network import AuthenticationError

        mgr = AccountManager(tmp_path / "accounts")
        mgr.add("bad@example.com", "bad-password")
        mgr.add("good@example.com", "good-password")
        history = History(tmp_path / "history.db")
        store = QueueStore(tmp_path / "queue.json")
        store.add(Movie("Title", "https://khdiamond.net/movies/title/"))

        def session_factory(account):
            if account.email == "bad@example.com":
                raise AuthenticationError("authentication failed")
            return object()

        runner = build_runner(
            _cfg(tmp_path), mgr, history, store,
            output_dir=tmp_path / "out", session_factory=session_factory,
        )
        runner.resolve = lambda session, url, quality: {
            "post": "post-1", "title": "Title", "segments": ["https://cdn.example/1.ts"]
        }
        runner.download = lambda episode, dest, email: (
            dest.parent.mkdir(parents=True, exist_ok=True),
            dest.write_bytes(b"valid-output"),
            float(dest.stat().st_size),
        )[-1]

        result = runner.run()
        assert result.completed == 1
        records = {record.email: record for record in mgr.list()}
        assert records["bad@example.com"].status == "logged_out"
        assert records["good@example.com"].validated is True
        history.close()

    def test_stream_token_and_referer_are_forwarded_to_segment_download(self, tmp_path, monkeypatch):
        import khdiamon.download as download_module

        captured = {}

        def fake_download(episode, dest, email, **kwargs):
            captured.update(kwargs)
            return 123.0

        monkeypatch.setattr(download_module, "download_episode", fake_download)
        mgr = AccountManager(tmp_path / "accounts")
        mgr.add("on@example.com", "pw1")
        history = History(tmp_path / "history.db")
        store = QueueStore(tmp_path / "queue.json")
        runner = build_runner(
            _cfg(tmp_path), mgr, history, store, output_dir=tmp_path / "out"
        )

        runner.download(
            {
                "segments": ["https://cdn.example/segment.ts"],
                "stream_token": "opaque-test-token",
                "embed_referer": "https://embed.example/player",
            },
            tmp_path / "out.ts",
            "on@example.com",
        )

        assert captured["headers"]["X-Stream-Token"] == "opaque-test-token"
        assert captured["headers"]["Referer"] == "https://embed.example/player"
        assert captured["headers"]["Origin"] == "https://khdiamond.net"
        assert captured["use_ffmpeg_concat"] is True
        assert captured["keep_segments"] is False
        history.close()

    def test_interactive_help_and_exit(self, tmp_path, capsys):
        mgr = AccountManager(tmp_path / "accounts")
        mgr.add("alice@example.com", "topsecret")
        history = History(tmp_path / "history.db")
        store = QueueStore(tmp_path / "queue.json")
        answers = iter(["8", "9"])
        app = InteractiveApp(
            _cfg(tmp_path),
            mgr,
            history,
            store=store,
            input_func=lambda prompt: next(answers),
        )
        assert app.run() == 0
        out = capsys.readouterr().out
        assert "KHDIAMON HELP" in out
        assert "alice@example.com" not in out
        assert "topsecret" not in out
        assert "al***@example.com" in out
        assert "Goodbye." in out
        history.close()

    def test_interactive_browse_multi_select_and_queue_preview(
        self, tmp_path, monkeypatch, capsys
    ):
        import khdiamon.cli.interactive as ia

        movies = [
            Movie(f"Movie {i}", f"https://khdiamond.net/movies/m{i}/", year="2024")
            for i in range(1, 7)
        ]
        monkeypatch.setattr(ia, "fetch_catalog", lambda *a, **k: list(movies))
        mgr = AccountManager(tmp_path / "accounts")
        history = History(tmp_path / "history.db")
        store = QueueStore(tmp_path / "queue.json")
        answers = iter(["1", "v", "s 1,3-4", "q", "9"])
        app = InteractiveApp(
            _cfg(tmp_path),
            mgr,
            history,
            store=store,
            session_factory=lambda account: object(),
            input_func=lambda prompt: next(answers),
            page_size=3,
        )
        assert app.run() == 0
        out = capsys.readouterr().out
        assert "Discovering the complete catalog" in out
        assert "page 1/2" in out
        assert "QUEUE PREVIEW" in out
        assert "queued 3 movie(s)" in out
        assert [item.movie_id for item in store.items] == ["m1", "m3", "m4"]
        history.close()

    def test_interactive_search_select_all(self, tmp_path, monkeypatch, capsys):
        import khdiamon.cli.interactive as ia

        movies = [
            Movie("Found A", "https://khdiamond.net/movies/fa/"),
            Movie("Found B", "https://khdiamond.net/movies/fb/"),
        ]
        calls = []

        def fake_search(session, query, timeout=30):
            calls.append(query)
            return list(movies)

        monkeypatch.setattr(ia, "search_catalog", fake_search)
        mgr = AccountManager(tmp_path / "accounts")
        history = History(tmp_path / "history.db")
        store = QueueStore(tmp_path / "queue.json")
        answers = iter(["2", "found", "s all", "q", "9"])
        app = InteractiveApp(
            _cfg(tmp_path),
            mgr,
            history,
            store=store,
            session_factory=lambda account: object(),
            input_func=lambda prompt: next(answers),
        )
        assert app.run() == 0
        assert calls == ["found"]
        assert [item.movie_id for item in store.items] == ["fa", "fb"]
        history.close()

    def test_launcher_runs_version_without_network(self):
        root = Path(__file__).resolve().parents[2]
        result = subprocess.run(
            [sys.executable, str(root / "main.py"), "--version"],
            cwd=root,
            capture_output=True,
            text=True,
            timeout=60,
        )
        assert result.returncode == 0
        assert "kh" in result.stdout.lower()
        assert result.stderr == ""
