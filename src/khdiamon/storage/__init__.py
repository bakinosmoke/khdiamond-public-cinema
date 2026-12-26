"""Storage layer: SQLite Database manager, migrations, and repositories."""

from khdiamon.storage.database import Database, DatabaseError
from khdiamon.storage.migrations import (
    MIGRATIONS,
    Migration,
    applied_migrations,
    import_legacy_queue_json,
    inspect_legacy_downloads_count,
    pending_migrations,
    run_migrations,
    verify_no_secret_columns,
)
from khdiamon.storage.repositories import (
    AccountRepository,
    CatalogScanRepository,
    DownloadJobRepository,
    MediaFileRepository,
    MediaRepository,
    SettingsRepository,
)

__all__ = [
    "MIGRATIONS",
    "AccountRepository",
    "CatalogScanRepository",
    "Database",
    "DatabaseError",
    "DownloadJobRepository",
    "MediaFileRepository",
    "MediaRepository",
    "Migration",
    "SettingsRepository",
    "applied_migrations",
    "import_legacy_queue_json",
    "inspect_legacy_downloads_count",
    "pending_migrations",
    "run_migrations",
    "verify_no_secret_columns",
]
