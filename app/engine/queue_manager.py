"""Concurrent download queue manager with pause, resume, cancel, retry, and history persistence."""

from __future__ import annotations

from dataclasses import dataclass, replace
import os
from pathlib import Path
import threading
import time
from typing import Callable, Optional

from yt_dlp.utils import DownloadCancelled

from app.engine.extractor import download_thumbnail, extract_video_thumbnail
from app.engine.ytdlp_adapter import (
    SmartYoutubeDL,
    build_ydl_opts,
    download_direct_http,
    is_direct_bypass_eligible,
    is_youtube_url,
    resolve_final_filepath,
)
from app.utils.formatting import is_generic_media_title, pick_preferred_resource_title, resolve_collision_path
from app.models import (
    DownloadJob,
    DownloadRequest,
    HistoryEntry,
    JobStatus,
    PlaylistItem,
    VideoMetadata,
    utc_now_iso,
)
from app.storage.history_repo import HistoryRepository
from app.storage.queue_repo import QueueRepository
from app.utils.system import send_notification


QueueListener = Callable[[str, Optional[DownloadJob]], None]
DownloadRunner = Callable[[DownloadJob, "_JobControl", Callable[[dict], None], Callable[[dict], None]], tuple[Optional[str], Optional[int], str]]


@dataclass
class _JobControl:
    abort_event: threading.Event
    keep_part: bool = True


class QueueManager:
    """Thread-safe scheduler orchestrating concurrent downloads and persistence."""

    def __init__(
        self,
        history_repo: HistoryRepository,
        queue_repo: QueueRepository,
        max_concurrent: int = 2,
        desktop_notifications: bool = True,
        runner: Optional[DownloadRunner] = None,
    ) -> None:
        self.history_repo = history_repo
        self.queue_repo = queue_repo
        self.max_concurrent = max(1, min(4, int(max_concurrent)))
        self.desktop_notifications = desktop_notifications
        self._runner = runner or self._default_run_job

        self._lock = threading.RLock()
        self._jobs: dict[str, DownloadJob] = {}
        self._order: list[str] = []
        self._controls: dict[str, _JobControl] = {}
        self._listeners: list[QueueListener] = []
        self._last_emit: dict[str, float] = {}
        self._shutdown = False

        self._restore_previous_jobs()

    def _restore_previous_jobs(self) -> None:
        for job in self.queue_repo.load_restorable_jobs():
            self._jobs[job.id] = job
            self._order.append(job.id)

    def subscribe(self, listener: QueueListener) -> None:
        with self._lock:
            if listener not in self._listeners:
                self._listeners.append(listener)

    def _emit(self, event: str, job: Optional[DownloadJob], throttle: bool = False) -> None:
        now = time.monotonic()
        if throttle and job is not None:
            with self._lock:
                prev = self._last_emit.get(job.id, 0.0)
                if (now - prev) < 0.12:
                    return
                self._last_emit[job.id] = now

        with self._lock:
            listeners = list(self._listeners)
        for listener in listeners:
            try:
                listener(event, job)
            except Exception:
                pass

    def list_jobs(self) -> list[DownloadJob]:
        with self._lock:
            return [self._jobs[jid] for jid in self._order if jid in self._jobs]

    def active_count(self) -> int:
        with self._lock:
            return sum(1 for j in self._jobs.values() if j.status.is_active)

    def pending_or_active_count(self) -> int:
        with self._lock:
            return sum(
                1 for j in self._jobs.values() if j.status in {JobStatus.PENDING, JobStatus.FETCHING_INFO, JobStatus.DOWNLOADING, JobStatus.MERGING}
            )

    def total_active_speed_bps(self) -> float:
        with self._lock:
            return sum(j.speed_bps for j in self._jobs.values() if j.status == JobStatus.DOWNLOADING)

    def has_active_url(self, url: str) -> bool:
        target = (url or "").strip()
        if not target:
            return False
        with self._lock:
            return any(
                j.request.url == target and not j.status.is_terminal
                for j in self._jobs.values()
            )

    def set_max_concurrent(self, value: int) -> None:
        with self._lock:
            self.max_concurrent = max(1, min(4, int(value)))
        self._schedule()

    def set_desktop_notifications(self, enabled: bool) -> None:
        with self._lock:
            self.desktop_notifications = bool(enabled)

    def enqueue(
        self,
        request: DownloadRequest,
        metadata: Optional[VideoMetadata] = None,
        priority: int = 0,
    ) -> DownloadJob:
        job = DownloadJob(
            request=request,
            video_id=metadata.video_id if metadata else "",
            title=metadata.title if metadata else request.url,
            channel=metadata.channel if metadata else "",
            duration_sec=metadata.duration_sec if metadata else None,
            thumbnail_path=metadata.thumbnail_path if metadata else None,
            status=JobStatus.PENDING,
            status_text="En cola",
            priority=priority,
        )
        with self._lock:
            self._jobs[job.id] = job
            self._order.append(job.id)
            self._sort_order_locked()
            self.queue_repo.save_job(job)

        self._emit("added", job)
        if not job.thumbnail_path and metadata and metadata.thumbnail_url:
            safe_headers = {
                k: v
                for k, v in (request.http_headers or {}).items()
                if k.lower() in {"referer", "user-agent"}
            }
            self._hydrate_thumbnail_async(
                job.id,
                metadata.thumbnail_url,
                metadata.video_id or job.id,
                safe_headers,
            )
        self._schedule()
        return job

    def _hydrate_thumbnail_async(
        self,
        job_id: str,
        thumbnail_url: str,
        cache_key: str,
        headers: dict[str, str],
    ) -> None:
        def worker() -> None:
            with self._lock:
                if self._shutdown:
                    return
            thumb_path = download_thumbnail(thumbnail_url, cache_key, headers=headers)
            if not thumb_path:
                return
            updated_job: Optional[DownloadJob] = None
            with self._lock:
                if self._shutdown:
                    return
                job = self._jobs.get(job_id)
                if job is not None:
                    if not job.thumbnail_path:
                        job.thumbnail_path = thumb_path
                        updated_job = job
                        if job.status in {JobStatus.PENDING, JobStatus.PAUSED}:
                            try:
                                self.queue_repo.save_job(job)
                            except Exception:
                                pass
                        if job.status.is_terminal:
                            try:
                                self._record_history_locked(job)
                            except Exception:
                                pass
                else:
                    try:
                        entry = self.history_repo.get(job_id)
                        if entry and not entry.thumbnail_path:
                            entry.thumbnail_path = thumb_path
                            self.history_repo.upsert(entry)
                    except Exception:
                        pass
            if updated_job is not None:
                self._emit("updated", updated_job)

        threading.Thread(
            target=worker,
            daemon=True,
            name=f"thumb-{job_id[:8]}",
        ).start()

    def enqueue_playlist(
        self,
        items: list[PlaylistItem],
        base_request: DownloadRequest,
    ) -> list[DownloadJob]:
        created: list[DownloadJob] = []
        for item in items:
            req = DownloadRequest(
                url=item.url,
                media_type=base_request.media_type,
                output_format=base_request.output_format,
                quality=base_request.quality,
                audio_quality=base_request.audio_quality,
                segments=base_request.segments,
                output_dir=base_request.output_dir,
                filename_template=base_request.filename_template,
                embed_thumbnail=base_request.embed_thumbnail,
                embed_metadata=base_request.embed_metadata,
                download_subtitles=base_request.download_subtitles,
                subtitle_lang=base_request.subtitle_lang,
                speed_limit_kbps=base_request.speed_limit_kbps,
                collision_policy=base_request.collision_policy,
                sponsorblock_remove=base_request.sponsorblock_remove,
            )
            thumb_path = download_thumbnail(item.thumbnail_url, item.video_id)
            meta = VideoMetadata(
                video_id=item.video_id,
                url=item.url,
                title=item.title,
                channel=item.channel,
                duration_sec=item.duration_sec,
                thumbnail_url=item.thumbnail_url,
                thumbnail_path=thumb_path,
            )
            created.append(self.enqueue(req, metadata=meta))
        return created

    def _sort_order_locked(self) -> None:
        # Keep active/completed in place, order pending/paused by (-priority, created_at)
        pending_ids = [jid for jid in self._order if self._jobs[jid].status == JobStatus.PENDING]
        other_ids = [jid for jid in self._order if self._jobs[jid].status != JobStatus.PENDING]
        pending_ids.sort(key=lambda jid: (-self._jobs[jid].priority, self._jobs[jid].created_at))
        active_ids = [jid for jid in other_ids if self._jobs[jid].status.is_active]
        rest_ids = [jid for jid in other_ids if not self._jobs[jid].status.is_active]
        self._order = active_ids + pending_ids + rest_ids

    def pause_job(self, job_id: str) -> None:
        with self._lock:
            job = self._jobs.get(job_id)
            if not job:
                return
            if job.status == JobStatus.PENDING:
                job.status = JobStatus.PAUSED
                job.status_text = "Pausado"
                job.speed_bps = 0.0
                self.queue_repo.save_job(job)
                self._emit("updated", job)
                return
            if job.status.is_active:
                ctrl = self._controls.get(job_id)
                if ctrl:
                    ctrl.keep_part = True
                    ctrl.abort_event.set()
                job.status_text = "Pausando..."
                self._emit("updated", job)

    def resume_job(self, job_id: str) -> None:
        with self._lock:
            job = self._jobs.get(job_id)
            if not job or job.status != JobStatus.PAUSED:
                return
            job.status = JobStatus.PENDING
            job.status_text = "En cola (reanudando)"
            job.error_message = None
            self.queue_repo.save_job(job)
            self._sort_order_locked()
        self._emit("updated", job)
        self._schedule()

    def cancel_job(self, job_id: str) -> None:
        with self._lock:
            job = self._jobs.get(job_id)
            if not job:
                return
            if job.status in {JobStatus.PENDING, JobStatus.PAUSED, JobStatus.ERROR}:
                job.status = JobStatus.CANCELLED
                job.status_text = "Cancelado"
                job.speed_bps = 0.0
                self.queue_repo.delete_job(job_id)
                self._emit("updated", job)
                return
            if job.status.is_active:
                ctrl = self._controls.get(job_id)
                if ctrl:
                    ctrl.keep_part = False
                    ctrl.abort_event.set()
                job.status_text = "Cancelando..."
                self._emit("updated", job)

    def retry_job(self, job_id: str) -> None:
        with self._lock:
            job = self._jobs.get(job_id)
            if not job or job.status not in {JobStatus.ERROR, JobStatus.CANCELLED}:
                return
            job.status = JobStatus.PENDING
            job.progress = 0.0
            job.downloaded_bytes = 0
            job.speed_bps = 0.0
            job.eta_seconds = None
            job.segment_states = []
            job.error_message = None
            job.status_text = "En cola (reintento)"
            self.queue_repo.save_job(job)
            self._sort_order_locked()
        self._emit("updated", job)
        self._schedule()

    def move_priority(self, job_id: str, delta: int) -> None:
        with self._lock:
            job = self._jobs.get(job_id)
            if not job or job.status != JobStatus.PENDING:
                return
            job.priority += delta
            self._sort_order_locked()
            self.queue_repo.save_job(job)
        self._emit("reordered", job)

    def remove_job(self, job_id: str) -> None:
        with self._lock:
            job = self._jobs.get(job_id)
            if not job or job.status.is_active:
                return
            self._jobs.pop(job_id, None)
            if job_id in self._order:
                self._order.remove(job_id)
            self.queue_repo.delete_job(job_id)
        self._emit("removed", job)

    def pause_all(self) -> None:
        for job in self.list_jobs():
            if job.status == JobStatus.PENDING or job.status.is_active:
                self.pause_job(job.id)

    def resume_all(self) -> None:
        for job in self.list_jobs():
            if job.status == JobStatus.PAUSED:
                self.resume_job(job.id)

    def clear_finished(self) -> None:
        for job in self.list_jobs():
            if job.status.is_terminal:
                self.remove_job(job.id)

    def shutdown(self) -> None:
        """Gracefully pause active jobs and persist unfinished state on app exit."""
        with self._lock:
            self._shutdown = True
            for jid, ctrl in list(self._controls.items()):
                ctrl.keep_part = True
                ctrl.abort_event.set()
                job = self._jobs.get(jid)
                if job and job.status.is_active:
                    job.status = JobStatus.PAUSED
                    job.status_text = "Pausado"
                    self.queue_repo.save_job(job)

    def _schedule(self) -> None:
        to_start: list[tuple[DownloadJob, _JobControl]] = []
        with self._lock:
            if self._shutdown:
                return
            running = self.active_count()
            for jid in self._order:
                if running >= self.max_concurrent:
                    break
                job = self._jobs[jid]
                if job.status == JobStatus.PENDING:
                    ctrl = _JobControl(abort_event=threading.Event(), keep_part=True)
                    self._controls[job.id] = ctrl
                    job.status = JobStatus.FETCHING_INFO
                    job.status_text = "Preparando descarga..."
                    running += 1
                    to_start.append((job, ctrl))

        for job, ctrl in to_start:
            self._emit("updated", job)
            threading.Thread(
                target=self._execute_job,
                args=(job, ctrl),
                daemon=True,
                name=f"dl-{job.id[:8]}",
            ).start()

    def _execute_job(self, job: DownloadJob, ctrl: _JobControl) -> None:
        phase_state = {"dual": False, "video_total": 0, "video_done": False}

        def on_progress(data: dict) -> None:
            status = data.get("status")
            with self._lock:
                if status == "downloading":
                    job.status = JobStatus.DOWNLOADING
                    downloaded = int(data.get("downloaded_bytes") or 0)
                    total = data.get("total_bytes") or data.get("total_bytes_estimate")
                    info_d = data.get("info_dict") or {}
                    vcodec = info_d.get("vcodec")
                    acodec = info_d.get("acodec")
                    is_video_only = vcodec not in (None, "none") and acodec == "none"
                    is_audio_only = vcodec == "none" and acodec not in (None, "none")

                    if is_video_only:
                        phase_state["dual"] = True
                        if total:
                            phase_state["video_total"] = int(total)
                            frac = min(1.0, max(0.0, downloaded / float(total)))
                            job.progress = max(job.progress, frac * 0.85)
                            job.total_bytes = int(total)
                        job.downloaded_bytes = downloaded
                        phase_label = "Video"
                    elif is_audio_only and phase_state["dual"]:
                        phase_state["video_done"] = True
                        v_tot = phase_state["video_total"]
                        if total:
                            frac = min(1.0, max(0.0, downloaded / float(total)))
                            job.progress = max(job.progress, 0.85 + frac * 0.13)
                            job.total_bytes = v_tot + int(total)
                        job.downloaded_bytes = v_tot + downloaded
                        phase_label = "Audio"
                    else:
                        if total:
                            frac = min(1.0, max(0.0, downloaded / float(total)))
                            job.progress = max(job.progress, frac * 0.98)
                            job.total_bytes = int(total)
                        job.downloaded_bytes = downloaded
                        phase_label = "Audio" if (job.request.media_type == "audio" or is_audio_only) else "Video"

                    job.speed_bps = float(data.get("speed") or 0.0)
                    eta = data.get("eta")
                    job.eta_seconds = int(eta) if eta is not None else None
                    segs = data.get("segment_states")
                    if segs is not None:
                        job.segment_states = segs

                    pct_text = f"{job.progress * 100:.1f}%" if job.total_bytes else "..."
                    seg_note = f" ({len(job.segment_states)} seg)" if len(job.segment_states) > 1 else ""
                    job.status_text = f"Descargando {phase_label}{seg_note} · {pct_text}"
                elif status == "finished":
                    job.speed_bps = 0.0
                    job.eta_seconds = 0
                    if phase_state["dual"] and not phase_state["video_done"]:
                        phase_state["video_done"] = True
                        job.progress = max(job.progress, 0.85)
                        job.status_text = "Video listo · preparando audio..."
                    else:
                        job.progress = max(job.progress, 0.98)
                        job.status_text = "Procesando archivo..."
            self._emit("updated", job, throttle=(status == "downloading"))

        def on_postprocess(data: dict) -> None:
            if data.get("status") == "started":
                with self._lock:
                    job.status = JobStatus.MERGING
                    job.progress = max(job.progress, 0.98)
                    job.speed_bps = 0.0
                    job.status_text = "Combinando / convirtiendo con FFmpeg..."
                self._emit("updated", job)

        try:
            final_path, file_size, resolved_title = self._runner(job, ctrl, on_progress, on_postprocess)
            with self._lock:
                need_fallback_thumb = not bool(job.thumbnail_path)
                thumb_key = job.video_id or job.id
            fallback_thumb = (
                extract_video_thumbnail(final_path, thumb_key)
                if need_fallback_thumb and final_path
                else None
            )
            with self._lock:
                if fallback_thumb and not job.thumbnail_path:
                    job.thumbnail_path = fallback_thumb
                job.title = resolved_title or job.title
                job.file_path = final_path
                job.total_bytes = file_size or job.total_bytes
                job.downloaded_bytes = file_size or job.downloaded_bytes
                job.progress = 1.0
                job.speed_bps = 0.0
                job.eta_seconds = 0
                job.status = JobStatus.COMPLETED
                job.status_text = "Completado"
                job.completed_at = utc_now_iso()
                self.queue_repo.delete_job(job.id)
                self._record_history_locked(job)

            if self.desktop_notifications:
                send_notification("Descarga completada", job.title)
            self._emit("completed", job)
        except DownloadCancelled:
            with self._lock:
                if ctrl.keep_part:
                    job.status = JobStatus.PAUSED
                    job.status_text = "Pausado"
                    job.speed_bps = 0.0
                    self.queue_repo.save_job(job)
                else:
                    job.status = JobStatus.CANCELLED
                    job.status_text = "Cancelado"
                    job.speed_bps = 0.0
                    self.queue_repo.delete_job(job.id)
            self._emit("updated", job)
        except Exception as exc:
            with self._lock:
                job.status = JobStatus.ERROR
                job.speed_bps = 0.0
                job.error_message = str(exc)
                job.status_text = f"Error: {str(exc)[:80]}"
                job.completed_at = utc_now_iso()
                self.queue_repo.delete_job(job.id)
                self._record_history_locked(job)
            self._emit("error", job)
        finally:
            with self._lock:
                self._controls.pop(job.id, None)
            self._schedule()

    def _record_history_locked(self, job: DownloadJob) -> None:
        size = job.total_bytes
        if job.file_path and os.path.exists(job.file_path):
            size = os.path.getsize(job.file_path)
        self.history_repo.upsert(
            HistoryEntry(
                id=job.id,
                video_id=job.video_id,
                url=job.request.url,
                title=job.title or job.request.url,
                channel=job.channel,
                duration_sec=job.duration_sec,
                media_type=job.request.media_type,
                output_format=job.request.output_format,
                quality=job.request.quality,
                segments_used=job.request.segments,
                file_path=job.file_path,
                file_size_bytes=size,
                thumbnail_path=job.thumbnail_path,
                status=job.status.value,
                error_message=job.error_message,
                created_at=job.created_at,
                completed_at=job.completed_at,
            )
        )

    @staticmethod
    def _default_run_job(
        job: DownloadJob,
        ctrl: _JobControl,
        on_progress: Callable[[dict], None],
        on_postprocess: Callable[[dict], None],
    ) -> tuple[Optional[str], Optional[int], str]:
        def abort_wrapped_progress(data: dict) -> None:
            if ctrl.abort_event.is_set():
                raise DownloadCancelled("Descarga detenida por usuario")
            on_progress(data)

        if is_direct_bypass_eligible(job.request):
            return download_direct_http(
                job.request,
                title_hint=job.title if job.title != job.request.url else "",
                abort_check=ctrl.abort_event.is_set,
                keep_part_on_abort=lambda: ctrl.keep_part,
                progress_hook=abort_wrapped_progress,
            )

        has_cookie = any(k.lower() == "cookie" for k in (job.request.http_headers or {}))
        is_yt = is_youtube_url(job.request.url)
        cookieless_headers = {
            k: v
            for k, v in (job.request.http_headers or {}).items()
            if k.lower() not in {"cookie", "user-agent"}
        }
        cookieless_req = replace(job.request, http_headers=cookieless_headers)

        def _run_ydl(active_req: DownloadRequest) -> tuple[Optional[str], Optional[int], str]:
            opts = build_ydl_opts(
                active_req,
                progress_hook=abort_wrapped_progress,
                postprocessor_hook=on_postprocess,
            )
            with SmartYoutubeDL(
                opts,
                abort_check=ctrl.abort_event.is_set,
                keep_part_on_abort=lambda: ctrl.keep_part,
            ) as ydl:
                info = ydl.extract_info(active_req.url, download=False)
                if not info:
                    raise RuntimeError("No se pudo obtener información del enlace.")
                custom_title = pick_preferred_resource_title(
                    job.title,
                    stream_url=active_req.url,
                    referer_url=(active_req.http_headers or {}).get("Referer", ""),
                )
                if not job.thumbnail_path and info.get("thumbnail"):
                    vid = str(info.get("id") or job.id)
                    job.thumbnail_path = download_thumbnail(
                        info.get("thumbnail"),
                        vid,
                        headers=active_req.http_headers,
                    )
                    job.video_id = str(info.get("id") or job.video_id)
                    job.channel = info.get("uploader") or info.get("channel") or job.channel
                    job.duration_sec = info.get("duration") or job.duration_sec
                    if job.thumbnail_path:
                        on_progress({"status": "metadata"})

                if info.get("_type") == "playlist":
                    info = ydl.extract_info(active_req.url, download=True)
                else:
                    ie_title = str(info.get("title") or "").strip()
                    extractor_key = str(info.get("extractor_key") or info.get("extractor") or "").lower()
                    if custom_title and (is_generic_media_title(ie_title) or extractor_key == "generic"):
                        info["title"] = custom_title
                        info.pop("_filename", None)
                    expected = resolve_final_filepath(ydl, info, active_req)
                    if expected and Path(expected).exists():
                        resolved_target, should_dl = resolve_collision_path(
                            expected,
                            active_req.collision_policy,
                        )
                        if not should_dl:
                            size = Path(expected).stat().st_size
                            return expected, size, info.get("title") or job.title
                        if active_req.collision_policy == "auto_rename" and str(resolved_target) != expected:
                            ydl.params["outtmpl"]["default"] = str(resolved_target.with_suffix(".%(ext)s"))
                    ydl.process_ie_result(info, download=True)

                final_path = resolve_final_filepath(ydl, info, active_req)
                size = os.path.getsize(final_path) if final_path and os.path.exists(final_path) else None
                raw_info_title = str((info or {}).get("title") or "").strip()
                if custom_title and is_generic_media_title(raw_info_title):
                    title = custom_title
                else:
                    title = raw_info_title or custom_title or job.title
                return final_path, size, title

        # Public YouTube videos work reliably without browser cookies/UA; only attach cookies if gated.
        if is_yt and has_cookie:
            try:
                return _run_ydl(cookieless_req)
            except DownloadCancelled:
                raise
            except Exception as exc:
                msg = str(exc).lower()
                needs_auth = any(
                    tok in msg
                    for tok in ("sign in", "login", "age", "members", "private", "bot", "cookies")
                )
                if not needs_auth:
                    raise
                return _run_ydl(job.request)

        try:
            return _run_ydl(job.request)
        except DownloadCancelled:
            raise
        except Exception:
            if has_cookie and not is_yt:
                return _run_ydl(cookieless_req)
            raise

