"""Application entry point for YtDownload Pro with single-instance guard."""

from __future__ import annotations

import signal
import sys

from app.bridge.native_host import focus_existing_instance
from app.ui.app_window import AppWindow


def main() -> None:
    """Launch the desktop GUI, focusing an existing instance if already running."""
    initial_url = sys.argv[1] if len(sys.argv) > 1 else None
    if focus_existing_instance(initial_url=initial_url):
        return

    app = AppWindow(initial_url=initial_url)

    def _handle_signal(_signum, _frame):
        app.after(0, app.force_quit)

    for sig in (signal.SIGINT, signal.SIGTERM):
        try:
            signal.signal(sig, _handle_signal)
        except Exception:
            pass

    app.mainloop()


if __name__ == "__main__":
    main()
