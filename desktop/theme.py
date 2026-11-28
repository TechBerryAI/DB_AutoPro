"""Premium theme tokens for Database Automation Pro."""

from __future__ import annotations

import json
from pathlib import Path

import customtkinter as ctk

from backend.core.paths import DATA_DIR

THEME_PREF_PATH = DATA_DIR / "ui_preferences.json"
# Logo-navy CustomTkinter theme — one button/control accent across the app.
_CTK_NAVY_THEME = str(Path(__file__).resolve().parent / "assets" / "ctk_theme_navy.json")

# Classic Windows 10: square controls only (CustomTkinter may still need tiny radii ≤2).
RADIUS = {"sm": 0, "md": 0, "lg": 0, "xl": 0, "pill": 0, "dialog": 2}

# Shared shell chrome sizes (CustomTkinter — not CSS, but one source of truth).
FOOTER_HEIGHT = 28
CONTENT_BOTTOM_INSET = FOOTER_HEIGHT + 8  # scroll content clears the fixed status bar

# Dense Windows 10 spacing on a 4px grid.
SPACING = {"xs": 4, "sm": 8, "md": 12, "lg": 16, "xl": 20, "xxl": 24}

# Control sizes (Windows standard).
CONTROL_HEIGHT = 23
BUTTON_MIN_WIDTH = 75
BUTTON_HEIGHT = 23
ENTRY_HEIGHT = 23
ROW_HEIGHT = 22
SCROLLBAR_WIDTH = 17

# (size, weight) — Segoe UI roles for Windows 10 density.
TYPE_SCALE = {
    "page_title": (16, "bold"),
    "section": (13, "bold"),
    "card_title": (13, "bold"),
    "body": (10, "normal"),
    "label": (9, "normal"),
    "metadata": (8, "normal"),
    "kpi_value": (14, "bold"),
    "monospace": (9, "normal"),
    "error": (9, "normal"),
    "status": (9, "normal"),
}

FONT_FAMILY = "Segoe UI"
FONT_FALLBACKS = ("Segoe UI", "Tahoma", "Arial")
MONO_FAMILY = "Consolas"

# CTkFont sizes are pixels. Windows UI points at 96 DPI: 8pt=11px, 9pt=12px, 10pt=13px.
_PT_TO_PX = {7: 9, 8: 11, 9: 12, 10: 13}


def pt_to_px(size: int) -> int:
    """Map small Windows point sizes to CTkFont pixels; larger values are already pixels."""
    return _PT_TO_PX.get(int(size), int(size))


def apply_default_font() -> None:
    """Make every widget without an explicit font use Segoe UI 9pt (12px), not Roboto 13."""
    try:
        from customtkinter.windows.widgets.theme import ThemeManager as _CtkTheme

        _CtkTheme.theme["CTkFont"]["family"] = FONT_FAMILY
        _CtkTheme.theme["CTkFont"]["size"] = pt_to_px(9)
        _CtkTheme.theme["CTkFont"]["weight"] = "normal"
    except Exception:
        pass

# Classic Windows 10 Control Panel / MMC / Services palette.
# Existing key names are preserved so views keep working; values match Win10.
THEMES = {
    "light": {
        "appearance_mode": "light",
        "color_theme": _CTK_NAVY_THEME,
        "bg_app": "#F0F0F0",
        "bg_content": "#F0F0F0",
        "bg_card": "#FFFFFF",
        "bg_card_hover": "#E5F3FF",
        "bg_selection": "#CCE8FF",
        "bg_elevated": "#E1E1E1",
        "bg_input": "#FFFFFF",
        "bg_glass": "#FFFFFF",
        "bg_list": "#FFFFFF",
        "bg_toolbar": "#FFFFFF",
        "bg_menubar": "#FFFFFF",
        "bg_statusbar": "#F0F0F0",
        "bg_tooltip": "#FFFFE1",
        "bg_dialog": "#F0F0F0",
        "border": "#D9D9D9",
        "border_subtle": "#E5E5E5",
        "border_focus": "#0078D7",
        "border_entry": "#7A7A7A",
        "border_entry_hover": "#171717",
        "border_button": "#ADADAD",
        "border_group": "#D9D9D9",
        "border_nav_selected": "#99D1FF",
        "border_tooltip": "#767676",
        "border_default_btn": "#0078D7",
        "primary": "#0078D7",
        "primary_hover": "#1683DB",
        "primary_pressed": "#005A9E",
        "primary_muted": "#E5F1FB",
        "primary_glow": "#0078D722",
        "btn_fill": "#E1E1E1",
        "btn_hover_fill": "#E5F1FB",
        "btn_pressed_fill": "#CCE4F7",
        "btn_pressed_border": "#005499",
        "btn_disabled_fill": "#CCCCCC",
        "text_primary": "#000000",
        "text_secondary": "#6D6D6D",
        "text_muted": "#6D6D6D",
        "text_disabled": "#A0A0A0",
        "text_on_primary": "#FFFFFF",
        "text_link": "#0066CC",
        "text_link_hover": "#0099FF",
        "text_heading": "#0066CC",
        "success": "#107C10",
        "success_muted": "#DFF6DD",
        "warning": "#9D5D00",
        "warning_muted": "#FFF4CE",
        "error": "#C42B1C",
        "error_muted": "#FDE7E9",
        # Slightly deeper blue than chrome accent so banner text meets WCAG AA on #E5F1FB.
        "info": "#005A9E",
        "info_muted": "#E5F1FB",
        "neutral": "#6D6D6D",
        "neutral_muted": "#F0F0F0",
        "background": "#F0F0F0",
        "surface": "#FFFFFF",
        "surface_raised": "#F0F0F0",
        "destructive_bg": "#FDE7E9",
        "destructive_hover": "#F9D2D5",
        "destructive_text": "#C42B1C",
        "accent": "#0078D7",
        "accent_secondary": "#1683DB",
        "row_hover": "#E5F3FF",
        "row_selected": "#CCE8FF",
        "row_selected_unfocused": "#D9D9D9",
        "progress_track": "#E6E6E6",
        "progress_border": "#BCBCBC",
        "progress_fill": "#06B025",
        "scrollbar_track": "#F0F0F0",
        "scrollbar_thumb": "#CDCDCD",
        "scrollbar_thumb_hover": "#A6A6A6",
        "scrollbar_thumb_pressed": "#606060",
        "metric_blue": "#0078D7",
        "metric_blue_bg": "#E5F1FB",
        "metric_purple": "#8764B8",
        "metric_purple_bg": "#F3EDF7",
        "metric_green": "#107C10",
        "metric_green_bg": "#DFF6DD",
        "metric_red": "#C42B1C",
        "metric_red_bg": "#FDE7E9",
        "metric_amber": "#9D5D00",
        "metric_amber_bg": "#FFF4CE",
        "nav_active_text": "#000000",
        "nav_idle_text": "#000000",
        "nav_indicator": "#0078D7",
        "nav_active_bg": "#CCE8FF",
        "log_info": "#6D6D6D",
        "log_success": "#107C10",
        "log_warning": "#9D5D00",
        "log_error": "#C42B1C",
        "terminal_bg": "#FFFFFF",
        "bg_sidebar": "#FFFFFF",
        "sidebar_border": "#D9D9D9",
        "sidebar_text_primary": "#000000",
        "sidebar_text_secondary": "#6D6D6D",
        "sidebar_text_muted": "#A0A0A0",
        "sidebar_bg_card": "#FFFFFF",
        "sidebar_bg_hover": "#E5F3FF",
        "sidebar_bg_list": "#FFFFFF",
        "sidebar_nav_active": "#CCE8FF",
        "sidebar_nav_hover": "#E5F3FF",
        "sidebar_nav_accent": "#0078D7",
        "bg_primary": "#F0F0F0",
        "bg_secondary": "#FFFFFF",
        "bg_sidebar_legacy": "#FFFFFF",
        "required_marker": "#C42B1C",
        "check_border": "#333333",
    },
    "dark": {
        "appearance_mode": "dark",
        "color_theme": _CTK_NAVY_THEME,
        "bg_app": "#202020",
        "bg_content": "#202020",
        "bg_card": "#2B2B2B",
        "bg_card_hover": "#333333",
        "bg_selection": "#094771",
        "bg_elevated": "#333333",
        "bg_input": "#2B2B2B",
        "bg_glass": "#2B2B2B",
        "bg_list": "#2B2B2B",
        "bg_toolbar": "#2B2B2B",
        "bg_menubar": "#2B2B2B",
        "bg_statusbar": "#202020",
        "bg_tooltip": "#2B2B2B",
        "bg_dialog": "#202020",
        "border": "#3F3F3F",
        "border_subtle": "#3F3F3F",
        "border_focus": "#4CC2FF",
        "border_entry": "#6B6B6B",
        "border_entry_hover": "#A0A0A0",
        "border_button": "#5A5A5A",
        "border_group": "#3F3F3F",
        "border_nav_selected": "#0078D7",
        "border_tooltip": "#5A5A5A",
        "border_default_btn": "#4CC2FF",
        "primary": "#0078D7",
        "primary_hover": "#1683DB",
        "primary_pressed": "#005A9E",
        "primary_muted": "#004E8C",
        "primary_glow": "#0078D744",
        "btn_fill": "#333333",
        "btn_hover_fill": "#3D3D3D",
        "btn_pressed_fill": "#004E8C",
        "btn_pressed_border": "#4CC2FF",
        "btn_disabled_fill": "#2B2B2B",
        "text_primary": "#FFFFFF",
        "text_secondary": "#C8C8C8",
        "text_muted": "#C8C8C8",
        "text_disabled": "#7A7A7A",
        "text_on_primary": "#FFFFFF",
        "text_link": "#4CC2FF",
        "text_link_hover": "#6CD0FF",
        "text_heading": "#4CC2FF",
        "success": "#6CCB5F",
        "success_muted": "#1E3A1C",
        "warning": "#FCE100",
        "warning_muted": "#3A3400",
        "error": "#FF99A4",
        "error_muted": "#3A1518",
        "info": "#4CC2FF",
        "info_muted": "#003A5C",
        "neutral": "#C8C8C8",
        "neutral_muted": "#2B2B2B",
        "background": "#202020",
        "surface": "#2B2B2B",
        "surface_raised": "#333333",
        "destructive_bg": "#3A1518",
        "destructive_hover": "#4A1C20",
        "destructive_text": "#FF99A4",
        "accent": "#0078D7",
        "accent_secondary": "#1683DB",
        "row_hover": "#333333",
        "row_selected": "#004E8C",
        "row_selected_unfocused": "#3D3D3D",
        "progress_track": "#3F3F3F",
        "progress_border": "#5A5A5A",
        "progress_fill": "#06B025",
        "scrollbar_track": "#202020",
        "scrollbar_thumb": "#5A5A5A",
        "scrollbar_thumb_hover": "#6B6B6B",
        "scrollbar_thumb_pressed": "#7A7A7A",
        "metric_blue": "#4CC2FF",
        "metric_blue_bg": "#003A5C",
        "metric_purple": "#B4A0FF",
        "metric_purple_bg": "#2A2040",
        "metric_green": "#6CCB5F",
        "metric_green_bg": "#1E3A1C",
        "metric_red": "#FF99A4",
        "metric_red_bg": "#3A1518",
        "metric_amber": "#FCE100",
        "metric_amber_bg": "#3A3400",
        "nav_active_text": "#FFFFFF",
        "nav_idle_text": "#C8C8C8",
        "nav_indicator": "#0078D7",
        "nav_active_bg": "#3D3D3D",
        "log_info": "#C8C8C8",
        "log_success": "#6CCB5F",
        "log_warning": "#FCE100",
        "log_error": "#FF99A4",
        "terminal_bg": "#1A1A1A",
        "bg_sidebar": "#202020",
        "sidebar_border": "#3F3F3F",
        "sidebar_text_primary": "#FFFFFF",
        "sidebar_text_secondary": "#C8C8C8",
        "sidebar_text_muted": "#7A7A7A",
        "sidebar_bg_card": "#2B2B2B",
        "sidebar_bg_hover": "#333333",
        "sidebar_bg_list": "#202020",
        "sidebar_nav_active": "#3D3D3D",
        "sidebar_nav_hover": "#333333",
        "sidebar_nav_accent": "#0078D7",
        "bg_primary": "#202020",
        "bg_secondary": "#2B2B2B",
        "bg_sidebar_legacy": "#202020",
        "required_marker": "#FF99A4",
        "check_border": "#C8C8C8",
    },
}

_SIDEBAR_FALLBACKS: dict[str, str] = {
    "bg_sidebar": "bg_sidebar",
    "bg_list": "bg_list",
    "bg_card": "bg_card",
    "bg_hover": "bg_card_hover",
    "border": "border",
    "text_primary": "text_primary",
    "text_secondary": "text_secondary",
    "text_muted": "text_muted",
    "nav_active": "nav_active_bg",
    "nav_hover": "bg_card_hover",
    "nav_accent": "nav_indicator",
}


class ThemeManager:
    """Manages Windows 10 theme switching and design tokens."""

    def __init__(
        self,
        initial: str | None = None,
        *,
        apply_appearance: bool = True,
    ) -> None:
        pref = initial or load_saved_theme_preference()
        self.preference = pref if pref in ("light", "dark", "system") else "system"
        resolved = resolve_theme_name(self.preference)
        self.current = resolved
        self.colors = THEMES[self.current]
        if apply_appearance:
            ctk.set_appearance_mode(self.colors["appearance_mode"])
            ctk.set_default_color_theme(self.colors["color_theme"])
            apply_default_font()
            try:
                ctk.set_widget_scaling(1.0)
            except Exception:
                pass

    @classmethod
    def classic_light(cls) -> "ThemeManager":
        """Light palette for the classic shell without changing global prefs."""
        return cls("light", apply_appearance=False)

    def toggle(self) -> str:
        nxt = "light" if self.current == "dark" else "dark"
        return self.set(nxt)

    @property
    def is_light(self) -> bool:
        return self.current == "light"

    def radius(self, key: str = "md") -> int:
        return RADIUS.get(key, RADIUS["md"])

    def spacing(self, key: str = "md") -> int:
        return SPACING.get(key, SPACING["md"])

    def type_scale(self, key: str) -> tuple[int, str]:
        return TYPE_SCALE.get(key, TYPE_SCALE["body"])

    def font(self, size: int, *, weight: str = "normal", mono: bool = False) -> ctk.CTkFont:
        """Segoe UI font. Sizes 7-10 are Windows points (9 = the standard 9pt UI font)."""
        family = MONO_FAMILY if mono else FONT_FAMILY
        return ctk.CTkFont(family=family, size=pt_to_px(size), weight=weight)

    def log_level_color(self, level: str) -> str:
        key = f"log_{level.lower()}"
        return self.colors.get(key, self.c("text_secondary"))

    def set(self, name: str) -> str:
        """Set explicit light/dark (also updates preference)."""
        if name not in THEMES:
            name = "light"
        self.preference = name
        self.current = name
        self.colors = THEMES[name]
        ctk.set_appearance_mode(self.colors["appearance_mode"])
        ctk.set_default_color_theme(self.colors["color_theme"])
        apply_default_font()
        save_theme_preference(name)
        return self.current

    def set_preference(self, preference: str) -> str:
        """Set Light / Dark / System preference and resolve the active palette."""
        pref = preference if preference in ("light", "dark", "system") else "system"
        self.preference = pref
        resolved = resolve_theme_name(pref)
        self.current = resolved
        self.colors = THEMES[resolved]
        ctk.set_appearance_mode(self.colors["appearance_mode"])
        ctk.set_default_color_theme(self.colors["color_theme"])
        apply_default_font()
        save_theme_preference(pref)
        return self.current

    def get(self, key: str) -> str:
        return self.colors.get(key, THEMES["light"].get(key, "#FFFFFF"))

    def c(self, key: str) -> str:
        return self.get(key)

    def sc(self, key: str) -> str:
        fallback = _SIDEBAR_FALLBACKS.get(key, key)
        return self.colors.get(f"sidebar_{key}", self.c(fallback))

    def scroll_kwargs(self) -> dict[str, str]:
        """Classic flat Windows scrollbar colors for CTkScrollableFrame."""
        return {
            "scrollbar_button_color": self.c("scrollbar_thumb"),
            "scrollbar_button_hover_color": self.c("scrollbar_thumb_hover"),
        }


def themed_scrollable_frame(parent, theme: "ThemeManager", **kwargs):
    """CTkScrollableFrame with theme-matched scrollbar (fixes light-gray dark-mode bars)."""
    import customtkinter as ctk

    opts = theme.scroll_kwargs()
    opts.update(kwargs)
    opts.setdefault("fg_color", "transparent")
    return ctk.CTkScrollableFrame(parent, **opts)


def _load_ui_prefs() -> dict:
    try:
        if THEME_PREF_PATH.exists():
            data = json.loads(THEME_PREF_PATH.read_text(encoding="utf-8"))
            if isinstance(data, dict):
                return data
    except (OSError, json.JSONDecodeError, TypeError):
        pass
    return {}


def _save_ui_prefs(data: dict) -> None:
    try:
        THEME_PREF_PATH.parent.mkdir(parents=True, exist_ok=True)
        THEME_PREF_PATH.write_text(json.dumps(data, indent=2), encoding="utf-8")
    except OSError:
        pass


def read_windows_apps_use_light_theme() -> bool | None:
    """Return True/False from AppsUseLightTheme, or None if unavailable."""
    try:
        import winreg

        key = winreg.OpenKey(
            winreg.HKEY_CURRENT_USER,
            r"Software\Microsoft\Windows\CurrentVersion\Themes\Personalize",
        )
        try:
            value, _ = winreg.QueryValueEx(key, "AppsUseLightTheme")
            return bool(int(value))
        finally:
            winreg.CloseKey(key)
    except Exception:
        return None


def resolve_theme_name(preference: str) -> str:
    """Map light/dark/system preference to an active THEMES key."""
    if preference == "light":
        return "light"
    if preference == "dark":
        return "dark"
    apps_light = read_windows_apps_use_light_theme()
    if apps_light is None:
        return "light"
    return "light" if apps_light else "dark"


def load_saved_theme_preference() -> str:
    data = _load_ui_prefs()
    pref = str(data.get("theme_preference") or data.get("theme") or "system").lower()
    if pref in ("light", "dark", "system"):
        return pref
    return "system"


def load_saved_theme() -> str:
    """Resolved active palette (light/dark). Kept for older callers."""
    return resolve_theme_name(load_saved_theme_preference())


def save_theme(name: str) -> None:
    save_theme_preference(name)


def save_theme_preference(preference: str) -> None:
    pref = preference if preference in ("light", "dark", "system") else "system"
    data = _load_ui_prefs()
    data["theme_preference"] = pref
    data["theme"] = resolve_theme_name(pref)
    _save_ui_prefs(data)


def set_process_dpi_awareness() -> None:
    """Make text sharp at 125%/150% scaling on Windows."""
    try:
        import ctypes

        ctypes.windll.shcore.SetProcessDpiAwareness(1)
    except Exception:
        try:
            import ctypes

            ctypes.windll.user32.SetProcessDPIAware()
        except Exception:
            pass


def apply_immersive_dark_titlebar(window, *, dark: bool) -> None:
    """Windows 10/11 immersive dark title bar via DwmSetWindowAttribute."""
    try:
        import ctypes

        hwnd = int(window.winfo_id())
        value = ctypes.c_int(1 if dark else 0)
        dwm = ctypes.windll.dwmapi
        # 20 = DWMWA_USE_IMMERSIVE_DARK_MODE (Win10 1903+); 19 = older builds.
        for attr in (20, 19):
            try:
                dwm.DwmSetWindowAttribute(hwnd, attr, ctypes.byref(value), ctypes.sizeof(value))
                break
            except Exception:
                continue
    except Exception:
        pass


def load_last_username() -> str:
    return str(_load_ui_prefs().get("last_username", "")).strip()


def save_last_username(username: str) -> None:
    name = username.strip()
    if not name:
        return
    data = _load_ui_prefs()
    data["last_username"] = name
    _save_ui_prefs(data)


def load_last_password() -> str:
    return str(_load_ui_prefs().get("last_password", ""))


def save_last_credentials(username: str, password: str) -> None:
    name = username.strip()
    if not name:
        return
    data = _load_ui_prefs()
    data["last_username"] = name
    data["last_password"] = password
    data["remember_password"] = True
    _save_ui_prefs(data)


def load_remember_password() -> bool:
    return bool(_load_ui_prefs().get("remember_password", True))


def clear_last_password() -> None:
    data = _load_ui_prefs()
    data.pop("last_password", None)
    data["remember_password"] = False
    _save_ui_prefs(data)


def load_sidebar_collapsed() -> bool:
    return bool(_load_ui_prefs().get("sidebar_collapsed", False))


def save_sidebar_collapsed(collapsed: bool) -> None:
    data = _load_ui_prefs()
    data["sidebar_collapsed"] = bool(collapsed)
    _save_ui_prefs(data)


def load_sidebar_width(default: int = 232) -> int:
    try:
        width = int(_load_ui_prefs().get("sidebar_width", default))
    except (TypeError, ValueError):
        width = default
    return max(180, min(400, width))


def save_sidebar_width(width: int) -> None:
    data = _load_ui_prefs()
    data["sidebar_width"] = int(max(180, min(400, width)))
    _save_ui_prefs(data)


def load_last_backup_path() -> str:
    return str(_load_ui_prefs().get("last_backup_path", "")).strip()


def save_last_backup_path(path: str) -> None:
    value = path.strip()
    if not value:
        return
    data = _load_ui_prefs()
    data["last_backup_path"] = value
    _save_ui_prefs(data)
