"""System tray integration using Linux AyatanaAppIndicator3 via system Python3 helper."""

from __future__ import annotations

import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import threading
from typing import Callable, Optional


def _run_tray_subprocess(icon_path: str) -> None:
    """Entry point executed inside /usr/bin/python3 with PyGObject + AyatanaAppIndicator3."""
    import gi  # type: ignore

    gi.require_version("Gtk", "3.0")
    try:
        gi.require_version("AyatanaAppIndicator3", "0.1")
        from gi.repository import AyatanaAppIndicator3 as AppIndicator3  # type: ignore
    except ValueError:
        gi.require_version("AppIndicator3", "0.1")
        from gi.repository import AppIndicator3  # type: ignore

    from gi.repository import GLib, Gtk  # type: ignore

    def emit(action: str) -> None:
        sys.stdout.write(json.dumps({"action": action}) + "\n")
        sys.stdout.flush()

    indicator = AppIndicator3.Indicator.new(
        "ytdownload-pro-tray",
        icon_path if os.path.isfile(icon_path) else "folder-download",
        AppIndicator3.IndicatorCategory.APPLICATION_STATUS,
    )
    indicator.set_status(AppIndicator3.IndicatorStatus.ACTIVE)
    indicator.set_title("YtDownload Pro")

    menu = Gtk.Menu()

    item_show = Gtk.MenuItem(label="Abrir YtDownload Pro")
    item_show.connect("activate", lambda _w: emit("show"))
    menu.append(item_show)

    menu.append(Gtk.SeparatorMenuItem())

    item_pause = Gtk.MenuItem(label="Pausar todas las descargas")
    item_pause.connect("activate", lambda _w: emit("pause_all"))
    menu.append(item_pause)

    item_resume = Gtk.MenuItem(label="Reanudar descargas")
    item_resume.connect("activate", lambda _w: emit("resume_all"))
    menu.append(item_resume)

    menu.append(Gtk.SeparatorMenuItem())

    item_quit = Gtk.MenuItem(label="Salir completamente")
    item_quit.connect("activate", lambda _w: emit("quit"))
    menu.append(item_quit)

    menu.show_all()
    indicator.set_menu(menu)

    def read_stdin() -> None:
        for line in sys.stdin:
            text = line.strip()
            if not text:
                continue
            try:
                msg = json.loads(text)
            except Exception:
                continue
            if msg.get("cmd") == "quit":
                GLib.idle_add(Gtk.main_quit)
                break

    threading.Thread(target=read_stdin, daemon=True).start()
    Gtk.main()


class TrayController:
    """Manages an optional background GTK tray icon process communicating via JSON stdio."""

    def __init__(
        self,
        icon_path: Path | str,
        on_show: Callable[[], None],
        on_pause_all: Callable[[], None],
        on_resume_all: Callable[[], None],
        on_quit: Callable[[], None],
    ) -> None:
        self.icon_path = str(icon_path)
        self._callbacks = {
            "show": on_show,
            "pause_all": on_pause_all,
            "resume_all": on_resume_all,
            "quit": on_quit,
        }
        self._proc: Optional[subprocess.Popen] = None
        self.available = False

    def start(self) -> bool:
        """Start tray helper if /usr/bin/python3 has GTK/AppIndicator bindings and DISPLAY is set."""
        if not os.environ.get("DISPLAY") and not os.environ.get("WAYLAND_DISPLAY"):
            return False
        sys_py = shutil.which("python3", path="/usr/bin") or "/usr/bin/python3"
        if not os.path.isfile(sys_py):
            return False
        try:
            probe = subprocess.run(
                [
                    sys_py,
                    "-c",
                    "import gi; gi.require_version('Gtk','3.0'); "
                    "gi.require_version('AyatanaAppIndicator3','0.1')",
                ],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                timeout=2,
            )
            if probe.returncode != 0:
                probe = subprocess.run(
                    [
                        sys_py,
                        "-c",
                        "import gi; gi.require_version('Gtk','3.0'); "
                        "gi.require_version('AppIndicator3','0.1')",
                    ],
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                    timeout=2,
                )
            if probe.returncode != 0:
                return False
        except Exception:
            return False

        try:
            self._proc = subprocess.Popen(
                [sys_py, str(Path(__file__).resolve()), "--tray", self.icon_path],
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL,
                text=True,
                bufsize=1,
            )
            self.available = True
            threading.Thread(target=self._listen_events, daemon=True, name="tray-ipc").start()
            return True
        except Exception:
            self._proc = None
            self.available = False
            return False

    def _listen_events(self) -> None:
        proc = self._proc
        if not proc or not proc.stdout:
            return
        try:
            for line in proc.stdout:
                raw = line.strip()
                if not raw:
                    continue
                try:
                    msg = json.loads(raw)
                except Exception:
                    continue
                cb = self._callbacks.get(msg.get("action"))
                if cb:
                    cb()
        except Exception:
            pass
        finally:
            self.available = False

    def stop(self) -> None:
        proc = self._proc
        self._proc = None
        self.available = False
        if proc is None:
            return
        try:
            if proc.stdin:
                proc.stdin.write(json.dumps({"cmd": "quit"}) + "\n")
                proc.stdin.flush()
                proc.stdin.close()
        except Exception:
            pass
        finally:
            self.available = False
        try:
            proc.wait(timeout=1.5)
        except Exception:
            try:
                proc.terminate()
            except Exception:
                pass


if __name__ == "__main__":
    if len(sys.argv) >= 3 and sys.argv[1] == "--tray":
        _run_tray_subprocess(sys.argv[2])
