"""Khdiamon Downloader Premium — standalone media downloader."""

from __future__ import annotations

import os
from importlib.metadata import PackageNotFoundError, version
from pathlib import Path


def _resolve_base_dir(package_file: str | Path | None = None) -> Path:
    """Resolve writable application data without writing into site-packages.

    Source checkouts keep data beside ``pyproject.toml`` for compatibility.
    Installed wheels use the platform's user data directory. ``KHDIAMON_HOME``
    takes precedence in either mode and is useful for Termux or portable setups.
    """
    override = os.environ.get("KHDIAMON_HOME")
    if override:
        return Path(override).expanduser().resolve()

    module_file = Path(package_file or __file__).expanduser().resolve()
    checkout_root = module_file.parent.parent.parent
    if (checkout_root / "pyproject.toml").is_file():
        return checkout_root

    if os.name == "nt":
        data_root = Path(
            os.environ.get("LOCALAPPDATA") or (Path.home() / "AppData" / "Local")
        )
    else:
        data_root = Path(
            os.environ.get("XDG_DATA_HOME") or (Path.home() / ".local" / "share")
        )
    return (data_root / "khdiamon").resolve()


try:
    __version__ = version("khdiamon")
except PackageNotFoundError:
    __version__ = "2.0.0"

BASE_DIR = _resolve_base_dir()

__all__ = ["BASE_DIR", "__version__"]
