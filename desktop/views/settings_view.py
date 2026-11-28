"""Settings view for environment profile display."""

from __future__ import annotations

import customtkinter as ctk

from backend.core.config import get_settings
from desktop.constants import APP_NAME
from desktop.design_system import card
from desktop.theme import ThemeManager, apply_immersive_dark_titlebar, load_saved_theme_preference
from desktop.views.base_view import BaseView
from desktop.win_widgets import win_combo, win_page_header


class SettingsView(BaseView):
    """Application settings and environment profile display."""

    def __init__(
        self,
        master,
        theme: ThemeManager,
        log_callback=None,
        theme_toggle_callback=None,
        **kwargs,
    ) -> None:
        self._theme_toggle_callback = theme_toggle_callback
        super().__init__(master, theme, log_callback, **kwargs)
        self._info_card: ctk.CTkFrame | None = None
        self._build_ui()

    def refresh(self, *, force: bool = False) -> None:
        """Rebuild settings fields from current connection / config."""
        del force
        if self._info_card is not None:
            try:
                self._info_card.destroy()
            except Exception:
                pass
            self._info_card = None
        self._build_info_card()
        self.log("Settings refreshed")

    def _build_ui(self) -> None:
        self.configure(fg_color=self.theme.c("bg_dialog"))
        self.grid_columnconfigure(0, weight=1)

        header = ctk.CTkFrame(self, fg_color=self.theme.c("bg_dialog"), corner_radius=0)
        header.grid(row=0, column=0, padx=8, pady=(8, 4), sticky="ew")
        win_page_header(
            header,
            self.theme,
            "Settings",
            subtitle="Application configuration and Windows 10 appearance",
        ).pack(anchor="w", fill="x")

        appearance, body = card(self, self.theme, title="Appearance")
        appearance.grid(row=1, column=0, padx=8, pady=4, sticky="ew")
        ctk.CTkLabel(
            body,
            text="Theme:",
            font=self.theme.font(9),
            text_color=self.theme.c("text_primary"),
            width=100,
            anchor="e",
        ).grid(row=0, column=0, padx=(0, 8), pady=4, sticky="e")
        current = load_saved_theme_preference().capitalize()
        if current == "System":
            current = "System"
        self._theme_combo = win_combo(
            body,
            self.theme,
            values=["Light", "Dark", "System"],
            command=self._on_theme_preference,
            width=160,
        )
        pref = load_saved_theme_preference()
        self._theme_combo.set({"light": "Light", "dark": "Dark", "system": "System"}.get(pref, "System"))
        self._theme_combo.grid(row=0, column=1, sticky="w", pady=4)
        ctk.CTkLabel(
            body,
            text="Changes apply immediately without restart.",
            font=self.theme.font(8),
            text_color=self.theme.c("text_secondary"),
            anchor="w",
        ).grid(row=1, column=0, columnspan=2, sticky="w", pady=(0, 4))

        self._build_info_card()

    def _on_theme_preference(self, value: str) -> None:
        mapping = {"Light": "light", "Dark": "dark", "System": "system"}
        pref = mapping.get(value, "system")
        self.theme.set_preference(pref)
        try:
            apply_immersive_dark_titlebar(self.winfo_toplevel(), dark=not self.theme.is_light)
        except Exception:
            pass
        if callable(self._theme_toggle_callback):
            try:
                self._theme_toggle_callback(self.theme.current)
            except TypeError:
                self._theme_toggle_callback()
        self.configure(fg_color=self.theme.c("bg_dialog"))
        self.refresh()

    def _build_info_card(self) -> None:
        settings = get_settings()
        info, body = card(self, self.theme, title="Environment profile")
        info.grid(row=2, column=0, padx=8, pady=4, sticky="nsew")
        self._info_card = info

        labels = [
            ("Application", APP_NAME),
            ("Environment", settings.environment),
            ("API Port", str(settings.api_port)),
            ("Database Type", settings.database_type),
            ("Backup Retention", f"{settings.backup.retention_days} days"),
            ("Log Level", settings.logging.level),
            ("Theme preference", load_saved_theme_preference()),
            ("Active palette", self.theme.current),
        ]

        if self.connection:
            labels.extend(
                [
                    ("Connection Name", self.connection.name),
                    ("Connected Host", f"{self.connection.host}:{self.connection.port}"),
                    ("Connected Database", self.connection.database),
                    ("Connected User", self.connection.username),
                ]
            )

        for i, (label, value) in enumerate(labels):
            ctk.CTkLabel(
                body,
                text=f"{label}:",
                font=self.theme.font(9),
                text_color=self.theme.c("text_primary"),
                width=140,
                height=20,
                anchor="e",
            ).grid(row=i, column=0, padx=(0, 8), pady=1, sticky="e")
            ctk.CTkLabel(
                body,
                text=str(value),
                font=self.theme.font(9),
                text_color=self.theme.c("text_primary"),
                height=20,
                anchor="w",
            ).grid(row=i, column=1, padx=0, pady=1, sticky="w")
