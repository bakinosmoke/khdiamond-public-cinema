"""Multi-account manager for Khdiamon Downloader Premium.

Responsibilities:
  * Account lifecycle and metadata persistence.
  * Enabled/disabled pool membership and explicit account selection.
  * Credential-file attachment with external passwords kept in memory.
  * Optional account validation and basic login-health counters.

Queue rotation and download concurrency are managed by ``QueueRunner``;
this manager does not provide cross-process locking or per-account sessions.

No Telegram auth, no telethon sessions, no credentials copied into artifacts.
"""

from __future__ import annotations

import configparser
import json
import logging
import shutil
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

logger = logging.getLogger("khdiamon.accounts")

import builtins

from khdiamon.security import (
    atomic_write_text,
    mask_email,
    secure_permissions,
)

try:
    from khdiamon.network import _login_cached
except ImportError:  # pragma: no cover - direct module run
    from network import _login_cached  # type: ignore[no-redef]


def _fmt_email(email: str) -> str:
    """Backward-compatible alias for :func:`khdiamon.security.mask_email`."""
    return mask_email(email)


class AccountNotFoundError(KeyError):
    pass


@dataclass
class Account:
    email: str
    # repr=False keeps accidental debug prints of the dataclass from leaking it.
    password: str = field(default="", repr=False)
    validated: bool = False
    status: str = "unknown"  # unknown | valid | invalid | logged_out
    first_login: str | None = None
    last_login: str | None = None
    consecutive_failures: int = 0
    total_auths: int = 0
    last_error: str | None = None
    # Account-pool participation.  Disabled accounts are never selected.
    enabled: bool = True
    # External accounts are read from accounts.txt; their password is kept in
    # memory only and is never copied into accounts.json.
    external: bool = False

    def ratio(self) -> float:
        return self.total_auths / max(1, self.total_auths + self.consecutive_failures)


@dataclass
class AccountState:
    """Persistent per-account download state."""
    account: str
    last_status: str = "idle"
    last_result: str | None = None
    last_size_mb: float | None = None
    last_post: str | None = None
    updates: list[dict] = field(default_factory=list)

    def record(self, status: str, result: str | None = None,
               size_mb: float | None = None, post: str | None = None) -> None:
        self.last_status = status
        self.last_result = result
        self.last_size_mb = size_mb
        self.last_post = post
        self.updates.append({
            "ts": datetime.now().isoformat(),
            "status": status,
            "result": result,
            "size_mb": size_mb,
            "post": post,
        })


# FIX: helper to safely reconstruct Account from persisted JSON, ignoring
# unknown keys so the store survives schema evolution (new fields added in
# future versions won't crash older/newer readers).
def _account_from_dict(data: dict) -> Account:
    known = {f.name for f in Account.__dataclass_fields__.values()}  # type: ignore[attr-defined]
    filtered = {k: v for k, v in data.items() if k in known}
    return Account(**filtered)  # type: ignore[arg-type]


def _account_state_from_dict(data: dict) -> AccountState:
    known = {f.name for f in AccountState.__dataclass_fields__.values()}  # type: ignore[attr-defined]
    filtered = {k: v for k, v in data.items() if k in known}
    return AccountState(**filtered)  # type: ignore[arg-type]


class AccountManager:
    """Manages a directory of independent accounts and their state."""

    def __init__(self, manager_path: Path):
        self._path = manager_path
        self._config_path = self._path.parent / "config.ini"
        self._path.mkdir(parents=True, exist_ok=True)
        # Best-effort only: shared storage may ignore mode bits.
        if not secure_permissions(self._path, 0o700):
            logger.warning("account directory permissions could not be restricted")
        self._accounts: dict[str, Account] = {}
        self._state: dict[str, AccountState] = {}
        self._load()

    def _state_file(self) -> Path:
        return self._path / "accounts.json"

    def _load(self) -> None:
        f = self._state_file()
        if f.exists():
            try:
                raw = json.loads(f.read_text(encoding="utf-8"))
            except (OSError, ValueError) as exc:
                backup = f.with_name(
                    f"{f.name}.corrupt-{datetime.now():%Y%m%d%H%M%S}"
                )
                try:
                    shutil.copy2(f, backup)
                    secure_permissions(backup, 0o600)
                    logger.warning("corrupt account state preserved at %s", backup.name)
                except OSError:
                    logger.error("account state is corrupt and backup failed: %s", exc)
                raw = None
            if isinstance(raw, dict):
                # FIX: use safe constructors that tolerate unknown/extra keys
                # so a JSON written by a newer version doesn't crash an older
                # reader with a TypeError on unexpected keyword arguments.
                for email, a in raw.get("accounts", {}).items():
                    if isinstance(a, dict):
                        try:
                            self._accounts[email] = _account_from_dict(a)
                        except Exception:
                            logger.warning("skipping corrupt account entry for %s", mask_email(email))
                for email, s in raw.get("state", {}).items():
                    if isinstance(s, dict):
                        try:
                            self._state[email] = _account_state_from_dict(s)
                        except Exception:
                            logger.warning("skipping corrupt state entry for %s", mask_email(email))
            if not secure_permissions(f, 0o600):
                logger.warning("account state file permissions could not be restricted")

    def _save(self) -> None:
        accounts = {}
        for email, account in self._accounts.items():
            data = dict(account.__dict__)
            if account.external:
                # Never duplicate credentials from the external source file.
                data.pop("password", None)
            accounts[email] = data
        raw = {
            "accounts": accounts,
            "state": {email: s.__dict__ for email, s in self._state.items()},
        }
        atomic_write_text(self._state_file(), json.dumps(raw, indent=2) + "\n", 0o600)

    # -- CRUD -------------------------------------------------------------
    def add(self, email: str, password: str = "") -> Account:
        email = email.strip()
        acc = self._accounts.get(email)
        if acc is None:
            acc = Account(email=email, password=password.strip())
            self._accounts[email] = acc
        else:
            acc.password = password.strip()
            acc.external = False
        self._state.setdefault(acc.email, AccountState(account=acc.email))
        self._save()
        return acc

    def attach_credentials_file(self, path: Path, reconcile: bool = True) -> int:
        """Attach an ``email:password`` file as the plaintext credential source.

        External passwords stay in memory and are *never* copied into the
        manager JSON.  Account metadata (enabled/validation/health) is what is
        persisted, so the source file remains the single credential copy.
        """
        source = Path(path)
        if not source.exists():
            return 0
        if not secure_permissions(source, 0o600):
            logger.warning("credentials file permissions could not be restricted")
        pairs = load_accounts_file(source)
        seen = set()
        for email, password in pairs:
            seen.add(email)
            acc = self._accounts.get(email)
            if acc is None:
                acc = Account(email=email, password=password, external=True)
                self._accounts[email] = acc
            elif acc.external or not acc.password:
                acc.password = password
                acc.external = True
            self._state.setdefault(email, AccountState(account=email))
        if reconcile:
            for email in [e for e, a in self._accounts.items()
                          if a.external and e not in seen]:
                self._accounts.pop(email, None)
                self._state.pop(email, None)
        self._save()
        return len(pairs)

    def remove(self, email: str) -> None:
        self._accounts.pop(email, None)
        self._state.pop(email, None)
        self._save()

    def list(self) -> builtins.list[Account]:
        return list(self._accounts.values())

    def eligible(self) -> builtins.list[Account]:
        """Accounts that may participate: enabled and holding a credential."""
        return [a for a in self._accounts.values() if a.enabled and a.password]

    def set_enabled(self, email: str, enabled: bool) -> bool:
        acc = self._accounts.get(email)
        if acc is None:
            return False
        acc.enabled = bool(enabled)
        self._save()
        return True

    def all_passwords(self) -> dict[str, str]:
        """Plaintext dump used ONLY by the CLI validator -- never logged."""
        return {a.email: a.password for a in self._accounts.values()}

    # -- selection --------------------------------------------------------
    def active(self) -> Account | None:
        primary = self._primary()
        if primary is not None:
            return primary
        return next(iter(self._accounts.values()), None)

    def _primary(self) -> Account | None:
        raw = self._config("primary", "")
        return self._accounts.get(raw)

    def set_primary(self, email: str) -> bool:
        if email not in self._accounts:
            return False
        self._config_set("primary", email)
        return True

    def use_account(self, email: str) -> Account | None:
        """Safely activate an account; switches primary and returns it."""
        if email not in self._accounts:
            return None
        self.set_primary(email)
        return self._accounts[email]

    def validate(self) -> Account:
        target = next(iter(self._accounts.values()), None)
        if target is None:
            raise AccountNotFoundError("no account configured")
        return self.validate_account(target.email)

    def validate_account(self, email: str) -> Account:
        target = self._accounts.get(email)
        if target is None:
            raise AccountNotFoundError(email)
        if not target.password:
            target.validated = False
            target.status = "invalid"
            target.last_error = "no credential attached"
            self._save()
            return target
        ok = _login_cached(target.email, target.password)
        target.validated = ok
        target.status = "valid" if ok else "invalid"
        target.last_error = None if ok else "login failed"
        target.last_login = datetime.now().isoformat()
        if ok:
            target.total_auths += 1
            target.consecutive_failures = 0
        else:
            target.consecutive_failures += 1
        self._save()
        return target

    def validate_all(self, only_enabled: bool = True) -> builtins.list[Account]:
        accounts = self.eligible() if only_enabled else self.list()
        return [self.validate_account(a.email) for a in accounts]

    # -- introspection helpers --------------------------------------------
    def login_ratio(self, email: str) -> float:
        acc = self._accounts.get(email)
        if acc is None:
            return 0.0
        return acc.ratio()

    def recommendation(self) -> Account | None:
        """Smart selection: highest auth ratio among validated accounts."""
        candidates = [a for a in self._accounts.values() if a.validated]
        if not candidates:
            if self._accounts:
                return self.active()
            return None
        return max(candidates, key=lambda a: a.ratio())

    def mark_auth(self, email: str, ok: bool) -> None:
        acc = self._accounts.get(email)
        if acc is None:
            return
        if ok:
            acc.validated = True
            acc.total_auths += 1
            acc.consecutive_failures = 0
            acc.status = "valid"
        else:
            acc.validated = False
            acc.consecutive_failures += 1
            acc.status = "logged_out"
        acc.last_login = datetime.now().isoformat()
        acc.last_error = None if ok else "login failed"
        self._save()

    # -- config helpers ---------------------------------------------------
    def _config(self, key: str, default: str) -> str:
        cfg = configparser.ConfigParser()
        cfg.read(str(self._config_path), encoding="utf-8")
        return cfg.get("accounts", key, fallback=default)

    def _config_set(self, key: str, value: str) -> None:
        cfg = configparser.ConfigParser()
        if self._config_path.exists():
            cfg.read(str(self._config_path), encoding="utf-8")
        if not cfg.has_section("accounts"):
            cfg.add_section("accounts")
        cfg.set("accounts", key, value)
        from io import StringIO

        output = StringIO()
        cfg.write(output)
        atomic_write_text(self._config_path, output.getvalue(), 0o600)


def load_accounts_file(path: Path) -> list[tuple[str, str]]:
    """Read ``email:password`` pairs, preserving the first duplicate."""
    if not path.exists():
        return []
    out: list[tuple[str, str]] = []
    seen = set()
    for line in path.read_text(encoding="utf-8", errors="ignore").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or ":" not in line:
            continue
        email, pw = line.split(":", 1)
        email = email.strip()
        if not email or email in seen:
            continue
        seen.add(email)
        out.append((email, pw.strip()))
    return out
