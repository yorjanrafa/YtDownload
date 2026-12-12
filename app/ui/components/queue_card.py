"""Queue item card with progress bar, per-segment visualization bar, speed/ETA, and actions."""

from __future__ import annotations

import tkinter as tk
from typing import Callable, Optional

import customtkinter as ctk

from app.models import DownloadJob, JobStatus, SegmentProgress
from app.ui import theme
from app.utils.formatting import format_bytes, format_eta, format_speed


class SegmentStrip(tk.Canvas):
    """Lightweight horizontal canvas displaying progress of each parallel HTTP segment."""

    def __init__(self, master, height: int = 8, **kwargs) -> None:
        super().__init__(master, height=height, highlightthickness=0, bd=0, **kwargs)
        self._segments: list[SegmentProgress] = []
        self._bg_hex = theme.pick_color(theme.BG_ELEVATED)
        self.configure(bg=self._bg_hex)
        self.bind("<Configure>", lambda _e: self.redraw())

    def set_segments(self, segments: list[SegmentProgress]) -> None:
        self._segments = segments
        self.redraw()

    def redraw(self) -> None:
        self.delete("all")
        bg_hex = theme.pick_color(theme.BG_ELEVATED)
        self.configure(bg=bg_hex)
        width = max(1, self.winfo_width())
        height = max(1, self.winfo_height())

        if not self._segments:
            return

        n = len(self._segments)
        gap = 3 if n > 1 else 0
        usable = max(1, width - gap * (n - 1))
        seg_w = usable / n

        fill_active = theme.pick_color(theme.ACCENT_PRIMARY)
        fill_track = theme.pick_color(theme.BORDER_SUBTLE)

        for idx, seg in enumerate(self._segments):
            x0 = idx * (seg_w + gap)
            x1 = x0 + seg_w
            self.create_rectangle(x0, 0, x1, height, fill=fill_track, outline="")
            frac = seg.fraction
            if frac > 0:
                self.create_rectangle(x0, 0, x0 + seg_w * frac, height, fill=fill_active, outline="")


class QueueCard(ctk.CTkFrame):
    """Interactive card displaying live download status, segments, metrics, and controls."""

    THUMB_SIZE = (112, 63)

    def __init__(
        self,
        master,
        job: DownloadJob,
        on_pause: Callable[[str], None],
        on_resume: Callable[[str], None],
        on_cancel: Callable[[str], None],
        on_retry: Callable[[str], None],
        on_remove: Callable[[str], None],
        on_move_up: Callable[[str], None],
        on_move_down: Callable[[str], None],
        on_open_file: Callable[[str], None],
        on_open_folder: Callable[[str], None],
        on_show_error: Optional[Callable[[DownloadJob], None]] = None,
    ) -> None:
        super().__init__(
            master,
            fg_color=theme.BG_CARD,
            border_width=1,
            border_color=theme.BORDER_SUBTLE,
            corner_radius=10,
        )
        self._job = job
        self.job_id = job.id
        self._file_path: Optional[str] = job.file_path
        self._thumb_path_loaded: Optional[str] = None
        self._thumb_ref: Optional[ctk.CTkImage] = None
        self._last_mode: Optional[str] = None

        self._on_pause = on_pause
        self._on_resume = on_resume
        self._on_cancel = on_cancel
        self._on_retry = on_retry
        self._on_remove = on_remove
        self._on_move_up = on_move_up
        self._on_move_down = on_move_down
        self._on_open_file = on_open_file
        self._on_open_folder = on_open_folder
        self._on_show_error = on_show_error

        self.grid_columnconfigure(1, weight=1)

        self.thumb_label = ctk.CTkLabel(
            self,
            text="MEDIA",
            width=self.THUMB_SIZE[0],
            height=self.THUMB_SIZE[1],
            fg_color=theme.BG_ELEVATED,
            text_color=theme.TEXT_MUTED,
            font=theme.font_small(bold=True),
            corner_radius=6,
        )
        self.thumb_label.grid(row=0, column=0, rowspan=4, padx=12, pady=12, sticky="nw")

        # Header: title + status badge
        header = ctk.CTkFrame(self, fg_color="transparent")
        header.grid(row=0, column=1, padx=(0, 12), pady=(10, 2), sticky="ew")
        header.grid_columnconfigure(0, weight=1)

        self.title_label = ctk.CTkLabel(
            header,
            text=job.title,
            font=theme.font_body(bold=True),
            text_color=theme.TEXT_PRIMARY,
            anchor="w",
        )
        self.title_label.grid(row=0, column=0, sticky="ew")

        self.status_badge = ctk.CTkLabel(
            header,
            text="",
            font=theme.font_small(bold=True),
            corner_radius=6,
            padx=8,
            pady=2,
        )
        self.status_badge.grid(row=0, column=1, padx=(8, 0), sticky="e")

        # Subtitle: format, quality, segments
        self.spec_label = ctk.CTkLabel(
            self,
            text="",
            font=theme.font_small(),
            text_color=theme.TEXT_SECONDARY,
            anchor="w",
        )
        self.spec_label.grid(row=1, column=1, padx=(0, 12), pady=(0, 4), sticky="ew")

        # Main progress bar + segment visualization strip
        self.progress_bar = ctk.CTkProgressBar(
            self,
            height=8,
            progress_color=theme.ACCENT_PRIMARY,
            fg_color=theme.BG_ELEVATED,
        )
        self.progress_bar.grid(row=2, column=1, padx=(0, 12), pady=(2, 3), sticky="ew")

        self.segment_strip = SegmentStrip(self, height=6)
        self.segment_strip.grid(row=3, column=1, padx=(0, 12), pady=(0, 4), sticky="ew")

        # Bottom row: metrics on left, action buttons on right
        footer = ctk.CTkFrame(self, fg_color="transparent")
        footer.grid(row=4, column=0, columnspan=2, padx=12, pady=(2, 10), sticky="ew")
        footer.grid_columnconfigure(0, weight=1)

        self.metrics_label = ctk.CTkLabel(
            footer,
            text="",
            font=theme.font_mono(11),
            text_color=theme.TEXT_SECONDARY,
            anchor="w",
        )
        self.metrics_label.grid(row=0, column=0, sticky="w")

        self.actions_frame = ctk.CTkFrame(footer, fg_color="transparent")
        self.actions_frame.grid(row=0, column=1, sticky="e")

        self.update_from_job(job)

    def update_from_job(self, job: DownloadJob) -> None:
        self._job = job
        self._file_path = job.file_path
        if job.thumbnail_path and job.thumbnail_path != self._thumb_path_loaded:
            img = theme.load_ctk_thumbnail(job.thumbnail_path, self.THUMB_SIZE)
            if img is not None:
                self._thumb_ref = img
                self._thumb_path_loaded = job.thumbnail_path
                self.thumb_label.configure(image=img, text="")

        self.title_label.configure(text=job.title or job.request.url)
        qual = job.request.quality if job.request.media_type == "video" else "Audio"
        self.spec_label.configure(
            text=f"{job.request.output_format.upper()}  ·  {qual}  ·  {job.request.segments} segmentos paralelos"
        )

        color = theme.STATUS_COLORS.get(job.status, theme.TEXT_SECONDARY)
        self.status_badge.configure(
            text=theme.STATUS_LABELS.get(job.status, job.status.value),
            text_color=color,
            fg_color=theme.BG_ELEVATED,
        )

        self.progress_bar.set(min(1.0, max(0.0, job.progress)))
        self.segment_strip.set_segments(job.segment_states)

        if job.status == JobStatus.DOWNLOADING:
            dl_txt = format_bytes(job.downloaded_bytes)
            tot_txt = format_bytes(job.total_bytes)
            spd_txt = format_speed(job.speed_bps)
            eta_txt = format_eta(job.eta_seconds)
            self.metrics_label.configure(
                text=f"{job.progress * 100:.1f}%  |  {dl_txt} / {tot_txt}  |  {spd_txt}  |  ETA {eta_txt}"
            )
        elif job.status == JobStatus.COMPLETED:
            self.metrics_label.configure(text=f"Completado  |  {format_bytes(job.total_bytes)}")
        else:
            self.metrics_label.configure(text=job.status_text)

        self._rebuild_actions_if_needed(job.status)

    def _rebuild_actions_if_needed(self, status: JobStatus) -> None:
        if status == JobStatus.PENDING:
            mode = "pending"
        elif status.is_active:
            mode = "active"
        elif status == JobStatus.PAUSED:
            mode = "paused"
        elif status == JobStatus.COMPLETED:
            mode = "completed"
        else:
            mode = "failed"

        if mode == self._last_mode:
            return
        self._last_mode = mode

        for child in self.actions_frame.winfo_children():
            child.destroy()

        btn_kwargs = {"height": 26, "corner_radius": 6, "font": theme.font_small(bold=True)}

        if mode == "pending":
            self._add_btn("↑", 28, theme.BTN_SECONDARY, theme.BTN_SECONDARY_HOVER, lambda: self._on_move_up(self.job_id), btn_kwargs)
            self._add_btn("↓", 28, theme.BTN_SECONDARY, theme.BTN_SECONDARY_HOVER, lambda: self._on_move_down(self.job_id), btn_kwargs)
            self._add_btn("Pausar", 68, theme.BTN_SECONDARY, theme.BTN_SECONDARY_HOVER, lambda: self._on_pause(self.job_id), btn_kwargs)
            self._add_btn("Cancelar", 74, theme.BTN_DANGER, theme.BTN_DANGER_HOVER, lambda: self._on_cancel(self.job_id), btn_kwargs, text_color="white")
        elif mode == "active":
            self._add_btn("Pausar", 70, theme.BTN_SECONDARY, theme.BTN_SECONDARY_HOVER, lambda: self._on_pause(self.job_id), btn_kwargs)
            self._add_btn("Cancelar", 74, theme.BTN_DANGER, theme.BTN_DANGER_HOVER, lambda: self._on_cancel(self.job_id), btn_kwargs, text_color="white")
        elif mode == "paused":
            self._add_btn("Reanudar", 80, theme.ACCENT_PRIMARY, theme.ACCENT_HOVER, lambda: self._on_resume(self.job_id), btn_kwargs, text_color="white")
            self._add_btn("Cancelar", 74, theme.BTN_DANGER, theme.BTN_DANGER_HOVER, lambda: self._on_cancel(self.job_id), btn_kwargs, text_color="white")
        elif mode == "completed":
            self._add_btn("Abrir", 64, theme.ACCENT_PRIMARY, theme.ACCENT_HOVER, lambda: self._file_path and self._on_open_file(self._file_path), btn_kwargs, text_color="white")
            self._add_btn("Carpeta", 70, theme.BTN_SECONDARY, theme.BTN_SECONDARY_HOVER, lambda: self._file_path and self._on_open_folder(self._file_path), btn_kwargs)
            self._add_btn("Quitar", 64, theme.BTN_SECONDARY, theme.BTN_SECONDARY_HOVER, lambda: self._on_remove(self.job_id), btn_kwargs)
        else:
            if self._on_show_error and self._job.error_message:
                self._add_btn("Detalle", 68, theme.BTN_SECONDARY, theme.BTN_SECONDARY_HOVER, lambda: self._on_show_error(self._job), btn_kwargs)
            self._add_btn("Reintentar", 82, theme.ACCENT_PRIMARY, theme.ACCENT_HOVER, lambda: self._on_retry(self.job_id), btn_kwargs, text_color="white")
            self._add_btn("Quitar", 64, theme.BTN_SECONDARY, theme.BTN_SECONDARY_HOVER, lambda: self._on_remove(self.job_id), btn_kwargs)

    def _add_btn(self, text: str, width: int, fg, hover, cmd, base_kwargs: dict, text_color=None) -> None:
        kwargs = {
            **base_kwargs,
            "text": text,
            "width": width,
            "fg_color": fg,
            "hover_color": hover,
            "command": cmd,
        }
        if text_color is not None:
            kwargs["text_color"] = text_color
        else:
            kwargs["text_color"] = theme.TEXT_PRIMARY
        ctk.CTkButton(self.actions_frame, **kwargs).pack(side="left", padx=(4, 0))

