"""Render the confirm dialog under a DARK app theme and save a screenshot."""

from __future__ import annotations

import sys

import customtkinter as ctk
from PIL import ImageGrab

from desktop.overlay import confirm
from desktop.theme import ThemeManager


def main(out: str) -> None:
    theme = ThemeManager("dark")
    root = ctk.CTk()
    root.geometry("300x200+10+10")
    dlg = confirm(
        root,
        theme,
        title="Connect to a database first",
        message=(
            "Databases works against your active database connection, and you don't "
            "have one yet. Connect to a server, then open Databases again."
        ),
        confirm_text="Go to Servers",
        cancel_text="Cancel",
    )
    dlg.geometry("+200+150")

    def grab() -> None:
        dlg.attributes("-topmost", True)
        dlg.lift()
        dlg.update()
        dlg.after(300)
        dlg.update()
        x, y = dlg.winfo_rootx(), dlg.winfo_rooty()
        ImageGrab.grab((x, y, x + dlg.winfo_width(), y + dlg.winfo_height())).save(out)
        root.quit()

    root.after(1500, grab)
    root.mainloop()


if __name__ == "__main__":
    main(sys.argv[1])
