"""Windows 10 classic-desktop surfaces for the administration workspace.

Control Panel / MMC palette: #F0F0F0 chrome, white content panes, Windows
accent #0078D7 for selection + default actions + tool-window headers.
"""

from __future__ import annotations

from desktop.theme import ThemeManager

LIGHT: dict[str, str] = {
    "bg_app": "#F0F0F0",
    "bg_content": "#F0F0F0",
    "bg_card": "#FFFFFF",
    "bg_elevated": "#E1E1E1",
    "bg_input": "#FFFFFF",
    "bg_card_hover": "#E5F3FF",
    "bg_zebra": "#F7F7F7",
    "bg_selection": "#CCE8FF",
    "bg_current_line": "#E5F3FF",
    "border": "#D9D9D9",
    "border_subtle": "#E5E5E5",
    "border_strong": "#ADADAD",
    "text_primary": "#000000",
    "text_secondary": "#6D6D6D",
    "text_muted": "#6D6D6D",
    # Windows accent: selection / default action / tool-window header
    "primary": "#0078D7",
    "primary_hover": "#1683DB",
    "primary_muted": "#E5F1FB",
    "header_bar": "#0078D7",
    "header_text": "#FFFFFF",
    "accent": "#0078D7",
    "accent_hover": "#1683DB",
    "text_on_primary": "#FFFFFF",
    "success": "#107C10",
    "success_muted": "#DFF6DD",
    "warning": "#9D5D00",
    "warning_muted": "#FFF4CE",
    "error": "#C42B1C",
    "error_muted": "#FDE7E9",
    "info": "#0078D7",
    "info_muted": "#E5F1FB",
    "metric_blue": "#0078D7",
    "metric_amber": "#9D5D00",
    "gutter": "#F0F0F0",
    "gutter_text": "#6D6D6D",
    # Windows title bar (white) + status bar (#F0F0F0)
    "title_bar": "#FFFFFF",
    "title_text": "#000000",
    "title_muted": "#6D6D6D",
    "title_hover": "#E5F3FF",
    "title_chip": "#E5F1FB",
    "title_icon": "#0078D7",
    "status_bar": "#F0F0F0",
    "status_text": "#000000",
    "status_muted": "#6D6D6D",
    "active_dot": "#107C10",
    "tree_guide": "#ADADAD",
    "toolbar": "#F0F0F0",
    # Windows 10 scrollbar
    "scroll_trough": "#F0F0F0",
    "scroll_thumb": "#CDCDCD",
    "scroll_thumb_active": "#A6A6A6",
    "scroll_thumb_pressed": "#606060",
    "scroll_arrow": "#606060",
    "connect_ok": "#107C10",
    "connect_ok_hover": "#0B5A0B",
}

SIDEBAR: dict[str, str] = {
    "bg": "#FFFFFF",
    "card": "#F0F0F0",
    "border": "#D9D9D9",
    "text": "#000000",
    "muted": "#6D6D6D",
    "hover": "#E5F3FF",
    "active": "#CCE8FF",
    "accent": "#0078D7",
}


def cx(theme: ThemeManager, key: str) -> str:
    return LIGHT.get(key, theme.c(key))
