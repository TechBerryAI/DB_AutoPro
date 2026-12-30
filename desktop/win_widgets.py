"""Classic Windows 10 widgets — style only; no backend behavior.

Reuse these instead of one-off CTk styling so every screen shares the same
Control Panel / MMC / Services look.
"""

from __future__ import annotations

from typing import Callable

import customtkinter as ctk

from desktop.theme import (
    BUTTON_HEIGHT,
    BUTTON_MIN_WIDTH,
    CONTROL_HEIGHT,
    ENTRY_HEIGHT,
    FOOTER_HEIGHT,
    ROW_HEIGHT,
    ThemeManager,
)


def _font(theme: ThemeManager, role: str = "body") -> ctk.CTkFont:
    size, weight = theme.type_scale(role)
    return theme.font(size, weight=weight)


class WinGroupBox(ctk.CTkFrame):
    """Windows GroupBox: 1px border with title caption on the top edge."""

    def __init__(self, master, theme: ThemeManager, *, title: str = "", **kwargs) -> None:
        super().__init__(master, fg_color=theme.c("bg_dialog"), corner_radius=0, **kwargs)
        self.theme = theme
        self._title = title
        caption = (title or "").strip()

        # CTkLabel defaults to height 28. At 150% scaling that caption is taller
        # than the space above the border, so it covers the controls underneath.
        caption_h = 0
        if caption:
            font = _font(theme, "label")
            caption_h = max(16, int(font.metrics("linespace")) + 2)

        box_top = max(8, (caption_h + 1) // 2) if caption else 0
        # The caption hangs below the top border; keep the body under that edge.
        hang = max(0, caption_h - box_top) if caption else 0
        body_top = max(theme.spacing("md"), hang + theme.spacing("xs"))

        self._box = ctk.CTkFrame(
            self,
            fg_color=theme.c("bg_dialog"),
            corner_radius=0,
            border_width=1,
            border_color=theme.c("border_group"),
        )
        self._box.pack(fill="both", expand=True, padx=0, pady=(box_top, 0))

        if caption:
            self._caption = ctk.CTkLabel(
                self,
                text=f"  {caption}  ",
                font=font,
                height=caption_h,
                text_color=theme.c("text_primary"),
                fg_color=theme.c("bg_dialog"),
            )
            self._caption.place(x=10, y=0, anchor="nw")
            self._caption.lift()

        self.body = ctk.CTkFrame(self._box, fg_color=theme.c("bg_dialog"), corner_radius=0)
        self.body.pack(
            fill="both",
            expand=True,
            padx=theme.spacing("md"),
            pady=(body_top, theme.spacing("sm")),
        )


def win_group_box(parent, theme: ThemeManager, *, title: str) -> tuple[ctk.CTkFrame, ctk.CTkFrame]:
    """Factory matching design_system.card() return shape: (shell, body)."""
    shell = WinGroupBox(parent, theme, title=title)
    return shell, shell.body


def win_button(
    parent,
    theme: ThemeManager,
    *,
    text: str,
    command: Callable | None = None,
    width: int | None = None,
    height: int = BUTTON_HEIGHT,
    default: bool = False,
) -> ctk.CTkButton:
    """Standard Windows button; set default=True for OK / Connect / Start."""
    border = theme.c("border_default_btn") if default else theme.c("border_button")
    border_w = 2 if default else 1
    btn = ctk.CTkButton(
        parent,
        text=text,
        command=command,
        width=max(BUTTON_MIN_WIDTH, width or BUTTON_MIN_WIDTH),
        height=height,
        corner_radius=0,
        fg_color=theme.c("btn_fill"),
        hover_color=theme.c("btn_hover_fill"),
        border_width=border_w,
        border_color=border,
        text_color=theme.c("text_primary"),
        font=theme.font(9, weight="bold" if default else "normal"),
    )

    def _press(_e=None) -> None:
        btn.configure(
            fg_color=theme.c("btn_pressed_fill"),
            border_color=theme.c("btn_pressed_border"),
        )

    def _release(_e=None) -> None:
        btn.configure(
            fg_color=theme.c("btn_fill"),
            border_color=border,
        )

    btn.bind("<ButtonPress-1>", _press)
    btn.bind("<ButtonRelease-1>", _release)
    return btn


def win_default_button(
    parent,
    theme: ThemeManager,
    *,
    text: str,
    command: Callable | None = None,
    width: int | None = None,
) -> ctk.CTkButton:
    return win_button(parent, theme, text=text, command=command, width=width, default=True)


def win_entry(
    parent,
    theme: ThemeManager,
    *,
    placeholder: str = "",
    width: int = 220,
    height: int = ENTRY_HEIGHT,
    show: str | None = None,
) -> ctk.CTkEntry:
    kwargs: dict = {
        "width": width,
        "height": height,
        "corner_radius": 0,
        "border_width": 1,
        "border_color": theme.c("border_entry"),
        "fg_color": theme.c("bg_input"),
        "text_color": theme.c("text_primary"),
        "placeholder_text": placeholder,
        "placeholder_text_color": theme.c("text_disabled"),
        "font": theme.font(9),
    }
    if show is not None:
        kwargs["show"] = show
    entry = ctk.CTkEntry(parent, **kwargs)

    def _enter(_e=None) -> None:
        try:
            entry.configure(border_color=theme.c("border_entry_hover"))
        except Exception:
            pass

    def _leave(_e=None) -> None:
        try:
            if entry.focus_get() is entry:
                entry.configure(border_color=theme.c("border_focus"))
            else:
                entry.configure(border_color=theme.c("border_entry"))
        except Exception:
            pass

    def _focus_in(_e=None) -> None:
        entry.configure(border_color=theme.c("border_focus"))

    def _focus_out(_e=None) -> None:
        entry.configure(border_color=theme.c("border_entry"))

    entry.bind("<Enter>", _enter)
    entry.bind("<Leave>", _leave)
    entry.bind("<FocusIn>", _focus_in)
    entry.bind("<FocusOut>", _focus_out)
    return entry


def win_combo(
    parent,
    theme: ThemeManager,
    *,
    values: list[str],
    variable: ctk.StringVar | None = None,
    command: Callable[[str], None] | None = None,
    width: int = 220,
    height: int = CONTROL_HEIGHT,
) -> ctk.CTkOptionMenu:
    return ctk.CTkOptionMenu(
        parent,
        values=values,
        variable=variable,
        command=command,
        width=width,
        height=height,
        corner_radius=0,
        fg_color=theme.c("bg_input"),
        button_color=theme.c("btn_fill"),
        button_hover_color=theme.c("btn_hover_fill"),
        dropdown_fg_color=theme.c("surface"),
        dropdown_hover_color=theme.c("row_selected"),
        dropdown_text_color=theme.c("text_primary"),
        text_color=theme.c("text_primary"),
        font=theme.font(9),
        dropdown_font=theme.font(9),
    )


def win_check(
    parent,
    theme: ThemeManager,
    *,
    text: str,
    variable: ctk.BooleanVar | None = None,
    command: Callable | None = None,
) -> ctk.CTkCheckBox:
    return ctk.CTkCheckBox(
        parent,
        text=text,
        variable=variable,
        command=command,
        font=theme.font(9),
        text_color=theme.c("text_primary"),
        fg_color=theme.c("primary"),
        hover_color=theme.c("primary_hover"),
        border_color=theme.c("check_border"),
        checkmark_color=theme.c("text_on_primary"),
        corner_radius=0,
        border_width=1,
    )


def win_radio(
    parent,
    theme: ThemeManager,
    *,
    text: str,
    variable: ctk.StringVar,
    value: str,
    command: Callable | None = None,
) -> ctk.CTkRadioButton:
    return ctk.CTkRadioButton(
        parent,
        text=text,
        variable=variable,
        value=value,
        command=command,
        font=theme.font(9),
        text_color=theme.c("text_primary"),
        fg_color=theme.c("primary"),
        hover_color=theme.c("primary_hover"),
        border_color=theme.c("check_border"),
    )


def win_progress(parent, theme: ThemeManager, *, height: int = 16) -> ctk.CTkProgressBar:
    bar = ctk.CTkProgressBar(
        parent,
        height=height,
        corner_radius=0,
        border_width=1,
        border_color=theme.c("progress_border"),
        fg_color=theme.c("progress_track"),
        progress_color=theme.c("progress_fill"),
    )
    bar.set(0)
    return bar


def win_info_bar(
    parent,
    theme: ThemeManager,
    *,
    text: str,
    tone: str = "info",
) -> ctk.CTkFrame:
    tones = {
        "info": ("info", "info_muted"),
        "success": ("success", "success_muted"),
        "warning": ("warning", "warning_muted"),
        "error": ("error", "error_muted"),
    }
    fg_key, bg_key = tones.get(tone, tones["info"])
    frame = ctk.CTkFrame(
        parent,
        fg_color=theme.c(bg_key),
        corner_radius=0,
        border_width=1,
        border_color=theme.c(fg_key),
    )
    ctk.CTkLabel(
        frame,
        text=text,
        font=theme.font(9),
        text_color=theme.c(fg_key),
        anchor="w",
        justify="left",
    ).pack(fill="x", padx=8, pady=4)
    return frame


def win_status_bar(parent, theme: ThemeManager, *, text: str = "") -> tuple[ctk.CTkFrame, ctk.CTkLabel]:
    bar = ctk.CTkFrame(
        parent,
        fg_color=theme.c("bg_statusbar"),
        corner_radius=0,
        height=FOOTER_HEIGHT,
    )
    ctk.CTkFrame(bar, fg_color=theme.c("border"), height=1, corner_radius=0).pack(fill="x")
    label = ctk.CTkLabel(
        bar,
        text=text,
        font=theme.font(9),
        text_color=theme.c("text_primary"),
        anchor="w",
    )
    label.pack(fill="x", padx=8, pady=2)
    return bar, label


def win_form_row(
    parent,
    theme: ThemeManager,
    *,
    label: str,
    row: int,
    control,
    hint: str = "",
    label_width: int = 120,
) -> None:
    """Right-aligned label ending with ':' + control (+ optional hint)."""
    text = label if label.endswith(":") else f"{label}:"
    ctk.CTkLabel(
        parent,
        text=text,
        font=theme.font(9),
        text_color=theme.c("text_primary"),
        width=label_width,
        anchor="e",
    ).grid(row=row, column=0, sticky="e", padx=(0, 8), pady=4)
    control.grid(row=row, column=1, sticky="ew", pady=4)
    if hint:
        ctk.CTkLabel(
            parent,
            text=hint,
            font=theme.font(8),
            text_color=theme.c("text_secondary"),
            anchor="w",
        ).grid(row=row, column=2, sticky="w", padx=(8, 0), pady=4)


def win_page_header(parent, theme: ThemeManager, title: str, *, subtitle: str = "") -> ctk.CTkFrame:
    """Windows page title (#0066CC) + optional secondary subtitle."""
    wrap = ctk.CTkFrame(parent, fg_color="transparent", corner_radius=0)
    ctk.CTkLabel(
        wrap,
        text=title,
        font=theme.font(16, weight="bold"),
        text_color=theme.c("text_heading"),
        anchor="w",
    ).pack(anchor="w")
    if subtitle:
        ctk.CTkLabel(
            wrap,
            text=subtitle,
            font=theme.font(9),
            text_color=theme.c("text_secondary"),
            anchor="w",
        ).pack(anchor="w", pady=(2, 0))
    return wrap


class WinDialog(ctk.CTkToplevel):
    """Windows dialog: #F0F0F0 chrome, OK (default) / Cancel / Apply row."""

    def __init__(
        self,
        master,
        theme: ThemeManager,
        *,
        title: str,
        width: int = 420,
        height: int = 240,
        show_apply: bool = False,
        on_ok: Callable | None = None,
        on_cancel: Callable | None = None,
        on_apply: Callable | None = None,
    ) -> None:
        super().__init__(master)
        self.theme = theme
        self.title(title)
        self.resizable(False, False)
        self.configure(fg_color=theme.c("bg_dialog"))
        self.geometry(f"{width}x{height}")
        self.transient(master)
        self.body = ctk.CTkFrame(self, fg_color=theme.c("bg_dialog"), corner_radius=0)
        self.body.pack(fill="both", expand=True, padx=12, pady=(12, 0))

        actions = ctk.CTkFrame(self, fg_color=theme.c("bg_dialog"), corner_radius=0)
        actions.pack(fill="x", padx=12, pady=12)

        def _ok() -> None:
            if on_ok:
                on_ok()
            self.destroy()

        def _cancel() -> None:
            if on_cancel:
                on_cancel()
            self.destroy()

        def _apply() -> None:
            if on_apply:
                on_apply()

        spacer = ctk.CTkFrame(actions, fg_color="transparent")
        spacer.pack(side="left", fill="x", expand=True)
        self.ok_btn = win_default_button(actions, theme, text="OK", command=_ok, width=75)
        self.ok_btn.pack(side="left", padx=(0, 6))
        self.cancel_btn = win_button(actions, theme, text="Cancel", command=_cancel, width=75)
        self.cancel_btn.pack(side="left", padx=(0, 6) if show_apply else 0)
        if show_apply:
            self.apply_btn = win_button(actions, theme, text="Apply", command=_apply, width=75)
            self.apply_btn.pack(side="left")

        self.bind("<Return>", lambda _e: _ok())
        self.bind("<Escape>", lambda _e: _cancel())
        self.protocol("WM_DELETE_WINDOW", _cancel)
        self.after(10, self._focus)

    def _focus(self) -> None:
        try:
            self.grab_set()
            self.ok_btn.focus_set()
        except Exception:
            pass


__all__ = [
    "WinGroupBox",
    "WinDialog",
    "win_group_box",
    "win_button",
    "win_default_button",
    "win_entry",
    "win_combo",
    "win_check",
    "win_radio",
    "win_progress",
    "win_info_bar",
    "win_status_bar",
    "win_form_row",
    "win_page_header",
    "BUTTON_HEIGHT",
    "BUTTON_MIN_WIDTH",
    "CONTROL_HEIGHT",
    "ENTRY_HEIGHT",
    "ROW_HEIGHT",
]
