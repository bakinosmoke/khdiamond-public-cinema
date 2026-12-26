#!/usr/bin/env python3
"""Build an allowlist-driven, sanitized release archive for KhDiamond Premium vNext.

Strictly excludes secrets, runtime databases, vaults, keys, sessions, logs,
caches, node_modules, and .git history. Emits both the ZIP and its SHA-256 file.
"""

from __future__ import annotations

import hashlib
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
RELEASE_NAME = "khdiamond-premium-vnext-1.0.0-release"
DIST_DIR = ROOT / "dist"

ALLOWED_TOP_FILES = (
    "README.md",
    "CHANGELOG.md",
    "VERIFICATION.md",
    "pyproject.toml",
    "config.ini",
    "accounts.txt.example",
    "main.py",
    "khdiamond_fetcher.py",
    ".gitignore",
)

ALLOWED_TOP_DIRS = (
    "src",
    "tests",
    "docs",
    "scripts",
    "config",
    "frontend/src",
    "frontend/dist",
)

ALLOWED_FRONTEND_FILES = (
    "frontend/index.html",
    "frontend/package.json",
    "frontend/package-lock.json",
    "frontend/tsconfig.json",
    "frontend/tsconfig.node.json",
    "frontend/vite.config.ts",
    "frontend/.gitignore",
)

FORBIDDEN_PARTS = frozenset(
    {
        ".git",
        "__pycache__",
        ".pytest_cache",
        ".ruff_cache",
        "node_modules",
        "data",
        ".accounts",
        "backups",
        "dist",
    }
)

FORBIDDEN_NAMES = frozenset(
    {
        "accounts.txt",
        "vault.json",
        "vault.enc.json",
        ".vault_master.key",
        "history.db",
        "khdiamond.db",
        "queue.json",
        "telegram.session",
    }
)

FORBIDDEN_SUFFIXES = frozenset({".pyc", ".pyo", ".db", ".sqlite", ".sqlite3", ".key", ".session", ".log"})


def _is_forbidden(rel: Path) -> bool:
    if any(part in FORBIDDEN_PARTS for part in rel.parts):
        return True
    if rel.name.lower() in FORBIDDEN_NAMES:
        return True
    if rel.suffix.lower() in FORBIDDEN_SUFFIXES:
        return True
    return False


def collect_files() -> list[Path]:
    files: list[Path] = []
    seen: set[Path] = set()

    def add_file(path: Path) -> None:
        if not path.is_file():
            return
        rel = path.relative_to(ROOT)
        if _is_forbidden(rel):
            return
        if rel not in seen:
            seen.add(rel)
            files.append(rel)

    for name in (*ALLOWED_TOP_FILES, *ALLOWED_FRONTEND_FILES):
        add_file(ROOT / name)

    for rel_dir in ALLOWED_TOP_DIRS:
        base = ROOT / rel_dir
        if not base.is_dir():
            continue
        for p in sorted(base.rglob("*")):
            if p.is_file():
                add_file(p)

    return sorted(files)


def build_release() -> tuple[Path, str, int]:
    DIST_DIR.mkdir(parents=True, exist_ok=True)
    zip_path = DIST_DIR / f"{RELEASE_NAME}.zip"
    sha_path = DIST_DIR / f"{RELEASE_NAME}.zip.sha256"

    files = collect_files()
    with zipfile.ZipFile(zip_path, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        for rel in files:
            arcname = f"{RELEASE_NAME}/{rel.as_posix()}"
            zf.write(ROOT / rel, arcname=arcname)

    digest = hashlib.sha256(zip_path.read_bytes()).hexdigest()
    sha_path.write_text(f"{digest}  {zip_path.name}\n", encoding="utf-8")
    return zip_path, digest, len(files)


def main() -> int:
    zip_path, digest, count = build_release()
    print(f"Release archive : {zip_path}")
    print(f"Files included  : {count}")
    print(f"Size bytes      : {zip_path.stat().st_size}")
    print(f"SHA-256         : {digest}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
