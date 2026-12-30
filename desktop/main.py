"""Desktop application entry point."""

import logging
import sys

from backend.core.logging import get_audit_logger, get_logger
from desktop.app import DatabaseAutomationApp
from desktop.auth_dialog import AuthDialog
from desktop.ssh_tunnel import close_ssh_tunnel
from desktop.theme import set_process_dpi_awareness
from desktop.window_icon import is_tk_shutdown_noise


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


def _goodbye() -> None:
    print("Closing the desktop. Goodbye.", flush=True)


def main() -> None:
    set_process_dpi_awareness()
    _quiet_noisy_loggers()
    said_goodbye = False
    try:
        while True:
            employee = AuthDialog.show()
            if employee is None:
                if not said_goodbye:
                    _goodbye()
                return

            _audit_login(employee.username)
            app = None
            try:
                app = DatabaseAutomationApp(connection=None, employee=employee)
                app.mainloop()
            except BaseException as exc:
                if is_tk_shutdown_noise(exc):
                    if not said_goodbye:
                        _goodbye()
                        said_goodbye = True
                    return
                raise
            finally:
                close_ssh_tunnel()

            if app is None or not app.disconnect_requested:
                if not said_goodbye:
                    _goodbye()
                return
    except BaseException as exc:
        if is_tk_shutdown_noise(exc):
            if not said_goodbye:
                _goodbye()
            return
        raise


if __name__ == "__main__":
    try:
        main()
    except BaseException as exc:
        if is_tk_shutdown_noise(exc):
            _goodbye()
            sys.exit(0)
        raise
