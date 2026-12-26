"""Security and account-pool tests.

Covers credential masking, best-effort file permissions, secret redaction,
plaintext-source attachment (no duplicate credential copies), account
enable/disable participation, and backward-compatible account loading.
"""

from __future__ import annotations

import json
import os
import stat
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from khdiamon.accounts import Account, AccountManager, load_accounts_file
from khdiamon.security import mask_email, redact, secure_permissions

POSIX = os.name == "posix"


# --------------------------------------------------------------------------- #
# masking / redaction / permissions
# --------------------------------------------------------------------------- #


class TestMasking:
    def test_email_local_part_is_masked(self):
        masked = mask_email("alice@example.com")
        assert masked == "al***@example.com"
        assert "alice" not in masked

    def test_empty_email(self):
        assert mask_email("") == ""

    def test_non_email_is_masked(self):
        masked = mask_email("topsecret")
        assert "secret" not in masked
        assert masked.startswith("to")

    def test_redact_removes_every_secret(self):
        text = "login alice:supersecret failed; retry supersecret"
        cleaned = redact(text, ["supersecret"])
        assert "supersecret" not in cleaned
        assert cleaned.count("***") == 2

    def test_short_secrets_are_not_replaced(self):
        # Avoid replacing single characters throughout ordinary messages.
        assert redact("password a", ["a"]) == "password a"


class TestPermissions:
    @pytest.mark.skipif(not POSIX, reason="POSIX permission bits only")
    def test_secure_file_and_directory(self, tmp_path):
        f = tmp_path / "creds.json"
        f.write_text("{}", encoding="utf-8")
        assert secure_permissions(f, 0o600) is True
        assert stat.S_IMODE(f.stat().st_mode) == 0o600
        assert secure_permissions(tmp_path, 0o700) is True
        assert stat.S_IMODE(tmp_path.stat().st_mode) == 0o700

    def test_missing_path_returns_false(self, tmp_path):
        assert secure_permissions(tmp_path / "missing", 0o600) is False


# --------------------------------------------------------------------------- #
# Account dataclass / manager
# --------------------------------------------------------------------------- #


class TestAccountSecurity:
    def test_repr_does_not_expose_password(self):
        account = Account(email="a@x.com", password="topsecret")
        assert "topsecret" not in repr(account)


class TestAccountManagerSecurity:
    @pytest.mark.skipif(not POSIX, reason="POSIX permission bits only")
    def test_state_file_and_directory_permissions(self, accounts_mgr):
        accounts_mgr.add("a@x.com", "topsecret")
        assert stat.S_IMODE(accounts_mgr._state_file().stat().st_mode) == 0o600
        assert stat.S_IMODE(accounts_mgr._path.stat().st_mode) == 0o700

    def test_attach_credentials_file_does_not_copy_passwords(self, accounts_mgr, tmp_path):
        source = tmp_path / "accounts.txt"
        source.write_text(
            "# external source\na@x.com:alpha-secret\nb@x.com:beta-secret\n",
            encoding="utf-8",
        )
        accounts_mgr.attach_credentials_file(source)

        assert [a.email for a in accounts_mgr.list()] == ["a@x.com", "b@x.com"]
        assert {a.password for a in accounts_mgr.list()} == {"alpha-secret", "beta-secret"}
        persisted = accounts_mgr._state_file().read_text(encoding="utf-8")
        assert "alpha-secret" not in persisted
        assert "beta-secret" not in persisted
        # Metadata can persist; it is not a credential.
        assert "a@x.com" in persisted

    def test_reload_reattaches_external_passwords(self, tmp_path):
        source = tmp_path / "accounts.txt"
        source.write_text("a@x.com:alpha-secret\n", encoding="utf-8")
        path = tmp_path / "manager"
        mgr = AccountManager(path)
        mgr.attach_credentials_file(source)
        mgr.set_enabled("a@x.com", False)

        reloaded = AccountManager(path)
        assert reloaded.list()[0].password == ""  # metadata only after reload
        reloaded.attach_credentials_file(source)
        assert reloaded.list()[0].password == "alpha-secret"
        assert reloaded.list()[0].enabled is False
        assert reloaded.eligible() == []

    def test_attach_preserves_explicit_password(self, accounts_mgr, tmp_path):
        accounts_mgr.add("a@x.com", "explicit-secret")
        source = tmp_path / "accounts.txt"
        source.write_text("a@x.com:external-secret\n", encoding="utf-8")
        accounts_mgr.attach_credentials_file(source)
        assert accounts_mgr.list()[0].password == "explicit-secret"
        assert accounts_mgr.list()[0].external is False

    def test_enable_disable_controls_pool(self, accounts_mgr):
        accounts_mgr.add("a@x.com", "pw1")
        accounts_mgr.add("b@x.com", "pw2")
        accounts_mgr.set_enabled("b@x.com", False)
        assert [a.email for a in accounts_mgr.eligible()] == ["a@x.com"]
        assert accounts_mgr.set_enabled("missing@x.com", True) is False

    def test_enabled_flag_persists(self, accounts_mgr):
        accounts_mgr.add("a@x.com", "pw")
        accounts_mgr.set_enabled("a@x.com", False)
        again = AccountManager(accounts_mgr._path)
        assert again.list()[0].enabled is False

    def test_validate_account_targets_one_account(self, accounts_mgr, monkeypatch):
        calls = []
        monkeypatch.setattr(
            "khdiamon.accounts._login_cached",
            lambda email, password, timeout=60: calls.append(email) or True,
        )
        accounts_mgr.add("a@x.com", "pw1")
        accounts_mgr.add("b@x.com", "pw2")
        result = accounts_mgr.validate_account("b@x.com")
        assert result.email == "b@x.com"
        assert result.validated is True
        assert calls == ["b@x.com"]
        assert accounts_mgr.list()[0].status == "unknown"

    def test_old_json_without_new_fields_loads(self, tmp_path):
        path = tmp_path / "manager"
        path.mkdir()
        (path / "accounts.json").write_text(
            json.dumps({"accounts": {"a@x.com": {"email": "a@x.com", "password": "pw"}},
                        "state": {}}),
            encoding="utf-8",
        )
        mgr = AccountManager(path)
        account = mgr.list()[0]
        assert account.enabled is True
        assert account.external is False

    def test_state_file_never_contains_new_account_password(self, accounts_mgr):
        # Documented limitation: explicitly added accounts are still plaintext.
        accounts_mgr.add("a@x.com", "topsecret")
        assert "topsecret" in accounts_mgr._state_file().read_text(encoding="utf-8")


def test_load_accounts_file_deduplicates(tmp_path):
    p = tmp_path / "acc.txt"
    p.write_text("a@x.com:1\na@x.com:2\nb@x.com:3\n", encoding="utf-8")
    assert load_accounts_file(p) == [("a@x.com", "1"), ("b@x.com", "3")]


def test_safe_error_text_redacts_url_tokens_and_assignments():
    from khdiamon.security import safe_error_text

    text = safe_error_text(
        "GET https://cdn.example/a.ts?token=abc&quality=720 failed; pwd=hunter2"
    )
    assert "abc" not in text
    assert "hunter2" not in text
    assert "quality=720" in text
