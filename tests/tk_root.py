"""Create a Tk root, retrying the Windows CI Tcl startup flake."""

from __future__ import annotations

import time

import pytest


def create_tk_root(*, withdraw: bool = True):
    """Return a CustomTkinter root. Retry when Tcl cannot read init.tcl."""
    ctk = pytest.importorskip("customtkinter")
    last_error: BaseException | None = None
    for attempt in range(6):
        try:
            root = ctk.CTk()
            if withdraw:
                root.withdraw()
            return root
        except Exception as exc:
            if type(exc).__name__ != "TclError" and "init.tcl" not in str(exc):
                raise
            last_error = exc
            time.sleep(0.4 * (attempt + 1))
    assert last_error is not None
    raise last_error
