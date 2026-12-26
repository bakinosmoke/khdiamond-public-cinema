#!/usr/bin/env python3
"""Khdiamon Downloader Premium launcher.

Run ``python main.py`` from the project root for the interactive shell, or
``python main.py <command>`` for the non-interactive CLI.
"""

from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
SRC = ROOT / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

from khdiamon.cli.main import main  # noqa: E402


if __name__ == "__main__":
    raise SystemExit(main())
