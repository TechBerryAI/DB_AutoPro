"""PostgreSQL administration patch page. SQL patches run only after review on a superuser primary."""

from __future__ import annotations

import threading
from tkinter import filedialog

import customtkinter as ctk

from backend.connectors.base import get_connector
from backend.models.schemas import DatabaseType
from backend.services.patch_service import PatchService
from backend.services.postgres_patch.admin_check import assess_administrator, format_report
from backend.services.postgres_patch.identity import DatabaseIdentityError, read_database_identity
from backend.services.postgres_patch.minor_upgrade import (
    format_upgrade_review,
    read_current_server,
    review_minor_upgrade,
    verify_upgraded_server,
)
from backend.services.postgres_patch.db_history import DatabaseHistoryError, read_history_identities
from backend.services.postgres_patch.sql_patch import (
    file_sha256,
    format_patch_review,
    inspect_sql_patch,
    validate_timeouts,
)
from backend.services.postgres_patch.workflow import (
    cancel_backend,
    format_history_lines,
    format_operator_review,
    run_reviewed_patch,
)
from desktop.design_system import card, primary_button, secondary_button
from desktop.overlay import alert, confirm
from desktop.postgres_patch_flow import execution_block_reason
from desktop.theme import ThemeManager, themed_scrollable_frame
from desktop.views.base_view import BaseView
from desktop.win_widgets import win_check, win_combo, win_entry, win_page_header


class PostgresPatchView(BaseView):
    """Administration checks, review, and SQL patch execution for a connected PostgreSQL server."""

    def __init__(self, master, theme: ThemeManager, log_callback=None, **kwargs) -> None:
        super().__init__(master, theme, log_callback, **kwargs)
        self.service = PatchService()
        self._report = None
        self._identity = None
        self._file_review = None
        self._review_shown = False
        self._suppress_option = False
        self._busy = False
        self._executing = False
        self._cancel_requested = False
        self._backend_pid = 0
        self._rollback_options: dict[str, object] = {}
        self._rollback_of = ""
        self._upgrade_server = None
        self._upgrade_review = None
        self._build()

    def refresh(self, *, force: bool = False) -> None:
        del force
        self._show_connection()
        self._show_history()
        self.log("PostgreSQL administration patch refreshed")

    def on_connection_changed(self) -> None:
        self._report = None
        self._identity = None
        self._rollback_of = ""
        self._upgrade_server = None
        self._upgrade_review = None
        if hasattr(self, "upgrade_box"):
            self._write(
                self.upgrade_box,
                "Check the current PostgreSQL server, then review the patch upgrade. "
                "A patch upgrade uses pg_basebackup and does not use pg_upgrade.",
            )
        self._clear_review()
        self._show_connection()
        self._show_history()
        self._sync_buttons()

    def _build(self) -> None:
        # Windows 10 PostgreSQL Patching — style only; workflow unchanged.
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
            subtitle=(
                "Review a PostgreSQL patch upgrade, or run administrator checks and a SQL patch. "
                "This page does not install packages or stop the server."
            ),
        ).pack(anchor="w", fill="x", pady=(0, 8))

        form_shell, form = card(scroll, self.theme, title="Connection Overview")
        form_shell.pack(fill="x", pady=(0, 8))
        form.grid_columnconfigure(1, weight=1)
        self._label(form, "Connection").grid(row=0, column=0, padx=(0, 8), pady=4, sticky="e")
        self.connection_label = ctk.CTkLabel(
            form,
            text="",
            font=self.theme.font(9),
            text_color=self.theme.c("text_primary"),
            anchor="w",
        )
        self.connection_label.grid(row=0, column=1, pady=4, sticky="ew")

        checks_shell, checks = card(scroll, self.theme, title="Administration Checks")
        checks_shell.pack(fill="x", pady=(0, 8))
        self.check_button = primary_button(
            checks,
            self.theme,
            text="Run Administration Checks",
            command=self._start_checks,
            width=180,
        )
        self.check_button.pack(anchor="w", pady=(0, 4))
        self.results = self._textbox(
            scroll, "Run administration checks after PostgreSQL is connected.", title="Check results"
        )

        upgrade_shell, upgrade = card(scroll, self.theme, title="Patch Upgrade")
        upgrade_shell.pack(fill="x", pady=(0, 8))
        upgrade.grid_columnconfigure(1, weight=1)
        self._label(upgrade, "Target version").grid(row=0, column=0, padx=(0, 8), pady=4, sticky="e")
        self.upgrade_version = win_entry(upgrade, self.theme, placeholder="16.14", width=160)
        self.upgrade_version.grid(row=0, column=1, pady=4, sticky="w")
        self._label(upgrade, "New data directory").grid(row=1, column=0, padx=(0, 8), pady=4, sticky="e")
        self.upgrade_directory = win_entry(
            upgrade, self.theme, placeholder="/data/postgresql/16.14", width=360
        )
        self.upgrade_directory.grid(row=1, column=1, pady=4, sticky="ew")
        self._label(upgrade, "Temporary test port").grid(row=2, column=0, padx=(0, 8), pady=4, sticky="e")
        self.upgrade_port = win_entry(upgrade, self.theme, placeholder="Leave blank to keep the current port", width=240)
        self.upgrade_port.grid(row=2, column=1, pady=4, sticky="w")
        self.upgrade_backup_var = ctk.BooleanVar(value=False)
        self.upgrade_compat_var = ctk.BooleanVar(value=False)
        self.upgrade_rollback_var = ctk.BooleanVar(value=False)
        self.upgrade_window_var = ctk.BooleanVar(value=False)
        win_check(
            upgrade,
            self.theme,
            text="A current backup exists",
            variable=self.upgrade_backup_var,
            command=self._sync_buttons,
        ).grid(row=3, column=0, columnspan=2, pady=(6, 2), sticky="w")
        win_check(
            upgrade,
            self.theme,
            text="Compatibility checks for this minor version are done",
            variable=self.upgrade_compat_var,
            command=self._sync_buttons,
        ).grid(row=4, column=0, columnspan=2, pady=2, sticky="w")
        win_check(
            upgrade,
            self.theme,
            text="Keep the old cluster until the new server is verified",
            variable=self.upgrade_rollback_var,
            command=self._sync_buttons,
        ).grid(row=5, column=0, columnspan=2, pady=2, sticky="w")
        win_check(
            upgrade,
            self.theme,
            text="The maintenance window is approved. Final cutover needs downtime.",
            variable=self.upgrade_window_var,
            command=self._sync_buttons,
        ).grid(row=6, column=0, columnspan=2, pady=(2, 6), sticky="w")
        upgrade_actions = self._transparent(upgrade)
        upgrade_actions.grid(row=7, column=0, columnspan=2, pady=(4, 2), sticky="w")
        self.upgrade_check_button = secondary_button(
            upgrade_actions, self.theme, text="Check Current Server", command=self._start_upgrade_check, width=160
        )
        self.upgrade_check_button.pack(side="left")
        self.upgrade_review_button = secondary_button(
            upgrade_actions, self.theme, text="Review Patch Upgrade", command=self._review_upgrade, width=160
        )
        self.upgrade_review_button.pack(side="left", padx=(8, 0))
        self.upgrade_verify_button = secondary_button(
            upgrade_actions, self.theme, text="Verify Upgraded Server", command=self._start_upgrade_verify, width=170
        )
        self.upgrade_verify_button.pack(side="left", padx=(8, 0))
        self.upgrade_box = self._textbox(
            scroll,
            "Check the current PostgreSQL server, then review the patch upgrade. "
            "A patch upgrade uses pg_basebackup and does not use pg_upgrade.",
            title="Patch upgrade review",
        )

        patch_shell, patch = card(scroll, self.theme, title="SQL Patch")
        patch_shell.pack(fill="x", pady=(0, 8))
        patch.grid_columnconfigure(1, weight=1)
        self._label(patch, "SQL file").grid(row=0, column=0, padx=(0, 8), pady=4, sticky="e")
        path_row = self._transparent(patch)
        path_row.grid(row=0, column=1, pady=4, sticky="ew")
        path_row.grid_columnconfigure(0, weight=1)
        self.sql_file = win_entry(
            path_row, self.theme, placeholder="Path to a .sql patch file", width=320
        )
        self.sql_file.grid(row=0, column=0, sticky="ew")
        self.sql_file.bind("<KeyRelease>", self._on_sql_path_changed)
        secondary_button(path_row, self.theme, text="Browse", command=self._browse, width=75).grid(
            row=0, column=1, padx=(8, 0)
        )
        self._label(patch, "Description").grid(row=1, column=0, padx=(0, 8), pady=4, sticky="e")
        self.description = win_entry(
            patch, self.theme, placeholder="Optional note for patch history", width=320
        )
        self.description.grid(row=1, column=1, pady=4, sticky="ew")
        self.description.bind("<KeyRelease>", self._on_description_changed)

        self._label(patch, "Rollback SQL file").grid(row=2, column=0, padx=(0, 8), pady=4, sticky="e")
        rb_row = self._transparent(patch)
        rb_row.grid(row=2, column=1, pady=4, sticky="ew")
        rb_row.grid_columnconfigure(0, weight=1)
        self.rollback_file = win_entry(
            rb_row, self.theme, placeholder="Optional rollback .sql for this patch", width=320
        )
        self.rollback_file.grid(row=0, column=0, sticky="ew")
        self.rollback_file.bind("<KeyRelease>", self._on_description_changed)
        secondary_button(rb_row, self.theme, text="Browse", command=self._browse_rollback, width=75).grid(
            row=0, column=1, padx=(8, 0)
        )

        self._label(patch, "Lock timeout (seconds)").grid(row=3, column=0, padx=(0, 8), pady=4, sticky="e")
        self.lock_timeout = win_entry(patch, self.theme, placeholder="5", width=80)
        self.lock_timeout.insert(0, "5")
        self.lock_timeout.grid(row=3, column=1, pady=4, sticky="w")
        self._label(patch, "Statement timeout (minutes)").grid(row=4, column=0, padx=(0, 8), pady=4, sticky="e")
        self.statement_timeout = win_entry(patch, self.theme, placeholder="15", width=80)
        self.statement_timeout.insert(0, "15")
        self.statement_timeout.grid(row=4, column=1, pady=4, sticky="w")

        self.db_history_var = ctk.BooleanVar(value=True)
        self.db_history_box = win_check(
            patch,
            self.theme,
            text="Record patch history in the target database",
            variable=self.db_history_var,
        )
        self.db_history_box.grid(row=5, column=0, columnspan=2, pady=(4, 2), sticky="w")

        action_row = self._transparent(patch)
        action_row.grid(row=6, column=0, columnspan=2, pady=(8, 4), sticky="w")
        self.validate_button = secondary_button(
            action_row, self.theme, text="Validate SQL File", command=self._start_validate, width=130
        )
        self.validate_button.pack(side="left")
        self.view_script_button = secondary_button(
            action_row, self.theme, text="View Full Script", command=self._view_full_script, width=130
        )
        self.view_script_button.pack(side="left", padx=(8, 0))

        self.repeat_var = ctk.BooleanVar(value=False)
        self.repeat_box = win_check(
            patch,
            self.theme,
            text="Run this completed patch again",
            variable=self.repeat_var,
            command=self._on_execution_option,
        )
        self.repeat_box.grid(row=7, column=0, columnspan=2, pady=(4, 2), sticky="w")
        self.nontx_var = ctk.BooleanVar(value=False)
        self.nontx_box = win_check(
            patch,
            self.theme,
            text="This script cannot be rolled back automatically. Run it anyway.",
            variable=self.nontx_var,
            command=self._on_execution_option,
        )
        self.nontx_box.grid(row=8, column=0, columnspan=2, pady=2, sticky="w")
        self.reconcile_var = ctk.BooleanVar(value=False)
        self.reconcile_box = win_check(
            patch,
            self.theme,
            text="I reconciled the interrupted run. Do not start it automatically.",
            variable=self.reconcile_var,
            command=self._on_execution_option,
        )
        self.reconcile_box.grid(row=9, column=0, columnspan=2, pady=(2, 4), sticky="w")

        self._label(patch, "Run rollback").grid(row=10, column=0, padx=(0, 8), pady=4, sticky="e")
        self.rollback_pick = ctk.StringVar(value="(none)")
        self.rollback_menu = win_combo(
            patch,
            self.theme,
            values=["(none)"],
            variable=self.rollback_pick,
            command=self._on_rollback_pick,
            width=320,
        )
        self.rollback_menu.grid(row=10, column=1, pady=4, sticky="w")

        self.patch_preview = self._textbox(
            scroll,
            "Validate a SQL file to see its name, checksum, and preview.",
            title="Patch Preview",
        )

        review_shell, review = card(scroll, self.theme, title="Review")
        review_shell.pack(fill="x", pady=(0, 8))
        self.review_button = secondary_button(
            review, self.theme, text="Open Review", command=self._open_review, width=100
        )
        self.review_button.pack(anchor="w", pady=(0, 6))
        self.confirm_var = ctk.BooleanVar(value=False)
        self.confirm_box = win_check(
            review,
            self.theme,
            text=(
                "I am the signed-in operator and I confirm this SQL patch. "
                "A separate approver is not recorded."
            ),
            variable=self.confirm_var,
            command=self._sync_buttons,
        )
        self.confirm_box.pack(anchor="w", pady=(0, 4))
        self.review_box = self._textbox(
            scroll, "Open the review after the SQL file is valid.", title="Review details"
        )

        execution_shell, execution = card(scroll, self.theme, title="Execution and Verification")
        execution_shell.pack(fill="x", pady=(0, 8))
        exec_row = self._transparent(execution)
        exec_row.pack(anchor="w", pady=(0, 6))
        self.execute_button = primary_button(
            exec_row, self.theme, text="Execute Patch", command=self._start_execute, width=110
        )
        self.execute_button.pack(side="left")
        self.cancel_button = secondary_button(
            exec_row, self.theme, text="Cancel Patch", command=self._cancel_patch, width=110
        )
        self.cancel_button.pack(side="left", padx=(8, 0))
        self.cancel_button.configure(state="disabled")
        self.reason_label = ctk.CTkLabel(
            execution,
            text="",
            justify="left",
            anchor="w",
            font=self.theme.font(9),
            text_color=self.theme.c("text_secondary"),
            wraplength=560,
        )
        self.reason_label.pack(fill="x", pady=(0, 4))
        self.execution_box = self._textbox(
            scroll,
            "Execution status and verification status appear here.",
            title="Execution Status",
        )

        history_shell, history_body = card(scroll, self.theme, title="Patch History")
        history_shell.pack(fill="x", pady=(0, 8))
        secondary_button(
            history_body, self.theme, text="Refresh History", command=self._show_history, width=120
        ).pack(anchor="w", pady=(0, 6))
        self.history_box = self._textbox(
            history_body,
            "Recorded PostgreSQL administration patches appear here.",
            pack_in_card=True,
        )
        self._show_connection()
        self._show_history()
        self._sync_buttons()

    def _transparent(self, parent) -> ctk.CTkFrame:
        return ctk.CTkFrame(parent, fg_color=self.theme.c("bg_dialog"), corner_radius=0)

    def _label(self, parent, text: str) -> ctk.CTkLabel:
        return ctk.CTkLabel(
            parent,
            text=text if text.endswith(":") else f"{text}:",
            font=self.theme.font(9),
            text_color=self.theme.c("text_primary"),
            width=180,
            anchor="e",
        )

    def _textbox(
        self,
        parent,
        placeholder: str,
        *,
        title: str | None = None,
        pack_in_card: bool = False,
    ) -> ctk.CTkTextbox:
        host = parent
        if title and not pack_in_card:
            shell, body = card(parent, self.theme, title=title)
            shell.pack(fill="x", pady=(0, 8))
            host = body
        box = ctk.CTkTextbox(
            host,
            height=140,
            activate_scrollbars=True,
            corner_radius=0,
            border_width=1,
            border_color=self.theme.c("border_entry"),
            fg_color=self.theme.c("surface"),
            text_color=self.theme.c("text_primary"),
            font=self.theme.font(9, mono=True),
        )
        box.pack(fill="x", pady=(0, 0 if pack_in_card else 0))
        box.insert("end", placeholder)
        box.configure(state="disabled")
        return box

    def _write(self, box: ctk.CTkTextbox, text: str) -> None:
        box.configure(state="normal")
        box.delete("1.0", "end")
        box.insert("end", text)
        box.configure(state="disabled")

    def _show_connection(self) -> None:
        if not hasattr(self, "connection_label"):
            return
        text = self.connection.summary if self.connection else "PostgreSQL is not connected"
        self.connection_label.configure(text=text)

    def _start_upgrade_check(self) -> None:
        if self._busy or not _postgres_connected(self.connection):
            return
        self._busy = True
        self._upgrade_review = None
        self._sync_buttons()

        def task() -> None:
            current = read_current_server(_live_query)
            self.after(0, lambda: self._finish_upgrade_check(current))

        threading.Thread(target=task, daemon=True).start()

    def _finish_upgrade_check(self, current) -> None:
        self._busy = False
        self._upgrade_server = current
        if current.error:
            text = current.error
        else:
            recovery = "yes" if current.in_recovery else "no"
            text = (
                "Current PostgreSQL server\n"
                f"Version: {current.version.label() if current.version else current.version_text}\n"
                f"Data directory: {current.data_directory}\n"
                f"Port: {current.port}\n"
                f"In recovery: {recovery}"
            )
        self._write(self.upgrade_box, text)
        self._sync_buttons()
        self.log("PostgreSQL patch upgrade server check finished")

    def _review_upgrade(self) -> None:
        if self._busy or self._upgrade_server is None:
            return
        review = review_minor_upgrade(
            self._upgrade_server,
            target_version=self.upgrade_version.get(),
            new_data_directory=self.upgrade_directory.get(),
            test_port=self.upgrade_port.get(),
            backup_confirmed=bool(self.upgrade_backup_var.get()),
            compatibility_confirmed=bool(self.upgrade_compat_var.get()),
            rollback_confirmed=bool(self.upgrade_rollback_var.get()),
            maintenance_confirmed=bool(self.upgrade_window_var.get()),
        )
        self._upgrade_review = review
        self._write(self.upgrade_box, format_upgrade_review(review))
        self._sync_buttons()
        self.log("PostgreSQL patch upgrade reviewed")

    def _start_upgrade_verify(self) -> None:
        review = self._upgrade_review
        if self._busy or review is None or not review.ready:
            return
        target = self.upgrade_version.get().strip()
        directory = self.upgrade_directory.get().strip()
        port_text = self.upgrade_port.get().strip()
        port = int(port_text) if port_text else (self._upgrade_server.port if self._upgrade_server else 0)
        self._busy = True
        self._sync_buttons()

        def task() -> None:
            text = verify_upgraded_server(
                _live_query,
                target_version=target,
                data_directory=directory,
                port=port,
            )
            self.after(0, lambda: self._finish_upgrade_verify(text))

        threading.Thread(target=task, daemon=True).start()

    def _finish_upgrade_verify(self, text: str) -> None:
        self._busy = False
        self._write(self.upgrade_box, text)
        self._sync_buttons()
        self.log("PostgreSQL patch upgrade verification finished")

    def _operator(self) -> str:
        if self.owner_username:
            return self.owner_username
        if self.connection and self.connection.username:
            return self.connection.username
        return ""

    def _clear_review(self) -> None:
        self._file_review = None
        self._review_shown = False
        if hasattr(self, "confirm_var"):
            self.confirm_var.set(False)

    def _on_sql_path_changed(self, _event=None) -> None:
        """SQL path typed or browsed — drop any pending rollback link."""
        self._rollback_of = ""
        self._reset_patch_form_state()

    def _on_description_changed(self, _event=None) -> None:
        """Description / optional rollback-file edits keep self._rollback_of."""
        self._reset_patch_form_state()

    def _on_sql_changed(self, _event=None) -> None:
        """Backward-compatible alias used by rollback pick (clears path state first)."""
        self._on_sql_path_changed()

    def _reset_patch_form_state(self) -> None:
        self._suppress_option = True
        if hasattr(self, "repeat_var"):
            self.repeat_var.set(False)
            self.nontx_var.set(False)
            self.reconcile_var.set(False)
        self._suppress_option = False
        self._clear_review()
        self._sync_buttons()

    def _on_execution_option(self) -> None:
        if self._suppress_option or self._busy or not (self._report and self._report.ready_to_patch):
            return
        if not self.sql_file.get().strip():
            return
        self._start_validate()

    def _sync_buttons(self) -> None:
        if not hasattr(self, "check_button"):
            return
        connected = _postgres_connected(self.connection)
        checks_ready = bool(self._report and self._report.ready_to_patch)
        file_validated = bool(self._file_review and self._file_review.valid)
        duplicate = bool(self._file_review and self._file_review.duplicate_of and not self._file_review.allow_repeat)
        non_tx = bool(
            self._file_review and self._file_review.needs_non_transactional and not self._file_review.allow_non_transactional
        )
        interrupted = bool(self._file_review and self._file_review.interrupted and not self._file_review.reconcile_interrupted)
        path = self.sql_file.get().strip() if hasattr(self, "sql_file") else ""
        reason = execution_block_reason(
            connected=connected,
            checks_ready=checks_ready,
            file_validated=file_validated,
            duplicate=duplicate,
            non_transactional_unconfirmed=non_tx,
            interrupted_unreconciled=interrupted,
            review_shown=self._review_shown,
            confirmed=bool(self.confirm_var.get()) if hasattr(self, "confirm_var") else False,
            operator_known=bool(self._operator()),
            busy=self._busy,
        )
        self.check_button.configure(state="disabled" if self._busy or not connected else "normal")
        if hasattr(self, "upgrade_check_button"):
            upgrade_state = "disabled" if self._busy or not connected else "normal"
            self.upgrade_check_button.configure(state=upgrade_state)
            self.upgrade_review_button.configure(
                state="normal" if connected and self._upgrade_server and not self._busy else "disabled"
            )
            self.upgrade_verify_button.configure(
                state="normal" if connected and self._upgrade_review and self._upgrade_review.ready and not self._busy else "disabled"
            )
        self.validate_button.configure(
            state="normal" if connected and checks_ready and path and not self._busy else "disabled"
        )
        if hasattr(self, "view_script_button"):
            self.view_script_button.configure(
                state="normal" if file_validated and not self._busy else "disabled"
            )
        self.review_button.configure(state="normal" if file_validated and not duplicate and not self._busy else "disabled")
        self.confirm_box.configure(state="normal" if self._review_shown and not self._busy else "disabled")
        if hasattr(self, "repeat_box"):
            self.repeat_box.configure(
                state="normal" if self._file_review and self._file_review.duplicate_of and not self._busy else "disabled"
            )
            self.nontx_box.configure(
                state="normal"
                if self._file_review and self._file_review.needs_non_transactional and not self._busy
                else "disabled"
            )
            self.reconcile_box.configure(
                state="normal" if self._file_review and self._file_review.interrupted and not self._busy else "disabled"
            )
        self.execute_button.configure(state="normal" if reason is None else "disabled")
        if hasattr(self, "cancel_button"):
            self.cancel_button.configure(
                state="normal" if self._executing and self._backend_pid and not self._cancel_requested else "disabled"
            )
        self.reason_label.configure(text=reason or "Execution is available for this reviewed patch.")
        self._refresh_rollback_menu()

    def _read_timeouts(self) -> tuple[int, int] | None:
        try:
            lock = int(self.lock_timeout.get().strip())
            stmt = int(self.statement_timeout.get().strip())
        except (TypeError, ValueError, AttributeError):
            alert(
                self.winfo_toplevel(),
                self.theme,
                title="Invalid timeouts",
                message="Lock timeout and statement timeout must be whole numbers.",
            )
            return None
        error = validate_timeouts(lock, stmt)
        if error:
            alert(self.winfo_toplevel(), self.theme, title="Invalid timeouts", message=error)
            return None
        return lock, stmt

    def _browse(self) -> None:
        path = filedialog.askopenfilename(filetypes=[("SQL files", "*.sql"), ("All", "*.*")])
        if path:
            self.sql_file.delete(0, "end")
            self.sql_file.insert(0, path)
            self._on_sql_path_changed()

    def _browse_rollback(self) -> None:
        path = filedialog.askopenfilename(filetypes=[("SQL files", "*.sql"), ("All", "*.*")])
        if path:
            self.rollback_file.delete(0, "end")
            self.rollback_file.insert(0, path)
            self._on_description_changed()

    def _start_checks(self) -> None:
        if self._busy or not _postgres_connected(self.connection):
            return
        self._busy = True
        self._clear_review()
        self._sync_buttons()
        self._write(self.results, "Running administration checks...")

        def task() -> None:
            identity = None
            try:
                report = assess_administrator(_live_query, backup_count=_local_backup_count())
                text = format_report(report)
                try:
                    identity = read_database_identity(_live_query)
                    text = f"{text}\n{identity.summary()}"
                except DatabaseIdentityError as exc:
                    identity = None
                    text = f"{text}\n{exc}"
            except Exception as exc:
                report = None
                text = f"Administration checks failed: {exc}"
            self.after(0, lambda: self._finish_checks(report, identity, text))

        threading.Thread(target=task, daemon=True).start()

    def _finish_checks(self, report, identity, text: str) -> None:
        self._report = report
        self._identity = identity
        self._busy = False
        self._write(self.results, text)
        self._sync_buttons()
        self.log("PostgreSQL administration checks finished")

    def _start_validate(self, rollback_of: str = "") -> None:
        if self._busy or not (self._report and self._report.ready_to_patch and self._identity):
            return
        timeouts = self._read_timeouts()
        if timeouts is None:
            return
        lock_timeout, statement_timeout = timeouts
        path = self.sql_file.get().strip()
        description = self.description.get().strip()
        effective_rollback_of = (rollback_of or self._rollback_of or "").strip()
        # When validating a rollback script itself, do not attach another nested rollback file.
        rollback_path = ""
        if not effective_rollback_of and hasattr(self, "rollback_file"):
            rollback_path = self.rollback_file.get().strip()
        record_db = bool(self.db_history_var.get()) if hasattr(self, "db_history_var") else True
        identity = self._identity
        endpoint = self.connection.endpoint_label if self.connection else ""
        profile = self.get_active_profile()
        allow_repeat = bool(self.repeat_var.get())
        allow_non_transactional = bool(self.nontx_var.get())
        reconcile_interrupted = bool(self.reconcile_var.get())
        self._busy = True
        self._clear_review()
        self._sync_buttons()

        def task() -> None:
            completed = set(self.service.completed_patch_identities())
            running = set(self.service.running_patch_identities())
            db_error = ""
            if record_db:
                try:
                    connector = get_connector(DatabaseType.POSTGRESQL, profile)
                    connection = connector.open_connection()
                    try:
                        # Read-only: does not CREATE SCHEMA/TABLE.
                        db_ids = read_history_identities(connection)
                        completed |= db_ids.completed
                        running |= db_ids.running
                    finally:
                        connection.close()
                except (DatabaseHistoryError, Exception) as exc:
                    db_error = str(exc) or "Could not read target-database patch history."
            if db_error:
                from backend.services.postgres_patch.sql_patch import PatchFileReview

                review = PatchFileReview(valid=False, message=db_error)
                self.after(0, lambda: self._finish_validate(review))
                return
            review = inspect_sql_patch(
                path,
                description=description,
                target_database=identity.database_name,
                system_identifier=identity.system_identifier,
                database_oid=identity.database_oid,
                configured_endpoint=endpoint,
                completed_identities=completed,
                running_identities=running,
                legacy_running=self.service.legacy_running_patches(),
                allow_repeat=allow_repeat,
                allow_non_transactional=allow_non_transactional,
                reconcile_interrupted=reconcile_interrupted,
                lock_timeout_seconds=lock_timeout,
                statement_timeout_minutes=statement_timeout,
                record_history_in_database=record_db,
                rollback_path=rollback_path,
                rollback_of=effective_rollback_of,
            )
            self.after(0, lambda: self._finish_validate(review))

        threading.Thread(target=task, daemon=True).start()

    def _finish_validate(self, review) -> None:
        self._file_review = review
        self._busy = False
        self._write(self.patch_preview, format_patch_review(review))
        self._sync_buttons()

    def _open_review(self) -> None:
        if not (self._report and self._file_review and self._file_review.valid):
            return
        self._review_shown = True
        self.confirm_var.set(False)
        self._write(self.review_box, format_operator_review(self._report, self._file_review))
        self._sync_buttons()

    def _start_execute(self) -> None:
        if self._busy or execution_block_reason(
            connected=_postgres_connected(self.connection),
            checks_ready=bool(self._report and self._report.ready_to_patch),
            file_validated=bool(self._file_review and self._file_review.valid),
            duplicate=bool(self._file_review and self._file_review.duplicate_of and not self._file_review.allow_repeat),
            non_transactional_unconfirmed=bool(
                self._file_review
                and self._file_review.needs_non_transactional
                and not self._file_review.allow_non_transactional
            ),
            interrupted_unreconciled=bool(
                self._file_review and self._file_review.interrupted and not self._file_review.reconcile_interrupted
            ),
            review_shown=self._review_shown,
            confirmed=bool(self.confirm_var.get()),
            operator_known=bool(self._operator()),
            busy=False,
        ):
            return
        self._busy = True
        self._executing = True
        self._cancel_requested = False
        self._backend_pid = 0
        self._sync_buttons()
        self._write(self.execution_box, "Starting the SQL patch.")
        report = self._report
        review = self._file_review
        operator = self._operator()
        target_host = self.connection.endpoint_label if self.connection else ""
        profile = self.get_active_profile()

        def on_progress(index: int, total: int) -> None:
            self.after(
                0,
                lambda index=index, total=total: self._write(
                    self.execution_box, f"Running statement {index} of {total}."
                ),
            )

        def on_pid(pid: int) -> None:
            self.after(0, lambda: self._set_backend_pid(pid))

        def task() -> None:
            result = run_reviewed_patch(
                report=report,
                review=review,
                confirmed=True,
                operator=operator,
                service=self.service,
                target_host=target_host,
                verify_query=_live_query,
                profile=profile,
                on_progress=on_progress,
                on_backend_pid=on_pid,
                cancel_requested=lambda: self._cancel_requested,
            )
            self.after(0, lambda: self._finish_execute(result.summary))

        threading.Thread(target=task, daemon=True).start()

    def _set_backend_pid(self, pid: int) -> None:
        self._backend_pid = int(pid or 0)
        self._sync_buttons()

    def _cancel_patch(self) -> None:
        if not self._executing or not self._backend_pid or self._cancel_requested:
            return

        def do_cancel() -> None:
            self._cancel_requested = True
            pid = self._backend_pid
            profile = self.get_active_profile()
            self._write(self.execution_box, f"Cancelling backend {pid}…")
            self._sync_buttons()

            def task() -> None:
                try:
                    ok = cancel_backend(profile, pid)
                    message = (
                        f"Cancel signal sent to backend {pid}."
                        if ok
                        else f"Cancel signal to backend {pid} was not accepted."
                    )
                except Exception as exc:
                    message = f"Cancel failed: {exc}"
                self.after(0, lambda: self._write(self.execution_box, message))

            threading.Thread(target=task, daemon=True).start()

        confirm(
            self.winfo_toplevel(),
            self.theme,
            title="Cancel Patch",
            message="Cancel the running patch? Transactional work will roll back if still open.",
            on_confirm=do_cancel,
        )

    def _finish_execute(self, text: str) -> None:
        self._busy = False
        self._executing = False
        self._backend_pid = 0
        self._cancel_requested = False
        self._review_shown = False
        if hasattr(self, "confirm_var"):
            self.confirm_var.set(False)
        self._write(self.execution_box, text)
        self._show_history()
        self._sync_buttons()
        self.log("PostgreSQL SQL patch finished")

    def _view_full_script(self) -> None:
        review = self._file_review
        if not review or not review.valid:
            return
        window = ctk.CTkToplevel(self)
        window.title(f"Full script — {review.name}")
        window.geometry("780x560")
        window.configure(fg_color=self.theme.c("bg_dialog"))
        body = ctk.CTkFrame(window, fg_color=self.theme.c("bg_dialog"), corner_radius=0)
        body.pack(fill="both", expand=True, padx=12, pady=12)
        ctk.CTkLabel(
            body,
            text=(
                f"{review.statement_count} statements: "
                f"{review.transactional_count} transactional, "
                f"{review.non_transactional_count} non-transactional"
            ),
            font=self.theme.font(9),
            text_color=self.theme.c("text_primary"),
            anchor="w",
        ).pack(fill="x", pady=(0, 8))
        script = ctk.CTkTextbox(
            body,
            height=280,
            corner_radius=0,
            border_width=1,
            border_color=self.theme.c("border_entry"),
            fg_color="#FFFFFF",
            text_color=self.theme.c("text_primary"),
            font=self.theme.font(9, mono=True),
        )
        script.pack(fill="both", expand=True)
        from backend.services.mysql_patch.redaction import redact_text

        redacted = redact_text(review.script_text or "") or ""
        numbered = "\n".join(f"{i:>4}| {line}" for i, line in enumerate(redacted.splitlines(), start=1))
        script.insert("1.0", numbered)
        script.configure(state="disabled")
        table = ctk.CTkTextbox(
            body,
            height=140,
            corner_radius=0,
            border_width=1,
            border_color=self.theme.c("border_entry"),
            fg_color="#FFFFFF",
            text_color=self.theme.c("text_primary"),
            font=self.theme.font(9, mono=True),
        )
        table.pack(fill="x", pady=(8, 0))
        rows = ["#\tline\ttype\tpreview"]
        for item in review.statements:
            rows.append(f"{item.index}\t{item.start_line}\t{item.effect}\t{item.preview}")
        table.insert("1.0", "\n".join(rows))
        table.configure(state="disabled")

    def _refresh_rollback_menu(self) -> None:
        if not hasattr(self, "rollback_menu"):
            return
        database = ""
        if self._report and self._report.database_name:
            database = self._report.database_name
        elif self.connection and self.connection.database:
            database = self.connection.database
        entries = self.service.patches_with_rollback(database) if database else []
        labels = ["(none)"]
        self._rollback_options = {"(none)": None}
        for entry in entries:
            label = f"{entry.patch_name or entry.sql_file} ({entry.patch_id[:8]})"
            labels.append(label)
            self._rollback_options[label] = entry
        current = self.rollback_pick.get() if hasattr(self, "rollback_pick") else "(none)"
        self.rollback_menu.configure(values=labels)
        if current not in labels:
            self.rollback_pick.set("(none)")

    def _on_rollback_pick(self, choice: str) -> None:
        entry = self._rollback_options.get(choice)
        if entry is None:
            return
        path = (entry.rollback_file or "").strip()
        expected = (entry.rollback_checksum or "").strip().lower()
        if not path:
            alert(self.winfo_toplevel(), self.theme, title="Rollback unavailable", message="No rollback file is stored.")
            return
        try:
            current = file_sha256(path).lower()
        except OSError as exc:
            alert(
                self.winfo_toplevel(),
                self.theme,
                title="Rollback file missing",
                message=f"Could not read rollback file: {exc}",
            )
            return
        if current != expected:
            alert(
                self.winfo_toplevel(),
                self.theme,
                title="Rollback checksum changed",
                message="The rollback file no longer matches the stored checksum. It was not loaded.",
            )
            return
        self.sql_file.delete(0, "end")
        self.sql_file.insert(0, path)
        self.rollback_file.delete(0, "end")
        self.description.delete(0, "end")
        self.description.insert(0, f"Rollback of {entry.patch_name or entry.patch_id}")
        # Clears form state (and temporarily clears _rollback_of); restore the link after.
        self._on_sql_path_changed()
        self._rollback_of = entry.patch_id
        # Checkbox re-validate / Validate SQL File reuse self._rollback_of.
        self._start_validate()

    def _show_history(self) -> None:
        if not hasattr(self, "history_box"):
            return
        database = ""
        if self._report and self._report.database_name:
            database = self._report.database_name.lower()
        elif self.connection and self.connection.database:
            database = self.connection.database.lower()
        entries = [
            entry
            for entry in self.service.get_history()
            if database and (entry.target_database or "").lower() == database
        ]
        self._write(self.history_box, format_history_lines(entries))
        self._refresh_rollback_menu()


def _postgres_connected(connection) -> bool:
    if connection is None:
        return False
    db_type = getattr(connection, "db_type", None)
    value = getattr(db_type, "value", db_type)
    return str(value or "").strip().lower() == "postgresql"


def _live_query(sql: str) -> list[dict]:
    connector = get_connector(DatabaseType.POSTGRESQL, "default")
    return connector.execute_query(sql)


def _local_backup_count() -> int:
    """Count local backup names without reading file contents. -1 means the catalog could not be read."""
    try:
        from backend.services.backup_service import BackupService

        directory = BackupService().output_dir
        if not directory.exists():
            return 0
        return sum(1 for item in directory.iterdir() if not item.name.startswith("."))
    except Exception:
        return -1
