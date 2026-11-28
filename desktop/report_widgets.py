"""Report widgets — Windows 10 Control Panel / MMC style, driven by ThemeManager tokens."""

from __future__ import annotations

import customtkinter as ctk

from desktop.theme import ThemeManager
from desktop.win_widgets import win_button, win_default_button, win_group_box

_FONTS: dict[str, ctk.CTkFont] = {}

# Caller sizes → CTkFont pixels (Segoe UI 9pt = 12px, 8pt = 11px, 10pt = 13px).
_SIZE_MAP = {10: 11, 11: 12, 12: 12, 13: 13, 14: 14, 16: 16, 18: 18, 20: 20, 22: 20, 24: 22, 28: 26}


def _font(size: int = 11, *, weight: str = "normal") -> ctk.CTkFont:
    px = _SIZE_MAP.get(size, size)
    key = f"{px}:{weight}"
    if key not in _FONTS:
        _FONTS[key] = ctk.CTkFont(family="Segoe UI", size=px, weight=weight)
    return _FONTS[key]


def _card(parent, theme: ThemeManager) -> ctk.CTkFrame:
    """Flat white panel with a 1px border (square corners)."""
    return ctk.CTkFrame(
        parent,
        corner_radius=0,
        fg_color=theme.c("surface"),
        border_width=1,
        border_color=theme.c("border_group"),
    )


def report_header_card(
    parent,
    theme: ThemeManager,
    *,
    connection_status: str,
    connected: bool,
) -> ctk.CTkFrame:
    """Connection status strip (Windows info bar)."""
    card = ctk.CTkFrame(
        parent,
        corner_radius=0,
        fg_color=theme.c("success_muted") if connected else theme.c("bg_dialog"),
        border_width=1,
        border_color=theme.c("success") if connected else theme.c("border_group"),
    )
    ctk.CTkLabel(
        card,
        text=f"Connection status: {connection_status}",
        font=_font(weight="bold"),
        text_color=theme.c("success") if connected else theme.c("text_primary"),
        anchor="w",
    ).pack(fill="x", padx=8, pady=4)
    return card


def enterprise_kpi_card(
    parent,
    theme: ThemeManager,
    *,
    title: str,
    value: str,
    icon: str,
    accent: str,
    comparison: str,
    indicator_color: str,
) -> tuple[ctk.CTkFrame, ctk.CTkLabel, ctk.CTkLabel]:
    card = _card(parent, theme)
    # Accent strip on the left, like a Windows status tile.
    ctk.CTkFrame(card, width=4, height=1, corner_radius=0, fg_color=indicator_color).pack(side="left", fill="y")
    inner = ctk.CTkFrame(card, fg_color="transparent", corner_radius=0)
    inner.pack(fill="both", expand=True, padx=10, pady=8)

    top = ctk.CTkFrame(inner, fg_color="transparent", corner_radius=0)
    top.pack(fill="x")
    ctk.CTkLabel(top, text=icon, font=_font(14), text_color=accent, width=20).pack(side="left")
    ctk.CTkLabel(
        top,
        text=title,
        font=_font(weight="bold"),
        text_color=theme.c("text_primary"),
        anchor="w",
    ).pack(side="left", padx=(6, 0))

    val_lbl = ctk.CTkLabel(
        inner, text=value, font=_font(28, weight="bold"), text_color=theme.c("text_primary"), anchor="w"
    )
    val_lbl.pack(anchor="w", pady=(6, 2))
    cmp_lbl = ctk.CTkLabel(inner, text=comparison, font=_font(10), text_color=theme.c("text_secondary"), anchor="w")
    cmp_lbl.pack(anchor="w")
    return card, val_lbl, cmp_lbl


def metric_chip(parent, theme: ThemeManager, label: str, value: str) -> ctk.CTkLabel:
    chip = ctk.CTkFrame(
        parent,
        corner_radius=0,
        fg_color=theme.c("surface"),
        border_width=1,
        border_color=theme.c("border_group"),
    )
    inner = ctk.CTkFrame(chip, fg_color="transparent", corner_radius=0)
    inner.pack(padx=10, pady=6)
    ctk.CTkLabel(inner, text=label, font=_font(10), text_color=theme.c("text_secondary"), anchor="w").pack(anchor="w")
    val = ctk.CTkLabel(inner, text=value, font=_font(18, weight="bold"), text_color=theme.c("text_primary"), anchor="w")
    val.pack(anchor="w", pady=(1, 0))
    chip.pack(side="left", padx=(0, 8), pady=2)
    return val


def section_card(parent, theme: ThemeManager, title: str) -> ctk.CTkFrame:
    """Windows GroupBox; returns the body frame."""
    shell, body = win_group_box(parent, theme, title=title)
    shell.pack(fill="both", expand=True)
    return body


def operation_row(parent, theme: ThemeManager, op: dict) -> None:
    row = ctk.CTkFrame(parent, fg_color="transparent", corner_radius=0)
    row.pack(fill="x", pady=4)
    row.grid_columnconfigure(1, weight=1)
    ctk.CTkLabel(
        row, text=op["type"], font=_font(weight="bold"), text_color=theme.c("text_primary"), width=90, anchor="w"
    ).grid(row=0, column=0, sticky="w")
    ctk.CTkLabel(
        row,
        text=f"Success {op['success']}  ·  Failed {op['failed']}  ·  Rate {op['success_rate']:.0f}%",
        font=_font(),
        text_color=theme.c("text_secondary"),
        anchor="w",
    ).grid(row=0, column=1, sticky="w", padx=(8, 8))
    rate = max(0, min(100, float(op.get("success_rate", 0))))
    color = theme.c("success") if rate >= 80 else theme.c("warning") if rate >= 50 else theme.c("error")
    # Windows progress bar: bordered track + flat fill.
    bar_bg = ctk.CTkFrame(
        row,
        height=12,
        corner_radius=0,
        fg_color=theme.c("progress_track"),
        border_width=1,
        border_color=theme.c("progress_border"),
    )
    bar_bg.grid(row=1, column=0, columnspan=2, sticky="ew", pady=(4, 0))
    bar_bg.grid_propagate(False)
    if rate > 0:
        fill = ctk.CTkFrame(bar_bg, height=10, corner_radius=0, fg_color=color)
        fill.place(x=1, y=1, relwidth=rate / 100, relheight=1.0, height=-2)


def health_tile(parent, theme: ThemeManager, label: str, count: int, color: str, icon: str) -> None:
    tile = ctk.CTkFrame(
        parent,
        corner_radius=0,
        fg_color=theme.c("surface"),
        border_width=1,
        border_color=theme.c("border_group"),
    )
    tile.pack(side="left", fill="x", expand=True, padx=(0, 8))
    inner = ctk.CTkFrame(tile, fg_color="transparent", corner_radius=0)
    inner.pack(padx=12, pady=8)
    head = ctk.CTkFrame(inner, fg_color="transparent", corner_radius=0)
    head.pack(anchor="w")
    ctk.CTkLabel(head, text=icon, font=_font(14), text_color=color).pack(side="left")
    ctk.CTkLabel(head, text=label, font=_font(), text_color=theme.c("text_primary")).pack(side="left", padx=(6, 0))
    ctk.CTkLabel(inner, text=str(count), font=_font(24, weight="bold"), text_color=theme.c("text_primary")).pack(
        anchor="w", pady=(2, 0)
    )


def analytics_row(parent, theme: ThemeManager, label: str, value: str) -> ctk.CTkLabel:
    row = ctk.CTkFrame(parent, fg_color="transparent", corner_radius=0)
    row.pack(fill="x", pady=3)
    ctk.CTkLabel(row, text=f"{label}:", font=_font(), text_color=theme.c("text_primary"), anchor="w").pack(side="left")
    val = ctk.CTkLabel(row, text=value, font=_font(weight="bold"), text_color=theme.c("text_primary"), anchor="e")
    val.pack(side="right")
    return val


def activity_table(parent, theme: ThemeManager, rows: list[dict]) -> None:
    """ListView (details): grey header, white rows, 1px border."""
    headers = ("Time", "Operation", "Server", "Database", "Status", "Duration")
    widths = (70, 90, 120, 100, 80, 70)
    wrap = ctk.CTkFrame(
        parent,
        corner_radius=0,
        fg_color=theme.c("surface"),
        border_width=1,
        border_color=theme.c("border_group"),
    )
    wrap.pack(fill="x")
    header = ctk.CTkFrame(wrap, fg_color=theme.c("bg_elevated"), corner_radius=0)
    header.pack(fill="x", padx=1, pady=(1, 0))
    for i, (heading, width) in enumerate(zip(headers, widths)):
        ctk.CTkLabel(
            header,
            text=heading,
            font=_font(),
            text_color=theme.c("text_primary"),
            width=width,
            anchor="w",
        ).grid(row=0, column=i, padx=6, pady=3, sticky="w")

    if not rows:
        ctk.CTkLabel(
            wrap, text="No activity for selected filters.", font=_font(), text_color=theme.c("text_secondary")
        ).pack(anchor="w", padx=8, pady=8)
        return

    for r_idx, row_data in enumerate(rows):
        bg = theme.c("surface") if r_idx % 2 == 0 else theme.c("bg_dialog")
        row = ctk.CTkFrame(wrap, fg_color=bg, corner_radius=0)
        row.pack(fill="x", padx=1)
        values = (
            row_data.get("time", "—"),
            row_data.get("operation", "—"),
            row_data.get("server", "—"),
            row_data.get("database", "—"),
            row_data.get("status", "—"),
            str(row_data.get("duration", "—")),
        )
        for i, (val, width) in enumerate(zip(values, widths)):
            color = theme.c("text_primary")
            if i == 4:
                status = str(val).lower()
                color = (
                    theme.c("success")
                    if status == "success"
                    else theme.c("error")
                    if status == "failed"
                    else theme.c("text_secondary")
                )
            ctk.CTkLabel(row, text=val, font=_font(), text_color=color, width=width, anchor="w").grid(
                row=0, column=i, padx=6, pady=3, sticky="w"
            )


def toolbar_button(
    parent,
    theme: ThemeManager,
    text: str,
    *,
    primary: bool = False,
    command=None,
) -> ctk.CTkButton:
    if primary:
        return win_default_button(parent, theme, text=text, command=command, width=90)
    return win_button(parent, theme, text=text, command=command, width=90)
