"""Concatenation, conversion and splitting helpers built on ffmpeg/ffprobe."""

from __future__ import annotations

import json
import logging
import shutil
import subprocess
from pathlib import Path

logger = logging.getLogger("khdiamon.ffmpeg")


def ffprobe_meta(path: str) -> dict:
    if not shutil.which("ffprobe"):
        return {}
    try:
        r = subprocess.run(
            ["ffprobe", "-v", "quiet", "-print_format", "json",
             "-show_format", "-show_streams", path],
            capture_output=True, text=True, timeout=30,
        )
        d = json.loads(r.stdout)
    except Exception:
        return {}
    meta = {"duration": 0, "width": 0, "height": 0}
    try:
        meta["duration"] = int(float(d["format"]["duration"]))
    except Exception:
        pass
    for s in d.get("streams", []):
        if s.get("codec_type") == "video":
            meta["width"] = int(s.get("width") or 0)
            meta["height"] = int(s.get("height") or 0)
            break
    return meta


def make_thumbnail(video: str, out: str) -> str | None:
    if not shutil.which("ffmpeg"):
        return None
    meta = ffprobe_meta(video)
    duration = meta.get("duration", 0)
    ss = max(5, int(duration * 0.30)) if duration else 5
    try:
        subprocess.run(
            ["ffmpeg", "-y", "-hide_banner", "-loglevel", "error",
             "-ss", str(ss), "-i", video,
             "-frames:v", "1", "-vf", "scale=320:-1", "-q:v", "4", out],
            check=True, timeout=30,
        )
        return out if Path(out).exists() else None
    except Exception:
        return None




def _ffmpeg_concat(state_dir: Path, total: int, out: Path) -> bool:
    list_file = state_dir / "concat.txt"
    try:
        with open(list_file, "w", encoding="utf-8") as fh:
            for i in range(total):
                seg = state_dir / f"seg_{i:05d}.ts"
                if not seg.exists() or seg.stat().st_size == 0:
                    logger.error("missing segment %d", i)
                    return False
                safe_path = str(seg.resolve()).replace("'", "'\\''")
                fh.write(f"file '{safe_path}'\n")
        subprocess.run(
            ["ffmpeg", "-y", "-hide_banner", "-loglevel", "error",
             "-f", "concat", "-safe", "0", "-i", str(list_file),
             "-c", "copy", str(out)],
            check=True, timeout=3600,
        )
        return out.exists() and out.stat().st_size > 0
    except Exception as exc:  # noqa: BLE001
        logger.error("ffmpeg concat: %s", exc)
        return False


def _python_concat(state_dir: Path, total: int, out: Path) -> bool:
    try:
        with open(out, "wb") as fout:
            for i in range(total):
                seg = state_dir / f"seg_{i:05d}.ts"
                if not seg.exists() or seg.stat().st_size == 0:
                    raise FileNotFoundError(f"missing segment {i}")
                with open(seg, "rb") as fin:
                    shutil.copyfileobj(fin, fout, 1024 * 1024)
        return True
    except Exception as exc:  # noqa: BLE001
        logger.error("python concat: %s", exc)
        try:
            if out.exists():
                out.unlink()
        except OSError:
            pass
        return False


def do_concat(state_dir: Path, total: int, out: Path,
              prefer_ffmpeg: bool = True) -> bool:
    if prefer_ffmpeg and shutil.which("ffmpeg"):
        if _ffmpeg_concat(state_dir, total, out):
            return True
        logger.warning("ffmpeg concat failed -- falling back to python")
    return _python_concat(state_dir, total, out)


def merge_ts_to_mp4(ts: str, mp4: str) -> bool:
    if not shutil.which("ffmpeg"):
        return False
    try:
        subprocess.run(
            ["ffmpeg", "-y", "-hide_banner", "-loglevel", "error",
             "-i", ts, "-c", "copy", "-bsf:a", "aac_adtstoasc", mp4],
            check=True, timeout=1800,
        )
        return True
    except Exception:
        return False


def split_file(path: Path, max_bytes: int) -> list[Path]:
    """Split a file into <=max_bytes parts.  Keeps the original file."""
    if max_bytes <= 0:
        return [path]
    if path.stat().st_size <= max_bytes:
        return [path]
    meta = ffprobe_meta(str(path))
    duration = meta.get("duration", 0)
    if duration <= 0:
        logger.warning("cannot split %s: no duration metadata", path.name)
        return [path]
    pfx = f"{path.stem}.part"
    sfx = path.suffix
    for stale in path.parent.iterdir():
        if not stale.is_file() or not stale.name.startswith(pfx):
            continue
        tail = stale.name[len(pfx):]
        if sfx and not tail.endswith(sfx):
            continue
        tail = tail[: -len(sfx)] if sfx else tail
        if tail.isdigit():
            try:
                stale.unlink()
            except OSError:
                pass
    bps = path.stat().st_size / duration
    seg_secs = max(1, int(max_bytes / bps * 0.93))
    pattern = str(path.parent / f"{pfx}%03d{sfx}")
    try:
        subprocess.run(
            ["ffmpeg", "-y", "-hide_banner", "-loglevel", "error",
             "-i", str(path), "-c", "copy",
             "-f", "segment", "-segment_time", str(seg_secs),
             "-reset_timestamps", "1", pattern],
            check=True, timeout=3600,
        )
        parts = sorted(
            f for f in path.parent.iterdir()
            if f.name.startswith(pfx)
            and (not sfx or f.name.endswith(sfx))
            and f.name[len(pfx):len(f.name) - len(sfx) if sfx else None].isdigit()
        )
        if parts:
            oversized = [p for p in parts if p.stat().st_size > max_bytes]
            if oversized:
                logger.warning("split produced %d part(s) above the limit",
                               len(oversized))
            logger.info("split %s -> %d parts", path.name, len(parts))
            return parts
    except Exception as exc:  # noqa: BLE001
        logger.error("split: %s", exc)
    return [path]


def fit_for_upload(path: Path, max_bytes: int) -> list[Path] | None:
    parts = split_file(path, max_bytes)
    if any(p.stat().st_size > max_bytes for p in parts):
        logger.error(
            "%s: %d MB exceeds upload limit and cannot be split safely",
            path.name, path.stat().st_size // 1_048_576,
        )
        return None
    return parts
