"""Persistence for unfinished queue jobs and user application settings."""

from __future__ import annotations

from dataclasses import asdict
import json

from app.models import AppSettings, DownloadJob, DownloadRequest, JobStatus
from app.storage.database import Database


class QueueRepository:
    """Stores pending/paused queue items and persistent app settings."""

    def __init__(self, db: Database) -> None:
        self.db = db

    def save_job(self, job: DownloadJob) -> None:
        req_dict = asdict(job.request)
        if req_dict.get("http_headers"):
            req_dict["http_headers"] = {
                k: v for k, v in req_dict["http_headers"].items() if k.lower() != "cookie"
            }
        payload = {
            "id": job.id,
            "video_id": job.video_id,
            "title": job.title,
            "channel": job.channel,
            "duration_sec": job.duration_sec,
            "thumbnail_path": job.thumbnail_path,
            "status": job.status.value,
            "progress": job.progress,
            "downloaded_bytes": job.downloaded_bytes,
            "total_bytes": job.total_bytes,
            "status_text": job.status_text,
            "priority": job.priority,
            "created_at": job.created_at,
            "request": req_dict,
        }
        with self.db.transaction() as conn:
            conn.execute(
                """
                INSERT INTO queue_jobs (id, payload_json, priority, created_at)
                VALUES (?, ?, ?, ?)
                ON CONFLICT(id) DO UPDATE SET
                    payload_json=excluded.payload_json,
                    priority=excluded.priority
                """,
                (job.id, json.dumps(payload, ensure_ascii=False), job.priority, job.created_at),
            )

    def delete_job(self, job_id: str) -> None:
        with self.db.transaction() as conn:
            conn.execute("DELETE FROM queue_jobs WHERE id = ?", (job_id,))

    def load_restorable_jobs(self) -> list[DownloadJob]:
        """Restore unfinished jobs from previous sessions in PAUSED state."""
        with self.db.transaction() as conn:
            rows = conn.execute(
                "SELECT payload_json FROM queue_jobs ORDER BY priority DESC, created_at ASC"
            ).fetchall()

        jobs: list[DownloadJob] = []
        for row in rows:
            data = json.loads(row["payload_json"])
            req = DownloadRequest(**data["request"])
            jobs.append(
                DownloadJob(
                    id=data["id"],
                    request=req,
                    video_id=data.get("video_id", ""),
                    title=data.get("title", req.url),
                    channel=data.get("channel", ""),
                    duration_sec=data.get("duration_sec"),
                    thumbnail_path=data.get("thumbnail_path"),
                    status=JobStatus.PAUSED,
                    progress=float(data.get("progress", 0.0)),
                    downloaded_bytes=int(data.get("downloaded_bytes", 0)),
                    total_bytes=data.get("total_bytes"),
                    status_text="Pausado (sesión anterior)",
                    priority=int(data.get("priority", 0)),
                    created_at=data.get("created_at", ""),
                )
            )
        return jobs

    def load_settings(self) -> AppSettings:
        with self.db.transaction() as conn:
            row = conn.execute("SELECT value_json FROM settings WHERE key = 'app_settings'").fetchone()
        if not row:
            return AppSettings()
        raw = json.loads(row["value_json"])
        valid_fields = {k: v for k, v in raw.items() if k in AppSettings.__dataclass_fields__}
        return AppSettings(**valid_fields)

    def save_settings(self, settings: AppSettings) -> None:
        with self.db.transaction() as conn:
            conn.execute(
                """
                INSERT INTO settings (key, value_json)
                VALUES ('app_settings', ?)
                ON CONFLICT(key) DO UPDATE SET value_json=excluded.value_json
                """,
                (json.dumps(asdict(settings), ensure_ascii=False),),
            )

