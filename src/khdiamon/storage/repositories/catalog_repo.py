"""SQLite repository for catalog_scans checkpoints and scan outcomes."""

from __future__ import annotations

from khdiamon.core.models import CatalogScan, ScanStatus, new_id, utc_now
from khdiamon.security import safe_error_text
from khdiamon.storage.database import Database


def _row_to_scan(row) -> CatalogScan:
    return CatalogScan(
        id=str(row["id"]),
        provider=str(row["provider"]),
        scan_scope=str(row["scan_scope"]),
        account_id=row["account_id"],
        status=ScanStatus(row["status"]),
        started_at=str(row["started_at"]),
        finished_at=row["finished_at"],
        current_page=int(row["current_page"] or 0),
        total_pages=row["total_pages"],
        next_cursor_url=row["next_cursor_url"],
        items_discovered=int(row["items_discovered"] or 0),
        items_new=int(row["items_new"] or 0),
        items_updated=int(row["items_updated"] or 0),
        error_summary=row["error_summary"],
    )


class CatalogScanRepository:
    def __init__(self, db: Database):
        self.db = db

    def create(self, scan: CatalogScan) -> CatalogScan:
        sid = scan.id or new_id()
        started = scan.started_at or utc_now()
        with self.db.transaction() as conn:
            conn.execute(
                """
                INSERT INTO catalog_scans (
                    id, provider, scan_scope, account_id, status, started_at,
                    finished_at, current_page, total_pages, next_cursor_url,
                    items_discovered, items_new, items_updated, error_summary
                ) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)
                """,
                (
                    sid,
                    scan.provider,
                    scan.scan_scope,
                    scan.account_id,
                    scan.status.value,
                    started,
                    scan.finished_at,
                    scan.current_page,
                    scan.total_pages,
                    scan.next_cursor_url,
                    scan.items_discovered,
                    scan.items_new,
                    scan.items_updated,
                    safe_error_text(scan.error_summary, 300) if scan.error_summary else None,
                ),
            )
            row = conn.execute("SELECT * FROM catalog_scans WHERE id = ?", (sid,)).fetchone()
            return _row_to_scan(row)

    def update_checkpoint(
        self,
        scan_id: str,
        *,
        current_page: int,
        total_pages: int | None,
        next_cursor_url: str | None,
        items_discovered: int,
        items_new: int,
        items_updated: int,
    ) -> CatalogScan:
        with self.db.transaction() as conn:
            conn.execute(
                """
                UPDATE catalog_scans SET
                    current_page = ?,
                    total_pages = COALESCE(?, total_pages),
                    next_cursor_url = ?,
                    items_discovered = ?,
                    items_new = ?,
                    items_updated = ?
                WHERE id = ?
                """,
                (
                    current_page,
                    total_pages,
                    next_cursor_url,
                    items_discovered,
                    items_new,
                    items_updated,
                    scan_id,
                ),
            )
            row = conn.execute(
                "SELECT * FROM catalog_scans WHERE id = ?", (scan_id,)
            ).fetchone()
            if row is None:
                raise KeyError(f"catalog scan not found: {scan_id}")
            return _row_to_scan(row)

    def finish(
        self,
        scan_id: str,
        status: ScanStatus,
        *,
        error_summary: str | None = None,
    ) -> CatalogScan:
        clean_err = safe_error_text(error_summary, 300) if error_summary else None
        with self.db.transaction() as conn:
            conn.execute(
                """
                UPDATE catalog_scans SET
                    status = ?,
                    finished_at = ?,
                    error_summary = COALESCE(?, error_summary)
                WHERE id = ?
                """,
                (status.value, utc_now(), clean_err, scan_id),
            )
            row = conn.execute(
                "SELECT * FROM catalog_scans WHERE id = ?", (scan_id,)
            ).fetchone()
            if row is None:
                raise KeyError(f"catalog scan not found: {scan_id}")
            return _row_to_scan(row)

    def get(self, scan_id: str) -> CatalogScan | None:
        row = self.db.fetchone("SELECT * FROM catalog_scans WHERE id = ?", (scan_id,))
        return _row_to_scan(row) if row else None

    def latest(self, scan_scope: str | None = None) -> CatalogScan | None:
        if scan_scope:
            row = self.db.fetchone(
                "SELECT * FROM catalog_scans WHERE scan_scope = ? ORDER BY started_at DESC LIMIT 1",
                (scan_scope,),
            )
        else:
            row = self.db.fetchone(
                "SELECT * FROM catalog_scans ORDER BY started_at DESC LIMIT 1"
            )
        return _row_to_scan(row) if row else None

    def list_recent(self, limit: int = 20) -> list[CatalogScan]:
        rows = self.db.fetchall(
            "SELECT * FROM catalog_scans ORDER BY started_at DESC LIMIT ?",
            (max(1, min(int(limit), 200)),),
        )
        return [_row_to_scan(r) for r in rows]
