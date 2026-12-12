"""Tests for concurrent QueueManager lifecycle: concurrency, pause/resume, cancel, retry, priority, and history."""

from pathlib import Path
import threading
import time

from yt_dlp.utils import DownloadCancelled

from app.engine.queue_manager import QueueManager
from app.models import DownloadRequest, JobStatus, PlaylistItem
from app.storage.database import Database
from app.storage.history_repo import HistoryRepository
from app.storage.queue_repo import QueueRepository


def test_concurrency_limit_and_history_recording(tmp_path: Path):
    db = Database(tmp_path / "qm.db")
    hrepo = HistoryRepository(db)
    qrepo = QueueRepository(db)

    active_now = 0
    max_seen = 0
    lock = threading.Lock()

    def fake_runner(job, ctrl, on_progress, on_postprocess):
        nonlocal active_now, max_seen
        with lock:
            active_now += 1
            max_seen = max(max_seen, active_now)
        try:
            on_progress({"status": "downloading", "downloaded_bytes": 500, "total_bytes": 1000, "speed": 5000})
            time.sleep(0.08)
            out = tmp_path / f"{job.id}.mp4"
            out.write_bytes(b"video-data")
            return str(out), 10, f"Title {job.id[:4]}"
        finally:
            with lock:
                active_now -= 1

    qm = QueueManager(hrepo, qrepo, max_concurrent=2, desktop_notifications=False, runner=fake_runner)
    for i in range(5):
        qm.enqueue(DownloadRequest(url=f"https://example.com/{i}", output_dir=str(tmp_path)))

    deadline = time.time() + 5
    while time.time() < deadline:
        if all(j.status == JobStatus.COMPLETED for j in qm.list_jobs()):
            break
        time.sleep(0.02)

    assert max_seen == 2
    assert all(j.status == JobStatus.COMPLETED for j in qm.list_jobs())
    assert len(hrepo.list_entries()) == 5
    db.close()


def test_pause_resume_cancel_and_retry(tmp_path: Path):
    db = Database(tmp_path / "qm2.db")
    hrepo = HistoryRepository(db)
    qrepo = QueueRepository(db)

    started = threading.Event()
    fail_once = {"flag": True}

    def fake_runner(job, ctrl, on_progress, on_postprocess):
        started.set()
        for step in range(1, 6):
            if ctrl.abort_event.is_set():
                raise DownloadCancelled("aborted")
            on_progress({"status": "downloading", "downloaded_bytes": step * 100, "total_bytes": 500, "speed": 1000})
            time.sleep(0.04)
        if fail_once["flag"]:
            fail_once["flag"] = False
            raise RuntimeError("transient error")
        out = tmp_path / "done.mp4"
        out.write_bytes(b"ok")
        return str(out), 2, "Done"

    qm = QueueManager(hrepo, qrepo, max_concurrent=1, desktop_notifications=False, runner=fake_runner)
    j1 = qm.enqueue(DownloadRequest(url="https://example.com/1", output_dir=str(tmp_path)))
    assert started.wait(timeout=2)

    # Pause running job -> wait for PAUSED
    qm.pause_job(j1.id)
    deadline = time.time() + 3
    while time.time() < deadline and j1.status != JobStatus.PAUSED:
        time.sleep(0.02)
    assert j1.status == JobStatus.PAUSED

    # Resume -> fails first time -> ERROR
    qm.resume_job(j1.id)
    deadline = time.time() + 3
    while time.time() < deadline and j1.status != JobStatus.ERROR:
        time.sleep(0.02)
    assert j1.status == JobStatus.ERROR

    # Retry -> succeeds -> COMPLETED
    qm.retry_job(j1.id)
    deadline = time.time() + 3
    while time.time() < deadline and j1.status != JobStatus.COMPLETED:
        time.sleep(0.02)
    assert j1.status == JobStatus.COMPLETED

    # Enqueue playlist batch and cancel while active
    items = [PlaylistItem(video_id="a", url="https://example.com/a", title="A")]
    j2 = qm.enqueue_playlist(items, DownloadRequest(url="https://example.com/pl", output_dir=str(tmp_path)))[0]
    qm.cancel_job(j2.id)
    deadline = time.time() + 3
    while time.time() < deadline and j2.status != JobStatus.CANCELLED:
        time.sleep(0.02)
    assert j2.status == JobStatus.CANCELLED

    # Verify pause_all + persistence across restart
    j3 = qm.enqueue(DownloadRequest(url="https://example.com/3", output_dir=str(tmp_path)))
    qm.pause_all()
    deadline = time.time() + 3
    while time.time() < deadline and j3.status != JobStatus.PAUSED:
        time.sleep(0.02)
    assert j3.status == JobStatus.PAUSED

    qm2 = QueueManager(hrepo, qrepo, max_concurrent=1, desktop_notifications=False, runner=fake_runner)
    restored = qm2.list_jobs()
    assert len(restored) == 1 and restored[0].id == j3.id and restored[0].status == JobStatus.PAUSED
    db.close()


def test_dual_stream_progress_is_monotonic(tmp_path: Path):
    db = Database(tmp_path / "dual.db")
    seen_progress = []

    def dual_runner(job, ctrl, on_progress, on_postprocess):
        # Video stream (vcodec set, acodec none)
        for dl in (250, 500, 1000):
            on_progress({
                "status": "downloading",
                "downloaded_bytes": dl,
                "total_bytes": 1000,
                "speed": 5000,
                "info_dict": {"vcodec": "avc1", "acodec": "none"},
            })
        on_progress({"status": "finished", "info_dict": {"vcodec": "avc1", "acodec": "none"}})
        # Audio stream (vcodec none, acodec set)
        for dl in (100, 200):
            on_progress({
                "status": "downloading",
                "downloaded_bytes": dl,
                "total_bytes": 200,
                "speed": 2000,
                "info_dict": {"vcodec": "none", "acodec": "mp4a"},
            })
        on_postprocess({"status": "started"})
        out = tmp_path / "merged.mp4"
        out.write_bytes(b"merged")
        return str(out), 6, "Dual Video"

    qm = QueueManager(
        HistoryRepository(db),
        QueueRepository(db),
        max_concurrent=1,
        desktop_notifications=False,
        runner=dual_runner,
    )
    completed_ev = threading.Event()

    def on_ev(ev, j):
        if j:
            seen_progress.append(j.progress)
        if ev == "completed":
            completed_ev.set()

    qm.subscribe(on_ev)
    job = qm.enqueue(DownloadRequest(url="https://example.com/dual", output_dir=str(tmp_path)))

    assert completed_ev.wait(timeout=3)
    assert job.status == JobStatus.COMPLETED
    assert len(seen_progress) >= 5
    # Verify monotonic non-decreasing progress across Video -> Audio -> Merge -> Completed
    assert all(b >= a for a, b in zip(seen_progress, seen_progress[1:]))
    assert seen_progress[-1] == 1.0
    db.close()


def test_generic_hls_preserves_custom_title_over_master_m3u8(tmp_path: Path, monkeypatch):
    from app.engine import queue_manager as qm_mod
    from app.models import DownloadJob

    class FakeYdl:
        def __init__(self, opts, abort_check=None, keep_part_on_abort=None):
            self.params = {"outtmpl": {"default": opts["outtmpl"]}}

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def extract_info(self, url, download=False):
            return {
                "id": "master",
                "title": "master",
                "ext": "mp4",
                "extractor_key": "generic",
                "url": url,
            }

        def prepare_filename(self, info):
            return str(tmp_path / f"{info['title']}.{info.get('ext', 'mp4')}")

        def process_ie_result(self, info, download=True):
            out = Path(self.prepare_filename(info))
            out.write_bytes(b"hls-video-data")
            return info

    monkeypatch.setattr(qm_mod, "SmartYoutubeDL", FakeYdl)
    job = DownloadJob(
        request=DownloadRequest(
            url="https://hv-h.example.com/hls/videos/440831301/master.m3u8",
            output_dir=str(tmp_path),
            is_direct_stream=True,
        ),
        title="Concierto En Vivo 2026",
    )
    ctrl = qm_mod._JobControl(abort_event=threading.Event())
    final_path, size, final_title = QueueManager._default_run_job(
        job,
        ctrl,
        lambda _d: None,
        lambda _d: None,
    )
    assert final_title == "Concierto En Vivo 2026"
    assert final_path == str(tmp_path / "Concierto En Vivo 2026.mp4")
    assert size == len(b"hls-video-data")
    assert Path(final_path).exists()


def test_async_thumbnail_hydration_and_ffmpeg_fallback(tmp_path: Path, monkeypatch):
    import base64
    from io import BytesIO
    import shutil
    import subprocess
    from PIL import Image
    from app.engine import extractor as ex_mod
    from app.models import VideoMetadata

    thumb_dir = tmp_path / "thumbs"
    monkeypatch.setattr(ex_mod, "THUMBNAIL_CACHE_DIR", thumb_dir)

    # 1. Extension data:image/jpeg base64 thumbnail hydrates QueueCard asynchronously
    buf = BytesIO()
    Image.new("RGB", (64, 36), color=(16, 185, 129)).save(buf, format="JPEG")
    data_uri = "data:image/jpeg;base64," + base64.b64encode(buf.getvalue()).decode("ascii")

    db = Database(tmp_path / "thumb_q.db")
    hrepo = HistoryRepository(db)
    qrepo = QueueRepository(db)
    updated_thumb = threading.Event()
    completed_ev = threading.Event()
    gate = threading.Event()

    def slow_runner(job, ctrl, on_progress, on_postprocess):
        gate.wait(timeout=2)
        out = tmp_path / "sample.mp4"
        out.write_bytes(b"fake")
        return str(out), 4, "Video con Data URI"

    qm = QueueManager(hrepo, qrepo, max_concurrent=1, desktop_notifications=False, runner=slow_runner)
    qm.subscribe(lambda ev, j: (
        updated_thumb.set() if (ev == "updated" and j and j.thumbnail_path) else None,
        completed_ev.set() if ev == "completed" else None,
    ))

    meta = VideoMetadata(
        video_id="",
        url="https://example.com/video.mp4",
        title="Video con Data URI",
        thumbnail_url=data_uri,
    )
    job = qm.enqueue(DownloadRequest(url=meta.url, output_dir=str(tmp_path)), metadata=meta)
    assert updated_thumb.wait(timeout=3)
    assert job.thumbnail_path and Path(job.thumbnail_path).is_file()
    gate.set()
    assert completed_ev.wait(timeout=3)

    # 2. Local ffmpeg fallback extracts 1 PNG frame when no web thumbnail arrived
    ffmpeg = shutil.which("ffmpeg")
    assert ffmpeg is not None
    clip = tmp_path / "clip_fallback.mp4"
    subprocess.run(
        [ffmpeg, "-y", "-f", "lavfi", "-i", "color=c=blue:s=320x180:d=1", "-pix_fmt", "yuv420p", str(clip)],
        check=True,
        capture_output=True,
    )

    db2 = Database(tmp_path / "thumb_ff.db")
    hrepo2 = HistoryRepository(db2)
    qrepo2 = QueueRepository(db2)
    done_ff = threading.Event()

    qm2 = QueueManager(
        hrepo2,
        qrepo2,
        max_concurrent=1,
        desktop_notifications=False,
        runner=lambda j, c, op, opp: (str(clip), clip.stat().st_size, "Clip Sin Meta"),
    )
    qm2.subscribe(lambda ev, _j: done_ff.set() if ev == "completed" else None)
    j2 = qm2.enqueue(DownloadRequest(url="https://cdn.example.com/clip.mp4", output_dir=str(tmp_path)))
    assert done_ff.wait(timeout=5)
    assert j2.thumbnail_path and Path(j2.thumbnail_path).is_file()
    entries = hrepo2.list_entries()
    assert len(entries) == 1 and entries[0].thumbnail_path == j2.thumbnail_path

    db.close()
    db2.close()


def test_youtube_tries_cookieless_first_then_retries_with_cookies_if_gated(tmp_path: Path, monkeypatch):
    from app.engine import queue_manager as qm_mod
    from app.models import DownloadJob

    seen_scoped = []

    class FakeYdl:
        def __init__(self, opts, abort_check=None, keep_part_on_abort=None):
            self.params = {"outtmpl": {"default": opts["outtmpl"]}}
            seen_scoped.append(bool(opts.get("_scoped_cookies")))

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def extract_info(self, url, download=False):
            if not seen_scoped[-1]:
                raise RuntimeError("Sign in to confirm your age")
            return {"id": "vid", "title": "Private Clip", "ext": "mp4", "url": url}

        def prepare_filename(self, info):
            return str(tmp_path / f"{info['title']}.{info.get('ext', 'mp4')}")

        def process_ie_result(self, info, download=True):
            Path(self.prepare_filename(info)).write_bytes(b"ok")
            return info

    monkeypatch.setattr(qm_mod, "SmartYoutubeDL", FakeYdl)
    job = DownloadJob(
        request=DownloadRequest(
            url="https://www.youtube.com/watch?v=q2NRzNiQHzw",
            output_dir=str(tmp_path),
            http_headers={"Cookie": "SID=abc", "User-Agent": "Chrome/131"},
        ),
        title="Tus reposts dan vergüenza",
    )
    ctrl = qm_mod._JobControl(abort_event=threading.Event())
    fp, sz, title = QueueManager._default_run_job(job, ctrl, lambda _d: None, lambda _d: None)
    assert seen_scoped == [False, True]
    assert title == "Private Clip"
    assert sz == 2
    assert Path(fp).exists()
