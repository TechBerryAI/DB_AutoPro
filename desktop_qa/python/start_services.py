"""Report whether the API port and desktop window are already in use.

The PowerShell runner uses this so it does not start a second API or GUI.
"""

from __future__ import annotations

import json
import socket

from common import log, record


def _port_open(port: int) -> bool:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.settimeout(1.5)
        return sock.connect_ex(("127.0.0.1", port)) == 0


def _window_titles() -> list[str]:
    try:
        import win32gui
    except ImportError:
        return []
    titles: list[str] = []

    def visit(hwnd, _acc) -> None:
        if win32gui.IsWindowVisible(hwnd):
            title = (win32gui.GetWindowText(hwnd) or "").strip()
            if title:
                titles.append(title)

    win32gui.EnumWindows(visit, None)
    return titles


def main() -> int:
    from backend.core.config import get_settings

    settings = get_settings()
    port = int(settings.api_port)
    api_up = _port_open(port)
    titles = _window_titles()
    gui_up = any("Database Automation Pro" in title for title in titles)
    payload = {
        "api_host": "127.0.0.1",
        "api_port": port,
        "api_running": api_up,
        "gui_running": gui_up,
    }
    print(json.dumps(payload), flush=True)
    if api_up:
        record("API already running", "PASS", f"127.0.0.1:{port} is accepting connections")
    else:
        record("API already running", "SKIP", f"127.0.0.1:{port} is not listening yet")
    if gui_up:
        record("Desktop already running", "PASS", "Database Automation Pro window is open")
    else:
        record("Desktop already running", "SKIP", "Desktop window is not open yet")
    log(f"service check port={port} api={api_up} gui={gui_up}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
