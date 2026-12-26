"""Integration tests: account workflow end-to-end, CLI command dispatch."""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from khdiamon.accounts import AccountManager, load_accounts_file
from khdiamon.cli.main import main as cli_main
from khdiamon.store import History


class TestAccountWorkflow:
    def test_add_validate_list_cycle(self, tmp_path, monkeypatch):
        mgr = AccountManager(tmp_path / "accounts")
        mgr.add("a@x.com", "pw1")
        mgr.add("b@x.com", "pw2")
        mgr.use_account("b@x.com")
        assert mgr.active().email == "b@x.com"
        assert mgr.set_primary("a@x.com") is True
        assert mgr.use_account("a@x.com").email == "a@x.com"
        # validate with stub
        monkeypatch.setattr("khdiamon.accounts._login_cached", lambda email, pw, timeout=60: True)
        v = mgr.validate()
        assert v.validated is True
        assert v.status == "valid"
        assert len(mgr.list()) == 2

    def test_load_accounts_file(self, tmp_path):
        p = tmp_path / "acc.txt"
        p.write_text("a@x.com:1234\n# comment\n  b@y.com:5678  \n", encoding="utf-8")
        assert load_accounts_file(p) == [("a@x.com", "1234"), ("b@y.com", "5678")]

    def test_remove_account(self, tmp_path):
        mgr = AccountManager(tmp_path / "accounts")
        mgr.add("a@x.com", "pw")
        mgr.remove("a@x.com")
        assert len(mgr.list()) == 0


class TestCliDispatch:
    def test_status_no_account(self, tmp_path, monkeypatch, capsys):
        monkeypatch.setattr("khdiamon.cli.main.BASE_DIR", tmp_path)
        monkeypatch.setattr("khdiamon.cli.main._mgr", lambda: AccountManager(tmp_path / ".accounts"))
        rc = cli_main(["status"])
        out = capsys.readouterr().out
        assert rc == 0
        assert "Active account" in out

    def test_download_no_account(self, tmp_path, monkeypatch, capsys):
        monkeypatch.setattr("khdiamon.cli.main.BASE_DIR", tmp_path)
        rc = cli_main(["download", "--url", "http://example.com/ep1"])
        out = capsys.readouterr().out
        assert "no account configured" in out


class TestStoreIntegration:
    def test_mark_concurrent_isolation(self, tmp_path):
        h1 = History(str(tmp_path / "a.db"))
        h2 = History(str(tmp_path / "b.db"))
        h1.mark("ep1", "a@x.com", "t", "720", 1.0, "OK")
        h2.mark("ep1", "b@x.com", "t", "720", 2.0, "OK")
        h1.close()
        h2.close()
        h1 = History(str(tmp_path / "a.db"))
        assert h1.is_done("ep1", "a@x.com")
        assert h1.is_done("ep1", "b@x.com") is False
        h1.close()
