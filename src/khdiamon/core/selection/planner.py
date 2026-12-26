"""DownloadPlanner — pre-queue eligibility, duplicate, storage, and target-path analysis."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass, field
from pathlib import Path

from khdiamon.core.accounts.service import AccessMappingService
from khdiamon.core.library_files.service import build_library_path
from khdiamon.core.selection.service import SelectionTarget
from khdiamon.storage.repositories import DownloadJobRepository, MediaFileRepository


@dataclass
class PlannedItem:
    """Detailed pre-queue evaluation for a single Movie or Episode."""

    target: SelectionTarget
    requested_quality: str
    disposition: str  # ready | already_downloaded | duplicate_job | unavailable | needs_reauth
    assigned_account_id: str | None = None
    assigned_account_masked: str | None = None
    reason: str = ""
    target_path: str | None = None
    existing_file_path: str | None = None
    existing_job_id: str | None = None
    estimated_bytes: int | None = None


@dataclass
class DownloadPlan:
    """Summary and per-item breakdown shown to the user before creating queue jobs."""

    requested_quality: str
    items: list[PlannedItem] = field(default_factory=list)
    requires_bulk_confirmation: bool = False

    @property
    def selected_count(self) -> int:
        return len(self.items)

    @property
    def ready_items(self) -> list[PlannedItem]:
        return [i for i in self.items if i.disposition == "ready"]

    @property
    def ready_count(self) -> int:
        return len(self.ready_items)

    @property
    def already_downloaded_count(self) -> int:
        return sum(1 for i in self.items if i.disposition == "already_downloaded")

    @property
    def duplicate_job_count(self) -> int:
        return sum(1 for i in self.items if i.disposition == "duplicate_job")

    @property
    def unavailable_count(self) -> int:
        return sum(1 for i in self.items if i.disposition == "unavailable")

    @property
    def needs_reauth_count(self) -> int:
        return sum(1 for i in self.items if i.disposition == "needs_reauth")

    @property
    def estimated_total_bytes(self) -> int | None:
        known = [i.estimated_bytes for i in self.ready_items if i.estimated_bytes is not None]
        return sum(known) if known else None


class DownloadPlanner:
    """Computes an accurate pre-queue DownloadPlan without mutating the queue."""

    BULK_CONFIRM_THRESHOLD = 10

    def __init__(
        self,
        access_service: AccessMappingService,
        file_repo: MediaFileRepository,
        job_repo: DownloadJobRepository,
        library_root: Path | str,
    ):
        self.access_service = access_service
        self.file_repo = file_repo
        self.job_repo = job_repo
        self.library_root = Path(library_root)

    def build_plan(
        self,
        targets: Sequence[SelectionTarget],
        *,
        quality: str = "720",
        require_active_session: bool = True,
    ) -> DownloadPlan:
        planned: list[PlannedItem] = []
        seen_keys = set()

        for target in targets:
            ep_id = target.episode.id if target.episode else None
            dedupe_key = (target.media.id, ep_id)
            if dedupe_key in seen_keys:
                continue
            seen_keys.add(dedupe_key)

            target_path = str(
                build_library_path(self.library_root, target.media, target.episode)
            )

            existing_file = self.file_repo.find_verified(
                target.media.id, episode_id=ep_id, quality=quality
            )
            if existing_file is not None:
                planned.append(
                    PlannedItem(
                        target=target,
                        requested_quality=quality,
                        disposition="already_downloaded",
                        reason="verified local file already exists",
                        target_path=target_path,
                        existing_file_path=existing_file.file_path,
                    )
                )
                continue

            existing_job = self.job_repo.find_active_duplicate(
                target.media.id, episode_id=ep_id, requested_quality=quality
            )
            if existing_job is not None:
                planned.append(
                    PlannedItem(
                        target=target,
                        requested_quality=quality,
                        disposition="duplicate_job",
                        reason=f"active job already exists ({existing_job.status.value})",
                        target_path=target_path,
                        existing_job_id=existing_job.id,
                    )
                )
                continue

            account, reason = self.access_service.select_eligible_account(
                target.media.id,
                episode_id=ep_id,
                require_active_session=require_active_session,
            )
            if account is None:
                disposition = (
                    "needs_reauth" if reason == "needs_reauth" else "unavailable"
                )
                planned.append(
                    PlannedItem(
                        target=target,
                        requested_quality=quality,
                        disposition=disposition,
                        reason=reason,
                        target_path=target_path,
                    )
                )
                continue

            planned.append(
                PlannedItem(
                    target=target,
                    requested_quality=quality,
                    disposition="ready",
                    assigned_account_id=account.id,
                    assigned_account_masked=account.email_masked,
                    reason="confirmed eligible account selected",
                    target_path=target_path,
                )
            )

        plan = DownloadPlan(
            requested_quality=quality,
            items=planned,
            requires_bulk_confirmation=sum(
                1 for p in planned if p.disposition == "ready"
            )
            >= self.BULK_CONFIRM_THRESHOLD,
        )
        return plan
