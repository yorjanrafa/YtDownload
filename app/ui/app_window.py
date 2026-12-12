"""Main desktop application window with sidebar navigation, theme switching, and shortcuts."""

from __future__ import annotations

import queue
import shutil
from typing import Callable, Optional

import customtkinter as ctk

from app.bridge.local_server import LocalBridgeServer
from app.config import APP_NAME, PROJECT_ROOT, ensure_runtime_dirs
from app.engine.queue_manager import QueueManager
from app.models import AppSettings, DownloadJob
from app.storage.database import Database
from app.storage.history_repo import HistoryRepository
from app.storage.queue_repo import QueueRepository
from app.ui import theme
from app.ui.tray_helper import TrayController
from app.ui.views.download_view import DownloadView
from app.ui.views.history_view import HistoryView
from app.ui.views.queue_view import QueueView
from app.ui.views.settings_view import SettingsView
from app.utils.formatting import format_bytes, format_speed
from app.utils.system import open_in_folder


class AppWindow(ctk.CTk):
    """Top-level application shell connecting views, persistence, and QueueManager."""

    def __init__(self, initial_url: Optional[str] = None) -> None:
        self.db = Database()
        self.history_repo = HistoryRepository(self.db)
        self.queue_repo = QueueRepository(self.db)
        self.settings: AppSettings = self.queue_repo.load_settings()

        ensure_runtime_dirs(self.settings.output_dir)
        ctk.set_appearance_mode(self.settings.theme_mode)
        ctk.set_default_color_theme("green")

        super().__init__()
        self.title(APP_NAME)
        self.geometry("1060x700")
        self.minsize(880, 580)
        self.configure(fg_color=theme.BG_APP)

        self.queue_manager = QueueManager(
            history_repo=self.history_repo,
            queue_repo=self.queue_repo,
            max_concurrent=self.settings.max_concurrent_downloads,
            desktop_notifications=self.settings.desktop_notifications,
        )

        self.bridge_server = LocalBridgeServer(
            queue_manager=self.queue_manager,
            get_settings=lambda: self.settings,
            on_focus=self._bring_to_front,
            on_load_url=self._handle_external_load_url,
        )
        try:
            self.bridge_port: Optional[int] = self.bridge_server.start()
        except Exception:
            self.bridge_port = None

        self.grid_columnconfigure(1, weight=1)
        self.grid_rowconfigure(0, weight=1)
        self.grid_rowconfigure(1, weight=0)

        self._nav_buttons: dict[str, ctk.CTkButton] = {}
        self._views: dict[str, ctk.CTkBaseClass] = {}
        self._active_tab = "download"
        self._quitting = False
        self._status_poll_id: Optional[str] = None
        self._ui_poll_id: Optional[str] = None
        self._ui_queue: queue.SimpleQueue[Callable[[], None]] = queue.SimpleQueue()

        self._build_sidebar()
        self._build_views()
        self._build_status_bar()
        self._bind_shortcuts()

        self.tray = TrayController(
            icon_path=PROJECT_ROOT / "extension" / "icons" / "icon-48.png",
            on_show=self._bring_to_front,
            on_pause_all=lambda: self._dispatch_ui(self.queue_manager.pause_all),
            on_resume_all=lambda: self._dispatch_ui(self.queue_manager.resume_all),
            on_quit=lambda: self._dispatch_ui(self.force_quit),
        )
        self._tray_active = self.tray.start()

        self.queue_manager.subscribe(self._on_queue_event)
        self._refresh_sidebar_stats()
        self._update_status_bar()
        self._ui_poll_id = self.after(30, self._poll_ui_events)
        self._status_poll_id = self.after(1000, self._poll_status_bar)
        self.show_tab("download")

        self.protocol("WM_DELETE_WINDOW", self._on_close)

        if initial_url:
            self.after(150, lambda: self.download_view.load_url_and_analyze(initial_url))

    def _build_sidebar(self) -> None:
        sidebar = ctk.CTkFrame(
            self,
            width=228,
            fg_color=theme.BG_SIDEBAR,
            border_width=1,
            border_color=theme.BORDER_SUBTLE,
            corner_radius=0,
        )
        sidebar.grid(row=0, column=0, rowspan=2, sticky="nsew")
        sidebar.grid_propagate(False)
        sidebar.grid_rowconfigure(6, weight=1)

        brand = ctk.CTkFrame(sidebar, fg_color="transparent")
        brand.grid(row=0, column=0, padx=16, pady=(20, 18), sticky="ew")

        ctk.CTkLabel(
            brand,
            text="YtDownload",
            font=theme.font_title(),
            text_color=theme.TEXT_PRIMARY,
        ).pack(side="left")

        ctk.CTkLabel(
            brand,
            text="PRO",
            font=theme.font_small(bold=True),
            fg_color=theme.ACCENT_PRIMARY,
            text_color="white",
            corner_radius=6,
            padx=7,
            pady=2,
        ).pack(side="left", padx=(8, 0))

        nav_items = [
            ("download", "⬇  Nueva descarga"),
            ("queue", "☰  Cola de descargas"),
            ("history", "◷  Historial"),
            ("settings", "⚙  Configuración"),
        ]
        for idx, (key, label) in enumerate(nav_items, start=1):
            btn = ctk.CTkButton(
                sidebar,
                text=label,
                anchor="w",
                height=40,
                corner_radius=8,
                font=theme.font_body(bold=True),
                fg_color="transparent",
                hover_color=theme.BG_ELEVATED,
                text_color=theme.TEXT_SECONDARY,
                command=lambda k=key: self.show_tab(k),
            )
            btn.grid(row=idx, column=0, padx=12, pady=3, sticky="ew")
            self._nav_buttons[key] = btn

        # Footer inside sidebar
        footer = ctk.CTkFrame(sidebar, fg_color="transparent")
        footer.grid(row=7, column=0, padx=12, pady=(8, 16), sticky="ew")
        footer.grid_columnconfigure(0, weight=1)

        self.sidebar_stats_label = ctk.CTkLabel(
            footer,
            text="",
            font=theme.font_small(),
            text_color=theme.TEXT_MUTED,
            anchor="w",
        )
        self.sidebar_stats_label.grid(row=0, column=0, padx=4, pady=(0, 8), sticky="w")

        ctk.CTkButton(
            footer,
            text="Abrir carpeta Descargas",
            height=34,
            corner_radius=8,
            fg_color=theme.BTN_SECONDARY,
            hover_color=theme.BTN_SECONDARY_HOVER,
            text_color=theme.TEXT_PRIMARY,
            font=theme.font_small(bold=True),
            command=lambda: open_in_folder(self.settings.output_dir),
        ).grid(row=1, column=0, pady=(0, 8), sticky="ew")

        self.theme_var = ctk.StringVar(value="Oscuro" if self.settings.theme_mode == "dark" else "Claro")
        ctk.CTkSegmentedButton(
            footer,
            values=["Oscuro", "Claro"],
            variable=self.theme_var,
            selected_color=theme.ACCENT_PRIMARY,
            selected_hover_color=theme.ACCENT_HOVER,
            command=self._on_sidebar_theme_toggle,
        ).grid(row=2, column=0, sticky="ew")

    def _build_views(self) -> None:
        container = ctk.CTkFrame(self, fg_color="transparent")
        container.grid(row=0, column=1, sticky="nsew")
        container.grid_rowconfigure(0, weight=1)
        container.grid_columnconfigure(0, weight=1)
        self._container = container

        self.download_view = DownloadView(
            container,
            queue_manager=self.queue_manager,
            get_settings=lambda: self.settings,
            on_navigate_queue=lambda: self.show_tab("queue"),
        )
        self.queue_view = QueueView(
            container,
            queue_manager=self.queue_manager,
            on_concurrency_change=self._on_concurrency_changed_from_queue,
        )
        self.history_view = HistoryView(
            container,
            history_repo=self.history_repo,
            queue_manager=self.queue_manager,
            get_settings=lambda: self.settings,
            on_navigate_queue=lambda: self.show_tab("queue"),
        )
        self.settings_view = SettingsView(
            container,
            settings=self.settings,
            on_save=self._on_settings_saved,
            bridge_port=self.bridge_port,
        )

        self._views = {
            "download": self.download_view,
            "queue": self.queue_view,
            "history": self.history_view,
            "settings": self.settings_view,
        }

    def _build_status_bar(self) -> None:
        bar = ctk.CTkFrame(
            self,
            height=28,
            fg_color=theme.BG_SIDEBAR,
            border_width=1,
            border_color=theme.BORDER_SUBTLE,
            corner_radius=0,
        )
        bar.grid(row=1, column=1, sticky="ew")
        bar.grid_columnconfigure(0, weight=1)
        bar.grid_propagate(False)

        self.status_left_label = ctk.CTkLabel(
            bar,
            text="Velocidad: 0 B/s",
            font=theme.font_small(),
            text_color=theme.TEXT_SECONDARY,
            anchor="w",
        )
        self.status_left_label.grid(row=0, column=0, padx=14, pady=3, sticky="w")

        self.status_right_label = ctk.CTkLabel(
            bar,
            text="",
            font=theme.font_small(),
            text_color=theme.TEXT_MUTED,
            anchor="e",
        )
        self.status_right_label.grid(row=0, column=1, padx=14, pady=3, sticky="e")

    def _poll_status_bar(self) -> None:
        if self._quitting:
            return
        try:
            if not self.winfo_exists():
                return
            if self.winfo_viewable():
                self._update_status_bar()
            self._status_poll_id = self.after(1000, self._poll_status_bar)
        except Exception:
            pass

    def _update_status_bar(self) -> None:
        speed = self.queue_manager.total_active_speed_bps()
        active = self.queue_manager.active_count()
        pending = self.queue_manager.pending_or_active_count()
        speed_txt = format_speed(speed) if speed > 0 else "0 B/s"
        self.status_left_label.configure(
            text=f"Velocidad global: {speed_txt}  ·  Activas: {active}  ·  En cola: {pending}"
        )

        try:
            free_bytes = shutil.disk_usage(self.settings.output_dir).free
            disk_txt = f"Espacio libre: {format_bytes(free_bytes)}"
        except OSError:
            disk_txt = "Espacio libre: —"

        bridge_txt = f"Puerto :{self.bridge_port}" if self.bridge_port else "Sin puente"
        self.status_right_label.configure(text=f"{bridge_txt}  ·  {disk_txt}")

    def _bind_shortcuts(self) -> None:
        self.bind("<Control-Key-1>", lambda _e: self.show_tab("download"))
        self.bind("<Control-Key-2>", lambda _e: self.show_tab("queue"))
        self.bind("<Control-Key-3>", lambda _e: self.show_tab("history"))
        self.bind("<Control-Key-4>", lambda _e: self.show_tab("settings"))
        self.bind(
            "<Control-Return>",
            lambda _e: self.download_view.submit_download(True) if self._active_tab == "download" else None,
        )

    def show_tab(self, key: str) -> None:
        self._active_tab = key
        for name, view in self._views.items():
            if name == key:
                view.grid(row=0, column=0, sticky="nsew")
            else:
                view.grid_forget()

        for name, btn in self._nav_buttons.items():
            if name == key:
                btn.configure(fg_color=theme.ACCENT_SOFT, text_color=theme.TEXT_PRIMARY)
            else:
                btn.configure(fg_color="transparent", text_color=theme.TEXT_SECONDARY)

        if key == "history":
            self.history_view.refresh()
        elif key == "queue":
            self.queue_view.refresh_all()

    def _on_queue_event(self, event: str, job: Optional[DownloadJob]) -> None:
        def dispatch():
            self.queue_view.handle_queue_event(event, job)
            self._refresh_sidebar_stats()
            if event in {"completed", "error"} and self._active_tab == "history":
                self.history_view.refresh()

        self._dispatch_ui(dispatch)

    def _poll_ui_events(self) -> None:
        if self._quitting:
            return
        try:
            if not self.winfo_exists():
                return
            for _ in range(64):
                try:
                    fn = self._ui_queue.get_nowait()
                except queue.Empty:
                    break
                try:
                    fn()
                except Exception:
                    pass
            if not self._quitting and self.winfo_exists():
                self._ui_poll_id = self.after(30, self._poll_ui_events)
        except Exception:
            pass

    def _refresh_sidebar_stats(self) -> None:
        pending_active = self.queue_manager.pending_or_active_count()
        queue_label = f"☰  Cola ({pending_active})" if pending_active > 0 else "☰  Cola de descargas"
        self._nav_buttons["queue"].configure(text=queue_label)

        stats = self.history_repo.get_stats()
        self.sidebar_stats_label.configure(
            text=f"{self.queue_manager.active_count()} activas · {stats['completed']} completadas"
        )

    def _on_sidebar_theme_toggle(self, choice: str) -> None:
        mode = "dark" if choice == "Oscuro" else "light"
        self.settings.theme_mode = mode
        self.queue_repo.save_settings(self.settings)
        self.settings_view.sync_theme_display(mode)
        ctk.set_appearance_mode(mode)
        self.after(50, self.queue_view.redraw_theme)

    def _on_concurrency_changed_from_queue(self, value: int) -> None:
        self.settings.max_concurrent_downloads = value
        self.queue_repo.save_settings(self.settings)

    def _on_settings_saved(self, new_settings: AppSettings) -> None:
        self.settings = new_settings
        ensure_runtime_dirs(new_settings.output_dir)
        self.queue_repo.save_settings(new_settings)
        self.queue_manager.set_max_concurrent(new_settings.max_concurrent_downloads)
        self.queue_manager.set_desktop_notifications(new_settings.desktop_notifications)
        self.queue_view.set_concurrency_display(new_settings.max_concurrent_downloads)
        self.download_view.apply_settings_defaults(new_settings)
        self.theme_var.set("Oscuro" if new_settings.theme_mode == "dark" else "Claro")
        ctk.set_appearance_mode(new_settings.theme_mode)
        self.after(50, self.queue_view.redraw_theme)

    def _dispatch_ui(self, fn: Callable[[], None]) -> None:
        if self._quitting:
            return
        self._ui_queue.put(fn)

    def _handle_external_load_url(self, url: str) -> None:
        def _load():
            self.show_tab("download")
            self.download_view.load_url_and_analyze(url)
            self._bring_to_front()

        self._dispatch_ui(_load)

    def _bring_to_front(self) -> None:
        def _raise():
            try:
                self.deiconify()
                self.lift()
                self.focus_force()
            except Exception:
                pass

        self._dispatch_ui(_raise)

    def _on_close(self) -> None:
        if not self._quitting and self.settings.minimize_to_tray and self._tray_active and self.tray.available:
            self.withdraw()
            return
        self.force_quit()

    def force_quit(self) -> None:
        if self._quitting:
            return
        self._quitting = True
        for attr in ("_ui_poll_id", "_status_poll_id"):
            timer_id = getattr(self, attr, None)
            if timer_id is not None:
                try:
                    self.after_cancel(timer_id)
                except Exception:
                    pass
                setattr(self, attr, None)
        try:
            self.tray.stop()
        except Exception:
            pass
        try:
            self.bridge_server.stop()
        except Exception:
            pass
        try:
            self.queue_manager.shutdown()
        finally:
            try:
                self.db.close()
            except Exception:
                pass
            try:
                self.destroy()
            except Exception:
                pass
