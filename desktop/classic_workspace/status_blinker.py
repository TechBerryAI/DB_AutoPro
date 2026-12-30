"""Blinking green indicator shown while a server session is connected."""

from __future__ import annotations

import tkinter as tk
from typing import Callable

import customtkinter as ctk


class BlinkingStatusDot(ctk.CTkLabel):
    """A status dot that blinks green while active and stays grey when idle."""

    ON_COLOR = "#16A316"
    OFF_COLOR = "#CDE8CD"
    INTERVAL_MS = 600

    def __init__(
        self,
        master,
        *,
        idle_color: str,
        is_connected: Callable[[], bool] | None = None,
        interval_ms: int | None = None,
    ) -> None:
        super().__init__(
            master,
            text="●",
            width=18,
            font=ctk.CTkFont(family="Segoe UI", size=18),
            text_color=idle_color,
        )
        self._idle_color = idle_color
        self._is_connected = is_connected
        self._interval_ms = interval_ms or self.INTERVAL_MS
        self._job: str | None = None
        self._lit = False

    @property
    def blinking(self) -> bool:
        return self._job is not None

    def start(self) -> None:
        """Start blinking. Safe to call repeatedly; the rhythm is not reset."""
        if self._job is not None:
            return
        self._lit = True
        try:
            self.configure(text_color=self.ON_COLOR)
            self._job = self.after(self._interval_ms, self._tick)
        except tk.TclError:
            self._job = None

    def stop(self) -> None:
        """Stop blinking and show the idle colour."""
        self._cancel()
        self._lit = False
        try:
            if self.winfo_exists():
                self.configure(text_color=self._idle_color)
        except tk.TclError:
            pass

    def _tick(self) -> None:
        self._job = None
        try:
            if not self.winfo_exists():
                return
            if self._is_connected is not None and not self._is_connected():
                self.stop()
                return
            self._lit = not self._lit
            self.configure(text_color=self.ON_COLOR if self._lit else self.OFF_COLOR)
            self._job = self.after(self._interval_ms, self._tick)
        except tk.TclError:
            self._job = None  # Window is being torn down.

    def _cancel(self) -> None:
        job, self._job = self._job, None
        if job is not None:
            try:
                self.after_cancel(job)
            except (tk.TclError, ValueError):
                pass

    def destroy(self) -> None:
        if getattr(self, "_job", None) is not None:
            self._cancel()
        super().destroy()
