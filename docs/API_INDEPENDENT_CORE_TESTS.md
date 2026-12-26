# API-Independent Core Engine Test Report

**Phase:** Phase 4 — Core Engine, Domain Models and Database  
**Date:** 2026-11-22  
**Host:** Windows 10 (`win32`), Python `3.14.6`, `pytest 9.0.2`  
**Scope:** Zero React, zero FastAPI/HTTP requests, zero live network calls, zero production credentials.

---

## 1. Executed Commands & Observed Results

### Full Regression + New Core Engine Suite
```powershell
$env:PYTHONDONTWRITEBYTECODE="1"; $env:PYTHONHASHSEED="0"; $env:KH_AUDIT_OFFLINE="1"
Set-Location "d:\Khdiamon\khdiamond-vnext"
python -m pytest -q -rs -p no:cacheprovider
```
- **Exit Code**: `0`
- **Observed Result**: **`228 passed, 0 failed, 3 skipped in 79.58s`**
- **Skipped (3 on Windows NTFS)**:
  - `tests/unit/test_queue.py:161` — `POSIX mode bits only`
  - `tests/unit/test_security_accounts.py:57` — `POSIX permission bits only`
  - `tests/unit/test_security_accounts.py:82` — `POSIX permission bits only`

### Syntax Parse Gate
```powershell
python -c "import ast; from pathlib import Path; [ast.parse(p.read_text(encoding='utf-8'), filename=str(p)) for p in sorted(Path(r'd:\Khdiamon\khdiamond-vnext').rglob('*.py'))]"
```
- **Exit Code**: `0` — **69 Python files parsed OK, 0 errors**.

---

## 2. New API-Independent Core Engine Test Coverage (21 New Tests — All `PASS`)

### `tests/unit/test_core_database_and_migrations.py` (9/9 `PASS`)
1. `test_creates_all_required_tables_and_no_secret_columns` — verifies all 20 tables (`media_items`, `movie_details`, `series_details`, `seasons`, `episodes`, `artwork`, `people`, `genres`, `media_genres`, `source_records`, `catalog_scans`, `accounts`, `account_sessions`, `account_media_access`, `download_jobs`, `download_attempts`, `download_events`, `media_files`, `settings`, `schema_migrations`), SQLite `integrity_check`, migration idempotency, and 0 secret columns.
2. `test_migration_checksum_mismatch_raises` — verifies checksum drift triggers `DatabaseError`.
3. `test_pre_migration_backup_created_for_existing_db` — verifies automatic online snapshot before upgrading a legacy 0.2.0 `history.db` while preserving legacy `downloads` rows.
4. `test_failed_migration_rolls_back_atomically` — verifies broken SQL rolls back cleanly without partial tables.
5. `test_transaction_and_nested_savepoint_rollback` — verifies inner savepoint and outer transaction rollback isolation.
6. `test_foreign_key_enforcement_and_cascade` — verifies `PRAGMA foreign_keys = ON` rejects orphan seasons and cascades series deletion cleanly.
7. `test_restart_persistence_and_online_backup` — verifies Khmer/English titles, runtime, accounts, settings survive DB close/reopen and online backup (`db.backup_to`).
8. `test_settings_rejects_secret_keys` — verifies `password`/`cookie`/`token`/`api_key` keys are rejected in `settings`.
9. `test_import_legacy_queue_json_non_destructive_and_idempotent` — verifies read-only import of legacy `queue.json`, `running -> queued` recovery, secret redaction, and idempotency.

### `tests/unit/test_core_models_and_repos.py` (8/8 `PASS`)
1. `test_never_merges_different_source_ids_with_same_title` — proves identical titles with different `source_id`/`canonical_url` stay distinct.
2. `test_movies_and_series_are_separate_content_types` — proves Movies and TVSeries with the same slug remain separate entities and separate counts.
3. `test_episode_a_and_b_variants_remain_separate_identities` — proves `S01E01-A` and `S01E01-B` remain distinct records across upserts.
4. `test_special_and_ova_separate_from_regular_seasons` — proves `SP01`, `OVA01`, and standalone `OVA` stay separate from regular seasons.
5. `test_reconciles_legacy_catalog_movie` — verifies `Movie.from_catalog_movie()` compatibility.
6. `test_artwork_people_genres_and_source_records` — verifies directors vs cast separation, normalized genres, artwork, and provenance records.
7. `test_one_movie_mapped_to_multiple_accounts_without_duplicating_movie` — verifies 1 movie row mapped to 2 accounts + non-secret session metadata.
8. `test_download_attempts_and_events_redact_secrets` — verifies URL tokens, passwords, and `x-stream-token` are redacted before persistence.

### `tests/integration/test_core_services_and_cli.py` (4/4 `PASS`)
1. `test_public_catalog_scan_checkpoints_complete_and_capped` — verifies capped scans report `ScanStatus.CAPPED`, full scans report `COMPLETE`, deduplication across pages, and guest items remain `DISCOVERED` (not downloadable).
2. `test_metadata_ingestion_selection_planning_queue_and_library_reconciliation` — exercises all 10 Core Services end-to-end (multilingual metadata, A/B episode variants, Specials, confirmed-only account assignment, expired session handling, DownloadPlan disposition counts, duplicate prevention, missing-file rejection on `mark_completed`, real verified file SHA-256 registration, `403` -> `UNAVAILABLE` + access `DENIED`, transient `TIMEOUT` -> `RETRY_WAIT`, restart crash recovery, disk reconciliation of deleted files -> `MISSING`, and `DiagnosticsService`).
3. `test_parse_episode_range_validation` — validates `S01E01-S01E12` parsing and invalid range rejection.
4. `test_cli_db_metadata_catalog_plan_queue_library_flow` — verifies unified CLI subcommands (`db status`, `db backup`, `metadata import-json`, `metadata show`, `catalog stats`, `catalog list`, `plan`, `queue list`, `library reconcile`).

---

## 3. Not Run / Remaining Verification Scope
- **POSIX permission tests (3)**: Skipped on Windows; **NOT RUN** on Linux or Termux/Android.
- **Real `ffprobe` media inspection**: `ffprobe` is not installed on host; `LibraryService` gracefully records `None` for video metadata when `ffprobe` is absent (tested without fabrication).
- **Live KhDiamond HTML / auth / downloads**: **NOT RUN** (offline phase).
