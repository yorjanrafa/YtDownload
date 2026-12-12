"""Typed domain models for downloads, segments, queue, history, and settings."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone
from enum import Enum
from typing import Optional
import uuid

from app.config import DEFAULT_DOWNLOADS_DIR, DEFAULT_FILENAME_TEMPLATE


def utc_now_iso() -> str:
    """Return current UTC timestamp in ISO-8601 format."""
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


class JobStatus(str, Enum):
    """Lifecycle states of a queued download task."""

    PENDING = "pending"
    FETCHING_INFO = "fetching_info"
    DOWNLOADING = "downloading"
    MERGING = "merging"
    PAUSED = "paused"
    CANCELLED = "cancelled"
    COMPLETED = "completed"
    ERROR = "error"

    @property
    def is_active(self) -> bool:
        return self in {JobStatus.FETCHING_INFO, JobStatus.DOWNLOADING, JobStatus.MERGING}

    @property
    def is_terminal(self) -> bool:
        return self in {JobStatus.COMPLETED, JobStatus.CANCELLED, JobStatus.ERROR}


@dataclass(slots=True)
class PlaylistItem:
    """Single item discovered when analyzing a playlist URL."""

    video_id: str
    url: str
    title: str
    duration_sec: Optional[int] = None
    channel: str = ""
    thumbnail_url: Optional[str] = None


@dataclass(slots=True)
class VideoMetadata:
    """Analyzed metadata for a video or playlist URL."""

    video_id: str
    url: str
    title: str
    channel: str = ""
    duration_sec: Optional[int] = None
    thumbnail_url: Optional[str] = None
    thumbnail_path: Optional[str] = None
    available_heights: list[int] = field(default_factory=list)
    estimated_sizes: dict[int, int] = field(default_factory=dict)
    subtitles: list[str] = field(default_factory=list)
    is_playlist: bool = False
    playlist_title: str = ""
    playlist_items: list[PlaylistItem] = field(default_factory=list)


@dataclass(slots=True)
class SegmentProgress:
    """Live progress snapshot for a single HTTP byte-range segment."""

    index: int
    start_byte: int
    end_byte: int
    downloaded_bytes: int = 0
    done: bool = False

    @property
    def total_bytes(self) -> int:
        return max(0, self.end_byte - self.start_byte + 1)

    @property
    def fraction(self) -> float:
        total = self.total_bytes
        if total <= 0:
            return 1.0 if self.done else 0.0
        return min(1.0, max(0.0, self.downloaded_bytes / total))


@dataclass(slots=True)
class DownloadRequest:
    """User-selected parameters for a download job."""

    url: str
    media_type: str = "video"  # "video" | "audio"
    output_format: str = "mp4"
    quality: str = "Mejor"
    audio_quality: str = "192"
    segments: int = 4
    output_dir: str = field(default_factory=lambda: str(DEFAULT_DOWNLOADS_DIR))
    filename_template: str = DEFAULT_FILENAME_TEMPLATE
    embed_thumbnail: bool = True
    embed_metadata: bool = True
    download_subtitles: bool = False
    subtitle_lang: str = "es"
    speed_limit_kbps: int = 0
    http_headers: dict[str, str] = field(default_factory=dict)
    is_direct_stream: bool = False
    collision_policy: str = "auto_rename"
    sponsorblock_remove: bool = False


@dataclass(slots=True)
class DownloadJob:
    """Runtime representation of a queued or running download."""

    request: DownloadRequest
    id: str = field(default_factory=lambda: str(uuid.uuid4()))
    video_id: str = ""
    title: str = ""
    channel: str = ""
    duration_sec: Optional[int] = None
    thumbnail_path: Optional[str] = None
    status: JobStatus = JobStatus.PENDING
    progress: float = 0.0
    downloaded_bytes: int = 0
    total_bytes: Optional[int] = None
    speed_bps: float = 0.0
    eta_seconds: Optional[int] = None
    segment_states: list[SegmentProgress] = field(default_factory=list)
    status_text: str = "En cola"
    file_path: Optional[str] = None
    error_message: Optional[str] = None
    priority: int = 0
    created_at: str = field(default_factory=utc_now_iso)
    completed_at: Optional[str] = None


@dataclass(slots=True)
class HistoryEntry:
    """Persisted record of a finished or failed download."""

    id: str
    video_id: str
    url: str
    title: str
    channel: str
    duration_sec: Optional[int]
    media_type: str
    output_format: str
    quality: str
    segments_used: int
    file_path: Optional[str]
    file_size_bytes: Optional[int]
    thumbnail_path: Optional[str]
    status: str
    error_message: Optional[str]
    created_at: str
    completed_at: Optional[str]


@dataclass(slots=True)
class AppSettings:
    """Persistent user preferences."""

    output_dir: str = field(default_factory=lambda: str(DEFAULT_DOWNLOADS_DIR))
    default_media_type: str = "video"
    default_format: str = "mp4"
    default_quality: str = "Mejor"
    default_audio_quality: str = "192"
    default_segments: int = 4
    max_concurrent_downloads: int = 2
    filename_template: str = DEFAULT_FILENAME_TEMPLATE
    theme_mode: str = "dark"  # "dark" | "light"
    embed_thumbnail: bool = True
    embed_metadata: bool = True
    desktop_notifications: bool = True
    minimize_to_tray: bool = True
    collision_policy: str = "auto_rename"
    sponsorblock_remove: bool = False
    speed_limit_kbps: int = 0

