"""Shared utilities: sanitisation, time, line loading, account loading.

Small, deterministic helpers shared across the package.  No side effects on
import.
"""

from __future__ import annotations

import logging
import re
from pathlib import Path

logger = logging.getLogger("khdiamon.util")

_CTRL_RE = re.compile(r"[\t\n\r\v\f]")
_CTRL2_RE = re.compile(r"[\x00-\x1f]")
_PATH_RE = re.compile(r'[\<\>:"/\\|?*]')
_WS_RE = re.compile(r"\s+")


def sanitize(name: str, max_len: int = 160) -> str:
    """Collapse whitespace, strip control/OS-reserved characters, truncate."""
    name = _CTRL_RE.sub(" ", name)
    name = _CTRL2_RE.sub("_", name)
    name = _PATH_RE.sub("_", name)
    return _WS_RE.sub(" ", name).strip()[:max_len] or "untitled"


def fmt_time(sec: float) -> str:
    sec = max(0, int(sec))
    if sec < 60:
        return f"{sec}s"
    m, s = divmod(sec, 60)
    if m < 60:
        return f"{m}m {s:02d}s"
    h, m = divmod(m, 60)
    return f"{h}h {m:02d}m"


def load_lines(path: str | Path) -> list[str]:
    p = Path(path)
    if not p.exists():
        return []
    return [
        line.strip()
        for line in p.read_text(encoding="utf-8", errors="ignore").splitlines()
        if line.strip() and not line.startswith("#")
    ]


def load_accounts(path: Path) -> list[tuple[str, str]]:
    """Read ``email:password`` pairs from a credentials file."""
    if not path.exists():
        return []
    out: list[tuple[str, str]] = []
    for line in load_lines(path):
        if ":" in line:
            email, pw = line.split(":", 1)
            out.append((email.strip(), pw.strip()))
    return out
