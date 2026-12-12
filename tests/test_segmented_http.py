"""Tests for parallel multi-segment HTTP Range downloader."""

from functools import partial
import hashlib
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
import re
import threading
import time

import pytest
import yt_dlp
from yt_dlp.utils import DownloadCancelled

from app.engine.segmented_http import SegmentedHttpFD


class _RangeHandler(BaseHTTPRequestHandler):
    payload: bytes = b""
    delay_per_chunk: float = 0.0

    def log_message(self, format, *args):
        return

    def do_GET(self):
        data = self.payload
        total = len(data)
        range_hdr = self.headers.get("Range")
        if range_hdr:
            m = re.match(r"bytes=(\d+)-(\d*)", range_hdr)
            if not m:
                self.send_response(416)
                self.end_headers()
                return
            start = int(m.group(1))
            end = int(m.group(2)) if m.group(2) else total - 1
            end = min(end, total - 1)
            chunk = data[start : end + 1]
            self.send_response(206)
            self.send_header("Accept-Ranges", "bytes")
            self.send_header("Content-Range", f"bytes {start}-{end}/{total}")
            self.send_header("Content-Length", str(len(chunk)))
            self.end_headers()
            for i in range(0, len(chunk), 32768):
                if self.delay_per_chunk:
                    time.sleep(self.delay_per_chunk)
                try:
                    self.wfile.write(chunk[i : i + 32768])
                except BrokenPipeError:
                    return
        else:
            self.send_response(200)
            self.send_header("Content-Length", str(total))
            self.end_headers()
            self.wfile.write(data)


@pytest.fixture()
def range_server():
    payload = bytes((i % 251 for i in range(1024 * 1024)))  # 1 MiB deterministic payload
    handler_cls = type(
        "TestRangeHandler",
        (_RangeHandler,),
        {"payload": payload, "delay_per_chunk": 0.0},
    )
    server = ThreadingHTTPServer(("127.0.0.1", 0), handler_cls)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    yield server, handler_cls, payload
    server.shutdown()
    server.server_close()


def test_segmented_parallel_download_matches_sha256(tmp_path: Path, range_server):
    server, _, payload = range_server
    url = f"http://127.0.0.1:{server.server_port}/video.bin"
    out_file = tmp_path / "video.bin"

    seen_segments = []
    ydl = yt_dlp.YoutubeDL({"quiet": True, "segmented_connections": 4})
    fd = SegmentedHttpFD(ydl, ydl.params)
    fd.add_progress_hook(lambda d: seen_segments.append(d.get("segment_states")) if d.get("segment_states") else None)

    ok = fd.real_download(str(out_file), {"url": url})
    assert ok is True
    assert out_file.is_file()
    assert hashlib.sha256(out_file.read_bytes()).hexdigest() == hashlib.sha256(payload).hexdigest()
    assert any(len(s) == 4 for s in seen_segments if s)
    assert not Path(f"{out_file}.part.seg.json").exists()


def test_segmented_pause_and_resume(tmp_path: Path, range_server):
    server, handler_cls, payload = range_server
    handler_cls.delay_per_chunk = 0.02
    url = f"http://127.0.0.1:{server.server_port}/video.bin"
    out_file = tmp_path / "resume.bin"

    abort = threading.Event()
    ydl = yt_dlp.YoutubeDL({"quiet": True, "segmented_connections": 4, "continuedl": True})
    fd = SegmentedHttpFD(
        ydl,
        ydl.params,
        abort_check=abort.is_set,
        keep_part_on_abort=lambda: True,
    )

    def on_hook(d):
        if d.get("downloaded_bytes", 0) >= 200 * 1024:
            abort.set()

    fd.add_progress_hook(on_hook)
    with pytest.raises(DownloadCancelled):
        fd.real_download(str(out_file), {"url": url})

    assert Path(f"{out_file}.part").is_file()
    assert Path(f"{out_file}.part.seg.json").is_file()

    # Resume without delay
    handler_cls.delay_per_chunk = 0.0
    fd2 = SegmentedHttpFD(ydl, ydl.params)
    assert fd2.real_download(str(out_file), {"url": url}) is True
    assert hashlib.sha256(out_file.read_bytes()).hexdigest() == hashlib.sha256(payload).hexdigest()
    assert not Path(f"{out_file}.part").exists()
    assert not Path(f"{out_file}.part.seg.json").exists()


def test_segmented_cancel_cleans_up_temp_files(tmp_path: Path, range_server):
    server, handler_cls, _ = range_server
    handler_cls.delay_per_chunk = 0.02
    url = f"http://127.0.0.1:{server.server_port}/video.bin"
    out_file = tmp_path / "cancel.bin"

    abort = threading.Event()
    ydl = yt_dlp.YoutubeDL({"quiet": True, "segmented_connections": 4})
    fd = SegmentedHttpFD(
        ydl,
        ydl.params,
        abort_check=abort.is_set,
        keep_part_on_abort=lambda: False,
    )
    fd.add_progress_hook(lambda d: abort.set() if d.get("downloaded_bytes", 0) > 0 else None)

    with pytest.raises(DownloadCancelled):
        fd.real_download(str(out_file), {"url": url})

    assert not out_file.exists()
    assert not Path(f"{out_file}.part").exists()
    assert not Path(f"{out_file}.part.seg.json").exists()


def test_segmented_mid_download_failover_and_direct_bypass(tmp_path: Path, range_server):
    server, _, payload = range_server
    good_url = f"http://127.0.0.1:{server.server_port}/movie.mp4"
    bad_url = "http://127.0.0.1:1/movie.mp4"
    out_file = tmp_path / "failover.mp4"

    ydl = yt_dlp.YoutubeDL({"quiet": True, "segmented_connections": 4})
    fd = SegmentedHttpFD(
        ydl,
        ydl.params,
        failover_resolver=lambda failed, _hdrs: good_url if failed == bad_url else failed,
    )
    assert fd.real_download(str(out_file), {"url": bad_url}) is True
    assert hashlib.sha256(out_file.read_bytes()).hexdigest() == hashlib.sha256(payload).hexdigest()

    from app.engine.ytdlp_adapter import download_direct_http
    from app.models import DownloadRequest

    req = DownloadRequest(
        url=good_url,
        media_type="video",
        output_format="mp4",
        segments=4,
        output_dir=str(tmp_path),
        is_direct_stream=True,
        collision_policy="auto_rename",
    )
    p1, s1, _ = download_direct_http(req, title_hint="clip")
    p2, s2, _ = download_direct_http(req, title_hint="clip")
    assert Path(p1).name == "clip.mp4" and s1 == len(payload)
    assert Path(p2).name == "clip (1).mp4" and s2 == len(payload)

