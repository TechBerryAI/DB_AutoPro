"""Browse folders on the connected SQL Server machine for native backup paths."""

from __future__ import annotations

import threading
from typing import Callable

import customtkinter as ctk

from desktop.theme import ThemeManager
from desktop.win_widgets import win_button, win_default_button, win_entry


def choose_mssql_server_path(
    master,
    theme: ThemeManager,
    *,
    list_directory: Callable[[str], dict],
    initial_path: str = "",
    mode: str = "folder",
    default_filename: str = "",
    title: str | None = None,
    on_chosen: Callable[[str], None] | None = None,
) -> ctk.CTkToplevel:
    """Open a dialog that lists drives/folders on the SQL Server host.

    ``list_directory(path)`` must return the dict from ``list_server_directory``.
    ``mode`` is ``folder`` (pick a folder) or ``file`` (folder + .bak file name).
    """
    dialog = ctk.CTkToplevel(master)
    dialog.title(title or ("Choose SQL Server backup file" if mode == "file" else "Choose SQL Server backup folder"))
    dialog.geometry("560x460")
    dialog.resizable(True, True)
    dialog.configure(fg_color=theme.c("bg_dialog"))
    dialog.transient(master)

    current_path = (initial_path or "").strip()
    selected_file = ""
    entries: list[dict] = []
    row_widgets: dict[str, ctk.CTkFrame] = {}
    result = {"path": ""}

    body = ctk.CTkFrame(dialog, fg_color=theme.c("bg_dialog"), corner_radius=0)
    body.pack(fill="both", expand=True, padx=12, pady=(12, 0))
    body.grid_columnconfigure(0, weight=1)
    body.grid_rowconfigure(3, weight=1)

    ctk.CTkLabel(
        body,
        text="Browse the connected SQL Server machine. Paths are on that server, not this PC.",
        font=theme.font(9),
        text_color=theme.c("text_muted"),
        anchor="w",
        wraplength=520,
        justify="left",
    ).grid(row=0, column=0, sticky="ew", pady=(0, 8))

    nav = ctk.CTkFrame(body, fg_color="transparent")
    nav.grid(row=1, column=0, sticky="ew", pady=(0, 6))
    nav.grid_columnconfigure(1, weight=1)

    path_entry = win_entry(nav, theme, placeholder="Server path, e.g. C:\\Backup", width=360)
    path_entry.grid(row=0, column=1, sticky="ew")
    if current_path:
        path_entry.insert(0, current_path)

    def set_status(text: str) -> None:
        status_label.configure(text=text)

    def clear_list() -> None:
        for child in list_frame.winfo_children():
            child.destroy()
        row_widgets.clear()

    def highlight(path: str) -> None:
        nonlocal selected_file
        selected_file = path
        for key, row in row_widgets.items():
            selected = key == path
            row.configure(
                fg_color=theme.c("bg_selection") if selected else theme.c("surface"),
                border_color=theme.c("accent") if selected else theme.c("border_entry"),
            )

    def choose_folder() -> None:
        folder = path_entry.get().strip() or current_path
        if not folder:
            set_status("Open a folder first, then click Use folder.")
            return
        if mode == "file":
            name = filename_entry.get().strip()
            if not name:
                set_status("Enter a backup file name ending in .bak or .trn.")
                return
            if not name.lower().endswith((".bak", ".trn", ".bkp")):
                name = name + ".bak"
                filename_entry.delete(0, "end")
                filename_entry.insert(0, name)
            sep = "\\" if "\\" in folder or (len(folder) >= 2 and folder[1] == ":") else "/"
            if folder.endswith(("\\", "/")):
                chosen = folder + name
            else:
                chosen = folder + sep + name
        else:
            chosen = folder
        result["path"] = chosen
        if on_chosen:
            on_chosen(chosen)
        dialog.destroy()

    def choose_highlighted_file() -> None:
        if not selected_file:
            set_status("Click a .bak / .trn file in the list, or type a file name below.")
            return
        result["path"] = selected_file
        if on_chosen:
            on_chosen(selected_file)
        dialog.destroy()

    def open_entry(entry: dict) -> None:
        if entry.get("is_dir"):
            load_path(str(entry.get("path") or ""))
            return
        path = str(entry.get("path") or "")
        highlight(path)
        if mode == "file":
            name = str(entry.get("name") or "")
            filename_entry.delete(0, "end")
            filename_entry.insert(0, name)

    def render(listing: dict) -> None:
        nonlocal current_path, entries
        clear_list()
        current_path = str(listing.get("path") or "")
        entries = list(listing.get("entries") or [])
        path_entry.delete(0, "end")
        path_entry.insert(0, current_path)
        server_name = listing.get("server_name") or "SQL Server"
        if not entries:
            set_status(
                f"{server_name}: no folders were returned for this path. "
                "Click Default for the SQL Server backup folder, or type a full path and press Go."
            )
        else:
            set_status(f"{server_name}: {len(entries)} item(s). Double-click a folder to open it.")
        for entry in entries:
            row = ctk.CTkFrame(
                list_frame,
                fg_color=theme.c("surface"),
                corner_radius=0,
                border_width=1,
                border_color=theme.c("border_entry"),
                height=28,
            )
            row.pack(fill="x", pady=1)
            row.pack_propagate(False)
            kind = "Folder" if entry.get("is_dir") else "File"
            label = ctk.CTkLabel(
                row,
                text=f"{kind}   {entry.get('name')}",
                font=theme.font(9),
                text_color=theme.c("text_primary"),
                anchor="w",
            )
            label.pack(side="left", fill="x", expand=True, padx=8)
            path = str(entry.get("path") or "")
            row_widgets[path] = row

            def on_click(_e=None, item=entry) -> None:
                if item.get("is_dir"):
                    highlight("")
                else:
                    highlight(str(item.get("path") or ""))
                    if mode == "file":
                        filename_entry.delete(0, "end")
                        filename_entry.insert(0, str(item.get("name") or ""))

            def on_double(_e=None, item=entry) -> None:
                open_entry(item)

            for widget in (row, label):
                widget.bind("<Button-1>", on_click)
                widget.bind("<Double-Button-1>", on_double)

    def load_path(path: str) -> None:
        set_status("Loading folders from SQL Server...")
        clear_list()

        def task() -> None:
            try:
                listing = list_directory(path)
            except Exception as exc:
                message = str(exc)

                def fail(msg: str = message) -> None:
                    set_status(msg)
                    clear_list()

                dialog.after(0, fail)
                return
            dialog.after(0, lambda: render(listing))

        threading.Thread(target=task, daemon=True).start()

    def go_up() -> None:
        # Parent comes from the last listing; ask the server with dirname locally as fallback.
        folder = path_entry.get().strip() or current_path
        if not folder:
            load_path("")
            return
        cut = max(folder.rfind("\\"), folder.rfind("/"))
        if cut <= 0:
            load_path("")
            return
        parent = folder[:cut]
        if len(parent) == 2 and parent[1] == ":":
            parent = parent + "\\"
        load_path(parent)

    def go_default() -> None:
        def task() -> None:
            try:
                listing = list_directory("")
                folder = str(listing.get("backup_dir") or "")
            except Exception as exc:
                dialog.after(0, lambda: set_status(str(exc)))
                return
            dialog.after(0, lambda: load_path(folder or ""))

        threading.Thread(target=task, daemon=True).start()

    win_button(nav, theme, text="Up", command=go_up, width=48).grid(row=0, column=0, padx=(0, 6))
    win_button(nav, theme, text="Go", command=lambda: load_path(path_entry.get().strip()), width=48).grid(
        row=0, column=2, padx=(6, 0)
    )
    win_button(nav, theme, text="Default", command=go_default, width=70).grid(row=0, column=3, padx=(6, 0))
    path_entry.bind("<Return>", lambda _e: load_path(path_entry.get().strip()))

    ctk.CTkLabel(
        body,
        text="Double-click a folder to open it. Select a folder (and file name) then click OK.",
        font=theme.font(9),
        text_color=theme.c("text_muted"),
        anchor="w",
    ).grid(row=2, column=0, sticky="w", pady=(0, 4))

    list_frame = ctk.CTkScrollableFrame(
        body,
        fg_color=theme.c("surface"),
        corner_radius=0,
        border_width=1,
        border_color=theme.c("border_entry"),
        height=240,
    )
    list_frame.grid(row=3, column=0, sticky="nsew", pady=(0, 8))
    list_frame.grid_columnconfigure(0, weight=1)

    filename_entry = win_entry(body, theme, placeholder="ProdDB.bak", width=360)
    if mode == "file":
        file_row = ctk.CTkFrame(body, fg_color="transparent")
        file_row.grid(row=4, column=0, sticky="ew", pady=(0, 4))
        file_row.grid_columnconfigure(1, weight=1)
        ctk.CTkLabel(
            file_row,
            text="File name",
            font=theme.font(9),
            text_color=theme.c("text_primary"),
            width=70,
            anchor="w",
        ).grid(row=0, column=0, padx=(0, 8))
        filename_entry.grid(row=0, column=1, sticky="ew")
        if default_filename:
            filename_entry.insert(0, default_filename)

    status_label = ctk.CTkLabel(
        body,
        text="",
        font=theme.font(9),
        text_color=theme.c("text_muted"),
        anchor="w",
        wraplength=520,
        justify="left",
    )
    status_label.grid(row=5, column=0, sticky="ew", pady=(0, 4))

    actions = ctk.CTkFrame(dialog, fg_color=theme.c("bg_dialog"), corner_radius=0)
    actions.pack(fill="x", padx=12, pady=12)
    spacer = ctk.CTkFrame(actions, fg_color="transparent")
    spacer.pack(side="left", fill="x", expand=True)

    if mode == "file":
        win_button(actions, theme, text="Use file", command=choose_highlighted_file, width=88).pack(
            side="left", padx=(0, 6)
        )
    win_default_button(
        actions,
        theme,
        text="OK",
        command=choose_folder,
        width=75,
    ).pack(side="left", padx=(0, 6))
    win_button(actions, theme, text="Cancel", command=dialog.destroy, width=75).pack(side="left")

    dialog.bind("<Escape>", lambda _e: dialog.destroy())
    dialog.after(30, lambda: (dialog.grab_set(), load_path(current_path)))
    return dialog
