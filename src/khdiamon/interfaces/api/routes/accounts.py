"""Account management endpoints (non-secret; credentials live in EncryptedVault)."""

from __future__ import annotations

import concurrent.futures
import contextlib
import threading
from typing import Any

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field

from khdiamon.core.models import AccountStatus, ContentType, SessionStatus
from khdiamon.interfaces.api.deps import get_engine

router = APIRouter(tags=["accounts"])
_db_sync_lock = threading.Lock()


def _is_live_network() -> bool:
    try:
        import curl_cffi

        return getattr(curl_cffi, "__version__", "") != "1.0-stub"
    except Exception:
        return False


def _enrich_unpopulated_series_async(engine, account_id: str) -> None:
    """Background daemon task: fetch episodes for newly synced TV_SERIES with 0 episodes."""
    if not _is_live_network():
        return

    def _job() -> None:
        try:
            from khdiamon.providers.khdiamond.client import KhDiamondMetadataClient

            acct = engine.accounts.get_account(account_id)
            if acct is None or not acct.enabled:
                return
            sess = engine.session_pool.get_session(acct, account_id=acct.id)
            rows = engine.db.fetchall(
                """
                SELECT DISTINCT m.id, m.canonical_url
                FROM media_items m
                JOIN account_media_access ama ON ama.media_item_id = m.id
                WHERE ama.account_id = ?
                  AND m.content_type = ?
                  AND NOT EXISTS (SELECT 1 FROM episodes e WHERE e.series_id = m.id)
                LIMIT 15
                """,
                (account_id, ContentType.TV_SERIES.value),
            )
            if not rows:
                return
            client = KhDiamondMetadataClient(timeout=20, session=sess)
            for row in rows:
                url = str(row["canonical_url"] or "")
                if not url:
                    continue
                with contextlib.suppress(Exception):
                    payload = client.fetch_and_parse(url)
                    with _db_sync_lock:
                        engine.metadata.ingest_payload(payload)
        except Exception:  # noqa: BLE001
            pass

    threading.Thread(target=_job, daemon=True, name=f"khd-enrich-{account_id[:8]}").start()


def _auto_sync_account(engine, account_id: str) -> dict[str, Any]:
    """Verify login & sync account library immediately after add/import/re-auth."""
    acct = engine.accounts.get_account(account_id)
    if acct is None or not acct.enabled:
        return {"synced": False, "synced_items": 0, "access_mappings": 0, "error": None}

    res = engine.library_sync.sync_account(account_id)
    if not res.error:
        with contextlib.suppress(Exception):
            engine.accounts.record_session_state(account_id, status=SessionStatus.ACTIVE)
        _enrich_unpopulated_series_async(engine, account_id)
    return {
        "synced": res.error is None,
        "synced_items": int(res.synced_items),
        "access_mappings": int(res.access_mappings),
        "error": res.error,
    }


class CreateAccountRequest(BaseModel):
    email: str = Field(min_length=3, max_length=254)
    password: str = Field(min_length=1, max_length=512)
    provider: str = Field(default="khdiamond", max_length=32)
    label: str | None = Field(default=None, max_length=120)
    enabled: bool = True
    auto_sync: bool | None = None


class ImportAccountsRequest(BaseModel):
    lines: str | None = None
    accounts: list[CreateAccountRequest] = Field(default_factory=list)
    provider: str = Field(default="khdiamond", max_length=32)
    enabled: bool = True
    auto_sync: bool | None = None


class UpdateAccountRequest(BaseModel):
    enabled: bool | None = None
    email: str | None = Field(default=None, min_length=3, max_length=254)
    password: str | None = Field(default=None, min_length=1, max_length=512)
    auto_sync: bool | None = None


@router.post("/accounts/{account_id}/credentials")
def update_account_credentials(
    account_id: str,
    body: UpdateAccountRequest,
    engine=Depends(get_engine),
) -> dict[str, Any]:
    """Update an account's password in EncryptedVault, invalidate cached sessions,
    and mark the account NEEDS_REAUTH until verified."""
    account = engine.accounts.get_account(account_id)
    if account is None:
        raise HTTPException(status_code=404, detail="Account not found")
    if body.password is None:
        raise HTTPException(
            status_code=400, detail="No password supplied for credential update"
        )

    resolved_email: str | None = body.email.strip() if body.email else None
    if not resolved_email and hasattr(engine, "credential_resolver"):
        with contextlib.suppress(Exception):
            existing = engine.credential_resolver.resolve(account)
            if existing and existing[0]:
                resolved_email = existing[0]
    if not resolved_email and engine.vault is not None and account.vault_ref:
        with contextlib.suppress(Exception):
            existing = engine.vault.get_credentials(account.vault_ref)
            if existing and existing[0]:
                resolved_email = existing[0]

    if not resolved_email:
        raise HTTPException(
            status_code=400,
            detail="Existing email could not be resolved from vault; supply email with password",
        )

    vault_ref = account.vault_ref or f"acct:{account.email_hash}"
    try:
        if engine.vault is not None:
            engine.vault.store_credentials(vault_ref, resolved_email, body.password)
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"Failed to store password: {exc}") from exc

    with contextlib.suppress(Exception):
        engine.session_pool.invalidate(account_id)
    with contextlib.suppress(Exception):
        engine.accounts.record_auth_outcome(
            account_id, status=AccountStatus.NEEDS_REAUTH, error="credentials updated"
        )

    should_sync = _is_live_network() if body.auto_sync is None else bool(body.auto_sync)
    sync_info = None
    if should_sync and account.enabled:
        sync_info = _auto_sync_account(engine, account_id)

    refreshed = engine.accounts.get_account(account_id)
    st_val = (
        getattr(refreshed.status, "value", str(refreshed.status))
        if refreshed is not None
        else AccountStatus.NEEDS_REAUTH.value
    )
    out: dict[str, Any] = {"id": account_id, "updated": True, "status": st_val}
    if sync_info is not None:
        out["sync"] = sync_info
    return out


class SessionStatusRequest(BaseModel):
    status: str = Field(default="active")
    reason: str | None = None
    expires_at: str | None = None


class VerifyAllAccountsRequest(BaseModel):
    scope: str = Field(default="enabled")  # enabled | unknown | needs_reauth | all


class BulkAccountStatusRequest(BaseModel):
    action: str = Field(default="disable_failed")  # disable_failed | enable_valid | enable_all


class RemoveInvalidAccountsRequest(BaseModel):
    include_disabled: bool = Field(default=False)


def _account_to_dict(account) -> dict[str, Any]:
    return {
        "id": account.id,
        "provider": getattr(account, "provider", "khdiamond") or "khdiamond",
        "label": account.label,
        "email_masked": account.email_masked,
        "enabled": bool(account.enabled),
        "authorized": bool(account.authorized),
        "status": getattr(account.status, "value", str(account.status)),
        "max_concurrency": int(account.max_concurrency),
        "consecutive_failures": int(account.consecutive_failures),
        "total_auths": int(account.total_auths),
        "last_login_at": account.last_login_at,
        "last_library_sync_at": account.last_library_sync_at,
        "last_error": account.last_error,
    }


def _session_to_dict(session) -> dict[str, Any]:
    return {
        "id": session.id,
        "account_id": session.account_id,
        "status": getattr(session.status, "value", str(session.status)),
        "last_used_at": session.last_used_at,
        "last_verified_at": session.last_verified_at,
        "expires_at": session.expires_at,
        "revoked_at": session.revoked_at,
        "failure_reason": session.failure_reason,
    }


@router.get("/accounts")
def list_accounts(provider: str | None = None, engine=Depends(get_engine)) -> dict[str, Any]:
    accounts = engine.accounts.list_accounts()
    if provider and provider.strip():
        want = provider.strip().lower()
        accounts = [a for a in accounts if (getattr(a, "provider", "khdiamond") or "khdiamond").lower() == want]
    return {"accounts": [_account_to_dict(a) for a in accounts]}


@router.post("/accounts")
def create_account(body: CreateAccountRequest, engine=Depends(get_engine)) -> dict[str, Any]:
    try:
        account = engine.accounts.enroll_account(
            body.email.strip(),
            body.password,
            provider=body.provider,
            label=body.label.strip() if body.label and body.label.strip() else None,
            enabled=body.enabled,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(status_code=500, detail=str(exc)) from exc

    should_sync = _is_live_network() if body.auto_sync is None else bool(body.auto_sync)
    sync_info = None
    if should_sync and account.enabled:
        sync_info = _auto_sync_account(engine, account.id)
        account = engine.accounts.get_account(account.id) or account

    payload = _account_to_dict(account)
    if sync_info is not None:
        payload["sync"] = sync_info
    return payload


@router.post("/accounts/import")
def import_accounts(body: ImportAccountsRequest, engine=Depends(get_engine)) -> dict[str, Any]:
    """Bulk-enroll many authorized accounts and automatically sync their libraries in parallel."""
    entries: list[tuple[str, str, str | None]] = []
    parse_errors: list[str] = []

    if body.lines:
        for idx, raw_line in enumerate(body.lines.splitlines(), start=1):
            line = raw_line.strip()
            if not line or line.startswith("#"):
                continue
            if ":" not in line:
                parse_errors.append(f"line {idx}: expected username:password or email:password format")
                continue
            email_part, pw_part = line.split(":", 1)
            entries.append((email_part.strip(), pw_part.strip(), None))

    for item in body.accounts:
        entries.append((item.email.strip(), item.password, item.label))

    if not entries and not parse_errors:
        raise HTTPException(status_code=400, detail="Provide at least one account entry")

    try:
        enrolled, batch_errors = engine.accounts.enroll_accounts_batch(
            entries, provider=body.provider, enabled=body.enabled
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    should_sync = _is_live_network() if body.auto_sync is None else bool(body.auto_sync)
    synced_accounts = 0
    synced_items = 0
    sync_errors: list[str] = []
    if should_sync and body.enabled and enrolled:
        s_acc, s_items, _s_maps, s_errs = _parallel_sync_accounts(engine, enrolled)
        synced_accounts = s_acc
        synced_items = s_items
        sync_errors = s_errs
        enrolled = [engine.accounts.get_account(a.id) or a for a in enrolled]

    return {
        "imported": len(enrolled),
        "synced_accounts": synced_accounts,
        "synced_items": synced_items,
        "errors": [*parse_errors, *batch_errors, *sync_errors],
        "accounts": [_account_to_dict(a) for a in enrolled],
    }


def _parallel_sync_accounts(
    engine, target_accounts: list[Any]
) -> tuple[int, int, int, list[str]]:
    """Fetch libraries concurrently across accounts (6 workers) and write results thread-safely."""
    from khdiamon.network import AuthenticationError
    from khdiamon.providers.khdiamond.library import fetch_account_library

    if not target_accounts:
        return 0, 0, 0, []

    # If custom library_fetcher was injected, or any account is sabayflix, use sequential sync_account
    has_sabayflix = any(getattr(a, "provider", "khdiamond") == "sabayflix" for a in target_accounts)
    if (
        getattr(engine.library_sync, "_library_fetcher", None) is not None
        or len(target_accounts) == 1
        or has_sabayflix
    ):
        synced_accounts = 0
        total_items = 0
        total_mappings = 0
        errors: list[str] = []
        for acct in target_accounts:
            res = engine.library_sync.sync_account(acct.id)
            if res.error:
                errors.append(f"{acct.email_masked}: {res.error}")
            else:
                with contextlib.suppress(Exception):
                    engine.accounts.record_session_state(acct.id, status=SessionStatus.ACTIVE)
                _enrich_unpopulated_series_async(engine, acct.id)
                synced_accounts += 1
                total_items += res.synced_items
                total_mappings += res.access_mappings
        return synced_accounts, total_items, total_mappings, errors

    def _fetch_one(acct):
        try:
            sess = engine.session_pool.get_session(acct, account_id=acct.id)
            entries = fetch_account_library(sess, timeout=30)
            return acct, entries, None, False
        except AuthenticationError as exc:
            return acct, [], str(exc), True
        except Exception as exc:  # noqa: BLE001
            return acct, [], f"library sync failed: {type(exc).__name__}", False

    synced_accounts = 0
    total_items = 0
    total_mappings = 0
    errors: list[str] = []

    max_workers = min(6, len(target_accounts))
    with concurrent.futures.ThreadPoolExecutor(max_workers=max_workers) as pool:
        fetched = list(pool.map(_fetch_one, target_accounts))

    for acct, entries, err, is_auth_err in fetched:
        if err is not None:
            if is_auth_err:
                with contextlib.suppress(Exception):
                    engine.session_pool.invalidate(acct.id)
                engine.accounts.record_auth_outcome(
                    acct.id, status=AccountStatus.NEEDS_REAUTH, error=err
                )
            errors.append(f"{acct.email_masked}: {err}")
            continue

        # Persist fetched entries sequentially into SQLite (fast local DB writes, zero lock contention)
        orig_fetcher = engine.library_sync._library_fetcher
        try:
            engine.library_sync._library_fetcher = lambda _s, pages=None, timeout=30, _e=entries: _e
            res = engine.library_sync.sync_account(acct.id)
        finally:
            engine.library_sync._library_fetcher = orig_fetcher

        if res.error:
            errors.append(f"{acct.email_masked}: {res.error}")
        else:
            with contextlib.suppress(Exception):
                engine.accounts.record_session_state(acct.id, status=SessionStatus.ACTIVE)
            _enrich_unpopulated_series_async(engine, acct.id)
            synced_accounts += 1
            total_items += res.synced_items
            total_mappings += res.access_mappings

    return synced_accounts, total_items, total_mappings, errors


@router.post("/accounts/sync-all")
def sync_all_accounts(engine=Depends(get_engine)) -> dict[str, Any]:
    """Run authorized library sync in parallel across all enabled accounts."""
    enabled_accounts = engine.accounts.list_accounts(only_enabled=True)
    synced_accounts, total_items, total_mappings, errors = _parallel_sync_accounts(
        engine, enabled_accounts
    )
    return {
        "synced_accounts": synced_accounts,
        "total_items": total_items,
        "total_mappings": total_mappings,
        "errors": errors,
    }


def _verify_single_account(engine, account) -> str:
    if not account.enabled:
        return AccountStatus.DISABLED.value
    try:
        if hasattr(engine.session_pool, "verify_session"):
            engine.session_pool.verify_session(account, account_id=account.id)
        else:
            engine.session_pool.get_session(account, account_id=account.id)
        engine.accounts.record_session_state(account.id, status=SessionStatus.ACTIVE)
        return AccountStatus.VALID.value
    except Exception as exc:
        engine.session_pool.invalidate(account.id)
        engine.accounts.record_auth_outcome(
            account.id,
            status=AccountStatus.NEEDS_REAUTH,
            error=str(exc) or type(exc).__name__,
        )
        return AccountStatus.NEEDS_REAUTH.value


@router.post("/accounts/verify-all")
def verify_all_accounts(
    body: VerifyAllAccountsRequest | None = None, engine=Depends(get_engine)
) -> dict[str, Any]:
    """Batch-verify accounts matching the requested scope (enabled, unknown, needs_reauth, all)."""
    scope = (body.scope if body else "enabled").strip().lower()
    if scope not in ("enabled", "unknown", "needs_reauth", "all"):
        raise HTTPException(
            status_code=400,
            detail=f"Invalid verify scope: {scope}. Expected enabled, unknown, needs_reauth, or all.",
        )
    all_accounts = engine.accounts.list_accounts(only_enabled=(scope != "all"))
    targets = []
    for acct in all_accounts:
        st = getattr(acct.status, "value", str(acct.status))
        if scope == "unknown" and st != AccountStatus.UNKNOWN.value:
            continue
        if scope == "needs_reauth" and st not in (
            AccountStatus.NEEDS_REAUTH.value,
            AccountStatus.INVALID.value,
        ):
            continue
        targets.append(acct)

    valid_count = 0
    needs_reauth_count = 0
    disabled_count = 0
    results: list[dict[str, str]] = []

    if len(targets) > 1 and _is_live_network():
        max_workers = min(6, len(targets))

        def _probe_auth(acct):
            if not acct.enabled:
                return acct, AccountStatus.DISABLED.value, None
            try:
                if hasattr(engine.session_pool, "verify_session"):
                    engine.session_pool.verify_session(acct, account_id=acct.id)
                else:
                    engine.session_pool.get_session(acct, account_id=acct.id)
                return acct, AccountStatus.VALID.value, None
            except Exception as exc:  # noqa: BLE001
                return acct, AccountStatus.NEEDS_REAUTH.value, str(exc) or type(exc).__name__

        with concurrent.futures.ThreadPoolExecutor(max_workers=max_workers) as pool:
            probed = list(pool.map(_probe_auth, targets))

        for acct, outcome, err_msg in probed:
            if outcome == AccountStatus.VALID.value:
                engine.accounts.record_session_state(acct.id, status=SessionStatus.ACTIVE)
                valid_count += 1
            elif outcome == AccountStatus.DISABLED.value:
                disabled_count += 1
            else:
                engine.session_pool.invalidate(acct.id)
                engine.accounts.record_auth_outcome(
                    acct.id, status=AccountStatus.NEEDS_REAUTH, error=err_msg
                )
                needs_reauth_count += 1
            results.append(
                {"id": acct.id, "email_masked": acct.email_masked, "status": outcome}
            )
    else:
        for acct in targets:
            outcome = _verify_single_account(engine, acct)
            if outcome == AccountStatus.VALID.value:
                valid_count += 1
            elif outcome == AccountStatus.DISABLED.value:
                disabled_count += 1
            else:
                needs_reauth_count += 1
            results.append(
                {"id": acct.id, "email_masked": acct.email_masked, "status": outcome}
            )

    return {
        "scope": scope,
        "checked": len(targets),
        "valid": valid_count,
        "needs_reauth": needs_reauth_count,
        "disabled": disabled_count,
        "results": results,
    }


@router.post("/accounts/bulk-status")
def bulk_update_account_status(
    body: BulkAccountStatusRequest, engine=Depends(get_engine)
) -> dict[str, Any]:
    """Enable or disable groups of accounts by health status without deleting vault credentials."""
    action = body.action.strip().lower()
    if action not in ("disable_failed", "enable_valid", "enable_all"):
        raise HTTPException(
            status_code=400,
            detail=f"Invalid action: {action}. Expected disable_failed, enable_valid, or enable_all.",
        )
    accounts = engine.accounts.list_accounts(only_enabled=False)
    updated = 0
    for acct in accounts:
        st = getattr(acct.status, "value", str(acct.status))
        if action == "disable_failed":
            if acct.enabled and st in (
                AccountStatus.NEEDS_REAUTH.value,
                AccountStatus.INVALID.value,
            ):
                engine.accounts.set_enabled(acct.id, False)
                updated += 1
        elif action == "enable_valid":
            if not acct.enabled and st == AccountStatus.VALID.value:
                engine.accounts.set_enabled(acct.id, True)
                updated += 1
        elif action == "enable_all" and not acct.enabled:
            engine.accounts.set_enabled(acct.id, True)
            updated += 1
    return {"action": action, "updated": updated}


@router.post("/accounts/remove-invalid")
def remove_invalid_accounts(
    body: RemoveInvalidAccountsRequest | None = None,
    engine=Depends(get_engine),
) -> dict[str, Any]:
    """Remove all accounts in needs_reauth or invalid status (plus disabled when requested)."""
    include_disabled = bool(body.include_disabled) if body else False
    target_statuses = {
        AccountStatus.NEEDS_REAUTH.value,
        AccountStatus.INVALID.value,
    }
    if include_disabled:
        target_statuses.add(AccountStatus.DISABLED.value)

    removed_ids: list[str] = []
    removed_masked: list[str] = []
    for acct in list(engine.accounts.list_accounts(only_enabled=False)):
        st = getattr(acct.status, "value", str(acct.status))
        if st in target_statuses or (include_disabled and not acct.enabled):
            with contextlib.suppress(Exception):
                engine.session_pool.invalidate(acct.id)
            if engine.accounts.remove_account(acct.id):
                removed_ids.append(acct.id)
                removed_masked.append(acct.label or acct.email_masked)

    remaining = len(engine.accounts.list_accounts(only_enabled=False))
    return {
        "removed": len(removed_ids),
        "removed_ids": removed_ids,
        "removed_accounts": removed_masked,
        "remaining": remaining,
    }


@router.post("/accounts/unblock")
def unblock_account(body: dict[str, Any], engine=Depends(get_engine)) -> dict[str, Any]:
    email_hash = str(body.get("email_hash") or "").strip()
    if not email_hash:
        raise HTTPException(status_code=400, detail="email_hash is required")
    removed = engine.accounts.unblock_account(email_hash)
    return {"email_hash": email_hash, "unblocked": removed}


@router.get("/accounts/blocked")
def list_blocked_accounts(engine=Depends(get_engine)) -> dict[str, Any]:
    rows = engine.accounts.account_repo.list_blocked()
    return {"blocked": rows}


@router.get("/accounts/{account_id}")
def get_account(account_id: str, engine=Depends(get_engine)) -> dict[str, Any]:
    account = engine.accounts.get_account(account_id)
    if account is None:
        raise HTTPException(status_code=404, detail="Account not found")
    return _account_to_dict(account)


@router.patch("/accounts/{account_id}")
def update_account(
    account_id: str, body: UpdateAccountRequest, engine=Depends(get_engine)
) -> dict[str, Any]:
    account = engine.accounts.get_account(account_id)
    if account is None:
        raise HTTPException(status_code=404, detail="Account not found")
    if body.enabled is not None:
        engine.accounts.set_enabled(account_id, bool(body.enabled))
    updated = engine.accounts.get_account(account_id)
    sync_info = None
    should_sync = _is_live_network() if body.auto_sync is None else bool(body.auto_sync)
    if (
        updated is not None
        and updated.enabled
        and should_sync
        and not updated.last_library_sync_at
    ):
        sync_info = _auto_sync_account(engine, account_id)
        updated = engine.accounts.get_account(account_id) or updated
    payload = _account_to_dict(updated)
    if sync_info is not None:
        payload["sync"] = sync_info
    return payload


@router.post("/accounts/{account_id}/enable")
def enable_account(account_id: str, engine=Depends(get_engine)) -> dict[str, Any]:
    updated = engine.accounts.set_enabled(account_id, True)
    if updated is None:
        raise HTTPException(status_code=404, detail="Account not found")
    sync_info = None
    if _is_live_network() and not updated.last_library_sync_at:
        sync_info = _auto_sync_account(engine, account_id)
        updated = engine.accounts.get_account(account_id) or updated
    payload = _account_to_dict(updated)
    if sync_info is not None:
        payload["sync"] = sync_info
    return payload


@router.post("/accounts/{account_id}/disable")
def disable_account(account_id: str, engine=Depends(get_engine)) -> dict[str, Any]:
    updated = engine.accounts.set_enabled(account_id, False)
    if updated is None:
        raise HTTPException(status_code=404, detail="Account not found")
    return _account_to_dict(updated)


@router.delete("/accounts/{account_id}", status_code=204)
def delete_account(account_id: str, engine=Depends(get_engine)) -> None:
    account = engine.accounts.get_account(account_id)
    if account is None:
        raise HTTPException(status_code=404, detail="Account not found")
    engine.accounts.remove_account(account_id)


@router.get("/accounts/{account_id}/sessions")
def get_account_sessions(account_id: str, engine=Depends(get_engine)) -> list[dict[str, Any]]:
    account = engine.accounts.get_account(account_id)
    if account is None:
        raise HTTPException(status_code=404, detail="Account not found")
    session = engine.accounts.latest_session(account_id)
    if session is None:
        return []
    return [_session_to_dict(session)]


@router.post("/accounts/{account_id}/sessions")
def record_session(
    account_id: str, body: SessionStatusRequest, engine=Depends(get_engine)
) -> dict[str, Any]:
    account = engine.accounts.get_account(account_id)
    if account is None:
        raise HTTPException(status_code=404, detail="Account not found")
    try:
        sess_status = SessionStatus(body.status.strip().lower())
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=f"Invalid session status: {body.status}") from exc
    session = engine.accounts.record_session_state(
        account_id,
        status=sess_status,
        expires_at=body.expires_at,
        failure_reason=body.reason,
    )
    return _session_to_dict(session)


@router.post("/accounts/{account_id}/verify")
def verify_account(account_id: str, engine=Depends(get_engine)) -> dict[str, Any]:
    account = engine.accounts.get_account(account_id)
    if account is None:
        raise HTTPException(status_code=404, detail="Account not found")
    return {"status": _verify_single_account(engine, account)}


@router.post("/accounts/{account_id}/sync")
def sync_account(account_id: str, engine=Depends(get_engine)) -> dict[str, Any]:
    account = engine.accounts.get_account(account_id)
    if account is None:
        raise HTTPException(status_code=404, detail="Account not found")
    if not account.enabled:
        raise HTTPException(status_code=400, detail="Account is disabled")
    result = engine.library_sync.sync_account(account_id)
    if result.error:
        raise HTTPException(status_code=502, detail=result.error)
    with contextlib.suppress(Exception):
        engine.accounts.record_session_state(account_id, status=SessionStatus.ACTIVE)
    _enrich_unpopulated_series_async(engine, account_id)
    return {
        "account_id": result.account_id,
        "synced_items": result.synced_items,
        "access_mappings": result.access_mappings,
    }
