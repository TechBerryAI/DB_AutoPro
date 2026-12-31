"""Status-bar indicator blinks green only while a server is connected."""

import time

import pytest

ctk = pytest.importorskip("customtkinter")

from desktop.classic_workspace.status_blinker import BlinkingStatusDot  # noqa: E402

IDLE = "#6D6D6D"


@pytest.fixture(scope="module")
def root():
    from tests.tk_root import create_tk_root

    window = create_tk_root()
    yield window
    window.destroy()


def _pump(root, until, timeout=3.0):
    deadline = time.monotonic() + timeout
    while not until():
        assert time.monotonic() < deadline, "timed out waiting for the indicator"
        root.update()
        time.sleep(0.005)


def _color(dot):
    return dot.cget("text_color")


def test_blinks_while_started_and_stops_cleanly(root):
    dot = BlinkingStatusDot(root, idle_color=IDLE, interval_ms=20)
    dot.pack()
    assert not dot.blinking and _color(dot) == IDLE

    dot.start()
    job = dot._job
    dot.start()
    assert dot._job == job  # no second timer

    for expected in (dot.OFF_COLOR, dot.ON_COLOR, dot.OFF_COLOR):
        _pump(root, lambda c=expected: _color(dot) == c)

    job = dot._job
    dot.stop()
    assert not dot.blinking and _color(dot) == IDLE
    assert job not in root.tk.splitlist(root.tk.call("after", "info"))
    dot.destroy()


def test_stops_when_connection_disappears(root):
    state = {"connected": True}
    dot = BlinkingStatusDot(
        root, idle_color=IDLE, interval_ms=20, is_connected=lambda: state["connected"]
    )
    dot.start()
    state["connected"] = False
    _pump(root, lambda: not dot.blinking)
    assert _color(dot) == IDLE
    dot.destroy()


def test_destroying_parent_cancels_timer(root):
    parent = ctk.CTkFrame(root)
    dot = BlinkingStatusDot(parent, idle_color=IDLE, interval_ms=20)
    dot.start()
    job = dot._job
    parent.destroy()
    assert not dot.blinking
    assert job not in root.tk.splitlist(root.tk.call("after", "info"))
    dot.start()
    dot.stop()
    assert not dot.blinking


def test_workspace_indicator_follows_connection(root, tmp_path, monkeypatch):
    from backend.models.schemas import DatabaseType
    from desktop.classic_workspace.workspace_view import ClassicWorkspaceView
    from desktop.connection import ConnectionResult
    from desktop.theme import ThemeManager

    monkeypatch.setattr("desktop.connection_store.STORE_PATH", tmp_path / "saved_servers.json")
    view = ClassicWorkspaceView(root, ThemeManager(), lambda *_: None)

    def failing_refresh(**_):
        raise RuntimeError("refresh failed")

    try:
        dot = view._status_dot
        assert isinstance(dot, BlinkingStatusDot) and not dot.blinking

        # Even a failing page refresh must not leave the indicator stale.
        monkeypatch.setattr(view, "refresh", failing_refresh)
        view.set_connection(
            ConnectionResult("demo", DatabaseType.POSTGRESQL, "localhost", 5432, "u", "p", "db")
        )
        assert dot.blinking and _color(dot) == dot.ON_COLOR

        job = dot._job
        view._set_status("Selected: demo")
        view.update_session_status(version="PostgreSQL 17.1", sessions="2")
        assert dot._job == job

        view.set_connection(None)
        assert not dot.blinking and _color(dot) == IDLE
    finally:
        view.destroy()
