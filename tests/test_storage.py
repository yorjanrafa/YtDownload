"""Tests for SQLite database, history repository, queue persistence, and settings."""

from pathlib import Path

from app.models import AppSettings, DownloadJob, DownloadRequest, HistoryEntry, JobStatus
from app.storage.database import Database
from app.storage.history_repo import HistoryRepository
from app.storage.queue_repo import QueueRepository


def test_history_crud_and_search(tmp_path: Path):
    db = Database(tmp_path / "test.db")
    repo = HistoryRepository(db)

    e1 = HistoryEntry(
        id="1",
        video_id="vid1",
        url="https://youtube.com/watch?v=vid1",
        title="CS2 Highlights Major",
        channel="ESL",
        duration_sec=320,
        media_type="video",
        output_format="mp4",
        quality="1080p",
        segments_used=8,
        file_path="/tmp/cs2.mp4",
        file_size_bytes=1024 * 1024,
        thumbnail_path=None,
        status="completed",
        error_message=None,
        created_at="2026-12-02T10:00:00+00:00",
        completed_at="2026-12-02T10:01:00+00:00",
    )
    e2 = HistoryEntry(
        id="2",
        video_id="vid2",
        url="https://youtube.com/watch?v=vid2",
        title="LoFi Chill Mix",
        channel="ChillBeats",
        duration_sec=1800,
        media_type="audio",
        output_format="mp3",
        quality="Mejor",
        segments_used=4,
        file_path="/tmp/lofi.mp3",
        file_size_bytes=512 * 1024,
        thumbnail_path=None,
        status="completed",
        error_message=None,
        created_at="2026-12-02T11:00:00+00:00",
        completed_at="2026-12-02T11:01:00+00:00",
    )
    e3 = HistoryEntry(
        id="3",
        video_id="vid3",
        url="https://youtube.com/watch?v=vid3",
        title="Broken Link",
        channel="Unknown",
        duration_sec=None,
        media_type="video",
        output_format="mp4",
        quality="720p",
        segments_used=4,
        file_path=None,
        file_size_bytes=None,
        thumbnail_path=None,
        status="error",
        error_message="404",
        created_at="2026-12-02T12:00:00+00:00",
        completed_at="2026-12-02T12:00:05+00:00",
    )

    repo.upsert(e1)
    repo.upsert(e2)
    repo.upsert(e3)

    assert len(repo.list_entries()) == 3
    assert [e.id for e in repo.list_entries(search="Major")] == ["1"]
    assert [e.id for e in repo.list_entries(category="audio")] == ["2"]
    assert [e.id for e in repo.list_entries(category="video")] == ["1"]
    assert [e.id for e in repo.list_entries(category="error")] == ["3"]

    stats = repo.get_stats()
    assert stats["total"] == 3
    assert stats["completed"] == 2
    assert stats["errors"] == 1
    assert stats["total_bytes"] == 1536 * 1024

    assert repo.delete("2") is True
    assert repo.get("2") is None
    assert repo.clear_all() == 2
    db.close()


def test_queue_and_settings_persistence(tmp_path: Path):
    db = Database(tmp_path / "queue.db")
    qrepo = QueueRepository(db)

    settings = AppSettings(
        default_segments=8,
        max_concurrent_downloads=3,
        theme_mode="light",
        default_audio_quality="320",
        minimize_to_tray=False,
        collision_policy="overwrite",
        sponsorblock_remove=True,
    )
    qrepo.save_settings(settings)
    loaded = qrepo.load_settings()
    assert loaded.default_segments == 8
    assert loaded.max_concurrent_downloads == 3
    assert loaded.theme_mode == "light"
    assert loaded.default_audio_quality == "320"
    assert loaded.minimize_to_tray is False
    assert loaded.collision_policy == "overwrite"
    assert loaded.sponsorblock_remove is True

    job = DownloadJob(
        request=DownloadRequest(
            url="https://youtube.com/watch?v=abc",
            segments=8,
            audio_quality="192",
            is_direct_stream=True,
            collision_policy="skip",
            sponsorblock_remove=True,
            http_headers={"Referer": "https://youtube.com/", "Cookie": "SID=secret"},
        ),
        title="Test Video",
        status=JobStatus.DOWNLOADING,
        progress=0.45,
        downloaded_bytes=450,
        total_bytes=1000,
    )
    qrepo.save_job(job)

    restored = qrepo.load_restorable_jobs()
    assert len(restored) == 1
    assert restored[0].id == job.id
    assert restored[0].status == JobStatus.PAUSED
    assert restored[0].progress == 0.45
    assert restored[0].request.audio_quality == "192"
    assert restored[0].request.is_direct_stream is True
    assert restored[0].request.collision_policy == "skip"
    assert restored[0].request.sponsorblock_remove is True
    assert "Cookie" not in restored[0].request.http_headers
    assert restored[0].request.http_headers.get("Referer") == "https://youtube.com/"

    qrepo.delete_job(job.id)
    assert qrepo.load_restorable_jobs() == []
    db.close()

