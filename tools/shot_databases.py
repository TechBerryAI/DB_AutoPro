"""Render the Databases page with a fake provider and save a screenshot."""

from __future__ import annotations

import sys
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import customtkinter as ctk
from PIL import ImageGrab

from backend.models.schemas import DatabaseType
from desktop.explorer.provider import DatabaseSummary, SchemaNode
from desktop.theme import ThemeManager
from desktop.views import databases_view as dv


def main(out: str, expand: str | None) -> None:
    theme = ThemeManager("light")
    root = ctk.CTk()
    root.geometry("980x640+40+40")
    root.configure(fg_color=theme.c("bg_dialog"))

    provider = MagicMock()
    provider.list_databases.return_value = [
        DatabaseSummary(name=n, size=s)
        for n, s in [
            ("employees", "7.9 MB"),
            ("ganesh", "7.4 MB"),
            ("information_schema", "—"),
            ("mysql", "7.2 MB"),
            ("performance_schema", "—"),
            ("postgres", "7.5 MB"),
        ]
    ]
    provider.list_schemas.return_value = [SchemaNode(name="public", table_count=3)]
    provider.get_general_info.return_value = {"Owner": "postgres", "Encoding": "UTF8"}

    conn = SimpleNamespace(
        host="localhost", port=5432, database="postgres", db_type=DatabaseType.POSTGRESQL
    )
    with patch.object(dv, "get_explorer_provider", return_value=provider):
        view = dv.DatabasesView(root, theme, connection=conn)
        view.pack(fill="both", expand=True)

        def do_expand() -> None:
            if expand:
                view._toggle_database(expand)

        def grab() -> None:
            root.attributes("-topmost", True)
            root.lift()
            root.update()
            root.after(300)
            root.update()
            x, y = root.winfo_rootx(), root.winfo_rooty()
            ImageGrab.grab((x, y, x + root.winfo_width(), y + root.winfo_height())).save(out)
            root.quit()

        root.after(1000, do_expand)
        root.after(3000, grab)
        root.mainloop()
    try:
        root.destroy()
    except Exception:
        pass


if __name__ == "__main__":
    main(sys.argv[1], sys.argv[2] if len(sys.argv) > 2 else None)
