"""New Download view: URL analysis, thumbnail preview, format/quality, and segment acceleration."""

from __future__ import annotations

import threading
from tkinter import filedialog
from typing import Callable, Optional

import customtkinter as ctk

from app.config import AUDIO_FORMATS, AUDIO_QUALITIES, SEGMENT_COUNTS, VIDEO_FORMATS, VIDEO_QUALITIES
from app.engine.extractor import analyze_url
from app.engine.queue_manager import QueueManager
from app.models import AppSettings, DownloadRequest, PlaylistItem, VideoMetadata
from app.ui import theme
from app.ui.components.preview_card import PreviewCard
from app.ui.views.playlist_modal import PlaylistModal
from app.utils.formatting import format_bytes, is_valid_url


class DownloadView(ctk.CTkScrollableFrame):
    """Main workspace to analyze links and enqueue accelerated downloads."""

    def __init__(
        self,
        master,
        queue_manager: QueueManager,
        get_settings: Callable[[], AppSettings],
        on_navigate_queue: Callable[[], None],
    ) -> None:
        super().__init__(master, fg_color="transparent")
        self.queue_manager = queue_manager
        self._get_settings = get_settings
        self._on_navigate_queue = on_navigate_queue

        self._current_meta: Optional[VideoMetadata] = None
        self._analyze_seq = 0
        self._quality_map: dict[str, str] = {q: q for q in VIDEO_QUALITIES}

        self.grid_columnconfigure(0, weight=1)
        self._build_ui()
        self.apply_settings_defaults(get_settings())

    def _build_ui(self) -> None:
        settings = self._get_settings()

        # Page Header
        header = ctk.CTkFrame(self, fg_color="transparent")
        header.grid(row=0, column=0, padx=24, pady=(20, 12), sticky="ew")
        header.grid_columnconfigure(0, weight=1)

        ctk.CTkLabel(
            header,
            text="Nueva descarga",
            font=theme.font_title(),
            text_color=theme.TEXT_PRIMARY,
            anchor="w",
        ).grid(row=0, column=0, sticky="w")

        ctk.CTkLabel(
            header,
            text="Pega un enlace de video o playlist y acelera la descarga con múltiples segmentos paralelos.",
            font=theme.font_small(),
            text_color=theme.TEXT_SECONDARY,
            anchor="w",
        ).grid(row=1, column=0, pady=(2, 0), sticky="w")

        # URL input card
        url_card = ctk.CTkFrame(
            self,
            fg_color=theme.BG_CARD,
            border_width=1,
            border_color=theme.BORDER_SUBTLE,
            corner_radius=10,
        )
        url_card.grid(row=1, column=0, padx=24, pady=(0, 12), sticky="ew")
        url_card.grid_columnconfigure(0, weight=1)

        self.url_var = ctk.StringVar()
        self.url_var.trace_add("write", self._on_url_changed)
        self.url_entry = ctk.CTkEntry(
            url_card,
            textvariable=self.url_var,
            placeholder_text="https://www.youtube.com/watch?v=...",
            height=40,
            font=theme.font_body(),
            corner_radius=8,
        )
        self.url_entry.grid(row=0, column=0, padx=(12, 8), pady=12, sticky="ew")
        self.url_entry.bind("<Return>", lambda _e: self.analyze_current_url())

        ctk.CTkButton(
            url_card,
            text="Pegar",
            width=76,
            height=40,
            corner_radius=8,
            fg_color=theme.BTN_SECONDARY,
            hover_color=theme.BTN_SECONDARY_HOVER,
            text_color=theme.TEXT_PRIMARY,
            font=theme.font_body(bold=True),
            command=self.paste_and_analyze,
        ).grid(row=0, column=1, padx=(0, 8), pady=12)

        self.analyze_btn = ctk.CTkButton(
            url_card,
            text="Analizar",
            width=96,
            height=40,
            corner_radius=8,
            fg_color=theme.ACCENT_PRIMARY,
            hover_color=theme.ACCENT_HOVER,
            text_color="white",
            font=theme.font_body(bold=True),
            command=self.analyze_current_url,
        )
        self.analyze_btn.grid(row=0, column=2, padx=(0, 12), pady=12)

        # Preview card
        self.preview_card = PreviewCard(self)
        self.preview_card.grid(row=2, column=0, padx=24, pady=(0, 12), sticky="ew")

        # Playlist action banner (hidden unless playlist detected)
        self.playlist_banner = ctk.CTkFrame(
            self,
            fg_color=theme.ACCENT_SOFT,
            border_width=1,
            border_color=theme.ACCENT_PRIMARY,
            corner_radius=10,
        )
        self.playlist_banner.grid_columnconfigure(0, weight=1)
        self.playlist_label = ctk.CTkLabel(
            self.playlist_banner,
            text="",
            font=theme.font_body(bold=True),
            text_color=theme.TEXT_PRIMARY,
            anchor="w",
        )
        self.playlist_label.grid(row=0, column=0, padx=14, pady=10, sticky="w")
        ctk.CTkButton(
            self.playlist_banner,
            text="Elegir videos",
            width=130,
            height=32,
            fg_color=theme.ACCENT_PRIMARY,
            hover_color=theme.ACCENT_HOVER,
            text_color="white",
            font=theme.font_small(bold=True),
            command=self._open_playlist_modal,
        ).grid(row=0, column=1, padx=14, pady=10)

        # Options card
        opts_card = ctk.CTkFrame(
            self,
            fg_color=theme.BG_CARD,
            border_width=1,
            border_color=theme.BORDER_SUBTLE,
            corner_radius=10,
        )
        opts_card.grid(row=4, column=0, padx=24, pady=(0, 12), sticky="ew")
        opts_card.grid_columnconfigure((0, 1, 2), weight=1)

        # Row 0: Media type, Format, Quality
        ctk.CTkLabel(opts_card, text="Tipo de descarga", font=theme.font_small(bold=True), text_color=theme.TEXT_SECONDARY, anchor="w").grid(
            row=0, column=0, padx=(14, 8), pady=(12, 4), sticky="w"
        )
        ctk.CTkLabel(opts_card, text="Formato", font=theme.font_small(bold=True), text_color=theme.TEXT_SECONDARY, anchor="w").grid(
            row=0, column=1, padx=8, pady=(12, 4), sticky="w"
        )
        self.quality_label = ctk.CTkLabel(
            opts_card,
            text="Calidad de video",
            font=theme.font_small(bold=True),
            text_color=theme.TEXT_SECONDARY,
            anchor="w",
        )
        self.quality_label.grid(row=0, column=2, padx=(8, 14), pady=(12, 4), sticky="w")

        self.media_type_var = ctk.StringVar(value="Video")
        self.media_type_seg = ctk.CTkSegmentedButton(
            opts_card,
            values=["Video", "Audio"],
            variable=self.media_type_var,
            selected_color=theme.ACCENT_PRIMARY,
            selected_hover_color=theme.ACCENT_HOVER,
            command=self._on_media_type_change,
        )
        self.media_type_seg.grid(row=1, column=0, padx=(14, 8), pady=(0, 12), sticky="ew")

        self.format_var = ctk.StringVar(value=settings.default_format)
        self.format_combo = ctk.CTkComboBox(
            opts_card,
            variable=self.format_var,
            values=list(VIDEO_FORMATS),
            state="readonly",
        )
        self.format_combo.grid(row=1, column=1, padx=8, pady=(0, 12), sticky="ew")

        self.quality_var = ctk.StringVar(value=settings.default_quality)
        self.quality_combo = ctk.CTkComboBox(
            opts_card,
            variable=self.quality_var,
            values=list(VIDEO_QUALITIES),
            state="readonly",
        )
        self.quality_combo.grid(row=1, column=2, padx=(8, 14), pady=(0, 12), sticky="ew")

        self.audio_quality_var = ctk.StringVar(value=settings.default_audio_quality)
        self.audio_quality_combo = ctk.CTkComboBox(
            opts_card,
            variable=self.audio_quality_var,
            values=list(AUDIO_QUALITIES),
            state="readonly",
        )

        # Row 2: Segment acceleration
        seg_row = ctk.CTkFrame(opts_card, fg_color=theme.BG_ELEVATED, corner_radius=8)
        seg_row.grid(row=2, column=0, columnspan=3, padx=14, pady=(0, 12), sticky="ew")
        seg_row.grid_columnconfigure(0, weight=1)

        ctk.CTkLabel(
            seg_row,
            text="Aceleración por segmentos (conexiones paralelas)",
            font=theme.font_body(bold=True),
            text_color=theme.TEXT_PRIMARY,
            anchor="w",
        ).grid(row=0, column=0, padx=12, pady=(8, 0), sticky="w")

        ctk.CTkLabel(
            seg_row,
            text="Divide cada stream en múltiples conexiones HTTP/fragmentos simultáneos para máxima velocidad.",
            font=theme.font_small(),
            text_color=theme.TEXT_SECONDARY,
            anchor="w",
        ).grid(row=1, column=0, padx=12, pady=(0, 8), sticky="w")

        self.segments_var = ctk.StringVar(value=f"{settings.default_segments} seg")
        self.segments_seg = ctk.CTkSegmentedButton(
            seg_row,
            values=[f"{n} seg" for n in SEGMENT_COUNTS],
            variable=self.segments_var,
            selected_color=theme.ACCENT_PRIMARY,
            selected_hover_color=theme.ACCENT_HOVER,
        )
        self.segments_seg.grid(row=0, column=1, rowspan=2, padx=12, pady=10, sticky="e")

        # Row 3: Extras + Subtitles + Output directory
        extras = ctk.CTkFrame(opts_card, fg_color="transparent")
        extras.grid(row=3, column=0, columnspan=3, padx=14, pady=(0, 12), sticky="ew")
        extras.grid_columnconfigure(3, weight=1)

        self.embed_thumb_var = ctk.BooleanVar(value=settings.embed_thumbnail)
        ctk.CTkCheckBox(
            extras,
            text="Embeber miniatura",
            variable=self.embed_thumb_var,
            font=theme.font_small(),
            fg_color=theme.ACCENT_PRIMARY,
            hover_color=theme.ACCENT_HOVER,
        ).grid(row=0, column=0, padx=(0, 14), sticky="w")

        self.embed_meta_var = ctk.BooleanVar(value=settings.embed_metadata)
        ctk.CTkCheckBox(
            extras,
            text="Embeber metadatos",
            variable=self.embed_meta_var,
            font=theme.font_small(),
            fg_color=theme.ACCENT_PRIMARY,
            hover_color=theme.ACCENT_HOVER,
        ).grid(row=0, column=1, padx=(0, 14), sticky="w")

        self.subtitles_var = ctk.BooleanVar(value=False)
        ctk.CTkCheckBox(
            extras,
            text="Subtítulos",
            variable=self.subtitles_var,
            font=theme.font_small(),
            fg_color=theme.ACCENT_PRIMARY,
            hover_color=theme.ACCENT_HOVER,
            command=self._on_subtitles_toggle,
        ).grid(row=0, column=2, padx=(0, 8), sticky="w")

        self.sub_lang_var = ctk.StringVar(value="es")
        self.sub_lang_combo = ctk.CTkComboBox(
            extras,
            variable=self.sub_lang_var,
            values=["es", "en", "pt", "fr"],
            width=72,
            state="disabled",
        )
        self.sub_lang_combo.grid(row=0, column=3, sticky="w")

        self.sponsorblock_var = ctk.BooleanVar(value=settings.sponsorblock_remove)
        ctk.CTkCheckBox(
            extras,
            text="Omitir patrocinadores / intros (SponsorBlock)",
            variable=self.sponsorblock_var,
            font=theme.font_small(),
            fg_color=theme.ACCENT_PRIMARY,
            hover_color=theme.ACCENT_HOVER,
        ).grid(row=1, column=0, columnspan=4, pady=(8, 0), sticky="w")

        dir_row = ctk.CTkFrame(opts_card, fg_color="transparent")
        dir_row.grid(row=4, column=0, columnspan=3, padx=14, pady=(0, 14), sticky="ew")
        dir_row.grid_columnconfigure(1, weight=1)

        ctk.CTkLabel(
            dir_row,
            text="Carpeta:",
            font=theme.font_small(bold=True),
            text_color=theme.TEXT_SECONDARY,
        ).grid(row=0, column=0, padx=(0, 8), sticky="w")

        self.output_dir_var = ctk.StringVar(value=settings.output_dir)
        ctk.CTkLabel(
            dir_row,
            textvariable=self.output_dir_var,
            font=theme.font_mono(11),
            text_color=theme.TEXT_PRIMARY,
            anchor="w",
        ).grid(row=0, column=1, sticky="ew")

        ctk.CTkButton(
            dir_row,
            text="Cambiar...",
            width=84,
            height=28,
            fg_color=theme.BTN_SECONDARY,
            hover_color=theme.BTN_SECONDARY_HOVER,
            text_color=theme.TEXT_PRIMARY,
            font=theme.font_small(bold=True),
            command=self._choose_output_dir,
        ).grid(row=0, column=2, padx=(8, 0))

        # Action footer
        footer = ctk.CTkFrame(self, fg_color="transparent")
        footer.grid(row=5, column=0, padx=24, pady=(0, 20), sticky="ew")
        footer.grid_columnconfigure(0, weight=1)

        self.feedback_label = ctk.CTkLabel(
            footer,
            text="",
            font=theme.font_small(bold=True),
            text_color=theme.ACCENT_PRIMARY,
            anchor="w",
        )
        self.feedback_label.grid(row=0, column=0, sticky="w")

        ctk.CTkButton(
            footer,
            text="Agregar a la cola",
            width=154,
            height=40,
            corner_radius=8,
            fg_color=theme.BTN_SECONDARY,
            hover_color=theme.BTN_SECONDARY_HOVER,
            text_color=theme.TEXT_PRIMARY,
            font=theme.font_body(bold=True),
            command=lambda: self.submit_download(go_to_queue=False),
        ).grid(row=0, column=1, padx=(0, 10))

        ctk.CTkButton(
            footer,
            text="Descargar ahora",
            width=164,
            height=40,
            corner_radius=8,
            fg_color=theme.ACCENT_PRIMARY,
            hover_color=theme.ACCENT_HOVER,
            text_color="white",
            font=theme.font_body(bold=True),
            command=lambda: self.submit_download(go_to_queue=True),
        ).grid(row=0, column=2)

    def apply_settings_defaults(self, settings: AppSettings) -> None:
        is_audio = settings.default_media_type == "audio"
        self.media_type_var.set("Audio" if is_audio else "Video")
        self._on_media_type_change("Audio" if is_audio else "Video")
        self.format_var.set(settings.default_format)
        self.quality_var.set(settings.default_quality)
        self.audio_quality_var.set(settings.default_audio_quality)
        self.segments_var.set(f"{settings.default_segments} seg")
        self.embed_thumb_var.set(settings.embed_thumbnail)
        self.embed_meta_var.set(settings.embed_metadata)
        self.sponsorblock_var.set(settings.sponsorblock_remove)
        self.output_dir_var.set(settings.output_dir)

    def _on_url_changed(self, *_args) -> None:
        current = self.url_var.get().strip()
        if self._current_meta is not None and current != self._current_meta.url:
            self._current_meta = None
            self.playlist_banner.grid_forget()
            self._reset_dynamic_options()

    def _reset_dynamic_options(self) -> None:
        self._quality_map = {q: q for q in VIDEO_QUALITIES}
        self.quality_combo.configure(values=list(VIDEO_QUALITIES))
        if self.quality_var.get() not in self._quality_map:
            self.quality_var.set(self._get_settings().default_quality)
        self.sub_lang_combo.configure(values=["es", "en", "pt", "fr"])

    def load_url_and_analyze(self, url: str) -> None:
        self.url_var.set(url.strip())
        self.analyze_current_url()

    def paste_and_analyze(self) -> None:
        try:
            text = self.winfo_toplevel().clipboard_get().strip()
        except Exception:
            text = ""
        if text:
            self.url_var.set(text)
            self.analyze_current_url()
        else:
            self._set_feedback("El portapapeles está vacío.", error=True)

    def analyze_current_url(self) -> None:
        url = self.url_var.get().strip()
        if not is_valid_url(url):
            self.preview_card.show_error("Ingresa un enlace HTTP/HTTPS válido de YouTube.")
            self._set_feedback("URL inválida.", error=True)
            return

        self._analyze_seq += 1
        seq = self._analyze_seq
        self._current_meta = None
        self.playlist_banner.grid_forget()
        self._reset_dynamic_options()
        self.preview_card.show_loading(url)
        self.analyze_btn.configure(state="disabled", text="...")
        self._set_feedback("Analizando enlace...", error=False)

        def worker():
            try:
                meta = analyze_url(url)
                self._run_on_ui(lambda: self._on_analysis_success(seq, meta))
            except Exception as exc:
                self._run_on_ui(lambda err=str(exc): self._on_analysis_error(seq, err))

        threading.Thread(target=worker, daemon=True).start()

    def _run_on_ui(self, fn: Callable[[], None]) -> None:
        try:
            if self.winfo_exists():
                self.after(0, fn)
        except Exception:
            pass

    def _on_analysis_success(self, seq: int, meta: VideoMetadata) -> None:
        if seq != self._analyze_seq:
            return
        self.analyze_btn.configure(state="normal", text="Analizar")
        self._current_meta = meta
        self.preview_card.show_metadata(meta)
        self._set_feedback("", error=False)

        if meta.is_playlist:
            self._reset_dynamic_options()
            self.playlist_label.configure(
                text=f"Playlist con {len(meta.playlist_items)} videos lista para seleccionar"
            )
            self.playlist_banner.grid(row=3, column=0, padx=24, pady=(0, 12), sticky="ew")
        else:
            self._populate_dynamic_qualities(meta)
            self._populate_dynamic_subtitles(meta)

    def _on_analysis_error(self, seq: int, error: str) -> None:
        if seq != self._analyze_seq:
            return
        self.analyze_btn.configure(state="normal", text="Analizar")
        self.preview_card.show_error(error[:140])
        self._set_feedback("No se pudo obtener la información del enlace.", error=True)

    def _populate_dynamic_qualities(self, meta: VideoMetadata) -> None:
        labels = ["Mejor"]
        qmap = {"Mejor": "Mejor"}
        for h in meta.available_heights:
            est = format_bytes(meta.estimated_sizes.get(h))
            label = f"{h}p (~{est})" if est != "—" else f"{h}p"
            labels.append(label)
            qmap[label] = f"{h}p"
        self._quality_map = qmap
        self.quality_combo.configure(values=labels)
        if self.quality_var.get() not in qmap:
            self.quality_var.set("Mejor")

    def _populate_dynamic_subtitles(self, meta: VideoMetadata) -> None:
        if not meta.subtitles:
            self.sub_lang_combo.configure(values=["es", "en", "pt", "fr"])
            return
        preferred = ["es", "en", "pt", "fr"]
        ordered = [lang for lang in preferred if lang in meta.subtitles] + [
            lang for lang in meta.subtitles if lang not in preferred
        ]
        self.sub_lang_combo.configure(values=ordered)
        if self.sub_lang_var.get() not in ordered:
            self.sub_lang_var.set(ordered[0])

    def _on_media_type_change(self, selection: str) -> None:
        if selection == "Audio":
            self.format_combo.configure(values=list(AUDIO_FORMATS))
            if self.format_var.get() not in AUDIO_FORMATS:
                self.format_var.set("mp3")
            self.quality_label.configure(text="Calidad de audio (kbps)")
            self.quality_combo.grid_forget()
            self.audio_quality_combo.grid(row=1, column=2, padx=(8, 14), pady=(0, 12), sticky="ew")
        else:
            self.format_combo.configure(values=list(VIDEO_FORMATS))
            if self.format_var.get() not in VIDEO_FORMATS:
                self.format_var.set("mp4")
            self.quality_label.configure(text="Calidad de video")
            self.audio_quality_combo.grid_forget()
            self.quality_combo.grid(row=1, column=2, padx=(8, 14), pady=(0, 12), sticky="ew")
            self.quality_combo.configure(state="readonly")

    def _on_subtitles_toggle(self) -> None:
        self.sub_lang_combo.configure(state="readonly" if self.subtitles_var.get() else "disabled")

    def _choose_output_dir(self) -> None:
        chosen = filedialog.askdirectory(initialdir=self.output_dir_var.get())
        if chosen:
            self.output_dir_var.set(chosen)

    def _build_request(self) -> DownloadRequest:
        settings = self._get_settings()
        media_type = "audio" if self.media_type_var.get() == "Audio" else "video"
        raw_quality = self.quality_var.get()
        quality = self._quality_map.get(raw_quality, raw_quality)
        seg_num = int(self.segments_var.get().split()[0])
        return DownloadRequest(
            url=self.url_var.get().strip(),
            media_type=media_type,
            output_format=self.format_var.get(),
            quality=quality,
            segments=seg_num,
            output_dir=self.output_dir_var.get(),
            filename_template=settings.filename_template,
            embed_thumbnail=self.embed_thumb_var.get(),
            embed_metadata=self.embed_meta_var.get(),
            download_subtitles=self.subtitles_var.get(),
            subtitle_lang=self.sub_lang_var.get(),
            speed_limit_kbps=settings.speed_limit_kbps,
            audio_quality=self.audio_quality_var.get(),
            collision_policy=settings.collision_policy,
            sponsorblock_remove=self.sponsorblock_var.get(),
        )

    def _open_playlist_modal(self) -> None:
        if not self._current_meta or not self._current_meta.is_playlist:
            return
        req = self._build_request()

        def on_chosen(items: list[PlaylistItem]) -> None:
            self.queue_manager.enqueue_playlist(items, req)
            self._set_feedback(f"Se agregaron {len(items)} videos a la cola.", error=False)
            self._on_navigate_queue()

        PlaylistModal(
            self.winfo_toplevel(),
            self._current_meta.playlist_title,
            self._current_meta.playlist_items,
            on_chosen,
        )

    def submit_download(self, go_to_queue: bool) -> None:
        url = self.url_var.get().strip()
        if not is_valid_url(url):
            self._set_feedback("Ingresa un enlace HTTP/HTTPS válido.", error=True)
            return

        if self._current_meta and self._current_meta.url == url and self._current_meta.is_playlist:
            self._open_playlist_modal()
            return

        if self.queue_manager.has_active_url(url):
            self._set_feedback("Esta URL ya está en la cola activa o pendiente.", error=True)
            return

        req = self._build_request()
        meta = self._current_meta if (self._current_meta and self._current_meta.url == url) else None
        priority = 10 if go_to_queue else 0
        self.queue_manager.enqueue(req, metadata=meta, priority=priority)
        self._set_feedback("Descarga agregada a la cola.", error=False)
        if go_to_queue:
            self._on_navigate_queue()

    def _set_feedback(self, text: str, error: bool) -> None:
        self.feedback_label.configure(
            text=text,
            text_color=theme.BTN_DANGER if error else theme.ACCENT_PRIMARY,
        )

