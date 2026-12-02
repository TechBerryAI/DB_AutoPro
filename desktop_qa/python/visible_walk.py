"""Bring Database Automation Pro to the front and click through the real toolbar slowly."""

from __future__ import annotations

import ctypes
import subprocess
import sys
import time
from pathlib import Path

import win32con
import win32gui
from PIL import ImageGrab

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

user32 = ctypes.windll.user32
SWP_NOMOVE = 0x0002
SWP_NOSIZE = 0x0001
HWND_TOPMOST = -1
HWND_NOTOPMOST = -2


def force_front(hwnd: int) -> None:
    fg = user32.GetForegroundWindow()
    fg_thread = user32.GetWindowThreadProcessId(fg, None)
    target_thread = user32.GetWindowThreadProcessId(hwnd, None)
    user32.AttachThreadInput(fg_thread, target_thread, True)
    win32gui.ShowWindow(hwnd, win32con.SW_RESTORE)
    win32gui.ShowWindow(hwnd, win32con.SW_MAXIMIZE)
    user32.SetWindowPos(hwnd, HWND_TOPMOST, 0, 0, 0, 0, SWP_NOMOVE | SWP_NOSIZE)
    user32.SetForegroundWindow(hwnd)
    user32.SetWindowPos(hwnd, HWND_NOTOPMOST, 0, 0, 0, 0, SWP_NOMOVE | SWP_NOSIZE)
    user32.AttachThreadInput(fg_thread, target_thread, False)


def find_windows() -> list[tuple[int, str]]:
    found: list[tuple[int, str]] = []

    def visit(hwnd, _acc) -> None:
        if not win32gui.IsWindowVisible(hwnd):
            return
        title = (win32gui.GetWindowText(hwnd) or "").strip()
        if "Database Automation" in title:
            found.append((hwnd, title))

    win32gui.EnumWindows(visit, None)
    return found


def press_enter() -> None:
    user32.keybd_event(0x0D, 0, 0, 0)
    user32.keybd_event(0x0D, 0, 0x0002, 0)


def green_connect_center() -> tuple[int, int]:
    image = ImageGrab.grab()
    pixels = image.load()
    hits: list[tuple[int, int]] = []
    width, height = image.size
    for y in range(40, min(height, 220)):
        for x in range(width):
            red, green, blue = pixels[x, y][:3]
            if abs(red - 0x10) <= 24 and abs(green - 0x7C) <= 24 and abs(blue - 0x10) <= 24:
                hits.append((x, y))
    if not hits:
        raise RuntimeError("Connect button was not visible. Look at the desktop window.")
    xs = [p[0] for p in hits]
    ys = [p[1] for p in hits]
    return (min(xs) + max(xs)) // 2, (min(ys) + max(ys)) // 2


def click(x: int, y: int, label: str) -> None:
    print(f"CLICK {label} at {x},{y}", flush=True)
    user32.SetCursorPos(x, y)
    time.sleep(0.35)
    user32.mouse_event(0x0002, 0, 0, 0, 0)
    user32.mouse_event(0x0004, 0, 0, 0, 0)
    time.sleep(2.2)


def ensure_app() -> None:
    if find_windows():
        return
    pythonw = ROOT / "venv" / "Scripts" / "pythonw.exe"
    launcher = str(pythonw if pythonw.is_file() else ROOT / "venv" / "Scripts" / "python.exe")
    subprocess.Popen([launcher, str(ROOT / "run_app.py")], cwd=str(ROOT))
    print("LAUNCHED desktop app — watch the screen", flush=True)


def main() -> int:
    ensure_app()
    deadline = time.time() + 25
    windows = find_windows()
    while not windows and time.time() < deadline:
        time.sleep(0.5)
        windows = find_windows()
    if not windows:
        print("APP DID NOT OPEN", flush=True)
        return 1

    sign_in = next(((h, t) for h, t in windows if "sign in" in t.lower()), None)
    if sign_in:
        print("SIGN-IN WINDOW — submitting remembered password", flush=True)
        force_front(sign_in[0])
        time.sleep(1.2)
        press_enter()
        time.sleep(2.5)

    deadline = time.time() + 20
    main_hwnd = None
    while time.time() < deadline:
        main_hwnd = next((h for h, t in find_windows() if "sign in" not in t.lower()), None)
        if main_hwnd:
            break
        time.sleep(0.4)
    if not main_hwnd:
        print("MAIN WINDOW DID NOT OPEN", flush=True)
        return 1

    force_front(main_hwnd)
    time.sleep(0.8)
    print("MAIN WINDOW IS IN FRONT", flush=True)
    cx, cy = green_connect_center()
    print(f"Connect button center {cx},{cy}", flush=True)
    # Toolbar order after Connect: Disconnect, Refresh, separator, Backup, Restore, Migration, Patching.
    steps = [
        ("Backup", 292),
        ("Restore", 382),
        ("Migration", 478),
        ("Patching", 574),
        ("Backup again", 292),
    ]
    for label, dx in steps:
        force_front(main_hwnd)
        click(cx + dx, cy, label)
    print("VISIBLE WALK DONE — the desktop window should be on Backup", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
