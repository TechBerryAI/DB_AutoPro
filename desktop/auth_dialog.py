"""Employee login and registration shown before the main application."""

from __future__ import annotations

import customtkinter as ctk

from desktop.constants import APP_NAME
from desktop.design_system import card, primary_button
from desktop.employee_store import EmployeeSession, authenticate_employee, register_employee
from desktop.theme import (
    ThemeManager,
    clear_last_password,
    load_last_password,
    load_last_username,
    load_remember_password,
    save_last_credentials,
    save_last_username,
)
from desktop.win_widgets import win_button, win_check, win_entry, win_page_header
from desktop.window_icon import is_tk_shutdown_noise, prepare_ctk_shutdown, schedule_window_icon

BODY_PAD_X = 16
BODY_PAD_Y = 12
FORM_WIDTH = 360
_MODE_SIZES = {
    "login": (440, 480),
    "register": (440, 620),
    "success": (440, 360),
}


class AuthDialog(ctk.CTk):
    """Login and registration gate before the main application."""

    def __init__(self) -> None:
        super().__init__()
        self.session: EmployeeSession | None = None
        self._mode = "login"
        self._prefill_username = ""
        # Sign-in gate always uses Windows 10 light chrome (not saved dark prefs).
        self.theme = ThemeManager("light")
        self._remember_var = ctk.BooleanVar(value=True)

        self.title(f"{APP_NAME} — Sign in")
        self.configure(fg_color=self.theme.c("bg_dialog"))
        self.resizable(False, False)
        self.protocol("WM_DELETE_WINDOW", self._on_close)
        schedule_window_icon(self)

        self._build_shell()
        self._show_login()
        self.after(20, self._fit_window)

    def _fit_window(self) -> None:
        if not self.winfo_exists():
            return
        screen_w = self.winfo_screenwidth()
        screen_h = self.winfo_screenheight()
        width, height = _MODE_SIZES.get(self._mode, (440, 480))
        width = min(width, screen_w - 40)
        height = min(height, screen_h - 60)
        x = max(0, (screen_w - width) // 2)
        y = max(0, (screen_h - height) // 2)
        self.geometry(f"{width}x{height}+{x}+{y}")
        self.update_idletasks()

    def _build_shell(self) -> None:
        self.grid_columnconfigure(0, weight=1)
        self.grid_rowconfigure(0, weight=1)

        outer = ctk.CTkFrame(self, fg_color=self.theme.c("bg_dialog"), corner_radius=0)
        outer.grid(row=0, column=0, sticky="nsew")
        outer.grid_columnconfigure(0, weight=1)
        outer.grid_rowconfigure(0, weight=1)

        shell, body = card(outer, self.theme, title="Account")
        shell.grid(row=0, column=0, padx=20, pady=20, sticky="nsew")
        body.grid_columnconfigure(0, weight=1)

        self.form_frame = ctk.CTkFrame(body, fg_color=self.theme.c("bg_dialog"), corner_radius=0)
        self.form_frame.pack(fill="both", expand=True)

        self.status_label = ctk.CTkLabel(
            body,
            text="",
            font=self.theme.font(9),
            text_color=self.theme.c("text_secondary"),
            wraplength=FORM_WIDTH,
            justify="left",
            anchor="w",
        )
        self.status_label.pack(fill="x", pady=(8, 0))

    def _clear_form(self) -> None:
        for child in list(self.form_frame.winfo_children()):
            try:
                child.destroy()
            except Exception:
                pass

    def _brand_mark(self) -> None:
        ctk.CTkLabel(
            self.form_frame,
            text="DB Automation Pro",
            font=self.theme.font(9, weight="bold"),
            text_color=self.theme.c("text_secondary"),
            anchor="w",
        ).pack(fill="x", pady=(0, 8))

    def _header(self, title: str, subtitle: str) -> None:
        win_page_header(self.form_frame, self.theme, title, subtitle=subtitle).pack(
            anchor="w", fill="x", pady=(0, 12)
        )

    def _field_label(self, text: str) -> None:
        ctk.CTkLabel(
            self.form_frame,
            text=text,
            font=self.theme.font(9),
            text_color=self.theme.c("text_primary"),
            anchor="w",
        ).pack(fill="x", pady=(8, 2))

    def _entry(self, *, placeholder: str, show: str | None = None) -> ctk.CTkEntry:
        entry = win_entry(
            self.form_frame,
            self.theme,
            placeholder=placeholder,
            width=FORM_WIDTH,
            show=show,
        )
        entry.pack(fill="x")
        return entry

    def _labeled_entry(self, label: str, *, placeholder: str) -> ctk.CTkEntry:
        self._field_label(label)
        return self._entry(placeholder=placeholder)

    def _labeled_password_entry(
        self, label: str, *, placeholder: str
    ) -> tuple[ctk.CTkEntry, ctk.CTkButton]:
        self._field_label(label)

        row = ctk.CTkFrame(self.form_frame, fg_color=self.theme.c("bg_dialog"), corner_radius=0)
        row.pack(fill="x")

        entry = win_entry(
            row,
            self.theme,
            placeholder=placeholder,
            width=FORM_WIDTH - 90,
            show="*",
        )
        entry.pack(side="left", fill="x", expand=True)

        toggle = win_button(
            row,
            self.theme,
            text="Show",
            width=75,
            command=lambda: self._toggle_password_visibility(entry, toggle),
        )
        toggle.pack(side="left", padx=(8, 0))
        return entry, toggle

    def _toggle_password_visibility(self, entry: ctk.CTkEntry, button: ctk.CTkButton) -> None:
        visible = entry.cget("show") == ""
        entry.configure(show="" if not visible else "*")
        button.configure(text="Hide" if not visible else "Show")

    def _set_status(self, message: str, level: str = "info") -> None:
        colors = {
            "info": self.theme.c("text_secondary"),
            "error": self.theme.c("error"),
            "success": self.theme.c("success"),
            "warning": self.theme.c("warning"),
        }
        self.status_label.configure(
            text=message,
            text_color=colors.get(level, self.theme.c("text_secondary")),
        )

    def _link_button(self, text: str, command) -> ctk.CTkButton:
        btn = ctk.CTkButton(
            self.form_frame,
            text=text,
            command=command,
            height=23,
            corner_radius=0,
            fg_color="transparent",
            hover_color=self.theme.c("primary_muted"),
            text_color=self.theme.c("text_link"),
            font=self.theme.font(9),
            anchor="w",
        )
        return btn

    def _add_back_row(self) -> None:
        self._link_button("←  Back to sign in", self._show_login).pack(fill="x", pady=(0, 8))

    def _show_login(self, *, prefill_username: str | None = None) -> None:
        self._mode = "login"
        self.title(f"{APP_NAME} — Sign in")
        self._clear_form()
        self._set_status("")

        self._brand_mark()
        self._header("Sign in", "Use your employee account to open the operations console.")

        self.login_user = self._labeled_entry("Username", placeholder="Username")
        self.login_pass, login_pass_toggle = self._labeled_password_entry(
            "Password", placeholder="Password"
        )

        username = (prefill_username or self._prefill_username or load_last_username()).strip()
        if username:
            self.login_user.insert(0, username)
            self._prefill_username = ""

        saved_password = load_last_password()
        last_user = load_last_username().strip()
        if saved_password and username and last_user.lower() == username.lower():
            self.login_pass.delete(0, "end")
            self.login_pass.insert(0, saved_password)
        self.login_pass.configure(show="*")
        login_pass_toggle.configure(text="Show")

        self._remember_var = ctk.BooleanVar(value=load_remember_password())
        win_check(
            self.form_frame,
            self.theme,
            text="Remember password on this workstation",
            variable=self._remember_var,
            command=self._on_remember_toggled,
        ).pack(anchor="w", pady=(12, 0))

        self.login_user.bind("<KeyRelease>", lambda _e: self._persist_login_draft())
        self.login_pass.bind("<KeyRelease>", lambda _e: self._persist_login_draft())
        self.login_pass.bind("<FocusOut>", lambda _e: self._persist_login_draft())

        self.login_btn = primary_button(
            self.form_frame,
            self.theme,
            text="Sign in",
            command=self._on_login,
            width=FORM_WIDTH,
        )
        self.login_btn.pack(fill="x", pady=(16, 8))

        self._link_button("New here? Create an account", self._show_register).pack(
            fill="x", pady=(2, 0)
        )

        self.bind("<Return>", lambda _e: self._on_login())
        if username:
            self.login_pass.focus_set()
        else:
            self.login_user.focus_set()
        self.after(20, self._fit_window)

    def _on_remember_toggled(self) -> None:
        if self._remember_var.get():
            self._persist_login_draft()
        else:
            clear_last_password()

    def _persist_login_draft(self) -> None:
        if not self._remember_var.get():
            return
        username = self.login_user.get().strip()
        password = self.login_pass.get()
        if username and password:
            save_last_credentials(username, password)

    def _show_register(self) -> None:
        self._mode = "register"
        self.title(f"{APP_NAME} — Register")
        self._clear_form()
        self._set_status("")

        self._add_back_row()
        self._brand_mark()
        self._header(
            "Create account",
            "Register an employee account for this workstation.",
        )

        self.reg_name = self._labeled_entry("Full name", placeholder="Your name")
        self.reg_user = self._labeled_entry("Username", placeholder="Choose a username")
        self.reg_email = self._labeled_entry("Email", placeholder="name@company.com (optional)")
        self.reg_pass, _ = self._labeled_password_entry(
            "Password", placeholder="At least 6 characters"
        )
        self.reg_confirm, _ = self._labeled_password_entry(
            "Confirm password", placeholder="Re-enter password"
        )

        primary_button(
            self.form_frame,
            self.theme,
            text="Create account",
            command=self._on_register,
            width=FORM_WIDTH,
        ).pack(fill="x", pady=(16, 8))

        self._link_button("←  Back to sign in", self._show_login).pack(fill="x", pady=(2, 4))

        self.bind("<Return>", lambda _e: self._on_register())
        self.reg_name.focus_set()
        self.after(20, self._fit_window)

    def _show_registration_success(self, full_name: str, username: str) -> None:
        self._mode = "success"
        self.title(f"{APP_NAME} — Registration Successful")
        self._clear_form()
        self._set_status("")

        self._brand_mark()

        badge = ctk.CTkFrame(
            self.form_frame,
            fg_color=self.theme.c("success_muted"),
            corner_radius=0,
            border_width=1,
            border_color=self.theme.c("success"),
        )
        badge.pack(fill="x", pady=(4, 12))
        ctk.CTkLabel(
            badge,
            text="Account created",
            font=self.theme.font(9, weight="bold"),
            text_color=self.theme.c("success"),
            anchor="w",
        ).pack(anchor="w", padx=8, pady=6)

        ctk.CTkLabel(
            self.form_frame,
            text="You're ready to sign in",
            font=self.theme.font(12, weight="bold"),
            text_color=self.theme.c("text_heading"),
            anchor="w",
        ).pack(fill="x", pady=(0, 4))
        ctk.CTkLabel(
            self.form_frame,
            text=(
                f"{full_name} ({username}) is registered on this workstation.\n"
                "Sign in to open the operations console."
            ),
            font=self.theme.font(9),
            text_color=self.theme.c("text_secondary"),
            justify="left",
            wraplength=FORM_WIDTH,
            anchor="w",
        ).pack(fill="x", pady=(0, 16))

        primary_button(
            self.form_frame,
            self.theme,
            text="Back to sign in",
            command=lambda: self._show_login(prefill_username=username),
            width=FORM_WIDTH,
        ).pack(fill="x")

        self.unbind("<Return>")
        self.after(20, self._fit_window)

    def _on_login(self) -> None:
        if getattr(self, "_login_busy", False):
            return
        username = self.login_user.get().strip()
        password = self.login_pass.get()
        if not username:
            self._set_status("Username is required.", "error")
            self.login_user.focus_set()
            return
        if not password:
            self._set_status("Password is required.", "error")
            self.login_pass.focus_set()
            return

        self._login_busy = True
        self._set_status("Signing in…", "info")
        try:
            self.login_btn.configure(state="disabled")
        except Exception:
            pass

        import threading

        def task() -> None:
            error: str | None = None
            session: EmployeeSession | None = None
            try:
                session = authenticate_employee(username, password)
            except Exception as exc:
                error = f"Sign in failed: {exc}"

            def finish(
                sess: EmployeeSession | None = session,
                err: str | None = error,
                pwd: str = password,
            ) -> None:
                self._login_busy = False
                try:
                    self.login_btn.configure(state="normal")
                except Exception:
                    pass
                if err:
                    self._set_status(err, "error")
                    return
                if not sess:
                    self._set_status("Invalid username or password.", "error")
                    self.login_pass.delete(0, "end")
                    self.login_pass.focus_set()
                    return
                if self._remember_var.get():
                    save_last_credentials(sess.username, pwd)
                else:
                    clear_last_password()
                    save_last_username(sess.username)
                self.session = sess
                self.destroy()

            self.after(0, finish)

        threading.Thread(target=task, daemon=True).start()

    def _on_register(self) -> None:
        full_name = self.reg_name.get().strip()
        username = self.reg_user.get().strip()
        email = self.reg_email.get().strip()
        password = self.reg_pass.get()
        confirm = self.reg_confirm.get()

        if not full_name:
            self._set_status("Full name is required.", "error")
            self.reg_name.focus_set()
            return
        if not username:
            self._set_status("Username is required.", "error")
            self.reg_user.focus_set()
            return
        if len(password) < 6:
            self._set_status("Password must be at least 6 characters.", "error")
            self.reg_pass.focus_set()
            return
        if password != confirm:
            self._set_status("Passwords do not match.", "error")
            self.reg_confirm.focus_set()
            return

        try:
            register_employee(
                username=username,
                password=password,
                full_name=full_name,
                email=email,
            )
        except ValueError as exc:
            msg = str(exc)
            if "already taken" in msg.lower():
                save_last_credentials(username, password)
                self._set_status(
                    f"'{username}' already exists. Returning to sign in…",
                    "warning",
                )
                self.after(200, lambda: self._show_login(prefill_username=username))
                return
            self._set_status(msg, "error")
            return
        except Exception as exc:
            self._set_status(f"Registration failed: {exc}", "error")
            return

        save_last_credentials(username, password)
        self._show_registration_success(full_name, username)

    def report_callback_exception(self, exc, val, tb) -> None:  # noqa: ANN001
        if is_tk_shutdown_noise(val):
            return
        super().report_callback_exception(exc, val, tb)

    def destroy(self) -> None:
        prepare_ctk_shutdown(self)
        try:
            super().destroy()
        except Exception as exc:
            if not is_tk_shutdown_noise(exc):
                raise

    def _on_close(self) -> None:
        self.session = None
        try:
            self.quit()
        except Exception:
            pass
        try:
            self.destroy()
        except Exception as exc:
            if not is_tk_shutdown_noise(exc):
                raise

    @staticmethod
    def show() -> EmployeeSession | None:
        dialog = AuthDialog()
        dialog.update_idletasks()
        dialog._fit_window()
        dialog.mainloop()
        return dialog.session
