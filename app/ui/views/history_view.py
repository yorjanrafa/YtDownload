"""Searchable, filterable Download History view with file/folder OS actions."""

from __future__ import annotations

from pathlib import Path
from typing import Callable, Optional

import customtkinter as ctk

from app.engine.queue_manager import QueueManager
from app.models import AppSettings, DownloadRequest, HistoryEntry
from app.storage.history_repo import HistoryRepository
from app.ui import theme
from app.ui.components.error_dialog import show_error_detail_dialog
from app.ui.components.history_card import HistoryCard
from app.utils.formatting import format_bytes
from app.utils.system import copy_to_clipboard, open_file, open_in_folder


class HistoryView(ctk.CTkFrame):
    """Persistent download history explorer with search, filters, and quick actions."""

    PAGE_SIZE = 40

    def __init__(
        self,
        master,
        history_repo: HistoryRepository,
        queue_manager: QueueManager,
        get_settings: Callable[[], AppSettings],
        on_navigate_queue: Callable[[], None],
    ) -> None:
        super().__init__(master, fg_color="transparent")
        self.history_repo = history_repo
        self.queue_manager = queue_manager
        self._get_settings = get_settings
        self._on_navigate_queue = on_navigate_queue
        self._search_after_id: Optional[str] = None
        self._limit = self.PAGE_SIZE

        self.grid_columnconfigure(0, weight=1)
        self.grid_rowconfigure(2, weight=1)
        self._build_ui()
        self.refresh()

    def _build_ui(self) -> None:
        header = ctk.CTkFrame(self, fg_color="transparent")
        header.grid(row=0, column=0, padx=24, pady=(20, 10), sticky="ew")
        header.grid_columnconfigure(0, weight=1)

        ctk.CTkLabel(
            header,
            text="Historial de descargas",
            font=theme.font_title(),
            text_color=theme.TEXT_PRIMARY,
            anchor="w",
        ).grid(row=0, column=0, sticky="w")

        self.stats_label = ctk.CTkLabel(
            header,
            text="",
            font=theme.font_small(),
            text_color=theme.TEXT_SECONDARY,
            anchor="w",
        )
        self.stats_label.grid(row=1, column=0, sticky="w")

        ctk.CTkButton(
            header,
            text="Limpiar historial",
            width=126,
            height=30,
            corner_radius=7,
            fg_color=theme.BTN_SECONDARY,
            hover_color=theme.BTN_SECONDARY_HOVER,
            text_color=theme.TEXT_PRIMARY,
            font=theme.font_small(bold=True),
            command=self._confirm_clear_all,
        ).grid(row=0, column=1, rowspan=2, sticky="e")

        # Search + Filter bar
        bar = ctk.CTkFrame(
            self,
            fg_color=theme.BG_CARD,
            border_width=1,
            border_color=theme.BORDER_SUBTLE,
            corner_radius=10,
        )
        bar.grid(row=1, column=0, padx=24, pady=(0, 12), sticky="ew")
        bar.grid_columnconfigure(0, weight=1)

        self.search_var = ctk.StringVar()
        self.search_var.trace_add("write", self._on_search_typed)
        ctk.CTkEntry(
            bar,
            textvariable=self.search_var,
            placeholder_text="Buscar por título, canal o enlace...",
            height=34,
            corner_radius=8,
        ).grid(row=0, column=0, padx=(10, 8), pady=10, sticky="ew")

        self.filter_var = ctk.StringVar(value="Todos")
        ctk.CTkSegmentedButton(
            bar,
            values=["Todos", "Video", "Audio", "Errores"],
            variable=self.filter_var,
            selected_color=theme.ACCENT_PRIMARY,
            selected_hover_color=theme.ACCENT_HOVER,
            command=lambda _v: self._reset_and_refresh(),
        ).grid(row=0, column=1, padx=(0, 10), pady=10)

        self.scroll = ctk.CTkScrollableFrame(self, fg_color="transparent")
        self.scroll.grid(row=2, column=0, padx=18, pady=(0, 16), sticky="nsew")
        self.scroll.grid_columnconfigure(0, weight=1)

    def _on_search_typed(self, *_args) -> None:
        if self._search_after_id is not None:
            self.after_cancel(self._search_after_id)
        self._search_after_id = self.after(160, self._reset_and_refresh)

    def _reset_and_refresh(self) -> None:
        self._limit = self.PAGE_SIZE
        self.refresh()

    def _load_more(self) -> None:
        self._limit += self.PAGE_SIZE
        self.refresh()

    def _handle_show_error(self, entry: HistoryEntry) -> None:
        show_error_detail_dialog(self.winfo_toplevel(), entry.title, entry.error_message or "")

    def refresh(self) -> None:
        self._search_after_id = None
        for child in self.scroll.winfo_children():
            child.destroy()

        stats = self.history_repo.get_stats()
        self.stats_label.configure(
            text=f"{stats['completed']} completadas  ·  {stats['errors']} errores  ·  {format_bytes(stats['total_bytes'])} descargados"
        )

        cat_map = {"Todos": "all", "Video": "video", "Audio": "audio", "Errores": "error"}
        category = cat_map.get(self.filter_var.get(), "all")
        rows = self.history_repo.list_entries(
            search=self.search_var.get(),
            category=category,
            limit=self._limit + 1,
        )
        has_more = len(rows) > self._limit
        entries = rows[: self._limit]

        if not entries:
            ctk.CTkLabel(
                self.scroll,
                text="No hay registros que coincidan con tu búsqueda.",
                font=theme.font_body(),
                text_color=theme.TEXT_MUTED,
            ).grid(row=0, column=0, pady=80)
            return

        for idx, entry in enumerate(entries):
            card = HistoryCard(
                self.scroll,
                entry=entry,
                on_open_file=self._handle_open_file,
                on_open_folder=self._handle_open_folder,
                on_copy_url=self._handle_copy_url,
                on_redownload=self._handle_redownload,
                on_delete=self._handle_delete_entry,
                on_show_error=self._handle_show_error,
            )
            card.grid(row=idx, column=0, padx=6, pady=(0, 10), sticky="ew")

        if has_more:
            ctk.CTkButton(
                self.scroll,
                text="Cargar más...",
                height=34,
                width=160,
                corner_radius=8,
                fg_color=theme.BTN_SECONDARY,
                hover_color=theme.BTN_SECONDARY_HOVER,
                text_color=theme.TEXT_PRIMARY,
                font=theme.font_small(bold=True),
                command=self._load_more,
            ).grid(row=len(entries), column=0, pady=(4, 14))

    def _handle_open_file(self, entry: HistoryEntry) -> None:
        if not entry.file_path:
            return
        ok, msg = open_file(entry.file_path)
        if not ok:
            self.stats_label.configure(text=msg)
            self.refresh()

    def _handle_open_folder(self, entry: HistoryEntry) -> None:
        if not entry.file_path:
            return
        ok, msg = open_in_folder(entry.file_path)
        if not ok:
            self.stats_label.configure(text=msg)

    def _handle_copy_url(self, entry: HistoryEntry) -> None:
        if copy_to_clipboard(entry.url, self.winfo_toplevel()):
            self.stats_label.configure(text=f"Enlace copiado: {entry.title[:48]}")

    def _handle_redownload(self, entry: HistoryEntry) -> None:
        settings = self._get_settings()
        out_dir = str(Path(entry.file_path).parent) if entry.file_path else settings.output_dir
        req = DownloadRequest(
            url=entry.url,
            media_type=entry.media_type,
            output_format=entry.output_format,
            quality=entry.quality,
            segments=entry.segments_used or settings.default_segments,
            output_dir=out_dir,
            filename_template=settings.filename_template,
            embed_thumbnail=settings.embed_thumbnail,
            embed_metadata=settings.embed_metadata,
            speed_limit_kbps=settings.speed_limit_kbps,
            audio_quality=settings.default_audio_quality,
            collision_policy=settings.collision_policy,
            sponsorblock_remove=settings.sponsorblock_remove,
        )
        self.queue_manager.enqueue(req, priority=5)
        self._on_navigate_queue()

    def _handle_delete_entry(self, entry: HistoryEntry) -> None:
        file_exists = bool(entry.file_path and Path(entry.file_path).is_file())
        if not file_exists:
            self.history_repo.delete(entry.id)
            self.refresh()
            return

        dialog = ctk.CTkToplevel(self.winfo_toplevel())
        dialog.title("Eliminar descarga")
        dialog.geometry("420x170")
        dialog.resizable(False, False)
        dialog.configure(fg_color=theme.BG_APP)
        dialog.transient(self.winfo_toplevel())
        dialog.grab_set()

        ctk.CTkLabel(
            dialog,
            text=f"¿Qué deseas eliminar para:\n{entry.title[:52]}?",
            font=theme.font_body(bold=True),
            text_color=theme.TEXT_PRIMARY,
            wraplength=380,
            justify="center",
        ).pack(padx=16, pady=(18, 16))

        btns = ctk.CTkFrame(dialog, fg_color="transparent")
        btns.pack(pady=(0, 14))

        def remove_record_only():
            self.history_repo.delete(entry.id)
            dialog.destroy()
            self.refresh()

        def remove_record_and_file():
            try:
                if entry.file_path and Path(entry.file_path).is_file():
                    Path(entry.file_path).unlink()
            except OSError:
                pass
            self.history_repo.delete(entry.id)
            dialog.destroy()
            self.refresh()

        ctk.CTkButton(
            btns,
            text="Solo historial",
            width=116,
            fg_color=theme.BTN_SECONDARY,
            hover_color=theme.BTN_SECONDARY_HOVER,
            text_color=theme.TEXT_PRIMARY,
            command=remove_record_only,
        ).pack(side="left", padx=4)

        ctk.CTkButton(
            btns,
            text="Historial + Archivo",
            width=138,
            fg_color=theme.BTN_DANGER,
            hover_color=theme.BTN_DANGER_HOVER,
            text_color="white",
            command=remove_record_and_file,
        ).pack(side="left", padx=4)

        ctk.CTkButton(
            btns,
            text="Cancelar",
            width=84,
            fg_color=theme.BTN_SECONDARY,
            hover_color=theme.BTN_SECONDARY_HOVER,
            text_color=theme.TEXT_PRIMARY,
            command=dialog.destroy,
        ).pack(side="left", padx=4)

    def _confirm_clear_all(self) -> None:
        self.history_repo.clear_all()
        self.refresh()

