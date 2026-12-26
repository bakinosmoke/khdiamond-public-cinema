"""KhDiamond Premium vNext Core Engine and Services."""

from khdiamon.core.accounts.library_sync import LibrarySyncResult, LibrarySyncService
from khdiamon.core.accounts.service import AccessMappingService, AccountService
from khdiamon.core.accounts.session_pool import CredentialResolver, SessionPool
from khdiamon.core.catalog.service import CatalogService
from khdiamon.core.downloader import DownloadWorker, WorkerConfig
from khdiamon.core.engine import CoreEngine
from khdiamon.core.library_files.service import LibraryService, ReconciliationSummary
from khdiamon.core.metadata.service import (
    MediaDetailBundle,
    MediaService,
    MetadataService,
)
from khdiamon.core.queue.service import DownloadQueueService
from khdiamon.core.selection.planner import DownloadPlan, DownloadPlanner, PlannedItem
from khdiamon.core.selection.service import (
    SelectionService,
    SelectionTarget,
    parse_episode_range,
)
from khdiamon.diagnostics.service import DiagnosticsReport, DiagnosticsService
from khdiamon.storage.vault import EncryptedVault, VaultError

__all__ = [
    "AccessMappingService",
    "AccountService",
    "CatalogService",
    "CoreEngine",
    "CredentialResolver",
    "DiagnosticsReport",
    "DiagnosticsService",
    "DownloadPlan",
    "DownloadPlanner",
    "DownloadQueueService",
    "DownloadWorker",
    "EncryptedVault",
    "LibraryService",
    "LibrarySyncResult",
    "LibrarySyncService",
    "MediaDetailBundle",
    "MediaService",
    "MetadataService",
    "PlannedItem",
    "ReconciliationSummary",
    "SelectionService",
    "SelectionTarget",
    "SessionPool",
    "VaultError",
    "WorkerConfig",
    "parse_episode_range",
]
