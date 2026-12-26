"""Unit tests for SQLite database manager, migrations, transactions, FKs, rollback, and restart."""

from __future__ import annotations

import json
import sqlite3

import pytest

from khdiamon.core.models import (
    Account,
    ContentType,
    Episode,
    MediaItem,
    Movie,
    Season,
    TVSeries,
)
from khdiamon.storage import (
    MIGRATIONS,
    AccountRepository,
    Database,
    DatabaseError,
    MediaRepository,
    Migration,
    SettingsRepository,
    applied_migrations,
    import_legacy_queue_json,
    inspect_legacy_downloads_count,
    pending_migrations,
    run_migrations,
    verify_no_secret_columns,
)

EXPECTED_TABLES = {
    "media_items",
    "movie_details",
    "series_details",
    "seasons",
    "episodes",
    "artwork",
    "people",
    "genres",
    "media_genres",
    "source_records",
    "catalog_scans",
    "accounts",
    "account_sessions",
    "account_media_access",
    "download_jobs",
    "download_attempts",
    "download_events",
    "media_files",
    "settings",
    "schema_migrations",
}


class TestDatabaseMigrations:
    def test_creates_all_required_tables_and_no_secret_columns(self, tmp_path):
        db = Database(tmp_path / "khdiamond.db")
        try:
            applied = run_migrations(db)
            assert len(applied) == len(MIGRATIONS)
            assert EXPECTED_TABLES.issubset(set(db.table_names()))
            assert db.integrity_check() is True
            assert verify_no_secret_columns(db) == []
            assert pending_migrations(db) == []
            # Idempotent second call
            assert run_migrations(db) == []
        finally:
            db.close()

    def test_migration_checksum_mismatch_raises(self, tmp_path):
        db = Database(tmp_path / "khdiamond.db")
        try:
            run_migrations(db)
            tampered = (
                Migration("0001", "initial_catalog_and_media", ("SELECT 1",)),
                *MIGRATIONS[1:],
            )
            with pytest.raises(DatabaseError, match="checksum mismatch"):
                run_migrations(db, migrations=tampered)
        finally:
            db.close()

    def test_pre_migration_backup_created_for_existing_db(self, tmp_path):
        db_path = tmp_path / "existing.db"
        # Create a legacy 0.2.0 history.db with downloads table and 1 row
        raw = sqlite3.connect(str(db_path))
        raw.execute(
            "CREATE TABLE downloads (post TEXT, account TEXT, title TEXT, quality TEXT, size_mb REAL, status TEXT, date TEXT, uploaded TEXT, PRIMARY KEY (post, account, quality))"
        )
        raw.execute(
            "INSERT INTO downloads VALUES ('p1', 'u@example.test', 'Legacy Movie', '720', 500.0, 'OK', '2026-01-01', 'no')"
        )
        raw.commit()
        raw.close()

        backup_dir = tmp_path / "backups"
        db = Database(db_path)
        try:
            applied = run_migrations(db, backup_dir=backup_dir)
            assert len(applied) == len(MIGRATIONS)
            snaps = list(backup_dir.glob("db_pre_migration_*.db"))
            assert len(snaps) == 1
            # Legacy downloads table and its row are completely preserved
            assert inspect_legacy_downloads_count(db_path) == 1
            assert inspect_legacy_downloads_count(snaps[0]) == 1
        finally:
            db.close()

    def test_failed_migration_rolls_back_atomically(self, tmp_path):
        db = Database(tmp_path / "rollback_mig.db")
        try:
            bad = (
                MIGRATIONS[0],
                Migration(
                    "0002",
                    "broken_migration",
                    (
                        "CREATE TABLE temp_partial (id TEXT PRIMARY KEY)",
                        "THIS IS INVALID SQL",
                    ),
                ),
            )
            with pytest.raises(sqlite3.OperationalError):
                run_migrations(db, migrations=bad)
            # First migration committed; broken second migration completely rolled back
            assert "0001" in applied_migrations(db)
            assert "0002" not in applied_migrations(db)
            assert "temp_partial" not in db.table_names()
        finally:
            db.close()

    def test_transaction_and_nested_savepoint_rollback(self, tmp_path):
        db = Database(tmp_path / "tx.db")
        try:
            run_migrations(db)
            repo = MediaRepository(db)
            m1 = Movie(
                media=MediaItem(
                    content_type=ContentType.MOVIE,
                    source_id="mov-1",
                    canonical_url="https://khdiamond.net/movies/mov-1/",
                    title_english="Keep Me",
                )
            )
            m2 = Movie(
                media=MediaItem(
                    content_type=ContentType.MOVIE,
                    source_id="mov-2",
                    canonical_url="https://khdiamond.net/movies/mov-2/",
                    title_english="Roll Me Back",
                )
            )
            with db.transaction():
                repo.upsert_movie(m1)
                with pytest.raises(RuntimeError), db.transaction():
                    repo.upsert_movie(m2)
                    raise RuntimeError("abort inner savepoint")

            assert repo.get_movie("mov-1") is not None
            assert repo.get_movie("mov-2") is None

            # Outer transaction rollback
            with pytest.raises(RuntimeError), db.transaction():
                repo.upsert_movie(m2)
                raise RuntimeError("abort outer")
            assert repo.get_movie("mov-2") is None
        finally:
            db.close()

    def test_foreign_key_enforcement_and_cascade(self, tmp_path):
        db = Database(tmp_path / "fk.db")
        try:
            run_migrations(db)
            media_repo = MediaRepository(db)
            # Reject orphan season referencing nonexistent series
            with pytest.raises(sqlite3.IntegrityError):
                media_repo.upsert_season(Season(series_id="does-not-exist", season_number=1))

            # Cascade delete series -> seasons & episodes
            series, _ = media_repo.upsert_series(
                TVSeries(
                    media=MediaItem(
                        content_type=ContentType.TV_SERIES,
                        source_id="ser-1",
                        canonical_url="https://khdiamond.net/tvshows/ser-1/",
                        title_english="Cascade Show",
                    )
                )
            )
            media_repo.upsert_episode(
                Episode(
                    series_id=series.id,
                    season_number=1,
                    episode_number=1,
                    title="Ep 1",
                )
            )
            assert len(media_repo.list_episodes(series.id)) == 1
            assert media_repo.delete_media_item(series.id) is True
            assert media_repo.list_seasons(series.id) == []
            assert media_repo.list_episodes(series.id) == []
        finally:
            db.close()

    def test_restart_persistence_and_online_backup(self, tmp_path):
        db_path = tmp_path / "persist.db"
        db = Database(db_path)
        run_migrations(db)
        media_repo = MediaRepository(db)
        acct_repo = AccountRepository(db)
        settings_repo = SettingsRepository(db)

        media_repo.upsert_movie(
            Movie(
                media=MediaItem(
                    content_type=ContentType.MOVIE,
                    source_id="persist-mov",
                    canonical_url="https://khdiamond.net/movies/persist-mov/",
                    title_khmer="សមរភូមិជើងឯកបាល់ទះ",
                    title_english="HAIKYU!! The Dumpster Battle",
                ),
                runtime_minutes=84,
            )
        )
        acct = acct_repo.upsert_account(Account.from_identifier("owner@example.test"))
        settings_repo.set("default_quality", "1080")
        backup_path = db.backup_to(tmp_path / "snapshot.db")
        db.close()

        # Reopen fresh connection (simulated restart)
        db2 = Database(db_path)
        try:
            m = MediaRepository(db2).get_movie("persist-mov")
            assert m is not None
            assert m.media.title_khmer == "សមរភូមិជើងឯកបាល់ទះ"
            assert m.runtime_minutes == 84
            assert AccountRepository(db2).get(acct.id) is not None
            assert SettingsRepository(db2).get("default_quality") == "1080"
        finally:
            db2.close()

        # Verify online backup contains exact same data
        db_bak = Database(backup_path)
        try:
            assert db_bak.integrity_check() is True
            assert MediaRepository(db_bak).get_movie("persist-mov") is not None
        finally:
            db_bak.close()

    def test_settings_rejects_secret_keys(self, tmp_path):
        db = Database(tmp_path / "settings.db")
        try:
            run_migrations(db)
            settings = SettingsRepository(db)
            for bad_key in ("account_password", "session_cookie", "auth_token", "api_key"):
                with pytest.raises(ValueError, match="prohibited"):
                    settings.set(bad_key, "never-store")
        finally:
            db.close()

    def test_import_legacy_queue_json_non_destructive_and_idempotent(self, tmp_path):
        qpath = tmp_path / "queue.json"
        payload = {
            "version": 1,
            "paused": False,
            "items": [
                {
                    "movie_id": "lfaexnexjhfzrxa",
                    "title": "Sample Movie",
                    "url": "https://khdiamond.net/movies/lfaexnexjhfzrxa/",
                    "status": "running",
                    "attempts": 1,
                    "error": "token=secretvalue123",
                },
                {
                    "movie_id": "evil",
                    "title": "Offsite",
                    "url": "https://evil.example/movies/bad/",
                    "status": "pending",
                },
            ],
        }
        original_text = json.dumps(payload)
        qpath.write_text(original_text, encoding="utf-8")

        db = Database(tmp_path / "migrated.db")
        try:
            run_migrations(db)
            r1 = import_legacy_queue_json(db, qpath)
            assert r1 == {"imported": 1, "skipped": 0, "rejected": 1}
            # Second import is idempotent
            r2 = import_legacy_queue_json(db, qpath)
            assert r2 == {"imported": 0, "skipped": 1, "rejected": 1}
            # Source queue.json untouched
            assert qpath.read_text(encoding="utf-8") == original_text
            # Interrupted 'running' job recovered to 'queued' and token redacted
            row = db.fetchone("SELECT status, last_error FROM download_jobs")
            assert row["status"] == "queued"
            assert "secretvalue123" not in (row["last_error"] or "")
        finally:
            db.close()
