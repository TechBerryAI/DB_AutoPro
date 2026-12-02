"""Open the real desktop window, sign in only if this PC already remembered a password, and screenshot it.

CustomTkinter does not publish individual buttons to Windows UI Automation, so this
runner drives the window (focus, Enter on the sign-in dialog, screenshots) rather than
clicking unlabeled controls by coordinate.
"""

from __future__ import annotations

import ctypes
import time

from common import log, record, run_dir

user32 = ctypes.windll.user32
KEYEVENTF_KEYUP = 0x0002
VK_RETURN = 0x0D
SW_MAXIMIZE = 3


def _titles() -> list[tuple[int, str]]:
    import win32gui

    found: list[tuple[int, str]] = []

    def visit(hwnd, _acc) -> None:
        if win32gui.IsWindowVisible(hwnd):
            title = (win32gui.GetWindowText(hwnd) or "").strip()
            if "Database Automation" in title:
                found.append((hwnd, title))

    win32gui.EnumWindows(visit, None)
    return found


def _shot(name: str, hwnd: int | None) -> None:
    from PIL import ImageGrab

    if hwnd:
        import win32gui

        left, top, right, bottom = win32gui.GetWindowRect(hwnd)
        if right - left < 50 or bottom - top < 50:
            image = ImageGrab.grab()
        else:
            image = ImageGrab.grab(bbox=(left, top, right, bottom))
    else:
        image = ImageGrab.grab()
    path = run_dir() / "screenshots" / name
    image.save(path)
    log(f"screenshot {path}")


def _press_enter() -> None:
    user32.keybd_event(VK_RETURN, 0, 0, 0)
    user32.keybd_event(VK_RETURN, 0, KEYEVENTF_KEYUP, 0)


def main() -> int:
    try:
        import win32con
        import win32gui
    except ImportError:
        record("GUI automation", "BLOCKED", "pywin32 is not installed; window detection was skipped")
        return 0

    from desktop.theme import load_last_username, load_remember_password

    deadline = time.time() + 25
    titles = _titles()
    while not titles and time.time() < deadline:
        time.sleep(1)
        titles = _titles()
    if not titles:
        record("GUI window", "FAIL", "Database Automation Pro did not appear")
        return 1

    hwnd, title = titles[0]
    win32gui.ShowWindow(hwnd, SW_MAXIMIZE)
    try:
        win32gui.SetForegroundWindow(hwnd)
    except Exception as exc:
        log(f"could not focus window: {exc}")
    time.sleep(0.6)
    _shot("01_window.png", hwnd)
    record("GUI window", "PASS", title)

    sign_in = next(((h, t) for h, t in _titles() if "sign in" in t.lower()), None)
    if sign_in:
        remembered = bool(load_last_username()) and load_remember_password()
        if not remembered:
            record(
                "GUI sign-in",
                "BLOCKED",
                "Sign-in is open and this workstation has no remembered password",
            )
            return 0
        hwnd, title = sign_in
        try:
            win32gui.SetForegroundWindow(hwnd)
        except Exception as exc:
            log(f"could not focus sign-in: {exc}")
        time.sleep(0.3)
        _press_enter()
        time.sleep(2.5)
        _shot("02_after_signin.png", None)
        main_window = next(((h, t) for h, t in _titles() if "sign in" not in t.lower()), None)
        if not main_window:
            record("GUI sign-in", "FAIL", "Sign-in window stayed open after Enter")
            return 1
        win32gui.ShowWindow(main_window[0], win32con.SW_MAXIMIZE)
        record("GUI sign-in", "PASS", "Submitted the remembered workstation sign-in")
    else:
        _shot("02_main.png", hwnd)
        record("GUI sign-in", "SKIP", "Main window was already open")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
