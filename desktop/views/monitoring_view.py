"""Audit Log view — application activity trail (not live server monitoring)."""

from __future__ import annotations

import customtkinter as ctk

from backend.core.logging import to_local_time
from backend.services.monitoring_service import MonitoringService
from desktop.theme import ThemeManager
from desktop.views.base_view import BaseView


class MonitoringView(BaseView):
    """Audit trail from logs/audit.log.

    Kept as MonitoringView for import compatibility; the UI is Audit Log only.
    Health checks and backup reports are not shown here (Monitoring was removed
    from navigation).
    """

    def __init__(
        self,
        master,
        theme: ThemeManager,
        log_callback=None,
        auto_action: str | None = None,
        **kwargs,
    ) -> None:
        super().__init__(master, theme, log_callback, **kwargs)
        self.service = MonitoringService()
        self._auto_action = auto_action
        self._build_ui()
        self.after(80, self.refresh)

    def _build_ui(self) -> None:
        self.grid_columnconfigure(0, weight=1)
        self.grid_rowconfigure(1, weight=1)

        from desktop.win_widgets import win_page_header

        self.configure(fg_color=self.theme.c("bg_dialog"), corner_radius=0)
        header = ctk.CTkFrame(self, fg_color="transparent", corner_radius=0)
        header.grid(row=0, column=0, padx=12, pady=(10, 6), sticky="ew")
        win_page_header(
            header,
            self.theme,
            "Audit Log",
            subtitle=(
                "Application activity trail from this workstation "
                "(connect, backup, restore, and other recorded actions)."
            ),
        ).pack(anchor="w")

        self.results = ctk.CTkTextbox(
            self,
            font=self.theme.font(9, mono=True),
            fg_color=self.theme.c("bg_input"),
            border_width=1,
            border_color=self.theme.c("border_entry"),
            text_color=self.theme.c("text_primary"),
            corner_radius=0,
        )
        self.results.grid(row=1, column=0, padx=12, pady=(0, 12), sticky="nsew")

    @staticmethod
    def _format_line(line: str) -> str:
        """One readable row per JSON audit record; non-JSON lines pass through."""
        import json

        text = str(line).strip()
        if not text.startswith("{"):
            return text
        try:
            rec = json.loads(text)
        except ValueError:
            return text
        if not isinstance(rec, dict) or "message" not in rec:
            return text
        raw = str(rec.get("timestamp", ""))
        local = to_local_time(raw)
        if local is not None:
            stamp = local.strftime("%Y-%m-%d %H:%M:%S")
        else:
            stamp = raw[:19].replace("T", " ")
        level = str(rec.get("level", "INFO"))
        return f"{stamp}  {level:<7}  {rec.get('message', '')}"

    def refresh(self, *, force: bool = False) -> None:
        """Reload audit lines from disk."""
        del force
        try:
            logs = self.service.get_audit_logs(200)
        except Exception as exc:
            self.results.delete("1.0", "end")
            self.results.insert(
                "end",
                f"Could not read the audit log.\n\nReason: {exc}\n\n"
                "Suggested action: confirm logs/audit.log is readable, then Refresh.",
            )
            self.log(f"Audit log read failed: {exc}", "ERROR")
            return

        self.results.delete("1.0", "end")
        if not logs:
            self.results.insert(
                "end",
                "No audit events yet.\n\n"
                "Events appear here after you sign in, connect, run backups, "
                "restores, or other recorded operations.",
            )
            return

        for line in logs:
            self.results.insert("end", f"{self._format_line(line)}\n")
        self.log(f"Loaded {len(logs)} audit log entr{'y' if len(logs) == 1 else 'ies'}")
