"""Video/playlist preview card displaying thumbnail, title, channel, duration, and resolution info."""

from __future__ import annotations

from typing import Optional

import customtkinter as ctk

from app.models import VideoMetadata
from app.ui import theme
from app.utils.formatting import format_bytes, format_duration


class PreviewCard(ctk.CTkFrame):
    """Compact media preview card shown after analyzing a URL."""

    THUMB_SIZE = (192, 108)

    def __init__(self, master, **kwargs) -> None:
        super().__init__(
            master,
            fg_color=theme.BG_CARD,
            border_width=1,
            border_color=theme.BORDER_SUBTLE,
            corner_radius=10,
            **kwargs,
        )
        self._thumb_ref: Optional[ctk.CTkImage] = None
        self.grid_columnconfigure(1, weight=1)

        self.thumb_label = ctk.CTkLabel(
            self,
            text="SIN VISTA PREVIA",
            width=self.THUMB_SIZE[0],
            height=self.THUMB_SIZE[1],
            fg_color=theme.BG_ELEVATED,
            text_color=theme.TEXT_MUTED,
            font=theme.font_small(bold=True),
            corner_radius=8,
        )
        self.thumb_label.grid(row=0, column=0, rowspan=3, padx=12, pady=12, sticky="nw")

        self.title_label = ctk.CTkLabel(
            self,
            text="Pega un enlace de YouTube para ver los detalles",
            font=theme.font_heading(),
            text_color=theme.TEXT_PRIMARY,
            anchor="w",
            justify="left",
            wraplength=460,
        )
        self.title_label.grid(row=0, column=1, padx=(0, 12), pady=(14, 4), sticky="ew")

        self.meta_label = ctk.CTkLabel(
            self,
            text="Se detectarán automáticamente las resoluciones disponibles y el tamaño estimado.",
            font=theme.font_small(),
            text_color=theme.TEXT_SECONDARY,
            anchor="w",
            justify="left",
            wraplength=460,
        )
        self.meta_label.grid(row=1, column=1, padx=(0, 12), pady=(0, 6), sticky="ew")

        self.badge_label = ctk.CTkLabel(
            self,
            text="",
            font=theme.font_small(bold=True),
            text_color=theme.ACCENT_PRIMARY,
            anchor="w",
        )
        self.badge_label.grid(row=2, column=1, padx=(0, 12), pady=(0, 12), sticky="w")

    def show_loading(self, url: str) -> None:
        self._thumb_ref = None
        self.thumb_label.configure(image=None, text="ANALIZANDO...")
        self.title_label.configure(text="Obteniendo información del enlace...")
        self.meta_label.configure(text=url)
        self.badge_label.configure(text="")

    def show_error(self, message: str) -> None:
        self._thumb_ref = None
        self.thumb_label.configure(image=None, text="ERROR")
        self.title_label.configure(text="No se pudo analizar el enlace")
        self.meta_label.configure(text=message)
        self.badge_label.configure(text="", text_color=theme.BTN_DANGER)

    def show_metadata(self, meta: VideoMetadata) -> None:
        img = theme.load_ctk_thumbnail(meta.thumbnail_path, self.THUMB_SIZE)
        self._thumb_ref = img
        if img is not None:
            self.thumb_label.configure(image=img, text="")
        else:
            self.thumb_label.configure(image=None, text="MEDIA")

        self.title_label.configure(text=meta.title)
        if meta.is_playlist:
            count = len(meta.playlist_items)
            self.meta_label.configure(text=f"Playlist · {meta.channel or 'YouTube'} · {count} videos detectados")
            self.badge_label.configure(text="LISTA DE REPRODUCCIÓN", text_color=theme.ACCENT_PRIMARY)
        else:
            dur = format_duration(meta.duration_sec)
            self.meta_label.configure(text=f"Canal: {meta.channel}   ·   Duración: {dur}")
            if meta.available_heights:
                max_h = max(meta.available_heights)
                est = format_bytes(meta.estimated_sizes.get(max_h))
                size_note = f" (~{est})" if est != "—" else ""
                self.badge_label.configure(
                    text=f"Máx. disponible: {max_h}p{size_note}   ·   {len(meta.available_heights)} calidades",
                    text_color=theme.ACCENT_PRIMARY,
                )
            else:
                self.badge_label.configure(text="Listo para descargar", text_color=theme.ACCENT_PRIMARY)

