"""Embeddable, theme-aware database connection panel for the Servers view."""

from __future__ import annotations

import threading
from typing import Callable

import customtkinter as ctk

from backend.models.schemas import DatabaseType
from desktop.connection import ConnectionResult, DB_DEFAULTS, coerce_db_type_for_port, test_connection
from desktop.connection_store import SavedServer, load_saved_servers, remove_server, upsert_server
from desktop.db_icons import DB_ICON_META
from desktop.ui_helpers import confirm
from desktop.theme import ThemeManager, themed_scrollable_frame

SIDEBAR_WIDTH = 280
ENTRY_HEIGHT = 28
ICON_TILE = 88
SHOW_SAVED_CONNECTIONS_SIDEBAR = False

# Windows 11 Control Panel palette — Servers page only (UI chrome; backends unchanged).
WIN_BG = "#FFFFFF"
WIN_CONTENT = "#FFFFFF"
WIN_BORDER = "#D0D0D0"
WIN_NAV = "#F3F3F3"
WIN_TAB = "#F3F3F3"
WIN_TAB_ACTIVE = "#FFFFFF"
WIN_TEXT = "#000000"
WIN_MUTED = "#5C5C5C"
WIN_BTN = "#E1E1E1"
WIN_BTN_BORDER = "#ADADAD"
WIN_BTN_HOVER = "#D0D0D0"
WIN_GROUP = "#D0D0D0"
WIN_HOVER = "#E5F3FF"
WIN_SELECTED = "#CCE8FF"
WIN_ACCENT = "#0078D7"
WIN_FONT = ("Segoe UI", 11)
WIN_FONT_BOLD = ("Segoe UI", 11, "bold")
WIN_FONT_TITLE = ("Segoe UI", 12, "bold")
WIN_FONT_SMALL = ("Segoe UI", 10)

# Control Panel home icons (engine + category applets).
CP_CATEGORIES: list[tuple[str, str, str, str]] = [
    # key, title, subtitle, color
    ("Saved", "Saved connections", "Open or delete saved profiles", "#8764B8"),
    ("Tools", "Tools and Help", "Test connection and button guide", "#C239B3"),
]

# Saved-connection grouping order in the Servers sidebar (3rd panel).
SERVER_SUBCATEGORIES: list[tuple[DatabaseType, str]] = [
    (DatabaseType.POSTGRESQL, "PostgreSQL"),
    (DatabaseType.MYSQL, "MySQL"),
    (DatabaseType.MONGODB, "MongoDB"),
    (DatabaseType.MSSQL, "MSSQL"),
    (DatabaseType.ORACLE, "Oracle"),
]

ENGINE_DESCRIPTIONS: dict[DatabaseType, str] = {
    DatabaseType.POSTGRESQL: "Load PostgreSQL client defaults (port 5432)",
    DatabaseType.MYSQL: "Load MySQL client defaults (port 3306)",
    DatabaseType.MONGODB: "Load MongoDB client defaults (port 27017)",
    DatabaseType.MSSQL: "Load SQL Server client defaults (port 1433)",
    DatabaseType.ORACLE: "Load Oracle client defaults (port 1521)",
}


class ConnectionPanel(ctk.CTkFrame):
    """Inline connection manager — saved targets sidebar + configuration form."""

    def __init__(
        self,
        master,
        theme: ThemeManager,
        *,
        on_connect_success: Callable[[ConnectionResult], None] | None = None,
        disconnect_callback: Callable[[], None] | None = None,
        on_saved_servers_changed: Callable[[str | None], None] | None = None,
        log_callback: Callable[[str, str], None] | None = None,
        **kwargs,
    ) -> None:
        super().__init__(master, fg_color=WIN_BG, **kwargs)
        self.theme = theme
        self.on_connect_success = on_connect_success
        self.disconnect_callback = disconnect_callback
        self.on_saved_servers_changed = on_saved_servers_changed
        self.log_callback = log_callback
        self._db_type_var = ctk.StringVar(value=DatabaseType.POSTGRESQL.value)
        self._connecting = False
        self._testing = False
        self._selected_saved: str | None = None
        self._saved_list_buttons: dict[str, ctk.CTkFrame] = {}
        self._db_type_tiles: dict[str, ctk.CTkFrame] = {}
        self._db_type_radios: dict[str, ctk.CTkRadioButton] = {}
        self._tab_buttons: dict[str, ctk.CTkButton] = {}
        self._tab_pages: dict[str, ctk.CTkFrame] = {}
        self._active_tab = "General"
        self._password_visible = False
        self._linux_password_visible = False
        self._servers_filter: str = "all"
        self._active_session: ConnectionResult | None = None
        self._form_dirty = False

        self.grid_rowconfigure(0, weight=1)
        if SHOW_SAVED_CONNECTIONS_SIDEBAR:
            self.grid_columnconfigure(1, weight=1)
            self._build_sidebar()
        else:
            self.grid_columnconfigure(0, weight=1)
            self._init_sidebar_stubs()
        self._build_main_panel()
        self.bind("<Return>", lambda _e: self._on_connect())
        self._refresh_saved_list()
        # Initial blank form — do not notify parent (would clear active saved selection on view rebuild).
        self._select_db_type(DatabaseType.POSTGRESQL, load_saved=False, notify=False)

    def _init_sidebar_stubs(self) -> None:
        """Hidden placeholders so save/load logic keeps working without the sidebar UI."""
        self.saved_list = ctk.CTkFrame(self)
        self._session_frame = ctk.CTkFrame(self)
        self._session_label = ctk.CTkLabel(self._session_frame, text="")
        self._disconnect_btn = ctk.CTkButton(
            self._session_frame,
            text="Disconnect",
            command=self._on_disconnect,
        )
        self._actions_footer = ctk.CTkFrame(self)

    def _sidebar_bg(self) -> str:
        return self.theme.sc("bg_sidebar") if self.theme.is_light else self.theme.c("bg_sidebar")

    def _sidebar_item_bg(self) -> str:
        return self.theme.sc("sidebar_bg_card") if self.theme.is_light else self.theme.c("bg_elevated")

    def _sidebar_muted(self) -> str:
        return self.theme.sc("text_muted") if self.theme.is_light else self.theme.c("text_muted")

    def _sidebar_secondary(self) -> str:
        return self.theme.sc("text_secondary") if self.theme.is_light else self.theme.c("text_secondary")

    def _sidebar_text(self) -> str:
        return self.theme.sc("text_primary") if self.theme.is_light else self.theme.c("text_primary")

    def _sidebar_hover(self) -> str:
        return self.theme.sc("sidebar_bg_hover") if self.theme.is_light else self.theme.c("bg_card_hover")

    def _sidebar_footer_bg(self) -> str:
        return self.theme.sc("bg_list") if self.theme.is_light else self.theme.c("bg_elevated")

    def _sidebar_border(self) -> str:
        return self.theme.sc("border") if self.theme.is_light else self.theme.c("border_subtle")

    def _log(self, message: str, level: str = "INFO") -> None:
        if self.log_callback:
            self.log_callback(message, level)

    def _build_sidebar(self) -> None:
        sidebar = ctk.CTkFrame(self, width=SIDEBAR_WIDTH, corner_radius=0, fg_color=self._sidebar_bg())
        sidebar.grid(row=0, column=0, sticky="nsew")
        sidebar.grid_propagate(False)

        body = ctk.CTkFrame(sidebar, fg_color="transparent")
        body.pack(fill="both", expand=True)

        # Top: label + new connection
        top = ctk.CTkFrame(body, fg_color="transparent")
        top.pack(fill="x", padx=16, pady=(20, 0))

        ctk.CTkLabel(
            top,
            text="SAVED CONNECTIONS",
            font=ctk.CTkFont(size=11, weight="bold"),
            text_color=self._sidebar_muted(),
        ).pack(anchor="w", pady=(0, 10))

        ctk.CTkButton(
            top,
            text="+  New Connection",
            height=36,
            fg_color=self._sidebar_item_bg(),
            hover_color=self._sidebar_hover(),
            anchor="center",
            command=self._new_connection,
        ).pack(fill="x", pady=(0, 12))

        # Server rows — height follows content (scrolls when many servers)
        self.saved_list = themed_scrollable_frame(body, self.theme, height=120)
        self.saved_list.pack(fill="x", padx=12, pady=(0, 4))

        # Active session strip (shown when connected)
        self._session_frame = ctk.CTkFrame(
            body,
            fg_color=self._sidebar_item_bg(),
            corner_radius=8,
            border_width=1,
            border_color=self._sidebar_border(),
        )
        session_inner = ctk.CTkFrame(self._session_frame, fg_color="transparent")
        session_inner.pack(fill="x", padx=12, pady=10)

        self._session_label = ctk.CTkLabel(
            session_inner,
            text="",
            font=ctk.CTkFont(size=11),
            text_color=self._sidebar_secondary(),
            anchor="w",
            justify="left",
            wraplength=SIDEBAR_WIDTH - 48,
        )
        self._session_label.pack(fill="x", pady=(0, 8))

        self._disconnect_btn = ctk.CTkButton(
            session_inner,
            text="Disconnect",
            height=32,
            fg_color="#7f1d1d",
            hover_color="#ef4444",
            text_color="#fecaca",
            command=self._on_disconnect,
        )
        self._disconnect_btn.pack(fill="x")

        # Connection actions directly under server rows
        self._actions_footer = ctk.CTkFrame(
            body,
            fg_color=self._sidebar_footer_bg(),
            corner_radius=0,
            border_width=1,
            border_color=self._sidebar_border(),
        )
        self._actions_footer.pack(fill="x", padx=0, pady=(8, 0))

        footer_inner = ctk.CTkFrame(self._actions_footer, fg_color="transparent")
        footer_inner.pack(fill="x", padx=16, pady=(14, 16))

        ctk.CTkLabel(
            footer_inner,
            text="CONNECTION ACTIONS",
            font=ctk.CTkFont(size=10, weight="bold"),
            text_color=self._sidebar_muted(),
        ).pack(anchor="w", pady=(0, 10))

        ctk.CTkButton(
            footer_inner,
            text="💾  Save Connection",
            height=38,
            corner_radius=8,
            fg_color=self._sidebar_item_bg(),
            hover_color=self._sidebar_hover(),
            anchor="center",
            font=ctk.CTkFont(size=13, weight="bold"),
            command=self._save_server,
        ).pack(fill="x", pady=(0, 8))

        ctk.CTkButton(
            footer_inner,
            text="🗑  Delete Connection",
            height=38,
            corner_radius=8,
            fg_color="#b91c1c",
            hover_color="#dc2626",
            text_color="#ffffff",
            anchor="center",
            font=ctk.CTkFont(size=13, weight="bold"),
            command=self._remove_saved,
        ).pack(fill="x")

        ctk.CTkFrame(body, fg_color="transparent").pack(fill="both", expand=True)

    def _win_button(
        self,
        parent,
        *,
        text: str,
        command,
        width: int = 88,
        height: int = 28,
    ) -> ctk.CTkButton:
        return ctk.CTkButton(
            parent,
            text=text,
            width=width,
            height=height,
            corner_radius=2,
            fg_color=WIN_BTN,
            hover_color=WIN_BTN_HOVER,
            border_width=1,
            border_color=WIN_BTN_BORDER,
            text_color=WIN_TEXT,
            font=ctk.CTkFont(family="Segoe UI", size=11),
            command=command,
        )

    def _group_box(self, parent, title: str, *, expand: bool = True) -> ctk.CTkFrame:
        """Windows-style group box (single thin border + title caption)."""
        wrap = ctk.CTkFrame(parent, fg_color=WIN_CONTENT, corner_radius=0)
        wrap.pack(fill="x" if not expand else "both", expand=expand, padx=12, pady=(12, 8))

        # Caption sits on the top border like a classic Win32 LabelFrame.
        caption = ctk.CTkLabel(
            wrap,
            text=f"  {title}  ",
            font=ctk.CTkFont(family="Segoe UI", size=11),
            text_color=WIN_TEXT,
            fg_color=WIN_CONTENT,
        )
        caption.place(x=10, y=0, anchor="nw")

        box = ctk.CTkFrame(
            wrap,
            fg_color=WIN_CONTENT,
            corner_radius=0,
            border_width=1,
            border_color=WIN_GROUP,
        )
        box.pack(fill="both", expand=True, padx=0, pady=(8, 0))
        body = ctk.CTkFrame(box, fg_color=WIN_CONTENT, corner_radius=0)
        body.pack(fill="both", expand=True, padx=12, pady=(16, 12))
        return body

    def _build_main_panel(self) -> None:
        """Windows 11 Control Panel–style shell for the Servers page (UI only)."""
        main = ctk.CTkFrame(self, fg_color=WIN_BG, corner_radius=0)
        main.grid(
            row=0,
            column=1 if SHOW_SAVED_CONNECTIONS_SIDEBAR else 0,
            sticky="nsew",
            padx=0,
            pady=0,
        )
        main.grid_columnconfigure(0, weight=1)
        main.grid_rowconfigure(2, weight=1)

        # Title (like "All Control Panel Items")
        title = ctk.CTkFrame(main, fg_color=WIN_BG, corner_radius=0, height=30)
        title.grid(row=0, column=0, sticky="ew", padx=10, pady=(8, 0))
        self._page_title = ctk.CTkLabel(
            title,
            text="All Control Panel Items",
            font=ctk.CTkFont(family="Segoe UI", size=14, weight="bold"),
            text_color=WIN_TEXT,
            anchor="w",
        )
        self._page_title.pack(side="left")
        ctk.CTkLabel(
            title,
            text="Server Configuration",
            font=ctk.CTkFont(family="Segoe UI", size=11),
            text_color=WIN_MUTED,
            anchor="e",
        ).pack(side="right")

        # Navigation strip: Back / Forward + breadcrumb address + Search
        nav = ctk.CTkFrame(
            main,
            fg_color=WIN_NAV,
            corner_radius=0,
            border_width=1,
            border_color=WIN_BORDER,
            height=36,
        )
        nav.grid(row=1, column=0, sticky="ew", padx=10, pady=(8, 0))
        nav.grid_propagate(False)
        nav.grid_columnconfigure(2, weight=1)

        self._back_btn = self._win_button(nav, text="←", command=self._nav_back, width=32, height=24)
        self._back_btn.grid(row=0, column=0, padx=(6, 2), pady=5)
        self._fwd_btn = self._win_button(nav, text="→", command=self._nav_forward, width=32, height=24)
        self._fwd_btn.grid(row=0, column=1, padx=(0, 6), pady=5)
        self._fwd_btn.configure(state="disabled")

        self._breadcrumb = ctk.CTkLabel(
            nav,
            text="Control Panel › Server Configuration",
            font=ctk.CTkFont(family="Segoe UI", size=11),
            text_color=WIN_TEXT,
            fg_color=WIN_CONTENT,
            corner_radius=0,
            anchor="w",
            height=24,
        )
        self._breadcrumb.grid(row=0, column=2, sticky="ew", padx=(0, 8), pady=5)

        self._search_var = ctk.StringVar(value="")
        self._search_entry = ctk.CTkEntry(
            nav,
            width=180,
            height=24,
            corner_radius=0,
            border_width=1,
            border_color=WIN_BORDER,
            fg_color=WIN_CONTENT,
            text_color=WIN_TEXT,
            font=ctk.CTkFont(family="Segoe UI", size=11),
            placeholder_text="Search Control Panel",
            textvariable=self._search_var,
        )
        self._search_entry.grid(row=0, column=3, padx=(0, 6), pady=5)
        self._search_entry.bind("<KeyRelease>", lambda _e: self._on_control_panel_search())

        # Hidden tab buttons map kept for compatibility with _show_tab styling.
        self._tab_buttons = {}

        # Content notebook
        notebook = ctk.CTkFrame(
            main,
            fg_color=WIN_CONTENT,
            corner_radius=0,
            border_width=1,
            border_color=WIN_BORDER,
        )
        notebook.grid(row=2, column=0, sticky="nsew", padx=10, pady=(0, 0))
        notebook.grid_columnconfigure(0, weight=1)
        notebook.grid_rowconfigure(0, weight=1)
        self._notebook = notebook

        for name in ("General", "Connection", "SSH", "Saved", "Tools"):
            page = ctk.CTkFrame(notebook, fg_color=WIN_CONTENT, corner_radius=0)
            page.grid(row=0, column=0, sticky="nsew")
            self._tab_pages[name] = page

        self._nav_history: list[str] = ["General"]
        self._nav_index = 0
        self._cp_tiles: dict[str, ctk.CTkFrame] = {}

        self._build_general_tab(self._tab_pages["General"])
        connection_page = self._tab_pages["Connection"]
        connection_page.grid_rowconfigure(0, weight=1)
        connection_page.grid_columnconfigure(0, weight=1)
        connection_scroll = themed_scrollable_frame(connection_page, self.theme)
        connection_scroll.grid(row=0, column=0, sticky="nsew")
        try:
            connection_scroll.configure(fg_color=WIN_CONTENT, corner_radius=0)
        except Exception:
            pass
        # Every engine opens this same page: Linux SSH first, then database details.
        self._build_linux_access_card(connection_scroll)
        self._build_details_card(connection_scroll)
        self._build_ssh_pointer(self._tab_pages["SSH"])
        self._build_saved_tab(self._tab_pages["Saved"])
        self._build_tools_tab(self._tab_pages["Tools"])

        # Status + Windows dialog footer (OK / Cancel / Apply / Help)
        footer = ctk.CTkFrame(main, fg_color=WIN_BG, corner_radius=0)
        footer.grid(row=3, column=0, sticky="ew", padx=10, pady=(8, 10))
        footer.grid_columnconfigure(0, weight=1)

        self.status_frame = ctk.CTkFrame(
            footer,
            corner_radius=0,
            fg_color=WIN_CONTENT,
            border_width=1,
            border_color=WIN_BORDER,
        )
        self.status_frame.grid(row=0, column=0, sticky="ew", pady=(0, 8))
        status_inner = ctk.CTkFrame(self.status_frame, fg_color=WIN_CONTENT)
        status_inner.pack(fill="x", padx=8, pady=4)
        self.status_indicator = ctk.CTkLabel(
            status_inner,
            text="●",
            font=ctk.CTkFont(family="Segoe UI", size=12),
            text_color=WIN_MUTED,
        )
        self.status_indicator.pack(side="left", padx=(0, 6))
        self.status_label = ctk.CTkLabel(
            status_inner,
            text="Choose a Control Panel item, then use OK to connect.",
            font=ctk.CTkFont(family="Segoe UI", size=11),
            text_color=WIN_MUTED,
            anchor="w",
            justify="left",
            wraplength=700,
        )
        self.status_label.pack(side="left", fill="x", expand=True)

        actions = ctk.CTkFrame(footer, fg_color=WIN_BG, corner_radius=0)
        actions.grid(row=1, column=0, sticky="e")

        # Legacy names preserved — backends still call these.
        self.connect_btn = self._win_button(actions, text="OK", command=self._on_connect, width=88)
        self.connect_btn.pack(side="left", padx=(0, 6))
        self.cancel_btn = self._win_button(actions, text="Cancel", command=self._on_cancel, width=88)
        self.cancel_btn.pack(side="left", padx=(0, 6))
        self.save_btn = self._win_button(actions, text="Apply", command=self._save_server, width=88)
        self.save_btn.pack(side="left", padx=(0, 6))
        self.test_btn = self._win_button(actions, text="Test", command=self._on_test, width=88)
        self.test_btn.pack(side="left")

        self.delete_btn = self._win_button(
            actions, text="Delete", command=self._remove_saved, width=88
        )

        self._main_session_bar = None
        self._main_session_label = None
        self._main_disconnect_btn = None
        self._form_scroll = None
        self._show_tab("General", push_history=False)
        self._sync_action_buttons()

    def set_servers_filter(self, db_filter: str = "all") -> None:
        """Open an engine form for +PostgreSQL / +MongoDB (new connection, not saved)."""
        self._servers_filter = db_filter or "all"
        if SHOW_SAVED_CONNECTIONS_SIDEBAR:
            self._refresh_saved_list()
        if self._servers_filter == "all":
            return
        try:
            db_type = DatabaseType(self._servers_filter)
        except ValueError:
            return
        # Engine sub-nav should always start a *new* connection form
        # (Test + Save + Connect). Saved profiles use load_saved_by_name().
        self._select_db_type(db_type, load_saved=False)

    def load_saved_by_name(self, name: str) -> bool:
        """Load a named saved profile. Returns True if found."""
        self._servers_filter = "all"
        for server in load_saved_servers():
            if server.name == name:
                self._load_saved_server(server)
                return True
        self._set_status(f"Saved connection '{name}' not found.", "warning")
        return False

    def load_from_connection(self, connection: ConnectionResult) -> None:
        """Fill the form from an active ConnectionResult (post-connect restore)."""
        server = SavedServer(
            name=connection.saved_name or connection.name,
            db_type=connection.db_type.value,
            host=connection.host,
            port=connection.port,
            username=connection.username,
            password=connection.password,
            database=connection.database,
            auth_database=connection.auth_database or "",
            ssh_enabled=connection.ssh_enabled,
            linux_username=connection.linux_username,
            linux_password=connection.linux_password,
            ssh_host=connection.ssh_host or "",
            ssh_port=connection.ssh_port,
        )
        self._load_saved_server(server)

    def _notify_saved_servers_changed(self, name: str | None = None) -> None:
        if self.on_saved_servers_changed:
            self.on_saved_servers_changed(name)

    def _add_saved_category_header(self, label: str, count: int) -> None:
        # Windows group header — flat bar, no box border.
        row = ctk.CTkFrame(self.saved_list, fg_color="#EFEFEF", corner_radius=0, height=24)
        row.pack(fill="x", pady=(0, 0))
        row.pack_propagate(False)

        ctk.CTkLabel(
            row,
            text=f"{label} ({count})",
            font=ctk.CTkFont(family="Segoe UI", size=10, weight="bold"),
            text_color=WIN_TEXT,
            anchor="w",
        ).pack(side="left", padx=8, pady=2)

        # Single hairline under the group header.
        ctk.CTkFrame(self.saved_list, fg_color=WIN_BORDER, height=1, corner_radius=0).pack(
            fill="x"
        )

    def _add_saved_server_row(self, server: SavedServer) -> None:
        """One Windows ListView row: highlight only, single bottom separator."""
        db_type = DatabaseType(server.db_type)
        meta = DB_ICON_META[db_type]
        active = server.name == self._selected_saved

        # Selected row uses Windows list blue (#0078D7) like Control Panel dialogs.
        row_bg = WIN_ACCENT if active else WIN_CONTENT
        row_fg = "#FFFFFF" if active else WIN_TEXT
        row_muted = "#E5F1FB" if active else WIN_MUTED

        item = ctk.CTkFrame(
            self.saved_list,
            corner_radius=0,
            fg_color=row_bg,
            border_width=0,
            height=36,
        )
        item.pack(fill="x", pady=0)
        item.pack_propagate(False)
        item.grid_columnconfigure(1, weight=1)

        badge = ctk.CTkFrame(item, width=20, height=20, corner_radius=2, fg_color=meta["color"])
        badge.grid(row=0, column=0, padx=(8, 8), pady=8, sticky="w")
        badge.grid_propagate(False)
        ctk.CTkLabel(
            badge,
            text=meta["abbrev"],
            font=ctk.CTkFont(family="Segoe UI", size=8, weight="bold"),
            text_color="#FFFFFF",
        ).place(relx=0.5, rely=0.5, anchor="center")

        name_lbl = ctk.CTkLabel(
            item,
            text=server.name,
            font=ctk.CTkFont(family="Segoe UI", size=11),
            text_color=row_fg,
            anchor="w",
            width=200,
        )
        name_lbl.grid(row=0, column=1, sticky="ew", padx=(0, 8), pady=8)

        type_lbl = ctk.CTkLabel(
            item,
            text=meta["label"],
            font=ctk.CTkFont(family="Segoe UI", size=11),
            text_color=row_fg,
            anchor="w",
            width=100,
        )
        type_lbl.grid(row=0, column=2, sticky="w", padx=(0, 8), pady=8)

        host_lbl = ctk.CTkLabel(
            item,
            text=f"{server.host}:{server.port}",
            font=ctk.CTkFont(family="Segoe UI", size=11),
            text_color=row_muted,
            anchor="w",
            width=160,
        )
        host_lbl.grid(row=0, column=3, sticky="w", padx=(0, 8), pady=8)
        item._name_lbl = name_lbl  # type: ignore[attr-defined]
        item._type_lbl = type_lbl  # type: ignore[attr-defined]
        item._host_lbl = host_lbl  # type: ignore[attr-defined]

        self._wire_saved_item(item, server, root=True)
        self._saved_list_buttons[server.name] = item

        # Single 1px rule under the row (Windows list separator).
        sep = ctk.CTkFrame(self.saved_list, fg_color="#E5E5E5", height=1, corner_radius=0)
        sep.pack(fill="x")
        item._win_sep = sep  # type: ignore[attr-defined]

    def _show_tab(self, name: str, *, push_history: bool = True) -> None:
        if name not in self._tab_pages:
            return
        if push_history and name != self._active_tab:
            hist = getattr(self, "_nav_history", None)
            if hist is None:
                self._nav_history = [name]
                self._nav_index = 0
            else:
                self._nav_history = self._nav_history[: self._nav_index + 1]
                self._nav_history.append(name)
                self._nav_index = len(self._nav_history) - 1
        self._active_tab = name
        for key, page in self._tab_pages.items():
            if key == name:
                page.tkraise()
        self._update_breadcrumb(name)
        self._update_nav_buttons()
        if name == "Saved":
            self._refresh_saved_list()
        if name == "General":
            self._apply_db_type_tiles(DatabaseType(self._db_type_var.get()))
            status = getattr(self, "status_label", None)
            if status is not None and "enter the credentials" in status.cget("text"):
                self._set_status("Select a database engine to open its connection form.", "info")

    def _update_breadcrumb(self, name: str) -> None:
        label = getattr(self, "_breadcrumb", None)
        if label is None:
            return
        if name == "Connection":
            engine = "PostgreSQL"
            try:
                engine = DB_ICON_META[DatabaseType(self._db_type_var.get())]["label"]
            except Exception:
                pass
            path = f"Control Panel › Server Configuration › {engine} Connection Details"
            heading = f"{engine} Connection Details"
        else:
            path = {
                "General": "Control Panel › Server Configuration",
                "SSH": "Control Panel › Server Configuration › Linux SSH access",
                "Saved": "Control Panel › Server Configuration › Saved connections",
                "Tools": "Control Panel › Server Configuration › Tools and Help",
            }.get(name, "Control Panel › Server Configuration")
            heading = {
                "General": "All Control Panel Items",
                "SSH": "Linux SSH access",
                "Saved": "Saved connections",
                "Tools": "Tools and Help",
            }.get(name, "All Control Panel Items")
        label.configure(text=path)
        title = getattr(self, "_page_title", None)
        if title is not None:
            title.configure(text=heading)

    def _update_nav_buttons(self) -> None:
        back = getattr(self, "_back_btn", None)
        fwd = getattr(self, "_fwd_btn", None)
        idx = getattr(self, "_nav_index", 0)
        hist = getattr(self, "_nav_history", ["General"])
        if back is not None:
            back.configure(state="normal" if idx > 0 else "disabled")
        if fwd is not None:
            fwd.configure(state="normal" if idx < len(hist) - 1 else "disabled")

    def _nav_back(self) -> None:
        if getattr(self, "_nav_index", 0) <= 0:
            return
        self._nav_index -= 1
        self._show_tab(self._nav_history[self._nav_index], push_history=False)

    def _nav_forward(self) -> None:
        hist = getattr(self, "_nav_history", ["General"])
        if self._nav_index >= len(hist) - 1:
            return
        self._nav_index += 1
        self._show_tab(hist[self._nav_index], push_history=False)

    def _on_control_panel_search(self) -> None:
        query = (self._search_var.get() if hasattr(self, "_search_var") else "").strip().lower()
        tiles = getattr(self, "_cp_tiles", {})
        for key, tile in tiles.items():
            title = str(getattr(tile, "_cp_title", key)).lower()
            subtitle = str(getattr(tile, "_cp_subtitle", "")).lower()
            visible = (not query) or query in title or query in subtitle or query in key.lower()
            try:
                if visible:
                    if not tile.winfo_manager():
                        tile.grid()
                else:
                    tile.grid_remove()
            except Exception:
                pass
        if self._active_tab == "Saved" and query:
            # Filter happens on next refresh via status hint only — list filter is visual.
            self._set_status(f"Search: {query}", "info")

    def _on_cancel(self) -> None:
        """Cancel: disconnect active session, otherwise reset to a new blank form."""
        if self._active_session is not None:
            self._on_disconnect()
            return
        self._new_connection()
        self._set_status("Form cleared. Configure a connection, then click Apply or OK.", "info")

    def _bind_click_recursive(self, widget, command) -> None:
        """Bind <Button-1> on ``widget`` and every descendant."""
        try:
            widget.bind("<Button-1>", lambda _e: command())
        except Exception:
            pass
        for child in widget.winfo_children():
            self._bind_click_recursive(child, command)

    def _create_icon_badge(self, parent: ctk.CTkFrame, db_type: DatabaseType, size: int = 40) -> ctk.CTkFrame:
        meta = DB_ICON_META[db_type]
        badge = ctk.CTkFrame(parent, width=size, height=size, corner_radius=2, fg_color=meta["color"])
        badge.pack_propagate(False)
        ctk.CTkLabel(
            badge,
            text=meta["abbrev"],
            font=ctk.CTkFont(family="Segoe UI", size=max(10, size // 3), weight="bold"),
            text_color="#FFFFFF",
        ).place(relx=0.5, rely=0.5, anchor="center")
        return badge

    def _cp_icon_tile(
        self,
        parent,
        *,
        key: str,
        title: str,
        subtitle: str,
        color: str,
        abbrev: str,
        command,
        row: int,
        column: int,
    ) -> ctk.CTkFrame:
        """Windows Control Panel item: colorful icon + title/subtitle to the right."""
        tile = ctk.CTkFrame(
            parent,
            fg_color=WIN_CONTENT,
            corner_radius=0,
            border_width=1,
            border_color=WIN_CONTENT,
            width=280,
            height=64,
        )
        tile.grid(row=row, column=column, sticky="nsew", padx=8, pady=6)
        tile.grid_propagate(False)
        tile._cp_title = title  # type: ignore[attr-defined]
        tile._cp_subtitle = subtitle  # type: ignore[attr-defined]

        inner = ctk.CTkFrame(tile, fg_color="transparent")
        inner.pack(fill="both", expand=True, padx=8, pady=8)

        badge = ctk.CTkFrame(inner, width=40, height=40, corner_radius=4, fg_color=color)
        badge.pack(side="left", padx=(0, 10))
        badge.pack_propagate(False)
        ctk.CTkLabel(
            badge,
            text=abbrev[:2],
            font=ctk.CTkFont(family="Segoe UI", size=12, weight="bold"),
            text_color="#FFFFFF",
        ).place(relx=0.5, rely=0.5, anchor="center")

        text = ctk.CTkFrame(inner, fg_color="transparent")
        text.pack(side="left", fill="both", expand=True)
        ctk.CTkLabel(
            text,
            text=title,
            font=ctk.CTkFont(family="Segoe UI", size=12),
            text_color=WIN_ACCENT,
            anchor="w",
        ).pack(anchor="w")
        ctk.CTkLabel(
            text,
            text=subtitle,
            font=ctk.CTkFont(family="Segoe UI", size=10),
            text_color=WIN_MUTED,
            anchor="w",
            wraplength=200,
            justify="left",
        ).pack(anchor="w")

        def on_enter(_e=None) -> None:
            if getattr(tile, "_cp_selected", False):
                return
            tile.configure(fg_color=WIN_HOVER, border_color=WIN_ACCENT)

        def on_leave(_e=None) -> None:
            if getattr(tile, "_cp_selected", False):
                tile.configure(fg_color=WIN_SELECTED, border_color=WIN_ACCENT)
            else:
                tile.configure(fg_color=WIN_CONTENT, border_color=WIN_CONTENT)

        self._bind_click_recursive(tile, command)
        tile.bind("<Enter>", on_enter)
        tile.bind("<Leave>", on_leave)
        for child in tile.winfo_children():
            child.bind("<Enter>", on_enter)
            child.bind("<Leave>", on_leave)

        self._cp_tiles[key] = tile
        return tile

    def _build_general_tab(self, parent: ctk.CTkFrame) -> None:
        """Control Panel home — icon grid for engines + settings applets."""
        header = ctk.CTkFrame(parent, fg_color=WIN_CONTENT, corner_radius=0)
        header.pack(fill="x", padx=16, pady=(14, 4))
        ctk.CTkLabel(
            header,
            text="Adjust your computer's settings",
            font=ctk.CTkFont(family="Segoe UI", size=13),
            text_color=WIN_TEXT,
            anchor="w",
        ).pack(anchor="w")
        ctk.CTkLabel(
            header,
            text="Select a database engine to open its connection form.",
            font=ctk.CTkFont(family="Segoe UI", size=11),
            text_color=WIN_MUTED,
            anchor="w",
        ).pack(anchor="w", pady=(2, 0))

        grid = ctk.CTkFrame(parent, fg_color=WIN_CONTENT, corner_radius=0)
        grid.pack(fill="both", expand=True, padx=8, pady=(4, 0))
        for col in range(3):
            grid.grid_columnconfigure(col, weight=1, uniform="cp")

        # Engine tiles (row 0–1 across 3 columns)
        engines = list(DatabaseType)
        for index, db_type in enumerate(engines):
            meta = DB_ICON_META[db_type]
            tile = self._cp_icon_tile(
                grid,
                key=f"engine:{db_type.value}",
                title=meta["label"],
                subtitle=ENGINE_DESCRIPTIONS.get(db_type, meta["label"]),
                color=meta["color"],
                abbrev=meta["abbrev"],
                command=lambda dt=db_type: self._on_engine_tile(dt),
                row=index // 3,
                column=index % 3,
            )
            self._db_type_tiles[db_type.value] = tile
            # Hidden radios keep existing select helpers working.
            radio = ctk.CTkRadioButton(
                parent,
                text="",
                variable=self._db_type_var,
                value=db_type.value,
                width=1,
                height=1,
            )
            radio.place(x=-100, y=-100)
            self._db_type_radios[db_type.value] = radio

        # Category applets (Connection / SSH / Saved / Tools)
        start_row = (len(engines) + 2) // 3
        for index, (key, title, subtitle, color) in enumerate(CP_CATEGORIES):
            abbrev = {"Connection": "CN", "SSH": "SH", "Saved": "SV", "Tools": "TL"}.get(key, "CP")
            self._cp_icon_tile(
                grid,
                key=f"cat:{key}",
                title=title,
                subtitle=subtitle,
                color=color,
                abbrev=abbrev,
                command=lambda k=key: self._show_tab(k),
                row=start_row + index // 3,
                column=index % 3,
            )

        # Active session strip at bottom (Control Panel detail area)
        session = ctk.CTkFrame(
            parent,
            fg_color=WIN_NAV,
            corner_radius=0,
            border_width=1,
            border_color=WIN_BORDER,
        )
        session.pack(fill="x", padx=16, pady=(8, 12))
        self._general_session_label = ctk.CTkLabel(
            session,
            text="No active session.",
            font=ctk.CTkFont(family="Segoe UI", size=11),
            text_color=WIN_MUTED,
            anchor="w",
            justify="left",
        )
        self._general_session_label.pack(side="left", fill="x", expand=True, padx=10, pady=8)
        self._general_disconnect_btn = self._win_button(
            session, text="Disconnect", command=self._on_disconnect, width=100
        )
        self._general_disconnect_btn.pack(side="right", padx=10, pady=8)
        self._general_disconnect_btn.configure(state="disabled")

    def _on_engine_tile(self, db_type: DatabaseType) -> None:
        """Pick an engine and open its Connection details form so credentials can be entered."""
        self._select_db_type(db_type, load_saved=False)
        self._apply_db_type_tiles(db_type)
        self._show_tab("Connection")
        self._set_status(
            f"New {DB_ICON_META[db_type]['label']} connection — enter the credentials, then click Test or OK.",
            "info",
        )
        # Put the cursor in the first field once the page is visible.
        self.after(50, self._focus_connection_form)

    def _focus_connection_form(self) -> None:
        try:
            self.connection_name_entry.focus_set()
        except Exception:
            pass

    def _toggle_password_visibility(self) -> None:
        self._password_visible = not self._password_visible
        self.password_entry.configure(show="" if self._password_visible else "*")
        self.password_toggle_btn.configure(text="Hide" if self._password_visible else "Show")

    def _build_details_card(self, parent: ctk.CTkFrame) -> None:
        body = self._group_box(parent, "Connection details", expand=False)
        body.grid_columnconfigure(1, weight=1)

        self._labeled_field(body, "Connection name", row=0)
        self.connection_name_entry = ctk.CTkEntry(
            body,
            height=ENTRY_HEIGHT,
            corner_radius=0,
            border_width=1,
            border_color=WIN_BORDER,
            fg_color=WIN_CONTENT,
            text_color=WIN_TEXT,
            font=ctk.CTkFont(family="Segoe UI", size=11),
            placeholder_text="e.g. Production PostgreSQL (auto-filled if empty)",
        )
        self.connection_name_entry.grid(row=0, column=1, sticky="ew", padx=(12, 0), pady=4)

        self._labeled_field(body, "Host", row=1)
        host_row = ctk.CTkFrame(body, fg_color=WIN_CONTENT)
        host_row.grid(row=1, column=1, sticky="ew", padx=(12, 0), pady=4)
        host_row.grid_columnconfigure(0, weight=1)
        self.host_entry = ctk.CTkEntry(
            host_row,
            height=ENTRY_HEIGHT,
            corner_radius=0,
            border_width=1,
            border_color=WIN_BORDER,
            fg_color=WIN_CONTENT,
            text_color=WIN_TEXT,
            font=ctk.CTkFont(family="Segoe UI", size=11),
            placeholder_text="localhost",
        )
        self.host_entry.insert(0, "localhost")
        self.host_entry.grid(row=0, column=0, sticky="ew")
        ctk.CTkLabel(
            host_row,
            text="Port",
            font=ctk.CTkFont(family="Segoe UI", size=11),
            text_color=WIN_MUTED,
        ).grid(row=0, column=1, padx=(12, 6))
        self.port_entry = ctk.CTkEntry(
            host_row,
            width=80,
            height=ENTRY_HEIGHT,
            corner_radius=0,
            border_width=1,
            border_color=WIN_BORDER,
            fg_color=WIN_CONTENT,
            text_color=WIN_TEXT,
            font=ctk.CTkFont(family="Segoe UI", size=11),
        )
        self.port_entry.insert(0, "5432")
        self.port_entry.grid(row=0, column=2)

        self._labeled_field(body, "DB username", row=2)
        self.user_entry = ctk.CTkEntry(
            body,
            height=ENTRY_HEIGHT,
            corner_radius=0,
            border_width=1,
            border_color=WIN_BORDER,
            fg_color=WIN_CONTENT,
            text_color=WIN_TEXT,
            font=ctk.CTkFont(family="Segoe UI", size=11),
            placeholder_text="postgres",
        )
        self.user_entry.insert(0, "postgres")
        self.user_entry.grid(row=2, column=1, sticky="ew", padx=(12, 0), pady=4)

        self._labeled_field(body, "DB password", row=3)
        password_row = ctk.CTkFrame(body, fg_color=WIN_CONTENT)
        password_row.grid(row=3, column=1, sticky="ew", padx=(12, 0), pady=4)
        password_row.grid_columnconfigure(0, weight=1)
        self.password_entry = ctk.CTkEntry(
            password_row,
            height=ENTRY_HEIGHT,
            corner_radius=0,
            border_width=1,
            border_color=WIN_BORDER,
            fg_color=WIN_CONTENT,
            text_color=WIN_TEXT,
            font=ctk.CTkFont(family="Segoe UI", size=11),
            show="*",
        )
        self.password_entry.grid(row=0, column=0, sticky="ew")
        self.password_toggle_btn = self._win_button(
            password_row, text="Show", command=self._toggle_password_visibility, width=56
        )
        self.password_toggle_btn.grid(row=0, column=1, padx=(8, 0))

        self._labeled_field(body, "Db name", row=4)
        self.database_entry = ctk.CTkEntry(
            body,
            height=ENTRY_HEIGHT,
            corner_radius=0,
            border_width=1,
            border_color=WIN_BORDER,
            fg_color=WIN_CONTENT,
            text_color=WIN_TEXT,
            font=ctk.CTkFont(family="Segoe UI", size=11),
            placeholder_text="Default per engine",
        )
        self.database_entry.grid(row=4, column=1, sticky="ew", padx=(12, 0), pady=4)

        self.auth_db_label = ctk.CTkLabel(
            body,
            text="Auth database",
            font=ctk.CTkFont(family="Segoe UI", size=11),
            text_color=WIN_TEXT,
            width=130,
            anchor="w",
        )
        self.auth_db_label.grid(row=5, column=0, sticky="w", pady=4)
        self.auth_database_entry = ctk.CTkEntry(
            body,
            height=ENTRY_HEIGHT,
            corner_radius=0,
            border_width=1,
            border_color=WIN_BORDER,
            fg_color=WIN_CONTENT,
            text_color=WIN_TEXT,
            font=ctk.CTkFont(family="Segoe UI", size=11),
            placeholder_text="Leave blank to use admin",
        )
        self.auth_database_entry.grid(row=5, column=1, sticky="ew", padx=(12, 0), pady=4)

        self.engine_label = ctk.CTkLabel(
            body,
            text="Engine: PostgreSQL",
            font=ctk.CTkFont(family="Segoe UI", size=11, weight="bold"),
            text_color=WIN_TEXT,
            anchor="w",
        )
        self.engine_label.grid(row=6, column=0, columnspan=2, sticky="w", pady=(10, 0))

        self.hint_label = ctk.CTkLabel(
            body,
            text="",
            font=ctk.CTkFont(family="Segoe UI", size=10),
            text_color=WIN_MUTED,
            wraplength=560,
            justify="left",
        )
        self.hint_label.grid(row=7, column=0, columnspan=2, sticky="w", pady=(4, 0))
        self.after_idle(self._style_inputs)

    def _build_ssh_pointer(self, parent: ctk.CTkFrame) -> None:
        body = self._group_box(parent, "Linux server access (SSH)")
        ctk.CTkLabel(
            body,
            text="Linux SSH connection and Connection details are on the same page for every engine.",
            font=ctk.CTkFont(family="Segoe UI", size=11),
            text_color=WIN_TEXT,
            justify="left",
            anchor="w",
        ).pack(anchor="w", fill="x")
        self._win_button(
            body,
            text="Open Connection details",
            command=lambda: self._show_tab("Connection"),
            width=180,
        ).pack(anchor="w", pady=(12, 0))

    def _build_linux_access_card(self, parent: ctk.CTkFrame) -> None:
        body = self._group_box(parent, "Linux SSH connection", expand=False)
        body.grid_columnconfigure(0, weight=1)

        self.ssh_enabled_var = ctk.BooleanVar(value=False)
        self.ssh_enabled_cb = ctk.CTkCheckBox(
            body,
            text="Connect through Linux server using SSH tunnel",
            variable=self.ssh_enabled_var,
            command=self._sync_ssh_fields,
            font=ctk.CTkFont(family="Segoe UI", size=11),
            text_color=WIN_TEXT,
            fg_color="#0078D7",
            hover_color="#005A9E",
            border_color=WIN_BORDER,
            checkmark_color=WIN_CONTENT,
        )
        self.ssh_enabled_cb.grid(row=0, column=0, sticky="w", pady=(0, 6))

        self._ssh_fields_frame = ctk.CTkFrame(body, fg_color=WIN_CONTENT)
        self._ssh_fields_frame.grid(row=1, column=0, sticky="ew")
        self._ssh_fields_frame.grid_columnconfigure(1, weight=1)

        self._labeled_field(self._ssh_fields_frame, "Linux host", row=0)
        self.ssh_host_entry = ctk.CTkEntry(
            self._ssh_fields_frame,
            height=ENTRY_HEIGHT,
            corner_radius=0,
            border_width=1,
            border_color=WIN_BORDER,
            fg_color=WIN_CONTENT,
            text_color=WIN_TEXT,
            font=ctk.CTkFont(family="Segoe UI", size=11),
            placeholder_text="e.g. 192.168.1.50",
        )
        self.ssh_host_entry.grid(row=0, column=1, sticky="ew", padx=(12, 0), pady=4)

        self._labeled_field(self._ssh_fields_frame, "SSH port", row=1)
        self.ssh_port_entry = ctk.CTkEntry(
            self._ssh_fields_frame,
            width=80,
            height=ENTRY_HEIGHT,
            corner_radius=0,
            border_width=1,
            border_color=WIN_BORDER,
            fg_color=WIN_CONTENT,
            text_color=WIN_TEXT,
            font=ctk.CTkFont(family="Segoe UI", size=11),
        )
        self.ssh_port_entry.insert(0, "22")
        self.ssh_port_entry.grid(row=1, column=1, sticky="w", padx=(12, 0), pady=4)

        self._labeled_field(self._ssh_fields_frame, "Linux username", row=2)
        self.linux_user_entry = ctk.CTkEntry(
            self._ssh_fields_frame,
            height=ENTRY_HEIGHT,
            corner_radius=0,
            border_width=1,
            border_color=WIN_BORDER,
            fg_color=WIN_CONTENT,
            text_color=WIN_TEXT,
            font=ctk.CTkFont(family="Segoe UI", size=11),
            placeholder_text="e.g. ubuntu, root, techadmin",
        )
        self.linux_user_entry.grid(row=2, column=1, sticky="ew", padx=(12, 0), pady=4)

        self._labeled_field(self._ssh_fields_frame, "Linux password", row=3)
        linux_pw_row = ctk.CTkFrame(self._ssh_fields_frame, fg_color=WIN_CONTENT)
        linux_pw_row.grid(row=3, column=1, sticky="ew", padx=(12, 0), pady=4)
        linux_pw_row.grid_columnconfigure(0, weight=1)
        self.linux_password_entry = ctk.CTkEntry(
            linux_pw_row,
            height=ENTRY_HEIGHT,
            corner_radius=0,
            border_width=1,
            border_color=WIN_BORDER,
            fg_color=WIN_CONTENT,
            text_color=WIN_TEXT,
            font=ctk.CTkFont(family="Segoe UI", size=11),
            show="*",
        )
        self.linux_password_entry.grid(row=0, column=0, sticky="ew")
        self.linux_password_toggle_btn = self._win_button(
            linux_pw_row, text="Show", command=self._toggle_linux_password_visibility, width=56
        )
        self.linux_password_toggle_btn.grid(row=0, column=1, padx=(8, 0))

        ctk.CTkLabel(
            self._ssh_fields_frame,
            text=(
                "Use the Linux login for the machine where the database runs. "
                "The app opens an SSH tunnel, then connects with the DB username/password."
            ),
            font=ctk.CTkFont(family="Segoe UI", size=10),
            text_color=WIN_MUTED,
            wraplength=560,
            justify="left",
        ).grid(row=4, column=0, columnspan=2, sticky="w", pady=(8, 0))

        self._ssh_fields = (
            self.ssh_host_entry,
            self.ssh_port_entry,
            self.linux_user_entry,
            self.linux_password_entry,
            self.linux_password_toggle_btn,
        )
        self._sync_ssh_fields()

    def _build_saved_tab(self, parent: ctk.CTkFrame) -> None:
        """Windows ListView-style saved profiles (single outer border, clean rows)."""
        body = self._group_box(parent, "Saved connections")
        body.grid_columnconfigure(0, weight=1)
        body.grid_rowconfigure(1, weight=1)

        # Column header (like Windows Details view)
        header = ctk.CTkFrame(
            body,
            fg_color="#F5F5F5",
            corner_radius=0,
            border_width=1,
            border_color=WIN_BORDER,
            height=26,
        )
        header.grid(row=0, column=0, sticky="ew")
        header.grid_propagate(False)
        header.grid_columnconfigure(1, weight=1)
        ctk.CTkLabel(
            header,
            text="Name",
            font=ctk.CTkFont(family="Segoe UI", size=11),
            text_color=WIN_TEXT,
            anchor="w",
            width=220,
        ).grid(row=0, column=0, sticky="w", padx=(8, 0), pady=3)
        ctk.CTkLabel(
            header,
            text="Type",
            font=ctk.CTkFont(family="Segoe UI", size=11),
            text_color=WIN_TEXT,
            anchor="w",
            width=100,
        ).grid(row=0, column=1, sticky="w", padx=(8, 0), pady=3)
        ctk.CTkLabel(
            header,
            text="Host",
            font=ctk.CTkFont(family="Segoe UI", size=11),
            text_color=WIN_TEXT,
            anchor="w",
            width=160,
        ).grid(row=0, column=2, sticky="w", padx=(8, 8), pady=3)

        # Single bordered list host — rows inside have no side borders (avoids double lines).
        list_host = ctk.CTkFrame(
            body,
            fg_color=WIN_CONTENT,
            corner_radius=0,
            border_width=1,
            border_color=WIN_BORDER,
        )
        list_host.grid(row=1, column=0, sticky="nsew", pady=(0, 0))
        list_host.grid_columnconfigure(0, weight=1)
        list_host.grid_rowconfigure(0, weight=1)

        self.saved_list = themed_scrollable_frame(list_host, self.theme, height=240)
        try:
            self.saved_list.configure(
                fg_color=WIN_CONTENT,
                corner_radius=0,
                border_width=0,
            )
        except Exception:
            pass
        self.saved_list.grid(row=0, column=0, sticky="nsew", padx=1, pady=1)

        actions = ctk.CTkFrame(body, fg_color=WIN_CONTENT)
        actions.grid(row=2, column=0, sticky="e", pady=(10, 0))
        self._win_button(actions, text="New", command=self._new_connection, width=88).pack(
            side="left", padx=(0, 6)
        )
        self._saved_delete_btn = self._win_button(
            actions, text="Delete", command=self._remove_saved, width=88
        )
        self._saved_delete_btn.pack(side="left")

    def _build_tools_tab(self, parent: ctk.CTkFrame) -> None:
        body = self._group_box(parent, "Tools")
        ctk.CTkLabel(
            body,
            text=(
                "OK — Connect to the selected server.\n"
                "Cancel — Disconnect the active session, or clear a new form.\n"
                "Apply — Save the current connection profile.\n"
                "Help — Test the connection without opening a session.\n\n"
                "Use General to pick the database engine. The connection form has the "
                "database fields and the Linux SSH fields. Saved opens a profile."
            ),
            font=ctk.CTkFont(family="Segoe UI", size=11),
            text_color=WIN_TEXT,
            justify="left",
            anchor="nw",
        ).pack(anchor="w", fill="x")
        self._win_button(body, text="Test connection now", command=self._on_test, width=150).pack(
            anchor="w", pady=(12, 0)
        )

    def _toggle_linux_password_visibility(self) -> None:
        self._linux_password_visible = not self._linux_password_visible
        self.linux_password_entry.configure(show="" if self._linux_password_visible else "*")
        self.linux_password_toggle_btn.configure(
            text="Hide" if self._linux_password_visible else "Show"
        )

    def _sync_ssh_fields(self) -> None:
        """Show Linux host, port, and password only after the SSH tunnel box is checked."""
        if not hasattr(self, "_ssh_fields_frame"):
            return
        enabled = bool(self.ssh_enabled_var.get())
        if enabled:
            if not self._ssh_fields_frame.winfo_manager():
                self._ssh_fields_frame.grid(row=1, column=0, sticky="ew")
            for widget in self._ssh_fields:
                try:
                    widget.configure(state="normal")
                except Exception:
                    pass
        else:
            self._ssh_fields_frame.grid_remove()
            for widget in self._ssh_fields:
                try:
                    widget.configure(state="disabled")
                except Exception:
                    pass

    def _with_ssh_fields_enabled(self, callback):
        """Run callback while SSH inputs are editable (disabled entries may not read/write reliably)."""
        was_enabled = self.ssh_enabled_var.get()
        if not was_enabled:
            for widget in self._ssh_fields:
                widget.configure(state="normal")
        try:
            return callback()
        finally:
            if not was_enabled:
                self._sync_ssh_fields()

    def _linux_form_values(self) -> dict:
        def read() -> dict:
            ssh_port_raw = self.ssh_port_entry.get().strip() or "22"
            try:
                ssh_port = int(ssh_port_raw)
            except ValueError:
                ssh_port = 22
            ssh_host = self.ssh_host_entry.get().strip() or None
            return {
                "ssh_enabled": self.ssh_enabled_var.get(),
                "linux_username": self.linux_user_entry.get().strip(),
                "linux_password": self.linux_password_entry.get(),
                "ssh_host": ssh_host,
                "ssh_port": ssh_port,
            }

        return self._with_ssh_fields_enabled(read)

    def _labeled_field(self, parent: ctk.CTkFrame, text: str, row: int) -> None:
        ctk.CTkLabel(
            parent,
            text=text,
            font=ctk.CTkFont(family="Segoe UI", size=11),
            text_color=WIN_TEXT,
            width=130,
            anchor="w",
        ).grid(row=row, column=0, sticky="w", pady=4)

    def _find_saved_for_type(self, db_type: DatabaseType) -> SavedServer | None:
        for server in load_saved_servers():
            if server.db_type == db_type.value:
                return server
        return None

    def _apply_db_type_tiles(self, db_type: DatabaseType) -> None:
        """Keep radio + Control Panel engine tile selection in sync."""
        self._db_type_var.set(db_type.value)
        radio = self._db_type_radios.get(db_type.value)
        if radio is not None:
            try:
                radio.select()
            except Exception:
                pass
        for value, tile in self._db_type_tiles.items():
            selected = value == db_type.value
            try:
                tile._cp_selected = selected  # type: ignore[attr-defined]
            except Exception:
                pass
            try:
                if selected:
                    tile.configure(fg_color=WIN_SELECTED, border_color=WIN_ACCENT)
                else:
                    tile.configure(fg_color=WIN_CONTENT, border_color=WIN_CONTENT)
            except Exception:
                pass

    def _select_db_type(
        self,
        db_type: DatabaseType,
        *,
        load_saved: bool = False,
        notify: bool = True,
    ) -> None:
        """Switch engine type. Only load a saved profile when load_saved=True."""
        self._db_type_var.set(db_type.value)
        self._apply_db_type_tiles(db_type)

        if load_saved:
            saved = self._find_saved_for_type(db_type)
            if saved:
                self._load_saved_server(saved)
                return

        self._selected_saved = None
        self._highlight_saved_selection()
        self._apply_engine_profile(db_type)
        self._update_engine_fields(db_type)
        self._sync_action_buttons()
        if notify:
            self._notify_saved_servers_changed(None)
        self._set_status(
            f"New {DB_ICON_META[db_type]['label']} connection — test or save when ready.",
            "info",
        )

    def _apply_engine_profile(self, db_type: DatabaseType) -> None:
        """Reset the form to standard defaults for a database engine."""
        defaults = DB_DEFAULTS[db_type]
        self.connection_name_entry.delete(0, "end")
        self.host_entry.delete(0, "end")
        self.host_entry.insert(0, "localhost")
        self.port_entry.delete(0, "end")
        self.port_entry.insert(0, str(defaults["port"]))
        self.user_entry.delete(0, "end")
        self.user_entry.insert(0, str(defaults["username"]))
        self.password_entry.delete(0, "end")
        self.database_entry.delete(0, "end")
        self.database_entry.insert(0, str(defaults["database"]))
        self.auth_database_entry.delete(0, "end")
        self.ssh_enabled_var.set(False)
        self._sync_ssh_fields()

        def clear_ssh() -> None:
            self.ssh_host_entry.delete(0, "end")
            self.ssh_port_entry.delete(0, "end")
            self.ssh_port_entry.insert(0, "22")
            self.linux_user_entry.delete(0, "end")
            self.linux_password_entry.delete(0, "end")

        self._with_ssh_fields_enabled(clear_ssh)
        self._sync_ssh_fields()

    def _update_engine_fields(self, db_type: DatabaseType) -> None:
        """Show engine-specific fields and hints (never reuse another engine's copy)."""
        label = DB_ICON_META[db_type]["label"]
        if hasattr(self, "engine_label"):
            self.engine_label.configure(text=f"Engine: {label}")

        is_mongo = db_type == DatabaseType.MONGODB
        if is_mongo:
            self.auth_db_label.grid()
            self.auth_database_entry.grid()
        else:
            self.auth_db_label.grid_remove()
            self.auth_database_entry.grid_remove()

        hints = {
            DatabaseType.ORACLE: (
                "Oracle: put the Service name in Db name (e.g. BANKDB, ORCL, XEPDB1). "
                "DB username is the schema user (e.g. BANKING), not the Linux SSH user."
            ),
            DatabaseType.POSTGRESQL: (
                "PostgreSQL: Db name is the database (e.g. postgres). Default port is 5432."
            ),
            DatabaseType.MYSQL: (
                "MySQL: Db name is the schema (e.g. mysql). Default port is 3306."
            ),
            DatabaseType.MSSQL: (
                "SQL Server: Db name is the database (e.g. master). Default port is 1433."
            ),
            DatabaseType.MONGODB: (
                "MongoDB: Db name is the database to use (e.g. db1). "
                "Leave Auth database blank to authenticate against admin."
            ),
        }
        if hasattr(self, "hint_label"):
            self.hint_label.configure(text=hints.get(db_type, ""))

    def _refresh_saved_list(self) -> None:
        if not hasattr(self, "saved_list") or self.saved_list is None:
            return
        for widget in self.saved_list.winfo_children():
            widget.destroy()
        self._saved_list_buttons.clear()

        servers = load_saved_servers()
        if not servers:
            ctk.CTkLabel(
                self.saved_list,
                text="No saved connections yet.\nFill Connection details and click Apply.",
                font=ctk.CTkFont(family="Segoe UI", size=11),
                text_color=WIN_MUTED,
                justify="left",
            ).pack(anchor="w", padx=8, pady=8)
            self._adjust_saved_list_height(0, 0)
            return

        grouped: dict[str, list[SavedServer]] = {}
        for server in servers:
            grouped.setdefault(server.db_type, []).append(server)

        visible_rows = 0
        visible_headers = 0
        for db_type, label in SERVER_SUBCATEGORIES:
            if self._servers_filter not in ("all", db_type.value):
                continue
            group = grouped.get(db_type.value, [])
            if not group:
                continue
            group.sort(key=lambda s: s.name.lower())
            self._add_saved_category_header(label, len(group))
            visible_headers += 1
            for server in group:
                self._add_saved_server_row(server)
                visible_rows += 1

        if visible_rows == 0:
            ctk.CTkLabel(
                self.saved_list,
                text="No connections in this category.\nTry another filter or save a new profile.",
                font=ctk.CTkFont(family="Segoe UI", size=11),
                text_color=WIN_MUTED,
                justify="left",
            ).pack(anchor="w", padx=8, pady=8)
            self._adjust_saved_list_height(0, 0)
            return

        self._adjust_saved_list_height(visible_rows, visible_headers)

    def _adjust_saved_list_height(self, count: int, header_count: int = 0) -> None:
        """Size the saved-list scroll area to hug server rows (cap height when many)."""
        row_height = 37  # 36px row + 1px separator
        header_height = 25
        max_rows = 8
        if count <= 0:
            height = 80
        else:
            total = count * row_height + header_count * header_height + 4
            height = min(total, max_rows * row_height + header_count * header_height + 4)
        try:
            self.saved_list.configure(height=height)
        except Exception:
            pass

    def update_session(self, connection: ConnectionResult | None) -> None:
        """Show or hide the active-session strip when connected."""
        self._active_session = connection
        general_label = getattr(self, "_general_session_label", None)
        general_btn = getattr(self, "_general_disconnect_btn", None)
        if general_label is not None:
            if connection:
                general_label.configure(
                    text=(
                        f"Connected: {connection.name} · "
                        f"{connection.db_type.value.upper()} · "
                        f"{connection.host}:{connection.port}"
                    ),
                    text_color=WIN_TEXT,
                )
                if general_btn is not None:
                    general_btn.configure(state="normal")
            else:
                general_label.configure(text="No active session.", text_color=WIN_MUTED)
                if general_btn is not None:
                    general_btn.configure(state="disabled")

        if SHOW_SAVED_CONNECTIONS_SIDEBAR:
            if connection:
                self._session_label.configure(
                    text=(
                        f"Active session: {connection.name} · "
                        f"{connection.db_type.value.upper()} · "
                        f"{connection.host}:{connection.port}"
                    ),
                )
                if not self._session_frame.winfo_manager():
                    self._session_frame.pack(
                        fill="x",
                        padx=16,
                        pady=(6, 0),
                        before=self._actions_footer,
                    )
                self._disconnect_btn.configure(state="normal")
            else:
                self._session_frame.pack_forget()
                self._disconnect_btn.configure(state="disabled")

    def _on_disconnect(self) -> None:
        session = self._active_session
        name = ""
        host = ""
        port = ""
        if session is not None:
            name = (session.saved_name or session.name or "").strip()
            host = str(session.host or "")
            port = str(session.port or "")
        if self.disconnect_callback:
            self.disconnect_callback()
        self._set_status("Disconnected. No active session.", "warning")
        if not name and not host:
            return
        try:
            from desktop.overlay import alert

            label = name or "server"
            endpoint = f"{host}:{port}" if host else ""
            message = f"Disconnected from '{label}'."
            if endpoint:
                message += f"\nHost: {endpoint}"
            message += "\n\nThe active session has been closed successfully."
            alert(
                self.winfo_toplevel(),
                self.theme,
                title="Disconnected from the server successfully",
                message=message,
                height=280,
                disconnect=True,
            )
        except Exception:
            pass

    def _wire_saved_item(self, widget, server: SavedServer, *, root: bool = False) -> None:
        """Make every part of a saved-connection row respond to a single click."""

        def activate(_event=None) -> str:
            self._load_saved_server(server)
            return "break"

        try:
            widget.configure(cursor="hand2")
        except Exception:
            pass

        widget.bind("<Button-1>", activate)

        if root:
            def on_enter(_event=None) -> None:
                if self._selected_saved != server.name:
                    widget.configure(fg_color=WIN_HOVER)

            def on_leave(_event=None) -> None:
                self._highlight_saved_selection()

            widget.bind("<Enter>", on_enter)
            widget.bind("<Leave>", on_leave)

        for child in widget.winfo_children():
            self._wire_saved_item(child, server, root=False)

    def _highlight_saved_selection(self) -> None:
        for name, item in self._saved_list_buttons.items():
            active = name == self._selected_saved
            item.configure(fg_color=WIN_ACCENT if active else WIN_CONTENT)
            fg = "#FFFFFF" if active else WIN_TEXT
            muted = "#E5F1FB" if active else WIN_MUTED
            for attr, color in (("_name_lbl", fg), ("_type_lbl", fg), ("_host_lbl", muted)):
                lbl = getattr(item, attr, None)
                if lbl is not None:
                    try:
                        lbl.configure(text_color=color)
                    except Exception:
                        pass

    def _default_new_db_type(self) -> DatabaseType:
        """Prefer the Servers sub-nav engine; fall back to PostgreSQL."""
        raw = (self._servers_filter or "all").strip().lower()
        if raw and raw != "all":
            try:
                return DatabaseType(raw)
            except ValueError:
                pass
        return DatabaseType.POSTGRESQL

    def _new_connection(self) -> None:
        self._selected_saved = None
        self._highlight_saved_selection()
        self.connection_name_entry.delete(0, "end")
        self.password_entry.delete(0, "end")
        self.linux_password_entry.delete(0, "end")
        self.linux_user_entry.delete(0, "end")
        self.ssh_host_entry.delete(0, "end")
        self.ssh_enabled_var.set(False)
        self.ssh_port_entry.delete(0, "end")
        self.ssh_port_entry.insert(0, "22")
        self._sync_ssh_fields()
        self._select_db_type(self._default_new_db_type(), load_saved=False)

    def _load_saved_server(self, server: SavedServer) -> None:
        self._selected_saved = server.name
        self._highlight_saved_selection()
        self.update_idletasks()
        self._fill_form(server)
        self._sync_action_buttons()
        if hasattr(self, "_show_tab"):
            self._show_tab("Connection")
        self._set_status(
            f"Loaded '{server.name}' ({DB_ICON_META[DatabaseType(server.db_type)]['label']}).",
            "info",
        )

    def _sync_action_buttons(self) -> None:
        """Windows footer stays fixed: OK / Cancel / Apply / Help.

        Delete is available on the Saved tab when a profile is selected.
        """
        if not hasattr(self, "save_btn"):
            return
        saved_mode = bool(self._selected_saved)
        delete_btn = getattr(self, "_saved_delete_btn", None) or getattr(self, "delete_btn", None)
        if delete_btn is not None:
            delete_btn.configure(state="normal" if saved_mode else "disabled")
        # Apply stays enabled so users can save new or existing profiles.
        self.save_btn.configure(state="normal")

    def _auth_database_value(self) -> str | None:
        """Blank Auth database means authenticate against admin."""
        raw = self.auth_database_entry.get().strip()
        if not raw or raw.lower().startswith("leave blank"):
            return None
        return raw

    def _get_connection_name(self) -> str:
        return self.connection_name_entry.get().strip()

    def _get_form_values(self) -> ConnectionResult:
        db_type = self._resolve_form_db_type()
        defaults = DB_DEFAULTS[db_type]
        host = self.host_entry.get().strip() or "localhost"
        database = self.database_entry.get().strip() or str(defaults["database"])
        name = self._get_connection_name() or self._selected_saved or f"{host} ({db_type.value})"
        linux = self._linux_form_values()
        return ConnectionResult(
            name=name,
            db_type=db_type,
            host=host,
            port=int(self.port_entry.get().strip() or defaults["port"]),
            username=self.user_entry.get().strip(),
            password=self.password_entry.get(),
            database=database,
            saved_name=self._selected_saved,
            auth_database=self._auth_database_value(),
            ssh_enabled=linux["ssh_enabled"],
            linux_username=linux["linux_username"],
            linux_password=linux["linux_password"],
            ssh_host=linux["ssh_host"],
            ssh_port=linux["ssh_port"],
        )

    def _fill_form(self, server: SavedServer) -> None:
        db_type = DatabaseType(server.db_type)
        self._db_type_var.set(db_type.value)
        self._apply_db_type_tiles(db_type)
        self._update_engine_fields(db_type)

        self.connection_name_entry.delete(0, "end")
        self.connection_name_entry.insert(0, server.name)
        self.host_entry.delete(0, "end")
        self.host_entry.insert(0, server.host)
        self.port_entry.delete(0, "end")
        self.port_entry.insert(0, str(server.port))
        self.user_entry.delete(0, "end")
        self.user_entry.insert(0, server.username)
        self.password_entry.delete(0, "end")
        self.password_entry.insert(0, server.password)
        self.database_entry.delete(0, "end")
        self.database_entry.insert(0, server.database)
        self.auth_database_entry.delete(0, "end")
        if server.auth_database:
            self.auth_database_entry.insert(0, server.auth_database)
        self.ssh_enabled_var.set(server.ssh_enabled)
        self._sync_ssh_fields()

        def fill_ssh() -> None:
            self.ssh_host_entry.delete(0, "end")
            if server.ssh_host:
                self.ssh_host_entry.insert(0, server.ssh_host)
            self.ssh_port_entry.delete(0, "end")
            self.ssh_port_entry.insert(0, str(server.ssh_port or 22))
            self.linux_user_entry.delete(0, "end")
            self.linux_user_entry.insert(0, server.linux_username)
            self.linux_password_entry.delete(0, "end")
            self.linux_password_entry.insert(0, server.linux_password)

        self._with_ssh_fields_enabled(fill_ssh)
        self._sync_ssh_fields()

    def _resolve_form_db_type(self) -> DatabaseType:
        """Return the selected engine, correcting common tile/port mismatches."""
        declared = DatabaseType(self._db_type_var.get())
        try:
            port = int(self.port_entry.get().strip() or "0")
        except ValueError:
            return declared

        coerced = coerce_db_type_for_port(declared, port)
        if coerced == declared:
            return declared

        self._db_type_var.set(coerced.value)
        self._apply_db_type_tiles(coerced)
        self._update_engine_fields(coerced)
        return coerced

    def _persist_current_connection(self) -> bool:
        self._ensure_connection_name()
        name = self._get_connection_name()
        if not name:
            self._set_status("Enter a connection name before saving.", "warning")
            return False

        connection = self._get_form_values()
        server = SavedServer(
            name=name,
            db_type=connection.db_type.value,
            host=connection.host,
            port=connection.port,
            username=connection.username,
            password=connection.password,
            database=connection.database,
            auth_database=connection.auth_database or "",
            ssh_enabled=connection.ssh_enabled,
            linux_username=connection.linux_username,
            linux_password=connection.linux_password,
            ssh_host=connection.ssh_host or "",
            ssh_port=connection.ssh_port,
        )
        upsert_server(server)
        self._selected_saved = name
        self.connection_name_entry.delete(0, "end")
        self.connection_name_entry.insert(0, name)
        self._refresh_saved_list()
        self._notify_saved_servers_changed(name)
        return True

    def _save_server(self) -> None:
        name = self._get_connection_name()
        if self._persist_current_connection():
            self._sync_action_buttons()
            self._set_status(f"Saved connection '{name or self._selected_saved}'.", "success")

    def _remove_saved(self) -> None:
        if not self._selected_saved:
            self._set_status("Select a saved connection to delete.", "warning")
            return
        name = self._selected_saved
        confirm(
            self,
            self.theme,
            title="Delete connection?",
            message=(
                f"'{name}' will be removed from your saved connections. "
                "This cannot be undone."
            ),
            confirm_text="Delete",
            destructive=True,
            on_confirm=lambda: self._do_remove_saved(name),
        )

    def _do_remove_saved(self, name: str) -> None:
        if remove_server(name):
            self._selected_saved = None
            self._refresh_saved_list()
            self._notify_saved_servers_changed()
            self._new_connection()
            self._set_status(f"Deleted '{name}'.", "success")
        else:
            self._set_status(f"Could not delete '{name}'.", "error")

    def _set_status(self, message: str, level: str = "info") -> None:
        colors = {
            "info": (WIN_MUTED, WIN_CONTENT),
            "warning": ("#9A5B00", "#FFF4CE"),
            "error": ("#C50F1F", "#FDE7E9"),
            "success": ("#107C10", "#DFF6DD"),
        }
        text_color, bg = colors.get(level, colors["info"])
        self.status_indicator.configure(text_color=text_color)
        self.status_label.configure(text=message, text_color=text_color)
        self.status_frame.configure(fg_color=bg)

    def _set_busy(self, *, testing: bool = False, connecting: bool = False) -> None:
        self._testing = testing
        self._connecting = connecting
        busy = testing or connecting
        state = "disabled" if busy else "normal"
        self.test_btn.configure(state=state, text="Testing..." if testing else "Test")
        self.save_btn.configure(state=state)
        self.delete_btn.configure(state=state)
        cancel = getattr(self, "cancel_btn", None)
        if cancel is not None:
            cancel.configure(state=state)
        self.connect_btn.configure(state=state, text="Connecting..." if connecting else "OK")
        saved_delete = getattr(self, "_saved_delete_btn", None)
        if saved_delete is not None:
            saved_delete.configure(state=state if self._selected_saved else "disabled")

    def _ensure_connection_name(self) -> None:
        if self._get_connection_name():
            return
        host = self.host_entry.get().strip() or "localhost"
        database = self.database_entry.get().strip()
        db_type = DatabaseType(self._db_type_var.get())
        auto_name = f"{database}@{host}" if database else f"{db_type.value}@{host}"
        self.connection_name_entry.delete(0, "end")
        self.connection_name_entry.insert(0, auto_name)

    def _validate_form(self) -> ConnectionResult | None:
        host = self.host_entry.get().strip()
        if not host:
            self._set_status("Host is required.", "error")
            self.host_entry.focus_set()
            return None

        username = self.user_entry.get().strip()
        if not username:
            self._set_status("Username is required.", "error")
            self.user_entry.focus_set()
            return None

        database = self.database_entry.get().strip()
        if not database:
            defaults = DB_DEFAULTS[DatabaseType(self._db_type_var.get())]
            database = str(defaults["database"])
            self.database_entry.delete(0, "end")
            self.database_entry.insert(0, database)

        self._ensure_connection_name()

        linux = self._linux_form_values()
        if linux["ssh_enabled"] and not linux["linux_username"]:
            self._set_status("Linux username is required when SSH tunnel is enabled.", "error")
            self.linux_user_entry.focus_set()
            return None

        try:
            return self._get_form_values()
        except ValueError:
            self._set_status("Port must be a valid number.", "error")
            self.port_entry.focus_set()
            return None

    def _run_connection_test(self, connection: ConnectionResult, *, on_success_connect: bool) -> None:
        def task() -> None:
            from backend.services.ssh_host_keys import SshHostKeyError

            host_key_error = None
            try:
                ok, message = test_connection(connection)
            except SshHostKeyError as exc:
                ok, message, host_key_error = False, str(exc), exc
            self.after(
                0,
                lambda ok=ok, message=message, err=host_key_error: self._on_test_complete(
                    ok, message, connection, on_success_connect, err
                ),
            )

        threading.Thread(target=task, daemon=True).start()

    def _on_test(self) -> None:
        if self._testing or self._connecting:
            return
        connection = self._validate_form()
        if not connection:
            return
        self._set_busy(testing=True)
        self._set_status("Testing connection...", "info")
        self._run_connection_test(connection, on_success_connect=False)

    def _on_connect(self) -> None:
        if self._testing or self._connecting:
            return
        connection = self._validate_form()
        if not connection:
            return
        self._set_busy(connecting=True)
        self._set_status("Connecting...", "info")
        self._run_connection_test(connection, on_success_connect=True)

    def _sync_form_from_connection(self, connection: ConnectionResult) -> None:
        """Keep SSH checkbox/fields aligned when Connect auto-enables a tunnel."""
        self.ssh_enabled_var.set(bool(connection.ssh_enabled))
        self._sync_ssh_fields()

        def fill_ssh() -> None:
            if connection.ssh_host:
                self.ssh_host_entry.delete(0, "end")
                self.ssh_host_entry.insert(0, connection.ssh_host)
            self.ssh_port_entry.delete(0, "end")
            self.ssh_port_entry.insert(0, str(connection.ssh_port or 22))
            if connection.linux_username:
                self.linux_user_entry.delete(0, "end")
                self.linux_user_entry.insert(0, connection.linux_username)
            if connection.linux_password:
                self.linux_password_entry.delete(0, "end")
                self.linux_password_entry.insert(0, connection.linux_password)

        self._with_ssh_fields_enabled(fill_ssh)
        self._sync_ssh_fields()

    def _on_test_complete(
        self,
        ok: bool,
        message: str,
        connection: ConnectionResult,
        on_success_connect: bool,
        host_key_error: Exception | None = None,
    ) -> None:
        self._set_busy(testing=False, connecting=False)
        if ok:
            # Auto SSH fallback mutates connection.ssh_enabled — reflect that in the form
            # before save so the persistent session keeps the working tunnel.
            self._sync_form_from_connection(connection)
            # Keep the green banner short; detailed version/SSH notes go to the log.
            self._set_status("Connected successfully", "success")
            if message and message.strip() != "Connected successfully":
                self._log(message, "INFO")
            established = True
            if on_success_connect:
                self._persist_current_connection()
                connection.saved_name = self._selected_saved
                self._log(f"Connected to {connection.name}", "SUCCESS")
                if self.on_connect_success:
                    result = self.on_connect_success(connection)
                    if result is False:
                        established = False
            if established:
                try:
                    from desktop.overlay import alert

                    detail = (message or "").strip() or "Connected successfully."
                    alert(
                        self.winfo_toplevel(),
                        self.theme,
                        title="Connected to the server successfully",
                        message=(
                            f"Connected to '{connection.name}'.\n"
                            f"Host: {connection.host}:{connection.port}\n\n"
                            f"{detail}"
                        ),
                        height=300,
                        success=True,
                    )
                except Exception:
                    pass
        else:
            detail = (message or "").strip() or "The server did not accept the connection."
            self._set_status(detail, "error")
            self._log(detail, "ERROR")
            try:
                from desktop.overlay import alert

                root = self.winfo_toplevel()
                alert(
                    root,
                    self.theme,
                    title="Server is not connecting",
                    message=(
                        f"Connection to '{connection.name}' failed.\n"
                        f"Host: {connection.host}:{connection.port}\n\n"
                        f"{detail}"
                    ),
                    height=340,
                )
            except Exception:
                pass
            if host_key_error is not None:
                from desktop.ssh_host_trust import maybe_offer_host_key_trust

                maybe_offer_host_key_trust(self, host_key_error)

    def _style_inputs(self) -> None:
        for name in (
            "connection_name_entry", "host_entry", "port_entry", "user_entry",
            "password_entry", "database_entry", "auth_database_entry",
            "ssh_host_entry", "ssh_port_entry", "linux_user_entry", "linux_password_entry",
        ):
            widget = getattr(self, name, None)
            if widget is not None:
                widget.configure(
                    fg_color=WIN_CONTENT,
                    border_color=WIN_BORDER,
                    text_color=WIN_TEXT,
                    corner_radius=0,
                )
        # Re-apply SSH show/hide after theme styling so fields stay in sync.
        if hasattr(self, "ssh_enabled_var"):
            self._sync_ssh_fields()

    def apply_theme(self, theme: ThemeManager) -> None:
        """Servers page keeps Windows System Configuration chrome (light)."""
        self.theme = theme
        self.configure(fg_color=WIN_BG)
        saved = getattr(self, "saved_list", None)
        if saved is not None:
            try:
                saved.configure(fg_color=WIN_CONTENT)
            except Exception:
                pass
        self._refresh_saved_list()
        self._apply_db_type_tiles(DatabaseType(self._db_type_var.get()))
        self._style_inputs()
