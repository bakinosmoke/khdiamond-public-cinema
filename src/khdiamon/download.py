"""Download engine: async segment downloader, resumption, cancellation.

Pure engine functions. Testable offline with a stub HTTP backend (curl_cffi is
mocked in tests). The engine is account-agnostic: callers pass resolved
segments plus per-account credentials.

Completion contract: ``download_episode`` only replaces the destination when
every requested segment was downloaded (or safely resumed) and concatenation
produced a non-empty file.  A cancelled or incomplete run leaves any previous
completed destination untouched.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import os
import shutil
import subprocess
import tempfile
import time
from collections.abc import Callable
from pathlib import Path
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

from khdiamon.security import is_safe_http_url
from khdiamon.util import sanitize

try:
    from curl_cffi import requests as _cffi_requests
except Exception:  # pragma: no cover - offline tests stub this
    _cffi_requests = None  # type: ignore

logger = logging.getLogger("khdiamon.download")

BASE_URL = "https://khdiamond.net"

try:
    from curl_cffi.requests import AsyncSession as _AsyncSession
except Exception:  # pragma: no cover
    _AsyncSession = object  # type: ignore


class DownloadError(RuntimeError):
    """Base class for download failures."""


class IncompleteDownloadError(DownloadError):
    """At least one segment could not be downloaded."""


class DownloadCancelled(DownloadError):
    """The caller requested cancellation."""


def _atomic_json_write(path: Path, payload: dict) -> None:
    """Write small state files atomically with owner-only permissions."""
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, raw_tmp = tempfile.mkstemp(prefix=f".{path.name}.", suffix=".tmp", dir=path.parent)
    tmp = Path(raw_tmp)
    try:
        try:
            os.fchmod(fd, 0o600)
        except (AttributeError, OSError):
            pass
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            json.dump(payload, handle, sort_keys=True, separators=(",", ":"))
            handle.write("\n")
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(tmp, path)
    except Exception:
        try:
            os.close(fd)
        except OSError:
            pass
        try:
            tmp.unlink(missing_ok=True)
        except OSError:
            pass
        raise


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _stable_segment_url(url: str) -> str:
    """Remove common expiring auth parameters while retaining resource identity."""
    parts = urlsplit(url)
    volatile = {
        "token", "auth", "authorization", "signature", "sig", "expires",
        "exp", "jwt", "session", "hdnts", "policy",
    }
    query = [
        (key, value)
        for key, value in parse_qsl(parts.query, keep_blank_values=True)
        if key.casefold() not in volatile
    ]
    return urlunsplit((parts.scheme.lower(), parts.netloc.lower(), parts.path, urlencode(query), ""))


def _resume_identity(episode: dict, account_email: str, segments: list[str]) -> tuple[Path, str]:
    """Build a private, quality- and playlist-specific resume directory."""
    stable_urls = [_stable_segment_url(url) for url in segments]
    identity = {
        "post": str(episode.get("post") or ""),
        "quality": str(episode.get("quality") or "unknown").casefold(),
        "bandwidth": int(episode.get("bandwidth") or 0),
        "segments": stable_urls,
    }
    fingerprint = hashlib.sha256(
        json.dumps(identity, sort_keys=True, separators=(",", ":")).encode("utf-8")
    ).hexdigest()
    account_key = hashlib.sha256(account_email.strip().casefold().encode("utf-8")).hexdigest()[:20]
    post_key = hashlib.sha256(identity["post"].encode("utf-8")).hexdigest()[:16]
    quality_key = sanitize(identity["quality"], 24).replace(" ", "_")
    return Path("__state__") / account_key / post_key / f"{quality_key}-{fingerprint[:16]}", fingerprint


async def _download_segments(
    segments: list[str],
    headers: dict,
    state_dir: Path,
    progress: object | None = None,
    task_id: int | None = None,
    parallel: int = 8,
    retries: int = 4,
    timeout: int = 60,
    on_seg: Callable[[int, int], None] | None = None,
    cancel_event: object | None = None,
    fingerprint: str | None = None,
) -> dict[str, object]:
    """Download *segments* into *state_dir* with resume, retries, concurrency."""
    if parallel < 1:
        raise ValueError("parallel must be >= 1")
    if retries < 1:
        raise ValueError("retries must be >= 1")
    state_dir.mkdir(parents=True, exist_ok=True)
    use_std_requests = _cffi_requests is None or _AsyncSession is object
    if any(not is_safe_http_url(url) for url in segments):
        raise ValueError("segment list contains an unsafe or non-HTTP URL")

    result: dict[str, object] = {"ok": 0, "fail": 0, "bytes": 0, "resumed": 0, "cancelled": False}

    manifest_path = state_dir / "resume.json"
    resume_state: dict[str, object] = {"version": 1, "fingerprint": fingerprint, "hashes": {}}
    resumable_indices: set[int] = set()
    if fingerprint is not None:
        try:
            existing = json.loads(manifest_path.read_text(encoding="utf-8"))
            if (
                isinstance(existing, dict)
                and existing.get("version") == 1
                and existing.get("fingerprint") == fingerprint
                and isinstance(existing.get("hashes"), dict)
            ):
                resume_state = existing
        except (OSError, ValueError, TypeError):
            pass
        # Never reuse a segment unless a previously committed checksum proves
        # that it belongs to this exact playlist identity.
        hashes = resume_state.get("hashes", {})
        for index in range(len(segments)):
            part = state_dir / f"seg_{index:05d}.ts"
            expected = hashes.get(str(index)) if isinstance(hashes, dict) else None
            if part.is_file() and part.stat().st_size > 0 and isinstance(expected, str):
                try:
                    if _sha256_file(part) == expected:
                        resumable_indices.add(index)
                        continue
                except OSError:
                    pass
            try:
                part.unlink(missing_ok=True)
            except OSError:
                pass
            if isinstance(hashes, dict):
                hashes.pop(str(index), None)
        resume_state["fingerprint"] = fingerprint
        _atomic_json_write(manifest_path, resume_state)

    state_lock = asyncio.Lock()
    dirty_since_flush = 0
    last_flush_ts = time.monotonic()

    def _notify_progress(done: int, total: int) -> None:
        if progress is not None and task_id is not None:
            try:
                progress.advance(task_id)
            except Exception:  # progress rendering must not retry a successful request
                logger.debug("progress renderer failed", exc_info=True)
        if on_seg is not None:
            try:
                on_seg(done, total)
            except Exception:  # user callbacks must not affect transfer correctness
                logger.debug("segment callback failed", exc_info=True)

    class _StdRequestsAsyncAdapter:
        """Pure-Python requests fallback when curl_cffi wheels are unavailable (e.g. Termux arm64)."""

        def __init__(self) -> None:
            import requests as _std_req

            self._sess = _std_req.Session()
            adapter = _std_req.adapters.HTTPAdapter(
                pool_connections=max(8, parallel), pool_maxsize=max(16, parallel * 2)
            )
            self._sess.mount("https://", adapter)
            self._sess.mount("http://", adapter)

        async def __aenter__(self):
            return self

        async def __aexit__(self, *_exc):
            self._sess.close()

        async def get(self, url: str, headers: dict, timeout: int):
            return await asyncio.to_thread(
                self._sess.get, url, headers=headers, timeout=timeout
            )

    session_ctx = (
        _StdRequestsAsyncAdapter()
        if use_std_requests
        else _AsyncSession(impersonate="chrome120")  # type: ignore[operator]
    )

    # FIX: share ONE AsyncSession across all segment fetches instead of creating
    # a new session per segment*attempt (massive FD/connection-pool leak).
    async with session_ctx as shared_session:

        async def _fetch(i: int, url: str) -> None:
            dest = state_dir / f"seg_{i:05d}.ts"
            if dest.exists() and dest.stat().st_size > 0 and (
                fingerprint is None or i in resumable_indices
            ):
                result["resumed"] = int(result["resumed"]) + 1  # type: ignore[arg-type]
                result["bytes"] = int(result["bytes"]) + dest.stat().st_size  # type: ignore[arg-type]
                _notify_progress(int(result["ok"]) + int(result["resumed"]), len(segments))
                return
            for attempt in range(retries):
                # FIX: check cancellation before each retry attempt, not just
                # once per segment, so long downloads cancel promptly.
                if cancel_event is not None and cancel_event.is_set():
                    return
                try:
                    r = await shared_session.get(url, headers=headers, timeout=timeout)
                    if cancel_event is not None and cancel_event.is_set():
                        return
                    if r.status_code != 200:
                        await asyncio.sleep(1 + attempt)
                        continue
                    data = r.content
                    if not data:
                        await asyncio.sleep(1 + attempt)
                        continue
                    tmp = dest.with_suffix(".tmp")
                    tmp.write_bytes(data)
                    tmp.replace(dest)
                    if fingerprint is not None:
                        nonlocal dirty_since_flush, last_flush_ts
                        digest = hashlib.sha256(data).hexdigest()
                        async with state_lock:
                            hashes = resume_state.setdefault("hashes", {})
                            if isinstance(hashes, dict):
                                hashes[str(i)] = digest
                            dirty_since_flush += 1
                            now_m = time.monotonic()
                            if dirty_since_flush >= 25 or (now_m - last_flush_ts) >= 2.5:
                                _atomic_json_write(manifest_path, resume_state)
                                dirty_since_flush = 0
                                last_flush_ts = now_m
                    result["ok"] = int(result["ok"]) + 1  # type: ignore[arg-type]
                    result["bytes"] = int(result["bytes"]) + len(data)  # type: ignore[arg-type]
                    _notify_progress(int(result["ok"]) + int(result["resumed"]), len(segments))
                    return
                except Exception as exc:
                    logger.debug("segment %d attempt %d failed (%s)", i, attempt + 1, type(exc).__name__)
                    await asyncio.sleep(1 + attempt)
            result["fail"] = int(result["fail"]) + 1  # type: ignore[arg-type]
            _notify_progress(int(result["ok"]) + int(result["resumed"]) + int(result["fail"]), len(segments))

        sem = asyncio.Semaphore(parallel)

        async def _semaphored(i: int, url: str) -> None:
            async with sem:
                await _fetch(i, url)

        try:
            await asyncio.gather(*[_semaphored(i, u) for i, u in enumerate(segments)])
        except asyncio.CancelledError:
            result["cancelled"] = True
            raise
        finally:
            if fingerprint is not None and dirty_since_flush > 0:
                try:
                    _atomic_json_write(manifest_path, resume_state)
                except OSError:
                    pass
        if cancel_event is not None and cancel_event.is_set():
            result["cancelled"] = True
        return result


def _drop_stale_segments(state_dir: Path, count: int) -> None:
    """Remove segment files left from an older, longer segment list."""
    for path in state_dir.glob("seg_*.ts"):
        stem = path.stem
        try:
            index = int(stem.split("_", 1)[1])
        except (IndexError, ValueError):
            continue
        if index >= count:
            try:
                path.unlink()
            except OSError:
                logger.debug("could not remove stale segment %s", path)
    for path in list(state_dir.glob("seg_*.tmp")) + list(state_dir.glob("seg_*.part")):
        try:
            path.unlink()
        except OSError:
            pass


def _write_concat_list(state_dir: Path, segments: list[str]) -> Path | None:
    """Write an ffmpeg concat manifest for the segment files that exist."""
    paths = []
    for i in range(len(segments)):
        seg = state_dir / f"seg_{i:05d}.ts"
        if seg.exists() and seg.stat().st_size > 0:
            paths.append(str(seg.resolve()))
    if not paths:
        return None
    concat = state_dir / "concat.txt"
    def quote(path: str) -> str:
        if "\n" in path or "\r" in path:
            raise ValueError("newline in concat input path")
        return path.replace("'", "'\\''")

    concat.write_text("".join(f"file '{quote(path)}'\n" for path in paths), encoding="utf-8")
    return concat


def download_episode(episode: dict, dest: Path, account_email: str,
                      headers: dict | None = None,
                      parallel: int = 8, retries: int = 4,
                      timeout: int = 60,
                      on_seg: Callable[[int, int], None] | None = None,
                      cancel_event: object | None = None,
                      use_ffmpeg_concat: bool = True,
                      keep_segments: bool = True) -> float:
    """Download *episode* segments and concatenate into *dest*.

    Segments are downloaded into a per-account state dir with resume support.
    The function raises :class:`DownloadCancelled` when *cancel_event* is set,
    and :class:`IncompleteDownloadError` when any segment is missing.  In both
    cases no new partial output replaces an existing completed file. Returns
    the output size in bytes.
    """
    if not 1 <= int(parallel) <= 64:
        raise ValueError("parallel must be between 1 and 64")
    if not 1 <= int(retries) <= 10:
        raise ValueError("retries must be between 1 and 10")
    if not 1 <= int(timeout) <= 600:
        raise ValueError("timeout must be between 1 and 600 seconds")
    headers = headers or {"Referer": BASE_URL + "/"}
    segments = episode.get("segments") or []
    if not segments:
        raise ValueError("episode has no segments")
    if any(not is_safe_http_url(url) for url in segments):
        raise ValueError("episode contains an unsafe or non-HTTP segment URL")
    relative_state, fingerprint = _resume_identity(episode, account_email, segments)
    state_dir = dest.parent / relative_state
    state_dir.mkdir(parents=True, exist_ok=True)
    _drop_stale_segments(state_dir, len(segments))

    if cancel_event is not None and cancel_event.is_set():
        raise DownloadCancelled("cancelled before download started")

    async def _run() -> dict[str, object]:
        return await _download_segments(
            segments, headers, state_dir,
            parallel=parallel, retries=retries, timeout=timeout,
            on_seg=on_seg, cancel_event=cancel_event, fingerprint=fingerprint,
        )

    # FIX: guard against being called from an already-running event loop
    # (e.g., Jupyter, async test runners) by detecting the loop state.
    try:
        loop = asyncio.get_running_loop()
    except RuntimeError:
        loop = None

    if loop is not None and loop.is_running():
        # Can't use asyncio.run() inside a running loop; schedule as a task
        # and block by running a new loop in a thread.
        import concurrent.futures
        with concurrent.futures.ThreadPoolExecutor(max_workers=1) as pool:
            result = pool.submit(asyncio.run, _run()).result()
    else:
        result = asyncio.run(_run())

    if (cancel_event is not None and cancel_event.is_set()) or result.get("cancelled"):
        raise DownloadCancelled("download cancelled")

    parts = sorted(state_dir.glob("seg_*.ts"))
    complete = (
        result.get("fail", 0) == 0
        and len(parts) == len(segments)
        and all(p.stat().st_size > 0 for p in parts)
    )
    if not complete:
        raise IncompleteDownloadError(
            f"downloaded {len(parts)}/{len(segments)} segments "
            f"({result.get('fail', 0)} failed)"
        )

    merged = False
    tmp_dest = dest.with_name(dest.name + ".part")
    _discard_output(tmp_dest)
    if use_ffmpeg_concat and shutil.which("ffmpeg"):
        try:
            concat = _write_concat_list(state_dir, segments)
        except (OSError, ValueError) as exc:
            logger.warning("could not prepare ffmpeg concat list: %s", type(exc).__name__)
            concat = None
        if concat is not None:
            suffix = dest.suffix.lower()
            fmt_args: list[str] = []
            if suffix in (".mp4", ".m4v", ".mov"):
                fmt_args = ["-f", "mp4", "-movflags", "+faststart"]
            elif suffix == ".mkv":
                fmt_args = ["-f", "matroska"]
            elif suffix == ".ts":
                fmt_args = ["-f", "mpegts"]

            ffmpeg_attempts: list[list[str]] = []
            if fmt_args:
                # Primary: stream copy with explicit output format (+faststart for MP4)
                ffmpeg_attempts.append(
                    ["ffmpeg", "-y", "-hide_banner", "-loglevel", "error",
                     "-f", "concat", "-safe", "0", "-i", str(concat),
                     "-c", "copy", *fmt_args, str(tmp_dest)]
                )
                if suffix in (".mp4", ".m4v", ".mov"):
                    # Secondary: handle MPEG-TS AAC ADTS -> MP4 ASC conversion
                    ffmpeg_attempts.append(
                        ["ffmpeg", "-y", "-hide_banner", "-loglevel", "error",
                         "-f", "concat", "-safe", "0", "-i", str(concat),
                         "-c", "copy", "-bsf:a", "aac_adtstoasc",
                         *fmt_args, str(tmp_dest)]
                    )
            else:
                ffmpeg_attempts.append(
                    ["ffmpeg", "-y", "-hide_banner", "-loglevel", "error",
                     "-f", "concat", "-safe", "0", "-i", str(concat),
                     "-c", "copy", str(tmp_dest)]
                )

            for cmd in ffmpeg_attempts:
                _discard_output(tmp_dest)
                try:
                    subprocess.run(cmd, check=True, timeout=3600)
                    if tmp_dest.exists() and tmp_dest.stat().st_size > 0:
                        merged = True
                        break
                except Exception as exc:  # noqa: BLE001
                    logger.warning("ffmpeg concat failed (%s)", type(exc).__name__)
                    merged = False
    if not merged:
        try:
            with open(tmp_dest, "wb") as fout:
                for idx in range(len(segments)):
                    seg = state_dir / f"seg_{idx:05d}.ts"
                    with open(seg, "rb") as fin:
                        shutil.copyfileobj(fin, fout, 1024 * 1024)
        except Exception:
            _discard_output(tmp_dest)
            raise
    size = tmp_dest.stat().st_size if tmp_dest.exists() else 0
    if size <= 0:
        _discard_output(tmp_dest)
        raise IncompleteDownloadError("concatenated output is empty")
    dest.parent.mkdir(parents=True, exist_ok=True)
    tmp_dest.replace(dest)
    size = dest.stat().st_size
    if not keep_segments:
        # The completed output is now the durable artifact. Segment cache is
        # optional and may otherwise consume substantial disk space.
        shutil.rmtree(state_dir, ignore_errors=True)
    return float(size)


def _discard_output(path: Path) -> None:
    try:
        if path.exists():
            path.unlink()
    except OSError:
        logger.debug("could not remove partial output %s", path, exc_info=True)
