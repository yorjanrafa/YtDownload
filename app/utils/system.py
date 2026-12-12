"""Operating system helpers for opening files, revealing folders, notifications, and tool checks."""

from __future__ import annotations

from pathlib import Path
import shutil
import subprocess
from typing import Any


def open_file(path: str | Path) -> tuple[bool, str]:
    """Open an existing file using the system default application."""
    target = Path(path)
    if not target.exists():
        return False, "El archivo ya no existe en disco."
    try:
        subprocess.Popen(
            ["xdg-open", str(target)],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            start_new_session=True,
        )
        return True, "Abriendo archivo..."
    except OSError as exc:
        return False, f"No se pudo abrir el archivo: {exc}"


def open_in_folder(path: str | Path) -> tuple[bool, str]:
    """Reveal a file in the file manager or open its containing folder."""
    target = Path(path)
    folder = target if target.is_dir() else target.parent

    if target.is_file() and shutil.which("dbus-send"):
        try:
            subprocess.Popen(
                [
                    "dbus-send",
                    "--session",
                    "--dest=org.freedesktop.FileManager1",
                    "--type=method_call",
                    "/org/freedesktop/FileManager1",
                    "org.freedesktop.FileManager1.ShowItems",
                    f"array:string:{target.resolve().as_uri()}",
                    "string:",
                ],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                start_new_session=True,
            )
            return True, "Mostrando archivo en carpeta..."
        except OSError:
            pass

    if not folder.exists():
        return False, "La carpeta destino no existe."
    try:
        subprocess.Popen(
            ["xdg-open", str(folder)],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            start_new_session=True,
        )
        return True, "Abriendo carpeta..."
    except OSError as exc:
        return False, f"No se pudo abrir la carpeta: {exc}"


def copy_to_clipboard(text: str, widget: Any = None) -> bool:
    """Copy text using Tk widget clipboard or xclip fallback."""
    if not text:
        return False
    if widget is not None:
        try:
            widget.clipboard_clear()
            widget.clipboard_append(text)
            widget.update()
            return True
        except Exception:
            pass
    if shutil.which("xclip"):
        try:
            subprocess.run(
                ["xclip", "-selection", "clipboard"],
                input=text.encode("utf-8"),
                check=True,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
            return True
        except OSError:
            pass
    return False


def send_notification(title: str, message: str) -> None:
    """Send a non-blocking desktop notification if notify-send is available."""
    if not shutil.which("notify-send"):
        return
    try:
        subprocess.Popen(
            ["notify-send", "-a", "YtDownload Pro", title, message],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            start_new_session=True,
        )
    except OSError:
        pass


def check_runtime_tools() -> dict[str, dict[str, Any]]:
    """Inspect availability and versions of core runtime dependencies."""
    tools: dict[str, dict[str, Any]] = {}

    for binary, flag in (("ffmpeg", "-version"), ("ffprobe", "-version"), ("node", "--version")):
        bin_path = shutil.which(binary)
        version = None
        if bin_path:
            try:
                out = subprocess.check_output([bin_path, flag], text=True, stderr=subprocess.STDOUT, timeout=3)
                version = out.splitlines()[0].strip() if out else "disponible"
            except Exception:
                version = "disponible"
        tools[binary] = {"available": bool(bin_path), "path": bin_path, "version": version}

    try:
        import yt_dlp

        tools["yt-dlp"] = {"available": True, "path": yt_dlp.__file__, "version": yt_dlp.version.__version__}
    except Exception:
        tools["yt-dlp"] = {"available": False, "path": None, "version": None}

    try:
        import PIL

        tools["Pillow"] = {"available": True, "path": PIL.__file__, "version": PIL.__version__}
    except Exception:
        tools["Pillow"] = {"available": False, "path": None, "version": None}

    return tools

