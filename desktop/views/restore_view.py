"""Restore management view."""

from __future__ import annotations

import threading
from tkinter import filedialog

import customtkinter as ctk

from backend.models.schemas import (
    BackupCategory,
    BackupMethod,
    DatabaseType,
    MongoRestoreScope,
    RestoreRequest,
    RestoreSourceType,
    RestoreTargetType,
)
from backend.services.backup_catalog import category_description
from backend.services.mongo_restore import (
    mongo_restore_scope_hint,
    mongo_restore_scope_label,
    mongo_restore_scopes,
)
from backend.services.restore_catalog import (
    describe_restore_command,
    restore_method_label,
    restore_methods_for,
)
from backend.services.restore_service import RestoreService
from desktop.connection_store import SavedServer, load_saved_servers
from desktop.db_catalog import fetch_server_databases
from desktop.design_system import card, primary_button
from desktop.remote_directory_browser import RemoteDirectoryBrowser
from desktop.theme import ThemeManager, themed_scrollable_frame
from desktop.views.base_view import BaseView
from desktop.win_widgets import (
    win_button,
    win_check,
    win_combo,
    win_default_button,
    win_entry,
    win_page_header,
    win_progress,
)

ALL_DATABASES_LABEL = "All databases"
SELECT_DATABASE_LABEL = "Select a database"
_IGNORED_DATABASE_VALUES = {
    "",
    "CTkComboBox",
    ALL_DATABASES_LABEL,
    SELECT_DATABASE_LABEL,
    "Loading databases...",
}


class RestoreView(BaseView):
    """Database restore operations with logical / physical segregation."""

    DB_TYPES = [t.value for t in DatabaseType]

    def __init__(self, master, theme: ThemeManager, log_callback=None, **kwargs) -> None:
        super().__init__(master, theme, log_callback, **kwargs)
        self.service = RestoreService()
        self._category = BackupCategory.LOGICAL
        self._mongo_scope = MongoRestoreScope.SPECIFIC_DATABASE
        self._remote_backup_root = "/mnt/backup"
        self._other_ssh_connected = False
        self._other_connected_host = ""
        self._cached_other_ssh: dict | None = None
        self._other_ssh_password_visible = False
        self._build_ui()
        self._init_restore_defaults()
        self._sync_mongo_fields()
        self._refresh_methods()
        self._populate_database_dropdown()

    def refresh(self, *, force: bool = False) -> None:
        """Reload restore form data from the active connection / server."""
        del force
        if self.connection and hasattr(self, "db_type"):
            try:
                self.db_type.set(self.connection.db_type.value)
            except Exception:
                pass
        self._init_restore_defaults()
        self._sync_mongo_fields()
        self._refresh_methods()
        self._populate_database_dropdown()
        self._sync_source_fields()
        try:
            self._update_command_preview()
        except Exception:
            pass
        self.log("Restore page refreshed")

    def _init_restore_defaults(self) -> None:
        saved = self._find_saved_server()
        if saved and saved.remote_backup_dir:
            self._remote_backup_root = saved.remote_backup_dir
        if self._is_mongodb_session():
            from backend.services.mongo_tools import sibling_mongo_tool_path

            saved_path = sibling_mongo_tool_path(
                saved.mongodump_path if saved else None,
                "mongorestore",
            )
            current = self.remote_binary.get().strip()
            if saved_path and not current:
                self.remote_binary.delete(0, "end")
                self.remote_binary.insert(0, saved_path)
        self._sync_source_fields()

    def _ssh_options(self) -> dict:
        from backend.connectors.base import resolve_connection
        from backend.services.ssh_client import ssh_options_from_connection

        conn = resolve_connection(self.get_active_profile())
        return ssh_options_from_connection(conn)

    def _toggle_other_ssh_password_visibility(self) -> None:
        self._other_ssh_password_visible = not self._other_ssh_password_visible
        self.other_ssh_password.configure(show="" if self._other_ssh_password_visible else "*")
        self.other_ssh_password_toggle.configure(
            text="Hide" if self._other_ssh_password_visible else "Show"
        )

    def _win_label(self, parent, text: str, **grid) -> ctk.CTkLabel:
        label = ctk.CTkLabel(
            parent,
            text=text if text.endswith(":") else f"{text}:",
            font=self.theme.font(9),
            text_color=self.theme.c("text_primary"),
            width=140,
            anchor="e",
        )
        if grid:
            label.grid(**grid)
        return label

    def _win_hint(self, parent, text: str, *, wraplength: int = 560) -> ctk.CTkLabel:
        return ctk.CTkLabel(
            parent,
            text=text,
            font=self.theme.font(8),
            text_color=self.theme.c("text_secondary"),
            justify="left",
            anchor="w",
            wraplength=wraplength,
        )

    def _win_seg(self, parent, values: list[str], command) -> ctk.CTkSegmentedButton:
        return ctk.CTkSegmentedButton(
            parent,
            values=values,
            command=command,
            corner_radius=0,
            border_width=1,
            fg_color=self.theme.c("btn_fill"),
            selected_color=self.theme.c("primary"),
            selected_hover_color=self.theme.c("primary_hover"),
            unselected_color=self.theme.c("btn_fill"),
            unselected_hover_color=self.theme.c("btn_hover_fill"),
            text_color=self.theme.c("text_primary"),
            font=self.theme.font(9),
            height=23,
        )

    def _transparent(self, parent) -> ctk.CTkFrame:
        return ctk.CTkFrame(parent, fg_color=self.theme.c("bg_dialog"), corner_radius=0)

    def _other_ssh_ready(self) -> bool:
        return bool(
            self.other_ssh_host.get().strip()
            and self.other_ssh_user.get().strip()
            and self.other_ssh_password.get().strip()
        )

    def _read_other_ssh_fields(self) -> dict:
        host = self.other_ssh_host.get().strip()
        port_raw = self.other_ssh_port.get().strip() or "22"
        try:
            port = int(port_raw)
        except ValueError as exc:
            raise RuntimeError("SSH port must be a number (e.g. 22).") from exc
        return {
            "ssh_host": host,
            "fallback_host": host,
            "ssh_port": port,
            "username": self.other_ssh_user.get().strip(),
            "password": self.other_ssh_password.get().strip(),
        }

    def _other_ssh_options(self) -> dict:
        if self._cached_other_ssh:
            return dict(self._cached_other_ssh)
        return self._read_other_ssh_fields()

    @staticmethod
    def _verify_ssh_dict(ssh: dict) -> None:
        from backend.services.ssh_client import _ssh_kwargs, run_ssh_command

        host = ssh.get("ssh_host")
        user = ssh.get("username")
        code, out, err = run_ssh_command(
            command="echo db_autopro_ssh_ok",
            timeout=30,
            **_ssh_kwargs(ssh),
        )
        if code != 0 or "db_autopro_ssh_ok" not in (out or ""):
            detail = (err or out or f"exit {code}").strip()
            raise RuntimeError(
                f"Could not connect to Linux server {user}@{host} via SSH.\n{detail}"
            )

    def _verify_other_ssh_connection(self, ssh: dict | None = None) -> None:
        self._verify_ssh_dict(ssh or self._read_other_ssh_fields())

    def _on_connected_path_selected(self, path: str) -> None:
        try:
            state = str(self.connected_source_entry.cget("state") or "normal")
            self.connected_source_entry.configure(state="normal")
            self.connected_source_entry.delete(0, "end")
            self.connected_source_entry.insert(0, path)
            if state == "disabled":
                self.connected_source_entry.configure(state="disabled")
            self._update_command_preview()
        except Exception:
            pass

    def _on_other_path_selected(self, path: str) -> None:
        self.other_source_entry.delete(0, "end")
        self.other_source_entry.insert(0, path)
        self._sync_restore_target_visibility()
        self._update_command_preview()

    def _is_mongodb_session(self) -> bool:
        return self._active_db_type() == DatabaseType.MONGODB

    def _is_postgresql_session(self) -> bool:
        return self._active_db_type() == DatabaseType.POSTGRESQL

    def _pg_logical_all_databases_enabled(self) -> bool:
        return (
            self._is_postgresql_session()
            and self._category == BackupCategory.LOGICAL
        )

    def _wants_all_postgresql_databases(self) -> bool:
        if not hasattr(self, "database"):
            return False
        return (
            self._pg_logical_all_databases_enabled()
            and self.database.get().strip() == ALL_DATABASES_LABEL
        )

    def _is_mssql_session(self) -> bool:
        return self._active_db_type() == DatabaseType.MSSQL

    def _ssh_available(self) -> bool:
        return bool(
            self.connection
            and self.connection.ssh_enabled
            and self.connection.linux_username
        )

    def _find_saved_server(self) -> SavedServer | None:
        if not self.connection:
            return None
        lookup = self.connection.saved_name or self.connection.name
        active_type = self._active_db_type().value
        for server in load_saved_servers(self.owner_username):
            if server.name == lookup and server.db_type == active_type:
                return server
        return None

    def _merged_ssh_settings(self) -> dict[str, str | int | bool]:
        saved = self._find_saved_server()
        c = self.connection
        ssh_enabled = bool(c and c.ssh_enabled) or bool(saved and saved.ssh_enabled)
        if not ssh_enabled:
            return {"ssh_enabled": False}

        def pick(conn_val, saved_val, default=""):
            if conn_val not in (None, ""):
                return conn_val
            if saved_val not in (None, ""):
                return saved_val
            return default

        host = str(pick(c.host if c else "", saved.host if saved else "", ""))
        endpoint = c.endpoint_host if c else host
        return {
            "ssh_enabled": True,
            "ssh_host": str(pick(c.ssh_host if c else None, saved.ssh_host if saved else None, endpoint)),
            "ssh_port": int(pick(c.ssh_port if c else None, saved.ssh_port if saved else None, 22)),
            "linux_username": str(
                pick(c.linux_username if c else None, saved.linux_username if saved else None, "")
            ),
            "linux_password": str(
                pick(c.linux_password if c else None, saved.linux_password if saved else None, "")
            ),
            "remote_backup_dir": str(
                pick(
                    getattr(c, "remote_backup_dir", "") if c else "",
                    saved.remote_backup_dir if saved else "",
                    "/mnt/backup",
                )
            ),
        }

    def _ssh_hint_hosts(self) -> list[str]:
        hints: list[str] = []
        settings = self._merged_ssh_settings()
        if settings.get("ssh_enabled") and settings.get("ssh_host"):
            hints.append(str(settings["ssh_host"]))
        saved = self._find_saved_server()
        if saved and saved.ssh_host:
            hints.append(str(saved.ssh_host))
        seen: set[str] = set()
        unique: list[str] = []
        for host in hints:
            host = host.strip()
            if host and host not in seen:
                seen.add(host)
                unique.append(host)
        return unique

    def _enhance_ssh_error_message(self, message: str, host: str) -> str:
        hints = [h for h in self._ssh_hint_hosts() if h != host.strip()]
        if hints and any(
            token in message.lower() for token in ("timed out", "unreachable", "refused", "failed")
        ):
            saved = self._find_saved_server()
            name = saved.name if saved else "your connection"
            return (
                f"{message}\n\n"
                f"Tip: Saved connection '{name}' uses SSH host {hints[0]}. "
                f"Click 'Use connection SSH' or enter that IP instead of {host}."
            )
        return message

    def _apply_connection_ssh_to_other_form(self) -> None:
        settings = self._merged_ssh_settings()
        if not settings.get("ssh_enabled"):
            self.status_label.configure(
                text="No SSH on the active connection. Enable SSH Tunnel on Servers, save, and Connect.",
                text_color=self.theme.c("error"),
            )
            return
        self._reset_other_ssh_state()
        self.other_ssh_host.delete(0, "end")
        self.other_ssh_host.insert(0, str(settings.get("ssh_host") or ""))
        self.other_ssh_port.delete(0, "end")
        self.other_ssh_port.insert(0, str(settings.get("ssh_port") or 22))
        self.other_ssh_user.delete(0, "end")
        self.other_ssh_user.insert(0, str(settings.get("linux_username") or ""))
        self.other_ssh_password.delete(0, "end")
        self.other_ssh_password.insert(0, str(settings.get("linux_password") or ""))
        if settings.get("remote_backup_dir"):
            self._remote_backup_root = str(settings["remote_backup_dir"])
        host = self.other_ssh_host.get().strip()
        self.other_connect_hint.configure(
            text=f"Filled from connection SSH ({host}) — click Connect & Browse."
        )
        self.status_label.configure(
            text=f"SSH fields filled from connection — {host}",
            text_color=self.theme.c("text_muted"),
        )
        self._update_command_preview()

    def _prefill_other_ssh_if_empty(self) -> None:
        if self.other_ssh_host.get().strip():
            return
        self._apply_connection_ssh_to_other_form()

    def _build_ui(self) -> None:
        # Windows 10 Restore page — style only; restore workflow unchanged.
        self.configure(fg_color=self.theme.c("bg_dialog"))
        self.grid_columnconfigure(0, weight=1)
        self.grid_rowconfigure(0, weight=1)

        scroll = themed_scrollable_frame(self, self.theme, fg_color=self.theme.c("bg_dialog"))
        scroll.grid(row=0, column=0, sticky="nsew", padx=8, pady=8)
        scroll.grid_columnconfigure(0, weight=1)

        context = self.create_connection_context(scroll)
        if context:
            context.pack(fill="x", pady=(0, 8))

        win_page_header(
            scroll,
            self.theme,
            "Restore",
            subtitle="Restore databases from logical or physical backups.",
        ).pack(anchor="w", fill="x", pady=(0, 8))

        form_shell, form = card(scroll, self.theme, title="Restore settings")
        form_shell.pack(fill="x", pady=(0, 8))
        form.grid_columnconfigure(1, weight=1)

        active_type = self.get_active_db_type()
        self._win_label(form, "Database Type", row=0, column=0, padx=(0, 8), pady=4, sticky="e")
        self.db_type = win_combo(
            form, self.theme, values=self.DB_TYPES, command=self._on_db_type_changed, width=280
        )
        self.db_type.set(active_type.value)
        self.db_type.grid(row=0, column=1, pady=4, sticky="ew")
        if self.connection:
            self.db_type.configure(state="disabled")

        self._win_label(form, "Connection", row=1, column=0, padx=(0, 8), pady=4, sticky="e")
        conn_label = self.connection.name if self.connection else "default"
        ctk.CTkLabel(
            form,
            text=conn_label,
            font=self.theme.font(9),
            text_color=self.theme.c("text_primary"),
            anchor="w",
        ).grid(row=1, column=1, pady=4, sticky="w")

        self._win_label(form, "Restore Type", row=2, column=0, padx=(0, 8), pady=4, sticky="ne")
        type_frame = self._transparent(form)
        type_frame.grid(row=2, column=1, pady=4, sticky="ew")
        type_frame.grid_columnconfigure(0, weight=1)

        self.category_seg = self._win_seg(
            type_frame, ["Logical", "Physical"], self._on_category_changed
        )
        self.category_seg.set("Logical")
        self.category_seg.grid(row=0, column=0, sticky="w")

        self.category_logical_label = ctk.CTkLabel(
            type_frame,
            text="Logical",
            font=self.theme.font(9, weight="bold"),
            text_color=self.theme.c("text_primary"),
        )

        self.category_hint = self._win_hint(type_frame, category_description(BackupCategory.LOGICAL))
        self.category_hint.grid(row=1, column=0, sticky="ew", pady=(4, 0))

        self._win_label(form, "Command", row=3, column=0, padx=(0, 8), pady=4, sticky="ne")
        self.method = win_combo(
            form,
            self.theme,
            values=["mongorestore"],
            command=self._on_method_changed,
            width=280,
        )
        self.method.set("mongorestore")
        self.method.grid(row=3, column=1, pady=4, sticky="ew")

        self.scope_label = self._win_label(
            form, "Restore scope", row=4, column=0, padx=(0, 8), pady=4, sticky="ne"
        )
        scope_col = self._transparent(form)
        scope_col.grid(row=4, column=1, pady=4, sticky="ew")
        scope_col.grid_columnconfigure(0, weight=1)
        self.scope_col = scope_col

        scope_labels = [mongo_restore_scope_label(s) for s in mongo_restore_scopes()]
        self.restore_scope = win_combo(
            scope_col,
            self.theme,
            values=scope_labels,
            command=self._on_scope_changed,
            width=280,
        )
        self.restore_scope.set(mongo_restore_scope_label(MongoRestoreScope.SPECIFIC_DATABASE))
        self.restore_scope.grid(row=0, column=0, sticky="ew")

        self.scope_hint = self._win_hint(
            scope_col, mongo_restore_scope_hint(MongoRestoreScope.SPECIFIC_DATABASE), wraplength=520
        )
        self.scope_hint.grid(row=1, column=0, sticky="ew", pady=(4, 0))

        self._win_label(form, "Database", row=5, column=0, padx=(0, 8), pady=4, sticky="ne")
        db_col = self._transparent(form)
        db_col.grid(row=5, column=1, pady=4, sticky="ew")
        db_col.grid_columnconfigure(0, weight=1)

        initial_db = ""
        if self.connection and self.connection.database:
            initial_db = self.connection.database
        self.database = win_combo(
            db_col,
            self.theme,
            values=[initial_db] if initial_db else [""],
            command=self._on_database_changed,
            width=280,
        )
        self.database.set(initial_db if initial_db else "")
        self.database.pack(fill="x")

        self.database_hint = self._win_hint(
            db_col,
            "Select the target database from the list on this server.",
            wraplength=520,
        )
        self.database_hint.pack(anchor="w", pady=(4, 0))

        self.collection_frame = self._transparent(form)
        self.collection_frame.grid(row=6, column=0, columnspan=2, pady=4, sticky="ew")
        self.collection_frame.grid_columnconfigure(1, weight=1)

        self._win_label(
            self.collection_frame, "Collection", row=0, column=0, sticky="e", pady=4, padx=(0, 8)
        )
        self.collection = win_entry(
            self.collection_frame,
            self.theme,
            placeholder="Collection name (e.g. users)",
            width=280,
        )
        self.collection.grid(row=0, column=1, pady=4, sticky="ew")
        self.collection.bind("<KeyRelease>", lambda _e: self._update_command_preview())

        self._win_hint(
            self.collection_frame,
            "Target collection name (created automatically if it does not exist).",
        ).grid(row=1, column=1, sticky="w")

        # SQL Server native restore options (shown only on MSSQL connections).
        self.mssql_frame = self._transparent(form)
        self.mssql_frame.grid(row=6, column=0, columnspan=2, pady=4, sticky="ew")
        self.mssql_frame.grid_columnconfigure(1, weight=1)

        self._win_label(
            self.mssql_frame, "Restore as", row=0, column=0, sticky="e", pady=4, padx=(0, 8)
        )
        self.mssql_target_entry = win_entry(
            self.mssql_frame,
            self.theme,
            placeholder="Leave blank to use the Database above, or type a new name",
            width=280,
        )
        self.mssql_target_entry.grid(row=0, column=1, pady=4, sticky="ew")
        self.mssql_target_entry.bind("<KeyRelease>", lambda _e: self._update_command_preview())
        self._win_hint(
            self.mssql_frame,
            "Existing databases appear in Database. Type a new name here to restore into a new database.",
            wraplength=520,
        ).grid(row=1, column=1, sticky="w")

        self.mssql_replace_var = ctk.BooleanVar(value=False)
        self.mssql_replace_cb = win_check(
            self.mssql_frame,
            self.theme,
            text="Replace existing database (WITH REPLACE)",
            variable=self.mssql_replace_var,
            command=self._update_command_preview,
        )
        self.mssql_replace_cb.grid(row=2, column=1, sticky="w", pady=2)

        self.mssql_norecovery_var = ctk.BooleanVar(value=False)
        self.mssql_norecovery_cb = win_check(
            self.mssql_frame,
            self.theme,
            text="Leave restoring (NORECOVERY — apply more backups later)",
            variable=self.mssql_norecovery_var,
            command=self._update_command_preview,
        )
        self.mssql_norecovery_cb.grid(row=3, column=1, sticky="w", pady=2)

        self._win_label(
            self.mssql_frame, "Stop at", row=4, column=0, sticky="e", pady=4, padx=(0, 8)
        )
        self.mssql_stopat_entry = win_entry(
            self.mssql_frame,
            self.theme,
            placeholder="Optional — e.g. 2026-11-19 14:30:00 (transaction log only)",
            width=280,
        )
        self.mssql_stopat_entry.grid(row=4, column=1, pady=4, sticky="ew")
        self.mssql_stopat_entry.bind("<KeyRelease>", lambda _e: self._update_command_preview())
        self.mssql_frame.grid_remove()

        self.destination_frame = self._transparent(form)
        self.destination_frame.grid(row=7, column=0, columnspan=2, pady=4, sticky="ew")
        self.destination_frame.grid_columnconfigure(1, weight=1)

        self._win_label(
            self.destination_frame,
            "Restore source",
            row=0,
            column=0,
            sticky="ne",
            pady=4,
            padx=(0, 8),
        )
        dest_col = self._transparent(self.destination_frame)
        dest_col.grid(row=0, column=1, pady=4, sticky="ew")
        dest_col.grid_columnconfigure(0, weight=1)

        self.destination_seg = self._win_seg(
            dest_col,
            ["Local Server", "Linux Server", "Remote Linux Server"],
            self._on_destination_changed,
        )
        self.destination_seg.set("Local Server")
        self.destination_seg.grid(row=0, column=0, sticky="w")

        self.destination_hint = self._win_hint(
            dest_col, "Pick a backup file or folder on this PC (Local Server).", wraplength=520
        )
        self.destination_hint.grid(row=1, column=0, sticky="ew", pady=(4, 0))

        self.local_frame = self._transparent(form)
        self.local_frame.grid(row=8, column=0, columnspan=2, pady=4, sticky="ew")
        self.local_frame.grid_columnconfigure(1, weight=1)

        self._win_label(
            self.local_frame, "Local backup path", row=0, column=0, sticky="e", pady=4, padx=(0, 8)
        )
        local_row = self._transparent(self.local_frame)
        local_row.grid(row=0, column=1, pady=4, sticky="ew")
        local_row.grid_columnconfigure(0, weight=1)

        self.local_source_entry = win_entry(
            local_row,
            self.theme,
            placeholder="File or folder path on this PC",
            width=320,
        )
        self.local_source_entry.grid(row=0, column=0, sticky="ew")
        self.local_source_entry.bind("<KeyRelease>", lambda _e: self._update_command_preview())

        win_button(
            local_row, self.theme, text="File", command=self._browse_local_file, width=75
        ).grid(row=0, column=1, padx=(8, 0))
        win_button(
            local_row, self.theme, text="Folder", command=self._browse_local_folder, width=75
        ).grid(row=0, column=2, padx=(6, 0))

        self.local_hint = self._win_hint(
            self.local_frame, "Browse or type a backup file/folder on this PC."
        )
        self.local_hint.grid(row=1, column=1, sticky="w")

        self.connected_frame = self._transparent(form)
        self.connected_frame.grid(row=9, column=0, columnspan=2, pady=4, sticky="ew")
        self.connected_frame.grid_columnconfigure(1, weight=1)

        self._win_label(
            self.connected_frame,
            "Server backup path",
            row=0,
            column=0,
            sticky="ne",
            pady=4,
            padx=(0, 8),
        )
        connected_col = self._transparent(self.connected_frame)
        connected_col.grid(row=0, column=1, pady=4, sticky="ew")
        connected_col.grid_columnconfigure(0, weight=1)

        self.connected_source_entry = win_entry(
            connected_col,
            self.theme,
            placeholder="Path on connected Linux server, e.g. /mnt/backup/...",
            width=320,
        )
        self.connected_source_entry.grid(row=0, column=0, sticky="ew")
        self.connected_source_entry.bind("<KeyRelease>", lambda _e: self._update_command_preview())

        self._win_hint(
            self.connected_frame,
            "Browse the Linux server linked to this connection (SSH required).",
            wraplength=520,
        ).grid(row=1, column=1, sticky="w")

        ctk.CTkLabel(
            self.connected_frame,
            text="Browse connected server",
            font=self.theme.font(9, weight="bold"),
            text_color=self.theme.c("text_primary"),
        ).grid(row=2, column=0, columnspan=2, sticky="w", pady=(10, 4))

        connected_browser_host = self._transparent(self.connected_frame)
        connected_browser_host.grid(row=3, column=0, columnspan=2, sticky="ew")
        connected_browser_host.grid_columnconfigure(0, weight=1)
        self._connected_browser = RemoteDirectoryBrowser(
            connected_browser_host,
            self.theme,
            get_ssh=self._ssh_options,
            initial_path=self._remote_backup_root,
            on_selection_changed=self._on_connected_path_selected,
        )
        self._connected_browser.grid(row=0, column=0, sticky="ew")

        self.other_frame = self._transparent(form)
        self.other_frame.grid(row=10, column=0, columnspan=2, pady=4, sticky="ew")
        self.other_frame.grid_columnconfigure(1, weight=1)

        self._win_label(
            self.other_frame, "Linux host", row=0, column=0, sticky="e", pady=4, padx=(0, 8)
        )
        self.other_ssh_host = win_entry(
            self.other_frame, self.theme, placeholder="e.g. 192.168.1.50", width=280
        )
        self.other_ssh_host.grid(row=0, column=1, pady=4, sticky="ew")
        self.other_ssh_host.bind("<KeyRelease>", lambda _e: self._on_other_ssh_changed())

        self._win_label(
            self.other_frame, "SSH port", row=1, column=0, sticky="e", pady=4, padx=(0, 8)
        )
        self.other_ssh_port = win_entry(self.other_frame, self.theme, placeholder="22", width=120)
        self.other_ssh_port.insert(0, "22")
        self.other_ssh_port.grid(row=1, column=1, pady=4, sticky="w")

        self._win_label(
            self.other_frame, "Linux username", row=2, column=0, sticky="e", pady=4, padx=(0, 8)
        )
        self.other_ssh_user = win_entry(
            self.other_frame, self.theme, placeholder="e.g. ubuntu, root, techadmin", width=280
        )
        self.other_ssh_user.grid(row=2, column=1, pady=4, sticky="ew")
        self.other_ssh_user.bind("<KeyRelease>", lambda _e: self._on_other_ssh_changed())

        self._win_label(
            self.other_frame, "Linux password", row=3, column=0, sticky="e", pady=4, padx=(0, 8)
        )
        other_pw_row = self._transparent(self.other_frame)
        other_pw_row.grid(row=3, column=1, pady=4, sticky="ew")
        other_pw_row.grid_columnconfigure(0, weight=1)
        self.other_ssh_password = win_entry(
            other_pw_row, self.theme, placeholder="password", width=220, show="*"
        )
        self.other_ssh_password.grid(row=0, column=0, sticky="ew")
        self.other_ssh_password.bind("<KeyRelease>", lambda _e: self._on_other_ssh_changed())
        self.other_ssh_password_toggle = win_button(
            other_pw_row,
            self.theme,
            text="Show",
            command=self._toggle_other_ssh_password_visibility,
            width=75,
        )
        self.other_ssh_password_toggle.grid(row=0, column=1, padx=(8, 0))

        connect_row = self._transparent(self.other_frame)
        connect_row.grid(row=4, column=0, columnspan=2, sticky="ew", pady=(4, 6))
        win_default_button(
            connect_row,
            self.theme,
            text="Connect & Browse",
            command=self._connect_other_server,
            width=120,
        ).pack(side="left")
        win_button(
            connect_row,
            self.theme,
            text="Use connection SSH",
            command=self._apply_connection_ssh_to_other_form,
            width=130,
        ).pack(side="left", padx=(8, 0))
        self.other_connect_hint = ctk.CTkLabel(
            connect_row,
            text="Fill host, username, and password, then click Connect & Browse.",
            font=self.theme.font(8),
            text_color=self.theme.c("text_secondary"),
            anchor="w",
        )
        self.other_connect_hint.pack(side="left", padx=(12, 0))

        self.other_ssh_status = ctk.CTkFrame(
            self.other_frame,
            fg_color=self.theme.c("success_muted"),
            corner_radius=0,
            border_width=1,
            border_color=self.theme.c("success"),
        )
        self.other_ssh_status.grid(row=5, column=0, columnspan=2, sticky="ew", pady=(0, 8))
        self.other_ssh_status.grid_columnconfigure(0, weight=1)
        self.other_ssh_status_label = ctk.CTkLabel(
            self.other_ssh_status,
            text="",
            font=self.theme.font(9, weight="bold"),
            text_color=self.theme.c("success"),
            anchor="w",
            justify="left",
        )
        self.other_ssh_status_label.grid(row=0, column=0, padx=8, pady=6, sticky="ew")
        self.other_ssh_status.grid_remove()

        self.other_browse_section = self._transparent(self.other_frame)
        self.other_browse_section.grid(row=6, column=0, columnspan=2, sticky="ew")
        self.other_browse_section.grid_columnconfigure(1, weight=1)
        self.other_browse_section.grid_remove()

        self._win_label(
            self.other_browse_section,
            "Backup path",
            row=0,
            column=0,
            sticky="ne",
            pady=4,
            padx=(0, 8),
        )
        other_path_col = self._transparent(self.other_browse_section)
        other_path_col.grid(row=0, column=1, pady=4, sticky="ew")
        other_path_col.grid_columnconfigure(0, weight=1)

        self.other_source_entry = win_entry(
            other_path_col,
            self.theme,
            placeholder="Path on the Remote Linux Server",
            width=320,
        )
        self.other_source_entry.grid(row=0, column=0, sticky="ew")
        self.other_source_entry.bind("<KeyRelease>", lambda _e: self._on_other_path_typed())

        ctk.CTkLabel(
            self.other_browse_section,
            text="Browse Remote Linux Server",
            font=self.theme.font(9, weight="bold"),
            text_color=self.theme.c("text_primary"),
        ).grid(row=1, column=0, columnspan=2, sticky="w", pady=(10, 4))

        other_browser_host = self._transparent(self.other_browse_section)
        other_browser_host.grid(row=2, column=0, columnspan=2, sticky="ew")
        other_browser_host.grid_columnconfigure(0, weight=1)
        self._other_browser = RemoteDirectoryBrowser(
            other_browser_host,
            self.theme,
            get_ssh=self._other_ssh_options,
            initial_path=self._remote_backup_root,
            on_selection_changed=self._on_other_path_selected,
        )
        self._other_browser.grid(row=0, column=0, sticky="ew")
        self._other_browser.set_enabled(False)

        self.restore_target_frame = self._transparent(self.other_frame)
        self.restore_target_frame.grid(row=7, column=0, columnspan=2, sticky="ew", pady=(8, 0))
        self.restore_target_frame.grid_columnconfigure(1, weight=1)
        self.restore_target_frame.grid_remove()

        self._win_label(
            self.restore_target_frame,
            "Restore destination",
            row=0,
            column=0,
            sticky="ne",
            pady=4,
            padx=(0, 8),
        )
        restore_target_col = self._transparent(self.restore_target_frame)
        restore_target_col.grid(row=0, column=1, pady=4, sticky="ew")
        restore_target_col.grid_columnconfigure(0, weight=1)

        self.restore_target_seg = self._win_seg(
            restore_target_col,
            ["Local Server", "Linux Server"],
            self._on_restore_target_changed,
        )
        self.restore_target_seg.set("Local Server")
        self.restore_target_seg.grid(row=0, column=0, sticky="w")

        self.restore_target_hint = self._win_hint(
            restore_target_col,
            "Restore on this PC using the downloaded backup.",
            wraplength=520,
        )
        self.restore_target_hint.grid(row=1, column=0, sticky="ew", pady=(4, 0))

        self.remote_binary_frame = self._transparent(form)
        self.remote_binary_frame.grid(row=11, column=0, columnspan=2, pady=4, sticky="ew")
        self.remote_binary_frame.grid_columnconfigure(1, weight=1)

        self._win_label(
            self.remote_binary_frame,
            "Mongorestore binary",
            row=0,
            column=0,
            sticky="e",
            pady=4,
            padx=(0, 8),
        )
        self.remote_binary = win_entry(
            self.remote_binary_frame,
            self.theme,
            placeholder="Leave blank to auto-detect on the Linux server",
            width=280,
        )
        self.remote_binary.grid(row=0, column=1, pady=4, sticky="ew")
        self.remote_binary.bind("<KeyRelease>", lambda _e: self._update_command_preview())
        self._win_hint(
            self.remote_binary_frame,
            "Leave blank unless mongorestore is outside PATH and not under a usual install folder.",
            wraplength=520,
        ).grid(row=1, column=1, sticky="w")

        self.gzip_var = ctk.BooleanVar(value=False)
        self.gzip_cb = win_check(
            form,
            self.theme,
            text="Gzip archive (--gzip)",
            variable=self.gzip_var,
            command=self._update_command_preview,
        )
        self.gzip_cb.grid(row=12, column=0, columnspan=2, sticky="w", pady=(4, 0))

        self.drop_var = ctk.BooleanVar(value=False)
        self.drop_cb = win_check(
            form,
            self.theme,
            text="Drop existing collections before restore (--drop)",
            variable=self.drop_var,
            command=self._update_command_preview,
        )
        self.drop_cb.grid(row=13, column=0, columnspan=2, sticky="w", pady=2)

        self.validate_var = ctk.BooleanVar(value=True)
        win_check(
            form,
            self.theme,
            text="Validate before restore",
            variable=self.validate_var,
        ).grid(row=14, column=0, columnspan=2, sticky="w", pady=2)

        self._win_label(form, "Preview", row=15, column=0, padx=(0, 8), pady=4, sticky="ne")
        self.command_preview = ctk.CTkTextbox(
            form,
            height=88,
            activate_scrollbars=True,
            corner_radius=0,
            border_width=1,
            border_color=self.theme.c("border_entry"),
            fg_color=self.theme.c("surface"),
            text_color=self.theme.c("text_primary"),
            font=self.theme.font(9, mono=True),
        )
        self.command_preview.grid(row=15, column=1, pady=4, sticky="ew")
        self.command_preview.configure(state="disabled")

        btn_frame = self._transparent(form)
        btn_frame.grid(row=16, column=0, columnspan=2, pady=(8, 8), sticky="ew")

        primary_button(
            btn_frame,
            self.theme,
            text="Run Restore",
            command=self._run_restore,
            width=100,
        ).pack(side="left")

        progress_shell, progress_body = card(scroll, self.theme, title="Progress")
        progress_shell.pack(fill="x", pady=(0, 8))

        self.progress = win_progress(progress_body, self.theme)
        self.progress.pack(fill="x", pady=(0, 6))

        self.status_label = ctk.CTkLabel(
            progress_body,
            text="Ready",
            font=self.theme.font(9),
            text_color=self.theme.c("text_primary"),
            anchor="w",
        )
        self.status_label.pack(anchor="w")

        results_shell, results_body = card(scroll, self.theme, title="Results")
        results_shell.pack(fill="both", expand=True, pady=(0, 8))
        results_body.grid_columnconfigure(0, weight=1)
        results_body.grid_rowconfigure(0, weight=1)

        self.results = ctk.CTkTextbox(
            results_body,
            height=160,
            activate_scrollbars=True,
            corner_radius=0,
            border_width=1,
            border_color=self.theme.c("border_entry"),
            fg_color=self.theme.c("surface"),
            text_color=self.theme.c("text_primary"),
            font=self.theme.font(9, mono=True),
        )
        self.results.grid(row=0, column=0, sticky="nsew")

    def _active_db_type(self) -> DatabaseType:
        if self.connection:
            return self.get_active_db_type()
        return DatabaseType(self.db_type.get())

    def _on_db_type_changed(self, _value: str | None = None) -> None:
        self._sync_category_controls()
        self._sync_mongo_fields()
        self._refresh_methods()

    def _sync_category_controls(self) -> None:
        if self._is_mongodb_session():
            self._category = BackupCategory.LOGICAL
            self.category_seg.grid_remove()
            self.category_logical_label.grid(row=0, column=0, sticky="w")
            self.category_hint.configure(text=category_description(BackupCategory.LOGICAL))
        elif self._is_mssql_session():
            self._category = BackupCategory.PHYSICAL
            self.category_logical_label.grid_remove()
            self.category_seg.grid(row=0, column=0, sticky="w")
            self.category_seg.set("Physical")
            self.category_seg.configure(state="disabled")
            self.category_hint.configure(
                text="SQL Server native restore: RESTORE DATABASE / RESTORE LOG from a .bak or .trn on the SQL Server machine."
            )
        else:
            self.category_logical_label.grid_remove()
            self.category_seg.grid(row=0, column=0, sticky="w")
            self.category_seg.configure(state="normal")

    def _on_category_changed(self, value: str) -> None:
        if self._is_mongodb_session():
            return
        if self._is_mssql_session():
            self._category = BackupCategory.PHYSICAL
            self.category_seg.set("Physical")
            self._refresh_methods()
            return
        self._category = BackupCategory.PHYSICAL if value == "Physical" else BackupCategory.LOGICAL
        self.category_hint.configure(text=category_description(self._category))
        self._refresh_methods()
        self._reapply_database_dropdown_options()

    def _on_method_changed(self, _value: str | None = None) -> None:
        self._sync_mongo_fields()
        self._update_command_preview()

    def _refresh_methods(self) -> None:
        db_type = self._active_db_type()
        methods = restore_methods_for(db_type, self._category)
        labels = [restore_method_label(m) for m in methods] if methods else ["(not available)"]

        self.method.configure(values=labels if methods else ["(not available for this type)"])
        if methods:
            self.method.set(labels[0])
        else:
            self.method.set("(not available for this type)")
        self._sync_mongo_fields()
        self._update_command_preview()

    def _selected_destination(self) -> str:
        return self.destination_seg.get()

    def _restore_source_type(self) -> RestoreSourceType:
        dest = self._selected_destination()
        if dest == "Linux Server":
            return RestoreSourceType.CONNECTED_SERVER
        if dest == "Remote Linux Server":
            return RestoreSourceType.OTHER_SERVER
        return RestoreSourceType.LOCAL

    def _restore_target_type(self) -> RestoreTargetType:
        if self._restore_source_type() != RestoreSourceType.OTHER_SERVER:
            return RestoreTargetType.LINUX_SERVER
        if self.restore_target_seg.get() == "Linux Server":
            return RestoreTargetType.LINUX_SERVER
        return RestoreTargetType.LOCAL

    def _is_server_restore(self) -> bool:
        source = self._restore_source_type()
        if source == RestoreSourceType.OTHER_SERVER:
            return self._restore_target_type() == RestoreTargetType.LINUX_SERVER
        return source != RestoreSourceType.LOCAL

    def _reset_other_ssh_state(self) -> None:
        self._other_ssh_connected = False
        self._other_connected_host = ""
        self._cached_other_ssh = None
        if hasattr(self, "other_ssh_status"):
            self.other_ssh_status.grid_remove()
        if hasattr(self, "other_browse_section"):
            self.other_browse_section.grid_remove()
        if hasattr(self, "restore_target_frame"):
            self.restore_target_frame.grid_remove()
        if self._other_browser:
            self._other_browser.set_enabled(False)

    def _on_other_path_typed(self) -> None:
        self._sync_restore_target_visibility()
        self._update_command_preview()

    def _sync_restore_target_visibility(self) -> None:
        if not hasattr(self, "restore_target_frame"):
            return
        if self._selected_destination() != "Remote Linux Server":
            self.restore_target_frame.grid_remove()
            return
        has_path = bool(self._resolve_server_path(self.other_source_entry, self._other_browser))
        if self._other_ssh_connected and has_path:
            self.restore_target_frame.grid()
        else:
            self.restore_target_frame.grid_remove()

    def _on_restore_target_changed(self, _value: str | None = None) -> None:
        target = self.restore_target_seg.get()
        if target == "Linux Server":
            self.restore_target_hint.configure(
                text="Run the restore on the remote Linux server over SSH (backup stays on that server)."
            )
        else:
            self.restore_target_hint.configure(
                text="Download the backup to this PC, then restore into the connected database."
            )
        self._sync_mongo_fields()
        self._update_command_preview()

    def _on_destination_changed(self, _value: str | None = None) -> None:
        self._sync_source_fields()
        if self._selected_destination() == "Remote Linux Server":
            self._prefill_other_ssh_if_empty()
        self._sync_mongo_fields()
        self._update_command_preview()

    def _on_other_ssh_changed(self) -> None:
        if self._selected_destination() != "Remote Linux Server":
            return
        self._reset_other_ssh_state()
        ready = self._other_ssh_ready()
        if hasattr(self, "other_connect_hint"):
            if ready:
                self.other_connect_hint.configure(
                    text="Credentials ready — click Connect & Browse."
                )
            else:
                self.other_connect_hint.configure(
                    text="Fill host, username, and password, then click Connect & Browse."
                )
        self._update_command_preview()

    def _connect_other_server(self) -> None:
        if not self._other_ssh_ready():
            if self._other_browser:
                self._other_browser.status_label.configure(
                    text="Error: Enter SSH host, username, and password first."
                )
            return

        try:
            ssh = self._read_other_ssh_fields()
        except Exception as exc:
            self._on_other_ssh_failed(str(exc))
            return

        host = ssh["ssh_host"]
        self.other_ssh_status.configure(fg_color=self.theme.c("bg_elevated"))
        self.other_ssh_status_label.configure(
            text=f"Connecting to {host}...",
            text_color=self.theme.c("text_muted"),
        )
        self.other_ssh_status.grid(row=5, column=0, columnspan=2, sticky="ew", pady=(0, 8))
        self.other_browse_section.grid_remove()
        self.restore_target_frame.grid_remove()
        self.status_label.configure(
            text=f"Connecting to Remote Linux Server {host} via SSH...",
            text_color=self.theme.c("text_muted"),
        )

        def task(ssh_opts: dict = ssh, connect_host: str = host) -> None:
            try:
                self._verify_other_ssh_connection(ssh_opts)
                self.after(0, lambda: self._on_other_ssh_connected(connect_host, ssh_opts))
            except Exception as exc:
                self.after(0, lambda msg=str(exc), err=exc: self._on_other_ssh_failed(msg, err))

        threading.Thread(target=task, daemon=True).start()

    def _on_other_ssh_connected(self, host: str, ssh: dict) -> None:
        self._other_ssh_connected = True
        self._other_connected_host = host
        self._cached_other_ssh = dict(ssh)
        self.other_ssh_status.configure(fg_color=self.theme.c("success_muted"))
        self.other_ssh_status_label.configure(
            text=f"Connected to the server — {host}",
            text_color=self.theme.c("success"),
        )
        self.other_ssh_status.grid(row=5, column=0, columnspan=2, sticky="ew", pady=(0, 8))
        self.other_connect_hint.configure(text="Connected — browse and select a backup below.")
        self.other_browse_section.grid(row=6, column=0, columnspan=2, sticky="ew")
        self.other_source_entry.configure(state="normal")
        self.status_label.configure(
            text=f"Connected to the server — {host}",
            text_color=self.theme.c("success"),
        )
        if self._other_browser:
            self._other_browser.set_enabled(True)
            path = (
                self.other_source_entry.get().strip()
                or self._remote_backup_root
                or "/"
            )
            self._other_browser.load_directory(path)
        self._sync_restore_target_visibility()
        self._update_command_preview()

    def _on_other_ssh_failed(self, message: str, host_key_error: Exception | None = None) -> None:
        host = self.other_ssh_host.get().strip()
        message = self._enhance_ssh_error_message(message, host)
        short = message.split("\n", 1)[0]
        self._other_ssh_connected = False
        self._other_connected_host = ""
        self._cached_other_ssh = None
        self.other_ssh_status.configure(fg_color=self.theme.c("error_muted"))
        self.other_ssh_status_label.configure(
            text=f"Connection failed: {short}",
            text_color=self.theme.c("error"),
            wraplength=520,
            justify="left",
        )
        self.other_ssh_status.grid(row=5, column=0, columnspan=2, sticky="ew", pady=(0, 8))
        self.other_browse_section.grid_remove()
        self.restore_target_frame.grid_remove()
        if self._other_browser:
            self._other_browser.set_enabled(False)
        self.status_label.configure(text=short, text_color=self.theme.c("error"))
        if hasattr(self, "results"):
            self.results.delete("1.0", "end")
            self.results.insert("end", f"SSH connection failed:\n{message}\n")
        self._update_command_preview()
        if host_key_error is not None:
            from desktop.ssh_host_trust import maybe_offer_host_key_trust

            maybe_offer_host_key_trust(self, host_key_error)

    def _browse_local_file(self) -> None:
        if self._is_mssql_session():
            path = filedialog.askopenfilename(
                title="Select SQL Server backup file",
                filetypes=[
                    ("SQL Server backup", "*.bak *.trn *.bkp"),
                    ("Full / differential (.bak)", "*.bak"),
                    ("Transaction log (.trn)", "*.trn"),
                    ("All files", "*.*"),
                ],
            )
        else:
            path = filedialog.askopenfilename(
                title="Select restore source file",
                filetypes=[
                    ("Backup files", "*.dump *.sql *.gz *.archive *.bson *.bak"),
                    ("All files", "*.*"),
                ],
            )
        if path:
            self._set_local_source(path)

    def _browse_local_folder(self) -> None:
        path = filedialog.askdirectory(title="Select restore source folder")
        if path:
            self._set_local_source(path)

    def _set_local_source(self, path: str) -> None:
        self.local_source_entry.delete(0, "end")
        self.local_source_entry.insert(0, path)
        self._update_command_preview()

    def _resolve_server_path(self, entry: ctk.CTkEntry, browser: RemoteDirectoryBrowser | None) -> str:
        path = entry.get().strip()
        if browser:
            browser_path = browser.get_selected_path().strip()
            if browser_path:
                return browser_path
        return path

    def _is_remote_restore(self) -> bool:
        return self._is_server_restore()

    def _on_scope_changed(self, _value: str | None = None) -> None:
        self._mongo_scope = self._selected_scope()
        self.scope_hint.configure(text=mongo_restore_scope_hint(self._mongo_scope))
        self._sync_mongo_fields()
        self._update_command_preview()

    def _selected_scope(self) -> MongoRestoreScope:
        label = self.restore_scope.get()
        for scope in mongo_restore_scopes():
            if mongo_restore_scope_label(scope) == label:
                return scope
        return MongoRestoreScope.SPECIFIC_DATABASE

    def _on_database_changed(self, _value: str | None = None) -> None:
        self._sync_mongo_fields()
        self._update_command_preview()

    def _restore_database_name(self) -> str | None:
        if self._wants_all_postgresql_databases():
            return None
        if self._is_mssql_session() and hasattr(self, "mssql_target_entry"):
            typed = self.mssql_target_entry.get().strip()
            if typed:
                return typed
        value = self.database.get().strip()
        if value in _IGNORED_DATABASE_VALUES:
            return None
        return value or None

    def _populate_database_dropdown(self) -> None:
        """Fetch databases from the connected server and fill the Database dropdown."""
        if not self.connection:
            return

        def task() -> None:
            try:
                dbs = fetch_server_databases(self.connection)
                names = [d["name"] for d in dbs if d.get("name")]
                self.after(0, lambda: self._set_database_values(names))
            except Exception:
                pass

        threading.Thread(target=task, daemon=True).start()

    def _database_names_from_dropdown(self) -> list[str]:
        if not hasattr(self, "database"):
            return []
        return [
            str(name)
            for name in (self.database.cget("values") or [])
            if str(name) not in _IGNORED_DATABASE_VALUES
        ]

    def _reapply_database_dropdown_options(self) -> None:
        if not hasattr(self, "database"):
            return
        names = self._database_names_from_dropdown()
        if names or self._pg_logical_all_databases_enabled():
            self._set_database_values(names)

    def _set_database_values(self, names: list[str]) -> None:
        if not hasattr(self, "database"):
            return
        current = self.database.get().strip()
        if self._pg_logical_all_databases_enabled():
            values = [ALL_DATABASES_LABEL, *names] if names else [ALL_DATABASES_LABEL]
        else:
            values = names or ([current] if current and current not in _IGNORED_DATABASE_VALUES else [SELECT_DATABASE_LABEL])
        self.database.configure(values=values)
        if current == ALL_DATABASES_LABEL and ALL_DATABASES_LABEL in values:
            self.database.set(ALL_DATABASES_LABEL)
        elif current and current not in _IGNORED_DATABASE_VALUES and current in values:
            self.database.set(current)
        elif self.connection and self.connection.database and self.connection.database in values:
            self.database.set(self.connection.database)
        elif names:
            self.database.set(names[0])
        elif ALL_DATABASES_LABEL in values:
            self.database.set(ALL_DATABASES_LABEL)
        else:
            self.database.set(SELECT_DATABASE_LABEL)
        self._update_command_preview()

    def _sync_source_fields(self) -> None:
        dest = self._selected_destination()
        ssh_on = self._ssh_available()
        is_mssql = self._is_mssql_session()

        if dest != "Remote Linux Server" and self._other_ssh_connected:
            self._reset_other_ssh_state()

        self.local_frame.grid_remove()
        self.connected_frame.grid_remove()
        self.other_frame.grid_remove()

        # Native SQL Server restore reads a .bak/.trn path on the SQL Server machine.
        if is_mssql:
            if dest != "Local Server":
                self.destination_seg.set("Local Server")
                dest = "Local Server"
            self.destination_seg.configure(state="disabled")
            self.local_frame.grid(row=8, column=0, columnspan=2, padx=16, pady=10, sticky="ew")
            self.destination_hint.configure(
                text="SQL Server restores from a .bak / .trn path on the SQL Server machine (not over SSH)."
            )
            if hasattr(self, "local_hint"):
                self.local_hint.configure(
                    text=(
                        "Type the full path as SQL Server sees it (e.g. C:\\Backup\\ProdDB.bak). "
                        "Browse File only when SQL Server runs on this PC."
                    )
                )
            if hasattr(self, "local_source_entry"):
                self.local_source_entry.configure(
                    placeholder_text="Path on the SQL Server machine, e.g. C:\\Backup\\ProdDB.bak"
                )
        else:
            self.destination_seg.configure(state="normal")
            if hasattr(self, "local_hint"):
                self.local_hint.configure(text="Browse or type a backup file/folder on this PC.")
            if hasattr(self, "local_source_entry"):
                self.local_source_entry.configure(
                    placeholder_text="File or folder path on this PC"
                )
            if dest == "Local Server":
                self.local_frame.grid(row=8, column=0, columnspan=2, padx=16, pady=10, sticky="ew")
                self.destination_hint.configure(
                    text="Pick a backup file or folder on this PC (Local Server)."
                )
            elif dest == "Linux Server":
                self.connected_frame.grid(row=9, column=0, columnspan=2, padx=16, pady=10, sticky="ew")
                if ssh_on:
                    self.destination_hint.configure(
                        text="Restore from a backup on the Linux server linked to this connection."
                    )
                else:
                    self.destination_hint.configure(
                        text="Enable SSH on the connection to browse the linked Linux server."
                    )
            else:
                self.other_frame.grid(row=10, column=0, columnspan=2, padx=16, pady=10, sticky="ew")
                self.destination_hint.configure(
                    text="Restore from a backup on a remote Linux server (enter SSH details below)."
                )

        connected_on = dest == "Linux Server" and ssh_on
        other_remote = dest == "Remote Linux Server"

        self.connected_source_entry.configure(state="normal" if connected_on else "disabled")
        if self._connected_browser:
            self._connected_browser.set_enabled(connected_on)
            if connected_on and not self._connected_browser._entries:
                self.after(
                    100,
                    lambda: self._connected_browser.set_initial_path(
                        self.connected_source_entry.get().strip() or self._remote_backup_root
                    ),
                )

        for widget, enabled in (
            (self.other_ssh_host, other_remote),
            (self.other_ssh_port, other_remote),
            (self.other_ssh_user, other_remote),
            (self.other_ssh_password, other_remote),
            (self.other_ssh_password_toggle, other_remote),
        ):
            widget.configure(state="normal" if enabled else "disabled")

        browse_enabled = other_remote and self._other_ssh_connected
        self.other_source_entry.configure(state="normal" if browse_enabled else "disabled")
        if self._other_browser:
            self._other_browser.set_enabled(browse_enabled)
            if other_remote and not self._other_ssh_connected:
                self._other_browser.status_label.configure(
                    text="Enter SSH credentials and click Connect & Browse."
                )
        self._sync_restore_target_visibility()

    def _sync_mongo_fields(self) -> None:
        self._sync_category_controls()
        self._sync_source_fields()
        is_mongo = self._is_mongodb_session()
        is_mssql = self._is_mssql_session()
        scope = self._selected_scope() if is_mongo else None
        server_on = self._is_server_restore()

        if hasattr(self, "mssql_frame"):
            if is_mssql:
                self.mssql_frame.grid()
            else:
                self.mssql_frame.grid_remove()

        if is_mongo:
            if hasattr(self, "mssql_frame"):
                self.mssql_frame.grid_remove()
            self.scope_label.grid()
            self.scope_col.grid()
            self.restore_scope.configure(state="normal")
            self.database_hint.pack(anchor="w", pady=(6, 0))
            self.remote_binary_frame.grid(row=11, column=0, columnspan=2, padx=16, pady=10, sticky="ew")
            if scope == MongoRestoreScope.ALL_DATABASES:
                self.database.configure(state="disabled")
                self.database_hint.configure(
                    text="Not used for all-databases restore — every database in the backup folder is restored."
                )
                self.drop_cb.grid_remove()
                self.drop_var.set(False)
            else:
                self.database.configure(state="normal")
                self.database_hint.configure(
                    text="Select the target database from the list on this server."
                )
                if scope in (MongoRestoreScope.SPECIFIC_DATABASE, MongoRestoreScope.SINGLE_COLLECTION):
                    self.drop_cb.configure(text="Drop existing collections before restore (--drop)")
                    self.drop_cb.grid()
                else:
                    self.drop_cb.grid_remove()
                    self.drop_var.set(False)
            if scope == MongoRestoreScope.SINGLE_COLLECTION:
                self.collection_frame.grid()
            else:
                self.collection_frame.grid_remove()
            if scope == MongoRestoreScope.ARCHIVE:
                self.gzip_cb.grid()
            else:
                self.gzip_cb.grid_remove()
            self.remote_binary.configure(state="normal" if server_on else "disabled")
        elif is_mssql:
            self.scope_label.grid_remove()
            self.scope_col.grid_remove()
            self.restore_scope.configure(state="disabled")
            self.remote_binary_frame.grid_remove()
            self.collection_frame.grid_remove()
            self.gzip_cb.grid_remove()
            self.drop_cb.grid_remove()
            self.drop_var.set(False)
            self.database.configure(state="normal")
            self.database_hint.configure(
                text="Select an existing target database, or type a new name under Restore as."
            )
            self.database_hint.pack(anchor="w", pady=(6, 0))
        else:
            self.scope_label.grid_remove()
            self.scope_col.grid_remove()
            self.restore_scope.configure(state="disabled")
            self.remote_binary_frame.grid_remove()
            self.collection_frame.grid_remove()
            self.gzip_cb.grid_remove()
            self.database.configure(state="normal")
            if self._wants_all_postgresql_databases():
                self.drop_cb.grid_remove()
                self.drop_var.set(False)
                self.database_hint.configure(
                    text=(
                        "Restores a pg_dumpall Plain SQL file into every database on this server. "
                        "Use a .sql cluster backup (not a single-database .dump)."
                    )
                )
            else:
                self.drop_cb.configure(text="Drop existing collections before restore (--drop)")
                self.drop_cb.grid()
                if self._pg_logical_all_databases_enabled():
                    self.database_hint.configure(
                        text=(
                            "Select one target database, or All databases to restore a "
                            "pg_dumpall (.sql) cluster backup."
                        )
                    )
                else:
                    self.database_hint.configure(
                        text="Select the target database from the list on this server."
                    )
            self.database_hint.pack(anchor="w", pady=(6, 0))

    def _selected_method_value(self) -> str:
        label = self.method.get()
        for method in BackupMethod:
            if restore_method_label(method) == label or method.value == label:
                return method.value
        return label

    def _build_request(self) -> RestoreRequest:
        source_type = self._restore_source_type()
        restore_target = self._restore_target_type()
        server_restore = (
            source_type == RestoreSourceType.CONNECTED_SERVER
            or (
                source_type == RestoreSourceType.OTHER_SERVER
                and restore_target == RestoreTargetType.LINUX_SERVER
            )
        )
        backup_path = ""
        remote_source: str | None = None
        external_host: str | None = None
        external_port = 22
        external_user: str | None = None
        external_password: str | None = None

        if source_type == RestoreSourceType.LOCAL:
            backup_path = self.local_source_entry.get().strip()
            if not backup_path:
                raise ValueError("Select or type a local backup file or folder path.")
        elif source_type == RestoreSourceType.CONNECTED_SERVER:
            if not self._ssh_available():
                raise ValueError(
                    "Linux Server restore requires SSH on the connection. Enable SSH in connection settings."
                )
            backup_path = self._resolve_server_path(self.connected_source_entry, self._connected_browser)
            remote_source = backup_path
            if not backup_path:
                raise ValueError("Select a backup file or folder on the Linux Server.")
        else:
            if not self._other_ssh_connected:
                raise ValueError(
                    "Connect to the Remote Linux Server first (click Connect & Browse)."
                )
            external_host = self.other_ssh_host.get().strip() or None
            external_user = self.other_ssh_user.get().strip() or None
            external_password = self.other_ssh_password.get().strip() or None
            try:
                external_port = int(self.other_ssh_port.get().strip() or "22")
            except ValueError as exc:
                raise ValueError("SSH port must be a number.") from exc
            if not external_host or not external_user:
                raise ValueError("Remote Linux Server restore requires SSH host and username.")
            backup_path = self._resolve_server_path(self.other_source_entry, self._other_browser)
            remote_source = backup_path
            if not backup_path:
                raise ValueError("Select a backup file or folder on the Remote Linux Server.")

        is_mssql = self._is_mssql_session()
        if is_mssql and source_type != RestoreSourceType.LOCAL:
            raise ValueError(
                "SQL Server native restore uses a .bak / .trn path on the SQL Server machine. "
                "Enter that path in the backup path field."
            )
        db_name = self._restore_database_name()
        wants_pg_all = self._wants_all_postgresql_databases()
        if is_mssql and not db_name:
            raise ValueError("Select or type the SQL Server database to restore into.")
        if is_mssql and not backup_path:
            raise ValueError("Enter the .bak or .trn path as the SQL Server machine sees it.")
        if (
            self._pg_logical_all_databases_enabled()
            and not wants_pg_all
            and not db_name
        ):
            raise ValueError("Select a PostgreSQL database, or All databases for a pg_dumpall restore.")
        if wants_pg_all:
            lowered = backup_path.lower().replace("\\", "/")
            if lowered.endswith((".dump", ".backup", ".tar")) or lowered.rstrip("/").endswith(".dir"):
                raise ValueError(
                    "All databases restore needs a plain SQL pg_dumpall file (.sql), "
                    "not a custom/tar/directory pg_dump backup."
                )
        scope = self._selected_scope() if self._is_mongodb_session() else None
        collection = self.collection.get().strip() or None
        if scope != MongoRestoreScope.SINGLE_COLLECTION:
            collection = None
        return RestoreRequest(
            profile=self.get_active_profile(),
            db_type=self._active_db_type(),
            backup_path=backup_path,
            database=(
                None
                if wants_pg_all or scope == MongoRestoreScope.ALL_DATABASES
                else db_name
            ),
            collection=collection,
            mongo_restore_scope=scope,
            pg_restore_all_databases=wants_pg_all,
            gzip_archive=self.gzip_var.get(),
            validate_backup=self.validate_var.get(),
            restore_source=source_type,
            restore_target=restore_target,
            use_remote_exec=False if is_mssql else server_restore,
            remote_binary_path=None if is_mssql else (self.remote_binary.get().strip() or None),
            remote_source_dir=None if is_mssql else remote_source,
            external_ssh_host=None if is_mssql else external_host,
            external_ssh_port=22 if is_mssql else external_port,
            external_ssh_username=None if is_mssql else external_user,
            external_ssh_password=None if is_mssql else external_password,
            drop_existing=False if is_mssql else self.drop_var.get(),
            mssql_replace=bool(self.mssql_replace_var.get()) if is_mssql else False,
            mssql_norecovery=bool(self.mssql_norecovery_var.get()) if is_mssql else False,
            mssql_stopat=(self.mssql_stopat_entry.get().strip() or None) if is_mssql else None,
        )

    def _update_command_preview(self) -> None:
        try:
            dest = self._selected_destination()
            if self._is_mssql_session() and not self.local_source_entry.get().strip():
                preview = "Enter the .bak or .trn path as the SQL Server machine sees it."
            elif dest == "Local Server" and not self.local_source_entry.get().strip():
                preview = "Select or type a Local Server backup file or folder path."
            elif dest == "Linux Server":
                if not self._ssh_available():
                    preview = "Enable SSH on the connection to restore from the Linux Server."
                elif not self._resolve_server_path(self.connected_source_entry, self._connected_browser):
                    preview = "Browse the Linux Server and select a backup file or folder."
                else:
                    request = self._build_request()
                    preview = describe_restore_command(request)
            elif dest == "Remote Linux Server":
                if not self.other_ssh_host.get().strip() or not self.other_ssh_user.get().strip():
                    preview = "Enter SSH host and username for the Remote Linux Server."
                elif not self._other_ssh_connected:
                    preview = "Click Connect & Browse to connect to the Remote Linux Server."
                elif not self._resolve_server_path(self.other_source_entry, self._other_browser):
                    preview = "Browse the Remote Linux Server and select a backup file or folder."
                else:
                    request = self._build_request()
                    preview = describe_restore_command(request)
            else:
                request = self._build_request()
                preview = describe_restore_command(request)
        except Exception as exc:
            preview = str(exc)

        if not hasattr(self, "command_preview"):
            return
        self.command_preview.configure(state="normal")
        self.command_preview.delete("1.0", "end")
        self.command_preview.insert("1.0", preview)
        self.command_preview.configure(state="disabled")

    def _update_progress(self, value: float, message: str) -> None:
        self.after(0, lambda: self.progress.set(value))
        self.after(0, lambda: self.status_label.configure(text=message))

    def _run_restore(self) -> None:
        def task():
            try:
                request = self._build_request()
                self.log(f"Starting restore from {request.backup_path}")
                result = self.service.restore(request, progress_callback=self._update_progress)
                self.after(
                    0,
                    lambda: self.results.insert("end", f"Restore completed: {result.message}\n"),
                )
                self.log("Restore completed")
            except Exception as exc:
                def show_error(err: Exception = exc) -> None:
                    self.results.insert("end", f"Error: {err}\n")
                    from desktop.ssh_host_trust import maybe_offer_host_key_trust

                    maybe_offer_host_key_trust(self, err)

                self.after(0, show_error)
                self.log(f"Restore failed: {exc}", "ERROR")

        threading.Thread(target=task, daemon=True).start()
