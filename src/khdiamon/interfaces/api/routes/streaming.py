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
import weakref
from collections import OrderedDict
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path
from typing import Any
from urllib.parse import quote

import requests as _std_requests
from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field

from khdiamon.core.models import (
    AccessState,
    AccountStatus,
    ContentType,
    JobStatus,
)
from khdiamon.interfaces.api.artwork_cache import (
    fetch_cached_artwork,
    pick_best_backdrop_url,
    pick_best_poster_url,
)
from khdiamon.interfaces.api.deps import get_engine
from khdiamon.network import (
    BASE_URL,
    UA,
    AuthenticationError,
    EntitlementDeniedError,
    resolve_episode,
    resolve_variant_from_master,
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

# Bounded thread pool for parallel account-stream resolution so one slow or
# dead shared account never serial-stalls a playlist response.
_resolve_executor = ThreadPoolExecutor(max_workers=4, thread_name_prefix="khd-resolve")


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
        "available_qualities",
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
        available_qualities: list[str] | None = None,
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
        self.available_qualities = list(available_qualities or [])
        self.duration_seconds = duration_seconds
        self.headers = headers
        self.created_at = time.time()


_STANDARD_TIERS = (2160, 1440, 1080, 720, 480, 360)


def normalize_quality_tier(raw: str | None) -> str | None:
    """Map raw HLS resolution (e.g. '3840x1606', '1920x800', '1280x720') to canonical tier ('2160', '1080', '720')."""
    if not raw:
        return None
    text = str(raw).strip().lower().removeprefix("p")
    if not text or text == "?":
        return None
    if text in ("4k", "uhd"):
        return "2160"
    if text in ("2k", "qhd"):
        return "1440"
    m_wh = re.fullmatch(r"(\d+)x(\d+)", text)
    if m_wh:
        w, h = int(m_wh.group(1)), int(m_wh.group(2))
        eff_h = max(h, round(w * 9 / 16)) if w > h else h
        nearest = min(_STANDARD_TIERS, key=lambda t: abs(t - eff_h))
        if abs(nearest - eff_h) <= 220:
            return str(nearest)
        return str(eff_h)
    if text.isdigit():
        val = int(text)
        nearest = min(_STANDARD_TIERS, key=lambda t: abs(t - val))
        if abs(nearest - val) <= 180:
            return str(nearest)
        return text
    return None


def extract_available_tiers(raw_qualities: list[str] | None, resolved: str | None = None) -> list[str]:
    """Return sorted unique canonical quality tiers (highest first, e.g. ['2160', '1080', '720', '480'])."""
    seen: set[int] = set()
    for item in list(raw_qualities or []) + ([resolved] if resolved else []):
        tier = normalize_quality_tier(item)
        if tier and tier.isdigit():
            seen.add(int(tier))
    return [str(v) for v in sorted(seen, reverse=True)]


_hls_cache: OrderedDict[str, _HlsStreamEntry] = OrderedDict()
_resolved_stream_memo: dict[tuple[str, str, str | None, str], tuple[str, float]] = {}
_master_variants_cache: dict[
    tuple[str, str, str | None],
    tuple[str, list[tuple[int, str, str]], dict[str, str], list[str], float],
] = {}
_prewarming_keys: set[tuple[str, str, str | None, str]] = set()
_hls_lock = threading.Lock()
_RESOLVED_MEMO_TTL = 15 * 60

# Bounded in-memory LRU cache for MPEG-TS segments + read-ahead prefetching (48 MiB cap)
_SEGMENT_CACHE_MAX_BYTES = 48 * 1024 * 1024
_SEGMENT_CACHE_TTL = 10 * 60
_segment_byte_cache: OrderedDict[tuple[str, int], tuple[bytes, float]] = OrderedDict()
_segment_cache_bytes = 0
_segment_cache_lock = threading.Lock()
_inflight_segment_tasks: dict[tuple[str, int], asyncio.Task[bytes | None]] = {}


def _get_cached_segment(stream_id: str, seg_index: int) -> bytes | None:
    key = (stream_id, seg_index)
    now = time.monotonic()
    global _segment_cache_bytes
    with _segment_cache_lock:
        hit = _segment_byte_cache.get(key)
        if hit is None:
            return None
        payload, ts = hit
        if (now - ts) > _SEGMENT_CACHE_TTL:
            _segment_byte_cache.pop(key, None)
            _segment_cache_bytes = max(0, _segment_cache_bytes - len(payload))
            return None
        _segment_byte_cache.move_to_end(key)
        return payload


def _put_cached_segment(stream_id: str, seg_index: int, payload: bytes) -> None:
    if not payload or len(payload) > 12 * 1024 * 1024:
        return
    key = (stream_id, seg_index)
    now = time.monotonic()
    global _segment_cache_bytes
    with _segment_cache_lock:
        old = _segment_byte_cache.pop(key, None)
        if old is not None:
            _segment_cache_bytes = max(0, _segment_cache_bytes - len(old[0]))
        _segment_byte_cache[key] = (payload, now)
        _segment_cache_bytes += len(payload)
        while _segment_cache_bytes > _SEGMENT_CACHE_MAX_BYTES and _segment_byte_cache:
            _, (evicted, _) = _segment_byte_cache.popitem(last=False)
            _segment_cache_bytes = max(0, _segment_cache_bytes - len(evicted))

_disk_snapshot_cache: dict[tuple[str, str], tuple[float, tuple, dict[str, Any]]] = {}
_disk_snapshot_lock = threading.Lock()
_DISK_SNAPSHOT_TTL = 8.0

_loop_async_clients: weakref.WeakKeyDictionary[asyncio.AbstractEventLoop, Any] = (
    weakref.WeakKeyDictionary()
)


def _is_live_cffi_runtime() -> bool:
    try:
        import curl_cffi

        return getattr(curl_cffi, "__version__", "") != "1.0-stub"
    except Exception:
        return False


def _get_keepalive_async_client() -> Any | None:
    """Return a persistent HTTP/2 + TLS keep-alive AsyncSession for the running event loop."""
    if _CffiAsyncSession is None or not hasattr(_CffiAsyncSession, "__aenter__"):
        return None
    if not _is_live_cffi_runtime():
        return None
    try:
        loop = asyncio.get_running_loop()
    except RuntimeError:
        return None
    client = _loop_async_clients.get(loop)
    if client is None:
        try:
            client = _CffiAsyncSession(impersonate="chrome120", max_clients=32)  # type: ignore[call-arg]
        except TypeError:
            client = _CffiAsyncSession(impersonate="chrome120")  # type: ignore[call-arg]
        _loop_async_clients[loop] = client
    return client


def get_on_disk_files_snapshot(engine: Any) -> dict[str, Any]:
    """Fast TTL-cached check of local media files on disk to eliminate per-request stat/rglob storms."""
    all_files = engine.library.list_files()
    sig = tuple(
        (
            f.id,
            getattr(f.verification_status, "value", str(f.verification_status)),
            int(f.file_size_bytes),
        )
        for f in all_files
    )
    cache_key = (str(engine.db_path), str(engine.library_root))
    now = time.monotonic()
    with _disk_snapshot_lock:
        cached = _disk_snapshot_cache.get(cache_key)
        if cached is not None:
            ts, cached_sig, snap = cached
            if (now - ts) < _DISK_SNAPSHOT_TTL and cached_sig == sig:
                return snap

    by_media: dict[str, str] = {}
    on_disk_count = 0
    total_bytes = 0
    for mf in all_files:
        resolved = resolve_local_media_file_path(mf, engine.library_root)
        if resolved is not None:
            on_disk_count += 1
            try:
                total_bytes += int(resolved.stat().st_size)
            except OSError:
                total_bytes += int(mf.file_size_bytes)
            if mf.episode_id is None and mf.media_item_id not in by_media:
                by_media[mf.media_item_id] = mf.id

    snap = {
        "by_media": by_media,
        "count": on_disk_count,
        "total_bytes": total_bytes,
    }
    with _disk_snapshot_lock:
        _disk_snapshot_cache[cache_key] = (now, sig, snap)
    return snap


def _format_hls_playlist_body(entry: _HlsStreamEntry) -> str:
    max_dur = max(entry.segment_durations) if entry.segment_durations else 6.0
    target_duration = max(6, int(math.ceil(max_dur)))
    lines = [
        "#EXTM3U",
        "#EXT-X-VERSION:3",
        "#EXT-X-PLAYLIST-TYPE:VOD",
        f"#EXT-X-TARGETDURATION:{target_duration}",
        "#EXT-X-MEDIA-SEQUENCE:0",
    ]
    for idx, seg_dur in enumerate(entry.segment_durations):
        if idx in entry.discontinuities:
            lines.append("#EXT-X-DISCONTINUITY")
        lines.append(f"#EXTINF:{seg_dur:.6f},")
        lines.append(f"/api/v1/stream/hls/{entry.stream_id}/{idx}.ts")
    lines.append("#EXT-X-ENDLIST")
    return "\n".join(lines) + "\n"


def _get_memoized_hls_entry(
    db_key: str, media_id: str, episode_id: str | None, quality: str
) -> _HlsStreamEntry | None:
    memo_key = (db_key, media_id, episode_id, quality.strip().lower())
    now = time.time()
    with _hls_lock:
        memo = _resolved_stream_memo.get(memo_key)
        if memo is None:
            return None
        stream_id, created_ts = memo
        if (now - created_ts) > _RESOLVED_MEMO_TTL:
            _resolved_stream_memo.pop(memo_key, None)
            return None
    entry = _get_hls_entry(stream_id)
    if entry is None:
        with _hls_lock:
            _resolved_stream_memo.pop(memo_key, None)
    return entry


def _memoize_hls_entry(
    db_key: str, media_id: str, episode_id: str | None, quality: str, entry: _HlsStreamEntry
) -> None:
    memo_key = (db_key, media_id, episode_id, quality.strip().lower())
    _put_hls_entry(entry)
    with _hls_lock:
        _resolved_stream_memo[memo_key] = (entry.stream_id, time.time())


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

    normalized = raw.replace("\\", "/")

    # First: relocate to the current library_root (the moved/new location).
    # A MediaFile may still carry an old absolute Termux path; the file now
    # lives under library_root, so prefer that copy over the stale path.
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

    # Fallback: direct (old absolute) path only if the file was not relocated.
    direct = Path(raw).expanduser()
    if direct.is_file():
        return direct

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


def _is_sabayflix_media(media: Any) -> bool:
    site = str(getattr(media, "source_site", "khdiamond") or "khdiamond").lower()
    return "sabayflix" in site


def _is_khdiamond_media(media: Any) -> bool:
    if _is_sabayflix_media(media):
        return False
    return bool(getattr(media, "canonical_url", None))


def _is_playable_provider_media(media: Any) -> bool:
    if _is_sabayflix_media(media):
        return bool(getattr(media, "source_id", None) or getattr(media, "canonical_url", None))
    return _is_khdiamond_media(media)


def _is_khdiamond_account(account: Any) -> bool:
    return (getattr(account, "provider", "khdiamond") or "khdiamond").lower() != "sabayflix"


def _account_matches_media(account: Any, media: Any) -> bool:
    is_sf_acct = (getattr(account, "provider", "khdiamond") or "khdiamond").lower() == "sabayflix"
    return is_sf_acct if _is_sabayflix_media(media) else (not is_sf_acct)


@router.api_route("/artwork/proxy", methods=["GET", "HEAD"])
def proxy_artwork_image(
    request: Request,
    url: str = Query(..., min_length=10, max_length=2048),
    w: int | None = Query(default=None, ge=0, le=1920),
    engine=Depends(get_engine),
) -> Response:
    """Allow-listed HTTPS poster/backdrop proxy with RAM + persistent disk cache and WebP resizing.

    Prevents broken/slow posters from huge raw origin JPEGs, hotlink Referer checks,
    repeated TLS handshakes, or mobile ISP blocks on image CDNs.
    """
    cache_dir = Path(engine.db_path).parent / "artwork_cache"
    try:
        payload, media_type, etag, cache_status = fetch_cached_artwork(
            url, width=w, cache_dir=cache_dir
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except RuntimeError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc

    common_headers = {
        "Cache-Control": "public, max-age=604800, immutable",
        "ETag": etag,
        "Content-Length": str(len(payload)),
        "X-Artwork-Cache": cache_status,
    }
    inm = (request.headers.get("if-none-match") or "").strip()
    if inm and etag in [t.strip() for t in inm.split(",")]:
        return Response(status_code=304, headers=common_headers)
    if request.method == "HEAD":
        return Response(status_code=200, media_type=media_type, headers=common_headers)
    return Response(content=payload, media_type=media_type, headers=common_headers)


@router.api_route("/artwork/media/{media_id}/{kind}", methods=["GET", "HEAD"])
def proxy_media_artwork_anonymous(
    media_id: str,
    kind: str,
    request: Request,
    w: int | None = Query(default=480, ge=0, le=1920),
    engine=Depends(get_engine),
) -> Response:
    """Opaque anonymous poster/backdrop endpoint that never exposes upstream CDN URLs."""
    norm_kind = kind.strip().lower()
    if norm_kind not in ("poster", "backdrop"):
        raise HTTPException(status_code=404, detail="Not found")
    artwork = engine.media_repo.list_artwork(media_id)
    if norm_kind == "backdrop":
        remote_url = pick_best_backdrop_url(artwork) or pick_best_poster_url(artwork)
    else:
        remote_url = pick_best_poster_url(artwork)
    if not remote_url:
        raise HTTPException(status_code=404, detail="Artwork not found")

    cache_dir = Path(engine.db_path).parent / "artwork_cache"
    try:
        payload, media_type, etag, cache_status = fetch_cached_artwork(
            remote_url, width=w, cache_dir=cache_dir
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail="Artwork unavailable") from exc
    except RuntimeError as exc:
        raise HTTPException(status_code=502, detail="Artwork unavailable") from exc

    common_headers = {
        "Cache-Control": "public, max-age=604800, immutable",
        "ETag": etag,
        "Content-Length": str(len(payload)),
        "X-Artwork-Cache": cache_status,
    }
    inm = (request.headers.get("if-none-match") or "").strip()
    if inm and etag in [t.strip() for t in inm.split(",")]:
        return Response(status_code=304, headers=common_headers)
    if request.method == "HEAD":
        return Response(status_code=200, media_type=media_type, headers=common_headers)
    return Response(content=payload, media_type=media_type, headers=common_headers)


def _select_shared_pool_account(
    engine,
    media_id: str,
    episode_id: str | None = None,
    *,
    media: Any | None = None,
):
    """Select the best enabled provider-matched account from the default pool."""
    media_obj = media or engine.media_repo.get_media_item(media_id)
    account, _reason = engine.access.select_eligible_account(
        media_id,
        episode_id=episode_id,
        require_active_session=False,
    )
    if account is not None and (
        media_obj is None or _account_matches_media(account, media_obj)
    ):
        return account

    # Fallback: use any enabled, authorized, healthy provider-matched account from the pool
    enabled = engine.accounts.list_accounts(only_enabled=True)
    healthy = [
        a
        for a in enabled
        if a.authorized
        and (media_obj is None or _account_matches_media(a, media_obj))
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


def _resolve_one_account(
    *,
    engine,
    account,
    acct_lock: threading.Lock,
    source_url: str,
    quality: str,
    media_id: str,
    episode_id: str | None,
    media: Any | None = None,
    episode: Any | None = None,
):
    """Resolve a single account's stream inside its own session lock.

    Supports both KhDiamond and SabayFlix accounts. Returns ``(ep_data, account)``
    on success, or ``None`` on any failure so the caller can pick the first working
    resolution across accounts.
    """
    try:
        is_sf = (getattr(account, "provider", "khdiamond") or "khdiamond").lower() == "sabayflix"
        if is_sf:
            from khdiamon.providers.sabayflix import resolve_sabayflix_episode

            with acct_lock:
                creds = (
                    engine.vault.get_credentials(account.vault_ref)
                    if (engine.vault is not None and account.vault_ref)
                    else None
                )
                if not creds or not creds[0] or not creds[1]:
                    raise AuthenticationError("missing SabayFlix vault credentials")
                media_obj = media or engine.media_repo.get_media_item(media_id)
                film_hash = str(getattr(media_obj, "source_id", "") or "").strip()
                if not film_hash and source_url:
                    film_hash = source_url.rstrip("/").split("/")[-1].split("?")[0]
                ep_obj = episode or (
                    engine.media_repo.get_episode(episode_id) if episode_id else None
                )
                is_series = (
                    ep_obj is not None
                    or getattr(media_obj, "content_type", None) == ContentType.TV_SERIES
                )
                ep_data = resolve_sabayflix_episode(
                    creds[0],
                    creds[1],
                    film_hash=film_hash,
                    is_series=is_series,
                    season_number=ep_obj.season_number if ep_obj else None,
                    episode_number=ep_obj.episode_number if ep_obj else None,
                    quality=quality,
                    timeout=35,
                    cache_key=f"acct:{account.id}",
                )
        else:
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
            engine.account_repo.record_auth_result(account.id, status=AccountStatus.VALID)
            engine.access.record_access(
                account.id,
                media_id,
                episode_id=episode_id,
                access_state=AccessState.CONFIRMED,
                evidence_source="live_stream",
            )
            return ep_data, account
    except AuthenticationError as exc:
        with acct_lock:
            if (getattr(account, "provider", "khdiamond") or "khdiamond").lower() != "sabayflix":
                engine.session_pool.invalidate(account.id)
        engine.account_repo.record_auth_result(
            account.id, status=AccountStatus.NEEDS_REAUTH, error=str(exc)
        )
    except EntitlementDeniedError:
        pass
    except Exception:  # noqa: BLE001 — one bad account must not block others
        pass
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

    mapped_account, _reason = engine.access.select_eligible_account(
        media_id,
        episode_id=episode_id,
        require_active_session=False,
    )
    if mapped_account is not None and not _account_matches_media(mapped_account, media):
        mapped_account = None
    pool_account = mapped_account or _select_shared_pool_account(
        engine, media_id, episode_id=episode_id, media=media
    )
    can_live_stream = bool(pool_account is not None and _is_playable_provider_media(media))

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

    db_key = str(engine.db_path)
    cached_avail_tiers: list[str] = []
    cached_resolved_tier: str | None = None
    with _hls_lock:
        mv = _master_variants_cache.get((db_key, media_id, episode_id))
        if mv is not None and (time.time() - mv[4]) <= _RESOLVED_MEMO_TTL:
            cached_avail_tiers = list(mv[3])
    for probe_q in ("auto", "best", "2160", "1080", "720"):
        memo_hit = _get_memoized_hls_entry(db_key, media_id, episode_id, probe_q)
        if memo_hit is not None:
            cached_resolved_tier = (
                normalize_quality_tier(memo_hit.resolved_quality) or memo_hit.resolved_quality
            )
            if not cached_avail_tiers and memo_hit.available_qualities:
                cached_avail_tiers = list(memo_hit.available_qualities)
            break

    # Background pre-warm highest available quality (up to 4K) when no local file exists yet
    m_type = getattr(media.content_type, "value", str(media.content_type))
    if (
        not local_sources
        and mapped_account is not None
        and can_live_stream
        and (m_type != "TV_SERIES" or episode_id is not None)
        and _is_live_cffi_runtime()
    ):
        pw_key = (db_key, media_id, episode_id, "auto")
        if _get_memoized_hls_entry(db_key, media_id, episode_id, "auto") is None:
            with _hls_lock:
                should_spawn = pw_key not in _prewarming_keys
                if should_spawn:
                    _prewarming_keys.add(pw_key)
            if should_spawn:
                def _prewarm() -> None:
                    try:
                        live_hls_playlist(
                            media_id=media_id,
                            episode_id=episode_id,
                            quality="auto",
                            engine=engine,
                        )
                    except Exception:  # noqa: BLE001
                        pass
                    finally:
                        with _hls_lock:
                            _prewarming_keys.discard(pw_key)

                threading.Thread(target=_prewarm, daemon=True, name="khd-hls-prewarm").start()

    return {
        "media_id": media_id,
        "episode_id": episode_id,
        "title": media.display_title,
        "poster_url": pick_best_poster_url(engine.media_repo.list_artwork(media_id)),
        "local_files": local_sources,
        "can_live_stream": can_live_stream,
        "live_hls_url": hls_url if can_live_stream else None,
        "available_qualities": cached_avail_tiers,
        "resolved_quality": cached_resolved_tier,
        "active_job": active_job_info,
    }


@router.get("/stream/media/{media_id}/playlist.m3u8")
def live_hls_playlist(
    media_id: str,
    episode_id: str | None = Query(default=None),
    quality: str = Query(default="auto"),
    engine=Depends(get_engine),
) -> Response:
    """Resolve and serve a clean VOD HLS playlist with up to 4K quality and instant tier switching."""
    media = engine.media_repo.get_media_item(media_id)
    if media is None:
        raise HTTPException(status_code=404, detail="Media not found")
    if not _is_playable_provider_media(media):
        raise HTTPException(
            status_code=400,
            detail="Live HLS proxy is not available for this title.",
        )

    is_sf_media = _is_sabayflix_media(media)
    source_url = media.canonical_url
    ep_obj = None
    if episode_id:
        ep_obj = engine.media_repo.get_episode(episode_id)
        if ep_obj is None:
            raise HTTPException(status_code=404, detail="Episode not found")
        if ep_obj.canonical_url:
            source_url = ep_obj.canonical_url

    if not source_url and not is_sf_media:
        raise HTTPException(status_code=400, detail="Media item has no source URL")

    req_quality = (quality or "auto").strip().lower() or "auto"
    if req_quality == "4k":
        req_quality = "2160"
    elif req_quality == "2k":
        req_quality = "1440"

    db_key = str(engine.db_path)
    cached_entry = _get_memoized_hls_entry(db_key, media_id, episode_id, req_quality)
    if cached_entry is not None:
        resp_headers = {"Cache-Control": "no-store", "X-KhDiamond-Stream-Cache": "HIT"}
        if cached_entry.resolved_quality:
            resp_headers["X-KhDiamond-Resolved-Quality"] = cached_entry.resolved_quality
        if cached_entry.available_qualities:
            resp_headers["X-KhDiamond-Available-Qualities"] = ",".join(
                cached_entry.available_qualities
            )
        return Response(
            content=_format_hls_playlist_body(cached_entry),
            media_type="application/vnd.apple.mpegurl",
            headers=resp_headers,
        )

    # Fast-path (~150ms): switch quality directly from cached master playlist variants
    fast_resolved_ep = None
    fast_account = None
    fast_headers: dict[str, str] | None = None
    with _hls_lock:
        cached_master = _master_variants_cache.get((db_key, media_id, episode_id))
    if cached_master is not None:
        m_acct_id, m_variants, m_headers, _m_tiers, m_ts = cached_master
        if (time.time() - m_ts) <= _RESOLVED_MEMO_TTL and m_variants:
            m_acct = engine.accounts.get_account(m_acct_id)
            if m_acct is not None and m_acct.enabled:
                acct_lock = _lock_for_account(m_acct.id)
                try:
                    with acct_lock:
                        if is_sf_media:
                            with _std_requests.Session() as sf_sess:
                                fast_ep = resolve_variant_from_master(
                                    sf_sess, m_variants, req_quality, m_headers, timeout=20
                                )
                        else:
                            sess = engine.session_pool.get_session(m_acct, account_id=m_acct.id)
                            fast_ep = resolve_variant_from_master(
                                sess, m_variants, req_quality, m_headers, timeout=20
                            )
                    if fast_ep and fast_ep.get("segments"):
                        fast_resolved_ep = fast_ep
                        fast_account = m_acct
                        fast_headers = dict(m_headers)
                except Exception:  # noqa: BLE001
                    fast_resolved_ep = None

    resolved_ep = fast_resolved_ep
    chosen_account = fast_account
    last_err = "Stream temporarily unavailable for this title"

    if resolved_ep is None or chosen_account is None:
        # Try all confirmed/in_library mapped accounts first, then up to 2 fallback healthy accounts
        tried_ids: set[str] = set()
        candidates = []
        for mapping in engine.access.eligible_mappings(media_id, episode_id=episode_id):
            if mapping.account_id not in tried_ids:
                mapped_acc = engine.accounts.get_account(mapping.account_id)
                if (
                    mapped_acc is not None
                    and mapped_acc.enabled
                    and mapped_acc.authorized
                    and _account_matches_media(mapped_acc, media)
                    and getattr(mapped_acc.status, "value", str(mapped_acc.status))
                    not in (
                        AccountStatus.DISABLED.value,
                        AccountStatus.INVALID.value,
                        AccountStatus.NEEDS_REAUTH.value,
                    )
                ):
                    candidates.append(mapped_acc)
                    tried_ids.add(mapped_acc.id)

        fallback_extras = [
            extra
            for extra in engine.accounts.list_accounts(only_enabled=True)
            if extra.id not in tried_ids
            and extra.authorized
            and _account_matches_media(extra, media)
            and getattr(extra.status, "value", str(extra.status))
            not in (
                AccountStatus.DISABLED.value,
                AccountStatus.INVALID.value,
                AccountStatus.NEEDS_REAUTH.value,
            )
        ]
        fallback_extras.sort(
            key=lambda a: (
                0 if not a.last_library_sync_at else 1,
                a.consecutive_failures,
                -a.total_auths,
                a.id,
            )
        )
        max_fallbacks = 2 if candidates else 3
        for extra in fallback_extras[:max_fallbacks]:
            candidates.append(extra)
            tried_ids.add(extra.id)

        if not candidates:
            raise HTTPException(
                status_code=503,
                detail="Stream service is temporarily unavailable for this title",
            )

        primary = candidates[0] if candidates else None
        fallback = candidates[1:] if candidates else []
        primary_future = None

        if primary is not None:
            primary_future = _resolve_executor.submit(
                _resolve_one_account,
                engine=engine,
                account=primary,
                acct_lock=_lock_for_account(primary.id),
                source_url=source_url,
                quality=req_quality,
                media_id=media_id,
                episode_id=episode_id,
                media=media,
                episode=ep_obj,
            )
            try:
                # 8s fast-path window before racing parallel fallbacks (down from 20s)
                result = primary_future.result(timeout=8)
            except TimeoutError:
                result = None
            if result is not None:
                resolved_ep, chosen_account = result
            else:
                last_err = "Could not connect to stream source"
                if primary_future.done() and not primary_future.cancelled():
                    exc = primary_future.exception()
                    if exc is not None:
                        last_err = f"Stream resolution error ({type(exc).__name__})"

        if resolved_ep is None and (fallback or (primary_future is not None and not primary_future.done())):
            resolve_futures = [
                _resolve_executor.submit(
                    _resolve_one_account,
                    engine=engine,
                    account=account,
                    acct_lock=_lock_for_account(account.id),
                    source_url=source_url,
                    quality=req_quality,
                    media_id=media_id,
                    episode_id=episode_id,
                    media=media,
                    episode=ep_obj,
                )
                for account in fallback
            ]
            race_pool = list(resolve_futures)
            if primary_future is not None and not primary_future.done():
                race_pool.insert(0, primary_future)
            for future in as_completed(race_pool):
                try:
                    result = future.result()
                except Exception:  # noqa: BLE001
                    result = None
                if result is None:
                    continue
                ep_data, account = result
                resolved_ep = ep_data
                chosen_account = account
                for other in race_pool:
                    other.cancel()
                break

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

    if fast_headers is not None:
        headers = fast_headers
    else:
        origin_url = str(resolved_ep.get("origin") or BASE_URL)
        headers = {
            "Referer": resolved_ep.get("embed_referer") or (origin_url.rstrip("/") + "/"),
            "Origin": origin_url,
            "User-Agent": UA,
        }
        if resolved_ep.get("stream_token"):
            headers["X-Stream-Token"] = str(resolved_ep["stream_token"])

    raw_res = str(resolved_ep.get("quality") or req_quality)
    canonical_tier = normalize_quality_tier(raw_res) or raw_res
    prior_tiers = list(cached_master[3]) if cached_master is not None else []
    avail_tiers = extract_available_tiers(
        list(resolved_ep.get("available_qualities") or []) + prior_tiers,
        resolved=raw_res,
    )

    master_variants = resolved_ep.get("master_variants")
    if isinstance(master_variants, list) and master_variants:
        with _hls_lock:
            _master_variants_cache[(db_key, media_id, episode_id)] = (
                chosen_account.id,
                list(master_variants),
                dict(headers),
                list(avail_tiers),
                time.time(),
            )

    stream_id = secrets.token_urlsafe(18)
    new_entry = _HlsStreamEntry(
        stream_id=stream_id,
        media_id=media_id,
        episode_id=episode_id,
        account_id=chosen_account.id,
        segments=segments,
        segment_durations=seg_durations,
        discontinuities=discontinuities,
        resolved_quality=canonical_tier,
        available_qualities=avail_tiers,
        duration_seconds=duration_total,
        headers=headers,
    )
    _memoize_hls_entry(db_key, media_id, episode_id, req_quality, new_entry)
    if canonical_tier and canonical_tier != req_quality:
        _memoize_hls_entry(db_key, media_id, episode_id, canonical_tier, new_entry)
    playlist_body = _format_hls_playlist_body(new_entry)

    resp_headers = {"Cache-Control": "no-store", "X-KhDiamond-Stream-Cache": "MISS"}
    if canonical_tier:
        resp_headers["X-KhDiamond-Resolved-Quality"] = canonical_tier
    if avail_tiers:
        resp_headers["X-KhDiamond-Available-Qualities"] = ",".join(avail_tiers)

    return Response(
        content=playlist_body,
        media_type="application/vnd.apple.mpegurl",
        headers=resp_headers,
    )


async def _fetch_segment_upstream(
    entry: _HlsStreamEntry,
    seg_index: int,
    account: Any,
    engine: Any,
) -> tuple[bytes | None, int, str]:
    """Fetch a single MPEG-TS segment upstream with HTTP/2 connection pooling and cache store."""
    cached = _get_cached_segment(entry.stream_id, seg_index)
    if cached is not None:
        return cached, 200, ""

    seg_url = entry.segments[seg_index]
    last_status = 0
    last_exc_name = ""

    shared_async_client = _get_keepalive_async_client()
    if shared_async_client is not None:
        for attempt in range(2):
            try:
                upstream = await shared_async_client.get(
                    seg_url, headers=entry.headers, timeout=30
                )
                last_status = int(getattr(upstream, "status_code", 0))
                data = getattr(upstream, "content", b"")
                if last_status == 200 and data:
                    _put_cached_segment(entry.stream_id, seg_index, data)
                    return data, 200, ""
            except Exception as exc:  # noqa: BLE001
                last_exc_name = type(exc).__name__
            if attempt == 0:
                await asyncio.sleep(0.2)
    elif _CffiAsyncSession is not None and hasattr(_CffiAsyncSession, "__aenter__"):
        for attempt in range(2):
            try:
                async with _CffiAsyncSession(impersonate="chrome120") as client:  # type: ignore[call-arg]
                    upstream = await client.get(seg_url, headers=entry.headers, timeout=40)
                last_status = int(getattr(upstream, "status_code", 0))
                data = getattr(upstream, "content", b"")
                if last_status == 200 and data:
                    _put_cached_segment(entry.stream_id, seg_index, data)
                    return data, 200, ""
            except Exception as exc:  # noqa: BLE001
                last_exc_name = type(exc).__name__
            if attempt == 0:
                await asyncio.sleep(0.3)
    else:
        is_sf_acct = (getattr(account, "provider", "khdiamond") or "khdiamond").lower() == "sabayflix"
        if is_sf_acct:
            try:
                upstream = await asyncio.to_thread(
                    _std_requests.get, seg_url, headers=entry.headers, timeout=35
                )
                last_status = int(getattr(upstream, "status_code", 0))
                data = getattr(upstream, "content", b"")
                if last_status == 200 and data:
                    _put_cached_segment(entry.stream_id, seg_index, data)
                    return data, 200, ""
            except Exception as exc:  # noqa: BLE001
                last_exc_name = type(exc).__name__
        else:
            acct_lock = _lock_for_account(account.id)
            try:
                with acct_lock:
                    session = engine.session_pool.get_session(account, account_id=account.id)
                    upstream = session.get(seg_url, headers=entry.headers, timeout=40)
                last_status = int(getattr(upstream, "status_code", 0))
                data = getattr(upstream, "content", b"")
                if last_status == 200 and data:
                    _put_cached_segment(entry.stream_id, seg_index, data)
                    return data, 200, ""
            except Exception as exc:  # noqa: BLE001
                last_exc_name = type(exc).__name__

    return None, last_status, last_exc_name


def _schedule_readahead_prefetch(
    entry: _HlsStreamEntry,
    current_index: int,
    account: Any,
    engine: Any,
) -> None:
    """Asynchronously prefetch next 2 MPEG-TS segments into RAM cache on live runtime."""
    if not _is_live_cffi_runtime():
        return
    try:
        loop = asyncio.get_running_loop()
    except RuntimeError:
        return

    for next_idx in (current_index + 1, current_index + 2):
        if next_idx >= len(entry.segments):
            break
        if _get_cached_segment(entry.stream_id, next_idx) is not None:
            continue
        key = (entry.stream_id, next_idx)
        if key in _inflight_segment_tasks:
            continue

        async def _prefetch(idx: int, task_key: tuple[str, int]) -> bytes | None:
            try:
                data, _, _ = await _fetch_segment_upstream(entry, idx, account, engine)
                return data
            except Exception:  # noqa: BLE001
                return None
            finally:
                _inflight_segment_tasks.pop(task_key, None)

        _inflight_segment_tasks[key] = loop.create_task(_prefetch(next_idx, key))


@router.get("/stream/hls/{stream_id}/{seg_index}.ts")
async def proxy_hls_segment(
    stream_id: str,
    seg_index: int,
    engine=Depends(get_engine),
) -> Response:
    """High-speed async HLS MPEG-TS segment proxy with RAM LRU cache + read-ahead prefetch."""
    entry = _get_hls_entry(stream_id)
    if entry is None:
        raise HTTPException(status_code=404, detail="Stream session expired; reload player")
    if seg_index < 0 or seg_index >= len(entry.segments):
        raise HTTPException(status_code=404, detail="Segment index out of range")

    cached = _get_cached_segment(stream_id, seg_index)
    if cached is not None:
        account = engine.accounts.get_account(entry.account_id)
        if account is not None and account.enabled:
            _schedule_readahead_prefetch(entry, seg_index, account, engine)
        return Response(
            content=cached,
            media_type="video/mp2t",
            headers={
                "Cache-Control": "public, max-age=600",
                "Content-Length": str(len(cached)),
                "X-KhDiamond-Segment-Cache": "HIT",
            },
        )

    account = engine.accounts.get_account(entry.account_id)
    if account is None or not account.enabled:
        raise HTTPException(status_code=503, detail="Stream source temporarily unavailable")

    inflight = _inflight_segment_tasks.get((stream_id, seg_index))
    if inflight is not None:
        coalesced = await inflight
        if coalesced:
            _schedule_readahead_prefetch(entry, seg_index, account, engine)
            return Response(
                content=coalesced,
                media_type="video/mp2t",
                headers={
                    "Cache-Control": "public, max-age=600",
                    "Content-Length": str(len(coalesced)),
                    "X-KhDiamond-Segment-Cache": "COALESCED",
                },
            )

    data, last_status, last_exc_name = await _fetch_segment_upstream(
        entry, seg_index, account, engine
    )
    if data:
        _schedule_readahead_prefetch(entry, seg_index, account, engine)
        return Response(
            content=data,
            media_type="video/mp2t",
            headers={
                "Cache-Control": "public, max-age=600",
                "Content-Length": str(len(data)),
                "X-KhDiamond-Segment-Cache": "MISS",
            },
        )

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
    raw_q = (body.quality or "1080").strip().lower() or "1080"
    if raw_q in ("auto", "best", "4k", "uhd"):
        quality = "2160" if raw_q in ("4k", "uhd") else "best"
    else:
        quality = raw_q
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

    # 3. Assign from the internal source pool anonymously (matched to platform)
    account = _select_shared_pool_account(
        engine, media.id, episode_id=body.episode_id, media=media
    )
    if account is None:
        raise HTTPException(
            status_code=503,
            detail="Download service is temporarily unavailable for this title",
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
