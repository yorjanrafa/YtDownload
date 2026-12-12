"""Installer for Native Messaging host manifests (Chromium browsers + Firefox) and Firefox build."""

from __future__ import annotations

import json
from pathlib import Path
import shutil
from typing import Iterable

from app.bridge.protocol import (
    CHROMIUM_EXTENSION_ID,
    FIREFOX_EXTENSION_ID,
    NATIVE_HOST_NAME,
)
from app.config import PROJECT_ROOT


def _chromium_host_targets(home: Path) -> dict[str, Path]:
    return {
        "Google Chrome": home / ".config/google-chrome/NativeMessagingHosts",
        "Brave": home / ".config/BraveSoftware/Brave-Browser/NativeMessagingHosts",
        "Vivaldi": home / ".config/vivaldi/NativeMessagingHosts",
        "Chromium": home / ".config/chromium/NativeMessagingHosts",
    }


def _firefox_host_target(home: Path) -> Path:
    return home / ".mozilla/native-messaging-hosts"


def build_firefox_extension(
    src_dir: Path | None = None,
    out_dir: Path | None = None,
) -> Path:
    """Create a Firefox-compatible MV3 directory from the shared extension source."""
    source = src_dir or (PROJECT_ROOT / "extension")
    target = out_dir or (PROJECT_ROOT / "extension-firefox")

    if target.exists():
        shutil.rmtree(target)
    shutil.copytree(source, target)

    manifest_path = target / "manifest.json"
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))

    # Firefox MV3 uses background.scripts (keeping module type) and gecko ID, without Chromium "key"
    manifest.pop("key", None)
    sw_path = manifest.get("background", {}).get("service_worker", "background/service-worker.js")
    manifest["background"] = {
        "scripts": [sw_path],
        "type": "module",
    }
    manifest["browser_specific_settings"] = {
        "gecko": {
            "id": FIREFOX_EXTENSION_ID,
            "strict_min_version": "121.0",
        }
    }

    manifest_path.write_text(json.dumps(manifest, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    return target


def install_native_hosts(
    home: Path | None = None,
    extra_chromium_ids: Iterable[str] = (),
) -> list[tuple[str, Path]]:
    """Register Native Messaging manifests for Chrome, Brave, Vivaldi, Chromium, and Firefox."""
    user_home = home or Path.home()
    host_script = (PROJECT_ROOT / "app/bridge/native_host.py").resolve()
    host_script.chmod(0o755)

    origins = [f"chrome-extension://{CHROMIUM_EXTENSION_ID}/"]
    for cid in extra_chromium_ids:
        cleaned = cid.strip()
        if cleaned:
            origin = f"chrome-extension://{cleaned}/"
            if origin not in origins:
                origins.append(origin)

    chromium_manifest = {
        "name": NATIVE_HOST_NAME,
        "description": "Native messaging host for YtDownload Pro",
        "path": str(host_script),
        "type": "stdio",
        "allowed_origins": origins,
    }
    firefox_manifest = {
        "name": NATIVE_HOST_NAME,
        "description": "Native messaging host for YtDownload Pro",
        "path": str(host_script),
        "type": "stdio",
        "allowed_extensions": [FIREFOX_EXTENSION_ID],
    }

    installed: list[tuple[str, Path]] = []
    for browser_name, folder in _chromium_host_targets(user_home).items():
        # Install if browser config parent exists (or always create for installed browsers)
        if folder.parent.exists():
            folder.mkdir(parents=True, exist_ok=True)
            dest = folder / f"{NATIVE_HOST_NAME}.json"
            dest.write_text(json.dumps(chromium_manifest, indent=2) + "\n", encoding="utf-8")
            installed.append((browser_name, dest))

    ff_dir = _firefox_host_target(user_home)
    if ff_dir.parent.exists() or shutil.which("firefox"):
        ff_dir.mkdir(parents=True, exist_ok=True)
        dest = ff_dir / f"{NATIVE_HOST_NAME}.json"
        dest.write_text(json.dumps(firefox_manifest, indent=2) + "\n", encoding="utf-8")
        installed.append(("Firefox", dest))

    return installed
