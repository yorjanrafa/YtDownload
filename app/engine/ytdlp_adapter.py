"""yt-dlp adapter supporting multi-segment acceleration, video/audio formats, subtitles, and cancellation."""

from __future__ import annotations

import http.cookiejar
import ipaddress
import os
from pathlib import Path
import shutil
import socket
from typing import Callable, Optional
import urllib.parse

import yt_dlp
from yt_dlp.cookies import LenientSimpleCookie
from yt_dlp.networking import Request
from yt_dlp.utils import DownloadCancelled, determine_protocol

from app.config import AUDIO_FORMATS, AUDIO_QUALITIES, VIDEO_FORMATS
from app.engine.segmented_http import SegmentedHttpFD
from app.models import DownloadRequest
from app.utils.formatting import pick_preferred_resource_title, resolve_collision_path, sanitize_filename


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
    force_failover: bool = False,
) -> str:
    """Return a reachable googlevideo.com mirror URL when the primary CDN edge times out."""
    parsed = urllib.parse.urlparse(url)
    if not parsed.netloc.endswith(".googlevideo.com"):
        return url
    if not force_failover and _is_host_reachable(parsed.netloc, timeout=2.0):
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


def _extract_cookie_header(headers: Optional[dict]) -> tuple[dict[str, str], str]:
    """Return a copy of HTTP headers without Cookie plus the extracted Cookie string."""
    clean: dict[str, str] = {}
    cookie_parts: list[str] = []
    for k, v in (headers or {}).items():
        if str(k).lower() == "cookie":
            val = str(v or "").strip()
            if val:
                cookie_parts.append(val)
        else:
            clean[str(k)] = str(v)
    return clean, "; ".join(cookie_parts)


def is_youtube_url(url: str) -> bool:
    """Return True if URL belongs to YouTube or YouTube Music."""
    host = (urllib.parse.urlparse(url or "").hostname or "").lower().removeprefix("www.")
    return host in {"youtube.com", "m.youtube.com", "music.youtube.com", "youtu.be"}


def _apply_request_headers(opts: dict, request: DownloadRequest) -> dict[str, str]:
    """Populate clean HTTP headers on opts and move any Cookie header into _scoped_cookies."""
    clean_headers, cookie_header = _extract_cookie_header(request.http_headers)
    if is_youtube_url(request.url):
        # YouTube extractors select client-specific UAs (visionos/tv/web); browser Chrome UA hurts compatibility.
        clean_headers.pop("User-Agent", None)
    if clean_headers:
        opts["http_headers"] = clean_headers
    if cookie_header:
        scope_urls = [request.url]
        referer = clean_headers.get("Referer")
        if referer:
            scope_urls.append(referer)
        opts["_scoped_cookies"] = {"cookie_header": cookie_header, "urls": scope_urls}
    return clean_headers


def _cookie_domains_from_urls(urls: list[str]) -> list[tuple[str, bool]]:
    """Derive safe domain-scoped cookie targets from request/referer URLs."""
    seen: set[str] = set()
    targets: list[tuple[str, bool]] = []
    for raw_url in urls:
        if not raw_url:
            continue
        parsed = urllib.parse.urlparse(raw_url)
        host = (parsed.hostname or "").strip().lower().rstrip(".")
        if not host:
            continue
        is_https = parsed.scheme.lower() == "https"
        try:
            ipaddress.ip_address(host)
            candidates = [host]
        except ValueError:
            candidates = [f".{host}"]
            if host.startswith("www.") and len(host.split(".")) >= 3:
                candidates.append(f".{host[4:]}")
        for dom in candidates:
            if dom not in seen:
                seen.add(dom)
                targets.append((dom, is_https))
    return targets


def _apply_cookie_header_to_jar(
    ydl: yt_dlp.YoutubeDL,
    cookie_header: str,
    urls: list[str],
) -> None:
    """Populate ydl.cookiejar directly so yt-dlp avoids unscoped header warnings."""
    if not cookie_header:
        return
    domains = _cookie_domains_from_urls(urls)
    if not domains:
        return
    parsed_cookies = LenientSimpleCookie(cookie_header)
    for cookie in parsed_cookies.values():
        if not cookie.key:
            continue
        for dom, is_https in domains:
            secure = is_https or cookie.key.startswith(("__Secure-", "__Host-"))
            ydl.cookiejar.set_cookie(
                http.cookiejar.Cookie(
                    version=0,
                    name=cookie.key,
                    value=cookie.value,
                    port=None,
                    port_specified=False,
                    domain=dom,
                    domain_specified=True,
                    domain_initial_dot=dom.startswith("."),
                    path="/",
                    path_specified=True,
                    secure=secure,
                    expires=None,
                    discard=True,
                    comment=None,
                    comment_url=None,
                    rest={},
                )
            )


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
        clean_params = dict(params or {})
        scoped_cookies = clean_params.pop("_scoped_cookies", None)
        super().__init__(params=clean_params, auto_init=auto_init)
        if isinstance(scoped_cookies, dict):
            _apply_cookie_header_to_jar(
                self,
                str(scoped_cookies.get("cookie_header") or ""),
                list(scoped_cookies.get("urls") or []),
            )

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
            failover_resolver=lambda failing_url, hdrs: resolve_googlevideo_url(
                self,
                failing_url,
                hdrs,
                abort_check=self._abort_check,
                force_failover=True,
            ),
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
        "overwrites": request.collision_policy == "overwrite",
        "socket_timeout": 8,
        "retries": 5,
        "fragment_retries": 5,
        "extractor_retries": 2,
        "concurrent_fragment_downloads": segments,
        "segmented_connections": segments,
        "js_runtimes": build_js_runtimes(),
    }

    if request.speed_limit_kbps and request.speed_limit_kbps > 0:
        opts["ratelimit"] = int(request.speed_limit_kbps) * 1024

    _apply_request_headers(opts, request)

    if progress_hook is not None:
        opts["progress_hooks"] = [progress_hook]
    if postprocessor_hook is not None:
        opts["postprocessor_hooks"] = [postprocessor_hook]

    postprocessors: list[dict] = []

    if request.media_type == "audio" or fmt in AUDIO_FORMATS:
        if fmt not in AUDIO_FORMATS:
            raise ValueError(f"Formato de audio no soportado: {request.output_format}")
        opts["format"] = "bestaudio/best"
        audio_q = (request.audio_quality or "192").strip()
        if audio_q != "Original":
            q_val = audio_q if audio_q in AUDIO_QUALITIES else "192"
            postprocessors.append(
                {
                    "key": "FFmpegExtractAudio",
                    "preferredcodec": fmt,
                    "preferredquality": q_val,
                }
            )
    elif fmt in VIDEO_FORMATS:
        h = _quality_filter(request.quality)
        if fmt == "mp4":
            opts["format"] = f"bv*{h}[ext=mp4]+ba[ext=m4a]/bv*{h}+ba/b{h}[ext=mp4]/b{h}/bv*{h}/b/bv*/ba"
        elif fmt == "webm":
            opts["format"] = f"bv*{h}[ext=webm]+ba[ext=webm]/bv*{h}+ba/b{h}[ext=webm]/b{h}/bv*{h}/b/bv*/ba"
        else:
            opts["format"] = f"bv*{h}+ba/b{h}/bv*{h}/b/bv*/ba"
        opts["merge_output_format"] = fmt
    else:
        raise ValueError(f"Formato no soportado: {request.output_format}")

    if request.sponsorblock_remove:
        cats = {"sponsor", "selfpromo"}
        postprocessors.append({"key": "SponsorBlock", "categories": cats, "when": "after_filter"})
        postprocessors.append({"key": "ModifyChapters", "remove_sponsor_segments": cats})

    if request.download_subtitles:
        opts["writesubtitles"] = True
        opts["writeautomaticsub"] = True
        opts["subtitleslangs"] = [request.subtitle_lang or "es", "en"]
        if fmt in {"mp4", "mkv", "webm"}:
            postprocessors.append({"key": "FFmpegEmbedSubtitle"})

    if request.embed_thumbnail and (request.media_type != "audio" or request.audio_quality != "Original") and fmt in {"mp4", "mkv", "mp3", "m4a", "flac", "opus"}:
        opts["writethumbnail"] = True
        postprocessors.append({"key": "EmbedThumbnail"})

    if request.embed_metadata:
        postprocessors.append({"key": "FFmpegMetadata"})

    if postprocessors:
        opts["postprocessors"] = postprocessors

    return opts


def is_direct_bypass_eligible(request: DownloadRequest) -> bool:
    """Return True if a direct URL should bypass yt-dlp page extractors and stream straight via HTTP."""
    if not request.is_direct_stream:
        return False
    path = urllib.parse.urlparse(request.url).path.lower()
    if path.endswith((".m3u8", ".mpd")):
        return False
    # If user explicitly asks to transcode direct video to audio (e.g. mp4 -> mp3), let yt-dlp+FFmpeg handle it
    if request.media_type == "audio" and not path.endswith(tuple(f".{ext}" for ext in AUDIO_FORMATS)):
        return False
    return True


def download_direct_http(
    request: DownloadRequest,
    title_hint: str = "",
    abort_check: Optional[Callable[[], bool]] = None,
    keep_part_on_abort: Optional[Callable[[], bool]] = None,
    progress_hook: Optional[Callable[[dict], None]] = None,
) -> tuple[str, int, str]:
    """Download a direct HTTP/HTTPS stream or file via SegmentedHttpFD without HTML scraping."""
    dest_dir = Path(request.output_dir)
    dest_dir.mkdir(parents=True, exist_ok=True)

    url_path = urllib.parse.urlparse(request.url).path
    url_base = urllib.parse.unquote(os.path.basename(url_path))
    ext = os.path.splitext(url_base)[1].lstrip(".").lower() or request.output_format.lower() or "bin"
    raw_stem = os.path.splitext(url_base)[0] if url_base else ""
    preferred = pick_preferred_resource_title(
        title_hint,
        stream_url=request.url,
        referer_url=(request.http_headers or {}).get("Referer", ""),
    )
    stem = sanitize_filename(preferred or raw_stem or "descarga")
    if stem.lower().endswith(f".{ext}"):
        stem = stem[: -(len(ext) + 1)]

    target_path, should_dl = resolve_collision_path(dest_dir / f"{stem}.{ext}", request.collision_policy)
    if not should_dl:
        size = target_path.stat().st_size if target_path.exists() else 0
        return str(target_path), size, target_path.stem

    segments = max(1, min(16, int(request.segments or 4)))
    opts: dict = {
        "quiet": True,
        "no_warnings": True,
        "noprogress": True,
        "continuedl": True,
        "overwrites": request.collision_policy == "overwrite",
        "socket_timeout": 8,
        "retries": 5,
        "segmented_connections": segments,
    }
    clean_headers = _apply_request_headers(opts, request)
    if request.speed_limit_kbps and request.speed_limit_kbps > 0:
        opts["ratelimit"] = int(request.speed_limit_kbps) * 1024

    with SmartYoutubeDL(
        opts,
        abort_check=abort_check,
        keep_part_on_abort=keep_part_on_abort,
    ) as ydl:
        fd = SegmentedHttpFD(
            ydl,
            ydl.params,
            abort_check=abort_check,
            keep_part_on_abort=keep_part_on_abort,
        )
        if progress_hook is not None:
            fd.add_progress_hook(progress_hook)
        info = {"url": request.url, "http_headers": clean_headers}
        fd.download(str(target_path), info)

    size = target_path.stat().st_size if target_path.exists() else 0
    return str(target_path), size, target_path.stem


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
