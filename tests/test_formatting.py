"""Unit tests for formatting, validation, and runtime tools."""

from pathlib import Path

from app.utils.formatting import (
    format_bytes,
    format_duration,
    format_eta,
    format_speed,
    is_generic_media_title,
    is_valid_url,
    parse_speed_limit_kbps,
    pick_preferred_resource_title,
    resolve_collision_path,
    sanitize_filename,
)
from app.utils.system import check_runtime_tools, open_file, open_in_folder


def test_format_bytes():
    assert format_bytes(None) == "—"
    assert format_bytes(-1) == "—"
    assert format_bytes(512) == "512 B"
    assert format_bytes(1536) == "1.50 KB"
    assert format_bytes(15 * 1024 * 1024) == "15.0 MB"
    assert format_bytes(2 * 1024**3) == "2.00 GB"


def test_format_speed_duration_eta():
    assert format_speed(0) == "—"
    assert format_speed(2 * 1024 * 1024) == "2.00 MB/s"
    assert format_duration(None) == "—"
    assert format_duration(65) == "01:05"
    assert format_duration(3665) == "1:01:05"
    assert format_eta(42) == "42s"
    assert format_eta(125) == "2m 05s"
    assert format_eta(3720) == "1h 02m"


def test_validation_and_sanitization():
    assert is_valid_url("https://www.youtube.com/watch?v=abc")
    assert is_valid_url("http://youtu.be/abc")
    assert not is_valid_url("")
    assert not is_valid_url("ftp://example.com/file")
    assert not is_valid_url("not a url")
    assert sanitize_filename('Video: "Test" / 2026?') == "Video_ _Test_ _ 2026_"
    assert parse_speed_limit_kbps("500") == 500
    assert parse_speed_limit_kbps("-10") == 0
    assert parse_speed_limit_kbps("abc") == 0


def test_system_missing_paths(tmp_path: Path):
    ok, msg = open_file(tmp_path / "missing.mp4")
    assert not ok
    assert "no existe" in msg.lower()

    ok_dir, msg_dir = open_in_folder(tmp_path / "missing_dir" / "missing.mp4")
    assert not ok_dir
    assert "no existe" in msg_dir.lower()

    tools = check_runtime_tools()
    assert tools["ffmpeg"]["available"]
    assert tools["node"]["available"]
    assert tools["yt-dlp"]["available"]
    assert tools["Pillow"]["available"]


def test_collision_policies(tmp_path: Path):
    base = tmp_path / "video.mp4"
    p, go = resolve_collision_path(base, "auto_rename")
    assert p == base and go is True

    base.write_bytes(b"existing")
    p_ren, go_ren = resolve_collision_path(base, "auto_rename")
    assert p_ren == tmp_path / "video (1).mp4" and go_ren is True

    p_ov, go_ov = resolve_collision_path(base, "overwrite")
    assert p_ov == base and go_ov is True

    p_sk, go_sk = resolve_collision_path(base, "skip")
    assert p_sk == base and go_sk is False


def test_generic_title_detection_and_resolution():
    assert is_generic_media_title("master")
    assert is_generic_media_title("master.m3u8")
    assert is_generic_media_title("240P_1000K_440831301.mp4")
    assert is_generic_media_title("https://cdn.example.com/hls/master.m3u8")
    assert not is_generic_media_title("Mi Video Favorito")

    # Keeps human title
    assert pick_preferred_resource_title("Mi Video Favorito", "https://cdn.example.com/master.m3u8") == "Mi Video Favorito"
    # Upgrades generic master.m3u8 from referer slug
    assert (
        pick_preferred_resource_title(
            "master.m3u8",
            "https://hv-h.example.com/hls/videos/440831301/master.m3u8",
            "https://example.com/watch/awesome-live-concert-2026",
        )
        == "awesome live concert 2026"
    )
    # Returns None when neither candidate nor URLs yield a real name
    assert pick_preferred_resource_title("master.m3u8", "https://cdn.example.com/12345/master.m3u8") is None

