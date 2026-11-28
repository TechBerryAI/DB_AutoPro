"""Desktop application entry point."""

import logging

from desktop.app import DatabaseAutomationApp
from desktop.auth_dialog import AuthDialog
from desktop.ssh_tunnel import close_ssh_tunnel
from desktop.theme import set_process_dpi_awareness


def _quiet_noisy_loggers() -> None:
    """Keep SSH failures in the UI popup — not as Paramiko stack spam in the console."""
    for name in ("paramiko", "paramiko.transport", "paramiko.auth_handler"):
        logging.getLogger(name).setLevel(logging.CRITICAL)


def main() -> None:
    set_process_dpi_awareness()
    _quiet_noisy_loggers()
    while True:
        employee = AuthDialog.show()
        if employee is None:
            return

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
