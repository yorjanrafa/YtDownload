"""Modal dialog displaying full error details with clipboard copy."""

from __future__ import annotations

import customtkinter as ctk

from app.ui import theme
from app.utils.system import copy_to_clipboard


def show_error_detail_dialog(master, item_title: str, error_text: str) -> None:
    """Open a modal dialog presenting the full error message and a copy button."""
    dialog = ctk.CTkToplevel(master)
    dialog.title("Detalle del error")
    dialog.geometry("560x320")
    dialog.minsize(420, 240)
    dialog.configure(fg_color=theme.BG_APP)
    dialog.transient(master)
    dialog.grab_set()

    dialog.grid_columnconfigure(0, weight=1)
    dialog.grid_rowconfigure(1, weight=1)

    ctk.CTkLabel(
        dialog,
        text=item_title[:80],
        font=theme.font_heading(),
        text_color=theme.TEXT_PRIMARY,
        anchor="w",
    ).grid(row=0, column=0, padx=16, pady=(14, 8), sticky="ew")

    box = ctk.CTkTextbox(
        dialog,
        font=theme.font_mono(11),
        fg_color=theme.BG_CARD,
        border_width=1,
        border_color=theme.BORDER_SUBTLE,
        wrap="word",
    )
    box.grid(row=1, column=0, padx=16, pady=(0, 12), sticky="nsew")
    box.insert("1.0", error_text or "Sin detalle disponible.")
    box.configure(state="disabled")

    footer = ctk.CTkFrame(dialog, fg_color="transparent")
    footer.grid(row=2, column=0, padx=16, pady=(0, 14), sticky="ew")
    footer.grid_columnconfigure(0, weight=1)

    copied_lbl = ctk.CTkLabel(footer, text="", font=theme.font_small(bold=True), text_color=theme.ACCENT_PRIMARY)
    copied_lbl.grid(row=0, column=0, sticky="w")

    def copy_err():
        if copy_to_clipboard(error_text or "", dialog):
            copied_lbl.configure(text="Error copiado al portapapeles.")

    ctk.CTkButton(
        footer,
        text="Copiar error",
        width=112,
        fg_color=theme.BTN_SECONDARY,
        hover_color=theme.BTN_SECONDARY_HOVER,
        text_color=theme.TEXT_PRIMARY,
        command=copy_err,
    ).grid(row=0, column=1, padx=(0, 8))

    ctk.CTkButton(
        footer,
        text="Cerrar",
        width=88,
        fg_color=theme.ACCENT_PRIMARY,
        hover_color=theme.ACCENT_HOVER,
        text_color="white",
        command=dialog.destroy,
    ).grid(row=0, column=2)
