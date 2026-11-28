"""Render Execution Log / Audit Log / Reports / Settings pages to PNG files."""

from __future__ import annotations

import sys

import customtkinter as ctk
from PIL import ImageGrab

from desktop.execution_log import ExecutionLogStore
from desktop.theme import ThemeManager
from desktop.views.logs_view import LogsView
from desktop.views.monitoring_view import MonitoringView
from desktop.views.reports_view import ReportsView
from desktop.views.settings_view import SettingsView


def main(prefix: str) -> None:
    theme = ThemeManager("light")
    root = ctk.CTk()
    root.geometry("1000x680+20+20")
    root.configure(fg_color=theme.c("bg_dialog"))

    store = ExecutionLogStore()
    for i, (msg, lvl) in enumerate(
        [
            ("Application started", "INFO"),
            ("Navigated to servers", "INFO"),
            ("Connected to localhost:5432 (postgres)", "SUCCESS"),
            ("Backup finished: employees.sql", "SUCCESS"),
            ("Disk usage above 80%", "WARNING"),
            ("Restore failed: permission denied", "ERROR"),
        ]
    ):
        store.add(msg, lvl)

    pages = {
        "logs": lambda: LogsView(root, theme, log_store=store),
        "audit": lambda: MonitoringView(root, theme),
        "reports": lambda: ReportsView(root, theme),
        "settings": lambda: SettingsView(root, theme),
    }
    names = list(pages)
    state = {"i": -1, "view": None}

    def grab(name: str) -> None:
        root.attributes("-topmost", True)
        root.lift()
        root.update()
        root.after(300)
        root.update()
        x, y = root.winfo_rootx(), root.winfo_rooty()
        ImageGrab.grab((x, y, x + root.winfo_width(), y + root.winfo_height())).save(f"{prefix}_{name}.png")

    def step() -> None:
        if state["view"] is not None:
            grab(names[state["i"]])
            state["view"].destroy()
        state["i"] += 1
        if state["i"] >= len(names):
            root.quit()
            return
        view = pages[names[state["i"]]]()
        view.pack(fill="both", expand=True)
        state["view"] = view
        root.after(2500, step)

    root.after(300, step)
    root.mainloop()
    try:
        root.destroy()
    except Exception:
        pass


if __name__ == "__main__":
    main(sys.argv[1] if len(sys.argv) > 1 else "assets/page")
