"""Audit timestamps are shown in the machine's local timezone."""

import calendar
import json
import time
from types import SimpleNamespace

import pytest

from backend.core.logging import to_local_time
from backend.services.monitoring_service import MonitoringService
from backend.services.report_service import ReportService

# 2026-12-15 20:34:08 UTC; an independent expectation via time.localtime.
EPOCH = calendar.timegm((2026, 12, 15, 20, 34, 8, 0, 0, 0))
LOCAL_STAMP = time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(EPOCH))


def _line(action: str, timestamp: str) -> str:
    return json.dumps(
        {
            "timestamp": timestamp,
            "level": "INFO",
            "message": f"{action} on desktop by alice: success",
            "data": {"action": action, "user": "alice", "resource": "desktop", "status": "success"},
        }
    )


@pytest.fixture
def service(tmp_path, monkeypatch):
    audit_path = tmp_path / "audit.log"
    audit_path.write_text(_line("login", "2026-12-15T20:34:08.123456+00:00") + "\n", encoding="utf-8")
    svc = MonitoringService()
    monkeypatch.setattr(svc.settings.logging, "audit_log_path", audit_path)
    return svc


@pytest.mark.parametrize(
    "raw",
    ["2026-12-15T20:34:08.5+00:00", "2026-12-15T20:34:08", "2026-12-16T02:04:08+05:30"],
)
def test_to_local_time(raw):
    local = to_local_time(raw)
    assert local is not None
    assert local.timestamp() == pytest.approx(EPOCH, abs=1)
    assert local.strftime("%Y-%m-%d %H:%M:%S") == LOCAL_STAMP


def test_audit_view_line_uses_local_time(service):
    pytest.importorskip("customtkinter")
    from desktop.views.monitoring_view import MonitoringView

    (line,) = service.get_audit_logs()
    assert MonitoringView._format_line(line) == f"{LOCAL_STAMP}  INFO     login on desktop by alice: success"
    assert MonitoringView._format_line(_line("login", "bad")).startswith("bad  INFO")


def test_recent_activity_uses_local_time(service):
    (event,) = service.get_recent_activity()
    assert event["time"] == LOCAL_STAMP[11:]


def test_login_is_not_counted_as_report_operation(service):
    reports = ReportService.__new__(ReportService)
    reports.monitoring = service
    assert reports._count_audit_on_date(to_local_time("2026-12-15T20:34:08").date(), None) == (0, 0)


def test_login_is_audited(monkeypatch):
    pytest.importorskip("customtkinter")
    from desktop import main as desktop_main

    rows = []
    audit = SimpleNamespace(log=lambda *args: rows.append(args))
    sessions = iter([SimpleNamespace(username="alice"), None])
    app = SimpleNamespace(mainloop=lambda: None, disconnect_requested=True)
    monkeypatch.setattr(desktop_main, "get_audit_logger", lambda: audit)
    monkeypatch.setattr(desktop_main, "set_process_dpi_awareness", lambda: None)
    monkeypatch.setattr(desktop_main, "_quiet_noisy_loggers", lambda: None)
    monkeypatch.setattr(desktop_main, "close_ssh_tunnel", lambda: None)
    monkeypatch.setattr(desktop_main.AuthDialog, "show", lambda: next(sessions))
    monkeypatch.setattr(desktop_main, "DatabaseAutomationApp", lambda **_: app)

    desktop_main.main()
    assert rows == [("login", "alice", "desktop", "success")]
