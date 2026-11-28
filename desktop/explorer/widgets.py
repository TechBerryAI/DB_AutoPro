"""Reusable widgets for the Database Explorer UI (Windows 10 Control Panel / MMC style)."""

from __future__ import annotations

from typing import Callable

import customtkinter as ctk

from desktop.theme import ThemeManager
from desktop.win_widgets import win_group_box

try:
    from desktop.lucide_icons import lucide_ctk_image
except Exception:  # pragma: no cover - optional icon dependency
    lucide_ctk_image = None  # type: ignore

CHEVRON_COLLAPSED = "▸"
CHEVRON_EXPANDED = "▾"


def count_badge(parent: ctk.CTkFrame, theme: ThemeManager, count: int) -> ctk.CTkLabel:
    """Windows count: plain secondary text, no pill."""
    return ctk.CTkLabel(
        parent,
        text=str(count),
        font=theme.font(9),
        text_color=theme.c("text_secondary"),
        fg_color="transparent",
        corner_radius=0,
        width=28,
        height=20,
    )


def kv_grid(
    parent: ctk.CTkFrame,
    theme: ThemeManager,
    items: list[tuple[str, str]],
    *,
    columns: int = 2,
) -> ctk.CTkFrame:
    """Property grid: secondary caption above a black value (Windows properties sheet)."""
    frame = ctk.CTkFrame(parent, fg_color="transparent")
    frame.pack(fill="x", padx=4, pady=(2, 4))
    for i in range(columns):
        frame.grid_columnconfigure(i, weight=1, uniform="kv")

    for idx, (key, value) in enumerate(items):
        row = idx // columns
        col = idx % columns
        cell = ctk.CTkFrame(frame, fg_color="transparent")
        cell.grid(row=row, column=col, sticky="nsew", padx=(0, 16), pady=(0, 8))
        ctk.CTkLabel(
            cell,
            text=key,
            font=theme.font(8),
            text_color=theme.c("text_secondary"),
            anchor="w",
        ).pack(anchor="w")
        ctk.CTkLabel(
            cell,
            text=value or "—",
            font=theme.font(9),
            text_color=theme.c("text_primary"),
            anchor="w",
            wraplength=280,
            justify="left",
        ).pack(anchor="w", pady=(1, 0))
    return frame


def section_card(
    parent: ctk.CTkFrame,
    theme: ThemeManager,
    title: str,
) -> ctk.CTkFrame:
    """Windows GroupBox with the caption on the top border; returns the body."""
    shell, body = win_group_box(parent, theme, title=title)
    shell.pack(fill="x", padx=4, pady=(0, 8))
    return body


def tree_row(
    parent: ctk.CTkFrame,
    theme: ThemeManager,
    *,
    label: str,
    indent: int = 0,
    count: int | None = None,
    expandable: bool = False,
    expanded: bool = False,
    selected: bool = False,
    icon_name: str | None = None,
    on_click: Callable[[], None] | None = None,
    on_toggle: Callable[[], None] | None = None,
) -> ctk.CTkFrame:
    """One tree-view row: flat, #CCE8FF when selected, #E5F3FF on hover, black text."""
    normal_bg = theme.c("bg_selection") if selected else theme.c("surface")
    hover_bg = theme.c("bg_selection") if selected else theme.c("bg_card_hover")
    row = ctk.CTkFrame(parent, fg_color=normal_bg, corner_radius=0, cursor="hand2", height=24)
    row.pack(fill="x", padx=(2 + indent * 16, 2), pady=0)

    labels: list[ctk.CTkLabel] = []

    if expandable:
        chev = ctk.CTkLabel(
            row,
            text=CHEVRON_EXPANDED if expanded else CHEVRON_COLLAPSED,
            width=18,
            font=theme.font(14),
            text_color=theme.c("text_secondary"),
            fg_color="transparent",
        )
        chev.pack(side="left", padx=(4, 0), pady=2)
        if on_toggle:
            chev.bind("<Button-1>", lambda _e: on_toggle())
        labels.append(chev)
    else:
        spacer = ctk.CTkLabel(row, text="", width=18, fg_color="transparent")
        spacer.pack(side="left", padx=(4, 0), pady=2)
        labels.append(spacer)

    if icon_name and lucide_ctk_image is not None:
        try:
            img = lucide_ctk_image(icon_name, theme.c("text_secondary"), size=14)
            icon_lbl = ctk.CTkLabel(row, text="", image=img, width=18, fg_color="transparent")
            icon_lbl.pack(side="left", padx=(0, 4))
            icon_lbl.image = img  # type: ignore[attr-defined]
            labels.append(icon_lbl)
        except Exception:
            labels.append(_blank(row))
    else:
        labels.append(_blank(row))

    title = ctk.CTkLabel(
        row,
        text=label,
        font=theme.font(9),
        text_color=theme.c("text_primary"),
        fg_color="transparent",
        anchor="w",
    )
    title.pack(side="left", fill="x", expand=True, pady=2)
    labels.append(title)

    if count is not None:
        badge = count_badge(row, theme, count)
        badge.pack(side="right", padx=(4, 8), pady=2)
        labels.append(badge)

    def _click(_event=None) -> None:
        if on_click:
            on_click()

    def _enter(_event=None) -> None:
        row.configure(fg_color=hover_bg)

    def _leave(_event=None) -> None:
        row.configure(fg_color=normal_bg)

    for w in (row, *labels):
        w.bind("<Button-1>", _click)
        w.bind("<Enter>", _enter)
        w.bind("<Leave>", _leave)
    return row


def _blank(row: ctk.CTkFrame) -> ctk.CTkLabel:
    lbl = ctk.CTkLabel(row, text="", width=18, fg_color="transparent")
    lbl.pack(side="left", padx=(0, 4))
    return lbl


def simple_table(
    parent: ctk.CTkFrame,
    theme: ThemeManager,
    headers: list[str],
    rows: list[list[str]],
) -> ctk.CTkFrame:
    """Windows ListView (details): grey column header, 1px border, white rows."""
    wrap = ctk.CTkFrame(
        parent,
        fg_color=theme.c("surface"),
        corner_radius=0,
        border_width=1,
        border_color=theme.c("border_group"),
    )
    wrap.pack(fill="x", padx=4, pady=4)
    for i in range(len(headers)):
        wrap.grid_columnconfigure(i, weight=1, uniform="tbl")

    for col, header in enumerate(headers):
        ctk.CTkLabel(
            wrap,
            text=header,
            font=theme.font(9, weight="bold"),
            text_color=theme.c("text_primary"),
            fg_color=theme.c("bg_elevated"),
            corner_radius=0,
            anchor="w",
            height=22,
        ).grid(row=0, column=col, sticky="ew", padx=(1 if col == 0 else 0, 0), pady=(1, 0), ipadx=4)

    for r_idx, row in enumerate(rows, start=1):
        bg = theme.c("surface") if r_idx % 2 else theme.c("bg_dialog")
        for c_idx, cell in enumerate(row):
            ctk.CTkLabel(
                wrap,
                text=cell,
                font=theme.font(9),
                text_color=theme.c("text_primary"),
                fg_color=bg,
                corner_radius=0,
                anchor="w",
                wraplength=180,
                justify="left",
            ).grid(row=r_idx, column=c_idx, sticky="ew", padx=(1 if c_idx == 0 else 0, 0), ipadx=4)
    return wrap
