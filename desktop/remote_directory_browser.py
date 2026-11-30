"""Embedded SSH remote directory browser for restore source selection."""

from __future__ import annotations

import threading
from typing import Callable

import customtkinter as ctk

from backend.services.ssh_client import list_remote_directory
from desktop.theme import ThemeManager


class RemoteDirectoryBrowser(ctk.CTkFrame):
    """Browse folders and files on a Linux server over SSH."""

    def __init__(
        self,
        master,
        theme: ThemeManager,
        get_ssh: Callable[[], dict],
        initial_path: str = "/mnt/backup",
        on_selection_changed: Callable[[str], None] | None = None,
        **kwargs,
    ) -> None:
        super().__init__(master, fg_color="transparent", **kwargs)
        self.theme = theme
        self._get_ssh = get_ssh
        self._on_selection_changed = on_selection_changed
        self._current_path = initial_path
        self._selected_path = ""
        self._selected_entry_path: str | None = None
        self._row_widgets: dict[str, ctk.CTkFrame] = {}
        self._entries: list[dict] = []
        self._build_ui()

    def _build_ui(self) -> None:
        self.grid_columnconfigure(0, weight=1)

        nav = ctk.CTkFrame(self, fg_color="transparent")
        nav.grid(row=0, column=0, sticky="ew", pady=(0, 6))
        nav.grid_columnconfigure(1, weight=1)

        ctk.CTkButton(nav, text="Up", width=50, command=self._go_up).grid(row=0, column=0, padx=(0, 6))
        self.path_entry = ctk.CTkEntry(nav, placeholder_text="/mnt/backup")
        self.path_entry.grid(row=0, column=1, sticky="ew")
        self.path_entry.bind("<Return>", self._on_path_enter)
        ctk.CTkButton(nav, text="Go", width=50, command=self._on_path_enter).grid(row=0, column=2, padx=(6, 0))
        ctk.CTkButton(nav, text="Refresh", width=70, command=self._refresh).grid(row=0, column=3, padx=(6, 0))

        ctk.CTkLabel(
            self,
            text="Double-click a folder to open it. Click a row to select, then use Select.",
            font=ctk.CTkFont(size=11),
            text_color=self.theme.c("text_muted"),
            anchor="w",
        ).grid(row=1, column=0, sticky="w", pady=(0, 4))

        self.list_frame = ctk.CTkScrollableFrame(self, height=160)
        self.list_frame.grid(row=2, column=0, sticky="ew", pady=(0, 6))
        self.list_frame.grid_columnconfigure(0, weight=1)

        actions = ctk.CTkFrame(self, fg_color="transparent")
        actions.grid(row=3, column=0, sticky="ew")
        ctk.CTkButton(
            actions,
            text="Select folder",
            width=110,
            command=self._select_current_folder,
        ).pack(side="left", padx=(0, 8))
        ctk.CTkButton(
            actions,
            text="Select file",
            width=90,
            command=self._select_highlighted,
        ).pack(side="left")

        self.status_label = ctk.CTkLabel(
            self,
            text="",
            font=ctk.CTkFont(size=11),
            text_color=self.theme.c("text_muted"),
            anchor="w",
        )
        self.status_label.grid(row=4, column=0, sticky="w", pady=(6, 0))

    def set_enabled(self, enabled: bool) -> None:
        state = "normal" if enabled else "disabled"
        for widget in (self.path_entry,):
            widget.configure(state=state)
        for child in self.list_frame.winfo_children():
            try:
                child.configure(state=state)
            except Exception:
                pass
        if not enabled:
            self.status_label.configure(
                text="Enter SSH host, username, and password, then click Connect / Refresh."
            )

    def get_selected_path(self) -> str:
        return self._selected_path

    @staticmethod
    def _normalize_remote_path(path: str) -> str:
        text = (path or "").strip().replace("\\", "/")
        if not text or not text.startswith("/") or "e.g." in text.lower():
            return "/"
        return text.rstrip("/") or "/"

    def set_initial_path(self, path: str) -> None:
        normalized = self._normalize_remote_path(path)
        if normalized:
            self.load_directory(normalized, fallback_to_root=True)

    def load_directory(self, path: str, *, fallback_to_root: bool = False) -> None:
        if not self.winfo_exists():
            return
        self._current_path = self._normalize_remote_path(path)
        try:
            self.path_entry.configure(state="normal")
            self.path_entry.delete(0, "end")
            self.path_entry.insert(0, self._current_path)
            self.status_label.configure(
                text=f"Connecting to list {self._current_path}...",
                text_color=self.theme.c("text_muted"),
            )
            self._clear_list()
        except Exception:
            return

        requested = self._current_path
        allow_fallback = fallback_to_root and requested != "/"

        def task() -> None:
            error_msg: str | None = None
            entries: list[dict] = []
            listed_path = requested
            fell_back = False
            try:
                ssh = self._get_ssh()
                if not ssh:
                    raise RuntimeError("SSH is not configured.")
                host = str(ssh.get("ssh_host") or "").strip()
                user = str(ssh.get("username") or "").strip()
                if not host:
                    raise RuntimeError("Enter the Linux SSH host / IP address first.")
                if not user:
                    raise RuntimeError("Enter the Linux SSH username first.")
                if not str(ssh.get("password") or ""):
                    raise RuntimeError("Enter the Linux SSH password first.")
                try:
                    entries = list_remote_directory(ssh, requested)
                except Exception as first_exc:
                    if not allow_fallback or "not found" not in str(first_exc).lower():
                        raise
                    listed_path = "/"
                    fell_back = True
                    entries = list_remote_directory(ssh, "/")
            except Exception as exc:
                # Capture message now — Python 3 clears `exc` after the except block,
                # which would leave the UI stuck on "Loading..." forever.
                error_msg = str(exc) or exc.__class__.__name__
                fell_back = False

            if not self.winfo_exists():
                return
            note = (
                f"Path not found ({requested}) — showing / instead. "
                "Open a folder, then click Select folder."
                if fell_back and not error_msg
                else None
            )
            self.after(
                0,
                lambda e=entries, err=error_msg, p=listed_path, n=note: self._show_entries(
                    e, err, listed_path=p, status_note=n
                ),
            )

        threading.Thread(target=task, daemon=True).start()

    def _row_colors(self, selected: bool) -> tuple[str, str]:
        if selected:
            return self.theme.c("primary"), self.theme.c("text_on_primary")
        return "transparent", self.theme.c("text_primary")

    def _apply_row_selection(self) -> None:
        for path, row in self._row_widgets.items():
            fg, text = self._row_colors(path == self._selected_entry_path)
            row.configure(fg_color=fg)
            for child in row.winfo_children():
                if isinstance(child, ctk.CTkLabel):
                    child.configure(text_color=text)

    def _clear_list(self) -> None:
        self._row_widgets.clear()
        self._selected_entry_path = None
        for child in self.list_frame.winfo_children():
            child.destroy()

    def _show_entries(
        self,
        entries: list[dict],
        error: str | None,
        *,
        listed_path: str | None = None,
        status_note: str | None = None,
    ) -> None:
        if not self.winfo_exists():
            return
        if listed_path:
            self._current_path = listed_path
            try:
                self.path_entry.configure(state="normal")
                self.path_entry.delete(0, "end")
                self.path_entry.insert(0, self._current_path)
            except Exception:
                pass
        self._entries = entries
        self._clear_list()
        if error:
            self.status_label.configure(
                text=f"Error: {error}",
                text_color=self.theme.c("error"),
            )
            return
        self.status_label.configure(text_color=self.theme.c("text_muted"))
        if status_note:
            self.status_label.configure(text=status_note)
        elif not entries:
            self.status_label.configure(text=f"Empty folder: {self._current_path}")
            return
        else:
            self.status_label.configure(text=f"{len(entries)} items in {self._current_path}")
        if not entries:
            return
        for idx, entry in enumerate(entries):
            prefix = "[DIR] " if entry["is_dir"] else "[FILE] "
            size = entry.get("size", 0)
            if entry["is_dir"]:
                label_text = f"{prefix}{entry['name']}/"
            elif size >= 1024 * 1024:
                label_text = f"{prefix}{entry['name']}  ({size / (1024 * 1024):.1f} MB)"
            elif size > 0:
                label_text = f"{prefix}{entry['name']}  ({size:,} bytes)"
            else:
                label_text = f"{prefix}{entry['name']}"

            fg, text = self._row_colors(False)
            row = ctk.CTkFrame(self.list_frame, fg_color=fg, corner_radius=4, cursor="hand2")
            row.grid(row=idx, column=0, sticky="ew", pady=1)
            row.grid_columnconfigure(0, weight=1)

            label = ctk.CTkLabel(
                row,
                text=label_text,
                anchor="w",
                text_color=text,
                font=ctk.CTkFont(size=13),
            )
            label.grid(row=0, column=0, sticky="ew", padx=8, pady=4)

            path = entry["path"]
            self._row_widgets[path] = row

            def bind_row(widget, ent: dict) -> None:
                widget.bind("<Button-1>", lambda _ev, e=ent: self._on_row_click(e))
                widget.bind("<Double-Button-1>", lambda _ev, e=ent: self._on_row_double_click(e))
                widget.bind(
                    "<Enter>",
                    lambda _ev, p=path: self._on_row_enter(p) if p != self._selected_entry_path else None,
                )
                widget.bind(
                    "<Leave>",
                    lambda _ev, p=path: self._on_row_leave(p) if p != self._selected_entry_path else None,
                )

            bind_row(row, entry)
            bind_row(label, entry)

    def _on_row_enter(self, path: str) -> None:
        row = self._row_widgets.get(path)
        if row and path != self._selected_entry_path:
            row.configure(fg_color=self.theme.c("bg_card_hover"))

    def _on_row_leave(self, path: str) -> None:
        row = self._row_widgets.get(path)
        if row and path != self._selected_entry_path:
            row.configure(fg_color="transparent")

    def _on_row_click(self, entry: dict) -> None:
        path = str(entry.get("path") or "")
        if not path:
            return
        self._selected_path = path
        self._selected_entry_path = path
        try:
            self._apply_row_selection()
            self.status_label.configure(text=f"Selected: {self._selected_path}")
        except Exception:
            return
        # Defer so Tk is not still inside the row Button-1 handler when
        # Restore updates the path field / preview. Destroying widgets during
        # that click closes the whole CustomTkinter window on Windows.
        self.after(1, lambda p=path: self._emit_selection(p))

    def _emit_selection(self, path: str) -> None:
        if not self.winfo_exists() or not self._on_selection_changed:
            return
        try:
            self._on_selection_changed(path)
        except Exception:
            pass

    def _on_row_double_click(self, entry: dict) -> None:
        if entry.get("is_dir"):
            path = str(entry.get("path") or "")
            if path:
                self.after(1, lambda p=path: self.load_directory(p) if self.winfo_exists() else None)
            return
        self._on_row_click(entry)

    def _go_up(self) -> None:
        parent = self._current_path.rstrip("/")
        if not parent or parent == "/":
            self.load_directory("/")
            return
        parent = parent.rsplit("/", 1)[0] or "/"
        self.load_directory(parent)

    def _on_path_enter(self, _event=None) -> None:
        path = self._normalize_remote_path(self.path_entry.get())
        self.load_directory(path, fallback_to_root=True)

    def _refresh(self) -> None:
        self.load_directory(self._current_path, fallback_to_root=True)

    def _select_current_folder(self) -> None:
        self._selected_path = self._current_path
        try:
            self.status_label.configure(text=f"Selected folder: {self._selected_path}")
        except Exception:
            pass
        self._emit_selection(self._selected_path)

    def _select_highlighted(self) -> None:
        if not self._selected_path:
            self.status_label.configure(text="Click a file or folder first.")
            return
        self._emit_selection(self._selected_path)
