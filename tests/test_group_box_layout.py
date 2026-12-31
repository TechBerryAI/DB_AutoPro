"""Group box captions stay clear of the controls inside the border."""

import pytest

ctk = pytest.importorskip("customtkinter")

from desktop.theme import ThemeManager  # noqa: E402
from desktop.views.postgres_patch_view import PostgresPatchView  # noqa: E402
from desktop.win_widgets import WinGroupBox  # noqa: E402


def _groups(widget):
    if isinstance(widget, WinGroupBox):
        yield widget
    for child in widget.winfo_children():
        yield from _groups(child)


def test_patch_page_captions_do_not_cover_controls():
    from tests.tk_root import create_tk_root

    root = create_tk_root()
    try:
        view = PostgresPatchView(root, ThemeManager(), lambda *_: None)
        view.pack(fill="both", expand=True)
        root.update_idletasks()
        root.update()

        checked = 0
        for group in _groups(view):
            caption = getattr(group, "_caption", None)
            children = [child for child in group.body.winfo_children() if child.winfo_ismapped()]
            if caption is None or not children:
                continue
            checked += 1
            caption_bottom = caption.winfo_rooty() + caption.winfo_height()
            content_top = min(child.winfo_rooty() for child in children)
            content_bottom = max(child.winfo_rooty() + child.winfo_height() for child in children)
            box_bottom = group._box.winfo_rooty() + group._box.winfo_height()
            assert content_top >= caption_bottom, group._title
            assert content_bottom <= box_bottom, group._title
            # Default CTkLabel height is 28; the caption must stay close to the text.
            assert caption.winfo_height() < caption.winfo_reqheight() + 8
            assert caption.cget("height") < 28
        assert checked >= 6
    finally:
        root.destroy()
