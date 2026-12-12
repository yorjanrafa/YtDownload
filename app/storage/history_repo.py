"""Repository for download history CRUD, search, filtering, and summary stats."""

from __future__ import annotations

import sqlite3
from typing import Optional

from app.models import HistoryEntry
from app.storage.database import Database


def _row_to_entry(row: sqlite3.Row) -> HistoryEntry:
    return HistoryEntry(
        id=row["id"],
        video_id=row["video_id"],
        url=row["url"],
        title=row["title"],
        channel=row["channel"],
        duration_sec=row["duration_sec"],
        media_type=row["media_type"],
        output_format=row["output_format"],
        quality=row["quality"],
        segments_used=row["segments_used"],
        file_path=row["file_path"],
        file_size_bytes=row["file_size_bytes"],
        thumbnail_path=row["thumbnail_path"],
        status=row["status"],
        error_message=row["error_message"],
        created_at=row["created_at"],
        completed_at=row["completed_at"],
    )


class HistoryRepository:
    """SQLite-backed persistence for completed, cancelled, and failed downloads."""

    def __init__(self, db: Database) -> None:
        self.db = db

    def upsert(self, entry: HistoryEntry) -> None:
        with self.db.transaction() as conn:
            conn.execute(
                """
                INSERT INTO history (
                    id, video_id, url, title, channel, duration_sec,
                    media_type, output_format, quality, segments_used,
                    file_path, file_size_bytes, thumbnail_path,
                    status, error_message, created_at, completed_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(id) DO UPDATE SET
                    video_id=excluded.video_id,
                    title=excluded.title,
                    channel=excluded.channel,
                    duration_sec=excluded.duration_sec,
                    file_path=excluded.file_path,
                    file_size_bytes=excluded.file_size_bytes,
                    thumbnail_path=excluded.thumbnail_path,
                    status=excluded.status,
                    error_message=excluded.error_message,
                    completed_at=excluded.completed_at
                """,
                (
                    entry.id,
                    entry.video_id,
                    entry.url,
                    entry.title,
                    entry.channel,
                    entry.duration_sec,
                    entry.media_type,
                    entry.output_format,
                    entry.quality,
                    entry.segments_used,
                    entry.file_path,
                    entry.file_size_bytes,
                    entry.thumbnail_path,
                    entry.status,
                    entry.error_message,
                    entry.created_at,
                    entry.completed_at,
                ),
            )

    def list_entries(
        self,
        search: str = "",
        category: str = "all",
        limit: int = 100,
        offset: int = 0,
    ) -> list[HistoryEntry]:
        clauses: list[str] = []
        params: list[object] = []

        cleaned = (search or "").strip()
        if cleaned:
            like = f"%{cleaned}%"
            clauses.append("(title LIKE ? OR channel LIKE ? OR url LIKE ?)")
            params.extend([like, like, like])

        if category == "video":
            clauses.append("media_type = 'video' AND status = 'completed'")
        elif category == "audio":
            clauses.append("media_type = 'audio' AND status = 'completed'")
        elif category == "error":
            clauses.append("status IN ('error', 'cancelled')")

        where_sql = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        sql = f"""
            SELECT * FROM history
            {where_sql}
            ORDER BY COALESCE(completed_at, created_at) DESC
            LIMIT ? OFFSET ?
        """
        params.extend([limit, offset])

        with self.db.transaction() as conn:
            rows = conn.execute(sql, params).fetchall()
        return [_row_to_entry(r) for r in rows]

    def get(self, entry_id: str) -> Optional[HistoryEntry]:
        with self.db.transaction() as conn:
            row = conn.execute("SELECT * FROM history WHERE id = ?", (entry_id,)).fetchone()
        return _row_to_entry(row) if row else None

    def delete(self, entry_id: str) -> bool:
        with self.db.transaction() as conn:
            cur = conn.execute("DELETE FROM history WHERE id = ?", (entry_id,))
            return cur.rowcount > 0

    def clear_all(self) -> int:
        with self.db.transaction() as conn:
            cur = conn.execute("DELETE FROM history")
            return cur.rowcount

    def get_stats(self) -> dict[str, int]:
        with self.db.transaction() as conn:
            row = conn.execute(
                """
                SELECT
                    COUNT(*) AS total,
                    SUM(CASE WHEN status = 'completed' THEN 1 ELSE 0 END) AS completed,
                    SUM(CASE WHEN status = 'error' THEN 1 ELSE 0 END) AS errors,
                    COALESCE(SUM(CASE WHEN status = 'completed' THEN file_size_bytes ELSE 0 END), 0) AS total_bytes
                FROM history
                """
            ).fetchone()
        return {
            "total": int(row["total"] or 0),
            "completed": int(row["completed"] or 0),
            "errors": int(row["errors"] or 0),
            "total_bytes": int(row["total_bytes"] or 0),
        }

