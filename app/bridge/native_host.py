#!/home/wow/Downloads/YtDownload-main/.venv/bin/python
"""Native Messaging host for Chromium and Firefox to connect with or launch YtDownload Pro."""

from __future__ import annotations

import json
import os
from pathlib import Path
import struct
import subprocess
import sys
import time
from typing import Any, BinaryIO, Optional
import urllib.error
import urllib.request

PROJECT_ROOT = Path(__file__).resolve().parent.parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from app.bridge.protocol import BRIDGE_HOST, BRIDGE_PORT_RANGE, BRIDGE_STATE_PATH  # noqa: E402
from app.config import DATA_DIR, DEFAULT_DOWNLOADS_DIR  # noqa: E402


def read_native_message(stream: BinaryIO) -> Optional[dict]:
    """Read one length-prefixed Native Messaging JSON frame."""
    raw_len = stream.read(4)
    if not raw_len or len(raw_len) < 4:
        return None
    msg_len = struct.unpack("@I", raw_len)[0]
    if msg_len <= 0 or msg_len > 1024 * 1024:
        return None
    payload = stream.read(msg_len)
    if len(payload) < msg_len:
        return None
    return json.loads(payload.decode("utf-8"))


def write_native_message(stream: BinaryIO, message: dict) -> None:
    """Write one length-prefixed Native Messaging JSON frame."""
    encoded = json.dumps(message, ensure_ascii=False).encode("utf-8")
    stream.write(struct.pack("@I", len(encoded)))
    stream.write(encoded)
    stream.flush()


def _http_json(port: int, path: str, method: str = "GET", body: Optional[dict] = None, timeout: float = 1.5) -> dict:
    url = f"http://{BRIDGE_HOST}:{port}{path}"
    data = json.dumps(body).encode("utf-8") if body is not None else None
    headers = {"X-YtDownload-Client": "native-host"}
    if data is not None:
        headers["Content-Type"] = "application/json"
    req = urllib.request.Request(url, data=data, headers=headers, method=method)
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return json.loads(resp.read().decode("utf-8"))


def _is_pid_alive(pid: int) -> bool:
    if pid <= 0:
        return False
    try:
        os.kill(pid, 0)
        return True
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    except OSError:
        return False


def find_running_bridge(state_path: Path = BRIDGE_STATE_PATH) -> Optional[dict]:
    """Locate a running YtDownload Pro local bridge server and prune stale state files."""
    candidates: list[int] = []
    if state_path.is_file():
        try:
            state = json.loads(state_path.read_text(encoding="utf-8"))
            pid = int(state.get("pid") or 0)
            if pid and not _is_pid_alive(pid):
                try:
                    state_path.unlink()
                except OSError:
                    pass
            elif state.get("port"):
                candidates.append(int(state["port"]))
        except Exception:
            try:
                state_path.unlink()
            except OSError:
                pass
    for p in BRIDGE_PORT_RANGE:
        if p not in candidates:
            candidates.append(p)

    for port in candidates:
        try:
            health = _http_json(port, "/api/health", timeout=0.6)
            if health.get("ok"):
                health["port"] = port
                return health
        except Exception:
            continue
    return None


def focus_existing_instance(initial_url: Optional[str] = None, state_path: Path = BRIDGE_STATE_PATH) -> bool:
    """If an instance is already running, focus it (and optionally load a URL) and return True."""
    running = find_running_bridge(state_path=state_path)
    if not running:
        return False
    port = int(running["port"])
    try:
        if initial_url:
            _http_json(port, "/api/load_url", method="POST", body={"url": initial_url}, timeout=1.5)
        else:
            _http_json(port, "/api/focus", method="POST", body={}, timeout=1.5)
        return True
    except Exception:
        return False


def launch_desktop_app() -> None:
    """Spawn YtDownload Pro detached on the user's desktop display."""
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    log_path = DATA_DIR / "app_launch.log"
    env = os.environ.copy()
    env.setdefault("DISPLAY", ":0")
    venv_python = PROJECT_ROOT / ".venv" / "bin" / "python"
    py_exe = str(venv_python if venv_python.is_file() else Path(sys.executable))
    with open(log_path, "ab") as log_fp:
        subprocess.Popen(
            [py_exe, str(PROJECT_ROOT / "main.py")],
            cwd=str(PROJECT_ROOT),
            env=env,
            stdin=subprocess.DEVNULL,
            stdout=log_fp,
            stderr=log_fp,
            start_new_session=True,
        )


def ensure_app_running(wait_seconds: float = 8.0) -> tuple[dict, bool]:
    """Ensure YtDownload Pro is running and return (health_info, launched_now)."""
    running = find_running_bridge()
    if running:
        return running, False

    launch_desktop_app()
    deadline = time.monotonic() + wait_seconds
    while time.monotonic() < deadline:
        running = find_running_bridge()
        if running:
            return running, True
        time.sleep(0.25)

    raise RuntimeError("No se pudo iniciar YtDownload Pro dentro del tiempo límite.")


def handle_request(msg: dict) -> dict[str, Any]:
    """Dispatch one Native Messaging command."""
    action = str(msg.get("action") or "").strip().lower()

    if action == "ping":
        running = find_running_bridge()
        return {
            "ok": True,
            "app_running": bool(running),
            "port": running["port"] if running else None,
        }

    if action == "ensure_app":
        health, launched = ensure_app_running()
        return {"ok": True, "launched": launched, "port": health["port"]}

    if action == "get_defaults":
        running = find_running_bridge()
        if running:
            return _http_json(running["port"], "/api/defaults")
        return {
            "ok": True,
            "defaults": {
                "media_type": "video",
                "output_format": "mp4",
                "quality": "Mejor",
                "audio_quality": "192",
                "segments": 4,
                "output_dir": str(DEFAULT_DOWNLOADS_DIR),
            },
        }

    if action == "enqueue":
        payload = msg.get("payload") or {}
        health, launched = ensure_app_running()
        res = _http_json(health["port"], "/api/enqueue", method="POST", body=payload, timeout=3.0)
        res["launched"] = launched
        res["port"] = health["port"]
        return res

    return {"ok": False, "error": f"Acción no soportada: {action}"}


def main() -> None:
    while True:
        msg = read_native_message(sys.stdin.buffer)
        if msg is None:
            break
        try:
            response = handle_request(msg)
        except Exception as exc:
            response = {"ok": False, "error": str(exc)}
        write_native_message(sys.stdout.buffer, response)


if __name__ == "__main__":
    main()
