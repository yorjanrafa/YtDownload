"""Tests for LocalBridgeServer, origin security, payload conversion, and Native Messaging framing."""

import io
import json
from pathlib import Path
import struct
import urllib.error
import urllib.request

from app.bridge.installer import build_firefox_extension, install_native_hosts
from app.bridge.local_server import LocalBridgeServer
from app.bridge.native_host import read_native_message, write_native_message
from app.bridge.protocol import is_extension_origin, payload_to_download_request
from app.engine.queue_manager import QueueManager
from app.engine.ytdlp_adapter import build_ydl_opts
from app.models import AppSettings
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

