"""Queue and job management endpoints for the KhDiamond Premium vNext dashboard API."""

from __future__ import annotations

import asyncio
import json
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.responses import StreamingResponse
from pydantic import BaseModel

from khdiamon.core.models import JobStatus
from khdiamon.interfaces.api.deps import get_engine

router = APIRouter(tags=["queue"])


def _job_to_dict(j) -> dict[str, Any]:
    return {
        "id": j.id,
        "media_item_id": j.media_item_id,
        "episode_id": j.episode_id,
        "content_type": getattr(j.content_type, "value", str(j.content_type)),
        "title": j.title,
        "source_url": j.source_url,
        "requested_quality": j.requested_quality,
        "resolved_quality": j.resolved_quality,
        "assigned_account_id": j.assigned_account_id,
        "status": getattr(j.status, "value", str(j.status)),
        "priority": int(j.priority),
        "attempt_count": int(j.attempt_count),
        "max_attempts": int(j.max_attempts),
        "next_retry_at": j.next_retry_at,
        "progress_percent": float(j.progress_percent),
        "segments_done": int(j.segments_done),
        "segments_total": int(j.segments_total),
        "bytes_downloaded": int(j.bytes_downloaded),
        "target_path": j.target_path,
        "error_class": (
            getattr(j.error_class, "value", str(j.error_class))
            if j.error_class is not None
            else None
        ),
        "last_error": j.last_error,
        "created_at": j.created_at,
        "started_at": j.started_at,
        "completed_at": j.completed_at,
    }


def _attempt_to_dict(a) -> dict[str, Any]:
    return {
        "id": a.id,
        "job_id": a.job_id,
        "attempt_number": int(a.attempt_number),
        "account_id": a.account_id,
        "started_at": a.started_at,
        "finished_at": a.finished_at,
        "outcome": a.outcome,
        "error_class": (
            getattr(a.error_class, "value", str(a.error_class))
            if a.error_class is not None
            else None
        ),
        "error_message": a.error_message,
        "bytes_transferred": int(a.bytes_transferred),
    }


def _event_to_dict(e) -> dict[str, Any]:
    return {
        "id": e.id,
        "job_id": e.job_id,
        "event_type": e.event_type,
        "account_id": e.account_id,
        "from_status": e.from_status,
        "to_status": e.to_status,
        "message": e.message,
        "created_at": e.created_at,
    }


class RunRequest(BaseModel):
    once: bool = False


@router.get("/queue")
def list_queue(
    status: str | None = None,
    limit: int = Query(default=200, ge=1, le=500),
    offset: int = Query(default=0, ge=0),
    engine=Depends(get_engine),
) -> dict[str, Any]:
    statuses = None
    if status:
        try:
            statuses = [JobStatus(status.strip().lower())]
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=f"Invalid job status: {status}") from exc
    all_jobs = engine.queue.list_jobs(statuses=statuses, limit=offset + limit)
    page_jobs = all_jobs[offset : offset + limit]
    counts = engine.queue.counts()
    return {
        "jobs": [_job_to_dict(j) for j in page_jobs],
        "counts": counts,
    }


@router.post("/queue/run")
def run_queue(body: RunRequest | None = None, engine=Depends(get_engine)) -> dict[str, Any]:
    once = bool(body.once) if body else False
    worker = engine.runner
    if worker.is_running:
        return {"started": False, "active_job_id": worker.active_job_id}
    started = worker.start(once=once)
    return {"started": bool(started), "active_job_id": worker.active_job_id}


@router.get("/queue/run/status")
def queue_run_status(engine=Depends(get_engine)) -> dict[str, Any]:
    worker = engine.runner
    return {"running": bool(worker.is_running), "active_job_id": worker.active_job_id}


@router.get("/events")
async def stream_queue_events(
    once: bool = Query(default=False),
    interval: float = Query(default=2.0, ge=0.25, le=30.0),
    engine=Depends(get_engine),
) -> StreamingResponse:
    """Server-Sent Events stream of redacted queue + worker status snapshots."""

    async def _gen():
        while True:
            worker = engine.runner
            jobs = engine.queue.list_jobs(limit=100)
            payload = {
                "running": bool(worker.is_running),
                "active_job_id": worker.active_job_id,
                "counts": engine.queue.counts(),
                "jobs": [_job_to_dict(j) for j in jobs],
            }
            yield f"event: queue_snapshot\ndata: {json.dumps(payload, ensure_ascii=False)}\n\n"
            if once:
                break
            await asyncio.sleep(interval)

    return StreamingResponse(
        _gen(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


@router.get("/queue/{job_id}")
def get_queue_job(job_id: str, engine=Depends(get_engine)) -> dict[str, Any]:
    job = engine.queue.get_job(job_id)
    if job is None:
        raise HTTPException(status_code=404, detail="Job not found")
    attempts = engine.queue.list_attempts(job_id)
    events = engine.queue.list_events(job_id)
    return {
        "job": _job_to_dict(job),
        "attempts": [_attempt_to_dict(a) for a in attempts],
        "events": [_event_to_dict(e) for e in events],
    }


@router.post("/queue/{job_id}/pause")
def pause_queue_job(job_id: str, engine=Depends(get_engine)) -> dict[str, Any]:
    job = engine.queue.pause_job(job_id)
    if job is None:
        raise HTTPException(status_code=404, detail="Job not found or not active")
    return _job_to_dict(job)


@router.post("/queue/{job_id}/resume")
def resume_queue_job(job_id: str, engine=Depends(get_engine)) -> dict[str, Any]:
    job = engine.queue.resume_job(job_id)
    if job is None:
        raise HTTPException(status_code=404, detail="Job not found or not resumable")
    return _job_to_dict(job)


@router.post("/queue/{job_id}/cancel")
def cancel_queue_job(job_id: str, engine=Depends(get_engine)) -> dict[str, Any]:
    job = engine.queue.cancel_job(job_id)
    if job is None:
        raise HTTPException(status_code=404, detail="Job not found or already terminal")
    return _job_to_dict(job)
