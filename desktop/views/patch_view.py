"""Patch management view."""

from __future__ import annotations

import threading
from tkinter import filedialog

import customtkinter as ctk

from backend.models.schemas import PatchRequest
from backend.services.patch_service import PatchService
from desktop.design_system import card, primary_button, secondary_button
from desktop.theme import ThemeManager, themed_scrollable_frame
from desktop.views.base_view import BaseView
from desktop.views.mysql_patch_view import MysqlPatchView
from desktop.views.postgres_patch_view import PostgresPatchView, _postgres_connected
from desktop.win_widgets import win_entry, win_page_header


def _session_engine(connection) -> str:
    if connection is None:
        return ""
    db_type = getattr(connection, "db_type", None)
    value = getattr(db_type, "value", db_type)
    return str(value or "").strip().lower()


def uses_mysql_patch_workflow(connection) -> bool:
    """The Patching page shows MySQL package patching for a MySQL session."""
    return _session_engine(connection) == "mysql"


def uses_postgres_patch_workflow(connection) -> bool:
    """The Patching page uses the PostgreSQL review workflow only for a PostgreSQL session."""
    return _postgres_connected(connection)


class PatchView(BaseView):
    """SQL patch execution and history. MySQL and PostgreSQL sessions use their own patch pages."""

    def __init__(self, master, theme: ThemeManager, log_callback=None, **kwargs) -> None:
        super().__init__(master, theme, log_callback, **kwargs)
        self.service = PatchService()
        self._postgres_page = None
        self._mysql_page = None
        self._build()

    def refresh(self, *, force: bool = False) -> None:
        """Re-sync patching page with the active connection."""
        if self._mysql_page is not None:
            self._mysql_page.refresh(force=force)
            return
        if self._postgres_page is not None:
            self._postgres_page.refresh(force=force)
            return
        self.log("Patching page refreshed")

    def on_connection_changed(self) -> None:
        self._build()

    def _clear(self) -> None:
        self._postgres_page = None
        self._mysql_page = None
        for child in list(self.winfo_children()):
            child.destroy()

    def _build(self) -> None:
        self._clear()
        self.grid_columnconfigure(0, weight=1)
        self.grid_rowconfigure(0, weight=1)
        if uses_mysql_patch_workflow(self.connection):
            self._mysql_page = MysqlPatchView(
                self,
                self.theme,
                log_callback=self.log_callback,
                connection=self.connection,
                employee=self.employee,
            )
            self._mysql_page.grid(row=0, column=0, sticky="nsew")
            return
        if uses_postgres_patch_workflow(self.connection):
            self._postgres_page = PostgresPatchView(
                self,
                self.theme,
                log_callback=self.log_callback,
                connection=self.connection,
                employee=self.employee,
            )
            self._postgres_page.grid(row=0, column=0, sticky="nsew")
            return
        self._build_generic()

    def _win_label(self, parent, text: str, **grid) -> ctk.CTkLabel:
        label = ctk.CTkLabel(
            parent,
            text=text if text.endswith(":") else f"{text}:",
            font=self.theme.font(9),
            text_color=self.theme.c("text_primary"),
            width=120,
            anchor="e",
        )
        if grid:
            label.grid(**grid)
        return label

    def _transparent(self, parent) -> ctk.CTkFrame:
        return ctk.CTkFrame(parent, fg_color=self.theme.c("bg_dialog"), corner_radius=0)

    def _build_generic(self) -> None:
        # Windows 10 Patching page — style only; patch workflow unchanged.
        self.configure(fg_color=self.theme.c("bg_dialog"))
        self.grid_columnconfigure(0, weight=1)
        self.grid_rowconfigure(0, weight=1)

        scroll = themed_scrollable_frame(self, self.theme, fg_color=self.theme.c("bg_dialog"))
        scroll.grid(row=0, column=0, sticky="nsew", padx=8, pady=8)
        scroll.grid_columnconfigure(0, weight=1)

        win_page_header(
            scroll,
            self.theme,
            "Patching",
            subtitle="Execute SQL patch scripts and review history.",
        ).pack(anchor="w", fill="x", pady=(0, 8))

        form_shell, form = card(scroll, self.theme, title="Patch settings")
        form_shell.pack(fill="x", pady=(0, 8))
        form.grid_columnconfigure(1, weight=1)

        self._win_label(form, "Connection", row=0, column=0, padx=(0, 8), pady=4, sticky="e")
        ctk.CTkLabel(
            form,
            text=self.connection.summary if self.connection else "default",
            font=self.theme.font(9),
            text_color=self.theme.c("text_primary"),
            anchor="w",
        ).grid(row=0, column=1, pady=4, sticky="ew")

        self._win_label(form, "SQL File", row=1, column=0, padx=(0, 8), pady=4, sticky="e")
        path_frame = self._transparent(form)
        path_frame.grid(row=1, column=1, pady=4, sticky="ew")
        path_frame.grid_columnconfigure(0, weight=1)
        self.sql_file = win_entry(
            path_frame, self.theme, placeholder="Path to .sql patch file", width=320
        )
        self.sql_file.grid(row=0, column=0, sticky="ew")
        secondary_button(
            path_frame, self.theme, text="Browse", command=self._browse, width=75
        ).grid(row=0, column=1, padx=(8, 0))

        self._win_label(form, "Description", row=2, column=0, padx=(0, 8), pady=4, sticky="e")
        self.description = win_entry(
            form, self.theme, placeholder="Optional note for patch history", width=320
        )
        self.description.grid(row=2, column=1, pady=4, sticky="ew")

        btn_frame = self._transparent(form)
        btn_frame.grid(row=3, column=0, columnspan=2, pady=(8, 8), sticky="ew")
        primary_button(
            btn_frame, self.theme, text="Execute Patch", command=self._execute, width=110
        ).pack(side="left")
        secondary_button(
            btn_frame, self.theme, text="View History", command=self._show_history, width=100
        ).pack(side="left", padx=(8, 0))

        results_shell, results_body = card(scroll, self.theme, title="Results")
        results_shell.pack(fill="both", expand=True, pady=(0, 8))
        results_body.grid_columnconfigure(0, weight=1)
        results_body.grid_rowconfigure(0, weight=1)

        self.results = ctk.CTkTextbox(
            results_body,
            height=280,
            activate_scrollbars=True,
            corner_radius=0,
            border_width=1,
            border_color=self.theme.c("border_entry"),
            fg_color=self.theme.c("surface"),
            text_color=self.theme.c("text_primary"),
            font=self.theme.font(9, mono=True),
        )
        self.results.grid(row=0, column=0, sticky="nsew")

    def _browse(self) -> None:
        path = filedialog.askopenfilename(filetypes=[("SQL files", "*.sql"), ("All", "*.*")])
        if path:
            self.sql_file.delete(0, "end")
            self.sql_file.insert(0, path)

    def _execute(self) -> None:
        def task():
            try:
                request = PatchRequest(
                    profile=self.get_active_profile(),
                    db_type=self.get_active_db_type(),
                    sql_file=self.sql_file.get(),
                    description=self.description.get(),
                )
                entry = self.service.execute_patch(request)
                msg = f"Patch {entry.patch_id}: {entry.status.value}\n"
                self.after(0, lambda: self.results.insert("end", msg))
                self.log(f"Patch executed: {entry.patch_id}")
            except Exception as exc:
                self.after(0, lambda: self.results.insert("end", f"Error: {exc}\n"))
                self.log(f"Patch failed: {exc}", "ERROR")

        threading.Thread(target=task, daemon=True).start()

    def _show_history(self) -> None:
        history = self.service.get_history()
        self.results.delete("1.0", "end")
        for entry in reversed(history):
            self.results.insert(
                "end",
                f"[{entry.executed_at}] {entry.patch_id[:8]}... - {entry.status.value} - {entry.description}\n",
            )
