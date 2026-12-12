"""Formatting, duration parsing, and URL/filename validation helpers."""

from __future__ import annotations

import re
from typing import Optional
from urllib.parse import urlparse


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

