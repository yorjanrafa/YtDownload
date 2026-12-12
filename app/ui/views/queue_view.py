"""Queue view displaying active, pending, paused, and finished download cards."""

from __future__ import annotations

from typing import Callable

import customtkinter as ctk

from app.config import MAX_CONCURRENT_OPTIONS
from app.engine.queue_manager import QueueManager
from app.models import DownloadJob
from app.ui import theme
from app.ui.components.error_dialog import show_error_detail_dialog
from app.ui.components.queue_card import QueueCard
from app.utils.system import open_file, open_in_folder


class QueueView(ctk.CTkFrame):
    """Live download queue manager view with global actions and concurrency control."""

    def __init__(
        self,
        master,
        queue_manager: QueueManager,
        on_concurrency_change: Callable[[int], None],
    ) -> None:
        super().__init__(master, fg_color="transparent")
        self.queue_manager = queue_manager
        self._on_concurrency_change = on_concurrency_change
        self._cards: dict[str, QueueCard] = {}

        self.grid_columnconfigure(0, weight=1)
        self.grid_rowconfigure(2, weight=1)
        self._build_ui()
        self.refresh_all()

    def _build_ui(self) -> None:
        header = ctk.CTkFrame(self, fg_color="transparent")
        header.grid(row=0, column=0, padx=24, pady=(20, 10), sticky="ew")
        header.grid_columnconfigure(0, weight=1)

        ctk.CTkLabel(
            header,
            text="Cola de descargas",
            font=theme.font_title(),
            text_color=theme.TEXT_PRIMARY,
            anchor="w",
        ).grid(row=0, column=0, sticky="w")

        self.summary_label = ctk.CTkLabel(
            header,
            text="0 en cola",
            font=theme.font_small(),
            text_color=theme.TEXT_SECONDARY,
            anchor="w",
        )
        self.summary_label.grid(row=1, column=0, sticky="w")

        toolbar = ctk.CTkFrame(
            self,
            fg_color=theme.BG_CARD,
            border_width=1,
            border_color=theme.BORDER_SUBTLE,
            corner_radius=10,
        )
        toolbar.grid(row=1, column=0, padx=24, pady=(0, 12), sticky="ew")
        toolbar.grid_columnconfigure(3, weight=1)

        btn_cfg = {"height": 32, "corner_radius": 7, "font": theme.font_small(bold=True)}

        ctk.CTkButton(
            toolbar,
            text="Pausar todo",
            width=102,
            fg_color=theme.BTN_SECONDARY,
            hover_color=theme.BTN_SECONDARY_HOVER,
            text_color=theme.TEXT_PRIMARY,
            command=self.queue_manager.pause_all,
            **btn_cfg,
        ).grid(row=0, column=0, padx=(10, 6), pady=10)

        ctk.CTkButton(
            toolbar,
            text="Reanudar todo",
            width=112,
            fg_color=theme.ACCENT_PRIMARY,
            hover_color=theme.ACCENT_HOVER,
            text_color="white",
            command=self.queue_manager.resume_all,
            **btn_cfg,
        ).grid(row=0, column=1, padx=(0, 6), pady=10)

        ctk.CTkButton(
            toolbar,
            text="Limpiar terminadas",
            width=136,
            fg_color=theme.BTN_SECONDARY,
            hover_color=theme.BTN_SECONDARY_HOVER,
            text_color=theme.TEXT_PRIMARY,
            command=self.queue_manager.clear_finished,
            **btn_cfg,
        ).grid(row=0, column=2, padx=(0, 6), pady=10)

        conc_frame = ctk.CTkFrame(toolbar, fg_color="transparent")
        conc_frame.grid(row=0, column=3, padx=10, pady=10, sticky="e")

        ctk.CTkLabel(
            conc_frame,
            text="Simultáneas:",
            font=theme.font_small(bold=True),
            text_color=theme.TEXT_SECONDARY,
        ).pack(side="left", padx=(0, 6))

        self.conc_var = ctk.StringVar(value=str(self.queue_manager.max_concurrent))
        ctk.CTkSegmentedButton(
            conc_frame,
            values=[str(n) for n in MAX_CONCURRENT_OPTIONS],
            variable=self.conc_var,
            selected_color=theme.ACCENT_PRIMARY,
            selected_hover_color=theme.ACCENT_HOVER,
            command=self._handle_conc_change,
        ).pack(side="left")

        self.scroll = ctk.CTkScrollableFrame(self, fg_color="transparent")
        self.scroll.grid(row=2, column=0, padx=18, pady=(0, 16), sticky="nsew")
        self.scroll.grid_columnconfigure(0, weight=1)

        self.empty_label = ctk.CTkLabel(
            self.scroll,
            text="No hay descargas en la cola.\nAgrega un enlace desde 'Nueva descarga' para comenzar.",
            font=theme.font_body(),
            text_color=theme.TEXT_MUTED,
            justify="center",
        )

    def _handle_conc_change(self, val: str) -> None:
        num = int(val)
        self.queue_manager.set_max_concurrent(num)
        self._on_concurrency_change(num)

    def set_concurrency_display(self, val: int) -> None:
        self.conc_var.set(str(val))

    def handle_queue_event(self, event: str, job: DownloadJob | None) -> None:
        if event == "updated" and job is not None and job.id in self._cards:
            self._cards[job.id].update_from_job(job)
            self._update_summary()
            return
        self.refresh_all()

    def refresh_all(self) -> None:
        jobs = self.queue_manager.list_jobs()
        wanted_ids = [j.id for j in jobs]

        # Remove cards no longer present
        for jid in list(self._cards.keys()):
            if jid not in wanted_ids:
                self._cards.pop(jid).destroy()

        if not jobs:
            self.empty_label.grid(row=0, column=0, pady=80)
            self._update_summary()
            return

        self.empty_label.grid_forget()

        # Re-grid existing or newly created cards in order without destroying active ones
        for idx, job in enumerate(jobs):
            card = self._cards.get(job.id)
            if card is None:
                card = QueueCard(
                    self.scroll,
                    job=job,
                    on_pause=self.queue_manager.pause_job,
                    on_resume=self.queue_manager.resume_job,
                    on_cancel=self.queue_manager.cancel_job,
                    on_retry=self.queue_manager.retry_job,
                    on_remove=self.queue_manager.remove_job,
                    on_move_up=lambda jid: self.queue_manager.move_priority(jid, +1),
                    on_move_down=lambda jid: self.queue_manager.move_priority(jid, -1),
                    on_open_file=self._open_file,
                    on_open_folder=self._open_folder,
                    on_show_error=lambda j: show_error_detail_dialog(
                        self.winfo_toplevel(), j.title, j.error_message or ""
                    ),
                )
                self._cards[job.id] = card
            else:
                card.update_from_job(job)
            card.grid(row=idx, column=0, padx=6, pady=(0, 10), sticky="ew")

        self._update_summary()

    def _update_summary(self) -> None:
        jobs = self.queue_manager.list_jobs()
        active = sum(1 for j in jobs if j.status.is_active)
        total = len(jobs)
        self.summary_label.configure(text=f"{active} activas  ·  {total} elementos en la vista de cola")

    def redraw_theme(self) -> None:
        for card in self._cards.values():
            card.segment_strip.redraw()

    def _open_file(self, path: str) -> None:
        ok, msg = open_file(path)
        if not ok:
            self.summary_label.configure(text=msg)

    def _open_folder(self, path: str) -> None:
        ok, msg = open_in_folder(path)
        if not ok:
            self.summary_label.configure(text=msg)

