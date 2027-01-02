"""SessionPool — reusable authenticated HTTP sessions per account with encrypted cookie persistence.

Keeps one authenticated session per account alive in memory and persists session
cookies in the AES-256-GCM ``EncryptedVault`` so restarts can restore valid
sessions without re-authenticating on every run.

Secrets are resolved through :class:`CredentialResolver` (encrypted vault first,
legacy ``accounts.txt`` fallback). No password, cookie, or token is ever written
to SQLite or logs.
"""

from __future__ import annotations

import logging
import threading
from collections.abc import Callable
from pathlib import Path

from khdiamon.accounts import load_accounts_file
from khdiamon.core.models import (
    Account,
    AccountSessionMetadata,
    SessionStatus,
    hash_identifier,
    utc_now,
)
from khdiamon.network import (
    LOGIN_URL,
    AuthenticationError,
    _build_session,
    make_session,
)

logger = logging.getLogger("khdiamon.core.accounts.session_pool")


def _extract_cookies(session) -> dict[str, str]:
    jar = getattr(session, "cookies", None)
    if jar is None:
        return {}
    if isinstance(jar, dict):
        return {str(k): str(v) for k, v in jar.items() if k and v is not None}
    get_dict = getattr(jar, "get_dict", None)
    if callable(get_dict):
        try:
            raw = get_dict()
            if isinstance(raw, dict):
                return {str(k): str(v) for k, v in raw.items() if k and v is not None}
        except Exception:  # noqa: BLE001
            pass
    items = getattr(jar, "items", None)
    if callable(items):
        try:
            return {str(k): str(v) for k, v in items() if k and v is not None}
        except Exception:  # noqa: BLE001
            pass
    return {}


def _apply_cookies(session, cookies: dict[str, str]) -> None:
    jar = getattr(session, "cookies", None)
    if jar is None or not cookies:
        return
    if isinstance(jar, dict):
        jar.update(cookies)
        return
    setter = getattr(jar, "set", None)
    if callable(setter):
        for k, v in cookies.items():
            try:
                setter(k, v, domain="khdiamond.net", path="/")
            except TypeError:
                setter(k, v)
        return
    updater = getattr(jar, "update", None)
    if callable(updater):
        updater(cookies)


def _default_validate_session(session, timeout: int) -> bool:
    """Lightweight check that restored cookies still represent an authenticated session."""
    try:
        try:
            resp = session.get(LOGIN_URL, timeout=timeout, allow_redirects=False)
        except TypeError:
            resp = session.get(LOGIN_URL, timeout=timeout)
    except Exception:  # noqa: BLE001
        return False
    status = getattr(resp, "status_code", 0)
    if status != 200:
        return False
    html = str(getattr(resp, "text", "") or "")
    if "dooplay_login" in html:
        return False
    return True


def _close_quietly(session) -> None:
    close = getattr(session, "close", None)
    if callable(close):
        try:
            close()
        except Exception:  # noqa: BLE001
            pass


class CredentialResolver:
    """Resolve an account's real ``(email, password)`` without exposing secrets."""

    def __init__(
        self,
        vault=None,
        *,
        accounts_file: Path | str | None = None,
    ):
        self.vault = vault
        self.accounts_file = (
            Path(accounts_file).expanduser() if accounts_file is not None else None
        )

    def resolve(self, account: Account) -> tuple[str, str] | None:
        # 1. Encrypted vault (preferred).
        if self.vault is not None and account.vault_ref:
            try:
                creds = self.vault.get_credentials(account.vault_ref)
            except Exception as exc:  # noqa: BLE001 — never leak vault errors
                logger.warning("vault credential read failed: %s", type(exc).__name__)
                creds = None
            if creds:
                return creds

        # 2. Legacy external accounts.txt (read-only, matched by email hash).
        if self.accounts_file is not None and self.accounts_file.is_file():
            try:
                for email, password in load_accounts_file(self.accounts_file):
                    if hash_identifier(email) == account.email_hash and password:
                        return email, password
            except OSError as exc:
                logger.warning("accounts file read failed: %s", type(exc).__name__)

        return None

    def store(self, account: Account, email: str, password: str) -> str | None:
        """Persist credentials into the encrypted vault; return the vault ref."""
        if self.vault is None or not account.vault_ref:
            return None
        return self.vault.store_credentials(account.vault_ref, email, password)

    def delete(self, account: Account) -> bool:
        if self.vault is None or not account.vault_ref:
            return False
        try:
            return self.vault.delete_entry(account.vault_ref)
        except Exception:  # noqa: BLE001
            return False


class SessionPool:
    """Reusable authenticated session cache with optional encrypted cookie persistence."""

    def __init__(
        self,
        credential_resolver: CredentialResolver | None = None,
        *,
        vault=None,
        account_repo=None,
        timeout: int = 60,
        session_factory: Callable | None = None,
        session_builder: Callable | None = None,
        session_validator: Callable | None = None,
    ):
        self._resolver = credential_resolver
        self._vault = vault if vault is not None else getattr(credential_resolver, "vault", None)
        self._account_repo = account_repo
        self._timeout = int(timeout)
        self._session_factory = session_factory or make_session
        self._session_builder = session_builder or _build_session
        self._session_validator = session_validator or _default_validate_session
        self._sessions: dict[str, object] = {}
        self._lock = threading.RLock()

    @property
    def vault(self):
        return self._vault

    @property
    def credential_resolver(self) -> CredentialResolver | None:
        return self._resolver

    @staticmethod
    def cookie_vault_ref(account_id: str) -> str:
        return f"sess:{account_id}"

    def _record_session_meta(
        self,
        account_id: str,
        *,
        status: SessionStatus,
        vault_key_ref: str | None = None,
        failure_reason: str | None = None,
    ) -> None:
        if self._account_repo is None:
            return
        now = utc_now()
        try:
            self._account_repo.upsert_session(
                AccountSessionMetadata(
                    account_id=account_id,
                    status=status,
                    vault_key_ref=vault_key_ref,
                    last_used_at=now if status == SessionStatus.ACTIVE else None,
                    last_verified_at=now if status == SessionStatus.ACTIVE else None,
                    revoked_at=now if status == SessionStatus.REVOKED else None,
                    failure_reason=failure_reason,
                )
            )
        except Exception:  # noqa: BLE001 — non-secret metadata must not break session retrieval
            pass

    def _try_restore_session(self, account_id: str) -> object | None:
        if self._vault is None:
            return None
        sess_ref = self.cookie_vault_ref(account_id)
        try:
            cookies = self._vault.get_cookies(sess_ref)
        except Exception as exc:  # noqa: BLE001
            logger.warning("vault session cookie read failed: %s", type(exc).__name__)
            return None
        if not cookies:
            return None

        session = None
        try:
            session = self._session_builder()
            _apply_cookies(session, cookies)
            if self._session_validator(session, self._timeout):
                self._record_session_meta(
                    account_id, status=SessionStatus.ACTIVE, vault_key_ref=sess_ref
                )
                return session
        except Exception:  # noqa: BLE001
            pass

        if session is not None:
            _close_quietly(session)
        try:
            self._vault.delete_entry(sess_ref)
        except Exception:  # noqa: BLE001
            pass
        self._record_session_meta(
            account_id,
            status=SessionStatus.EXPIRED,
            vault_key_ref=sess_ref,
            failure_reason="persisted session expired; re-authenticating",
        )
        return None

    def _persist_session_cookies(self, account_id: str, session: object) -> str | None:
        if self._vault is None:
            return None
        cookies = _extract_cookies(session)
        if not cookies:
            return None
        sess_ref = self.cookie_vault_ref(account_id)
        try:
            self._vault.store_cookies(sess_ref, cookies)
            return sess_ref
        except Exception as exc:  # noqa: BLE001
            logger.warning("vault session cookie write failed: %s", type(exc).__name__)
            return None

    def get_session(self, account: Account, account_id: str | None = None) -> object:
        """Return a reusable authenticated session for ``account``, restoring from vault when valid."""
        key = account_id or account.id
        with self._lock:
            session = self._sessions.get(key)
            if session is not None:
                return session

            restored = self._try_restore_session(key)
            if restored is not None:
                self._sessions[key] = restored
                return restored

            creds = (
                self._resolver.resolve(account)
                if self._resolver is not None
                else None
            )
            if creds is None:
                raise AuthenticationError(
                    f"no credential available for account {account.email_masked}"
                )
            email, password = creds
            session = self._session_factory(email, password, self._timeout)
            sess_ref = self._persist_session_cookies(key, session)
            self._record_session_meta(
                key, status=SessionStatus.ACTIVE, vault_key_ref=sess_ref
            )
            self._sessions[key] = session
            return session

    def invalidate(self, account_id: str) -> None:
        """Drop and close the cached session and remove persisted vault cookies."""
        with self._lock:
            session = self._sessions.pop(account_id, None)
        if session is not None:
            _close_quietly(session)
        if self._vault is not None:
            try:
                self._vault.delete_entry(self.cookie_vault_ref(account_id))
            except Exception:  # noqa: BLE001
                pass
        self._record_session_meta(
            account_id,
            status=SessionStatus.EXPIRED,
            failure_reason="session invalidated",
        )

    def close_all(self) -> None:
        with self._lock:
            sessions = list(self._sessions.values())
            self._sessions.clear()
        for session in sessions:
            _close_quietly(session)

    def __len__(self) -> int:
        with self._lock:
            return len(self._sessions)
