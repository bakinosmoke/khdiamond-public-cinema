"""Losslessly repair legacy MPEG-TS-in-.mp4 files in KhDiamond_Library.

Older downloads wrote raw MPEG-TS bytes into ``.mp4`` filenames when FFmpeg
failed to infer an output format from ``.mp4.part``. When ``ffmpeg`` is
available, this script inspects tracked ``media_files`` on disk, losslessly
remuxes any MPEG-TS ``.mp4`` into a true ``+faststart`` MP4 via an atomic
temporary file, and updates the file's size and SHA-256 in SQLite.
"""

from __future__ import annotations

import hashlib
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))

from khdiamon.core import CoreEngine  # noqa: E402
from khdiamon.interfaces.api.routes.streaming import (  # noqa: E402
    inspect_container_header,
    resolve_local_media_file_path,
)


def _sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def main() -> int:
    if not shutil.which("ffmpeg"):
        return 0

    db_path = ROOT / "data" / "khdiamond.db"
    lib_root = ROOT / "KhDiamond_Library"
    if not db_path.is_file():
        return 0

    repaired = 0
    with CoreEngine(db_path=db_path, library_root=lib_root, auto_migrate=False) as engine:
        for mf in engine.library.list_files():
            path = resolve_local_media_file_path(mf, lib_root)
            if path is None or path.suffix.lower() != ".mp4":
                continue
            _mime, is_ts = inspect_container_header(path)
            if not is_ts:
                continue

            # Ensure enough free disk space for temporary lossless remux copy
            try:
                free_bytes = shutil.disk_usage(path.parent).free
                if free_bytes < path.stat().st_size + 64 * 1024 * 1024:
                    print(f"[remux] skipping {path.name}: insufficient free space for lossless copy")
                    continue
            except OSError:
                continue

            tmp_out = path.with_name(f".{path.stem}.remux.mp4")
            tmp_out.unlink(missing_ok=True)
            print(f"[remux] repairing MPEG-TS container -> faststart MP4: {path.name}")
            cmd = [
                "ffmpeg",
                "-y",
                "-hide_banner",
                "-loglevel",
                "error",
                "-i",
                str(path),
                "-c",
                "copy",
                "-bsf:a",
                "aac_adtstoasc",
                "-movflags",
                "+faststart",
                "-f",
                "mp4",
                str(tmp_out),
            ]
            try:
                subprocess.run(cmd, check=True, timeout=1800)
                if not tmp_out.is_file() or tmp_out.stat().st_size <= 0:
                    tmp_out.unlink(missing_ok=True)
                    continue
                _, still_ts = inspect_container_header(tmp_out)
                if still_ts:
                    tmp_out.unlink(missing_ok=True)
                    continue

                tmp_out.replace(path)
                new_size = path.stat().st_size
                new_sha = _sha256(path)
                engine.db.execute(
                    "UPDATE media_files SET file_path = ?, file_size_bytes = ?, sha256 = ? WHERE id = ?",
                    (str(path), new_size, new_sha, mf.id),
                )
                repaired += 1
                print(f"[remux] OK: {path.name} ({new_size} bytes)")
            except Exception as exc:  # noqa: BLE001
                tmp_out.unlink(missing_ok=True)
                print(f"[remux] warning: could not remux {path.name} ({type(exc).__name__})")

    if repaired:
        print(f"[remux] repaired {repaired} file(s) for browser playback.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
