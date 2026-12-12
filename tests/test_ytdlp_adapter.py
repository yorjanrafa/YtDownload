"""Tests for SmartYoutubeDL and yt-dlp option construction."""

from pathlib import Path
import pytest

from app.engine.ytdlp_adapter import (
    SmartYoutubeDL,
    _googlevideo_candidates,
    build_js_runtimes,
    build_ydl_opts,
    resolve_googlevideo_url,
)
from app.models import DownloadRequest


def test_build_video_opts(tmp_path: Path):
    req = DownloadRequest(
        url="https://www.youtube.com/watch?v=abc",
        media_type="video",
        output_format="mp4",
        quality="1080p",
        segments=8,
        output_dir=str(tmp_path),
        download_subtitles=True,
        subtitle_lang="es",
        speed_limit_kbps=500,
    )
    opts = build_ydl_opts(req)
    assert opts["merge_output_format"] == "mp4"
    assert "[height<=1080]" in opts["format"]
    assert opts["concurrent_fragment_downloads"] == 8
    assert opts["segmented_connections"] == 8
    assert opts["ratelimit"] == 500 * 1024
    assert opts["writesubtitles"] is True
    assert "node" in opts["js_runtimes"] or "deno" in opts["js_runtimes"]


def test_build_audio_opts(tmp_path: Path):
    req = DownloadRequest(
        url="https://www.youtube.com/watch?v=abc",
        media_type="audio",
        output_format="mp3",
        quality="Mejor",
        segments=4,
        output_dir=str(tmp_path),
    )
    opts = build_ydl_opts(req)
    assert opts["format"] == "bestaudio/best"
    keys = [pp["key"] for pp in opts["postprocessors"]]
    assert "FFmpegExtractAudio" in keys
    assert "EmbedThumbnail" in keys
    assert "FFmpegMetadata" in keys

    req_orig = DownloadRequest(
        url="https://www.youtube.com/watch?v=abc",
        media_type="audio",
        output_format="m4a",
        audio_quality="Original",
        output_dir=str(tmp_path),
        sponsorblock_remove=True,
    )
    opts_orig = build_ydl_opts(req_orig)
    keys_orig = [pp["key"] for pp in opts_orig["postprocessors"]]
    assert "FFmpegExtractAudio" not in keys_orig
    assert "SponsorBlock" in keys_orig
    assert "ModifyChapters" in keys_orig


def test_invalid_format_raises(tmp_path: Path):
    req = DownloadRequest(
        url="https://www.youtube.com/watch?v=abc",
        media_type="video",
        output_format="avi",
        output_dir=str(tmp_path),
    )
    with pytest.raises(ValueError):
        build_ydl_opts(req)


def test_js_runtimes_includes_node():
    runtimes = build_js_runtimes()
    assert "deno" in runtimes
    assert "node" in runtimes


def test_googlevideo_failover_candidates_and_resolution(monkeypatch):
    url = "https://rr6---sn-o528x-jjne.googlevideo.com/videoplayback?mn=sn-o528x-jjne,sn-cvb7lnee&itag=397"
    cands = _googlevideo_candidates(url)
    assert cands[0] == "rr1---sn-cvb7lnee.googlevideo.com"
    assert "rr6---sn-o528x-jjne.googlevideo.com" not in cands

    monkeypatch.setattr(
        "app.engine.ytdlp_adapter._is_host_reachable",
        lambda host, port=443, timeout=2.0: host == "rr1---sn-cvb7lnee.googlevideo.com",
    )

    class _Resp:
        status = 206

        def close(self):
            pass

    class _FakeYdl:
        def urlopen(self, req):
            assert "rr1---sn-cvb7lnee.googlevideo.com" in req.url
            return _Resp()

    resolved = resolve_googlevideo_url(_FakeYdl(), url)
    assert resolved.startswith("https://rr1---sn-cvb7lnee.googlevideo.com/videoplayback")


def test_cookies_scoped_into_cookiejar_without_deprecated_warning(tmp_path: Path, capsys):
    req = DownloadRequest(
        url="https://www.youtube.com/watch?v=abc",
        output_dir=str(tmp_path),
        http_headers={
            "Referer": "https://www.youtube.com/watch?v=abc",
            "User-Agent": "TestBrowser/1.0",
            "Cookie": "SID=secret123; PREF=f6=40000000",
        },
    )
    opts = build_ydl_opts(req)
    assert "Cookie" not in opts.get("http_headers", {})
    assert "User-Agent" not in opts.get("http_headers", {})
    assert opts["http_headers"]["Referer"] == "https://www.youtube.com/watch?v=abc"
    assert opts["format"].endswith("/b/bv*/ba")

    with SmartYoutubeDL(opts) as ydl:
        yt_cookies = {c.name: c.value for c in ydl.cookiejar.get_cookies_for_url("https://www.youtube.com/watch?v=abc")}
        music_cookies = {c.name: c.value for c in ydl.cookiejar.get_cookies_for_url("https://music.youtube.com/watch?v=abc")}
        other_cookies = ydl.cookiejar.get_cookies_for_url("https://unrelated.example.com/")

    captured = capsys.readouterr()
    assert "Passing cookies as a header" not in captured.err
    assert "Passing cookies as a header" not in captured.out
    assert yt_cookies.get("SID") == "secret123"
    assert yt_cookies.get("PREF") == "f6=40000000"
    assert music_cookies.get("SID") == "secret123"
    assert other_cookies == []

