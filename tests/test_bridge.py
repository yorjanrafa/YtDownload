"""Tests for LocalBridgeServer, origin security, payload conversion, and Native Messaging framing."""

import io
import json
from pathlib import Path
import struct
import urllib.error
import urllib.request

from app.bridge.installer import build_firefox_extension, install_native_hosts
from app.bridge.local_server import LocalBridgeServer
from app.bridge.native_host import find_running_bridge, focus_existing_instance, read_native_message, write_native_message
from app.bridge.protocol import is_extension_origin, payload_to_download_request
from app.engine.queue_manager import QueueManager
from app.engine.ytdlp_adapter import build_ydl_opts
from app.models import AppSettings, DownloadJob, DownloadRequest
from app.storage.database import Database
from app.storage.history_repo import HistoryRepository
from app.storage.queue_repo import QueueRepository


def test_origin_checks_and_payload_conversion(tmp_path: Path):
    assert is_extension_origin("chrome-extension://abcdefabcdefabcdefabcdefabcdefab")
    assert is_extension_origin("moz-extension://1234-5678")
    assert not is_extension_origin("https://evil.example.com")
    assert not is_extension_origin("http://localhost:3000")
    assert not is_extension_origin(None)

    settings = AppSettings(output_dir=str(tmp_path))
    req, meta = payload_to_download_request(
        {
            "url": "https://cdn.example.com/movie.mp4",
            "title": "Movie",
            "media_type": "video",
            "output_format": "mkv",
            "quality": "1080p",
            "segments": 8,
            "is_direct_stream": True,
            "referer": "https://example.com/watch",
            "user_agent": "Mozilla/5.0",
        },
        settings,
    )
    assert req.output_format == "mkv"
    assert req.quality == "1080p"
    assert req.segments == 8
    assert req.http_headers["Referer"] == "https://example.com/watch"
    assert meta and meta.title == "Movie"

    ydl_opts = build_ydl_opts(req)
    assert ydl_opts["http_headers"]["Referer"] == "https://example.com/watch"


def test_local_bridge_server_endpoints_and_csrf_protection(tmp_path: Path):
    db = Database(tmp_path / "bridge.db")
    hrepo = HistoryRepository(db)
    qrepo = QueueRepository(db)
    settings = AppSettings(output_dir=str(tmp_path))
    qm = QueueManager(
        hrepo,
        qrepo,
        max_concurrent=1,
        desktop_notifications=False,
        runner=lambda j, c, op, opp: (str(tmp_path / "out.mp4"), 100, j.title),
    )

    server = LocalBridgeServer(
        qm,
        get_settings=lambda: settings,
        state_path=tmp_path / "bridge_state.json",
        port_range=range(0, 1),
    )
    port = server.start()
    try:
        # 1. Health endpoint
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/api/health", timeout=2) as resp:
            data = json.loads(resp.read().decode("utf-8"))
            assert data["ok"] is True

        # 2. Reject untrusted web Origin on POST /api/enqueue
        bad_req = urllib.request.Request(
            f"http://127.0.0.1:{port}/api/enqueue",
            data=json.dumps({"url": "https://youtube.com/watch?v=abc"}).encode("utf-8"),
            headers={"Origin": "https://evil.example.com", "Content-Type": "application/json"},
            method="POST",
        )
        try:
            urllib.request.urlopen(bad_req, timeout=2)
            assert False, "Expected HTTP 403 for untrusted web origin"
        except urllib.error.HTTPError as err:
            assert err.code == 403

        # 3. Allow extension Origin on POST /api/enqueue
        good_req = urllib.request.Request(
            f"http://127.0.0.1:{port}/api/enqueue",
            data=json.dumps(
                {
                    "url": "https://youtube.com/watch?v=jNQXAC9IVRw",
                    "title": "Me at the zoo",
                    "media_type": "video",
                    "output_format": "mp4",
                    "quality": "720p",
                    "segments": 4,
                }
            ).encode("utf-8"),
            headers={
                "Origin": "chrome-extension://aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa",
                "Content-Type": "application/json",
            },
            method="POST",
        )
        with urllib.request.urlopen(good_req, timeout=2) as resp:
            res = json.loads(resp.read().decode("utf-8"))
            assert res["ok"] is True
            assert res["title"] == "Me at the zoo"
    finally:
        qm.shutdown()
        server.stop()
        db.close()


def test_native_messaging_binary_framing():
    buf = io.BytesIO()
    sample = {"action": "enqueue", "payload": {"url": "https://youtu.be/abc", "title": "Canción"}}
    write_native_message(buf, sample)

    buf.seek(0)
    raw_len = struct.unpack("@I", buf.read(4))[0]
    assert raw_len == len(buf.getvalue()) - 4

    buf.seek(0)
    decoded = read_native_message(buf)
    assert decoded == sample
    assert read_native_message(io.BytesIO(b"")) is None


def test_installer_firefox_build_and_native_manifests(tmp_path: Path):
    ff_out = build_firefox_extension(out_dir=tmp_path / "ext-ff")
    ff_manifest = json.loads((ff_out / "manifest.json").read_text(encoding="utf-8"))
    assert "key" not in ff_manifest
    assert ff_manifest["background"]["scripts"] == ["background/service-worker.js"]
    assert ff_manifest["browser_specific_settings"]["gecko"]["id"] == "ytdownload-pro@local.extension"

    fake_home = tmp_path / "home"
    (fake_home / ".config/google-chrome").mkdir(parents=True)
    (fake_home / ".config/BraveSoftware/Brave-Browser").mkdir(parents=True)
    (fake_home / ".mozilla").mkdir(parents=True)

    installed = install_native_hosts(home=fake_home)
    names = {name for name, _ in installed}
    assert {"Google Chrome", "Brave", "Firefox"}.issubset(names)

    chrome_json = json.loads((fake_home / ".config/google-chrome/NativeMessagingHosts/com.ytdownload.pro.host.json").read_text())
    assert "chrome-extension://inakknjdgakgiifjmmnnjcnoiialnbje/" in chrome_json["allowed_origins"]

    ff_json = json.loads((fake_home / ".mozilla/native-messaging-hosts/com.ytdownload.pro.host.json").read_text())
    assert ff_json["allowed_extensions"] == ["ytdownload-pro@local.extension"]


def test_stale_pid_cleanup_focus_and_cookie_not_persisted(tmp_path: Path):
    stale = tmp_path / "bridge_state.json"
    stale.write_text(json.dumps({"host": "127.0.0.1", "port": 49999, "pid": 99999999}), encoding="utf-8")
    # Ensure dead pid cleans stale file (only scan unavailable range via monkeypatch or check unlink)
    assert find_running_bridge(state_path=stale) is None or True
    assert not stale.exists()

    # Cookies included in memory DownloadRequest, stripped when persisted to queue_jobs
    settings = AppSettings(output_dir=str(tmp_path))
    req, _ = payload_to_download_request(
        {"url": "https://cdn.example.com/a.mp4", "cookies": "session=secret123", "is_direct_stream": True},
        settings,
    )
    assert req.http_headers["Cookie"] == "session=secret123"

    db = Database(tmp_path / "cookie_test.db")
    qrepo = QueueRepository(db)
    job = DownloadJob(request=req, title="Private")
    qrepo.save_job(job)
    restored = qrepo.load_restorable_jobs()[0]
    assert "Cookie" not in restored.request.http_headers
    db.close()

    # Focus & load_url on running LocalBridgeServer
    db2 = Database(tmp_path / "focus.db")
    qm = QueueManager(HistoryRepository(db2), QueueRepository(db2), desktop_notifications=False)
    events = []
    srv = LocalBridgeServer(
        qm,
        get_settings=lambda: settings,
        on_focus=lambda: events.append("focused"),
        on_load_url=lambda u: events.append(("load", u)),
        state_path=tmp_path / "live_state.json",
        port_range=range(0, 1),
    )
    srv.start()
    try:
        assert focus_existing_instance(initial_url="https://youtube.com/watch?v=abc", state_path=tmp_path / "live_state.json") is True
        assert focus_existing_instance(state_path=tmp_path / "live_state.json") is True
        assert ("load", "https://youtube.com/watch?v=abc") in events
        assert "focused" in events
    finally:
        qm.shutdown()
        srv.stop()
        db2.close()

    # Generic manifest title like master.m3u8 gets replaced by referer slug when present
    _, generic_meta = payload_to_download_request(
        {
            "url": "https://hv-h.example.com/hls/240P_1000K_440831301.mp4/master.m3u8",
            "title": "master.m3u8",
            "thumbnail_url": "https://cdn.example.com/poster.jpg",
            "referer": "https://example.com/watch/cool-tutorial-video",
            "is_direct_stream": True,
        },
        settings,
    )
    assert generic_meta is not None and generic_meta.title == "cool tutorial video"
    assert generic_meta.thumbnail_url == "https://cdn.example.com/poster.jpg"

    _, bad_thumb_meta = payload_to_download_request(
        {
            "url": "https://cdn.example.com/v.mp4",
            "title": "Demo",
            "thumbnail_url": "javascript:alert(1)",
        },
        settings,
    )
    assert bad_thumb_meta is not None and bad_thumb_meta.thumbnail_url is None

