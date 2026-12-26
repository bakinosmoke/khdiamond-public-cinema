"""Account, session metadata, and confirmed access-mapping domain models.

SECURITY INVARIANT: None of these models hold plaintext passwords, cookies,
session tokens, or auth headers. Secrets live exclusively in an encrypted vault
referenced by opaque keys.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from khdiamon.core.models.common import (
    AccessState,
    AccountStatus,
    SessionStatus,
    hash_identifier,
    new_id,
    utc_now,
)
from khdiamon.security import mask_email


@dataclass
class Account:
    """Non-secret persisted account metadata."""

    email_masked: str
    email_hash: str
    id: str = field(default_factory=new_id)
    label: str | None = None
    vault_ref: str | None = None
    enabled: bool = True
    authorized: bool = True
    status: AccountStatus = AccountStatus.UNKNOWN
    max_concurrency: int = 1
    consecutive_failures: int = 0
    total_auths: int = 0
    last_login_at: str | None = None
    last_library_sync_at: str | None = None
    last_error: str | None = None
    created_at: str = field(default_factory=utc_now)
    updated_at: str = field(default_factory=utc_now)

    @classmethod
    def from_identifier(
        cls,
        email: str,
        *,
        label: str | None = None,
        vault_ref: str | None = None,
        enabled: bool = True,
        authorized: bool = True,
        max_concurrency: int = 1,
    ) -> Account:
        return cls(
            email_masked=mask_email(email),
            email_hash=hash_identifier(email),
            label=label,
            vault_ref=vault_ref,
            enabled=enabled,
            authorized=authorized,
            max_concurrency=max(1, int(max_concurrency)),
        )

    @property
    def auth_ratio(self) -> float:
        return self.total_auths / max(1, self.total_auths + self.consecutive_failures)


@dataclass
class AccountSessionMetadata:
    """Non-secret session lifecycle metadata; cookies/tokens reside only in the vault."""

    account_id: str
    id: str = field(default_factory=new_id)
    status: SessionStatus = SessionStatus.UNKNOWN
    vault_key_ref: str | None = None
    created_at: str = field(default_factory=utc_now)
    last_used_at: str | None = None
    last_verified_at: str | None = None
    expires_at: str | None = None
    revoked_at: str | None = None
    failure_reason: str | None = None


@dataclass
class AccountMediaAccess:
    """Independently observed access mapping between an authorized account and media/episode."""

    account_id: str
    media_item_id: str
    id: str = field(default_factory=new_id)
    episode_id: str | None = None
    access_state: AccessState = AccessState.UNKNOWN
    evidence_source: str = ""
    observed_qualities: tuple[str, ...] = ()
    confirmed_at: str | None = None
    last_checked_at: str = field(default_factory=utc_now)
    expires_at: str | None = None
    denial_reason: str | None = None
    updated_at: str = field(default_factory=utc_now)

    @property
    def is_confirmed_eligible(self) -> bool:
        return self.access_state == AccessState.CONFIRMED
