"""Design tokens, colors, typography, and image loading helpers for Dark/Light UI."""

from __future__ import annotations

from collections import OrderedDict
from pathlib import Path
from typing import Optional

import customtkinter as ctk
from PIL import Image

from app.models import JobStatus


# (Light mode hex, Dark mode hex)
BG_APP = ("#f4f6f9", "#0f1117")
BG_SIDEBAR = ("#ffffff", "#151922")
BG_CARD = ("#ffffff", "#1a202c")
BG_ELEVATED = ("#eef2f6", "#222938")
BORDER_SUBTLE = ("#dce2ea", "#2a3244")

TEXT_PRIMARY = ("#111827", "#f3f4f6")
TEXT_SECONDARY = ("#4b5563", "#9ca3af")
TEXT_MUTED = ("#6b7280", "#6b7280")

ACCENT_PRIMARY = ("#059669", "#10b981")
ACCENT_HOVER = ("#047857", "#059669")
ACCENT_SOFT = ("#d1fae5", "#064e3b")

BTN_SECONDARY = ("#e5e7eb", "#283142")
BTN_SECONDARY_HOVER = ("#d1d5db", "#333f54")
BTN_DANGER = ("#dc2626", "#ef4444")
BTN_DANGER_HOVER = ("#b91c1c", "#dc2626")

STATUS_COLORS: dict[JobStatus, tuple[str, str]] = {
    JobStatus.PENDING: ("#4b5563", "#9ca3af"),
    JobStatus.FETCHING_INFO: ("#2563eb", "#60a5fa"),
    JobStatus.DOWNLOADING: ("#2563eb", "#3b82f6"),
    JobStatus.MERGING: ("#7c3aed", "#a78bfa"),
    JobStatus.PAUSED: ("#d97706", "#f59e0b"),
    JobStatus.CANCELLED: ("#6b7280", "#6b7280"),
    JobStatus.COMPLETED: ("#059669", "#10b981"),
    JobStatus.ERROR: ("#dc2626", "#ef4444"),
}

STATUS_LABELS: dict[JobStatus, str] = {
    JobStatus.PENDING: "En cola",
    JobStatus.FETCHING_INFO: "Analizando",
    JobStatus.DOWNLOADING: "Descargando",
    JobStatus.MERGING: "Procesando",
    JobStatus.PAUSED: "Pausado",
    JobStatus.CANCELLED: "Cancelado",
    JobStatus.COMPLETED: "Completado",
    JobStatus.ERROR: "Error",
}

FONT_FAMILY = "Cantarell"
FONT_MONO = "JetBrainsMono Nerd Font"


def font_title() -> tuple[str, int, str]:
    return (FONT_FAMILY, 20, "bold")


def font_heading() -> tuple[str, int, str]:
    return (FONT_FAMILY, 15, "bold")


def font_body(bold: bool = False) -> tuple:
    return (FONT_FAMILY, 13, "bold") if bold else (FONT_FAMILY, 13)


def font_small(bold: bool = False) -> tuple:
    return (FONT_FAMILY, 11, "bold") if bold else (FONT_FAMILY, 11)


def font_mono(size: int = 11) -> tuple[str, int]:
    return (FONT_MONO, size)


def pick_color(pair: tuple[str, str]) -> str:
    """Resolve a (light, dark) color pair according to active CTk appearance mode."""
    mode = ctk.get_appearance_mode().lower()
    return pair[1] if mode == "dark" else pair[0]


_THUMB_CACHE: OrderedDict[tuple[str, tuple[int, int]], ctk.CTkImage] = OrderedDict()
_THUMB_CACHE_MAX = 80


def clear_thumbnail_memory_cache() -> None:
    """Drop in-memory CTkImage thumbnail references."""
    _THUMB_CACHE.clear()


def load_ctk_thumbnail(path: Optional[str], size: tuple[int, int]) -> Optional[ctk.CTkImage]:
    """Load a cached image file into a CTkImage resized to target dimensions (LRU cached)."""
    if not path:
        return None
    cache_key = (str(path), size)
    cached = _THUMB_CACHE.get(cache_key)
    if cached is not None:
        _THUMB_CACHE.move_to_end(cache_key)
        return cached

    target = Path(path)
    if not target.is_file():
        return None
    try:
        with Image.open(target) as raw:
            img = raw.convert("RGB")
            img.thumbnail(size, Image.Resampling.LANCZOS)
            canvas = Image.new("RGB", size, (22, 26, 35))
            offset = ((size[0] - img.width) // 2, (size[1] - img.height) // 2)
            canvas.paste(img, offset)
            ctk_img = ctk.CTkImage(light_image=canvas, dark_image=canvas, size=size)
            _THUMB_CACHE[cache_key] = ctk_img
            while len(_THUMB_CACHE) > _THUMB_CACHE_MAX:
                _THUMB_CACHE.popitem(last=False)
            return ctk_img
    except Exception:
        return None

