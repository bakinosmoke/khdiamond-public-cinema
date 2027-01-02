"""AccountService and AccessMappingService — non-secret account metadata & confirmed-only assignment."""

from __future__ import annotations

import contextlib
from collections.abc import Sequence
from pathlib import Path

from khdiamon.accounts import load_accounts_file
from khdiamon.core.models import (
    AccessState,
    Account,
    AccountMediaAccess,
    AccountSessionMetadata,
    AccountStatus,
    SessionStatus,
    utc_now,
)
from khdiamon.core.models.account import normalize_provider, provider_identifier_hash
from khdiamon.network import login
from khdiamon.providers.sabayflix import sabayflix_login_verify
from khdiamon.storage.repositories import AccountRepository, DownloadJobRepository


class AccountService:
    """Manages authorized accounts and non-secret session metadata in SQLite.

    Passwords, cookies, and tokens are NEVER stored in SQLite. When a vault is
    supplied, credentials are persisted there under ``account.vault_ref``.
    """

    def __init__(self, account_repo: AccountRepository, vault=None):
        self.account_repo = account_repo
        self.vault = vault

    def enroll_account(
        self,
        email: str,
        password: str,
        *,
        provider: str = "khdiamond",
        label: str | None = None,
        enabled: bool = True,
        authorized: bool = True,
        max_concurrency: int = 1,
    ) -> Account:
        """Register an account (KhDiamond or SabayFlix) and store its credential in the encrypted vault."""
        prov = normalize_provider(provider)
        email = (email or "").strip()
        if prov == "khdiamond":
            if not email or "@" not in email:
                raise ValueError("a valid account identifier (email) is required")
        else:
            if not email or len(email) < 3:
                raise ValueError("a valid SabayFlix username, phone, or email is required")
        if not password:
            raise ValueError("a password is required to enroll an account")
        ident_hash = provider_identifier_hash(email, prov)
        if self.account_repo.is_blocked(ident_hash):
            raise ValueError(
                "this account is permanently blocked and cannot be re-enrolled; "
                "contact the operator to unblock it"
            )
        vault_ref = f"acct:{ident_hash}"
        account = self.register_account(
            email,
            provider=prov,
            label=label,
            vault_ref=vault_ref,
            enabled=enabled,
            authorized=authorized,
            max_concurrency=max_concurrency,
        )
        if self.vault is not None:
            self.vault.store_credentials(vault_ref, email, password)
        return account

    def enroll_accounts_batch(
        self,
        entries: Sequence[tuple[str, str, str | None]],
        *,
        provider: str = "khdiamond",
        enabled: bool = True,
        authorized: bool = True,
        max_concurrency: int = 1,
    ) -> tuple[list[Account], list[str]]:
        """Enroll many ``(email, password, label)`` accounts with one batched vault write."""
        prov = normalize_provider(provider)
        enrolled: list[Account] = []
        errors: list[str] = []
        vault_items: list[tuple[str, str, str]] = []
        for idx, (raw_email, raw_pw, raw_label) in enumerate(entries, start=1):
            email = (raw_email or "").strip()
            password = raw_pw or ""
            label = raw_label.strip() if raw_label and raw_label.strip() else None
            if prov == "khdiamond" and (not email or "@" not in email):
                errors.append(f"line {idx}: invalid email identifier")
                continue
            if prov != "khdiamond" and len(email) < 3:
                errors.append(f"line {idx}: invalid username/email identifier")
                continue
            if not password:
                errors.append(f"line {idx}: password is required")
                continue
            ident_hash = provider_identifier_hash(email, prov)
            if self.account_repo.is_blocked(ident_hash):
                errors.append(f"line {idx}: account is permanently blocked")
                continue
            vault_ref = f"acct:{ident_hash}"
            account = self.register_account(
                email,
                provider=prov,
                label=label,
                vault_ref=vault_ref,
                enabled=enabled,
                authorized=authorized,
                max_concurrency=max_concurrency,
            )
            enrolled.append(account)
            vault_items.append((vault_ref, email, password))
        if self.vault is not None and vault_items:
            self.vault.store_credentials_batch(vault_items)
        return enrolled, errors

    def register_account(
        self,
        email: str,
        *,
        provider: str = "khdiamond",
        label: str | None = None,
        vault_ref: str | None = None,
        enabled: bool = True,
        authorized: bool = True,
        max_concurrency: int = 1,
    ) -> Account:
        prov = normalize_provider(provider)
        email = (email or "").strip()
        if prov == "khdiamond":
            if not email or "@" not in email:
                raise ValueError("a valid account identifier (email) is required")
        elif len(email) < 3:
            raise ValueError("a valid account identifier is required")
        account = Account.from_identifier(
            email,
            provider=prov,
            label=label,
            vault_ref=vault_ref,
            enabled=enabled,
            authorized=authorized,
            max_concurrency=max_concurrency,
        )
        return self.account_repo.upsert_account(account)

    def register_accounts_file_metadata(self, path: Path | str) -> list[Account]:
        """Register non-secret account metadata from an ``email:password`` file.

        Passwords are NOT written to SQLite; the source file is read-only.
        """
        pairs = load_accounts_file(Path(path))
        registered: list[Account] = []
        for email, _password in pairs:
            if "@" in email:
                registered.append(
                    self.register_account(email, vault_ref="external:accounts.txt")
                )
        return registered

    def get_account(self, account_id: str) -> Account | None:
        return self.account_repo.get(account_id)

    def list_accounts(self, *, only_enabled: bool = False) -> list[Account]:
        return self.account_repo.list_accounts(only_enabled=only_enabled)

    def set_enabled(self, account_id: str, enabled: bool) -> Account | None:
        return self.account_repo.set_enabled(account_id, enabled)

    def record_auth_outcome(
        self,
        account_id: str,
        *,
        status: AccountStatus,
        error: str | None = None,
    ) -> Account | None:
        return self.account_repo.record_auth_result(
            account_id, status=status, error=error
        )

    def remove_account(self, account_id: str) -> bool:
        account = self.account_repo.get(account_id)
        email_hash = str(account.email_hash) if account is not None else None
        if account is not None and email_hash:
            reason = account.last_error or "removed by operator"
            self.account_repo.block_account(
                email_hash,
                reason=reason,
                source_account_id=account.id,
            )
        removed = self.account_repo.delete_account(account_id)
        if removed and account is not None:
            if self.vault is not None and account.vault_ref:
                with contextlib.suppress(Exception):
                    self.vault.delete_entry(account.vault_ref)
        return removed

    def verify_accounts_batch(self, account_ids: list[str] | None = None,
                              require_reauth: bool = True) -> dict[str, str]:
        """Verify each account by testing its credential against the site login.
        Returns {email: status} where status is 'valid', 'invalid', or 'error'.

        Invalid accounts are disabled and flagged NEEDS_REAUTH; they are never
        eligible for auto-assignment again until re-enrolled with valid creds.
        """
        results: dict[str, str] = {}
        accounts = self.list_accounts() if account_ids is None else [
            self.account_repo.get(aid) for aid in account_ids]
        for acc in accounts:
            if acc is None:
                continue
            creds = (
                self.vault.get_credentials(acc.vault_ref)
                if (self.vault is not None and acc.vault_ref)
                else None
            )
            email = creds[0] if creds else ""
            pw = creds[1] if creds else None
            key = email or acc.email_masked
            if not email or not pw:
                results[key] = "invalid"
                self.account_repo.record_auth_result(
                    acc.id, status=AccountStatus.NEEDS_REAUTH,
                    error="no credential on record")
                self.account_repo.set_enabled(acc.id, False)
                continue
            try:
                if getattr(acc, "provider", "khdiamond") == "sabayflix":
                    ok = sabayflix_login_verify(email, pw, timeout=20)
                else:
                    ok = login(email, pw, timeout=30)
            except Exception:
                results[key] = "error"
                self.account_repo.record_auth_result(
                    acc.id, status=AccountStatus.NEEDS_REAUTH,
                    error="verification request failed")
                self.account_repo.set_enabled(acc.id, False)
                continue
            if ok:
                results[key] = "valid"
                self.account_repo.record_auth_result(
                    acc.id, status=AccountStatus.VALID)
                self.account_repo.set_enabled(acc.id, True)
            else:
                results[key] = "invalid"
                self.account_repo.record_auth_result(
                    acc.id, status=AccountStatus.NEEDS_REAUTH,
                    error="login failed")
                self.account_repo.set_enabled(acc.id, False)
        return results

    def remove_invalid_accounts(self) -> int:
        """Delete all accounts flagged invalid/needs_reauth/disabled and purge vault entries.

        Every removed account is written to the blocked_accounts denylist first, so a
        later import of the same credentials cannot silently re-add it.
        """
        removed = 0
        for acc in self.list_accounts():
            st = getattr(acc.status, "value", str(acc.status))
            if st in (AccountStatus.NEEDS_REAUTH.value, AccountStatus.INVALID.value,
                      AccountStatus.DISABLED.value):
                if self.remove_account(acc.id):
                    removed += 1
        return removed

    def unblock_account(self, email_hash: str) -> bool:
        """Remove a permanent block so the account may be re-enrolled again."""
        return self.account_repo.unblock_account(email_hash)

    # ---- non-secret session metadata -------------------------------------

    def record_session_state(
        self,
        account_id: str,
        *,
        status: SessionStatus,
        vault_key_ref: str | None = None,
        expires_at: str | None = None,
        failure_reason: str | None = None,
        session_id: str | None = None,
    ) -> AccountSessionMetadata:
        now = utc_now()
        meta = AccountSessionMetadata(
            id=session_id or "",
            account_id=account_id,
            status=status,
            vault_key_ref=vault_key_ref,
            last_used_at=now if status == SessionStatus.ACTIVE else None,
            last_verified_at=now if status == SessionStatus.ACTIVE else None,
            expires_at=expires_at,
            revoked_at=now if status == SessionStatus.REVOKED else None,
            failure_reason=failure_reason,
        )
        saved = self.account_repo.upsert_session(meta)
        if status == SessionStatus.EXPIRED:
            self.account_repo.record_auth_result(
                account_id,
                status=AccountStatus.NEEDS_REAUTH,
                error=failure_reason or "session expired",
            )
        elif status == SessionStatus.ACTIVE:
            self.account_repo.record_auth_result(
                account_id, status=AccountStatus.VALID
            )
        return saved

    def latest_session(self, account_id: str) -> AccountSessionMetadata | None:
        return self.account_repo.latest_session(account_id)


class AccessMappingService:
    """Maintains movie/episode-to-account access mappings and automatic assignment.

    POLICY INVARIANT: Only accounts with independently observed access
    (``AccessState.CONFIRMED`` or ``AccessState.IN_LIBRARY``), enabled+authorized
    flags, and healthy/active session metadata may be automatically assigned.
    Never bypasses access restrictions or rotates to unmapped accounts.
    """

    ELIGIBLE_ACCESS_STATES = (AccessState.CONFIRMED, AccessState.IN_LIBRARY)

    def __init__(
        self,
        account_repo: AccountRepository,
        job_repo: DownloadJobRepository | None = None,
    ):
        self.account_repo = account_repo
        self.job_repo = job_repo

    def record_access(
        self,
        account_id: str,
        media_item_id: str,
        *,
        episode_id: str | None = None,
        access_state: AccessState = AccessState.CONFIRMED,
        evidence_source: str = "authorized_library_sync",
        observed_qualities: Sequence[str] = (),
        expires_at: str | None = None,
        denial_reason: str | None = None,
    ) -> AccountMediaAccess:
        return self.account_repo.upsert_access(
            AccountMediaAccess(
                account_id=account_id,
                media_item_id=media_item_id,
                episode_id=episode_id,
                access_state=access_state,
                evidence_source=evidence_source,
                observed_qualities=tuple(observed_qualities),
                expires_at=expires_at,
                denial_reason=denial_reason,
            )
        )

    def mark_entitlement_denied(
        self,
        account_id: str,
        media_item_id: str,
        *,
        episode_id: str | None = None,
        reason: str = "entitlement denied by source",
    ) -> AccountMediaAccess:
        return self.record_access(
            account_id,
            media_item_id,
            episode_id=episode_id,
            access_state=AccessState.DENIED,
            evidence_source="source_denial",
            denial_reason=reason,
        )

    def confirmed_mappings(
        self, media_item_id: str, *, episode_id: str | None = None
    ) -> list[AccountMediaAccess]:
        return self.account_repo.list_access_for_target(
            media_item_id, episode_id=episode_id, only_confirmed=True
        )

    def eligible_mappings(
        self, media_item_id: str, *, episode_id: str | None = None
    ) -> list[AccountMediaAccess]:
        """Return CONFIRMED or IN_LIBRARY mappings eligible for auto-assignment.

        For episodes, combines direct episode-level eligible mappings with
        parent series-level (``episode_id=None``) eligible mappings for accounts
        that do not have an explicit episode-level ``DENIED`` record.
        """
        direct = self.account_repo.list_access_for_target(
            media_item_id,
            episode_id=episode_id,
            states=self.ELIGIBLE_ACCESS_STATES,
        )
        if episode_id is None:
            return direct

        denied_accounts = {
            m.account_id
            for m in self.account_repo.list_access_for_target(
                media_item_id,
                episode_id=episode_id,
                states=(AccessState.DENIED,),
            )
        }
        seen_accounts = {m.account_id for m in direct}
        series_level = self.account_repo.list_access_for_target(
            media_item_id,
            episode_id=None,
            states=self.ELIGIBLE_ACCESS_STATES,
        )
        combined = list(direct)
        for mapping in series_level:
            if mapping.account_id in seen_accounts or mapping.account_id in denied_accounts:
                continue
            combined.append(mapping)
            seen_accounts.add(mapping.account_id)
        return combined

    def select_eligible_account(
        self,
        media_item_id: str,
        *,
        episode_id: str | None = None,
        require_active_session: bool = True,
    ) -> tuple[Account | None, str]:
        """Choose the best eligible account automatically using confirmed mappings only.

        Returns ``(account_or_none, reason_code)`` where reason_code is one of:
        ``ok``, ``no_confirmed_mapping``, ``needs_reauth``, ``account_disabled``,
        ``concurrency_saturated``.
        """
        mappings = self.eligible_mappings(media_item_id, episode_id=episode_id)
        if not mappings:
            return None, "no_confirmed_mapping"

        active_loads: dict[str, int] = (
            self.job_repo.active_count_by_account() if self.job_repo else {}
        )
        now = utc_now()

        candidates: list[tuple[int, float, int, str, Account]] = []
        saw_reauth = False
        saw_disabled = False
        saw_saturated = False

        for mapping in mappings:
            if mapping.expires_at and mapping.expires_at <= now:
                continue
            acc = self.account_repo.get(mapping.account_id)
            if acc is None:
                continue
            if not acc.enabled or not acc.authorized or acc.status == AccountStatus.DISABLED:
                saw_disabled = True
                continue
            if acc.status == AccountStatus.NEEDS_REAUTH:
                saw_reauth = True
                continue

            session = self.account_repo.latest_session(acc.id)
            if require_active_session:
                if session is None or session.status != SessionStatus.ACTIVE:
                    saw_reauth = True
                    continue
                if session.expires_at and session.expires_at <= now:
                    saw_reauth = True
                    continue

            load = active_loads.get(acc.id, 0)
            if load >= acc.max_concurrency:
                saw_saturated = True
                continue

            # Ranking: lowest active load -> highest auth ratio -> fewest failures -> stable ID tie-breaker
            candidates.append(
                (load, -acc.auth_ratio, acc.consecutive_failures, acc.id, acc)
            )

        if candidates:
            candidates.sort(key=lambda row: (row[0], row[1], row[2], row[3]))
            return candidates[0][4], "ok"
        if saw_saturated:
            return None, "concurrency_saturated"
        if saw_reauth:
            return None, "needs_reauth"
        if saw_disabled:
            return None, "account_disabled"
        return None, "no_confirmed_mapping"
