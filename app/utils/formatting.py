"""Formatting, duration parsing, and URL/filename validation helpers."""

from __future__ import annotations

from pathlib import Path
import re
from typing import Optional
from urllib.parse import unquote, urlparse


def format_bytes(num_bytes: Optional[int | float]) -> str:
    """Format byte counts into human-readable units."""
    if num_bytes is None or num_bytes < 0:
        return "—"
    value = float(num_bytes)
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if value < 1024.0 or unit == "TB":
            if unit == "B":
                return f"{int(value)} B"
            return f"{value:.1f} {unit}" if value >= 10 else f"{value:.2f} {unit}"
        value /= 1024.0
    return "—"


def format_speed(bytes_per_sec: Optional[float]) -> str:
    """Format download throughput into B/s, KB/s, or MB/s."""
    if bytes_per_sec is None or bytes_per_sec <= 0:
        return "—"
    return f"{format_bytes(bytes_per_sec)}/s"


def format_duration(seconds: Optional[int | float]) -> str:
    """Format seconds into MM:SS or HH:MM:SS."""
    if seconds is None or seconds < 0:
        return "—"
    total = int(seconds)
    hours, rem = divmod(total, 3600)
    minutes, secs = divmod(rem, 60)
    if hours > 0:
        return f"{hours}:{minutes:02d}:{secs:02d}"
    return f"{minutes:02d}:{secs:02d}"


def format_eta(seconds: Optional[int | float]) -> str:
    """Format remaining seconds into compact human text."""
    if seconds is None or seconds < 0:
        return "—"
    total = int(seconds)
    if total < 60:
        return f"{total}s"
    minutes, secs = divmod(total, 60)
    if minutes < 60:
        return f"{minutes}m {secs:02d}s"
    hours, mins = divmod(minutes, 60)
    return f"{hours}h {mins:02d}m"


def is_valid_url(url: str) -> bool:
    """Return True if string looks like an HTTP(S) URL with a host."""
    cleaned = (url or "").strip()
    if not cleaned:
        return False
    parsed = urlparse(cleaned)
    return parsed.scheme in {"http", "https"} and bool(parsed.netloc)


def sanitize_filename(name: str, replacement: str = "_") -> str:
    """Strip unsafe path separators and control characters from filenames."""
    cleaned = re.sub(r'[<>:"/\\|?*\x00-\x1f]', replacement, (name or "").strip())
    cleaned = re.sub(r"\s+", " ", cleaned).strip(" .")
    return cleaned or "archivo"


def parse_speed_limit_kbps(raw_value: str | int | float) -> int:
    """Parse a non-negative integer KB/s limit, returning 0 on invalid/empty input."""
    if isinstance(raw_value, (int, float)):
        return max(0, int(raw_value))
    text = (raw_value or "").strip()
    if not text:
        return 0
    try:
        return max(0, int(float(text)))
    except ValueError:
        return 0


def resolve_collision_path(path: Path | str, policy: str = "auto_rename") -> tuple[Path, bool]:
    """Resolve an output path collision according to policy ('auto_rename' | 'overwrite' | 'skip')."""
    target = Path(path)
    if not target.exists():
        return target, True
    if policy == "overwrite":
        return target, True
    if policy == "skip":
        return target, False

    stem = target.stem
    suffix = target.suffix
    parent = target.parent
    counter = 1
    while True:
        candidate = parent / f"{stem} ({counter}){suffix}"
        if not candidate.exists():
            return candidate, True
        counter += 1


_GENERIC_MEDIA_STEMS = frozenset(
    {
        "master",
        "index",
        "playlist",
        "manifest",
        "chunklist",
        "prog_index",
        "stream",
        "video",
        "audio",
        "media",
        "player",
        "embed",
        "playback",
        "videoplayback",
        "hls",
        "dash",
        "live",
        "feed",
        "download",
        "file",
        "untitled",
        "source",
        "main",
        "watch",
        "archivo",
        "archivo multimedia",
        "descarga",
        "unknown",
        "none",
        "video player",
    }
)
_MEDIA_EXT_RE = re.compile(
    r"\.(m3u8|mpd|mp4|mkv|webm|mov|m4v|flv|mp3|m4a|aac|flac|ogg|opus|wav|ts|m4s)$",
    re.IGNORECASE,
)


def is_generic_media_title(title: Optional[str]) -> bool:
    """Return True if a title is empty, an HTTP URL, or a generic stream/manifest filename."""
    text = (title or "").strip()
    if not text or is_valid_url(text):
        return True
    stem = _MEDIA_EXT_RE.sub("", text).strip().lower()
    if not stem or len(stem) <= 2 or stem in _GENERIC_MEDIA_STEMS:
        return True
    if re.match(
        r"^(chunklist|prog_index|playlist|manifest|index|master|stream|video|audio|seg|segment|chunk|part|frag|init)[_-][a-z0-9]{1,14}$",
        stem,
    ):
        return True
    if re.match(r"^\d{3,4}p?(_\d+k.*)?$", stem):
        return True
    if stem.isdigit() or re.match(r"^[a-f0-9]{16,}$", stem):
        return True
    return False


def _slug_from_url(raw_url: str) -> str:
    if not raw_url or not is_valid_url(raw_url):
        return ""
    parsed = urlparse(raw_url)
    segments = [unquote(seg).strip() for seg in parsed.path.split("/") if seg.strip()]
    for seg in reversed(segments):
        lower = seg.lower()
        if lower.endswith((".php", ".asp", ".aspx", ".jsp", ".cgi")):
            continue
        cleaned = re.sub(r"\.(html?|m3u8|mpd|mp4|webm|mp3|m4a)$", "", seg, flags=re.IGNORECASE)
        pretty = re.sub(r"[-_]+", " ", cleaned).strip()
        if ("-" in cleaned or "_" in cleaned or len(cleaned) >= 8) and re.search(r"[a-zA-ZÀ-ÿ]", pretty):
            if not is_generic_media_title(pretty):
                return pretty[:120]
    return ""


def pick_preferred_resource_title(
    candidate: Optional[str],
    stream_url: str = "",
    referer_url: str = "",
) -> Optional[str]:
    """Return a clean human title if descriptive, or fall back to meaningful URL/referer slugs."""
    text = re.sub(r"\s+", " ", (candidate or "")).strip()
    text = re.sub(r"\.(m3u8|mpd|ts|m4s)$", "", text, flags=re.IGNORECASE).strip()
    if text and not is_generic_media_title(text):
        return text

    for src in (referer_url, stream_url):
        slug = _slug_from_url(src)
        if slug:
            return slug
    return None

