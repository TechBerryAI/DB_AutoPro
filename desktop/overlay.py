"""Single overlay implementation: modal, drawer, stepper, and toast.

Pages should call these instead of building a second dialog stack.
"""

from __future__ import annotations

from typing import Callable

import customtkinter as ctk
import tkinter as tk

from desktop.design_system import danger_button, ghost_button, primary_button, role_font, secondary_button
from desktop.theme import ThemeManager
from desktop.window_icon import schedule_window_icon


def _dialog_theme(theme: ThemeManager) -> ThemeManager:
    """Dialogs always use the Windows light palette, even when the app pref is dark."""
    if getattr(theme, "is_light", True):
        return theme
    return ThemeManager.classic_light()


def _center(window: ctk.CTkToplevel, width: int, height: int) -> None:
    window.update_idletasks()
    screen_w = window.winfo_screenwidth()
    screen_h = window.winfo_screenheight()
    x = max(0, (screen_w - width) // 2)
    y = max(0, (screen_h - height) // 2)
    window.geometry(f"{width}x{height}+{x}+{y}")


class Modal(ctk.CTkToplevel):
    """Small blocking dialog. Esc cancels. Enter confirms when confirm_on_enter is set."""

    def __init__(
        self,
        master,
        theme: ThemeManager,
        *,
        title: str,
        width: int = 440,
        height: int = 220,
    ) -> None:
        # Recorded before CTkToplevel.__init__, which schedules title-bar callbacks.
        self._after_ids: list[str] = []
        self._closing = False
        super().__init__(master)
        theme = _dialog_theme(theme)
        self.theme = theme
        self.title(title)
        self.resizable(False, False)
        self.configure(fg_color=theme.c("bg_dialog"))
        schedule_window_icon(self)
        self.transient(master)
        self.protocol("WM_DELETE_WINDOW", self._on_close)
        self.bind("<Escape>", lambda _e=None: self._on_close())
        _center(self, width, height)
        self.grid_columnconfigure(0, weight=1)
        self.body = ctk.CTkFrame(self, fg_color=theme.c("bg_dialog"), corner_radius=0)
        self.body.grid(row=0, column=0, sticky="nsew", padx=theme.spacing("md"), pady=theme.spacing("md"))
        self.body.grid_columnconfigure(0, weight=1)
        self.after(10, self._focus)

    def after(self, ms, func=None, *args):
        """Keep title-bar and focus callbacks from running after the dialog is closed."""
        if func is None:
            return super().after(ms)

        def wrapped(*call_args, **call_kwargs):
            try:
                if self._closing or not self.winfo_exists():
                    return None
            except tk.TclError:
                return None
            try:
                return func(*call_args, **call_kwargs)
            except tk.TclError:
                return None

        job = super().after(ms, wrapped, *args)
        self._after_ids.append(job)
        return job

    def _cancel_afters(self) -> None:
        for job in list(self._after_ids):
            try:
                super().after_cancel(job)
            except tk.TclError:
                pass
        self._after_ids.clear()

    def _focus(self) -> None:
        if self._closing:
            return
        try:
            if not self.winfo_exists():
                return
            self.grab_set()
            self.focus_force()
        except tk.TclError:
            pass
        except Exception:
            pass

    def _on_close(self) -> None:
        if self._closing:
            return
        self._closing = True
        self._cancel_afters()
        try:
            self.grab_release()
        except tk.TclError:
            pass
        except Exception:
            pass
        try:
            if self.winfo_exists():
                super().destroy()
        except tk.TclError:
            pass

    def destroy(self) -> None:
        self._on_close()


def confirm(
    master,
    theme: ThemeManager,
    *,
    title: str,
    message: str,
    confirm_text: str = "Confirm",
    cancel_text: str = "Cancel",
    on_confirm: Callable | None = None,
    on_cancel: Callable | None = None,
    destructive: bool = False,
    confirm_fg: str | None = None,
    confirm_hover: str | None = None,
    cancel_fg: str | None = None,
    height: int = 200,
) -> Modal:
    theme = _dialog_theme(theme)
    dialog = Modal(master, theme, title=title, height=max(180, int(height)))
    ctk.CTkLabel(
        dialog.body,
        text=title,
        font=theme.font(15),
        text_color=theme.c("text_heading"),
        anchor="w",
    ).grid(row=0, column=0, columnspan=2, sticky="ew")
    ctk.CTkLabel(
        dialog.body,
        text=message,
        font=theme.font(9),
        text_color=theme.c("text_primary"),
        wraplength=380,
        justify="left",
        anchor="w",
    ).grid(row=1, column=0, columnspan=2, sticky="ew", pady=(theme.spacing("sm"), theme.spacing("lg")))

    close_dialog = dialog._on_close

    def _accept() -> None:
        close_dialog()
        if on_confirm:
            on_confirm()

    def _reject() -> None:
        close_dialog()
        if on_cancel:
            on_cancel()
    dialog.protocol("WM_DELETE_WINDOW", _reject)
    dialog.bind("<Escape>", lambda _e=None: _reject())
    dialog.bind("<Return>", lambda _e=None: _accept())

    actions = ctk.CTkFrame(dialog.body, fg_color="transparent")
    actions.grid(row=2, column=0, columnspan=2, sticky="e")
    from desktop.win_widgets import win_button, win_default_button

    if destructive:
        btn = win_button(actions, theme, text=confirm_text, command=_accept, width=90)
        btn.configure(text_color=theme.c("error"))
    else:
        btn = win_default_button(actions, theme, text=confirm_text, command=_accept, width=90)
    btn.pack(side="left", padx=(0, 6))
    if cancel_text:
        cancel_btn = win_button(actions, theme, text=cancel_text, command=_reject, width=75)
        cancel_btn.pack(side="left")
    return dialog


def detail_panel(
    master,
    theme: ThemeManager,
    *,
    title: str,
    subtitle: str = "",
    body: Callable | None = None,
    width: int = 520,
    accent: str | None = None,
) -> Modal:
    """Centred detail dialog. body(container) fills the scroll area."""
    theme = _dialog_theme(theme)
    dialog = Modal(master, theme, title=title, width=width, height=420)
    dialog.resizable(True, True)
    ctk.CTkLabel(
        dialog.body,
        text=title,
        font=role_font(theme, "section"),
        text_color=accent or theme.c("text_primary"),
        anchor="w",
    ).pack(anchor="w")
    if subtitle:
        ctk.CTkLabel(
            dialog.body,
            text=subtitle,
            font=role_font(theme, "metadata"),
            text_color=theme.c("text_muted"),
            anchor="w",
        ).pack(anchor="w", pady=(theme.spacing("xs"), theme.spacing("sm")))
    content = ctk.CTkFrame(dialog.body, fg_color="transparent")
    content.pack(fill="both", expand=True)
    if body:
        body(content)
    return dialog


def make_clickable(
    widget,
    theme: ThemeManager,
    command: Callable,
    *,
    hover_border: str | None = None,
) -> None:
    """Make a card clickable. Hover stays steady while the pointer is over it.

    Enter/Leave fire when the pointer crosses from the card onto its labels,
    which used to flash the border. Only drop the hover once the pointer
    is actually outside the card.
    """
    normal = theme.c("border")
    hover = hover_border or theme.c("border_focus")

    def _pointer_inside() -> bool:
        try:
            px, py = widget.winfo_pointerxy()
            x, y = widget.winfo_rootx(), widget.winfo_rooty()
            return x <= px < x + widget.winfo_width() and y <= py < y + widget.winfo_height()
        except Exception:
            return False

    def _enter(_event=None) -> None:
        if widget.winfo_exists():
            widget.configure(border_color=hover)

    def _leave(_event=None) -> None:
        if not widget.winfo_exists():
            return
        if _pointer_inside():
            return
        widget.configure(border_color=normal)

    def _click(_event=None) -> None:
        command()

    def _bind_clicks(node) -> None:
        try:
            node.configure(cursor="hand2")
        except Exception:
            pass
        node.bind("<Button-1>", _click)
        node.bind("<Enter>", _enter)
        node.bind("<Leave>", _leave)
        for child in node.winfo_children():
            _bind_clicks(child)

    _bind_clicks(widget)


def alert(
    master,
    theme: ThemeManager,
    *,
    title: str,
    message: str,
    button_text: str = "OK",
    height: int = 280,
    success: bool = False,
    disconnect: bool = False,
    info: bool = False,
) -> Modal:
    """Simple OK dialog (white textbox-style popup) for connect/disconnect notices.

    Always uses a white surface so the dialog stays readable in the classic shell
    even when the app theme preference is dark.
    Connect success → green; disconnect → orange/red; errors → red.
    """
    theme = _dialog_theme(theme)
    dialog = Modal(master, theme, title=title, width=460, height=max(220, int(height)))
    # Windows dialog surface (tokenized — light content box).
    try:
        dialog.configure(fg_color=theme.c("bg_dialog"))
    except Exception:
        pass

    if disconnect:
        title_color = theme.c("error")
        body_ink = theme.c("text_primary")
        tone_btn = "error"
    elif success:
        title_color = theme.c("success")
        body_ink = theme.c("text_primary")
        tone_btn = "success"
    elif info:
        title_color = theme.c("primary")
        body_ink = theme.c("text_primary")
        tone_btn = "info"
    else:
        title_color = theme.c("error")
        body_ink = theme.c("text_secondary")
        tone_btn = "error"

    ctk.CTkLabel(
        dialog.body,
        text=title,
        font=role_font(theme, "section"),
        text_color=title_color,
        anchor="w",
    ).grid(row=0, column=0, sticky="ew")

    # Scrollable text area so long connect/SSH messages stay readable.
    box = ctk.CTkTextbox(
        dialog.body,
        height=max(110, int(height) - 130),
        font=role_font(theme, "body"),
        fg_color=theme.c("surface"),
        text_color=body_ink,
        border_width=1,
        border_color=theme.c("border_entry"),
        corner_radius=0,
        wrap="word",
        activate_scrollbars=True,
    )
    box.grid(row=1, column=0, sticky="nsew", pady=(theme.spacing("sm"), theme.spacing("lg")))
    box.insert("1.0", message)
    box.configure(state="disabled")
    dialog.body.grid_rowconfigure(1, weight=1)

    def _close() -> None:
        dialog._on_close()

    dialog.protocol("WM_DELETE_WINDOW", _close)
    dialog.bind("<Escape>", lambda _e=None: _close())
    dialog.bind("<Return>", lambda _e=None: _close())

    actions = ctk.CTkFrame(dialog.body, fg_color="transparent")
    actions.grid(row=2, column=0, sticky="e")
    btn = primary_button(actions, theme, text=button_text, command=_close)
    if tone_btn == "success":
        btn.configure(
            fg_color=theme.c("btn_fill"),
            hover_color=theme.c("success_muted"),
            border_color=theme.c("success"),
            text_color=theme.c("success"),
        )
    elif tone_btn == "error" and disconnect:
        btn.configure(
            fg_color=theme.c("btn_fill"),
            hover_color=theme.c("error_muted"),
            border_color=theme.c("error"),
            text_color=theme.c("error"),
        )
    btn.pack(side="left")
    return dialog


class Drawer(ctk.CTkFrame):
    """Right-side detail panel. Non-modal: the page stays visible beside it."""

    def __init__(self, master, theme: ThemeManager, *, width: int = 360) -> None:
        super().__init__(
            master,
            width=width,
            fg_color=theme.c("surface"),
            border_width=1,
            border_color=theme.c("border"),
            corner_radius=0,
        )
        self.theme = theme
        self._width = width
        self.grid_propagate(False)
        self.header = ctk.CTkFrame(self, fg_color="transparent")
        self.header.pack(fill="x", padx=theme.spacing("lg"), pady=(theme.spacing("lg"), theme.spacing("sm")))
        self.title_label = ctk.CTkLabel(
            self.header,
            text="",
            font=role_font(theme, "section"),
            text_color=theme.c("text_primary"),
            anchor="w",
        )
        self.title_label.pack(side="left", fill="x", expand=True)
        ghost_button(self.header, theme, text="Close", command=self.close).pack(side="right")
        self.body = ctk.CTkFrame(self, fg_color="transparent")
        self.body.pack(fill="both", expand=True, padx=theme.spacing("lg"), pady=(0, theme.spacing("lg")))
        self._esc_binding: str | None = None

    def open(self, title: str) -> None:
        self.title_label.configure(text=title)
        if not self.winfo_manager():
            self.pack(side="right", fill="y")
        top = self.winfo_toplevel()
        self._esc_binding = top.bind("<Escape>", lambda _e: self.close(), add="+")

    def close(self) -> None:
        if self.winfo_manager():
            self.pack_forget()
        if self._esc_binding:
            try:
                self.winfo_toplevel().unbind("<Escape>", self._esc_binding)
            except Exception:
                pass
            self._esc_binding = None


class Stepper(ctk.CTkFrame):
    """Horizontal step labels for a wizard. Call set_step to mark progress."""

    def __init__(self, master, theme: ThemeManager, steps: list[str]) -> None:
        super().__init__(master, fg_color="transparent")
        self.theme = theme
        self._labels: list[ctk.CTkLabel] = []
        for index, name in enumerate(steps):
            label = ctk.CTkLabel(
                self,
                text=f"{index + 1}. {name}",
                font=role_font(theme, "label"),
                text_color=theme.c("text_muted"),
            )
            label.pack(side="left", padx=(0, theme.spacing("lg")))
            self._labels.append(label)
        self.set_step(0)

    def set_step(self, index: int) -> None:
        for position, label in enumerate(self._labels):
            if position == index:
                label.configure(text_color=self.theme.c("primary"))
            elif position < index:
                label.configure(text_color=self.theme.c("text_secondary"))
            else:
                label.configure(text_color=self.theme.c("text_muted"))


class Toast(ctk.CTkFrame):
    """Short status line. Removes itself after a few seconds."""

    def __init__(self, master, theme: ThemeManager, message: str, *, tone: str = "info") -> None:
        color = theme.c("info") if tone == "info" else theme.c(tone if tone in ("success", "warning", "error") else "text_primary")
        super().__init__(
            master,
            fg_color=theme.c("surface_raised"),
            corner_radius=theme.radius("md"),
            border_width=1,
            border_color=theme.c("border"),
        )
        ctk.CTkLabel(
            self,
            text=message,
            font=role_font(theme, "body"),
            text_color=color,
        ).pack(padx=theme.spacing("lg"), pady=theme.spacing("sm"))
        self.pack(anchor="e", padx=theme.spacing("lg"), pady=theme.spacing("sm"))
        self.after(4000, self._dismiss)

    def _dismiss(self) -> None:
        if self.winfo_exists():
            self.destroy()
