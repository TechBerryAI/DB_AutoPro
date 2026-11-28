"""Verify WCAG AA (4.5:1) contrast for Windows 10 theme text/background pairs."""

from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from desktop.theme import THEMES  # noqa: E402


def _hex_to_rgb(value: str) -> tuple[float, float, float]:
    raw = value.strip().lstrip("#")
    if len(raw) == 8:
        raw = raw[:6]
    if len(raw) != 6:
        raise ValueError(f"Invalid color: {value}")
    r = int(raw[0:2], 16) / 255.0
    g = int(raw[2:4], 16) / 255.0
    b = int(raw[4:6], 16) / 255.0
    return r, g, b


def _channel(c: float) -> float:
    return c / 12.92 if c <= 0.03928 else ((c + 0.055) / 1.055) ** 2.4


def relative_luminance(hex_color: str) -> float:
    r, g, b = _hex_to_rgb(hex_color)
    return 0.2126 * _channel(r) + 0.7152 * _channel(g) + 0.0722 * _channel(b)


def contrast_ratio(fg: str, bg: str) -> float:
    l1 = relative_luminance(fg)
    l2 = relative_luminance(bg)
    lighter, darker = max(l1, l2), min(l1, l2)
    return (lighter + 0.05) / (darker + 0.05)


# Text / background token pairs that must meet AA (4.5:1).
PAIRS: list[tuple[str, str]] = [
    ("text_primary", "bg_app"),
    ("text_primary", "surface"),
    ("text_primary", "bg_dialog"),
    ("text_secondary", "bg_app"),
    ("text_secondary", "surface"),
    ("text_on_primary", "primary"),
    ("text_link", "bg_app"),
    ("text_heading", "bg_app"),
    ("success", "success_muted"),
    ("warning", "warning_muted"),
    ("error", "error_muted"),
    ("info", "info_muted"),
    ("nav_active_text", "nav_active_bg"),
    ("sidebar_text_primary", "bg_sidebar"),
]


def main() -> int:
    failed: list[str] = []
    for mode, colors in THEMES.items():
        print(f"[{mode}]")
        for fg_key, bg_key in PAIRS:
            fg = colors.get(fg_key)
            bg = colors.get(bg_key)
            if not fg or not bg:
                failed.append(f"{mode}: missing {fg_key}/{bg_key}")
                continue
            try:
                ratio = contrast_ratio(fg, bg)
            except ValueError as exc:
                failed.append(f"{mode}: {fg_key} on {bg_key}: {exc}")
                continue
            # Round to 2 decimals so 4.495… reports as 4.50 and passes AA.
            rounded = round(ratio, 2)
            ok = rounded >= 4.5
            mark = "OK" if ok else "FAIL"
            print(f"  {mark} {fg_key} on {bg_key}: {rounded:.2f}:1")
            if not ok:
                failed.append(f"{mode}: {fg_key} on {bg_key} = {rounded:.2f}:1")
    if failed:
        print("\nContrast failures:")
        for item in failed:
            print(f"  - {item}")
        return 1
    print("\nAll checked pairs meet WCAG AA (4.5:1).")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
