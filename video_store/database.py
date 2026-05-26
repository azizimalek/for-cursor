from __future__ import annotations

import sqlite3
import threading
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Iterable


@dataclass(frozen=True)
class VideoRecord:
    id: str
    original_filename: str
    stored_filename: str
    content_type: str
    size_bytes: int
    uploaded_at: int
    expires_at: int | None

    @property
    def is_expired(self) -> bool:
        return self.expires_at is not None and self.expires_at <= int(time.time())


class MetadataStore:
    def __init__(self, database_path: Path):
        self.database_path = database_path
        self._lock = threading.RLock()

    def initialize(self) -> None:
        self.database_path.parent.mkdir(parents=True, exist_ok=True)
        with self._connect() as connection:
            connection.execute(
                """
                CREATE TABLE IF NOT EXISTS videos (
                    id TEXT PRIMARY KEY,
                    original_filename TEXT NOT NULL,
                    stored_filename TEXT NOT NULL UNIQUE,
                    content_type TEXT NOT NULL,
                    size_bytes INTEGER NOT NULL CHECK(size_bytes >= 0),
                    uploaded_at INTEGER NOT NULL,
                    expires_at INTEGER
                )
                """
            )
            connection.execute(
                "CREATE INDEX IF NOT EXISTS idx_videos_uploaded_at ON videos(uploaded_at)"
            )
            connection.execute(
                "CREATE INDEX IF NOT EXISTS idx_videos_expires_at ON videos(expires_at)"
            )

    def create(self, record: VideoRecord) -> None:
        with self._lock, self._connect() as connection:
            connection.execute(
                """
                INSERT INTO videos (
                    id,
                    original_filename,
                    stored_filename,
                    content_type,
                    size_bytes,
                    uploaded_at,
                    expires_at
                )
                VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    record.id,
                    record.original_filename,
                    record.stored_filename,
                    record.content_type,
                    record.size_bytes,
                    record.uploaded_at,
                    record.expires_at,
                ),
            )

    def get(self, video_id: str) -> VideoRecord | None:
        with self._lock, self._connect() as connection:
            row = connection.execute(
                """
                SELECT id, original_filename, stored_filename, content_type, size_bytes, uploaded_at, expires_at
                FROM videos
                WHERE id = ?
                """,
                (video_id,),
            ).fetchone()
        return _row_to_record(row) if row else None

    def list(self, limit: int = 100, offset: int = 0) -> list[VideoRecord]:
        with self._lock, self._connect() as connection:
            rows = connection.execute(
                """
                SELECT id, original_filename, stored_filename, content_type, size_bytes, uploaded_at, expires_at
                FROM videos
                ORDER BY uploaded_at DESC
                LIMIT ? OFFSET ?
                """,
                (limit, offset),
            ).fetchall()
        return [_row_to_record(row) for row in rows]

    def expired(self, now: int) -> list[VideoRecord]:
        with self._lock, self._connect() as connection:
            rows = connection.execute(
                """
                SELECT id, original_filename, stored_filename, content_type, size_bytes, uploaded_at, expires_at
                FROM videos
                WHERE expires_at IS NOT NULL AND expires_at <= ?
                ORDER BY uploaded_at ASC
                """,
                (now,),
            ).fetchall()
        return [_row_to_record(row) for row in rows]

    def oldest_first(self) -> list[VideoRecord]:
        with self._lock, self._connect() as connection:
            rows = connection.execute(
                """
                SELECT id, original_filename, stored_filename, content_type, size_bytes, uploaded_at, expires_at
                FROM videos
                ORDER BY uploaded_at ASC
                """
            ).fetchall()
        return [_row_to_record(row) for row in rows]

    def delete(self, video_id: str) -> None:
        with self._lock, self._connect() as connection:
            connection.execute("DELETE FROM videos WHERE id = ?", (video_id,))

    def delete_many(self, video_ids: Iterable[str]) -> None:
        ids = list(video_ids)
        if not ids:
            return
        with self._lock, self._connect() as connection:
            connection.executemany("DELETE FROM videos WHERE id = ?", [(video_id,) for video_id in ids])

    def total_size(self) -> int:
        with self._lock, self._connect() as connection:
            value = connection.execute("SELECT COALESCE(SUM(size_bytes), 0) FROM videos").fetchone()[0]
        return int(value)

    def _connect(self) -> sqlite3.Connection:
        connection = sqlite3.connect(self.database_path, timeout=30)
        connection.row_factory = sqlite3.Row
        connection.execute("PRAGMA journal_mode=WAL")
        connection.execute("PRAGMA foreign_keys=ON")
        return connection


def _row_to_record(row: sqlite3.Row) -> VideoRecord:
    return VideoRecord(
        id=row["id"],
        original_filename=row["original_filename"],
        stored_filename=row["stored_filename"],
        content_type=row["content_type"],
        size_bytes=int(row["size_bytes"]),
        uploaded_at=int(row["uploaded_at"]),
        expires_at=int(row["expires_at"]) if row["expires_at"] is not None else None,
    )
