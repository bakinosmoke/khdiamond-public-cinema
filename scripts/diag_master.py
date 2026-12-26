#!/usr/bin/env python3
"""diag_master.py — offline-safe network/environment diagnostics for the
Khdiamon Downloader Premium install.

Prints the same facts as `kh diag` (config, accounts, ffmpeg/ffprobe availability,
python runtime, curl_cffi presence, account list, recommendation) with explicit
OK/MISSING/Unavailable labels and a final overall verdict so CI scripts can
parse it without embedding knowledge of the module layout.

Exit code:
  0  environment ready (config + at least one account present)
  1  environment not ready
"""

from __future__ import annotations

import platform
import shutil
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from khdiamon import BASE_DIR, __version__  # noqa: E402
from khdiamon.accounts import AccountManager  # noqa: E402
from khdiamon.security import mask_email  # noqa: E402

CONFIG_OK = "OK"
MISSING = "MISSING"
UNUSED = "not checked"


def _verdict(ok: bool, ready: bool) -> tuple[str, bool]:
    return (CONFIG_OK if ok else MISSING, ready)


def main() -> int:
    ready = True
    print(f"Khdiamon Downloader Premium diagnostics — v{__version__}")
    print(f"Python        : {platform.python_version()} ({platform.system()} {platform.release()})")

    cfg_path = BASE_DIR / "config.ini"
    ok, ready = _verdict(cfg_path.exists(), ready)
    print(f"Config file   : {ok}")

    acc_path = BASE_DIR / "accounts.txt"
    ok, ready = _verdict(acc_path.exists(), ready)
    print(f"Accounts file : {ok}")

    ffmpeg = shutil.which("ffmpeg")
    ffprobe = shutil.which("ffprobe")
    print(f"ffmpeg        : {ffmpeg or MISSING}")
    if not ffmpeg:
        ready = False
    print(f"ffprobe       : {ffprobe or MISSING}")
    if not ffprobe:
        ready = False

    try:
        import curl_cffi  # type: ignore

        print(f"curl_cffi     : {curl_cffi.__version__} ({UNUSED})")
    except ImportError:
        print(f"curl_cffi     : {MISSING}")
        ready = False

    mgr = AccountManager(BASE_DIR / ".accounts")
    accs = mgr.list()
    print(f"Accounts      : {len(accs)} configured")
    for a in accs:
        print(f"  - {mask_email(a.email)}  status={a.status}  validated={a.validated}")
    rec = mgr.recommendation()
    print(f"Recommended   : {mask_email(rec.email) if rec else '(none)'}")

    if not accs:
        ready = False

    print("Verdict       : READY" if ready else "Verdict       : NOT READY")
    return 0 if ready else 1


if __name__ == "__main__":
    sys.exit(main())
