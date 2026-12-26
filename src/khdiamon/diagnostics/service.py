"""DiagnosticsService — real, sanitized environment, DB, tool, and queue health checks."""

from __future__ import annotations

import platform
import shutil
from dataclasses import dataclass
from pathlib import Path

from khdiamon import __version__
from khdiamon.storage.database import Database
from khdiamon.storage.migrations import (
    applied_migrations,
    pending_migrations,
    verify_no_secret_columns,
)
from khdiamon.storage.repositories import (
    AccountRepository,
    DownloadJobRepository,
    MediaFileRepository,
    MediaRepository,
)


@dataclass(frozen=True)
class DiagnosticsReport:
    package_version: str
    python_version: str
    platform_name: str
    db_integrity_ok: bool
    applied_migration_versions: list[str]
    pending_migration_versions: list[str]
    secret_column_violations: list[str]
    ffmpeg_available: bool
    ffprobe_available: bool
    curl_cffi_version: str | None
    cryptography_version: str | None
    bs4_version: str | None
    library_root_writable: bool
    library_free_mb: int | None
    media_counts: dict[str, int]
    account_total: int
    account_enabled: int
    queue_counts: dict[str, int]
    verified_files_count: int


def _optional_version(module_name: str) -> str | None:
    try:
        mod = __import__(module_name)
        return str(getattr(mod, "__version__", "installed"))
    except Exception:
        return None


class DiagnosticsService:
    """Produces sanitized operational diagnostics without secrets or raw credentials."""

    def __init__(
        self,
        db: Database,
        media_repo: MediaRepository,
        account_repo: AccountRepository,
        job_repo: DownloadJobRepository,
        file_repo: MediaFileRepository,
        library_root: Path | str,
    ):
        self.db = db
        self.media_repo = media_repo
        self.account_repo = account_repo
        self.job_repo = job_repo
        self.file_repo = file_repo
        self.library_root = Path(library_root).expanduser()

    def collect(self) -> DiagnosticsReport:
        applied = sorted(applied_migrations(self.db).keys())
        pending = [m.version for m in pending_migrations(self.db)]
        violations = verify_no_secret_columns(self.db)

        free_mb: int | None = None
        writable = False
        try:
            self.library_root.mkdir(parents=True, exist_ok=True)
            probe = self.library_root / ".khd_write_probe"
            probe.write_text("ok", encoding="utf-8")
            probe.unlink(missing_ok=True)
            writable = True
            free_mb = shutil.disk_usage(self.library_root).free // (1024 * 1024)
        except OSError:
            writable = False

        all_accounts = self.account_repo.list_accounts(only_enabled=False)
        enabled_accounts = self.account_repo.list_accounts(only_enabled=True)
        files = self.file_repo.list_files(limit=2000)
        verified_count = sum(
            1 for f in files if f.verification_status.value == "verified"
        )

        return DiagnosticsReport(
            package_version=__version__,
            python_version=platform.python_version(),
            platform_name=f"{platform.system()} {platform.release()}".strip(),
            db_integrity_ok=self.db.integrity_check(),
            applied_migration_versions=applied,
            pending_migration_versions=pending,
            secret_column_violations=violations,
            ffmpeg_available=bool(shutil.which("ffmpeg")),
            ffprobe_available=bool(shutil.which("ffprobe")),
            curl_cffi_version=_optional_version("curl_cffi"),
            cryptography_version=_optional_version("cryptography"),
            bs4_version=_optional_version("bs4"),
            library_root_writable=writable,
            library_free_mb=free_mb,
            media_counts=self.media_repo.count_by_type(),
            account_total=len(all_accounts),
            account_enabled=len(enabled_accounts),
            queue_counts=self.job_repo.counts_by_status(),
            verified_files_count=verified_count,
        )
