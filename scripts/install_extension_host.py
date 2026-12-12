#!/home/wow/Downloads/YtDownload-main/.venv/bin/python
"""CLI helper to register YtDownload Pro Native Messaging hosts and build Firefox extension."""

from __future__ import annotations

from pathlib import Path
import sys

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from app.bridge.installer import build_firefox_extension, install_native_hosts  # noqa: E402


def main() -> None:
    extra_ids = sys.argv[1:]
    ff_dir = build_firefox_extension()
    print(f"Extensión Firefox generada en: {ff_dir}")
    installed = install_native_hosts(extra_chromium_ids=extra_ids)
    for browser_name, dest in installed:
        print(f"  [{browser_name}] -> {dest}")


if __name__ == "__main__":
    main()
