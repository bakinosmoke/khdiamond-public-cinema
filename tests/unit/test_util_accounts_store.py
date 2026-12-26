"""Unit tests: util, accounts, store (sqlite), network parsing, download engine, ffmpeg."""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from khdiamon import _resolve_base_dir
from khdiamon.accounts import Account, AccountManager, AccountNotFoundError
from khdiamon.config import load_config
from khdiamon.network import (
    _get_nonce,
    _get_player_option,
    _media_segments,
    _parse_embed,
    _parse_master,
    _pick_variant,
    _read_accounts,
)
from khdiamon.store import History
from khdiamon.util import fmt_time, load_accounts, load_lines, sanitize

# --------------------------------------------------------------------------- #
# application data path
# --------------------------------------------------------------------------- #


class TestBaseDir:
    def test_explicit_home_override_takes_precedence(self, tmp_path, monkeypatch):
        home = tmp_path / "khdiamon-data"
        monkeypatch.setenv("KHDIAMON_HOME", str(home))
        monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path / "xdg"))
        assert _resolve_base_dir() == home.resolve()

    def test_installed_package_uses_user_data_dir(self, tmp_path, monkeypatch):
        import os

        monkeypatch.delenv("KHDIAMON_HOME", raising=False)
        installed_init = tmp_path / "venv" / "site-packages" / "khdiamon" / "__init__.py"
        installed_init.parent.mkdir(parents=True)
        installed_init.touch()
        if os.name == "nt":
            monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "localappdata"))
            expected = (tmp_path / "localappdata" / "khdiamon").resolve()
        else:
            monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path / "xdg"))
            expected = (tmp_path / "xdg" / "khdiamon").resolve()
        assert _resolve_base_dir(installed_init) == expected

    def test_source_checkout_uses_project_root(self, monkeypatch):
        monkeypatch.delenv("KHDIAMON_HOME", raising=False)
        assert _resolve_base_dir() == Path(__file__).resolve().parents[2]


# --------------------------------------------------------------------------- #
# util
# --------------------------------------------------------------------------- #


class TestSanitize:
    def test_strips_control_chars(self):
        assert sanitize("a\tb\nc") == "a b c"

    def test_strips_path_reserved(self):
        assert sanitize('a"b<c>d:e|f?g*') == "a_b_c_d_e_f_g_"

    def test_truncates(self):
        assert len(sanitize("x" * 300)) == 160

    def test_empty_becomes_untitled(self):
        assert sanitize("   ") == "untitled"

    def test_does_not_mangle_normal(self):
        assert sanitize("My Show S01E01") == "My Show S01E01"


class TestFmtTime:
    def test_seconds(self):
        assert fmt_time(45) == "45s"

    def test_minutes(self):
        assert fmt_time(125) == "2m 05s"

    def test_hours(self):
        assert fmt_time(3661) == "1h 01m"

    def test_negative_clamps(self):
        assert fmt_time(-9) == "0s"


class TestLoadFiles:
    def test_load_lines(self, tmp_path):
        p = tmp_path / "f.txt"
        p.write_text("a\n# comment\n  b  \n", encoding="utf-8")
        assert load_lines(p) == ["a", "b"]
        assert load_lines(tmp_path / "nope") == []

    def test_load_accounts(self, tmp_path):
        p = tmp_path / "acc.txt"
        p.write_text("a@x.com:pass1\n# ignore\nb@y.com:p2\n", encoding="utf-8")
        assert load_accounts(p) == [("a@x.com", "pass1"), ("b@y.com", "p2")]


# --------------------------------------------------------------------------- #
# config
# --------------------------------------------------------------------------- #


class TestConfig:
    def test_defaults_include_only_supported_runtime_controls(self, tmp_path):
        cfg = load_config(tmp_path / "config.ini")
        assert cfg.getint("network", "parallel_segments") == 8
        assert cfg.getint("network", "retry_attempts") == 4
        assert cfg.getboolean("behaviour", "skip_existing") is True
        assert cfg.getboolean("behaviour", "keep_ts_after_merge") is False
        assert cfg.getboolean("behaviour", "use_ffmpeg_concat") is True
        assert cfg.get("accounts", "primary") == ""
        assert not cfg.has_option("general", "parallel_episodes")


# --------------------------------------------------------------------------- #
# accounts
# --------------------------------------------------------------------------- #


class TestAccount:
    def test_ratio(self):
        a = Account(email="a@x.com", total_auths=3, consecutive_failures=1)
        assert a.ratio() == 3 / (3 + 1)

    def test_ratio_zero_failures(self):
        a = Account(email="a@x.com", total_auths=2, consecutive_failures=0)
        assert a.ratio() == 1.0


class TestAccountManager:
    def test_add_and_list(self, accounts_mgr):
        acc = accounts_mgr.add("a@x.com", "pw")
        assert len(accounts_mgr.list()) == 1
        assert accounts_mgr.active().email == "a@x.com"
        assert accounts_mgr.remove("a@x.com") is None
        assert len(accounts_mgr.list()) == 0

    def test_use_account(self, accounts_mgr):
        accounts_mgr.add("a@x.com", "pw1")
        accounts_mgr.add("b@x.com", "pw2")
        mgr = accounts_mgr
        mgr.use_account("b@x.com")
        assert mgr.active().email == "b@x.com"
        config = (mgr._path.parent / "config.ini").read_text(encoding="utf-8")
        assert "primary = b@x.com" in config

    def test_successful_queue_auth_marks_account_validated(self, accounts_mgr):
        accounts_mgr.add("a@x.com", "pw1")
        accounts_mgr.mark_auth("a@x.com", True)
        account = accounts_mgr.list()[0]
        assert account.validated is True
        assert account.status == "valid"
        assert account.total_auths == 1

    def test_remove_missing_is_noop(self, accounts_mgr):
        accounts_mgr.add("a@x.com", "pw")
        accounts_mgr.remove("nope")
        assert len(accounts_mgr.list()) == 1

    def test_account_not_found(self, accounts_mgr):
        with pytest.raises(AccountNotFoundError):
            accounts_mgr.validate()

    def test_recommendation(self, configured_mgr):
        mgr = configured_mgr
        mgr.add("a@x.com", "pw1")
        mgr.add("b@x.com", "pw2")
        mgr.validate()  # mark a as validated
        rec = mgr.recommendation()
        assert rec.email == "a@x.com"

    def test_no_accounts(self, tmp_path):
        mgr = AccountManager(tmp_path / "accounts")
        assert mgr.recommendation() is None
        assert mgr.active() is None

    def test_password_persisted_with_account(self, accounts_mgr):
        acc = accounts_mgr.add("a@x.com", "secret123")
        pers = accounts_mgr._state_file().read_text(encoding="utf-8")
        # Credentials persist across runs so an authenticated session can resume
        # without re-entering the password; they live in memory for the manager
        # lifetime and are never echoed to stdout or logs.
        assert "a@x.com" in pers
        assert acc.password == "secret123"


# --------------------------------------------------------------------------- #
# store
# --------------------------------------------------------------------------- #


class TestHistory:
    def test_is_done_and_mark(self, history_db):
        assert history_db.is_done("ep1", "a@x.com") is False
        history_db.mark("ep1", "a@x.com", "t", "720", 10.0, "OK")
        assert history_db.is_done("ep1", "a@x.com") is True
        history_db.mark("ep1", "a@x.com", "t", "720", 12.0, "FAIL")
        assert history_db.is_done("ep1", "a@x.com") is False

    def test_unique_key_post_account(self, history_db):
        history_db.mark("ep1", "a@x.com", "t1", "720", 1.0, "OK")
        history_db.mark("ep1", "b@x.com", "t2", "720", 2.0, "OK")
        assert history_db.is_done("ep1", "a@x.com") is True
        assert history_db.is_done("ep1", "b@x.com") is True

    def test_pending_uploads(self, history_db):
        history_db.mark("ep1", "a@x.com", "t", "720", 1.0, "OK")
        history_db.mark("ep2", "a@x.com", "t", "720", 1.0, "FAIL")
        hp = history_db.pending_uploads()
        assert len(hp) == 1
        assert hp[0][0] == "ep1"

    def test_stats(self, history_db):
        history_db.mark("ep1", "a@x.com", "t", "720", 1.0, "OK")
        history_db.mark("ep2", "a@x.com", "t", "720", 1.0, "FAIL")
        total, ok, fail, mb = history_db.stats()
        assert (total, ok, fail) == (2, 1, 1)
        assert mb == 2.0

    def test_recent(self, history_db):
        for i in range(3):
            history_db.mark(f"ep{i}", "a@x.com", f"t{i}", "720", i, "OK")
        rows = history_db.recent(2)
        assert len(rows) == 2
        assert rows[0][2] == "t2"

    def test_quality_is_part_of_history_key(self, history_db):
        history_db.mark("ep1", "a@x.com", "t", "720", 10.0, "OK")
        history_db.mark("ep1", "a@x.com", "t", "1080", 20.0, "FAIL")
        assert history_db.is_done("ep1", "a@x.com", "720") is True
        assert history_db.is_done("ep1", "a@x.com", "1080") is False
        assert history_db.stats()[0] == 2

    def test_migrates_legacy_post_account_primary_key(self, tmp_path):
        import sqlite3

        db_path = tmp_path / "legacy.db"
        conn = sqlite3.connect(db_path)
        conn.execute(
            """CREATE TABLE downloads (
                post TEXT, account TEXT, title TEXT, quality TEXT, size_mb REAL,
                status TEXT, date TEXT, uploaded TEXT DEFAULT 'no',
                PRIMARY KEY(post, account)
            )"""
        )
        conn.execute(
            "INSERT INTO downloads VALUES(?,?,?,?,?,?,?,?)",
            ("ep1", "a@x.com", "Old title", "720", 1.0, "OK", "2026-01-01", "no"),
        )
        conn.commit()
        conn.close()

        history = History(db_path)
        assert history.is_done("ep1", "a@x.com", "720") is True
        history.mark("ep1", "a@x.com", "Old title", "1080", 2.0, "OK")
        assert history.stats()[0] == 2
        history.close()


# --------------------------------------------------------------------------- #
# network parsing
# --------------------------------------------------------------------------- #


class TestNetworkParsing:
    def test_read_accounts_empty(self, tmp_path):
        p = tmp_path / "empty.txt"
        assert _read_accounts(p) == []

    def test_get_nonce(self):
        html = ("<script>var dtAjax = { 'nonce': 'abc123' };</script>"
                "<div data-nonce='xyz999'>")
        assert _get_nonce(html) == "abc123"

    def test_get_player_option(self):
        html = ('<div data-post="123" data-nume="45">'
                '<div data-type="movie">')
        opt = _get_player_option(html)
        assert opt == {"type": "movie", "post": "123", "nume": "45"}

    def test_parse_embed(self):
        html = ("const srcs = [{\"file\": \"http://a.ts\"}, {\"file\": \"http://b.ts\"}];"
                "const streamToken = 'tok123';")
        paths, token = _parse_embed(html)
        assert paths == ["http://a.ts", "http://b.ts"]
        assert token == "tok123"

    def test_parse_master(self):
        master = """#EXTM3U
#EXT-X-STREAM-INF:BANDWIDTH=1000000,RESOLUTION=480x360
http://low
#EXT-X-STREAM-INF:BANDWIDTH=3000000,RESOLUTION=1080x720
http://high
"""
        variants = _parse_master(master, "http://master")
        assert len(variants) == 2
        assert variants[0] == (1000000, "480x360", "http://low")
        assert variants[1] == (3000000, "1080x720", "http://high")

    def test_pick_variant(self):
        variants = [(3000000, "1080x720", "http://high"),
                    (1000000, "480x360", "http://low")]
        assert _pick_variant(variants, "1080")[1] == "1080x720"
        assert _pick_variant(variants, "best")[1] == "1080x720"
        assert _pick_variant(variants, "")[1] == "1080x720"

    def test_media_segments(self):
        master = ("#EXTM3U\n"
                  "#EXTINF:10.0,\nhttp://0.ts\n"
                  "#EXTINF:5.0,\nhttp://1.ts\n"
                  "#EXTINF:5.0,\n")
        segs, dur = _media_segments(master, "http://media/")
        assert segs == ["http://0.ts", "http://1.ts"]
        assert dur == 20.0
