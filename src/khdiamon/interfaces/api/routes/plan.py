"""Plan build + enqueue endpoints for the KhDiamond Premium vNext dashboard API."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field

from khdiamon.core.models import EpisodeGrouping
from khdiamon.core.selection.service import SelectionTarget
from khdiamon.interfaces.api.deps import get_engine

router = APIRouter(tags=["plan"])


class PlanRequest(BaseModel):
    mode: str = "movies"
    media_id: str | None = None
    series_id: str | None = None
    season: int | str | None = None
    range: str | None = None
    grouping: str | None = None
    episode_ids: list[str] = Field(default_factory=list)
    missing_only: bool = False
    quality: str = "720"
    confirmed_only: bool = False


def _serialize_plan(plan) -> dict[str, Any]:
    items = []
    for p in plan.items:
        target = p.target
        media = target.media
        ep = target.episode
        items.append(
            {
                "media_id": media.id,
                "episode_id": ep.id if ep else None,
                "title": target.target_title,
                "source_url": target.source_url,
                "disposition": getattr(p.disposition, "value", str(p.disposition)),
                "assigned_account_id": p.assigned_account_id,
                "assigned_account_masked": p.assigned_account_masked,
                "reason": p.reason or None,
                "target_path": str(p.target_path) if p.target_path else None,
            }
        )
    return {
        "requested_quality": plan.requested_quality,
        "requires_bulk_confirmation": bool(plan.requires_bulk_confirmation),
        "selected_count": plan.selected_count,
        "ready_count": plan.ready_count,
        "already_downloaded_count": plan.already_downloaded_count,
        "duplicate_job_count": plan.duplicate_job_count,
        "unavailable_count": plan.unavailable_count,
        "needs_reauth_count": plan.needs_reauth_count,
        "estimated_total_bytes": plan.estimated_total_bytes,
        "items": items,
    }


def _parse_grouping(value: str | None) -> EpisodeGrouping | None:
    if not value:
        return None
    raw = str(value).strip().lower()
    for member in EpisodeGrouping:
        if raw == member.value.lower() or raw == member.name.lower():
            return member
    raise HTTPException(status_code=400, detail=f"Unsupported grouping: {value}")


@router.post("/plan")
def build_plan(body: PlanRequest, engine=Depends(get_engine)) -> dict[str, Any]:
    quality = (body.quality or "720").strip() or "720"

    if body.mode == "movies":
        if body.media_id:
            media = engine.media_repo.get_media_item(body.media_id)
            if media is None:
                raise HTTPException(status_code=404, detail="Movie not found")
            targets = [SelectionTarget(media=media)]
        else:
            targets = engine.selection.select_movies(
                confirmed_only=bool(body.confirmed_only),
                not_downloaded_only=bool(body.missing_only),
            )
    elif body.mode == "series":
        if not body.series_id:
            raise HTTPException(status_code=400, detail="series_id is required for series mode")
        season_number: int | None
        if body.season is None or body.season == "" or str(body.season).lower() == "all":
            season_number = None
        else:
            try:
                season_number = int(body.season)
            except (TypeError, ValueError) as exc:
                raise HTTPException(
                    status_code=400, detail="season must be an integer or 'all'"
                ) from exc
        grouping = _parse_grouping(body.grouping)
        episode_range = body.range or None
        episode_ids = body.episode_ids or None
        try:
            targets = engine.selection.select_series_episodes(
                body.series_id,
                season_number=season_number,
                episode_ids=episode_ids,
                episode_range=episode_range,
                grouping=grouping,
                missing_only=bool(body.missing_only),
                confirmed_only=bool(body.confirmed_only),
            )
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
    else:
        raise HTTPException(status_code=400, detail=f"Unsupported mode: {body.mode}")

    plan = engine.planner.build_plan(targets, quality=quality)
    return _serialize_plan(plan)


class EnqueuePlanRequest(BaseModel):
    plan: dict[str, Any]
    confirm_bulk: bool = False


@router.post("/plan/enqueue")
def enqueue_plan(body: EnqueuePlanRequest, engine=Depends(get_engine)) -> dict[str, Any]:
    plan_data = body.plan or {}
    items = plan_data.get("items") or []
    ready_items = [it for it in items if it.get("disposition") == "ready"]

    if len(ready_items) >= engine.planner.BULK_CONFIRM_THRESHOLD and not body.confirm_bulk:
        raise HTTPException(
            status_code=400,
            detail=f"Bulk enqueue of {len(ready_items)} items requires confirm_bulk=true",
        )

    created = 0
    skipped_duplicates = 0
    for it in ready_items:
        media_id = it.get("media_id")
        episode_id = it.get("episode_id")
        requested_quality = (
            it.get("requested_quality") or plan_data.get("requested_quality") or "720"
        )
        if not media_id:
            skipped_duplicates += 1
            continue
        media = engine.media_repo.get_media_item(media_id)
        if media is None:
            skipped_duplicates += 1
            continue
        episode = engine.media_repo.get_episode(episode_id) if episode_id else None
        title = str(it.get("title") or media.display_title)
        source_url = str(
            it.get("source_url")
            or (episode.canonical_url if episode and episode.canonical_url else media.canonical_url)
        )
        _, was_created = engine.queue.enqueue_item(
            media_item_id=media.id,
            episode_id=episode.id if episode else None,
            content_type=media.content_type,
            title=title,
            source_url=source_url,
            requested_quality=str(requested_quality),
            assigned_account_id=it.get("assigned_account_id"),
            target_path=it.get("target_path"),
        )
        if was_created:
            created += 1
        else:
            skipped_duplicates += 1

    return {"created": created, "skipped_duplicates": skipped_duplicates}
