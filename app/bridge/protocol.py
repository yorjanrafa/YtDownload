"""Shared bridge constants, origin checks, and payload validation."""

from __future__ import annotations

from typing import Optional

from app.config import (
    AUDIO_FORMATS,
    DATA_DIR,
    SEGMENT_COUNTS,
    VIDEO_FORMATS,
    VIDEO_QUALITIES,
)
from app.models import AppSettings, DownloadRequest, VideoMetadata
from app.utils.formatting import is_valid_url


BRIDGE_HOST = "127.0.0.1"
BRIDGE_PORT = 45871
BRIDGE_PORT_RANGE = range(45871, 45876)
BRIDGE_STATE_PATH = DATA_DIR / "bridge_state.json"

NATIVE_HOST_NAME = "com.ytdownload.pro.host"
CHROMIUM_EXTENSION_ID = "inakknjdgakgiifjmmnnjcnoiialnbje"
FIREFOX_EXTENSION_ID = "ytdownload-pro@local.extension"

_ALLOWED_ORIGIN_PREFIXES = (
    "chrome-extension://",
    "moz-extension://",
    "extension://",
    "safari-web-extension://",
)


def is_extension_origin(origin: Optional[str]) -> bool:
    """Return True if an HTTP Origin belongs to a browser extension."""
    if not origin:
        return False
    lowered = origin.strip().lower()
    return any(lowered.startswith(prefix) for prefix in _ALLOWED_ORIGIN_PREFIXES)


def payload_to_download_request(
    payload: dict,
    settings: AppSettings,
) -> tuple[DownloadRequest, Optional[VideoMetadata]]:
    """Validate and convert an incoming extension JSON payload into DownloadRequest + metadata."""
    url = str(payload.get("url") or "").strip()
    if not is_valid_url(url):
        raise ValueError("URL inválida o vacía.")

    media_type = str(payload.get("media_type") or settings.default_media_type).lower().strip()
    if media_type not in {"video", "audio"}:
        media_type = "video"

    raw_fmt = str(payload.get("output_format") or settings.default_format).lower().strip()
    if media_type == "audio":
        output_format = raw_fmt if raw_fmt in AUDIO_FORMATS else "mp3"
    else:
        output_format = raw_fmt if raw_fmt in VIDEO_FORMATS else "mp4"

    raw_quality = str(payload.get("quality") or settings.default_quality).strip()
    quality = raw_quality if raw_quality in VIDEO_QUALITIES else "Mejor"

    try:
        segments = int(payload.get("segments") or settings.default_segments)
    except (TypeError, ValueError):
        segments = settings.default_segments
    if segments not in SEGMENT_COUNTS:
        segments = max(1, min(16, segments))

    headers: dict[str, str] = {}
    if payload.get("is_direct_stream"):
        referer = str(payload.get("referer") or "").strip()
        user_agent = str(payload.get("user_agent") or "").strip()
        if referer and is_valid_url(referer):
            headers["Referer"] = referer
        if user_agent:
            headers["User-Agent"] = user_agent

    req = DownloadRequest(
        url=url,
        media_type=media_type,
        output_format=output_format,
        quality=quality,
        segments=segments,
        output_dir=str(payload.get("output_dir") or settings.output_dir),
        filename_template=settings.filename_template,
        embed_thumbnail=settings.embed_thumbnail,
        embed_metadata=settings.embed_metadata,
        speed_limit_kbps=settings.speed_limit_kbps,
        http_headers=headers,
    )

    title = str(payload.get("title") or "").strip()
    channel = str(payload.get("channel") or "").strip()
    meta: Optional[VideoMetadata] = None
    if title or channel:
        meta = VideoMetadata(
            video_id="",
            url=url,
            title=title or url,
            channel=channel,
        )

    return req, meta
