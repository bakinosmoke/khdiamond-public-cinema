"""CoreEngine — single modular monolith façade shared by CLI, API, and optional Bot.

Zero dependency on React, FastAPI, or HTTP request objects.
"""

from __future__ import annotations

from pathlib import Path

from khdiamon import BASE_DIR
from khdiamon.core.accounts.library_sync import LibrarySyncService
from khdiamon.core.accounts.service import AccessMappingService, AccountService
from khdiamon.core.accounts.session_pool import CredentialResolver, SessionPool
from khdiamon.core.catalog.service import CatalogService
from khdiamon.core.downloader import DownloadWorker, WorkerConfig
from khdiamon.core.library_files.service import LibraryService
from khdiamon.core.metadata.service import MediaService, MetadataService
from khdiamon.core.queue.service import DownloadQueueService
from khdiamon.core.selection.planner import DownloadPlanner
from khdiamon.core.selection.service import SelectionService
from khdiamon.diagnostics.service import DiagnosticsService
from khdiamon.storage.database import Database
from khdiamon.storage.migrations import run_migrations
from khdiamon.storage.repositories import (
    AccountRepository,
    CatalogScanRepository,
    DownloadJobRepository,
    MediaFileRepository,
    MediaRepository,
    SettingsRepository,
)
from khdiamon.storage.vault import EncryptedVault


class CoreEngine:
    """Authoritative application container for KhDiamond Premium vNext."""

    def __init__(
        self,
        *,
        db_path: Path | str | None = None,
        library_root: Path | str | None = None,
        auto_migrate: bool = True,
        backup_dir: Path | str | None = None,
        vault_path: Path | str | None = None,
        vault_passphrase: str | None = None,
        accounts_file: Path | str | None = None,
    ):
        resolved_db = Path(db_path) if db_path is not None else (Path(BASE_DIR) / "data" / "khdiamond.db")
        resolved_library = (
            Path(library_root)
            if library_root is not None
            else (Path(BASE_DIR) / "KhDiamond_Library")
        )
        self.db_path = resolved_db
        self.library_root = resolved_library
        self.db = Database(resolved_db)

        if auto_migrate:
            run_migrations(
                self.db,
                backup_dir=Path(backup_dir) if backup_dir is not None else None,
            )

        # Non-destructive performance indexes for fast shared-only catalog & poster joins
        for idx_sql in (
            "CREATE INDEX IF NOT EXISTS idx_ama_media_state_acct ON account_media_access(media_item_id, access_state, account_id)",
            "CREATE INDEX IF NOT EXISTS idx_artwork_media_kind ON artwork(media_item_id, kind)",
            "CREATE INDEX IF NOT EXISTS idx_media_type_updated ON media_items(content_type, updated_at DESC)",
        ):
            try:
                self.db.execute(idx_sql)
            except Exception:  # noqa: BLE001
                pass

        # Repositories
        self.media_repo = MediaRepository(self.db)
        self.scan_repo = CatalogScanRepository(self.db)
        self.account_repo = AccountRepository(self.db)
        self.job_repo = DownloadJobRepository(self.db)
        self.file_repo = MediaFileRepository(self.db)
        self.settings_repo = SettingsRepository(self.db)

        # Encrypted vault + credential resolution + reusable session pool
        self.vault_path = (
            Path(vault_path)
            if vault_path is not None
            else (
                resolved_db.parent / "vault.json"
                if db_path is not None
                else (Path(BASE_DIR) / "data" / "vault.json")
            )
        )
        self.vault = EncryptedVault(self.vault_path, passphrase=vault_passphrase)
        self.credential_resolver = CredentialResolver(
            self.vault,
            accounts_file=(
                Path(accounts_file)
                if accounts_file is not None
                else (Path(BASE_DIR) / "accounts.txt")
            ),
        )
        self.session_pool = SessionPool(
            self.credential_resolver,
            vault=self.vault,
            account_repo=self.account_repo,
        )

        # 10 Core Services
        self.media = MediaService(self.media_repo)
        self.metadata = MetadataService(self.media_repo)
        self.catalog = CatalogService(self.media_repo, self.scan_repo)
        self.accounts = AccountService(self.account_repo, self.vault)
        self.access = AccessMappingService(self.account_repo, self.job_repo)
        self.selection = SelectionService(
            self.media_repo, self.account_repo, self.file_repo, self.job_repo
        )
        self.library = LibraryService(self.file_repo, self.library_root)
        self.planner = DownloadPlanner(
            self.access, self.file_repo, self.job_repo, self.library_root
        )
        self.queue = DownloadQueueService(self.job_repo, self.library, self.access)
        self.library_sync = LibrarySyncService(
            self.account_repo,
            self.media_repo,
            self.access,
            self.session_pool,
            vault=self.vault,
        )
        self.diagnostics = DiagnosticsService(
            self.db,
            self.media_repo,
            self.account_repo,
            self.job_repo,
            self.file_repo,
            self.library_root,
        )

        # Download executor (Phase 6) — defaults to fast 12 parallel segments
        import os

        try:
            parallel_segs = int(os.environ.get("KHDIAMOND_PARALLEL_SEGMENTS", "12"))
            parallel_segs = max(1, min(64, parallel_segs))
        except ValueError:
            parallel_segs = 12

        self.runner = DownloadWorker(
            self.queue,
            self.account_repo,
            self.media_repo,
            self.library,
            self.session_pool,
            vault=self.vault,
            config=WorkerConfig(parallel=parallel_segs),
        )

    def close(self) -> None:
        try:
            self.session_pool.close_all()
        except Exception:  # noqa: BLE001
            pass
        self.db.close()

    def __enter__(self) -> CoreEngine:
        return self

    def __exit__(self, exc_type, exc, tb) -> None:
        self.close()
