"""Modal dialog for choosing individual videos from an analyzed playlist."""

from __future__ import annotations

from typing import Callable

import customtkinter as ctk

from app.models import PlaylistItem
from app.ui import theme
from app.utils.formatting import format_duration


class PlaylistModal(ctk.CTkToplevel):
    """Selection dialog listing playlist entries with search and bulk toggles."""

    def __init__(
        self,
        master,
        playlist_title: str,
        items: list[PlaylistItem],
        on_confirm: Callable[[list[PlaylistItem]], None],
    ) -> None:
        super().__init__(master)
        self.title("Seleccionar videos de la playlist")
        self.geometry("680x520")
        self.minsize(560, 420)
        self.configure(fg_color=theme.BG_APP)
        self.transient(master)
        self.grab_set()

        self._items = items
        self._on_confirm = on_confirm
        self._vars: dict[str, ctk.BooleanVar] = {
            item.video_id: ctk.BooleanVar(value=True) for item in items
        }

        self.grid_columnconfigure(0, weight=1)
        self.grid_rowconfigure(2, weight=1)

        header = ctk.CTkFrame(self, fg_color="transparent")
        header.grid(row=0, column=0, padx=16, pady=(14, 6), sticky="ew")
        header.grid_columnconfigure(0, weight=1)

        ctk.CTkLabel(
            header,
            text=playlist_title,
            font=theme.font_heading(),
            text_color=theme.TEXT_PRIMARY,
            anchor="w",
        ).grid(row=0, column=0, sticky="w")

        ctk.CTkLabel(
            header,
            text=f"{len(items)} videos encontrados",
            font=theme.font_small(),
            text_color=theme.TEXT_SECONDARY,
            anchor="w",
        ).grid(row=1, column=0, sticky="w")

        controls = ctk.CTkFrame(self, fg_color="transparent")
        controls.grid(row=1, column=0, padx=16, pady=(0, 8), sticky="ew")
        controls.grid_columnconfigure(0, weight=1)

        self.search_var = ctk.StringVar()
        self.search_var.trace_add("write", lambda *_: self._render_list())
        ctk.CTkEntry(
            controls,
            textvariable=self.search_var,
            placeholder_text="Filtrar videos por título...",
            height=32,
        ).grid(row=0, column=0, padx=(0, 8), sticky="ew")

        ctk.CTkButton(
            controls,
            text="Todos",
            width=70,
            height=32,
            fg_color=theme.BTN_SECONDARY,
            hover_color=theme.BTN_SECONDARY_HOVER,
            text_color=theme.TEXT_PRIMARY,
            command=lambda: self._set_all(True),
        ).grid(row=0, column=1, padx=(0, 6))

        ctk.CTkButton(
            controls,
            text="Ninguno",
            width=78,
            height=32,
            fg_color=theme.BTN_SECONDARY,
            hover_color=theme.BTN_SECONDARY_HOVER,
            text_color=theme.TEXT_PRIMARY,
            command=lambda: self._set_all(False),
        ).grid(row=0, column=2)

        self.scroll = ctk.CTkScrollableFrame(
            self,
            fg_color=theme.BG_CARD,
            border_width=1,
            border_color=theme.BORDER_SUBTLE,
            corner_radius=10,
        )
        self.scroll.grid(row=2, column=0, padx=16, pady=(0, 12), sticky="nsew")
        self.scroll.grid_columnconfigure(0, weight=1)

        footer = ctk.CTkFrame(self, fg_color="transparent")
        footer.grid(row=3, column=0, padx=16, pady=(0, 14), sticky="ew")
        footer.grid_columnconfigure(0, weight=1)

        self.count_label = ctk.CTkLabel(
            footer,
            text="",
            font=theme.font_small(bold=True),
            text_color=theme.TEXT_SECONDARY,
            anchor="w",
        )
        self.count_label.grid(row=0, column=0, sticky="w")

        ctk.CTkButton(
            footer,
            text="Cancelar",
            width=90,
            height=34,
            fg_color=theme.BTN_SECONDARY,
            hover_color=theme.BTN_SECONDARY_HOVER,
            text_color=theme.TEXT_PRIMARY,
            command=self.destroy,
        ).grid(row=0, column=1, padx=(0, 8))

        self.confirm_btn = ctk.CTkButton(
            footer,
            text="Agregar seleccionados",
            width=180,
            height=34,
            fg_color=theme.ACCENT_PRIMARY,
            hover_color=theme.ACCENT_HOVER,
            text_color="white",
            font=theme.font_body(bold=True),
            command=self._confirm,
        )
        self.confirm_btn.grid(row=0, column=2)

        self._render_list()
        self._update_count()

    def _set_all(self, value: bool) -> None:
        query = self.search_var.get().strip().lower()
        for item in self._items:
            if not query or query in item.title.lower():
                self._vars[item.video_id].set(value)
        self._update_count()

    def _update_count(self) -> None:
        selected = sum(1 for var in self._vars.values() if var.get())
        self.count_label.configure(text=f"{selected} de {len(self._items)} seleccionados")
        self.confirm_btn.configure(state="normal" if selected > 0 else "disabled")

    def _render_list(self) -> None:
        for child in self.scroll.winfo_children():
            child.destroy()

        query = self.search_var.get().strip().lower()
        row_idx = 0
        for item in self._items:
            if query and query not in item.title.lower():
                continue
            dur = format_duration(item.duration_sec)
            cb = ctk.CTkCheckBox(
                self.scroll,
                text=f"{item.title}  ({dur})",
                variable=self._vars[item.video_id],
                font=theme.font_body(),
                text_color=theme.TEXT_PRIMARY,
                fg_color=theme.ACCENT_PRIMARY,
                hover_color=theme.ACCENT_HOVER,
                command=self._update_count,
            )
            cb.grid(row=row_idx, column=0, padx=10, pady=5, sticky="w")
            row_idx += 1

    def _confirm(self) -> None:
        chosen = [item for item in self._items if self._vars[item.video_id].get()]
        self.destroy()
        if chosen:
            self._on_confirm(chosen)

