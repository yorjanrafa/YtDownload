"""History entry card with file existence badge and quick actions (open, folder, re-download, delete)."""

from __future__ import annotations

from pathlib import Path
from typing import Callable, Optional

import customtkinter as ctk

from app.models import HistoryEntry
from app.ui import theme
from app.utils.formatting import format_bytes, format_duration


class HistoryCard(ctk.CTkFrame):
    """Card representing a persisted item in the download history."""

    THUMB_SIZE = (96, 54)

    def __init__(
        self,
        master,
        entry: HistoryEntry,
        on_open_file: Callable[[HistoryEntry], None],
        on_open_folder: Callable[[HistoryEntry], None],
        on_copy_url: Callable[[HistoryEntry], None],
        on_redownload: Callable[[HistoryEntry], None],
        on_delete: Callable[[HistoryEntry], None],
        on_show_error: Optional[Callable[[HistoryEntry], None]] = None,
    ) -> None:
        super().__init__(
            master,
            fg_color=theme.BG_CARD,
            border_width=1,
            border_color=theme.BORDER_SUBTLE,
            corner_radius=10,
        )
        self.entry = entry
        self._thumb_ref: Optional[ctk.CTkImage] = theme.load_ctk_thumbnail(entry.thumbnail_path, self.THUMB_SIZE)
        file_exists = bool(entry.file_path and Path(entry.file_path).is_file())

        self.grid_columnconfigure(1, weight=1)

        thumb = ctk.CTkLabel(
            self,
            text="" if self._thumb_ref else entry.output_format.upper(),
            image=self._thumb_ref,
            width=self.THUMB_SIZE[0],
            height=self.THUMB_SIZE[1],
            fg_color=theme.BG_ELEVATED,
            text_color=theme.TEXT_MUTED,
            font=theme.font_small(bold=True),
            corner_radius=6,
        )
        thumb.grid(row=0, column=0, rowspan=2, padx=12, pady=12, sticky="nw")

        title = ctk.CTkLabel(
            self,
            text=entry.title,
            font=theme.font_body(bold=True),
            text_color=theme.TEXT_PRIMARY,
            anchor="w",
        )
        title.grid(row=0, column=1, padx=(0, 12), pady=(10, 2), sticky="ew")

        date_str = (entry.completed_at or entry.created_at)[:16].replace("T", " ")
        size_str = format_bytes(entry.file_size_bytes)
        dur_str = format_duration(entry.duration_sec)
        if entry.status == "completed":
            state_note = "Disponible" if file_exists else "Archivo movido/eliminado"
        else:
            state_note = f"Error: {(entry.error_message or 'falló')[:45]}"

        meta = ctk.CTkLabel(
            self,
            text=f"{entry.output_format.upper()} · {entry.quality} · {entry.segments_used} seg · {size_str} · {dur_str} · {date_str} · {state_note}",
            font=theme.font_small(),
            text_color=theme.TEXT_SECONDARY if entry.status == "completed" else theme.BTN_DANGER,
            anchor="w",
        )
        meta.grid(row=1, column=1, padx=(0, 12), pady=(0, 8), sticky="ew")

        actions = ctk.CTkFrame(self, fg_color="transparent")
        actions.grid(row=2, column=0, columnspan=2, padx=12, pady=(0, 10), sticky="e")

        btn_cfg = {"height": 26, "corner_radius": 6, "font": theme.font_small(bold=True)}

        if entry.status == "completed" and file_exists:
            ctk.CTkButton(
                actions,
                text="Abrir",
                width=64,
                fg_color=theme.ACCENT_PRIMARY,
                hover_color=theme.ACCENT_HOVER,
                text_color="white",
                command=lambda: on_open_file(entry),
                **btn_cfg,
            ).pack(side="left", padx=(0, 4))

        if entry.file_path:
            ctk.CTkButton(
                actions,
                text="Carpeta",
                width=68,
                fg_color=theme.BTN_SECONDARY,
                hover_color=theme.BTN_SECONDARY_HOVER,
                text_color=theme.TEXT_PRIMARY,
                command=lambda: on_open_folder(entry),
                **btn_cfg,
            ).pack(side="left", padx=(0, 4))

        if entry.status != "completed" and entry.error_message and on_show_error:
            ctk.CTkButton(
                actions,
                text="Detalle",
                width=68,
                fg_color=theme.BTN_SECONDARY,
                hover_color=theme.BTN_SECONDARY_HOVER,
                text_color=theme.TEXT_PRIMARY,
                command=lambda: on_show_error(entry),
                **btn_cfg,
            ).pack(side="left", padx=(0, 4))

        ctk.CTkButton(
            actions,
            text="Copiar link",
            width=82,
            fg_color=theme.BTN_SECONDARY,
            hover_color=theme.BTN_SECONDARY_HOVER,
            text_color=theme.TEXT_PRIMARY,
            command=lambda: on_copy_url(entry),
            **btn_cfg,
        ).pack(side="left", padx=(0, 4))

        ctk.CTkButton(
            actions,
            text="Re-descargar",
            width=96,
            fg_color=theme.BTN_SECONDARY,
            hover_color=theme.BTN_SECONDARY_HOVER,
            text_color=theme.TEXT_PRIMARY,
            command=lambda: on_redownload(entry),
            **btn_cfg,
        ).pack(side="left", padx=(0, 4))

        ctk.CTkButton(
            actions,
            text="Eliminar",
            width=70,
            fg_color=theme.BTN_DANGER,
            hover_color=theme.BTN_DANGER_HOVER,
            text_color="white",
            command=lambda: on_delete(entry),
            **btn_cfg,
        ).pack(side="left")

