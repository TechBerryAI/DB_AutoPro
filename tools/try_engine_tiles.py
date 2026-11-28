"""Click every engine tile on the Servers page and report what happens (diagnostic)."""

from __future__ import annotations

import sys
import traceback

import customtkinter as ctk

from backend.models.schemas import DatabaseType
from desktop.connection_panel import ConnectionPanel
from desktop.theme import ThemeManager


def main() -> int:
    root = ctk.CTk()
    root.geometry("1100x700")
    errors: list[str] = []
    root.report_callback_exception = lambda *a: errors.append("".join(traceback.format_exception(*a)))
    theme = ThemeManager()
    panel = ConnectionPanel(root, theme)
    panel.pack(fill="both", expand=True)
    root.update()
    results = []

    def click(db_type):
        tile = panel._db_type_tiles[db_type.value]
        label = next(w for w in _walk(tile) if w.winfo_class() == "Label")
        label.event_generate("<Button-1>", x=3, y=3)
        root.update()
        results.append(
            (
                db_type.value,
                panel._active_tab,
                panel.port_entry.get(),
                panel.user_entry.get(),
                panel.database_entry.get(),
                panel.engine_label.cget("text"),
            )
        )
        panel._show_tab("General")
        root.update()

    def _walk(widget):
        yield widget
        for child in widget.winfo_children():
            yield from _walk(child)

    def run():
        for db_type in DatabaseType:
            click(db_type)
        for row in results:
            print(row)
        for err in errors:
            print("ERROR:", err)
        root.destroy()

    root.after(300, run)
    root.mainloop()
    return 1 if errors else 0


if __name__ == "__main__":
    sys.exit(main())
