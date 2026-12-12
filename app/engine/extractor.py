"""Metadata extraction, playlist flattening, resolution detection, and thumbnail caching."""

from __future__ import annotations

import base64
from io import BytesIO
from pathlib import Path
import re
import shutil
import subprocess
from typing import Optional
import urllib.request

from PIL import Image
import yt_dlp

from app.config import THUMBNAIL_CACHE_DIR
from app.engine.ytdlp_adapter import build_js_runtimes
from app.models import PlaylistItem, VideoMetadata
from app.utils.formatting import sanitize_filename


_DATA_IMAGE_RE = re.compile(
    r"^data:image/(?:jpeg|jpg|png|webp);base64,([A-Za-z0-9+/=\s]+)$",
    re.IGNORECASE,
)
_VIDEO_FRAME_EXTENSIONS = frozenset({".mp4", ".mkv", ".webm", ".mov", ".m4v", ".flv", ".avi"})


def _save_thumbnail_bytes(raw: bytes, dest: Path) -> Optional[str]:
    if not raw:
        return None
    img = Image.open(BytesIO(raw)).convert("RGB")
    img.thumbnail((480, 270), Image.Resampling.LANCZOS)
    img.save(dest, format="PNG")
    return str(dest)


def download_thumbnail(
    thumbnail_url: Optional[str],
    cache_key: str,
    headers: Optional[dict[str, str]] = None,
) -> Optional[str]:
    """Download/decode and cache a 16:9 thumbnail image locally as PNG via Pillow."""
    if not thumbnail_url:
        return None
    THUMBNAIL_CACHE_DIR.mkdir(parents=True, exist_ok=True)
    safe_key = sanitize_filename(cache_key or "thumb")
    dest = THUMBNAIL_CACHE_DIR / f"{safe_key}.png"
    if dest.is_file() and dest.stat().st_size > 0:
        return str(dest)

    cleaned = thumbnail_url.strip()
    try:
        data_match = _DATA_IMAGE_RE.match(cleaned)
        if data_match:
            raw = base64.b64decode(data_match.group(1), validate=False)
            return _save_thumbnail_bytes(raw, dest)

        req_headers = {"User-Agent": "Mozilla/5.0"}
        for key, val in (headers or {}).items():
            low = str(key).lower()
            if low == "referer" and val:
                req_headers["Referer"] = str(val)
            elif low == "user-agent" and val:
                req_headers["User-Agent"] = str(val)

        req = urllib.request.Request(cleaned, headers=req_headers)
        with urllib.request.urlopen(req, timeout=8) as resp:
            raw = resp.read()
        return _save_thumbnail_bytes(raw, dest)
    except Exception:
        return None


def extract_video_thumbnail(video_path: Optional[str], cache_key: str) -> Optional[str]:
    """Extract a single frame from a local video file via ffmpeg when no web thumbnail exists."""
    if not video_path:
        return None
    path = Path(video_path)
    if path.suffix.lower() not in _VIDEO_FRAME_EXTENSIONS or not path.is_file():
        return None
    ffmpeg = shutil.which("ffmpeg")
    if not ffmpeg:
        return None

    THUMBNAIL_CACHE_DIR.mkdir(parents=True, exist_ok=True)
    safe_key = sanitize_filename(cache_key or "thumb")
    dest = THUMBNAIL_CACHE_DIR / f"{safe_key}.png"
    if dest.is_file() and dest.stat().st_size > 0:
        return str(dest)

    for seek in ("2", "0"):
        try:
            proc = subprocess.run(
                [
                    ffmpeg,
                    "-hide_banner",
                    "-loglevel",
                    "error",
                    "-ss",
                    seek,
                    "-i",
                    str(path),
                    "-frames:v",
                    "1",
                    "-f",
                    "image2pipe",
                    "-vcodec",
                    "png",
                    "pipe:1",
                ],
                capture_output=True,
                timeout=6,
            )
            if proc.returncode == 0 and proc.stdout:
                saved = _save_thumbnail_bytes(proc.stdout, dest)
                if saved:
                    return saved
        except Exception:
            continue
    return None


def _estimate_sizes_by_height(formats: list[dict]) -> tuple[list[int], dict[int, int]]:
    video_sizes: dict[int, int] = {}
    best_audio_size = 0

    for fmt in formats:
        vcodec = fmt.get("vcodec")
        acodec = fmt.get("acodec")
        size = fmt.get("filesize") or fmt.get("filesize_approx") or 0

        if vcodec == "none" and acodec != "none":
            best_audio_size = max(best_audio_size, int(size))
            continue

        height = fmt.get("height")
        if height and vcodec != "none":
            height_int = int(height)
            current = video_sizes.get(height_int, 0)
            if int(size) > current:
                video_sizes[height_int] = int(size)
            elif height_int not in video_sizes:
                video_sizes[height_int] = 0

    heights = sorted(video_sizes.keys(), reverse=True)
    estimated: dict[int, int] = {}
    for h in heights:
        vsize = video_sizes[h]
        if vsize > 0:
            estimated[h] = vsize + best_audio_size
    return heights, estimated


def analyze_url(url: str) -> VideoMetadata:
    """Analyze a video or playlist URL without downloading media."""
    cleaned = (url or "").strip()
    is_watch_with_list = ("watch?" in cleaned or "youtu.be/" in cleaned) and "list=" in cleaned
    opts = {
        "quiet": True,
        "no_warnings": True,
        "socket_timeout": 8,
        "extractor_retries": 2,
        "extract_flat": "in_playlist",
        "noplaylist": is_watch_with_list,
        "js_runtimes": build_js_runtimes(),
    }

    with yt_dlp.YoutubeDL(opts) as ydl:
        info = ydl.extract_info(cleaned, download=False)

    if not info:
        raise ValueError("No se pudo obtener información de la URL.")

    if info.get("_type") == "playlist" or ("entries" in info and info.get("entries") is not None):
        entries = [e for e in (info.get("entries") or []) if e]
        items: list[PlaylistItem] = []
        for idx, entry in enumerate(entries, start=1):
            vid = str(entry.get("id") or f"item_{idx}")
            item_url = entry.get("url") or entry.get("webpage_url") or ""
            if item_url and not item_url.startswith("http"):
                item_url = f"https://www.youtube.com/watch?v={vid}"
            thumbs = entry.get("thumbnails") or []
            thumb_url = entry.get("thumbnail") or (thumbs[-1].get("url") if thumbs else None)
            items.append(
                PlaylistItem(
                    video_id=vid,
                    url=item_url,
                    title=entry.get("title") or f"Video {idx}",
                    duration_sec=entry.get("duration"),
                    channel=entry.get("uploader") or entry.get("channel") or "",
                    thumbnail_url=thumb_url,
                )
            )
        playlist_thumb = info.get("thumbnail") or (items[0].thumbnail_url if items else None)
        pid = str(info.get("id") or "playlist")
        thumb_path = download_thumbnail(playlist_thumb, f"pl_{pid}")
        return VideoMetadata(
            video_id=pid,
            url=cleaned,
            title=info.get("title") or "Lista de reproducción",
            channel=info.get("uploader") or info.get("channel") or "",
            thumbnail_url=playlist_thumb,
            thumbnail_path=thumb_path,
            is_playlist=True,
            playlist_title=info.get("title") or "Lista de reproducción",
            playlist_items=items,
        )

    vid = str(info.get("id") or sanitize_filename(cleaned)[:32])
    thumb_url = info.get("thumbnail")
    thumb_path = download_thumbnail(thumb_url, vid)
    heights, estimated = _estimate_sizes_by_height(info.get("formats") or [])
    subs = sorted(set((info.get("subtitles") or {}).keys()) | set((info.get("automatic_captions") or {}).keys()))

    return VideoMetadata(
        video_id=vid,
        url=info.get("webpage_url") or cleaned,
        title=info.get("title") or "Video sin título",
        channel=info.get("uploader") or info.get("channel") or "Desconocido",
        duration_sec=info.get("duration"),
        thumbnail_url=thumb_url,
        thumbnail_path=thumb_path,
        available_heights=heights,
        estimated_sizes=estimated,
        subtitles=subs,
        is_playlist=False,
    )
