"""Saved-server property tabs show session details on General, not on Permissions."""

from __future__ import annotations

import customtkinter as ctk

from desktop.classic_workspace.properties_panel import PropertiesPanel
from desktop.connection_store import SavedServer
from desktop.theme import ThemeManager


def _rows(panel: PropertiesPanel) -> dict[str, str]:
    host = panel._rows_host
    assert host is not None
    found: dict[str, str] = {}
    for row in host.winfo_children():
        labels = [child.cget("text") for child in row.winfo_children() if isinstance(child, ctk.CTkLabel)]
        if len(labels) >= 2:
            found[str(labels[0])] = str(labels[1])
    return found


def test_general_holds_the_session_and_permissions_does_not():
    from tests.tk_root import create_tk_root

    root = create_tk_root()
    try:
        panel = PropertiesPanel(root, ThemeManager.classic_light())
        panel.pack(fill="both", expand=True)
        server = SavedServer(
            name="Ganesh_Postgres",
            db_type="postgresql",
            host="192.168.1.159",
            port=5432,
            username="postgres",
            password="not-shown",
            database="postgres",
            ssh_enabled=True,
            ssh_host="192.168.1.159",
            ssh_port=22,
            auth_database="admin",
        )
        panel.show_saved_server(server, live=None)
        # Tab changes reload the profile by name. Keep this test on the object
        # it built, instead of a Ganesh_Postgres profile saved on one PC.
        panel._server = lambda name, _server=server: _server if name == _server.name else None
        root.update()

        general = _rows(panel)
        assert general["Name"] == "Ganesh_Postgres"
        assert general["Database Engine"] == "POSTGRESQL"
        assert general["Host"] == "192.168.1.159"
        assert general["Port"] == "5432"
        assert general["Default database"] == "postgres"
        assert general["Connection Status"] == "Registered (not connected)"
        assert general["Health"] == "Offline"
        assert general["Username"] == "postgres"
        assert "not-shown" not in general.values()

        panel._show_tab("Permissions")
        root.update()
        permissions = _rows(panel)
        assert list(permissions) == ["Permissions"]
        assert "Host" not in permissions
        assert "Connection Status" not in permissions
        assert "GRANT" in permissions["Permissions"]

        panel._show_tab("Statistics")
        root.update()
        statistics = _rows(panel)
        assert statistics["Connected"] == "No"
        assert "Latency" in statistics
        assert "Name" not in statistics

        panel._show_tab("Configuration")
        root.update()
        configuration = _rows(panel)
        assert configuration["SSH tunnel"] == "Enabled"
        assert configuration["SSH host"] == "192.168.1.159"
        assert configuration["SSH port"] == "22"
        assert configuration["Default database"] == "postgres"
        assert "Connection Status" not in configuration

        panel._show_tab("General")
        root.update()
        assert _rows(panel)["Name"] == "Ganesh_Postgres"
        assert "Permissions" not in _rows(panel)
    finally:
        root.destroy()
