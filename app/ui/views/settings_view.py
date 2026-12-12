"""Settings and runtime diagnostics view."""

from __future__ import annotations

import subprocess
import sys
import threading
from tkinter import filedialog
from typing import Callable, Optional

import customtkinter as ctk

from app.bridge.installer import build_firefox_extension, install_native_hosts
from app.config import (
    AUDIO_FORMATS,
    AUDIO_QUALITIES,
    COLLISION_POLICIES,
    MAX_CONCURRENT_OPTIONS,
    SEGMENT_COUNTS,
    THUMBNAIL_CACHE_DIR,
    VIDEO_FORMATS,
    VIDEO_QUALITIES,
)
from app.models import AppSettings
from app.ui import theme
from app.utils.formatting import format_bytes, parse_speed_limit_kbps
from app.utils.system import check_runtime_tools


class SettingsView(ctk.CTkScrollableFrame):
    """Persistent user preferences and system dependency diagnostics."""

    def __init__(
        self,
        master,
        settings: AppSettings,
        on_save: Callable[[AppSettings], None],
        bridge_port: Optional[int] = None,
    ) -> None:
        super().__init__(master, fg_color="transparent")
        self._settings = settings
        self._on_save = on_save
        self._bridge_port = bridge_port

        self.grid_columnconfigure(0, weight=1)
        self._build_ui()
        self.refresh_diagnostics()

    def _build_ui(self) -> None:
        header = ctk.CTkFrame(self, fg_color="transparent")
        header.grid(row=0, column=0, padx=24, pady=(20, 12), sticky="ew")
        ctk.CTkLabel(
            header,
            text="Configuración",
            font=theme.font_title(),
            text_color=theme.TEXT_PRIMARY,
            anchor="w",
        ).pack(anchor="w")

        card = ctk.CTkFrame(
            self,
            fg_color=theme.BG_CARD,
            border_width=1,
            border_color=theme.BORDER_SUBTLE,
            corner_radius=10,
        )
        card.grid(row=1, column=0, padx=24, pady=(0, 14), sticky="ew")
        card.grid_columnconfigure(1, weight=1)

        # Output folder
        ctk.CTkLabel(card, text="Carpeta predeterminada", font=theme.font_body(bold=True), text_color=theme.TEXT_PRIMARY).grid(
            row=0, column=0, padx=14, pady=(14, 8), sticky="w"
        )
        self.dir_var = ctk.StringVar(value=self._settings.output_dir)
        ctk.CTkEntry(card, textvariable=self.dir_var).grid(row=0, column=1, padx=8, pady=(14, 8), sticky="ew")
        ctk.CTkButton(
            card,
            text="Explorar...",
            width=92,
            fg_color=theme.BTN_SECONDARY,
            hover_color=theme.BTN_SECONDARY_HOVER,
            text_color=theme.TEXT_PRIMARY,
            command=self._pick_dir,
        ).grid(row=0, column=2, padx=(0, 14), pady=(14, 8))

        # Filename template
        ctk.CTkLabel(card, text="Plantilla de archivo", font=theme.font_body(bold=True), text_color=theme.TEXT_PRIMARY).grid(
            row=1, column=0, padx=14, pady=8, sticky="w"
        )
        self.tpl_var = ctk.StringVar(value=self._settings.filename_template)
        ctk.CTkEntry(card, textvariable=self.tpl_var).grid(row=1, column=1, columnspan=2, padx=(8, 14), pady=8, sticky="ew")

        # Defaults
        ctk.CTkLabel(card, text="Formato y calidad por defecto", font=theme.font_body(bold=True), text_color=theme.TEXT_PRIMARY).grid(
            row=2, column=0, padx=14, pady=8, sticky="w"
        )
        fmt_row = ctk.CTkFrame(card, fg_color="transparent")
        fmt_row.grid(row=2, column=1, columnspan=2, padx=(8, 14), pady=8, sticky="ew")
        self.def_fmt_var = ctk.StringVar(value=self._settings.default_format)
        ctk.CTkComboBox(
            fmt_row,
            variable=self.def_fmt_var,
            values=list(VIDEO_FORMATS) + list(AUDIO_FORMATS),
            width=120,
            state="readonly",
        ).pack(side="left", padx=(0, 10))
        self.def_qual_var = ctk.StringVar(value=self._settings.default_quality)
        ctk.CTkComboBox(
            fmt_row,
            variable=self.def_qual_var,
            values=list(VIDEO_QUALITIES),
            width=120,
            state="readonly",
        ).pack(side="left", padx=(0, 10))
        self.def_audio_qual_var = ctk.StringVar(value=self._settings.default_audio_quality)
        ctk.CTkComboBox(
            fmt_row,
            variable=self.def_audio_qual_var,
            values=list(AUDIO_QUALITIES),
            width=120,
            state="readonly",
        ).pack(side="left")

        # Segments & concurrency
        ctk.CTkLabel(card, text="Segmentos paralelos por defecto", font=theme.font_body(bold=True), text_color=theme.TEXT_PRIMARY).grid(
            row=3, column=0, padx=14, pady=8, sticky="w"
        )
        self.def_seg_var = ctk.StringVar(value=str(self._settings.default_segments))
        ctk.CTkSegmentedButton(
            card,
            values=[str(n) for n in SEGMENT_COUNTS],
            variable=self.def_seg_var,
            selected_color=theme.ACCENT_PRIMARY,
            selected_hover_color=theme.ACCENT_HOVER,
        ).grid(row=3, column=1, columnspan=2, padx=(8, 14), pady=8, sticky="w")

        ctk.CTkLabel(card, text="Descargas simultáneas en cola", font=theme.font_body(bold=True), text_color=theme.TEXT_PRIMARY).grid(
            row=4, column=0, padx=14, pady=8, sticky="w"
        )
        self.def_conc_var = ctk.StringVar(value=str(self._settings.max_concurrent_downloads))
        ctk.CTkSegmentedButton(
            card,
            values=[str(n) for n in MAX_CONCURRENT_OPTIONS],
            variable=self.def_conc_var,
            selected_color=theme.ACCENT_PRIMARY,
            selected_hover_color=theme.ACCENT_HOVER,
        ).grid(row=4, column=1, columnspan=2, padx=(8, 14), pady=8, sticky="w")

        # Speed limit
        ctk.CTkLabel(card, text="Límite de velocidad (KB/s, 0=libre)", font=theme.font_body(bold=True), text_color=theme.TEXT_PRIMARY).grid(
            row=5, column=0, padx=14, pady=8, sticky="w"
        )
        self.speed_var = ctk.StringVar(value=str(self._settings.speed_limit_kbps))
        ctk.CTkEntry(card, textvariable=self.speed_var, width=120).grid(row=5, column=1, padx=8, pady=8, sticky="w")

        # Collision policy
        self._col_to_label = {
            "auto_rename": "Renombrar",
            "overwrite": "Sobrescribir",
            "skip": "Omitir",
        }
        self._label_to_col = {v: k for k, v in self._col_to_label.items()}
        ctk.CTkLabel(card, text="Si el archivo ya existe", font=theme.font_body(bold=True), text_color=theme.TEXT_PRIMARY).grid(
            row=6, column=0, padx=14, pady=8, sticky="w"
        )
        self.collision_var = ctk.StringVar(
            value=self._col_to_label.get(self._settings.collision_policy, "Renombrar")
        )
        ctk.CTkSegmentedButton(
            card,
            values=["Renombrar", "Sobrescribir", "Omitir"],
            variable=self.collision_var,
            selected_color=theme.ACCENT_PRIMARY,
            selected_hover_color=theme.ACCENT_HOVER,
        ).grid(row=6, column=1, columnspan=2, padx=(8, 14), pady=8, sticky="w")

        # Theme & booleans
        ctk.CTkLabel(card, text="Tema visual", font=theme.font_body(bold=True), text_color=theme.TEXT_PRIMARY).grid(
            row=7, column=0, padx=14, pady=8, sticky="w"
        )
        self.theme_var = ctk.StringVar(value="Oscuro" if self._settings.theme_mode == "dark" else "Claro")
        ctk.CTkSegmentedButton(
            card,
            values=["Oscuro", "Claro"],
            variable=self.theme_var,
            selected_color=theme.ACCENT_PRIMARY,
            selected_hover_color=theme.ACCENT_HOVER,
        ).grid(row=7, column=1, padx=8, pady=8, sticky="w")

        toggles = ctk.CTkFrame(card, fg_color="transparent")
        toggles.grid(row=8, column=0, columnspan=3, padx=14, pady=(6, 14), sticky="w")

        self.thumb_var = ctk.BooleanVar(value=self._settings.embed_thumbnail)
        ctk.CTkCheckBox(toggles, text="Embeber miniatura", variable=self.thumb_var, fg_color=theme.ACCENT_PRIMARY, hover_color=theme.ACCENT_HOVER).grid(row=0, column=0, padx=(0, 14), pady=(0, 8), sticky="w")

        self.meta_var = ctk.BooleanVar(value=self._settings.embed_metadata)
        ctk.CTkCheckBox(toggles, text="Embeber metadatos", variable=self.meta_var, fg_color=theme.ACCENT_PRIMARY, hover_color=theme.ACCENT_HOVER).grid(row=0, column=1, padx=(0, 14), pady=(0, 8), sticky="w")

        self.notif_var = ctk.BooleanVar(value=self._settings.desktop_notifications)
        ctk.CTkCheckBox(toggles, text="Notificaciones de escritorio", variable=self.notif_var, fg_color=theme.ACCENT_PRIMARY, hover_color=theme.ACCENT_HOVER).grid(row=0, column=2, pady=(0, 8), sticky="w")

        self.tray_var = ctk.BooleanVar(value=self._settings.minimize_to_tray)
        ctk.CTkCheckBox(toggles, text="Minimizar a la bandeja al cerrar", variable=self.tray_var, fg_color=theme.ACCENT_PRIMARY, hover_color=theme.ACCENT_HOVER).grid(row=1, column=0, padx=(0, 14), sticky="w")

        self.sb_var = ctk.BooleanVar(value=self._settings.sponsorblock_remove)
        ctk.CTkCheckBox(toggles, text="Omitir patrocinadores (SponsorBlock)", variable=self.sb_var, fg_color=theme.ACCENT_PRIMARY, hover_color=theme.ACCENT_HOVER).grid(row=1, column=1, columnspan=2, sticky="w")

        save_row = ctk.CTkFrame(card, fg_color="transparent")
        save_row.grid(row=9, column=0, columnspan=3, padx=14, pady=(0, 14), sticky="ew")
        save_row.grid_columnconfigure(0, weight=1)

        self.saved_label = ctk.CTkLabel(save_row, text="", font=theme.font_small(bold=True), text_color=theme.ACCENT_PRIMARY)
        self.saved_label.grid(row=0, column=0, sticky="w")

        ctk.CTkButton(
            save_row,
            text="Guardar configuración",
            width=180,
            height=36,
            fg_color=theme.ACCENT_PRIMARY,
            hover_color=theme.ACCENT_HOVER,
            text_color="white",
            font=theme.font_body(bold=True),
            command=self._save,
        ).grid(row=0, column=1, sticky="e")

        # Diagnostics card
        diag_card = ctk.CTkFrame(
            self,
            fg_color=theme.BG_CARD,
            border_width=1,
            border_color=theme.BORDER_SUBTLE,
            corner_radius=10,
        )
        diag_card.grid(row=2, column=0, padx=24, pady=(0, 20), sticky="ew")
        diag_card.grid_columnconfigure(0, weight=1)

        diag_hdr = ctk.CTkFrame(diag_card, fg_color="transparent")
        diag_hdr.grid(row=0, column=0, padx=14, pady=(12, 6), sticky="ew")
        diag_hdr.grid_columnconfigure(0, weight=1)

        ctk.CTkLabel(
            diag_hdr,
            text="Estado de herramientas del sistema",
            font=theme.font_heading(),
            text_color=theme.TEXT_PRIMARY,
            anchor="w",
        ).grid(row=0, column=0, sticky="w")

        self.install_host_btn = ctk.CTkButton(
            diag_hdr,
            text="Registrar navegadores",
            width=162,
            height=30,
            fg_color=theme.BTN_SECONDARY,
            hover_color=theme.BTN_SECONDARY_HOVER,
            text_color=theme.TEXT_PRIMARY,
            font=theme.font_small(bold=True),
            command=self._install_browser_hosts,
        )
        self.install_host_btn.grid(row=0, column=1, padx=(0, 8), sticky="e")

        self.update_ytdlp_btn = ctk.CTkButton(
            diag_hdr,
            text="Actualizar yt-dlp",
            width=140,
            height=30,
            fg_color=theme.BTN_SECONDARY,
            hover_color=theme.BTN_SECONDARY_HOVER,
            text_color=theme.TEXT_PRIMARY,
            font=theme.font_small(bold=True),
            command=self._upgrade_ytdlp,
        )
        self.update_ytdlp_btn.grid(row=0, column=2, sticky="e")

        self.diag_label = ctk.CTkLabel(
            diag_card,
            text="",
            font=theme.font_mono(11),
            text_color=theme.TEXT_SECONDARY,
            justify="left",
            anchor="w",
        )
        self.diag_label.grid(row=1, column=0, padx=14, pady=(0, 10), sticky="w")

        cache_row = ctk.CTkFrame(diag_card, fg_color="transparent")
        cache_row.grid(row=2, column=0, padx=14, pady=(0, 14), sticky="ew")
        cache_row.grid_columnconfigure(0, weight=1)

        self.cache_label = ctk.CTkLabel(
            cache_row,
            text="",
            font=theme.font_small(),
            text_color=theme.TEXT_SECONDARY,
            anchor="w",
        )
        self.cache_label.grid(row=0, column=0, sticky="w")

        self.clear_cache_btn = ctk.CTkButton(
            cache_row,
            text="Limpiar caché de miniaturas",
            width=190,
            height=30,
            fg_color=theme.BTN_SECONDARY,
            hover_color=theme.BTN_SECONDARY_HOVER,
            text_color=theme.TEXT_PRIMARY,
            font=theme.font_small(bold=True),
            command=self._clear_thumbnail_cache,
        )
        self.clear_cache_btn.grid(row=0, column=1, sticky="e")

    def _pick_dir(self) -> None:
        chosen = filedialog.askdirectory(initialdir=self.dir_var.get())
        if chosen:
            self.dir_var.set(chosen)

    def _save(self) -> None:
        fmt = self.def_fmt_var.get()
        media_type = "audio" if fmt in AUDIO_FORMATS else "video"
        collision_policy = self._label_to_col.get(self.collision_var.get(), "auto_rename")
        if collision_policy not in COLLISION_POLICIES:
            collision_policy = "auto_rename"
        new_settings = AppSettings(
            output_dir=self.dir_var.get().strip() or self._settings.output_dir,
            default_media_type=media_type,
            default_format=fmt,
            default_quality=self.def_qual_var.get(),
            default_audio_quality=self.def_audio_qual_var.get(),
            default_segments=int(self.def_seg_var.get()),
            max_concurrent_downloads=int(self.def_conc_var.get()),
            filename_template=self.tpl_var.get().strip() or "%(title)s.%(ext)s",
            theme_mode="dark" if self.theme_var.get() == "Oscuro" else "light",
            embed_thumbnail=self.thumb_var.get(),
            embed_metadata=self.meta_var.get(),
            desktop_notifications=self.notif_var.get(),
            speed_limit_kbps=parse_speed_limit_kbps(self.speed_var.get()),
            minimize_to_tray=self.tray_var.get(),
            collision_policy=collision_policy,
            sponsorblock_remove=self.sb_var.get(),
        )
        self._settings = new_settings
        self._on_save(new_settings)
        self.saved_label.configure(text="Configuración guardada.")

    def sync_theme_display(self, theme_mode: str) -> None:
        self._settings.theme_mode = theme_mode
        self.theme_var.set("Oscuro" if theme_mode == "dark" else "Claro")

    def refresh_diagnostics(self) -> None:
        tools = check_runtime_tools()
        lines = []
        for name, info in tools.items():
            mark = "OK" if info["available"] else "NO ENCONTRADO"
            ver = info["version"] or "—"
            lines.append(f"{name:<10} [{mark}]  {ver}")
        if self._bridge_port:
            lines.append(f"{'bridge':<10} [OK]  http://127.0.0.1:{self._bridge_port}")
        else:
            lines.append(f"{'bridge':<10} [INACTIVO]  —")
        self.diag_label.configure(text="\n".join(lines))
        count, total_bytes = self._thumbnail_cache_stats()
        self.cache_label.configure(
            text=f"Caché de miniaturas: {count} archivos ({format_bytes(total_bytes)})"
        )

    @staticmethod
    def _thumbnail_cache_stats() -> tuple[int, int]:
        count = 0
        total = 0
        if THUMBNAIL_CACHE_DIR.is_dir():
            for path in THUMBNAIL_CACHE_DIR.iterdir():
                if path.is_file():
                    count += 1
                    try:
                        total += path.stat().st_size
                    except OSError:
                        pass
        return count, total

    def _clear_thumbnail_cache(self) -> None:
        theme.clear_thumbnail_memory_cache()
        removed = 0
        if THUMBNAIL_CACHE_DIR.is_dir():
            for path in THUMBNAIL_CACHE_DIR.iterdir():
                if path.is_file():
                    try:
                        path.unlink()
                        removed += 1
                    except OSError:
                        pass
        self.refresh_diagnostics()
        self.saved_label.configure(text=f"Caché de miniaturas limpiada ({removed} archivos).")

    def _install_browser_hosts(self) -> None:
        try:
            installed = install_native_hosts()
            ff_dir = build_firefox_extension()
            names = ", ".join(name for name, _ in installed) or "ninguno detectado"
            self.saved_label.configure(
                text=f"Native Host registrado en: {names}. Firefox generado en {ff_dir.name}/."
            )
        except Exception as exc:
            self.saved_label.configure(text=f"Error al registrar navegadores: {exc}")

    def _upgrade_ytdlp(self) -> None:
        self.update_ytdlp_btn.configure(state="disabled", text="Actualizando...")
        self.saved_label.configure(text="Actualizando yt-dlp en .venv...")

        def worker():
            try:
                subprocess.check_call(
                    [sys.executable, "-m", "pip", "install", "--upgrade", "yt-dlp[default]"],
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                )
                msg = "yt-dlp actualizado (reinicia para aplicar cambios en memoria)."
            except Exception as exc:
                msg = f"No se pudo actualizar yt-dlp: {exc}"
            try:
                if self.winfo_exists():
                    self.after(0, lambda: self._on_upgrade_done(msg))
            except Exception:
                pass

        threading.Thread(target=worker, daemon=True).start()

    def _on_upgrade_done(self, msg: str) -> None:
        self.update_ytdlp_btn.configure(state="normal", text="Actualizar yt-dlp")
        self.saved_label.configure(text=msg)
        self.refresh_diagnostics()

