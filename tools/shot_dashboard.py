"""Launch the real app (no sign-in) and save a landing-dashboard screenshot."""

from __future__ import annotations

import sys
import time
from pathlib import Path

from desktop.theme import set_process_dpi_awareness

set_process_dpi_awareness()

from backend.models.schemas import UserRole  # noqa: E402
from desktop.app import DatabaseAutomationApp  # noqa: E402
from desktop.employee_store import EmployeeSession  # noqa: E402


def main() -> None:
    out = Path(sys.argv[1] if len(sys.argv) > 1 else "assets/dashboard_win10_light.png")
    emp = EmployeeSession(username="Ganesh_4617", full_name="Ganesh", role=list(UserRole)[0])
    app = DatabaseAutomationApp(connection=None, employee=emp)
    app.attributes("-topmost", True)
    end = time.time() + 9
    while time.time() < end:
        app.update()
        app.update_idletasks()
        time.sleep(0.05)
    app.lift()
    app.focus_force()
    app.update()
    from PIL import ImageGrab

    x, y, w, h = app.winfo_rootx(), app.winfo_rooty(), app.winfo_width(), app.winfo_height()
    ImageGrab.grab(bbox=(x, y, x + w, y + h)).save(out)
    print("saved", out, w, h)
    try:
        app.destroy()
    except Exception:
        pass


if __name__ == "__main__":
    main()
