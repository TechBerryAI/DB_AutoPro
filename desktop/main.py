"""Desktop application entry point."""

import logging

from backend.core.logging import get_audit_logger, get_logger
from desktop.app import DatabaseAutomationApp
from desktop.auth_dialog import AuthDialog
from desktop.ssh_tunnel import close_ssh_tunnel
from desktop.theme import set_process_dpi_awareness


def _quiet_noisy_loggers() -> None:
    """Keep SSH failures in the UI popup — not as Paramiko stack spam in the console."""
    for name in ("paramiko", "paramiko.transport", "paramiko.auth_handler"):
        logging.getLogger(name).setLevel(logging.CRITICAL)


def _audit_login(username: str) -> None:
    """Record a successful sign-in; a logging failure must not block startup."""
    try:
        get_audit_logger().log("login", username, "desktop", "success")
    except Exception:
        get_logger("desktop.main").exception("Could not write login audit entry")


def main() -> None:
    set_process_dpi_awareness()
    _quiet_noisy_loggers()
    while True:
        employee = AuthDialog.show()
        if employee is None:
            return

        _audit_login(employee.username)
        app = None
        try:
            app = DatabaseAutomationApp(connection=None, employee=employee)
            app.mainloop()
        finally:
            close_ssh_tunnel()

        if app is None or not app.disconnect_requested:
            return


if __name__ == "__main__":
    main()
