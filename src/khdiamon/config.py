"""Configuration loading for Khdiamon Downloader Premium.

The original config shipped a [telegram] section (api_id, api_hash, channel_id,
session_file).  This module intentionally drops that section so no Telegram
credential can be carried into a production build.  A missing config file is
populated from shipped defaults; a corrupt file is backed up and left untouched
so user settings are never silently destroyed.
"""

from __future__ import annotations

import configparser
import logging
import shutil
from datetime import datetime
from pathlib import Path

from khdiamon import BASE_DIR
from khdiamon.security import atomic_write_text, secure_permissions

CONFIG_FILE = BASE_DIR / "config.ini"

DEFAULT_CFG: dict[str, dict[str, str]] = {
    "general": {
        "output_dir": "downloads",
        "quality": "720",
        "accounts_file": "accounts.txt",
    },
    "network": {
        "parallel_segments": "8",
        "retry_attempts": "4",
        "timeout_seconds": "60",
    },
    "behaviour": {
        "skip_existing": "yes",
        "use_ffmpeg_concat": "yes",
        "keep_ts_after_merge": "no",
    },
    "ffmpeg": {
        "enabled": "yes",
    },
    "accounts": {
        "primary": "",
    },
}

# FIX: don't attach handlers at module-import time; let the application's
# logging configuration (or basicConfig) control formatting and output.
# Adding a handler here caused duplicate log lines when the module was
# imported in multi-process or multi-import scenarios.
_LOG = logging.getLogger("khdiamon.config")


def load_config(path: Path | None = None) -> configparser.ConfigParser:
    cfg = configparser.ConfigParser()
    cfg.read_dict(DEFAULT_CFG)
    corrupt = False
    cfg_path = path or CONFIG_FILE
    if cfg_path.exists():
        try:
            cfg.read(cfg_path, encoding="utf-8")
        except Exception as exc:
            corrupt = True
            backup = f"{cfg_path}.corrupt-{datetime.now():%Y%m%d%H%M%S}"
            try:
                shutil.copy2(cfg_path, backup)
                secure_permissions(backup, 0o600)
            except Exception:
                backup = "(backup failed)"
            _LOG.error("config parse failed: %s; copy at %s", exc, backup)
    changed = False
    for sec, kv in DEFAULT_CFG.items():
        if not cfg.has_section(sec):
            cfg.add_section(sec)
            changed = True
        for k, v in kv.items():
            if not cfg.has_option(sec, k):
                cfg.set(sec, k, v)
                changed = True
    if not corrupt and (changed or not cfg_path.exists()):
        from io import StringIO

        output = StringIO()
        cfg.write(output)
        atomic_write_text(cfg_path, output.getvalue(), 0o600)
    return cfg
