"""Screenshot the Servers page after clicking an engine tile: python -m tools.shot_connection out.png [engine]."""

from __future__ import annotations

import sys

import customtkinter as ctk
from PIL import ImageGrab

from backend.models.schemas import DatabaseType
from desktop.connection_panel import ConnectionPanel
from desktop.theme import ThemeManager


def main() -> None:
    out = sys.argv[1] if len(sys.argv) > 1 else "connection.png"
    engine = DatabaseType(sys.argv[2]) if len(sys.argv) > 2 else DatabaseType.MYSQL
    root = ctk.CTk()
    root.geometry("1000x640+10+10")
    panel = ConnectionPanel(root, ThemeManager())
    panel.pack(fill="both", expand=True)
    root.attributes("-topmost", True)

    def shoot() -> None:
        root.update()
        x, y = root.winfo_rootx(), root.winfo_rooty()
        ImageGrab.grab(bbox=(x, y, x + root.winfo_width(), y + root.winfo_height())).save(out)
        root.destroy()

    root.after(400, lambda: panel._on_engine_tile(engine))
    root.after(1200, shoot)
    root.mainloop()


if __name__ == "__main__":
    main()
