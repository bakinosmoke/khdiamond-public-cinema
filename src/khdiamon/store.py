"""Download history store.

History is keyed by ``(post, account, quality)`` so changing video quality
cannot overwrite a different completed rendition.  Existing two-column
primary-key databases are migrated in place without dropping rows.
"""

from __future__ import annotations

import logging
import sqlite3
import threading
from datetime import datetime
from pathlib import Path

from khdiamon.security import secure_permissions

logger = logging.getLogger("khdiamon.store")

_SCHEMA = """
CREATE TABLE IF NOT EXISTS downloads (
    post       TEXT NOT NULL,
    account    TEXT NOT NULL,
    title      TEXT,
    quality    TEXT NOT NULL DEFAULT '',
    size_mb    REAL,
    status     TEXT,
    date       TEXT,
    uploaded   TEXT DEFAULT 'no',
    PRIMARY KEY (post, account, quality)
);
"""


class History:
    def __init__(self, path: Path | str = "history.db"):
        self._path = Path(path)
        self._path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.Lock()
        self._conn: sqlite3.Connection | None = sqlite3.connect(
            self._path, check_same_thread=False, timeout=5.0
        )
        self._conn.execute("PRAGMA busy_timeout=5000")
        try:
            self._conn.execute("PRAGMA journal_mode=WAL")
        except sqlite3.DatabaseError:
            logger.debug("WAL mode unavailable for history store")
        self._init_db()
        secure_permissions(self._path, 0o600)

    def _init_db(self) -> None:
        assert self._conn is not None
        conn = self._conn
        conn.execute(_SCHEMA)
        info = conn.execute("PRAGMA table_info(downloads)").fetchall()
        primary_key = [row[1] for row in sorted(info, key=lambda row: row[5]) if row[5]]
        columns = {row[1] for row in info}
        if "uploaded" not in columns:
            conn.execute("ALTER TABLE downloads ADD COLUMN uploaded TEXT DEFAULT 'no'")
        if primary_key != ["post", "account", "quality"]:
            self._migrate_quality_key()
        conn.commit()

    def _migrate_quality_key(self) -> None:
        """Rebuild the legacy table while preserving all existing records."""
        assert self._conn is not None
        conn = self._conn
        columns = {row[1] for row in conn.execute("PRAGMA table_info(downloads)")}
        uploaded_expr = "uploaded" if "uploaded" in columns else "'no'"
        quality_expr = "quality" if "quality" in columns else "''"
        conn.execute("BEGIN IMMEDIATE")
        try:
            conn.execute("DROP TABLE IF EXISTS downloads_migrate")
            conn.execute(
                """CREATE TABLE downloads_migrate (
                    post TEXT NOT NULL,
                    account TEXT NOT NULL,
                    title TEXT,
                    quality TEXT NOT NULL DEFAULT '',
                    size_mb REAL,
                    status TEXT,
                    date TEXT,
                    uploaded TEXT DEFAULT 'no',
                    PRIMARY KEY (post, account, quality)
                )"""
            )
            conn.execute(
                f"""INSERT OR REPLACE INTO downloads_migrate
                    (post, account, title, quality, size_mb, status, date, uploaded)
                    SELECT post, account, title, COALESCE({quality_expr}, ''),
                           size_mb, status, date, COALESCE({uploaded_expr}, 'no')
                    FROM downloads"""
            )
            conn.execute("DROP TABLE downloads")
            conn.execute("ALTER TABLE downloads_migrate RENAME TO downloads")
            conn.commit()
        except Exception:
            conn.rollback()
            raise

    # -- queries -----------------------------------------------------------
    def is_done(self, post: str, account: str, quality: str | None = None) -> bool:
        with self._lock:
            assert self._conn is not None
            if quality is None:
                row = self._conn.execute(
                    "SELECT 1 FROM downloads WHERE post=? AND account=? AND status='OK' LIMIT 1",
                    (post, account),
                ).fetchone()
            else:
                row = self._conn.execute(
                    "SELECT 1 FROM downloads WHERE post=? AND account=? AND quality=? AND status='OK' LIMIT 1",
                    (post, account, str(quality)),
                ).fetchone()
            return row is not None

    def pending_uploads(self) -> list[tuple[str, str, str, str, float]]:
        with self._lock:
            assert self._conn is not None
            return self._conn.execute(
                "SELECT post, account, title, quality, size_mb "
                "FROM downloads WHERE status='OK' AND uploaded='no' "
                "ORDER BY date DESC"
            ).fetchall()

    def mark(
        self,
        post: str,
        account: str,
        title: str,
        quality: str,
        size_mb: float,
        status: str,
    ) -> None:
        with self._lock:
            assert self._conn is not None
            self._conn.execute(
                """INSERT OR REPLACE INTO downloads
                   (post, account, title, quality, size_mb, status, date, uploaded)
                   VALUES (?,?,?,?,?,?,?,
                     COALESCE((SELECT uploaded FROM downloads
                               WHERE post=? AND account=? AND quality=?),'no'))""",
                (str(post), account, title, str(quality), size_mb, status,
                 datetime.now().isoformat(), str(post), account, str(quality)),
            )
            self._conn.commit()

    def mark_uploaded(self, post: str, account: str, quality: str | None = None) -> None:
        with self._lock:
            assert self._conn is not None
            if quality is None:
                self._conn.execute(
                    "UPDATE downloads SET uploaded='yes' WHERE post=? AND account=?",
                    (str(post), account),
                )
            else:
                self._conn.execute(
                    "UPDATE downloads SET uploaded='yes' WHERE post=? AND account=? AND quality=?",
                    (str(post), account, str(quality)),
                )
            self._conn.commit()

    def recent(self, limit: int = 60) -> list[tuple]:
        limit = max(1, min(int(limit), 1000))
        with self._lock:
            assert self._conn is not None
            return self._conn.execute(
                "SELECT date, status, title, quality, size_mb, account, uploaded "
                "FROM downloads ORDER BY date DESC LIMIT ?",
                (limit,),
            ).fetchall()

    def stats(self) -> tuple[int, int, int, float]:
        with self._lock:
            assert self._conn is not None
            return self._conn.execute(
                "SELECT COUNT(*),"
                " COALESCE(SUM(CASE WHEN status='OK'   THEN 1 ELSE 0 END), 0),"
                " COALESCE(SUM(CASE WHEN status='FAIL' THEN 1 ELSE 0 END), 0),"
                " COALESCE(SUM(size_mb), 0)"
                " FROM downloads"
            ).fetchone()

    def close(self) -> None:
        with self._lock:
            conn, self._conn = self._conn, None
            if conn is not None:
                try:
                    conn.close()
                except Exception:
                    pass

    def __enter__(self) -> History:
        return self

    def __exit__(self, exc_type, exc, tb) -> None:
        self.close()
