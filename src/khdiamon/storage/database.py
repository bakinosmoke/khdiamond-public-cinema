"""Thread-safe SQLite database manager with transactions, FKs, and online backup."""

from __future__ import annotations

import contextlib
import logging
import os
import sqlite3
import tempfile
import threading
from collections.abc import Iterator, Sequence
from pathlib import Path
from typing import Any

from khdiamon.security import secure_permissions

logger = logging.getLogger("khdiamon.storage.database")


class DatabaseError(RuntimeError):
    """Raised on database integrity, migration, or transaction errors."""


class Database:
    """SQLite database connection wrapper enforcing FKs, WAL, and atomic transactions.

    All schema operations and repository queries share one guarded connection
    with re-entrant lock support and explicit nested savepoint transactions.
    """

    def __init__(self, path: Path | str):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        secure_permissions(self.path.parent, 0o700)
        self._lock = threading.RLock()
        self._tx_depth = 0
        self._conn: sqlite3.Connection | None = sqlite3.connect(
            str(self.path),
            check_same_thread=False,
            timeout=10.0,
            isolation_level=None,  # explicit transaction control
        )
        self._conn.row_factory = sqlite3.Row
        self._configure_pragmas()
        secure_permissions(self.path, 0o600)

    def _configure_pragmas(self) -> None:
        conn = self._require_conn()
        conn.execute("PRAGMA foreign_keys = ON")
        conn.execute("PRAGMA busy_timeout = 5000")
        try:
            conn.execute("PRAGMA journal_mode = WAL")
        except sqlite3.DatabaseError:
            logger.debug("WAL journal mode unavailable for %s", self.path.name)
        conn.execute("PRAGMA synchronous = NORMAL")

    def _require_conn(self) -> sqlite3.Connection:
        if self._conn is None:
            raise DatabaseError("database connection is closed")
        return self._conn

    @contextlib.contextmanager
    def transaction(self) -> Iterator[sqlite3.Connection]:
        """Execute a block atomically. Supports nested savepoints and full rollback."""
        with self._lock:
            conn = self._require_conn()
            depth = self._tx_depth
            sp_name = f"sp_{depth}"
            if depth == 0:
                conn.execute("BEGIN IMMEDIATE")
            else:
                conn.execute(f"SAVEPOINT {sp_name}")
            self._tx_depth += 1
            try:
                yield conn
            except BaseException:
                self._tx_depth -= 1
                try:
                    if depth == 0:
                        if conn.in_transaction:
                            conn.execute("ROLLBACK")
                    else:
                        conn.execute(f"ROLLBACK TO SAVEPOINT {sp_name}")
                        conn.execute(f"RELEASE SAVEPOINT {sp_name}")
                except sqlite3.Error:
                    logger.debug("rollback failed", exc_info=True)
                raise
            else:
                self._tx_depth -= 1
                if depth == 0:
                    conn.execute("COMMIT")
                else:
                    conn.execute(f"RELEASE SAVEPOINT {sp_name}")

    def execute(
        self, sql: str, params: Sequence[Any] | dict[str, Any] = ()
    ) -> sqlite3.Cursor:
        with self._lock:
            conn = self._require_conn()
            return conn.execute(sql, params)

    def fetchone(
        self, sql: str, params: Sequence[Any] | dict[str, Any] = ()
    ) -> sqlite3.Row | None:
        with self._lock:
            return self.execute(sql, params).fetchone()

    def fetchall(
        self, sql: str, params: Sequence[Any] | dict[str, Any] = ()
    ) -> list[sqlite3.Row]:
        with self._lock:
            return self.execute(sql, params).fetchall()

    def table_names(self) -> list[str]:
        rows = self.fetchall(
            "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%' ORDER BY name"
        )
        return [str(r["name"]) for r in rows]

    def table_columns(self, table: str) -> list[str]:
        if table not in self.table_names():
            return []
        rows = self.fetchall(f'PRAGMA table_info("{table}")')
        return [str(r["name"]) for r in rows]

    def integrity_check(self) -> bool:
        row = self.fetchone("PRAGMA integrity_check")
        return bool(row and str(row[0]).lower() == "ok")

    def backup_to(self, destination: Path | str) -> Path:
        """Create a consistent online backup and atomically promote it to destination."""
        dest = Path(destination)
        dest.parent.mkdir(parents=True, exist_ok=True)
        fd, raw_tmp = tempfile.mkstemp(
            prefix=f".{dest.name}.", suffix=".tmp", dir=str(dest.parent)
        )
        os.close(fd)
        tmp_path = Path(raw_tmp)
        try:
            with self._lock:
                src = self._require_conn()
                dst_conn = sqlite3.connect(str(tmp_path))
                try:
                    src.backup(dst_conn)
                    dst_conn.commit()
                finally:
                    dst_conn.close()
            os.replace(tmp_path, dest)
            secure_permissions(dest, 0o600)
            return dest
        except Exception:
            try:
                tmp_path.unlink(missing_ok=True)
            except OSError:
                pass
            raise

    def close(self) -> None:
        with self._lock:
            conn, self._conn = self._conn, None
            if conn is not None:
                try:
                    conn.close()
                except Exception:
                    pass

    def __enter__(self) -> Database:
        return self

    def __exit__(self, exc_type, exc, tb) -> None:
        self.close()
