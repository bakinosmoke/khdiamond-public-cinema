"""Versioned SQLite schema migrations and non-destructive legacy import helpers.

SECURITY INVARIANT: No migration creates plaintext password, cookie, token, or
secret columns in SQLite. Credentials and session blobs belong exclusively in
the encrypted vault.
"""

from __future__ import annotations

import hashlib
import json
import logging
import sqlite3
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

from khdiamon.catalog import canonical_movie_url
from khdiamon.core.models.common import (
    ContentType,
    JobStatus,
    MediaState,
    new_id,
    utc_now,
)
from khdiamon.security import safe_error_text
from khdiamon.storage.database import Database, DatabaseError

logger = logging.getLogger("khdiamon.storage.migrations")


@dataclass(frozen=True)
class Migration:
    version: str
    name: str
    statements: tuple[str, ...]

    @property
    def checksum(self) -> str:
        joined = "\n".join(s.strip() for s in self.statements)
        return hashlib.sha256(joined.encode("utf-8")).hexdigest()


_MIGRATION_0001_STATEMENTS: tuple[str, ...] = (
    """
    CREATE TABLE IF NOT EXISTS media_items (
        id                  TEXT PRIMARY KEY,
        content_type        TEXT NOT NULL CHECK (content_type IN ('MOVIE', 'TV_SERIES', 'SPECIAL', 'OVA')),
        source_site         TEXT NOT NULL DEFAULT 'khdiamond.net',
        source_id           TEXT NOT NULL,
        canonical_url       TEXT NOT NULL,
        title_khmer         TEXT,
        title_english       TEXT,
        title_original      TEXT,
        synopsis_khmer      TEXT,
        synopsis_english    TEXT,
        release_date        TEXT,
        year                INTEGER,
        age_rating          TEXT,
        khdiamond_rating    REAL,
        khdiamond_votes     INTEGER,
        imdb_rating         REAL,
        imdb_votes          INTEGER,
        tmdb_rating         REAL,
        tmdb_votes          INTEGER,
        countries_json      TEXT NOT NULL DEFAULT '[]',
        availability_state  TEXT NOT NULL DEFAULT 'discovered',
        metadata_synced_at  TEXT,
        created_at          TEXT NOT NULL,
        updated_at          TEXT NOT NULL,
        UNIQUE (source_site, content_type, source_id),
        UNIQUE (canonical_url)
    )
    """,
    "CREATE INDEX IF NOT EXISTS idx_media_items_type ON media_items(content_type)",
    "CREATE INDEX IF NOT EXISTS idx_media_items_year ON media_items(year)",
    "CREATE INDEX IF NOT EXISTS idx_media_items_state ON media_items(availability_state)",
    "CREATE INDEX IF NOT EXISTS idx_media_items_updated ON media_items(updated_at)",
    """
    CREATE TABLE IF NOT EXISTS movie_details (
        media_item_id   TEXT PRIMARY KEY REFERENCES media_items(id) ON DELETE CASCADE,
        runtime_minutes INTEGER,
        tagline         TEXT,
        updated_at      TEXT NOT NULL
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS series_details (
        media_item_id   TEXT PRIMARY KEY REFERENCES media_items(id) ON DELETE CASCADE,
        first_air_date  TEXT,
        last_air_date   TEXT,
        series_status   TEXT,
        season_count    INTEGER NOT NULL DEFAULT 0,
        episode_count   INTEGER NOT NULL DEFAULT 0,
        updated_at      TEXT NOT NULL
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS seasons (
        id              TEXT PRIMARY KEY,
        series_id       TEXT NOT NULL REFERENCES media_items(id) ON DELETE CASCADE,
        grouping        TEXT NOT NULL DEFAULT 'SEASON' CHECK (grouping IN ('SEASON', 'SPECIAL', 'OVA')),
        season_number   INTEGER NOT NULL,
        title           TEXT,
        episode_count   INTEGER NOT NULL DEFAULT 0,
        air_date        TEXT,
        poster_url      TEXT,
        created_at      TEXT NOT NULL,
        updated_at      TEXT NOT NULL,
        UNIQUE (series_id, grouping, season_number)
    )
    """,
    "CREATE INDEX IF NOT EXISTS idx_seasons_series ON seasons(series_id)",
    """
    CREATE TABLE IF NOT EXISTS episodes (
        id                  TEXT PRIMARY KEY,
        series_id           TEXT NOT NULL REFERENCES media_items(id) ON DELETE CASCADE,
        season_id           TEXT REFERENCES seasons(id) ON DELETE SET NULL,
        grouping            TEXT NOT NULL DEFAULT 'SEASON' CHECK (grouping IN ('SEASON', 'SPECIAL', 'OVA')),
        season_number       INTEGER NOT NULL,
        episode_number      INTEGER NOT NULL,
        episode_label       TEXT NOT NULL,
        variant             TEXT NOT NULL DEFAULT '',
        source_id           TEXT NOT NULL DEFAULT '',
        canonical_url       TEXT,
        title               TEXT,
        synopsis            TEXT,
        runtime_minutes     INTEGER,
        release_date        TEXT,
        thumbnail_url       TEXT,
        extraction_status   TEXT NOT NULL DEFAULT 'extracted',
        availability_state  TEXT NOT NULL DEFAULT 'discovered',
        created_at          TEXT NOT NULL,
        updated_at          TEXT NOT NULL,
        UNIQUE (series_id, grouping, season_number, episode_number, variant)
    )
    """,
    "CREATE UNIQUE INDEX IF NOT EXISTS uq_episodes_canonical_url ON episodes(canonical_url) WHERE canonical_url IS NOT NULL AND canonical_url != ''",
    "CREATE INDEX IF NOT EXISTS idx_episodes_series_season ON episodes(series_id, grouping, season_number, episode_number)",
    "CREATE INDEX IF NOT EXISTS idx_episodes_season_id ON episodes(season_id)",
    """
    CREATE TABLE IF NOT EXISTS artwork (
        id              TEXT PRIMARY KEY,
        media_item_id   TEXT NOT NULL REFERENCES media_items(id) ON DELETE CASCADE,
        episode_id      TEXT REFERENCES episodes(id) ON DELETE CASCADE,
        kind            TEXT NOT NULL CHECK (kind IN ('poster', 'backdrop', 'gallery', 'thumbnail')),
        remote_url      TEXT NOT NULL,
        local_path      TEXT,
        alt_text        TEXT,
        width           INTEGER,
        height          INTEGER,
        created_at      TEXT NOT NULL
    )
    """,
    "CREATE UNIQUE INDEX IF NOT EXISTS uq_artwork_target_url ON artwork(media_item_id, COALESCE(episode_id, ''), kind, remote_url)",
    "CREATE INDEX IF NOT EXISTS idx_artwork_media ON artwork(media_item_id)",
    """
    CREATE TABLE IF NOT EXISTS people (
        id              TEXT PRIMARY KEY,
        media_item_id   TEXT NOT NULL REFERENCES media_items(id) ON DELETE CASCADE,
        name            TEXT NOT NULL,
        role            TEXT NOT NULL DEFAULT 'cast' CHECK (role IN ('director', 'cast', 'crew')),
        character_name  TEXT,
        profile_url     TEXT,
        UNIQUE (media_item_id, name, role)
    )
    """,
    "CREATE INDEX IF NOT EXISTS idx_people_media ON people(media_item_id, role)",
    "CREATE INDEX IF NOT EXISTS idx_people_name ON people(name)",
    """
    CREATE TABLE IF NOT EXISTS genres (
        id              TEXT PRIMARY KEY,
        slug            TEXT NOT NULL UNIQUE,
        name            TEXT NOT NULL
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS media_genres (
        media_item_id   TEXT NOT NULL REFERENCES media_items(id) ON DELETE CASCADE,
        genre_id        TEXT NOT NULL REFERENCES genres(id) ON DELETE CASCADE,
        PRIMARY KEY (media_item_id, genre_id)
    )
    """,
    "CREATE INDEX IF NOT EXISTS idx_media_genres_genre ON media_genres(genre_id)",
    """
    CREATE TABLE IF NOT EXISTS source_records (
        id                  TEXT PRIMARY KEY,
        media_item_id       TEXT REFERENCES media_items(id) ON DELETE CASCADE,
        episode_id          TEXT REFERENCES episodes(id) ON DELETE CASCADE,
        provider            TEXT NOT NULL DEFAULT 'khdiamond',
        source_id           TEXT NOT NULL,
        slug                TEXT,
        page_url            TEXT NOT NULL,
        content_type        TEXT NOT NULL CHECK (content_type IN ('MOVIE', 'TV_SERIES', 'SPECIAL', 'OVA')),
        extraction_status   TEXT NOT NULL DEFAULT 'ok',
        raw_hash            TEXT,
        last_seen_at        TEXT NOT NULL,
        last_synced_at      TEXT,
        UNIQUE (provider, content_type, source_id),
        UNIQUE (provider, page_url)
    )
    """,
    "CREATE INDEX IF NOT EXISTS idx_source_records_media ON source_records(media_item_id)",
    "CREATE INDEX IF NOT EXISTS idx_source_records_episode ON source_records(episode_id)",
    """
    CREATE TABLE IF NOT EXISTS catalog_scans (
        id                  TEXT PRIMARY KEY,
        provider            TEXT NOT NULL DEFAULT 'khdiamond',
        scan_scope          TEXT NOT NULL,
        account_id          TEXT,
        status              TEXT NOT NULL CHECK (status IN ('running', 'complete', 'partial', 'capped', 'interrupted', 'failed')),
        started_at          TEXT NOT NULL,
        finished_at         TEXT,
        current_page        INTEGER NOT NULL DEFAULT 0,
        total_pages         INTEGER,
        next_cursor_url     TEXT,
        items_discovered    INTEGER NOT NULL DEFAULT 0,
        items_new           INTEGER NOT NULL DEFAULT 0,
        items_updated       INTEGER NOT NULL DEFAULT 0,
        error_summary       TEXT
    )
    """,
    "CREATE INDEX IF NOT EXISTS idx_catalog_scans_scope ON catalog_scans(scan_scope, started_at)",
)

_MIGRATION_0002_STATEMENTS: tuple[str, ...] = (
    """
    CREATE TABLE IF NOT EXISTS accounts (
        id                      TEXT PRIMARY KEY,
        label                   TEXT,
        email_masked            TEXT NOT NULL,
        email_hash              TEXT NOT NULL UNIQUE,
        vault_ref               TEXT,
        enabled                 INTEGER NOT NULL DEFAULT 1 CHECK (enabled IN (0, 1)),
        authorized              INTEGER NOT NULL DEFAULT 1 CHECK (authorized IN (0, 1)),
        status                  TEXT NOT NULL DEFAULT 'unknown' CHECK (status IN ('unknown', 'valid', 'invalid', 'needs_reauth', 'disabled')),
        max_concurrency         INTEGER NOT NULL DEFAULT 1 CHECK (max_concurrency >= 1),
        consecutive_failures    INTEGER NOT NULL DEFAULT 0,
        total_auths             INTEGER NOT NULL DEFAULT 0,
        last_login_at           TEXT,
        last_library_sync_at    TEXT,
        last_error              TEXT,
        created_at              TEXT NOT NULL,
        updated_at              TEXT NOT NULL
    )
    """,
    "CREATE INDEX IF NOT EXISTS idx_accounts_enabled ON accounts(enabled, authorized, status)",
    """
    CREATE TABLE IF NOT EXISTS account_sessions (
        id                  TEXT PRIMARY KEY,
        account_id          TEXT NOT NULL REFERENCES accounts(id) ON DELETE CASCADE,
        status              TEXT NOT NULL DEFAULT 'unknown' CHECK (status IN ('active', 'expired', 'revoked', 'invalid', 'unknown')),
        vault_key_ref       TEXT,
        created_at          TEXT NOT NULL,
        last_used_at        TEXT,
        last_verified_at    TEXT,
        expires_at          TEXT,
        revoked_at          TEXT,
        failure_reason      TEXT
    )
    """,
    "CREATE INDEX IF NOT EXISTS idx_account_sessions_account ON account_sessions(account_id, status)",
    """
    CREATE TABLE IF NOT EXISTS account_media_access (
        id                      TEXT PRIMARY KEY,
        account_id              TEXT NOT NULL REFERENCES accounts(id) ON DELETE CASCADE,
        media_item_id           TEXT NOT NULL REFERENCES media_items(id) ON DELETE CASCADE,
        episode_id              TEXT REFERENCES episodes(id) ON DELETE CASCADE,
        access_state            TEXT NOT NULL DEFAULT 'unknown' CHECK (access_state IN ('in_library', 'confirmed', 'denied', 'unavailable', 'stale', 'unknown')),
        evidence_source         TEXT NOT NULL DEFAULT '',
        observed_qualities_json TEXT NOT NULL DEFAULT '[]',
        confirmed_at            TEXT,
        last_checked_at         TEXT NOT NULL,
        expires_at              TEXT,
        denial_reason           TEXT,
        updated_at              TEXT NOT NULL
    )
    """,
    "CREATE UNIQUE INDEX IF NOT EXISTS uq_access_account_target ON account_media_access(account_id, media_item_id, COALESCE(episode_id, ''))",
    "CREATE INDEX IF NOT EXISTS idx_access_media_state ON account_media_access(media_item_id, episode_id, access_state)",
    "CREATE INDEX IF NOT EXISTS idx_access_account_state ON account_media_access(account_id, access_state)",
)

_MIGRATION_0003_STATEMENTS: tuple[str, ...] = (
    """
    CREATE TABLE IF NOT EXISTS download_jobs (
        id                  TEXT PRIMARY KEY,
        media_item_id       TEXT NOT NULL REFERENCES media_items(id) ON DELETE CASCADE,
        episode_id          TEXT REFERENCES episodes(id) ON DELETE CASCADE,
        content_type        TEXT NOT NULL CHECK (content_type IN ('MOVIE', 'TV_SERIES', 'SPECIAL', 'OVA')),
        title               TEXT NOT NULL,
        source_url          TEXT NOT NULL,
        requested_quality   TEXT NOT NULL DEFAULT '720',
        resolved_quality    TEXT,
        assigned_account_id TEXT REFERENCES accounts(id) ON DELETE SET NULL,
        status              TEXT NOT NULL DEFAULT 'queued' CHECK (status IN (
                                'discovered', 'planned', 'queued', 'waiting',
                                'downloading', 'processing', 'verifying', 'completed',
                                'retry_wait', 'paused', 'cancelled', 'failed',
                                'unavailable', 'needs_reauth'
                            )),
        priority            INTEGER NOT NULL DEFAULT 0,
        attempt_count       INTEGER NOT NULL DEFAULT 0,
        max_attempts        INTEGER NOT NULL DEFAULT 3 CHECK (max_attempts >= 1),
        next_retry_at       TEXT,
        progress_percent    REAL NOT NULL DEFAULT 0.0,
        segments_done       INTEGER NOT NULL DEFAULT 0,
        segments_total      INTEGER NOT NULL DEFAULT 0,
        bytes_downloaded    INTEGER NOT NULL DEFAULT 0,
        estimated_bytes     INTEGER,
        target_path         TEXT,
        staging_path        TEXT,
        error_class         TEXT,
        last_error          TEXT,
        created_at          TEXT NOT NULL,
        updated_at          TEXT NOT NULL,
        started_at          TEXT,
        completed_at        TEXT
    )
    """,
    "CREATE INDEX IF NOT EXISTS idx_download_jobs_status ON download_jobs(status, priority DESC, created_at ASC)",
    "CREATE INDEX IF NOT EXISTS idx_download_jobs_target ON download_jobs(media_item_id, episode_id, requested_quality)",
    "CREATE INDEX IF NOT EXISTS idx_download_jobs_account ON download_jobs(assigned_account_id, status)",
    """
    CREATE TABLE IF NOT EXISTS download_attempts (
        id                  TEXT PRIMARY KEY,
        job_id              TEXT NOT NULL REFERENCES download_jobs(id) ON DELETE CASCADE,
        attempt_number      INTEGER NOT NULL,
        account_id          TEXT REFERENCES accounts(id) ON DELETE SET NULL,
        started_at          TEXT NOT NULL,
        finished_at         TEXT,
        outcome             TEXT NOT NULL DEFAULT 'running',
        error_class         TEXT,
        error_message       TEXT,
        bytes_transferred   INTEGER NOT NULL DEFAULT 0,
        UNIQUE (job_id, attempt_number)
    )
    """,
    "CREATE INDEX IF NOT EXISTS idx_download_attempts_job ON download_attempts(job_id)",
    """
    CREATE TABLE IF NOT EXISTS download_events (
        id          TEXT PRIMARY KEY,
        job_id      TEXT NOT NULL REFERENCES download_jobs(id) ON DELETE CASCADE,
        account_id  TEXT REFERENCES accounts(id) ON DELETE SET NULL,
        event_type  TEXT NOT NULL,
        from_status TEXT,
        to_status   TEXT,
        message     TEXT,
        created_at  TEXT NOT NULL
    )
    """,
    "CREATE INDEX IF NOT EXISTS idx_download_events_job ON download_events(job_id, created_at)",
    """
    CREATE TABLE IF NOT EXISTS media_files (
        id                  TEXT PRIMARY KEY,
        media_item_id       TEXT NOT NULL REFERENCES media_items(id) ON DELETE CASCADE,
        episode_id          TEXT REFERENCES episodes(id) ON DELETE CASCADE,
        job_id              TEXT REFERENCES download_jobs(id) ON DELETE SET NULL,
        file_path           TEXT NOT NULL UNIQUE,
        file_size_bytes     INTEGER NOT NULL DEFAULT 0,
        quality             TEXT,
        container           TEXT,
        video_codec         TEXT,
        audio_codec         TEXT,
        width               INTEGER,
        height              INTEGER,
        duration_seconds    REAL,
        sha256              TEXT,
        verification_status TEXT NOT NULL DEFAULT 'unverified' CHECK (verification_status IN ('unverified', 'verified', 'missing', 'corrupt')),
        verified_at         TEXT,
        created_at          TEXT NOT NULL,
        updated_at          TEXT NOT NULL
    )
    """,
    "CREATE INDEX IF NOT EXISTS idx_media_files_target ON media_files(media_item_id, episode_id, verification_status)",
    """
    CREATE TABLE IF NOT EXISTS settings (
        key         TEXT PRIMARY KEY,
        value_json  TEXT NOT NULL,
        updated_at  TEXT NOT NULL
    )
    """,
)

_MIGRATION_0004_STATEMENTS: tuple[str, ...] = (
    """
    CREATE TABLE IF NOT EXISTS blocked_accounts (
        id              TEXT PRIMARY KEY,
        email_hash      TEXT NOT NULL UNIQUE,
        reason          TEXT NOT NULL DEFAULT '',
        blocked_at      TEXT NOT NULL,
        blocked_by      TEXT NOT NULL DEFAULT 'auto',
        source_account_id TEXT REFERENCES accounts(id) ON DELETE SET NULL
    )
    """,
    "CREATE INDEX IF NOT EXISTS idx_blocked_accounts_email_hash ON blocked_accounts(email_hash)",
    "CREATE INDEX IF NOT EXISTS idx_blocked_accounts_blocked_at ON blocked_accounts(blocked_at)",
)

_MIGRATION_0005_STATEMENTS: tuple[str, ...] = (
    "ALTER TABLE accounts ADD COLUMN provider TEXT NOT NULL DEFAULT 'khdiamond'",
    "CREATE INDEX IF NOT EXISTS idx_accounts_provider ON accounts(provider, enabled, status)",
)

MIGRATIONS: tuple[Migration, ...] = (
    Migration("0001", "initial_catalog_and_media", _MIGRATION_0001_STATEMENTS),
    Migration("0002", "accounts_sessions_and_access", _MIGRATION_0002_STATEMENTS),
    Migration("0003", "queue_files_and_settings", _MIGRATION_0003_STATEMENTS),
    Migration("0004", "blocked_accounts_denylist", _MIGRATION_0004_STATEMENTS),
    Migration("0005", "account_provider_multi_platform", _MIGRATION_0005_STATEMENTS),
)

_SCHEMA_MIGRATIONS_SQL = """
CREATE TABLE IF NOT EXISTS schema_migrations (
    version     TEXT PRIMARY KEY,
    name        TEXT NOT NULL,
    checksum    TEXT NOT NULL,
    applied_at  TEXT NOT NULL
)
"""

_DISALLOWED_SECRET_COLUMNS = frozenset({
    "password",
    "passwd",
    "pwd",
    "cookie",
    "cookies",
    "token",
    "access_token",
    "refresh_token",
    "stream_token",
    "secret",
    "session_cookie",
    "raw_email",
})


def ensure_migrations_table(db: Database) -> None:
    with db.transaction() as conn:
        conn.execute(_SCHEMA_MIGRATIONS_SQL)


def applied_migrations(db: Database) -> dict[str, tuple[str, str, str]]:
    ensure_migrations_table(db)
    rows = db.fetchall(
        "SELECT version, name, checksum, applied_at FROM schema_migrations ORDER BY version ASC"
    )
    return {
        str(r["version"]): (str(r["name"]), str(r["checksum"]), str(r["applied_at"]))
        for r in rows
    }


def pending_migrations(db: Database, migrations: tuple[Migration, ...] = MIGRATIONS) -> list[Migration]:
    applied = applied_migrations(db)
    return [m for m in migrations if m.version not in applied]


def verify_no_secret_columns(db: Database) -> list[str]:
    """Audit every table column name to enforce zero plaintext secret fields."""
    violations: list[str] = []
    for table in db.table_names():
        for col in db.table_columns(table):
            if col.casefold() in _DISALLOWED_SECRET_COLUMNS:
                violations.append(f"{table}.{col}")
    return violations


def run_migrations(
    db: Database,
    *,
    migrations: tuple[Migration, ...] = MIGRATIONS,
    backup_dir: Path | None = None,
) -> list[str]:
    """Apply all pending migrations transactionally, verifying checksums of applied ones."""
    applied = applied_migrations(db)

    for mig in migrations:
        if mig.version in applied:
            _, stored_checksum, _ = applied[mig.version]
            if stored_checksum != mig.checksum:
                raise DatabaseError(
                    f"migration checksum mismatch for {mig.version}_{mig.name}"
                )

    to_apply = [m for m in migrations if m.version not in applied]
    if not to_apply:
        return []

    if backup_dir is not None and db.path.exists() and db.path.stat().st_size > 0:
        stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
        snap = Path(backup_dir) / f"db_pre_migration_{to_apply[0].version}_{stamp}.db"
        db.backup_to(snap)
        logger.info("created pre-migration snapshot %s", snap.name)

    newly_applied: list[str] = []
    for mig in to_apply:
        with db.transaction() as conn:
            for stmt in mig.statements:
                conn.execute(stmt)
            conn.execute(
                "INSERT INTO schema_migrations (version, name, checksum, applied_at) VALUES (?, ?, ?, ?)",
                (mig.version, mig.name, mig.checksum, utc_now()),
            )
        newly_applied.append(f"{mig.version}_{mig.name}")
        logger.info("applied migration %s_%s", mig.version, mig.name)

    violations = verify_no_secret_columns(db)
    if violations:
        raise DatabaseError(
            f"schema policy violation: disallowed secret columns {violations}"
        )
    return newly_applied


def import_legacy_queue_json(db: Database, queue_json_path: Path | str) -> dict[str, int]:
    """Non-destructively import items from a legacy 0.2.0 ``queue.json`` into SQLite.

    Never deletes or edits the source ``queue.json`` file. Safe to run repeatedly.
    """
    path = Path(queue_json_path)
    if not path.exists():
        return {"imported": 0, "skipped": 0, "rejected": 0}
    raw = json.loads(path.read_text(encoding="utf-8"))
    items = raw.get("items") if isinstance(raw, dict) else None
    if not isinstance(items, list):
        return {"imported": 0, "skipped": 0, "rejected": 0}

    status_map = {
        "pending": JobStatus.QUEUED.value,
        "running": JobStatus.QUEUED.value,  # crash-safe recovery
        "completed": JobStatus.COMPLETED.value,
        "failed": JobStatus.FAILED.value,
        "skipped": JobStatus.CANCELLED.value,
        "cancelled": JobStatus.CANCELLED.value,
    }
    imported = skipped = rejected = 0
    now = utc_now()

    with db.transaction() as conn:
        for entry in items:
            if not isinstance(entry, dict):
                rejected += 1
                continue
            url = canonical_movie_url(str(entry.get("url") or ""))
            if not url:
                rejected += 1
                continue
            slug = str(entry.get("movie_id") or url.rstrip("/").rsplit("/", 1)[-1])
            title = str(entry.get("title") or slug).strip() or slug
            row = conn.execute(
                "SELECT id FROM media_items WHERE canonical_url = ?", (url,)
            ).fetchone()
            if row is not None:
                media_id = str(row["id"])
            else:
                media_id = new_id()
                conn.execute(
                    """
                    INSERT INTO media_items (
                        id, content_type, source_site, source_id, canonical_url,
                        title_khmer, availability_state, created_at, updated_at
                    ) VALUES (?, ?, 'khdiamond.net', ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        media_id,
                        ContentType.MOVIE.value,
                        slug,
                        url,
                        title,
                        MediaState.DISCOVERED.value,
                        now,
                        now,
                    ),
                )
                conn.execute(
                    "INSERT OR IGNORE INTO movie_details (media_item_id, updated_at) VALUES (?, ?)",
                    (media_id, now),
                )
            existing_job = conn.execute(
                "SELECT id FROM download_jobs WHERE media_item_id = ? AND episode_id IS NULL AND source_url = ?",
                (media_id, url),
            ).fetchone()
            if existing_job is not None:
                skipped += 1
                continue
            mapped_status = status_map.get(
                str(entry.get("status") or "pending").lower(), JobStatus.QUEUED.value
            )
            err = safe_error_text(entry.get("error"), 300) if entry.get("error") else None
            conn.execute(
                """
                INSERT INTO download_jobs (
                    id, media_item_id, episode_id, content_type, title, source_url,
                    requested_quality, status, attempt_count, max_attempts,
                    target_path, last_error, created_at, updated_at
                ) VALUES (?, ?, NULL, ?, ?, ?, '720', ?, ?, 3, ?, ?, ?, ?)
                """,
                (
                    new_id(),
                    media_id,
                    ContentType.MOVIE.value,
                    title,
                    url,
                    mapped_status,
                    int(entry.get("attempts") or 0),
                    entry.get("output"),
                    err,
                    now,
                    now,
                ),
            )
            imported += 1

    return {"imported": imported, "skipped": skipped, "rejected": rejected}


def inspect_legacy_downloads_count(history_db_path: Path | str) -> int:
    """Read-only inspection of row count in a legacy ``history.db`` ``downloads`` table."""
    path = Path(history_db_path)
    if not path.exists():
        return 0
    conn = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
    try:
        tbl = conn.execute(
            "SELECT name FROM sqlite_master WHERE type='table' AND name='downloads'"
        ).fetchone()
        if not tbl:
            return 0
        row = conn.execute("SELECT COUNT(*) FROM downloads").fetchone()
        return int(row[0]) if row else 0
    finally:
        conn.close()
