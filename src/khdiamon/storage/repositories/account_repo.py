"""SQLite repository for accounts, account_sessions, and account_media_access.

SECURITY INVARIANT: Never writes passwords, cookies, or session tokens into SQLite.
"""

from __future__ import annotations

import json
from collections.abc import Sequence

from khdiamon.core.models import (
    AccessState,
    Account,
    AccountMediaAccess,
    AccountSessionMetadata,
    AccountStatus,
    SessionStatus,
    new_id,
    utc_now,
)
from khdiamon.security import safe_error_text
from khdiamon.storage.database import Database


def _row_to_account(row) -> Account:
    keys = row.keys() if hasattr(row, "keys") else ()
    provider = str(row["provider"]) if "provider" in keys and row["provider"] else "khdiamond"
    return Account(
        id=str(row["id"]),
        provider=provider,
        label=row["label"],
        email_masked=str(row["email_masked"]),
        email_hash=str(row["email_hash"]),
        vault_ref=row["vault_ref"],
        enabled=bool(row["enabled"]),
        authorized=bool(row["authorized"]),
        status=AccountStatus(row["status"]),
        max_concurrency=int(row["max_concurrency"] or 1),
        consecutive_failures=int(row["consecutive_failures"] or 0),
        total_auths=int(row["total_auths"] or 0),
        last_login_at=row["last_login_at"],
        last_library_sync_at=row["last_library_sync_at"],
        last_error=row["last_error"],
        created_at=str(row["created_at"]),
        updated_at=str(row["updated_at"]),
    )


def _row_to_session(row) -> AccountSessionMetadata:
    return AccountSessionMetadata(
        id=str(row["id"]),
        account_id=str(row["account_id"]),
        status=SessionStatus(row["status"]),
        vault_key_ref=row["vault_key_ref"],
        created_at=str(row["created_at"]),
        last_used_at=row["last_used_at"],
        last_verified_at=row["last_verified_at"],
        expires_at=row["expires_at"],
        revoked_at=row["revoked_at"],
        failure_reason=row["failure_reason"],
    )


def _row_to_access(row) -> AccountMediaAccess:
    qualities = tuple(json.loads(row["observed_qualities_json"] or "[]"))
    return AccountMediaAccess(
        id=str(row["id"]),
        account_id=str(row["account_id"]),
        media_item_id=str(row["media_item_id"]),
        episode_id=row["episode_id"],
        access_state=AccessState(row["access_state"]),
        evidence_source=str(row["evidence_source"] or ""),
        observed_qualities=qualities,
        confirmed_at=row["confirmed_at"],
        last_checked_at=str(row["last_checked_at"]),
        expires_at=row["expires_at"],
        denial_reason=row["denial_reason"],
        updated_at=str(row["updated_at"]),
    )


class AccountRepository:
    def __init__(self, db: Database):
        self.db = db

    # ---- blocked accounts (smart denylist) -------------------------------

    def block_account(self, email_hash: str, reason: str = "", *, source_account_id: str | None = None, blocked_by: str = "auto") -> None:
        """Record a permanent block for an email hash so it can never be auto-re-enrolled."""
        with self.db.transaction() as conn:
            conn.execute(
                "INSERT INTO blocked_accounts (id, email_hash, reason, blocked_at, blocked_by, source_account_id) "
                "VALUES (?, ?, ?, ?, ?, ?) "
                "ON CONFLICT(email_hash) DO UPDATE SET "
                "reason = excluded.reason, blocked_at = excluded.blocked_at, "
                "blocked_by = excluded.blocked_by, source_account_id = excluded.source_account_id",
                (new_id(), email_hash, reason, utc_now(), blocked_by, source_account_id),
            )

    def is_blocked(self, email_hash: str) -> bool:
        row = self.db.execute(
            "SELECT id FROM blocked_accounts WHERE email_hash = ? LIMIT 1",
            (email_hash,),
        ).fetchone()
        return row is not None

    def unblock_account(self, email_hash: str) -> bool:
        with self.db.transaction() as conn:
            cur = conn.execute(
                "DELETE FROM blocked_accounts WHERE email_hash = ?", (email_hash,)
            )
            return cur.rowcount > 0

    def list_blocked(self) -> list[dict]:
        rows = self.db.fetchall(
            "SELECT * FROM blocked_accounts ORDER BY blocked_at DESC"
        )
        return [dict(r) for r in rows]

    def account_id_for_email_hash(self, email_hash: str) -> str | None:
        row = self.db.execute(
            "SELECT id FROM accounts WHERE email_hash = ? LIMIT 1", (email_hash,)
        ).fetchone()
        return str(row["id"]) if row is not None else None

    # ---- accounts --------------------------------------------------------

    def upsert_account(self, account: Account) -> Account:
        now = utc_now()
        clean_err = safe_error_text(account.last_error, 200) if account.last_error else None
        with self.db.transaction() as conn:
            existing = conn.execute(
                "SELECT id FROM accounts WHERE email_hash = ? OR id = ? LIMIT 1",
                (account.email_hash, account.id),
            ).fetchone()
            if existing is not None:
                aid = str(existing["id"])
                conn.execute(
                    """
                    UPDATE accounts SET
                        provider = ?,
                        label = COALESCE(?, label),
                        email_masked = ?,
                        vault_ref = COALESCE(?, vault_ref),
                        enabled = ?,
                        authorized = ?,
                        status = ?,
                        max_concurrency = ?,
                        consecutive_failures = ?,
                        total_auths = ?,
                        last_login_at = COALESCE(?, last_login_at),
                        last_library_sync_at = COALESCE(?, last_library_sync_at),
                        last_error = ?,
                        updated_at = ?
                    WHERE id = ?
                    """,
                    (
                        account.provider or "khdiamond",
                        account.label,
                        account.email_masked,
                        account.vault_ref,
                        1 if account.enabled else 0,
                        1 if account.authorized else 0,
                        account.status.value,
                        max(1, int(account.max_concurrency)),
                        int(account.consecutive_failures),
                        int(account.total_auths),
                        account.last_login_at,
                        account.last_library_sync_at,
                        clean_err,
                        now,
                        aid,
                    ),
                )
            else:
                aid = account.id or new_id()
                conn.execute(
                    """
                    INSERT INTO accounts (
                        id, provider, label, email_masked, email_hash, vault_ref,
                        enabled, authorized, status, max_concurrency,
                        consecutive_failures, total_auths, last_login_at,
                        last_library_sync_at, last_error, created_at, updated_at
                    ) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
                    """,
                    (
                        aid,
                        account.provider or "khdiamond",
                        account.label,
                        account.email_masked,
                        account.email_hash,
                        account.vault_ref,
                        1 if account.enabled else 0,
                        1 if account.authorized else 0,
                        account.status.value,
                        max(1, int(account.max_concurrency)),
                        int(account.consecutive_failures),
                        int(account.total_auths),
                        account.last_login_at,
                        account.last_library_sync_at,
                        clean_err,
                        account.created_at or now,
                        now,
                    ),
                )
            row = conn.execute("SELECT * FROM accounts WHERE id = ?", (aid,)).fetchone()
            return _row_to_account(row)

    def get(self, account_id: str) -> Account | None:
        row = self.db.fetchone(
            "SELECT * FROM accounts WHERE id = ? OR email_hash = ? LIMIT 1",
            (account_id, account_id),
        )
        return _row_to_account(row) if row else None

    def list_accounts(self, *, only_enabled: bool = False) -> list[Account]:
        if only_enabled:
            rows = self.db.fetchall(
                "SELECT * FROM accounts WHERE enabled = 1 AND authorized = 1 ORDER BY created_at ASC, id ASC"
            )
        else:
            rows = self.db.fetchall(
                "SELECT * FROM accounts ORDER BY created_at ASC, id ASC"
            )
        return [_row_to_account(r) for r in rows]

    def set_enabled(self, account_id: str, enabled: bool) -> Account | None:
        now = utc_now()
        with self.db.transaction() as conn:
            cur = conn.execute(
                "UPDATE accounts SET enabled = ?, status = CASE WHEN ? = 0 THEN 'disabled' WHEN status = 'disabled' THEN 'unknown' ELSE status END, updated_at = ? WHERE id = ?",
                (1 if enabled else 0, 1 if enabled else 0, now, account_id),
            )
            if cur.rowcount == 0:
                return None
            row = conn.execute("SELECT * FROM accounts WHERE id = ?", (account_id,)).fetchone()
            return _row_to_account(row)

    def record_auth_result(
        self,
        account_id: str,
        *,
        status: AccountStatus,
        error: str | None = None,
    ) -> Account | None:
        now = utc_now()
        clean_err = safe_error_text(error, 200) if error else None
        with self.db.transaction() as conn:
            row = conn.execute("SELECT * FROM accounts WHERE id = ?", (account_id,)).fetchone()
            if row is None:
                return None
            total = int(row["total_auths"] or 0)
            fails = int(row["consecutive_failures"] or 0)
            if status == AccountStatus.VALID:
                total += 1
                fails = 0
                clean_err = None
            elif status in (AccountStatus.INVALID, AccountStatus.NEEDS_REAUTH):
                fails += 1
            conn.execute(
                """
                UPDATE accounts SET
                    status = ?, total_auths = ?, consecutive_failures = ?,
                    last_login_at = ?, last_error = ?, updated_at = ?
                WHERE id = ?
                """,
                (status.value, total, fails, now, clean_err, now, account_id),
            )
            updated = conn.execute("SELECT * FROM accounts WHERE id = ?", (account_id,)).fetchone()
            return _row_to_account(updated)

    def record_library_sync(self, account_id: str) -> Account | None:
        now = utc_now()
        with self.db.transaction() as conn:
            cur = conn.execute(
                "UPDATE accounts SET last_library_sync_at = ?, updated_at = ? WHERE id = ?",
                (now, now, account_id),
            )
            if cur.rowcount == 0:
                return None
            row = conn.execute("SELECT * FROM accounts WHERE id = ?", (account_id,)).fetchone()
            return _row_to_account(row)

    def delete_account(self, account_id: str) -> bool:
        with self.db.transaction() as conn:
            cur = conn.execute("DELETE FROM accounts WHERE id = ?", (account_id,))
            return cur.rowcount > 0

    # ---- account_sessions (non-secret metadata only) ---------------------

    def upsert_session(self, session: AccountSessionMetadata) -> AccountSessionMetadata:
        clean_reason = (
            safe_error_text(session.failure_reason, 200)
            if session.failure_reason
            else None
        )
        with self.db.transaction() as conn:
            existing = conn.execute(
                "SELECT id FROM account_sessions WHERE id = ?", (session.id,)
            ).fetchone()
            if existing is not None:
                sid = str(existing["id"])
                conn.execute(
                    """
                    UPDATE account_sessions SET
                        status = ?,
                        vault_key_ref = COALESCE(?, vault_key_ref),
                        last_used_at = COALESCE(?, last_used_at),
                        last_verified_at = COALESCE(?, last_verified_at),
                        expires_at = COALESCE(?, expires_at),
                        revoked_at = COALESCE(?, revoked_at),
                        failure_reason = ?
                    WHERE id = ?
                    """,
                    (
                        session.status.value,
                        session.vault_key_ref,
                        session.last_used_at,
                        session.last_verified_at,
                        session.expires_at,
                        session.revoked_at,
                        clean_reason,
                        sid,
                    ),
                )
            else:
                sid = session.id or new_id()
                conn.execute(
                    """
                    INSERT INTO account_sessions (
                        id, account_id, status, vault_key_ref, created_at,
                        last_used_at, last_verified_at, expires_at, revoked_at, failure_reason
                    ) VALUES (?,?,?,?,?,?,?,?,?,?)
                    """,
                    (
                        sid,
                        session.account_id,
                        session.status.value,
                        session.vault_key_ref,
                        session.created_at or utc_now(),
                        session.last_used_at,
                        session.last_verified_at,
                        session.expires_at,
                        session.revoked_at,
                        clean_reason,
                    ),
                )
            row = conn.execute(
                "SELECT * FROM account_sessions WHERE id = ?", (sid,)
            ).fetchone()
            return _row_to_session(row)

    def latest_session(self, account_id: str) -> AccountSessionMetadata | None:
        row = self.db.fetchone(
            """
            SELECT * FROM account_sessions
            WHERE account_id = ?
            ORDER BY CASE status WHEN 'active' THEN 0 ELSE 1 END, created_at DESC
            LIMIT 1
            """,
            (account_id,),
        )
        return _row_to_session(row) if row else None

    def list_sessions(self, account_id: str | None = None) -> list[AccountSessionMetadata]:
        if account_id:
            rows = self.db.fetchall(
                "SELECT * FROM account_sessions WHERE account_id = ? ORDER BY created_at DESC",
                (account_id,),
            )
        else:
            rows = self.db.fetchall(
                "SELECT * FROM account_sessions ORDER BY created_at DESC"
            )
        return [_row_to_session(r) for r in rows]

    # ---- account_media_access --------------------------------------------

    def upsert_access(self, access: AccountMediaAccess) -> AccountMediaAccess:
        now = utc_now()
        clean_denial = (
            safe_error_text(access.denial_reason, 200) if access.denial_reason else None
        )
        confirmed_at = (
            access.confirmed_at or now
            if access.access_state == AccessState.CONFIRMED
            else access.confirmed_at
        )
        with self.db.transaction() as conn:
            existing = conn.execute(
                """
                SELECT id FROM account_media_access
                WHERE account_id = ? AND media_item_id = ?
                  AND COALESCE(episode_id, '') = COALESCE(?, '')
                """,
                (access.account_id, access.media_item_id, access.episode_id),
            ).fetchone()
            if existing is not None:
                mid = str(existing["id"])
                conn.execute(
                    """
                    UPDATE account_media_access SET
                        access_state = ?,
                        evidence_source = ?,
                        observed_qualities_json = ?,
                        confirmed_at = COALESCE(?, confirmed_at),
                        last_checked_at = ?,
                        expires_at = ?,
                        denial_reason = ?,
                        updated_at = ?
                    WHERE id = ?
                    """,
                    (
                        access.access_state.value,
                        access.evidence_source,
                        json.dumps(list(access.observed_qualities)),
                        confirmed_at,
                        access.last_checked_at or now,
                        access.expires_at,
                        clean_denial,
                        now,
                        mid,
                    ),
                )
            else:
                mid = access.id or new_id()
                conn.execute(
                    """
                    INSERT INTO account_media_access (
                        id, account_id, media_item_id, episode_id, access_state,
                        evidence_source, observed_qualities_json, confirmed_at,
                        last_checked_at, expires_at, denial_reason, updated_at
                    ) VALUES (?,?,?,?,?,?,?,?,?,?,?,?)
                    """,
                    (
                        mid,
                        access.account_id,
                        access.media_item_id,
                        access.episode_id,
                        access.access_state.value,
                        access.evidence_source,
                        json.dumps(list(access.observed_qualities)),
                        confirmed_at,
                        access.last_checked_at or now,
                        access.expires_at,
                        clean_denial,
                        now,
                    ),
                )
            row = conn.execute(
                "SELECT * FROM account_media_access WHERE id = ?", (mid,)
            ).fetchone()
            return _row_to_access(row)

    def list_access_for_target(
        self,
        media_item_id: str,
        *,
        episode_id: str | None = None,
        only_confirmed: bool = False,
        states: Sequence[AccessState] | None = None,
    ) -> list[AccountMediaAccess]:
        clauses = ["media_item_id = ?"]
        params: list[object] = [media_item_id]
        if episode_id is None:
            clauses.append("episode_id IS NULL")
        else:
            clauses.append("episode_id = ?")
            params.append(episode_id)
        if states:
            placeholders = ",".join("?" for _ in states)
            clauses.append(f"access_state IN ({placeholders})")
            params.extend(s.value for s in states)
        elif only_confirmed:
            clauses.append("access_state = 'confirmed'")
        rows = self.db.fetchall(
            f"SELECT * FROM account_media_access WHERE {' AND '.join(clauses)} ORDER BY updated_at DESC",
            params,
        )
        return [_row_to_access(r) for r in rows]

    def list_access_for_account(
        self, account_id: str, *, states: Sequence[AccessState] | None = None
    ) -> list[AccountMediaAccess]:
        if states:
            placeholders = ",".join("?" for _ in states)
            rows = self.db.fetchall(
                f"SELECT * FROM account_media_access WHERE account_id = ? AND access_state IN ({placeholders}) ORDER BY updated_at DESC",
                [account_id, *[s.value for s in states]],
            )
        else:
            rows = self.db.fetchall(
                "SELECT * FROM account_media_access WHERE account_id = ? ORDER BY updated_at DESC",
                (account_id,),
            )
        return [_row_to_access(r) for r in rows]
