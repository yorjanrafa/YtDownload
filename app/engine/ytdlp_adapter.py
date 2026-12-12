"""yt-dlp adapter supporting multi-segment acceleration, video/audio formats, subtitles, and cancellation."""

from __future__ import annotations

import os
from pathlib import Path
import shutil
import socket
from typing import Callable, Optional
import urllib.parse

import yt_dlp
from yt_dlp.networking import Request
from yt_dlp.utils import DownloadCancelled, determine_protocol

from app.config import AUDIO_FORMATS, VIDEO_FORMATS
from app.engine.segmented_http import SegmentedHttpFD
from app.models import DownloadRequest


def build_js_runtimes() -> dict[str, dict]:
    """Enable deno and detected local JS runtimes such as Node.js for YouTube EJS challenges."""
    runtimes: dict[str, dict] = {"deno": {}}
    for name in ("node", "bun", "quickjs"):
        path = shutil.which(name)
        if path:
            runtimes[name] = {"path": path}
    return runtimes


def _quality_filter(quality: str) -> str:
    if not quality or quality == "Mejor":
        return ""
    digits = quality.rstrip("p")
    return f"[height<={digits}]" if digits.isdigit() else ""


def _is_host_reachable(host: str, port: int = 443, timeout: float = 2.0) -> bool:
    """Check TCP reachability (preferring IPv4) for a hostname."""
    hostname = host.split(":")[0]
    try:
        infos = socket.getaddrinfo(hostname, port, socket.AF_INET, socket.SOCK_STREAM)
    except OSError:
        try:
            infos = socket.getaddrinfo(hostname, port, 0, socket.SOCK_STREAM)
        except OSError:
            return False

    for family, socktype, proto, _, sockaddr in infos:
        try:
            with socket.socket(family, socktype, proto) as sock:
                sock.settimeout(timeout)
                sock.connect(sockaddr)
                return True
        except OSError:
            continue
    return False


def _googlevideo_candidates(url: str) -> list[str]:
    parsed = urllib.parse.urlparse(url)
    qs = urllib.parse.parse_qs(parsed.query)
    mn_raw = (qs.get("mn") or [""])[0]
    nodes = [n.strip() for n in mn_raw.split(",") if n.strip()]
    if not nodes:
        return []

    # Try secondary CDN mirrors first when primary node is failing, then healthy rr nodes on primary
    ordered_nodes = nodes[1:] + nodes[:1]
    candidates: list[str] = []
    for node in ordered_nodes:
        for idx in range(1, 7):
            host = f"rr{idx}---{node}.googlevideo.com"
            if host != parsed.netloc and host not in candidates:
                candidates.append(host)
    return candidates


def resolve_googlevideo_url(
    ydl: yt_dlp.YoutubeDL,
    url: str,
    headers: Optional[dict] = None,
    abort_check: Optional[Callable[[], bool]] = None,
) -> str:
    """Return a reachable googlevideo.com mirror URL when the primary CDN edge times out."""
    parsed = urllib.parse.urlparse(url)
    if not parsed.netloc.endswith(".googlevideo.com"):
        return url
    if _is_host_reachable(parsed.netloc, timeout=2.0):
        return url

    probe_headers = dict(headers or {})
    probe_headers["Range"] = "bytes=0-0"

    for host in _googlevideo_candidates(url):
        if abort_check and abort_check():
            raise DownloadCancelled("Descarga cancelada/pausada")
        if not _is_host_reachable(host, timeout=2.0):
            continue
        candidate_url = urllib.parse.urlunparse(parsed._replace(netloc=host))
        try:
            resp = ydl.urlopen(Request(candidate_url, None, probe_headers))
            status = getattr(resp, "status", None)
            resp.close()
            if status in (200, 206):
                return candidate_url
        except Exception:
            continue

    return url


class SmartYoutubeDL(yt_dlp.YoutubeDL):
    """YoutubeDL subclass that routes direct HTTP streams through SegmentedHttpFD."""

    def __init__(
        self,
        params=None,
        auto_init: bool = True,
        abort_check: Optional[Callable[[], bool]] = None,
        keep_part_on_abort: Optional[Callable[[], bool]] = None,
    ) -> None:
        self._abort_check = abort_check
        self._keep_part_on_abort = keep_part_on_abort
        super().__init__(params=params, auto_init=auto_init)

    def dl(self, name, info, subtitle=False, test=False):
        if self._abort_check and self._abort_check():
            raise DownloadCancelled("Descarga cancelada/pausada")

        new_info = self._copy_infodict(info)
        if new_info.get("http_headers") is None:
            new_info["http_headers"] = self._calc_headers(new_info)
        if not subtitle and not test and new_info.get("url"):
            new_info["url"] = resolve_googlevideo_url(
                self,
                new_info["url"],
                new_info.get("http_headers"),
                abort_check=self._abort_check,
            )

        protocol = determine_protocol(new_info)
        use_segmented = (
            not subtitle
            and not test
            and name != "-"
            and int(self.params.get("segmented_connections", 1)) > 1
            and protocol in {"http", "https"}
            and not new_info.get("is_live")
            and not new_info.get("section_start")
            and not new_info.get("section_end")
        )
        if not use_segmented:
            return super().dl(name, new_info, subtitle=subtitle, test=test)

        fd = SegmentedHttpFD(
            self,
            self.params,
            abort_check=self._abort_check,
            keep_part_on_abort=self._keep_part_on_abort,
        )
        for ph in self._progress_hooks:
            fd.add_progress_hook(ph)

        return fd.download(name, new_info, subtitle)


def build_ydl_opts(
    request: DownloadRequest,
    progress_hook: Optional[Callable[[dict], None]] = None,
    postprocessor_hook: Optional[Callable[[dict], None]] = None,
) -> dict:
    """Build complete yt-dlp options dictionary from a DownloadRequest."""
    fmt = (request.output_format or "").lower().strip()
    dest_dir = Path(request.output_dir)
    dest_dir.mkdir(parents=True, exist_ok=True)

    segments = max(1, min(16, int(request.segments or 4)))
    template = (request.filename_template or "%(title)s.%(ext)s").strip() or "%(title)s.%(ext)s"

    opts: dict = {
        "outtmpl": str(dest_dir / template),
        "noplaylist": True,
        "quiet": True,
        "no_warnings": True,
        "noprogress": True,
        "continuedl": True,
        "socket_timeout": 8,
        "retries": 5,
        "fragment_retries": 5,
        "concurrent_fragment_downloads": segments,
        "segmented_connections": segments,
        "js_runtimes": build_js_runtimes(),
    }

    if request.speed_limit_kbps and request.speed_limit_kbps > 0:
        opts["ratelimit"] = int(request.speed_limit_kbps) * 1024

    if request.http_headers:
        opts["http_headers"] = dict(request.http_headers)

    if progress_hook is not None:
        opts["progress_hooks"] = [progress_hook]
    if postprocessor_hook is not None:
        opts["postprocessor_hooks"] = [postprocessor_hook]

    postprocessors: list[dict] = []

    if request.media_type == "audio" or fmt in AUDIO_FORMATS:
        if fmt not in AUDIO_FORMATS:
            raise ValueError(f"Formato de audio no soportado: {request.output_format}")
        opts["format"] = "bestaudio/best"
        postprocessors.append(
            {
                "key": "FFmpegExtractAudio",
                "preferredcodec": fmt,
                "preferredquality": "192",
            }
        )
    elif fmt in VIDEO_FORMATS:
        h = _quality_filter(request.quality)
        if fmt == "mp4":
            opts["format"] = f"bv*{h}[ext=mp4]+ba[ext=m4a]/bv*{h}+ba/b{h}[ext=mp4]/b{h}"
        elif fmt == "webm":
            opts["format"] = f"bv*{h}[ext=webm]+ba[ext=webm]/bv*{h}+ba/b{h}[ext=webm]/b{h}"
        else:
            opts["format"] = f"bv*{h}+ba/b{h}"
        opts["merge_output_format"] = fmt
    else:
        raise ValueError(f"Formato no soportado: {request.output_format}")

    if request.download_subtitles:
        opts["writesubtitles"] = True
        opts["writeautomaticsub"] = True
        opts["subtitleslangs"] = [request.subtitle_lang or "es", "en"]
        if fmt in {"mp4", "mkv", "webm"}:
            postprocessors.append({"key": "FFmpegEmbedSubtitle"})

    if request.embed_thumbnail and fmt in {"mp4", "mkv", "mp3", "m4a", "flac", "opus"}:
        opts["writethumbnail"] = True
        postprocessors.append({"key": "EmbedThumbnail"})

    if request.embed_metadata:
        postprocessors.append({"key": "FFmpegMetadata"})

    if postprocessors:
        opts["postprocessors"] = postprocessors

    return opts


def resolve_final_filepath(ydl: yt_dlp.YoutubeDL, info_dict: dict, request: DownloadRequest) -> Optional[str]:
    """Best-effort resolution of the final output file path after merge/postprocessing."""
    if not info_dict:
        return None
    requested_downloads = info_dict.get("requested_downloads") or []
    for item in requested_downloads:
        fp = item.get("filepath")
        if fp and os.path.exists(fp):
            return fp

    prepared = ydl.prepare_filename(info_dict)
    base, _ = os.path.splitext(prepared)
    candidate = f"{base}.{request.output_format.lower()}"
    if os.path.exists(candidate):
        return candidate
    if os.path.exists(prepared):
        return prepared
    return candidate
