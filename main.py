"""Application entry point for YtDownload Pro."""

from __future__ import annotations

import sys

from app.ui.app_window import AppWindow


def main() -> None:
    """Launch the desktop GUI, optionally preloading a URL passed on the command line."""
    initial_url = sys.argv[1] if len(sys.argv) > 1 else None
    app = AppWindow(initial_url=initial_url)
    app.mainloop()


if __name__ == "__main__":
    main()
