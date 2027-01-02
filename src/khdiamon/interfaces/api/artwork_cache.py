"""High-speed allow-listed artwork proxy with persistent disk/RAM LRU cache and WebP resizing.

Reduces poster weight 5x-34x (e.g. 944 KB JPEG -> ~27 KB WebP at w=360) and eliminates
slow origin RTT, repeated TLS handshakes, hotlink Referer failures, and ISP blocks.
Gracefully serves original bytes when Pillow is unavailable (e.g. minimal Termux installs).
"""

from __future__ import annotations

import hashlib
import io
import os
import re
import threading
import time
from collections import OrderedDict
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

import requests as _std_requests

from khdiamon.network import BASE_URL, UA
from khdiamon.security import is_safe_http_url

try:
    from PIL import Image, ImageOps

    _HAS_PIL = True
except Exception:  # pragma: no cover
    Image = None  # type: ignore
    ImageOps = None  # type: ignore
    _HAS_PIL = False

ALLOWED_ARTWORK_HOSTS = frozenset(
    {
        "khdiamond.net",
        "www.khdiamond.net",
        "cdn-sg.sf-api.net",
        "cdn.sf-api.net",
        "cdn.sabayflix.net",
        "www.sabayflix.net",
        "image.tmdb.org",
    }
)

# Restrict resize widths to fixed buckets to prevent arbitrary cache amplification.
_WIDTH_BUCKETS = (160, 360, 480, 600, 640, 960, 1280)
_RAM_CACHE_MAX_BYTES = 32 * 1024 * 1024
_DISK_CACHE_MAX_BYTES = 140 * 1024 * 1024
_MAX_SINGLE_BYTES = 6 * 1024 * 1024
_RAM_TTL_SECONDS = 6 * 3600
_DISK_TTL_SECONDS = 7 * 24 * 3600
_DISK_PRUNE_INTERVAL = 300.0

_TMDB_ORIG_RE = re.compile(r"^(https://image\.tmdb\.org/t/p/)original(/.*)$", re.IGNORECASE)
_TMDB_LOWRES_RE = re.compile(
    r"^(https://image\.tmdb\.org/t/p/)w(?:92|154|185|300)(/.*)$", re.IGNORECASE
)
_EXT_BY_CT = {
    "image/webp": "webp",
    "image/jpeg": "jpg",
    "image/jpg": "jpg",
    "image/png": "png",
    "image/gif": "gif",
    "image/avif": "avif",
}
_CT_BY_EXT = {
    "webp": "image/webp",
    "jpg": "image/jpeg",
    "jpeg": "image/jpeg",
    "png": "image/png",
    "gif": "image/gif",
    "avif": "image/avif",
}

_ram_cache: OrderedDict[str, tuple[bytes, str, str, float]] = OrderedDict()
_ram_cache_bytes = 0
_ram_lock = threading.Lock()

_inflight_lock = threading.Lock()
_inflight_events: dict[str, threading.Event] = {}

_thread_local = threading.local()
_shared_std_session: _std_requests.Session | None = None
_shared_std_lock = threading.Lock()
_last_disk_prune: dict[str, float] = {}
_prune_lock = threading.Lock()


def is_live_cffi_runtime() -> bool:
    try:
        import curl_cffi

        return getattr(curl_cffi, "__version__", "") != "1.0-stub"
    except Exception:
        return False


def bucket_artwork_width(raw_width: int | None) -> int:
    """Snap requested pixel width into a safe fixed bucket (0 = original)."""
    if not raw_width or raw_width <= 0:
        return 0
    target = int(raw_width)
    for b in _WIDTH_BUCKETS:
        if target <= b:
            return b
    return _WIDTH_BUCKETS[-1]


def pick_best_poster_url(artwork_list: Any) -> str | None:
    """Select the lightest canonical poster URL (preferring pre-resized thumbnails)."""
    best: str | None = None
    for art in artwork_list or ():
        if getattr(art, "kind", None) != "poster":
            continue
        url = (getattr(art, "remote_url", None) or "").strip()
        if not url:
            continue
        if "resized_" in url.lower():
            return url
        if best is None:
            best = url
    return best


def pick_best_backdrop_url(artwork_list: Any) -> str | None:
    """Select the canonical backdrop URL (falling back to None if absent)."""
    for art in artwork_list or ():
        if getattr(art, "kind", None) != "backdrop":
            continue
        url = (getattr(art, "remote_url", None) or "").strip()
        if url:
            return url
    return None


def rewrite_upstream_url(clean_url: str, bucket_w: int) -> str:
    """Upgrade low-res TMDB thumbnails (w300 -> w780) and cap original backdrops to w1280/w780."""
    m_low = _TMDB_LOWRES_RE.match(clean_url)
    if m_low:
        return f"{m_low.group(1)}w780{m_low.group(2)}"
    if bucket_w <= 0:
        return clean_url
    m = _TMDB_ORIG_RE.match(clean_url)
    if m:
        tmdb_size = "w780" if bucket_w <= 640 else "w1280"
        return f"{m.group(1)}{tmdb_size}{m.group(2)}"
    return clean_url


def _cache_key(clean_url: str, bucket_w: int) -> str:
    digest = hashlib.sha256(f"{bucket_w}:{clean_url}".encode("utf-8")).hexdigest()[:32]
    return digest


def _etag_for(payload: bytes, bucket_w: int) -> str:
    return f'"{bucket_w}-{hashlib.blake2b(payload, digest_size=8).hexdigest()}"'


def _ram_get(key: str) -> tuple[bytes, str, str] | None:
    now = time.monotonic()
    global _ram_cache_bytes
    with _ram_lock:
        hit = _ram_cache.get(key)
        if hit is None:
            return None
        payload, media_type, etag, ts = hit
        if (now - ts) > _RAM_TTL_SECONDS:
            _ram_cache.pop(key, None)
            _ram_cache_bytes = max(0, _ram_cache_bytes - len(payload))
            return None
        _ram_cache.move_to_end(key)
        return payload, media_type, etag


def _ram_put(key: str, payload: bytes, media_type: str, etag: str) -> None:
    if not payload or len(payload) > _MAX_SINGLE_BYTES:
        return
    now = time.monotonic()
    global _ram_cache_bytes
    with _ram_lock:
        old = _ram_cache.pop(key, None)
        if old is not None:
            _ram_cache_bytes = max(0, _ram_cache_bytes - len(old[0]))
        _ram_cache[key] = (payload, media_type, etag, now)
        _ram_cache_bytes += len(payload)
        while _ram_cache_bytes > _RAM_CACHE_MAX_BYTES and _ram_cache:
            _, (evicted, _, _, _) = _ram_cache.popitem(last=False)
            _ram_cache_bytes = max(0, _ram_cache_bytes - len(evicted))


def _disk_find(cache_dir: Path | None, key: str, bucket_w: int) -> tuple[bytes, str, str] | None:
    if cache_dir is None or not cache_dir.is_dir():
        return None
    now = time.time()
    for ext, ct in _CT_BY_EXT.items():
        cand = cache_dir / f"{key}.{ext}"
        if not cand.is_file():
            continue
        try:
            st = cand.stat()
            if st.st_size <= 0 or st.st_size > _MAX_SINGLE_BYTES:
                continue
            if (now - st.st_mtime) > _DISK_TTL_SECONDS:
                cand.unlink(missing_ok=True)
                continue
            data = cand.read_bytes()
            if not data:
                continue
            # Touch mtime infrequently for approximate LRU without write amplification
            if (now - st.st_mtime) > 3600:
                try:
                    os.utime(cand, (now, now))
                except OSError:
                    pass
            return data, ct, _etag_for(data, bucket_w)
        except OSError:
            continue
    return None


def _prune_disk_cache(cache_dir: Path) -> None:
    now = time.monotonic()
    key = str(cache_dir)
    with _prune_lock:
        last = _last_disk_prune.get(key, 0.0)
        if (now - last) < _DISK_PRUNE_INTERVAL:
            return
        _last_disk_prune[key] = now
    try:
        entries: list[tuple[float, int, Path]] = []
        total = 0
        for p in cache_dir.iterdir():
            if not p.is_file() or p.suffix == ".tmp":
                continue
            try:
                st = p.stat()
            except OSError:
                continue
            entries.append((st.st_mtime, st.st_size, p))
            total += st.st_size
        if total <= _DISK_CACHE_MAX_BYTES:
            return
        entries.sort(key=lambda t: t[0])
        for _mt, sz, p in entries:
            if total <= int(_DISK_CACHE_MAX_BYTES * 0.82):
                break
            try:
                p.unlink(missing_ok=True)
                total -= sz
            except OSError:
                pass
    except OSError:
        pass


def _disk_put(cache_dir: Path | None, key: str, payload: bytes, media_type: str) -> None:
    if cache_dir is None or not payload or len(payload) > _MAX_SINGLE_BYTES:
        return
    ext = _EXT_BY_CT.get(media_type.lower())
    if not ext:
        return
    try:
        cache_dir.mkdir(parents=True, exist_ok=True)
        dest = cache_dir / f"{key}.{ext}"
        tmp = cache_dir / f".{key}.{os.getpid()}.{threading.get_ident()}.tmp"
        tmp.write_bytes(payload)
        os.replace(tmp, dest)
        _prune_disk_cache(cache_dir)
    except OSError:
        pass


def _get_shared_std_session() -> _std_requests.Session:
    global _shared_std_session
    if _shared_std_session is not None:
        return _shared_std_session
    with _shared_std_lock:
        if _shared_std_session is None:
            sess = _std_requests.Session()
            adapter = _std_requests.adapters.HTTPAdapter(
                pool_connections=16,
                pool_maxsize=32,
                max_retries=1,
            )
            sess.mount("https://", adapter)
            _shared_std_session = sess
        return _shared_std_session


def _get_cffi_session() -> Any:
    sess = getattr(_thread_local, "cffi_sess", None)
    if sess is not None:
        return sess
    from curl_cffi import requests as _cffi_sync

    sess = _cffi_sync.Session(impersonate="chrome120")
    _thread_local.cffi_sess = sess
    return sess


def _fetch_via_std(clean_url: str, hdrs: dict[str, str]) -> tuple[bytes, str] | None:
    sess = _get_shared_std_session()
    with sess.get(
        clean_url, headers=hdrs, timeout=12, allow_redirects=False, stream=True
    ) as r:
        if r.status_code != 200:
            return None
        ct = str(r.headers.get("Content-Type") or "image/jpeg").split(";", 1)[0].strip().lower()
        if not ct.startswith("image/"):
            return None
        chunks: list[bytes] = []
        total = 0
        for ch in r.iter_content(32_768):
            if not ch:
                continue
            total += len(ch)
            if total > _MAX_SINGLE_BYTES:
                return None
            chunks.append(ch)
        payload = b"".join(chunks)
        return (payload, ct) if payload else None


def _fetch_via_cffi(clean_url: str, hdrs: dict[str, str]) -> tuple[bytes, str] | None:
    sess = _get_cffi_session()
    r = sess.get(
        clean_url,
        headers=hdrs,
        timeout=12,
        allow_redirects=False,
    )
    status = int(getattr(r, "status_code", 0))
    ct = str(r.headers.get("content-type") or "image/jpeg").split(";", 1)[0].strip().lower()
    raw = getattr(r, "content", b"") or b""
    if status != 200 or not raw or len(raw) > _MAX_SINGLE_BYTES:
        return None
    if not ct.startswith("image/"):
        return None
    return raw, ct


def _fetch_upstream(clean_url: str, host: str) -> tuple[bytes, str] | None:
    referer = (
        "https://www.sabayflix.net/"
        if ("sf-api" in host or "sabayflix" in host)
        else (BASE_URL + "/")
    )
    hdrs = {
        "Accept": "image/webp,image/avif,image/apng,image/*,*/*;q=0.8",
        "Referer": referer,
        "User-Agent": UA,
    }
    # Fast shared keep-alive requests pool first (~2-3x faster than curl_cffi handshakes on CDNs);
    # fall back to curl_cffi only if blocked or errored.
    try:
        res = _fetch_via_std(clean_url, hdrs)
        if res is not None:
            return res
    except Exception:  # noqa: BLE001
        pass

    if is_live_cffi_runtime():
        try:
            return _fetch_via_cffi(clean_url, hdrs)
        except Exception:  # noqa: BLE001
            return None
    return None


def _transcode_artwork(payload: bytes, media_type: str, bucket_w: int) -> tuple[bytes, str]:
    """Resize/encode to compact WebP when Pillow is installed; otherwise keep original."""
    if not _HAS_PIL or bucket_w <= 0 or media_type == "image/gif":
        return payload, media_type
    try:
        with Image.open(io.BytesIO(payload)) as im:
            im = ImageOps.exif_transpose(im)
            src_w, src_h = im.size
            if src_w <= 0 or src_h <= 0:
                return payload, media_type

            # For landscape backdrops stored as posters (e.g. 1920x1080), keep slightly wider max width
            # so they stay crisp inside detail/ambient views without blowing up weight.
            target_w = bucket_w
            if src_w > src_h * 1.3 and bucket_w <= 480:
                target_w = min(src_w, 640)

            resized = im
            if src_w > target_w:
                new_h = max(1, round(src_h * target_w / src_w))
                resized = im.resize((target_w, new_h), Image.Resampling.LANCZOS)

            if resized.mode in ("RGBA", "LA") or (
                resized.mode == "P" and "transparency" in resized.info
            ):
                conv = resized.convert("RGBA")
            else:
                conv = resized.convert("RGB")

            quality = 86 if target_w <= 640 else 84
            buf = io.BytesIO()
            conv.save(buf, format="WEBP", quality=quality, method=4)
            out = buf.getvalue()
            if out and (len(out) < len(payload) or src_w > target_w or media_type != "image/webp"):
                return out, "image/webp"
    except Exception:  # noqa: BLE001
        pass
    return payload, media_type


def fetch_cached_artwork(
    url: str,
    *,
    width: int | None = None,
    cache_dir: Path | None = None,
) -> tuple[bytes, str, str, str]:
    """Validate, cache, resize, and return ``(bytes, content_type, etag, cache_status)``.

    Raises ``ValueError`` for disallowed hosts/URLs and ``RuntimeError`` when upstream fails.
    """
    clean_url = (url or "").strip()
    parts = urlsplit(clean_url)
    host = (parts.hostname or "").lower()
    if (
        parts.scheme != "https"
        or host not in ALLOWED_ARTWORK_HOSTS
        or not is_safe_http_url(clean_url)
    ):
        raise ValueError("Unsupported artwork host")

    bucket_w = bucket_artwork_width(width)
    key = _cache_key(clean_url, bucket_w)

    # 1. Instant RAM LRU hit
    hit = _ram_get(key)
    if hit is not None:
        return hit[0], hit[1], hit[2], "RAM"

    # 2. Persistent disk cache hit (survives restarts on Termux & desktop)
    disk_hit = _disk_find(cache_dir, key, bucket_w)
    if disk_hit is not None:
        data, ct, etag = disk_hit
        _ram_put(key, data, ct, etag)
        return data, ct, etag, "DISK"

    # 3. Coalesce concurrent cold fetches for the exact same (url, bucket_w)
    is_owner = False
    with _inflight_lock:
        ev = _inflight_events.get(key)
        if ev is None:
            ev = threading.Event()
            _inflight_events[key] = ev
            is_owner = True

    if not is_owner:
        ev.wait(timeout=14.0)
        hit = _ram_get(key)
        if hit is not None:
            return hit[0], hit[1], hit[2], "COALESCED"
        disk_hit = _disk_find(cache_dir, key, bucket_w)
        if disk_hit is not None:
            data, ct, etag = disk_hit
            return data, ct, etag, "COALESCED"
        raise RuntimeError("Upstream artwork unavailable")

    try:
        upstream_url = rewrite_upstream_url(clean_url, bucket_w)
        raw_res = _fetch_upstream(upstream_url, host)
        # If TMDB resized URL failed, retry the original canonical URL once
        if raw_res is None and upstream_url != clean_url:
            raw_res = _fetch_upstream(clean_url, host)
        if raw_res is None:
            raise RuntimeError("Upstream artwork unavailable")

        raw_bytes, raw_ct = raw_res
        out_bytes, out_ct = _transcode_artwork(raw_bytes, raw_ct, bucket_w)
        etag = _etag_for(out_bytes, bucket_w)
        _ram_put(key, out_bytes, out_ct, etag)
        _disk_put(cache_dir, key, out_bytes, out_ct)
        return out_bytes, out_ct, etag, "MISS"
    finally:
        with _inflight_lock:
            done_ev = _inflight_events.pop(key, None)
            if done_ev is not None:
                done_ev.set()
