"""Apply the shared navy app icon to Tk / CustomTkinter windows."""

from __future__ import annotations

import sys
from pathlib import Path

_ICON_PATH: Path | None = None
_PHOTO_CACHE = None  # shared PhotoImage master can vary; keep per-window refs instead


def _icon_candidates() -> list[Path]:
    here = Path(__file__).resolve()
    roots = [here.parents[1]]
    if getattr(sys, "frozen", False):
        roots.insert(0, Path(sys.executable).resolve().parent)
        meipass = getattr(sys, "_MEIPASS", None)
        if meipass:
            roots.insert(0, Path(meipass))
    names = (
        Path("deployment") / "assets" / "DataAutomationPro.ico",
        Path("DataAutomationPro.ico"),
        Path("assets") / "DataAutomationPro.ico",
    )
    out: list[Path] = []
    for root in roots:
        for name in names:
            out.append(root / name)
    return out


def resolve_app_icon_path() -> Path | None:
    global _ICON_PATH
    if _ICON_PATH is not None and _ICON_PATH.is_file():
        return _ICON_PATH
    for path in _icon_candidates():
        if path.is_file():
            _ICON_PATH = path
            return path
    return None


def apply_window_icon(window) -> None:
    """Set the Windows title-bar icon when the .ico is available.

    CustomTkinter's CTkToplevel schedules its own blue icon at ~200ms unless
    ``iconbitmap`` was already called (sets ``_iconbitmap_method_called``).
    We set that flag, apply the navy .ico, and also set iconphoto.
    """
    path = resolve_app_icon_path()
    if path is None:
        return

    # Prevent CTk from injecting CustomTkinter_icon_Windows.ico.
    try:
        window._iconbitmap_method_called = True  # type: ignore[attr-defined]
    except Exception:
        pass

    icon = str(path)
    try:
        window.iconbitmap(icon)
    except Exception:
        try:
            window.wm_iconbitmap(icon)
        except Exception:
            pass
    try:
        window.iconbitmap(default=icon)
    except Exception:
        pass

    try:
        from PIL import Image, ImageTk

        with Image.open(path) as src:
            frame = src.convert("RGBA")
            if frame.size != (32, 32):
                frame = frame.resize((32, 32), Image.Resampling.LANCZOS)
            photo = ImageTk.PhotoImage(frame)
        window._app_icon_photo = photo  # type: ignore[attr-defined]
        window.iconphoto(False, photo)
        window.iconphoto(True, photo)
    except Exception:
        pass


def is_tk_shutdown_noise(exc: BaseException) -> bool:
    """True for known CustomTkinter/Tk cleanup errors during window close."""
    if isinstance(exc, KeyboardInterrupt):
        return True
    name = type(exc).__name__
    text = str(exc).lower()
    if name == "TclError" or "tclerror" in name.lower():
        return any(
            token in text
            for token in (
                "can't delete tcl command",
                "cannot delete tcl command",
                "application has been destroyed",
                "invalid command name",
            )
        )
    return False


def prepare_ctk_shutdown(window) -> None:
    """Drop scheduled DPI and redraw callbacks before a root window is destroyed.

    Login uses one CustomTkinter root and the main window uses another. If the
    DPI check is still queued, Tcl runs it after the first root is gone and
    reports that the application has been destroyed.
    """
    try:
        if window.winfo_exists():
            for after_id in list(window.tk.call("after", "info")):
                try:
                    window.after_cancel(after_id)
                except Exception:
                    pass
    except Exception:
        pass
    try:
        from customtkinter.windows.widgets.scaling.scaling_tracker import ScalingTracker

        ScalingTracker.window_widgets_dict.pop(window, None)
        ScalingTracker.window_dpi_scaling_dict.pop(window, None)
        if not ScalingTracker.window_widgets_dict:
            ScalingTracker.update_loop_running = False
    except Exception:
        pass


def schedule_window_icon(window) -> None:
    """Apply now and again after CTk's delayed default-icon hook (~200ms)."""
    apply_window_icon(window)
    for delay in (50, 220, 400):
        try:
            window.after(delay, lambda w=window: apply_window_icon(w))
        except Exception:
            pass
