"""SQLite repositories for verified media_files and non-secret app settings."""

from __future__ import annotations

import json
from typing import Any

from khdiamon.core.models import (
    FileVerificationStatus,
    MediaFile,
    new_id,
    utc_now,
)
from khdiamon.storage.database import Database


def _row_to_media_file(row) -> MediaFile:
    return MediaFile(
        id=str(row["id"]),
        media_item_id=str(row["media_item_id"]),
        episode_id=row["episode_id"],
        job_id=row["job_id"],
        file_path=str(row["file_path"]),
        file_size_bytes=int(row["file_size_bytes"] or 0),
        quality=row["quality"],
        container=row["container"],
        video_codec=row["video_codec"],
        audio_codec=row["audio_codec"],
        width=row["width"],
        height=row["height"],
        duration_seconds=row["duration_seconds"],
        sha256=row["sha256"],
        verification_status=FileVerificationStatus(row["verification_status"]),
        verified_at=row["verified_at"],
        created_at=str(row["created_at"]),
        updated_at=str(row["updated_at"]),
    )


class MediaFileRepository:
    def __init__(self, db: Database):
        self.db = db

    def upsert(self, mf: MediaFile) -> MediaFile:
        now = utc_now()
        with self.db.transaction() as conn:
            existing = conn.execute(
                "SELECT id FROM media_files WHERE file_path = ? OR id = ? LIMIT 1",
                (mf.file_path, mf.id),
            ).fetchone()
            if existing is not None:
                fid = str(existing["id"])
                conn.execute(
                    """
                    UPDATE media_files SET
                        media_item_id = ?,
                        episode_id = ?,
                        job_id = COALESCE(?, job_id),
                        file_size_bytes = ?,
                        quality = COALESCE(?, quality),
                        container = COALESCE(?, container),
                        video_codec = COALESCE(?, video_codec),
                        audio_codec = COALESCE(?, audio_codec),
                        width = COALESCE(?, width),
                        height = COALESCE(?, height),
                        duration_seconds = COALESCE(?, duration_seconds),
                        sha256 = COALESCE(?, sha256),
                        verification_status = ?,
                        verified_at = COALESCE(?, verified_at),
                        updated_at = ?
                    WHERE id = ?
                    """,
                    (
                        mf.media_item_id,
                        mf.episode_id,
                        mf.job_id,
                        int(mf.file_size_bytes),
                        mf.quality,
                        mf.container,
                        mf.video_codec,
                        mf.audio_codec,
                        mf.width,
                        mf.height,
                        mf.duration_seconds,
                        mf.sha256,
                        mf.verification_status.value,
                        mf.verified_at,
                        now,
                        fid,
                    ),
                )
            else:
                fid = mf.id or new_id()
                conn.execute(
                    """
                    INSERT INTO media_files (
                        id, media_item_id, episode_id, job_id, file_path, file_size_bytes,
                        quality, container, video_codec, audio_codec, width, height,
                        duration_seconds, sha256, verification_status, verified_at,
                        created_at, updated_at
                    ) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
                    """,
                    (
                        fid,
                        mf.media_item_id,
                        mf.episode_id,
                        mf.job_id,
                        mf.file_path,
                        int(mf.file_size_bytes),
                        mf.quality,
                        mf.container,
                        mf.video_codec,
                        mf.audio_codec,
                        mf.width,
                        mf.height,
                        mf.duration_seconds,
                        mf.sha256,
                        mf.verification_status.value,
                        mf.verified_at,
                        mf.created_at or now,
                        now,
                    ),
                )
            row = conn.execute("SELECT * FROM media_files WHERE id = ?", (fid,)).fetchone()
            return _row_to_media_file(row)

    def get(self, file_id: str) -> MediaFile | None:
        row = self.db.fetchone(
            "SELECT * FROM media_files WHERE id = ? OR file_path = ? LIMIT 1",
            (file_id, file_id),
        )
        return _row_to_media_file(row) if row else None

    def find_verified(
        self,
        media_item_id: str,
        *,
        episode_id: str | None = None,
        quality: str | None = None,
    ) -> MediaFile | None:
        clauses = ["media_item_id = ?", "verification_status = 'verified'"]
        params: list[object] = [media_item_id]
        if episode_id is None:
            clauses.append("episode_id IS NULL")
        else:
            clauses.append("episode_id = ?")
            params.append(episode_id)
        if quality:
            clauses.append("quality = ?")
            params.append(quality)
        row = self.db.fetchone(
            f"SELECT * FROM media_files WHERE {' AND '.join(clauses)} ORDER BY verified_at DESC LIMIT 1",
            params,
        )
        return _row_to_media_file(row) if row else None

    def list_files(
        self,
        *,
        media_item_id: str | None = None,
        status: FileVerificationStatus | None = None,
        limit: int = 500,
    ) -> list[MediaFile]:
        clauses: list[str] = []
        params: list[object] = []
        if media_item_id:
            clauses.append("media_item_id = ?")
            params.append(media_item_id)
        if status is not None:
            clauses.append("verification_status = ?")
            params.append(status.value)
        where = (" WHERE " + " AND ".join(clauses)) if clauses else ""
        params.append(max(1, min(int(limit), 2000)))
        rows = self.db.fetchall(
            f"SELECT * FROM media_files{where} ORDER BY updated_at DESC LIMIT ?",
            params,
        )
        return [_row_to_media_file(r) for r in rows]

    def update_status(
        self, file_id: str, status: FileVerificationStatus
    ) -> MediaFile | None:
        now = utc_now()
        with self.db.transaction() as conn:
            cur = conn.execute(
                "UPDATE media_files SET verification_status = ?, updated_at = ? WHERE id = ?",
                (status.value, now, file_id),
            )
            if cur.rowcount == 0:
                return None
            row = conn.execute("SELECT * FROM media_files WHERE id = ?", (file_id,)).fetchone()
            return _row_to_media_file(row)


_BLOCKED_SETTING_TOKENS = ("password", "passwd", "secret", "cookie", "token", "api_key", "private_key")


class SettingsRepository:
    """Non-secret application settings repository."""

    def __init__(self, db: Database):
        self.db = db

    def set(self, key: str, value: Any) -> None:
        clean_key = (key or "").strip()
        if not clean_key:
            raise ValueError("setting key cannot be empty")
        lowered = clean_key.casefold()
        if any(tok in lowered for tok in _BLOCKED_SETTING_TOKENS):
            raise ValueError(f"secret-like setting key is prohibited in SQLite: {clean_key}")
        payload = json.dumps(value, ensure_ascii=False)
        with self.db.transaction() as conn:
            conn.execute(
                """
                INSERT INTO settings (key, value_json, updated_at)
                VALUES (?, ?, ?)
                ON CONFLICT(key) DO UPDATE SET
                    value_json = excluded.value_json,
                    updated_at = excluded.updated_at
                """,
                (clean_key, payload, utc_now()),
            )

    def get(self, key: str, default: Any = None) -> Any:
        row = self.db.fetchone("SELECT value_json FROM settings WHERE key = ?", (key,))
        if row is None:
            return default
        return json.loads(row["value_json"])

    def all(self) -> dict[str, Any]:
        rows = self.db.fetchall("SELECT key, value_json FROM settings ORDER BY key ASC")
        return {str(r["key"]): json.loads(r["value_json"]) for r in rows}

    def delete(self, key: str) -> bool:
        with self.db.transaction() as conn:
            cur = conn.execute("DELETE FROM settings WHERE key = ?", (key,))
            return cur.rowcount > 0
