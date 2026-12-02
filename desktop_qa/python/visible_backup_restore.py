"""Visible GUI walk: connect Mongodb_Test1, then backup and restore.

Credentials are read from the saved connection store at runtime. They are not
printed and not written into this file.
"""

from __future__ import annotations

import ctypes
import sys
import time
from pathlib import Path

import win32con
import win32gui
from PIL import ImageGrab

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

user32 = ctypes.windll.user32
SHOTS = ROOT / "var" / "qa" / "live_backup_restore"
SHOTS.mkdir(parents=True, exist_ok=True)


def force_front(hwnd: int) -> None:
    fg = user32.GetForegroundWindow()
    user32.AttachThreadInput(
        user32.GetWindowThreadProcessId(fg, None),
        user32.GetWindowThreadProcessId(hwnd, None),
        True,
    )
    win32gui.ShowWindow(hwnd, win32con.SW_MAXIMIZE)
    user32.SetWindowPos(hwnd, -1, 0, 0, 0, 0, 0x0003)
    user32.SetForegroundWindow(hwnd)
    user32.SetWindowPos(hwnd, -2, 0, 0, 0, 0, 0x0003)
    user32.AttachThreadInput(
        user32.GetWindowThreadProcessId(fg, None),
        user32.GetWindowThreadProcessId(hwnd, None),
        False,
    )


def main_hwnd() -> int:
    found = []

    def visit(hwnd, _acc) -> None:
        if win32gui.IsWindowVisible(hwnd) and win32gui.GetWindowText(hwnd) == "Database Automation Pro":
            found.append(hwnd)

    win32gui.EnumWindows(visit, None)
    if not found:
        raise SystemExit("Database Automation Pro is not open")
    return found[0]


def grab(hwnd: int):
    return ImageGrab.grab(bbox=win32gui.GetWindowRect(hwnd))


def save(hwnd: int, name: str) -> None:
    path = SHOTS / name
    grab(hwnd).save(path)
    print(f"SHOT {path}", flush=True)


def click_screen(x: int, y: int, label: str) -> None:
    print(f"CLICK {label} {x},{y}", flush=True)
    user32.SetCursorPos(int(x), int(y))
    time.sleep(0.25)
    user32.mouse_event(0x0002, 0, 0, 0, 0)
    user32.mouse_event(0x0004, 0, 0, 0, 0)
    time.sleep(0.8)


def type_text(text: str) -> None:
    import pyautogui

    pyautogui.FAILSAFE = False
    pyautogui.write(text, interval=0.02)


def blue_runs(image, min_w: int, max_w: int, max_x: int | None = None):
    pixels = image.load()
    width, height = image.size
    runs = []
    for y in range(height):
        start = None
        for x in range(width + 1):
            ok = False
            if x < width and (max_x is None or x <= max_x):
                red, green, blue = pixels[x, y][:3]
                ok = red <= 40 and 90 <= green <= 160 and 180 <= blue <= 235
            if ok and start is None:
                start = x
            elif not ok and start is not None:
                span = x - start
                if min_w <= span <= max_w:
                    runs.append((start, x, y, span))
                start = None
    return runs


def connect(hwnd: int) -> None:
    force_front(hwnd)
    time.sleep(0.4)
    image = grab(hwnd)
    left, top, _right, _bottom = win32gui.GetWindowRect(hwnd)
    header = [run for run in blue_runs(image, 140, 280, max_x=320) if 70 < run[2] < 180]
    if not header:
        raise RuntimeError("Object Explorer header was not found")
    bar = max(header, key=lambda item: item[3])
    search_x = left + bar[0] + 40
    search_y = top + bar[2] + 28
    click_screen(search_x, search_y, "server search")
    import pyautogui

    pyautogui.hotkey("ctrl", "a")
    type_text("Mongodb_Test1")
    time.sleep(0.6)
    click_screen(search_x, search_y + 70, "Mongodb_Test1 row")
    time.sleep(0.4)
    image = grab(hwnd)
    green = []
    pixels = image.load()
    width, height = image.size
    for y in range(90, 180):
        start = None
        for x in range(width + 1):
            ok = False
            if x < width:
                red, green_c, blue = pixels[x, y][:3]
                ok = abs(red - 0x10) <= 28 and abs(green_c - 0x7C) <= 28 and abs(blue - 0x10) <= 28
            if ok and start is None:
                start = x
            elif not ok and start is not None:
                if 40 <= x - start <= 120:
                    green.append((start, x, y))
                start = None
    if not green:
        raise RuntimeError("Connect button was not found")
    button = max(green, key=lambda item: item[1] - item[0])
    click_screen(left + (button[0] + button[1]) // 2, top + button[2], "Connect")
    print("WAITING for connection", flush=True)
    time.sleep(6)
    save(hwnd, "01_after_connect.png")


def main() -> int:
    hwnd = main_hwnd()
    force_front(hwnd)
    connect(hwnd)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
