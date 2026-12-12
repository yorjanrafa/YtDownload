"""Application paths, constants, and supported media defaults."""

from pathlib import Path

APP_NAME = "YtDownload Pro"
PROJECT_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_DOWNLOADS_DIR = PROJECT_ROOT / "Descargas"
DATA_DIR = PROJECT_ROOT / "data"
DB_PATH = DATA_DIR / "ytdownload.db"
THUMBNAIL_CACHE_DIR = DATA_DIR / "thumbnails"

VIDEO_FORMATS = ("mp4", "mkv", "webm")
AUDIO_FORMATS = ("mp3", "m4a", "flac", "opus", "wav")
VIDEO_QUALITIES = ("Mejor", "2160p", "1440p", "1080p", "720p", "480p", "360p")
AUDIO_QUALITIES = ("Original", "320", "256", "192", "128")
COLLISION_POLICIES = ("auto_rename", "overwrite", "skip")

SEGMENT_COUNTS = (1, 2, 4, 8, 16)
MAX_CONCURRENT_OPTIONS = (1, 2, 3, 4)
DEFAULT_FILENAME_TEMPLATE = "%(title)s.%(ext)s"


def ensure_runtime_dirs(downloads_dir: Path | str | None = None) -> None:
    """Create application data, thumbnail cache, and downloads directories."""
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    THUMBNAIL_CACHE_DIR.mkdir(parents=True, exist_ok=True)
    target = Path(downloads_dir) if downloads_dir else DEFAULT_DOWNLOADS_DIR
    target.mkdir(parents=True, exist_ok=True)

