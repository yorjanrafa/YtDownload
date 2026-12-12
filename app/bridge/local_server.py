"""Localhost HTTP JSON bridge server embedded in YtDownload Pro."""

from __future__ import annotations

import atexit
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import threading
from typing import Callable, Optional

from app.bridge.protocol import (
    BRIDGE_HOST,
    BRIDGE_PORT_RANGE,
    BRIDGE_STATE_PATH,
    is_extension_origin,
    payload_to_download_request,
)
from app.engine.queue_manager import QueueManager
from app.models import AppSettings


_MAX_BODY_BYTES = 128 * 1024


class LocalBridgeServer:
    """Lightweight localhost HTTP server allowing browser extensions to enqueue downloads."""

    def __init__(
        self,
        queue_manager: QueueManager,
        get_settings: Callable[[], AppSettings],
        on_focus: Optional[Callable[[], None]] = None,
        on_load_url: Optional[Callable[[str], None]] = None,
        state_path: Path = BRIDGE_STATE_PATH,
        port_range: range = BRIDGE_PORT_RANGE,
    ) -> None:
        self.queue_manager = queue_manager
        self._get_settings = get_settings
        self._on_focus = on_focus
        self._on_load_url = on_load_url
        self._state_path = Path(state_path)
        self._port_range = port_range

        self._server: Optional[ThreadingHTTPServer] = None
        self._thread: Optional[threading.Thread] = None
        self.port: Optional[int] = None
        self._atexit_registered = False

    def start(self) -> int:
        """Bind to an available localhost port and serve requests in a daemon thread."""
        if self._server is not None and self.port is not None:
            return self.port

        bridge = self

        class BridgeHandler(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def log_message(self, format, *args):
                return

            def _send_json(self, status_code: int, body: dict, origin: Optional[str] = None) -> None:
                raw = json.dumps(body, ensure_ascii=False).encode("utf-8")
                self.send_response(status_code)
                self.send_header("Content-Type", "application/json; charset=utf-8")
                self.send_header("Content-Length", str(len(raw)))
                self.send_header("Cache-Control", "no-store")
                if is_extension_origin(origin):
                    self.send_header("Access-Control-Allow-Origin", origin)
                    self.send_header("Vary", "Origin")
                self.end_headers()
                self.wfile.write(raw)

            def _is_authorized_mutation(self) -> bool:
                origin = self.headers.get("Origin")
                if is_extension_origin(origin):
                    return True
                if not origin and self.headers.get("X-YtDownload-Client") == "native-host":
                    return True
                return False

            def do_OPTIONS(self) -> None:
                origin = self.headers.get("Origin")
                if not is_extension_origin(origin):
                    self.send_response(403)
                    self.send_header("Content-Length", "0")
                    self.end_headers()
                    return
                self.send_response(204)
                self.send_header("Access-Control-Allow-Origin", origin)
                self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
                self.send_header("Access-Control-Allow-Headers", "Content-Type, X-YtDownload-Client")
                self.send_header("Content-Length", "0")
                self.end_headers()

            def do_GET(self) -> None:
                origin = self.headers.get("Origin")
                if origin and not is_extension_origin(origin):
                    self._send_json(403, {"ok": False, "error": "Origin no autorizado"}, origin)
                    return

                if self.path == "/api/health":
                    self._send_json(
                        200,
                        {
                            "ok": True,
                            "app": "YtDownload Pro",
                            "port": bridge.port,
                            "active": bridge.queue_manager.active_count(),
                            "queued": bridge.queue_manager.pending_or_active_count(),
                        },
                        origin,
                    )
                    return

                if self.path == "/api/defaults":
                    s = bridge._get_settings()
                    self._send_json(
                        200,
                        {
                            "ok": True,
                            "defaults": {
                                "media_type": s.default_media_type,
                                "output_format": s.default_format,
                                "quality": s.default_quality,
                                "audio_quality": s.default_audio_quality,
                                "segments": s.default_segments,
                                "output_dir": s.output_dir,
                            },
                        },
                        origin,
                    )
                    return

                self._send_json(404, {"ok": False, "error": "Endpoint no encontrado"}, origin)

            def do_POST(self) -> None:
                origin = self.headers.get("Origin")
                if not self._is_authorized_mutation():
                    self._send_json(403, {"ok": False, "error": "Acceso denegado"}, origin)
                    return

                try:
                    length = int(self.headers.get("Content-Length") or "0")
                except ValueError:
                    self._send_json(400, {"ok": False, "error": "Content-Length inválido"}, origin)
                    return

                if length > _MAX_BODY_BYTES:
                    self._send_json(413, {"ok": False, "error": "Payload demasiado grande"}, origin)
                    return

                raw = self.rfile.read(length) if length > 0 else b"{}"
                try:
                    payload = json.loads(raw.decode("utf-8")) if raw else {}
                except Exception:
                    self._send_json(400, {"ok": False, "error": "JSON inválido"}, origin)
                    return

                if self.path == "/api/focus":
                    if bridge._on_focus:
                        bridge._on_focus()
                    self._send_json(200, {"ok": True}, origin)
                    return

                if self.path == "/api/load_url":
                    url = str(payload.get("url") or "").strip()
                    if not url:
                        self._send_json(400, {"ok": False, "error": "URL vacía"}, origin)
                        return
                    if bridge._on_load_url:
                        bridge._on_load_url(url)
                    elif bridge._on_focus:
                        bridge._on_focus()
                    self._send_json(200, {"ok": True}, origin)
                    return

                if self.path == "/api/enqueue":
                    try:
                        settings = bridge._get_settings()
                        req, meta = payload_to_download_request(payload, settings)
                        job = bridge.queue_manager.enqueue(req, metadata=meta, priority=5)
                        if payload.get("focus_app") and bridge._on_focus:
                            bridge._on_focus()
                        self._send_json(
                            200,
                            {"ok": True, "job_id": job.id, "title": job.title},
                            origin,
                        )
                    except ValueError as exc:
                        self._send_json(400, {"ok": False, "error": str(exc)}, origin)
                    return

                self._send_json(404, {"ok": False, "error": "Endpoint no encontrado"}, origin)

        last_err: Optional[Exception] = None
        for candidate in self._port_range:
            try:
                server = ThreadingHTTPServer((BRIDGE_HOST, candidate), BridgeHandler)
                server.daemon_threads = True
                self._server = server
                self.port = int(server.server_port)
                self._write_state()
                if not self._atexit_registered:
                    atexit.register(self.stop)
                    self._atexit_registered = True
                self._thread = threading.Thread(target=server.serve_forever, daemon=True, name="bridge-http")
                self._thread.start()
                return self.port
            except OSError as exc:
                last_err = exc
                continue

        raise RuntimeError(f"No se pudo iniciar el servidor puente local: {last_err}")

    def _write_state(self) -> None:
        self._state_path.parent.mkdir(parents=True, exist_ok=True)
        payload = {"host": BRIDGE_HOST, "port": self.port, "pid": os.getpid()}
        self._state_path.write_text(json.dumps(payload), encoding="utf-8")

    def stop(self) -> None:
        if self._server is not None:
            try:
                self._server.shutdown()
                self._server.server_close()
            except Exception:
                pass
            self._server = None
        self.port = None
        try:
            if self._state_path.exists():
                self._state_path.unlink()
        except OSError:
            pass
