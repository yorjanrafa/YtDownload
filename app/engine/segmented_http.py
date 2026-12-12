"""Parallel HTTP byte-range segmented downloader for yt-dlp."""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor, as_completed
import copy
import json
import os
from pathlib import Path
import threading
import time
from typing import Callable, Optional

from yt_dlp.downloader.common import FileDownloader
from yt_dlp.downloader.http import HttpFD
from yt_dlp.networking import Request
from yt_dlp.networking.exceptions import HTTPError
from yt_dlp.utils import DownloadCancelled, parse_http_range
from yt_dlp.utils.networking import HTTPHeaderDict

from app.models import SegmentProgress


_MIN_SEGMENTED_SIZE = 256 * 1024  # 256 KiB
_SUBCHUNK_BYTES = 8 * 1024 * 1024  # 8 MiB per Range request to bypass CDN throttling
_READ_BLOCK_BYTES = 64 * 1024
_MAX_RETRIES_PER_SEGMENT = 3


class SegmentedHttpFD(FileDownloader):
    """Downloads a single HTTP/HTTPS resource using N parallel byte-range connections."""

    FD_NAME = "segmented_http"

    def __init__(
        self,
        ydl,
        params,
        abort_check: Optional[Callable[[], bool]] = None,
        keep_part_on_abort: Optional[Callable[[], bool]] = None,
        failover_resolver: Optional[Callable[[str, dict], str]] = None,
    ) -> None:
        super().__init__(ydl, params)
        self._abort_check = abort_check
        self._keep_part_on_abort = keep_part_on_abort
        self._failover_resolver = failover_resolver

    def _is_aborted(self) -> bool:
        return bool(self._abort_check and self._abort_check())

    def _fallback_http(self, filename: str, info_dict: dict) -> bool:
        http_fd = HttpFD(self.ydl, self.params)
        for ph in self._progress_hooks:
            http_fd.add_progress_hook(ph)
        return http_fd.real_download(filename, info_dict)

    def _probe_range_support(
        self,
        url: str,
        headers: HTTPHeaderDict,
        extensions: dict,
    ) -> tuple[Optional[int], str]:
        """Probe HTTP byte-range support, attempting CDN failover if transport fails."""
        active_url = url
        for attempt in range(2):
            probe_headers = HTTPHeaderDict(headers, {"Range": "bytes=0-0"})
            req = Request(active_url, None, probe_headers, extensions=extensions)
            try:
                resp = self.ydl.urlopen(req)
            except HTTPError:
                return None, active_url
            except Exception:
                if attempt == 0 and self._failover_resolver is not None:
                    alt = self._failover_resolver(active_url, dict(headers))
                    if alt and alt != active_url:
                        active_url = alt
                        continue
                raise
            try:
                status = getattr(resp, "status", None)
                content_range = resp.headers.get("Content-Range")
                start, _end, total_len = parse_http_range(content_range)
                if status == 206 and start == 0 and total_len and total_len >= _MIN_SEGMENTED_SIZE:
                    return int(total_len), active_url
                return None, active_url
            finally:
                try:
                    resp.close()
                except Exception:
                    pass
        return None, active_url

    @staticmethod
    def _build_segments(total_len: int, num_segments: int) -> list[SegmentProgress]:
        count = max(1, min(num_segments, total_len // (64 * 1024) or 1))
        chunk = total_len // count
        segments: list[SegmentProgress] = []
        cursor = 0
        for idx in range(count):
            end = (total_len - 1) if idx == count - 1 else (cursor + chunk - 1)
            segments.append(SegmentProgress(index=idx, start_byte=cursor, end_byte=end))
            cursor = end + 1
        return segments

    @staticmethod
    def _load_or_init_segments(
        tmpfilename: str,
        seg_meta_path: Path,
        total_len: int,
        num_segments: int,
        continuedl: bool,
    ) -> list[SegmentProgress]:
        segments = SegmentedHttpFD._build_segments(total_len, num_segments)
        if continuedl and os.path.isfile(tmpfilename) and seg_meta_path.is_file():
            try:
                if os.path.getsize(tmpfilename) == total_len:
                    saved = json.loads(seg_meta_path.read_text(encoding="utf-8"))
                    saved_segs = saved.get("segments", [])
                    if saved.get("total_bytes") == total_len and len(saved_segs) == len(segments):
                        restored: list[SegmentProgress] = []
                        valid = True
                        for expected, item in zip(segments, saved_segs):
                            if (
                                item.get("start_byte") != expected.start_byte
                                or item.get("end_byte") != expected.end_byte
                            ):
                                valid = False
                                break
                            dl = max(0, min(expected.total_bytes, int(item.get("downloaded_bytes", 0))))
                            restored.append(
                                SegmentProgress(
                                    index=expected.index,
                                    start_byte=expected.start_byte,
                                    end_byte=expected.end_byte,
                                    downloaded_bytes=dl,
                                    done=(dl >= expected.total_bytes),
                                )
                            )
                        if valid:
                            return restored
            except Exception:
                pass

        # Pre-allocate sparse/empty file to total_len so segments can pwrite safely
        Path(tmpfilename).parent.mkdir(parents=True, exist_ok=True)
        with open(tmpfilename, "wb") as fp:
            fp.truncate(total_len)
        return segments

    @staticmethod
    def _persist_segments(seg_meta_path: Path, total_len: int, segments: list[SegmentProgress]) -> None:
        payload = {
            "total_bytes": total_len,
            "segments": [
                {
                    "index": s.index,
                    "start_byte": s.start_byte,
                    "end_byte": s.end_byte,
                    "downloaded_bytes": s.downloaded_bytes,
                    "done": s.done,
                }
                for s in segments
            ],
        }
        tmp = seg_meta_path.with_suffix(".tmp")
        tmp.write_text(json.dumps(payload), encoding="utf-8")
        tmp.replace(seg_meta_path)

    def real_download(self, filename: str, info_dict: dict) -> bool:
        if self._is_aborted():
            raise DownloadCancelled("Descarga cancelada/pausada")

        num_segments = max(1, int(self.params.get("segmented_connections", 4)))
        if num_segments <= 1 or info_dict.get("request_data") is not None:
            return self._fallback_http(filename, info_dict)

        url = info_dict["url"]
        headers = HTTPHeaderDict({"Accept-Encoding": "identity"}, info_dict.get("http_headers"))
        if "Range" in headers:
            return self._fallback_http(filename, info_dict)

        extensions: dict = {}
        impersonate_target = self._get_impersonate_target(info_dict)
        if impersonate_target is not None:
            extensions["impersonate"] = impersonate_target

        total_len, active_url = self._probe_range_support(url, headers, extensions)
        info_dict["url"] = active_url
        if total_len is None:
            return self._fallback_http(filename, info_dict)

        tmpfilename = self.temp_name(filename)
        seg_meta_path = Path(f"{tmpfilename}.seg.json")
        continuedl = self.params.get("continuedl", True) and not self.params.get("nopart", False)
        segments = self._load_or_init_segments(tmpfilename, seg_meta_path, total_len, num_segments, continuedl)

        state_lock = threading.Lock()
        rate_lock = threading.Lock()
        url_lock = threading.Lock()
        error_event = threading.Event()
        current_url = [active_url]
        ratelimit = self.params.get("ratelimit") or 0
        start_time = time.monotonic()
        session_downloaded = 0
        last_hook_time = 0.0
        last_persist_time = 0.0
        rate_window_start = start_time
        rate_window_bytes = 0

        fd = os.open(tmpfilename, os.O_RDWR)
        try:
            self._persist_segments(seg_meta_path, total_len, segments)

            def emit_progress(force: bool = False) -> None:
                nonlocal last_hook_time, last_persist_time
                now = time.monotonic()
                with state_lock:
                    if not force and (now - last_hook_time) < 0.1:
                        return
                    last_hook_time = now
                    total_dl = sum(s.downloaded_bytes for s in segments)
                    elapsed = max(0.001, now - start_time)
                    speed = (session_downloaded / elapsed) if session_downloaded > 0 else 0.0
                    eta = int((total_len - total_dl) / speed) if speed > 0 else None
                    snapshot = [copy.copy(s) for s in segments]
                    if (now - last_persist_time) >= 1.0:
                        last_persist_time = now
                        try:
                            self._persist_segments(seg_meta_path, total_len, segments)
                        except Exception:
                            pass

                self._hook_progress(
                    {
                        "status": "downloading",
                        "filename": filename,
                        "tmpfilename": tmpfilename,
                        "downloaded_bytes": total_dl,
                        "total_bytes": total_len,
                        "speed": speed,
                        "eta": eta,
                        "elapsed": elapsed,
                        "segment_states": snapshot,
                    },
                    info_dict,
                )

            def throttle_if_needed(chunk_bytes: int) -> None:
                nonlocal rate_window_start, rate_window_bytes
                if not ratelimit or ratelimit <= 0:
                    return
                with rate_lock:
                    rate_window_bytes += chunk_bytes
                    elapsed = time.monotonic() - rate_window_start
                    expected = rate_window_bytes / float(ratelimit)
                    if expected > elapsed:
                        time.sleep(min(0.5, expected - elapsed))
                    if elapsed > 2.0:
                        rate_window_start = time.monotonic()
                        rate_window_bytes = 0

            def try_rotate_mirror(failed_url: str) -> bool:
                if self._failover_resolver is None:
                    return False
                with url_lock:
                    if current_url[0] != failed_url:
                        return True
                    alt = self._failover_resolver(failed_url, dict(headers))
                    if alt and alt != failed_url:
                        current_url[0] = alt
                        return True
                return False

            def download_segment(seg: SegmentProgress) -> None:
                nonlocal session_downloaded
                if seg.done:
                    return
                retries = 0
                while seg.start_byte + seg.downloaded_bytes <= seg.end_byte:
                    if self._is_aborted():
                        raise DownloadCancelled("Descarga cancelada/pausada")
                    if error_event.is_set():
                        return

                    with url_lock:
                        seg_url = current_url[0]

                    cur_start = seg.start_byte + seg.downloaded_bytes
                    sub_end = min(seg.end_byte, cur_start + _SUBCHUNK_BYTES - 1)
                    req_headers = HTTPHeaderDict(headers, {"Range": f"bytes={cur_start}-{sub_end}"})
                    req = Request(seg_url, None, req_headers, extensions=extensions)

                    try:
                        resp = self.ydl.urlopen(req)
                    except Exception:
                        if self._is_aborted():
                            raise DownloadCancelled("Descarga cancelada/pausada")
                        if error_event.is_set():
                            return
                        rotated = try_rotate_mirror(seg_url)
                        retries += 1
                        if retries > _MAX_RETRIES_PER_SEGMENT:
                            error_event.set()
                            raise
                        if not rotated:
                            time.sleep(0.5 * retries)
                        continue

                    try:
                        expected_end = sub_end
                        write_offset = cur_start
                        while write_offset <= expected_end:
                            if self._is_aborted():
                                raise DownloadCancelled("Descarga cancelada/pausada")
                            if error_event.is_set():
                                return
                            to_read = min(_READ_BLOCK_BYTES, expected_end - write_offset + 1)
                            data = resp.read(to_read)
                            if not data:
                                break
                            os.pwrite(fd, data, write_offset)
                            n = len(data)
                            write_offset += n
                            with state_lock:
                                seg.downloaded_bytes += n
                                session_downloaded += n
                            throttle_if_needed(n)
                            emit_progress(force=False)
                        retries = 0
                    except DownloadCancelled:
                        raise
                    except Exception:
                        if self._is_aborted():
                            raise DownloadCancelled("Descarga cancelada/pausada")
                        if error_event.is_set():
                            return
                        rotated = try_rotate_mirror(seg_url)
                        retries += 1
                        if retries > _MAX_RETRIES_PER_SEGMENT:
                            error_event.set()
                            raise
                        if not rotated:
                            time.sleep(0.5 * retries)
                    finally:
                        try:
                            resp.close()
                        except Exception:
                            pass

                with state_lock:
                    seg.done = seg.downloaded_bytes >= seg.total_bytes

            emit_progress(force=True)
            with ThreadPoolExecutor(max_workers=len(segments)) as pool:
                futures = [pool.submit(download_segment, seg) for seg in segments]
                try:
                    for fut in as_completed(futures):
                        fut.result()
                except Exception:
                    error_event.set()
                    raise

            emit_progress(force=True)
        except DownloadCancelled:
            keep = bool(self._keep_part_on_abort and self._keep_part_on_abort())
            if keep:
                try:
                    self._persist_segments(seg_meta_path, total_len, segments)
                except Exception:
                    pass
            else:
                for p in (tmpfilename, str(seg_meta_path)):
                    try:
                        if os.path.exists(p):
                            os.remove(p)
                    except OSError:
                        pass
            raise
        finally:
            try:
                os.close(fd)
            except OSError:
                pass

        try:
            if seg_meta_path.exists():
                seg_meta_path.unlink()
        except OSError:
            pass

        self.try_rename(tmpfilename, filename)
        final_size = os.path.getsize(filename) if os.path.exists(filename) else total_len
        self._hook_progress(
            {
                "status": "finished",
                "filename": filename,
                "downloaded_bytes": final_size,
                "total_bytes": final_size,
                "segment_states": segments,
            },
            info_dict,
        )
        return True
