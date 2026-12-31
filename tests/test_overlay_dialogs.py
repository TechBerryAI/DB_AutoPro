"""Migration dialogs must close cleanly when several servers are tested in a row."""

from __future__ import annotations

from desktop.overlay import alert
from desktop.theme import ThemeManager


def test_repeated_migration_dialogs_do_not_leave_dead_windows():
    from tests.tk_root import create_tk_root

    root = create_tk_root()
    theme = ThemeManager()
    try:
        for index in range(6):
            dialog = alert(root, theme, title="Target connection failed", message=f"server {index}", height=220)
            # Enter used to call this lambda with no event and crash the window.
            dialog.event_generate("<Return>")
            root.update()
            dialog._on_close()
            root.update()
        assert root.winfo_exists()
    finally:
        root.update()
        root.destroy()
