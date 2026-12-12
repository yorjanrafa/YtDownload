"""Shared bridge constants, origin checks, and payload validation."""

from __future__ import annotations

import re
from typing import Optional

from app.config import (
    AUDIO_FORMATS,
    AUDIO_QUALITIES,
    COLLISION_POLICIES,
    DATA_DIR,
    SEGMENT_COUNTS,
    VIDEO_FORMATS,
    VIDEO_QUALITIES,
)
from app.models import AppSettings, DownloadRequest, VideoMetadata
from app.utils.formatting import is_valid_url, pick_preferred_resource_title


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


def _clean_header_value(raw: object) -> str:
    return str(raw or "").replace("\r", "").replace("\n", "").strip()


_DATA_THUMB_RE = re.compile(
    r"^data:image/(?:jpeg|jpg|png|webp);base64,[A-Za-z0-9+/=]+$",
    re.IGNORECASE,
)


def _clean_thumbnail_url(raw: object) -> Optional[str]:
    text = str(raw or "").strip()
    if not text:
        return None
    if is_valid_url(text) and len(text) <= 2048:
        return text
    if _DATA_THUMB_RE.match(text) and len(text) <= 64 * 1024:
        return text
    return None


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
    is_direct_stream = bool(payload.get("is_direct_stream"))
    if media_type == "audio":
        output_format = raw_fmt if raw_fmt in AUDIO_FORMATS else "mp3"
    else:
        if raw_fmt in VIDEO_FORMATS or is_direct_stream:
            output_format = raw_fmt or "mp4"
        else:
            output_format = "mp4"

    raw_quality = str(payload.get("quality") or settings.default_quality).strip()
    quality = raw_quality if raw_quality in VIDEO_QUALITIES else "Mejor"

    raw_audio_q = str(payload.get("audio_quality") or settings.default_audio_quality).strip()
    audio_quality = raw_audio_q if raw_audio_q in AUDIO_QUALITIES else "192"

    try:
        segments = int(payload.get("segments") or settings.default_segments)
    except (TypeError, ValueError):
        segments = settings.default_segments
    if segments not in SEGMENT_COUNTS:
        segments = max(1, min(16, segments))

    headers: dict[str, str] = {}
    referer = _clean_header_value(payload.get("referer"))
    user_agent = _clean_header_value(payload.get("user_agent"))
    cookies = _clean_header_value(payload.get("cookies"))
    if referer and is_valid_url(referer):
        headers["Referer"] = referer
    if user_agent:
        headers["User-Agent"] = user_agent
    if cookies:
        headers["Cookie"] = cookies

    req = DownloadRequest(
        url=url,
        media_type=media_type,
        output_format=output_format,
        quality=quality,
        audio_quality=audio_quality,
        segments=segments,
        output_dir=str(payload.get("output_dir") or settings.output_dir),
        filename_template=settings.filename_template,
        embed_thumbnail=settings.embed_thumbnail,
        embed_metadata=settings.embed_metadata,
        speed_limit_kbps=settings.speed_limit_kbps,
        http_headers=headers,
        is_direct_stream=is_direct_stream,
        collision_policy=settings.collision_policy if settings.collision_policy in COLLISION_POLICIES else "auto_rename",
        sponsorblock_remove=settings.sponsorblock_remove,
    )

    title = str(payload.get("title") or "").strip()
    channel = str(payload.get("channel") or "").strip()
    thumb_url = _clean_thumbnail_url(payload.get("thumbnail_url"))
    resolved_title = pick_preferred_resource_title(title, stream_url=url, referer_url=referer)
    meta: Optional[VideoMetadata] = None
    if resolved_title or title or channel or thumb_url:
        meta = VideoMetadata(
            video_id="",
            url=url,
            title=resolved_title or title or channel or url,
            channel=channel,
            thumbnail_url=thumb_url,
        )

    return req, meta
