"""Public media streaming (HTTP 206 Range + live HLS proxy) and fast download routes.

Everyone can watch and download movies using the owner's default shared account
pool without logging in or seeing any account credentials, cookies, or tokens.
"""

from __future__ import annotations

import asyncio
import math
import mimetypes
import re
import secrets
import threading
import time
from collections import OrderedDict
from pathlib import Path
from typing import Any
from urllib.parse import quote

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field

from khdiamon.core.models import (
    AccessState,
    AccountStatus,
    FileVerificationStatus,
    JobStatus,
)
from khdiamon.interfaces.api.deps import get_engine
from khdiamon.network import (
    BASE_URL,
    UA,
    AuthenticationError,
    EntitlementDeniedError,
    resolve_episode,
)

try:
    from curl_cffi.requests import AsyncSession as _CffiAsyncSession
except Exception:  # pragma: no cover
    _CffiAsyncSession = None  # type: ignore

router = APIRouter(tags=["streaming"])

CHUNK_SIZE = 1024 * 1024  # 1 MiB chunks for high throughput and low Termux RAM usage
LOCAL_TS_SEGMENT_BYTES = 188 * 20000  # 3,760,000 bytes (exact multiple of 188-byte MPEG-TS packets)
_HLS_CACHE_MAX = 64
_HLS_CACHE_TTL_SECONDS = 60 * 60  # 60 minutes for full-length movies
_account_resolve_locks: dict[str, threading.Lock] = {}
_account_locks_guard = threading.Lock()


def _lock_for_account(account_id: str) -> threading.Lock:
    with _account_locks_guard:
        lock = _account_resolve_locks.get(account_id)
        if lock is None:
            lock = threading.Lock()
            _account_resolve_locks[account_id] = lock
        return lock


class _HlsStreamEntry:
    __slots__ = (
        "stream_id",
        "media_id",
        "episode_id",
        "account_id",
        "segments",
        "segment_durations",
        "discontinuities",
        "resolved_quality",
        "duration_seconds",
        "headers",
        "created_at",
    )

    def __init__(
        self,
        *,
        stream_id: str,
        media_id: str,
        episode_id: str | None,
        account_id: str,
        segments: list[str],
        segment_durations: list[float],
        discontinuities: set[int],
        resolved_quality: str | None,
        duration_seconds: float,
        headers: dict[str, str],
    ) -> None:
        self.stream_id = stream_id
        self.media_id = media_id
        self.episode_id = episode_id
        self.account_id = account_id
        self.segments = segments
        self.segment_durations = segment_durations
        self.discontinuities = discontinuities
        self.resolved_quality = resolved_quality
        self.duration_seconds = duration_seconds
        self.headers = headers
        self.created_at = time.time()


_hls_cache: OrderedDict[str, _HlsStreamEntry] = OrderedDict()
_hls_lock = threading.Lock()


def _put_hls_entry(entry: _HlsStreamEntry) -> None:
    now = time.time()
    with _hls_lock:
        expired = [
            k
            for k, v in _hls_cache.items()
            if now - v.created_at > _HLS_CACHE_TTL_SECONDS
        ]
        for k in expired:
            _hls_cache.pop(k, None)
        _hls_cache[entry.stream_id] = entry
        _hls_cache.move_to_end(entry.stream_id)
        while len(_hls_cache) > _HLS_CACHE_MAX:
            _hls_cache.popitem(last=False)


def _get_hls_entry(stream_id: str) -> _HlsStreamEntry | None:
    now = time.time()
    with _hls_lock:
        entry = _hls_cache.get(stream_id)
        if entry is None:
            return None
        if now - entry.created_at > _HLS_CACHE_TTL_SECONDS:
            _hls_cache.pop(stream_id, None)
            return None
        _hls_cache.move_to_end(stream_id)
        return entry


def resolve_local_media_file_path(file_record: Any, library_root: Path) -> Path | None:
    """Resolve a MediaFile's actual path on disk, tolerating moved Termux folders."""
    raw = str(getattr(file_record, "file_path", "") or "").strip()
    if not raw:
        return None

    direct = Path(raw).expanduser()
    if direct.is_file():
        return direct

    normalized = raw.replace("\\", "/")
    for marker in ("/KhDiamond_Library/", "KhDiamond_Library/", "/downloads/", "downloads/"):
        idx = normalized.find(marker)
        if idx != -1:
            rel_part = normalized[idx + len(marker) :].lstrip("/")
            if rel_part:
                candidate = (Path(library_root).expanduser() / rel_part).resolve()
                try:
                    candidate.relative_to(Path(library_root).expanduser().resolve())
                except ValueError:
                    continue
                if candidate.is_file():
                    return candidate

    # Final fallback by basename inside Movies/ or Series/ under library_root
    basename = Path(normalized).name
    if basename:
        root_resolved = Path(library_root).expanduser()
        if root_resolved.is_dir():
            for sub in ("Movies", "Series", "Specials", "OVA"):
                sub_dir = root_resolved / sub
                if sub_dir.is_dir():
                    for match in sub_dir.rglob(basename):
                        if match.is_file():
                            return match
    return None


def inspect_container_header(path: Path) -> tuple[str, bool]:
    """Return ``(mime_type, is_mpegts_inside_mp4)`` by inspecting magic bytes."""
    suffix = path.suffix.lower()
    header = b""
    try:
        with path.open("rb") as fh:
            header = fh.read(200)
    except OSError:
        pass

    looks_mpegts = (
        len(header) >= 189 and header[0] == 0x47 and header[188] == 0x47
    ) or (len(header) >= 1 and header[0] == 0x47 and b"ftyp" not in header[:16])

    if suffix in (".mp4", ".m4v"):
        if looks_mpegts:
            return "video/mp2t", True
        return "video/mp4", False
    if suffix == ".mkv":
        return "video/x-matroska", False
    if suffix == ".webm":
        return "video/webm", False
    if suffix == ".ts":
        return "video/mp2t", False
    guessed, _ = mimetypes.guess_type(path.name)
    return guessed or "application/octet-stream", False


_RANGE_RE = re.compile(r"^bytes=(\d*)-(\d*)$")


def _parse_byte_range(range_header: str | None, file_size: int) -> tuple[int, int] | None:
    """Parse a single HTTP byte Range header into inclusive ``(start, end)``."""
    if not range_header:
        return None
    raw = range_header.strip()
    if "," in raw:
        # Multi-range not needed; let client fall back or take first range cleanly
        raw = raw.split(",", 1)[0].strip()
    m = _RANGE_RE.match(raw)
    if not m:
        return None
    start_s, end_s = m.group(1), m.group(2)
    if not start_s and not end_s:
        return None
    if not start_s:
        # Suffix range: bytes=-N
        suffix_len = int(end_s)
        if suffix_len <= 0:
            raise ValueError("Invalid suffix range")
        start = max(0, file_size - suffix_len)
        end = file_size - 1
        return start, end

    start = int(start_s)
    end = int(end_s) if end_s else file_size - 1
    if start >= file_size or start < 0 or end < start:
        raise ValueError("Range not satisfiable")
    end = min(end, file_size - 1)
    return start, end


def _iter_file_range(path: Path, start: int, length: int, chunk_size: int = CHUNK_SIZE):
    with path.open("rb") as fh:
        fh.seek(start)
        remaining = length
        while remaining > 0:
            read_size = min(chunk_size, remaining)
            data = fh.read(read_size)
            if not data:
                break
            remaining -= len(data)
            yield data


def _content_disposition(filename: str, *, attachment: bool) -> str:
    kind = "attachment" if attachment else "inline"
    ascii_fallback = re.sub(r'[^\x20-\x7E]+', "_", filename).replace('"', "_")
    if not ascii_fallback.strip("_."):
        ascii_fallback = "movie.mp4"
    utf8_quoted = quote(filename, safe="")
    return f"{kind}; filename=\"{ascii_fallback}\"; filename*=UTF-8''{utf8_quoted}"


def _serve_media_file(
    request: Request,
    path: Path,
    *,
    as_download: bool,
    download_name: str | None = None,
) -> Response:
    try:
        st = path.stat()
    except OSError as exc:
        raise HTTPException(status_code=404, detail="Media file not found on disk") from exc

    file_size = int(st.st_size)
    if file_size <= 0:
        raise HTTPException(status_code=404, detail="Media file is empty")

    mime_type, is_ts_in_mp4 = inspect_container_header(path)
    filename = download_name or path.name
    if as_download:
        # For downloads preserve standard video/mp4 or octet-stream so browsers save .mp4 cleanly
        content_type = "video/mp4" if path.suffix.lower() == ".mp4" else mime_type
    else:
        content_type = mime_type

    etag = f'"{st.st_mtime_ns:x}-{file_size:x}"'
    base_headers: dict[str, str] = {
        "Accept-Ranges": "bytes",
        "ETag": etag,
        "X-Content-Type-Options": "nosniff",
        "Content-Disposition": _content_disposition(filename, attachment=as_download),
        "Cache-Control": "no-store" if as_download else "public, max-age=3600",
    }
    if is_ts_in_mp4:
        base_headers["X-KhDiamond-Container-Note"] = "mpegts-in-mp4"

    range_header = request.headers.get("range")
    try:
        byte_range = _parse_byte_range(range_header, file_size)
    except ValueError as exc:
        raise HTTPException(
            status_code=416,
            detail="Requested Range Not Satisfiable",
            headers={"Content-Range": f"bytes */{file_size}", "Accept-Ranges": "bytes"},
        ) from exc

    is_head = request.method.upper() == "HEAD"

    if byte_range is not None:
        start, end = byte_range
        content_length = end - start + 1
        headers = {
            **base_headers,
            "Content-Range": f"bytes {start}-{end}/{file_size}",
            "Content-Length": str(content_length),
        }
        if is_head:
            return Response(status_code=206, headers=headers, media_type=content_type)
        return StreamingResponse(
            _iter_file_range(path, start, content_length),
            status_code=206,
            media_type=content_type,
            headers=headers,
        )

    headers = {
        **base_headers,
        "Content-Length": str(file_size),
    }
    if is_head:
        return Response(status_code=200, headers=headers, media_type=content_type)
    return StreamingResponse(
        _iter_file_range(path, 0, file_size),
        status_code=200,
        media_type=content_type,
        headers=headers,
    )


def _select_shared_pool_account(engine, media_id: str, episode_id: str | None = None):
    """Select the best enabled account from the owner's default shared pool.

    Prefers confirmed/in-library mapped accounts first (without requiring a
    pre-warmed SQLite session row, since SessionPool restores or logs in
    automatically), and falls back to other healthy enabled accounts in the
    default pool if no explicit mapping was synced yet.
    """
    account, _reason = engine.access.select_eligible_account(
        media_id,
        episode_id=episode_id,
        require_active_session=False,
    )
    if account is not None:
        return account

    # Fallback: use any enabled, authorized, healthy account from the owner's default pool
    enabled = engine.accounts.list_accounts(only_enabled=True)
    healthy = [
        a
        for a in enabled
        if a.authorized
        and getattr(a.status, "value", str(a.status))
        not in (
            AccountStatus.DISABLED.value,
            AccountStatus.INVALID.value,
            AccountStatus.NEEDS_REAUTH.value,
        )
    ]
    if healthy:
        healthy.sort(key=lambda a: (a.consecutive_failures, -a.total_auths, a.id))
        return healthy[0]
    return None


def _friendly_download_filename(engine, file_record: Any, path: Path) -> str:
    media = engine.media_repo.get_media_item(file_record.media_item_id)
    ext = path.suffix or ".mp4"
    if media is None:
        return path.name
    title = media.title_english or media.title_khmer or media.display_title
    if file_record.episode_id:
        ep = engine.media_repo.get_episode(file_record.episode_id)
        if ep is not None:
            return f"{title} - {ep.identity_code}{ext}"
    if media.year:
        return f"{title} ({media.year}){ext}"
    return f"{title}{ext}"


@router.api_route("/media-files/{file_id}/stream", methods=["GET", "HEAD"])
def stream_media_file(
    file_id: str,
    request: Request,
    engine=Depends(get_engine),
) -> Response:
    """Public HTTP Range (206) streaming endpoint for smooth browser playback."""
    record = engine.file_repo.get(file_id)
    if record is None:
        raise HTTPException(status_code=404, detail="Media file record not found")
    path = resolve_local_media_file_path(record, engine.library_root)
    if path is None:
        raise HTTPException(
            status_code=404,
            detail="Local media file is not present on disk yet",
        )
    return _serve_media_file(request, path, as_download=False)


@router.api_route("/media-files/{file_id}/download", methods=["GET", "HEAD"])
def download_media_file(
    file_id: str,
    request: Request,
    engine=Depends(get_engine),
) -> Response:
    """Public fast HTTP Range direct download endpoint (supports pause/resume & multi-connection)."""
    record = engine.file_repo.get(file_id)
    if record is None:
        raise HTTPException(status_code=404, detail="Media file record not found")
    path = resolve_local_media_file_path(record, engine.library_root)
    if path is None:
        raise HTTPException(
            status_code=404,
            detail="Local media file is not present on disk yet",
        )
    dl_name = _friendly_download_filename(engine, record, path)
    return _serve_media_file(request, path, as_download=True, download_name=dl_name)


@router.get("/media-files/{file_id}/local.m3u8")
def local_mpegts_hls_playlist(
    file_id: str,
    engine=Depends(get_engine),
) -> Response:
    """Serve a virtual VOD HLS playlist over a local MPEG-TS file (188-byte aligned)
    so hls.js can transmux and play raw TS downloads smoothly even when ffmpeg is absent."""
    record = engine.file_repo.get(file_id)
    if record is None:
        raise HTTPException(status_code=404, detail="Media file record not found")
    path = resolve_local_media_file_path(record, engine.library_root)
    if path is None:
        raise HTTPException(status_code=404, detail="Local media file is not present on disk")

    file_size = int(path.stat().st_size)
    if file_size <= 0:
        raise HTTPException(status_code=404, detail="Media file is empty")

    num_chunks = max(1, math.ceil(file_size / LOCAL_TS_SEGMENT_BYTES))
    total_dur = float(record.duration_seconds or 0.0)
    if total_dur <= 0:
        # Estimate ~1.5 Mbps (~187.5 KB/s) if ffprobe wasn't installed to record duration
        total_dur = max(6.0, file_size / (187_500.0))

    lines = [
        "#EXTM3U",
        "#EXT-X-VERSION:3",
        "#EXT-X-PLAYLIST-TYPE:VOD",
    ]
    seg_entries: list[tuple[int, float]] = []
    max_seg_dur = 6.0
    for idx in range(num_chunks):
        start = idx * LOCAL_TS_SEGMENT_BYTES
        end = min(file_size, start + LOCAL_TS_SEGMENT_BYTES)
        byte_len = max(1, end - start)
        seg_dur = max(0.5, total_dur * (byte_len / file_size))
        if seg_dur > max_seg_dur:
            max_seg_dur = seg_dur
        seg_entries.append((idx, seg_dur))

    lines.append(f"#EXT-X-TARGETDURATION:{max(6, int(math.ceil(max_seg_dur)))}")
    lines.append("#EXT-X-MEDIA-SEQUENCE:0")
    for idx, seg_dur in seg_entries:
        lines.append(f"#EXTINF:{seg_dur:.6f},")
        lines.append(f"/api/v1/media-files/{file_id}/local-seg/{idx}.ts")
    lines.append("#EXT-X-ENDLIST")

    return Response(
        content="\n".join(lines) + "\n",
        media_type="application/vnd.apple.mpegurl",
        headers={"Cache-Control": "no-store"},
    )


@router.get("/media-files/{file_id}/local-seg/{chunk_index}.ts")
def local_mpegts_hls_segment(
    file_id: str,
    chunk_index: int,
    engine=Depends(get_engine),
) -> Response:
    """Serve a single 188-byte-aligned MPEG-TS slice from a local media file."""
    record = engine.file_repo.get(file_id)
    if record is None:
        raise HTTPException(status_code=404, detail="Media file record not found")
    path = resolve_local_media_file_path(record, engine.library_root)
    if path is None:
        raise HTTPException(status_code=404, detail="Local media file is not present on disk")

    file_size = int(path.stat().st_size)
    start = chunk_index * LOCAL_TS_SEGMENT_BYTES
    if chunk_index < 0 or start >= file_size:
        raise HTTPException(status_code=404, detail="Chunk index out of range")
    length = min(LOCAL_TS_SEGMENT_BYTES, file_size - start)

    return StreamingResponse(
        _iter_file_range(path, start, length),
        status_code=200,
        media_type="video/mp2t",
        headers={
            "Content-Length": str(length),
            "Cache-Control": "public, max-age=3600",
        },
    )


@router.get("/stream/media/{media_id}/info")
def get_media_playback_info(
    media_id: str,
    episode_id: str | None = Query(default=None),
    engine=Depends(get_engine),
) -> dict[str, Any]:
    """Public playback & download availability check for Watch and MediaDetail pages."""
    media = engine.media_repo.get_media_item(media_id)
    if media is None:
        raise HTTPException(status_code=404, detail="Media not found")

    all_files = engine.library.list_files(media_item_id=media_id)
    matching_files = [
        f
        for f in all_files
        if (episode_id is None and f.episode_id is None)
        or (episode_id is not None and f.episode_id == episode_id)
    ]

    local_sources: list[dict[str, Any]] = []
    for f in matching_files:
        resolved = resolve_local_media_file_path(f, engine.library_root)
        if resolved is not None:
            mime_type, is_ts_in_mp4 = inspect_container_header(resolved)
            local_sources.append(
                {
                    "file_id": f.id,
                    "quality": f.quality,
                    "file_size_bytes": int(resolved.stat().st_size),
                    "duration_seconds": f.duration_seconds,
                    "mime_type": mime_type,
                    "is_mpegts_in_mp4": is_ts_in_mp4,
                    "stream_url": f"/api/v1/media-files/{f.id}/stream",
                    "local_hls_url": f"/api/v1/media-files/{f.id}/local.m3u8"
                    if is_ts_in_mp4
                    else None,
                    "download_url": f"/api/v1/media-files/{f.id}/download",
                }
            )

    pool_account = _select_shared_pool_account(engine, media_id, episode_id=episode_id)
    can_live_stream = bool(pool_account is not None and media.canonical_url)

    # Check if there is an active download job for this media/episode
    active_job_info = None
    for j in engine.queue.list_jobs(limit=100):
        st = getattr(j.status, "value", str(j.status))
        if (
            j.media_item_id == media_id
            and j.episode_id == episode_id
            and st in ("queued", "waiting", "downloading", "processing", "verifying", "retry_wait")
        ):
            active_job_info = {
                "job_id": j.id,
                "status": st,
                "progress_percent": float(j.progress_percent),
                "segments_done": int(j.segments_done),
                "segments_total": int(j.segments_total),
                "bytes_downloaded": int(j.bytes_downloaded),
            }
            break

    hls_url = f"/api/v1/stream/media/{media_id}/playlist.m3u8"
    if episode_id:
        hls_url += f"?episode_id={quote(episode_id)}"

    return {
        "media_id": media_id,
        "episode_id": episode_id,
        "title": media.display_title,
        "poster_url": next(
            (a.remote_url for a in engine.media_repo.list_artwork(media_id) if a.kind == "poster" and a.remote_url),
            None,
        ),
        "local_files": local_sources,
        "can_live_stream": can_live_stream,
        "live_hls_url": hls_url if can_live_stream else None,
        "active_job": active_job_info,
    }


@router.get("/stream/media/{media_id}/playlist.m3u8")
def live_hls_playlist(
    media_id: str,
    episode_id: str | None = Query(default=None),
    quality: str = Query(default="720"),
    engine=Depends(get_engine),
) -> Response:
    """Resolve and serve a clean VOD HLS playlist proxied through the default shared account pool."""
    media = engine.media_repo.get_media_item(media_id)
    if media is None:
        raise HTTPException(status_code=404, detail="Media not found")

    source_url = media.canonical_url
    if episode_id:
        ep = engine.media_repo.get_episode(episode_id)
        if ep is None:
            raise HTTPException(status_code=404, detail="Episode not found")
        if ep.canonical_url:
            source_url = ep.canonical_url

    if not source_url:
        raise HTTPException(status_code=400, detail="Media item has no source URL")

    # Try all confirmed/in_library mapped accounts first, then fallback enabled accounts
    tried_ids: set[str] = set()
    candidates = []
    primary = _select_shared_pool_account(engine, media_id, episode_id=episode_id)
    if primary is not None:
        candidates.append(primary)
        tried_ids.add(primary.id)

    for mapping in engine.access.eligible_mappings(media_id, episode_id=episode_id):
        if mapping.account_id not in tried_ids:
            mapped_acc = engine.accounts.get_account(mapping.account_id)
            if mapped_acc is not None and mapped_acc.enabled and mapped_acc.authorized:
                candidates.append(mapped_acc)
                tried_ids.add(mapped_acc.id)

    for extra in engine.accounts.list_accounts(only_enabled=True):
        if extra.id not in tried_ids and extra.authorized:
            candidates.append(extra)
            tried_ids.add(extra.id)

    if not candidates:
        raise HTTPException(
            status_code=503,
            detail="No enabled shared accounts are available to stream this title",
        )

    resolved_ep = None
    chosen_account = None
    last_err = "Could not resolve a playable stream from source"

    for idx_cand, account in enumerate(candidates):
        acct_lock = _lock_for_account(account.id)
        try:
            with acct_lock:
                session = engine.session_pool.get_session(account, account_id=account.id)
                ep_data = resolve_episode(
                    session,
                    source_url,
                    quality=quality,
                    timeout=45,
                    strict=True,
                )
            if ep_data and ep_data.get("segments"):
                resolved_ep = ep_data
                chosen_account = account
                engine.account_repo.record_auth_result(account.id, status=AccountStatus.VALID)
                engine.access.record_access(
                    account.id,
                    media_id,
                    episode_id=episode_id,
                    access_state=AccessState.CONFIRMED,
                    evidence_source="live_stream",
                )
                break
        except AuthenticationError as exc:
            with acct_lock:
                engine.session_pool.invalidate(account.id)
            engine.account_repo.record_auth_result(
                account.id, status=AccountStatus.NEEDS_REAUTH, error=str(exc)
            )
            last_err = "Account session expired; rotated to next shared account"
            continue
        except EntitlementDeniedError:
            last_err = "No account in the shared pool has purchased this title"
            continue
        except Exception as exc:  # noqa: BLE001
            last_err = f"Stream resolution error ({type(exc).__name__})"
            continue

    if resolved_ep is None or chosen_account is None:
        raise HTTPException(status_code=502, detail=last_err)

    segments: list[str] = list(resolved_ep["segments"])
    raw_durations: list[float] = list(resolved_ep.get("segment_durations") or [])
    duration_total = float(resolved_ep.get("duration_seconds") or 0.0)
    avg_seg = (duration_total / len(segments)) if (segments and duration_total > 0) else 6.0
    if len(raw_durations) != len(segments):
        seg_durations = [avg_seg] * len(segments)
    else:
        seg_durations = raw_durations
    discontinuities = {int(i) for i in (resolved_ep.get("discontinuities") or [])}
    max_dur = max(seg_durations) if seg_durations else avg_seg
    target_duration = max(6, int(math.ceil(max_dur)))

    headers = {
        "Referer": resolved_ep.get("embed_referer") or (BASE_URL + "/"),
        "Origin": BASE_URL,
        "User-Agent": UA,
    }
    if resolved_ep.get("stream_token"):
        headers["X-Stream-Token"] = str(resolved_ep["stream_token"])

    stream_id = secrets.token_urlsafe(18)
    _put_hls_entry(
        _HlsStreamEntry(
            stream_id=stream_id,
            media_id=media_id,
            episode_id=episode_id,
            account_id=chosen_account.id,
            segments=segments,
            segment_durations=seg_durations,
            discontinuities=discontinuities,
            resolved_quality=str(resolved_ep.get("quality") or quality),
            duration_seconds=duration_total,
            headers=headers,
        )
    )

    lines = [
        "#EXTM3U",
        "#EXT-X-VERSION:3",
        "#EXT-X-PLAYLIST-TYPE:VOD",
        f"#EXT-X-TARGETDURATION:{target_duration}",
        "#EXT-X-MEDIA-SEQUENCE:0",
    ]
    for idx, seg_dur in enumerate(seg_durations):
        if idx in discontinuities:
            lines.append("#EXT-X-DISCONTINUITY")
        lines.append(f"#EXTINF:{seg_dur:.6f},")
        lines.append(f"/api/v1/stream/hls/{stream_id}/{idx}.ts")
    lines.append("#EXT-X-ENDLIST")
    playlist_body = "\n".join(lines) + "\n"

    resp_headers = {"Cache-Control": "no-store"}
    if resolved_ep.get("quality"):
        resp_headers["X-KhDiamond-Resolved-Quality"] = str(resolved_ep["quality"])

    return Response(
        content=playlist_body,
        media_type="application/vnd.apple.mpegurl",
        headers=resp_headers,
    )


@router.get("/stream/hls/{stream_id}/{seg_index}.ts")
async def proxy_hls_segment(
    stream_id: str,
    seg_index: int,
    engine=Depends(get_engine),
) -> Response:
    """Thread-safe async HLS MPEG-TS segment proxy with automatic retry."""
    entry = _get_hls_entry(stream_id)
    if entry is None:
        raise HTTPException(status_code=404, detail="Stream session expired; reload player")
    if seg_index < 0 or seg_index >= len(entry.segments):
        raise HTTPException(status_code=404, detail="Segment index out of range")

    account = engine.accounts.get_account(entry.account_id)
    if account is None or not account.enabled:
        raise HTTPException(status_code=503, detail="Assigned shared account is unavailable")

    seg_url = entry.segments[seg_index]
    last_status = 0
    last_exc_name = ""

    # Use independent AsyncSession per concurrent segment stream (thread/task-safe,
    # never collides with another viewer's curl handle) with 2 attempts for resilience.
    if _CffiAsyncSession is not None and hasattr(_CffiAsyncSession, "__aenter__"):
        for attempt in range(2):
            try:
                async with _CffiAsyncSession(impersonate="chrome120") as client:  # type: ignore[call-arg]
                    upstream = await client.get(seg_url, headers=entry.headers, timeout=45)
                last_status = int(getattr(upstream, "status_code", 0))
                data = getattr(upstream, "content", b"")
                if last_status == 200 and data:
                    return Response(
                        content=data,
                        media_type="video/mp2t",
                        headers={
                            "Cache-Control": "public, max-age=600",
                            "Content-Length": str(len(data)),
                        },
                    )
            except Exception as exc:  # noqa: BLE001
                last_exc_name = type(exc).__name__
            if attempt == 0:
                await asyncio.sleep(0.35)
    else:
        # Offline stub fallback when curl_cffi AsyncSession is stubbed in unit tests
        acct_lock = _lock_for_account(account.id)
        try:
            with acct_lock:
                session = engine.session_pool.get_session(account, account_id=account.id)
                upstream = session.get(seg_url, headers=entry.headers, timeout=45)
            last_status = int(getattr(upstream, "status_code", 0))
            data = getattr(upstream, "content", b"")
            if last_status == 200 and data:
                return Response(
                    content=data,
                    media_type="video/mp2t",
                    headers={
                        "Cache-Control": "public, max-age=600",
                        "Content-Length": str(len(data)),
                    },
                )
        except Exception as exc:  # noqa: BLE001
            last_exc_name = type(exc).__name__

    if last_status and last_status != 200:
        raise HTTPException(status_code=502, detail=f"Upstream segment returned HTTP {last_status}")
    if last_exc_name:
        raise HTTPException(status_code=502, detail=f"Segment fetch failed: {last_exc_name}")
    raise HTTPException(status_code=502, detail="Empty segment from upstream")


class PublicPrepareDownloadRequest(BaseModel):
    media_id: str = Field(min_length=1, max_length=128)
    episode_id: str | None = Field(default=None, max_length=128)
    quality: str = Field(default="720", max_length=16)


@router.post("/public/prepare-download")
def public_prepare_download(
    body: PublicPrepareDownloadRequest,
    engine=Depends(get_engine),
) -> dict[str, Any]:
    """Allow any public viewer to download a movie using the owner's default account pool.

    - If already cached on disk: returns ``status="ready"`` + fast Range ``download_url`` immediately.
    - Otherwise: assigns an account from the default shared pool, enqueues the job,
      and auto-starts the fast parallel segment worker so the user gets live progress
      followed by an automatic file download.
    """
    media = engine.media_repo.get_media_item(body.media_id)
    if media is None:
        raise HTTPException(status_code=404, detail="Media item not found")

    episode = (
        engine.media_repo.get_episode(body.episode_id) if body.episode_id else None
    )
    if body.episode_id and episode is None:
        raise HTTPException(status_code=404, detail="Episode not found")

    # 1. Check if a local file already exists on disk
    for f in engine.library.list_files(media_item_id=media.id):
        if f.episode_id == body.episode_id:
            resolved = resolve_local_media_file_path(f, engine.library_root)
            if resolved is not None:
                return {
                    "status": "ready",
                    "file_id": f.id,
                    "download_url": f"/api/v1/media-files/{f.id}/download",
                    "stream_url": f"/api/v1/media-files/{f.id}/stream",
                    "file_size_bytes": int(resolved.stat().st_size),
                }

    # 2. Check if an active download job already exists
    quality = (body.quality or "720").strip() or "720"
    existing_job = engine.job_repo.find_active_duplicate(
        media.id, episode_id=body.episode_id, requested_quality=quality
    )
    if existing_job is not None:
        if not engine.runner.is_running:
            engine.runner.start(once=False)
        return {
            "status": "downloading",
            "job_id": existing_job.id,
            "job_status": getattr(existing_job.status, "value", str(existing_job.status)),
            "progress_percent": float(existing_job.progress_percent),
            "segments_done": int(existing_job.segments_done),
            "segments_total": int(existing_job.segments_total),
        }

    # 3. Assign from the owner's default shared account pool
    account = _select_shared_pool_account(engine, media.id, episode_id=body.episode_id)
    if account is None:
        raise HTTPException(
            status_code=503,
            detail="No enabled shared account is currently available for this movie",
        )

    source_url = (
        episode.canonical_url
        if (episode is not None and episode.canonical_url)
        else media.canonical_url
    )
    if not source_url:
        raise HTTPException(status_code=400, detail="Media has no canonical source URL")

    target_path = str(engine.library.target_path_for(media, episode))
    title = (
        f"{media.display_title} - {episode.identity_code}"
        if episode is not None
        else media.display_title
    )
    job, _ = engine.queue.enqueue_item(
        media_item_id=media.id,
        episode_id=episode.id if episode else None,
        content_type=media.content_type,
        title=title,
        source_url=source_url,
        requested_quality=quality,
        assigned_account_id=account.id,
        target_path=target_path,
    )

    if not engine.runner.is_running:
        engine.runner.start(once=False)

    return {
        "status": "downloading",
        "job_id": job.id,
        "job_status": getattr(job.status, "value", str(job.status)),
        "progress_percent": float(job.progress_percent),
        "segments_done": int(job.segments_done),
        "segments_total": int(job.segments_total),
    }


@router.get("/public/jobs/{job_id}")
def public_job_progress(job_id: str, engine=Depends(get_engine)) -> dict[str, Any]:
    """Redacted public download progress (never exposes account IDs or server paths)."""
    job = engine.queue.get_job(job_id)
    if job is None:
        raise HTTPException(status_code=404, detail="Download job not found")

    st = getattr(job.status, "value", str(job.status))
    ready_file_id = None
    download_url = None
    stream_url = None

    if st == JobStatus.COMPLETED.value:
        for f in engine.library.list_files(media_item_id=job.media_item_id):
            if f.episode_id == job.episode_id:
                resolved = resolve_local_media_file_path(f, engine.library_root)
                if resolved is not None:
                    ready_file_id = f.id
                    download_url = f"/api/v1/media-files/{f.id}/download"
                    stream_url = f"/api/v1/media-files/{f.id}/stream"
                    break

    return {
        "job_id": job.id,
        "media_id": job.media_item_id,
        "episode_id": job.episode_id,
        "title": job.title,
        "status": st,
        "progress_percent": float(job.progress_percent),
        "segments_done": int(job.segments_done),
        "segments_total": int(job.segments_total),
        "bytes_downloaded": int(job.bytes_downloaded),
        "ready_file_id": ready_file_id,
        "download_url": download_url,
        "stream_url": stream_url,
        "error": job.last_error if st == JobStatus.FAILED.value else None,
    }
