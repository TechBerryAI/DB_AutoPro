"""Remote Linux backup folder safety for postgres peer-auth dumps."""

import pytest

from backend.services.ssh_client import is_unsafe_remote_backup_path


def test_system_paths_are_rejected_as_backup_targets():
    assert is_unsafe_remote_backup_path("/var/lib") is True
    assert is_unsafe_remote_backup_path("/var/lib/") is True
    assert is_unsafe_remote_backup_path("/") is True
    assert is_unsafe_remote_backup_path("/etc") is True
    assert is_unsafe_remote_backup_path("/usr") is True


def test_dedicated_backup_paths_are_allowed():
    assert is_unsafe_remote_backup_path("/mnt/backup") is False
    assert is_unsafe_remote_backup_path("/home/root/db_autopro_backups") is False
    assert is_unsafe_remote_backup_path("/tmp/db_autopro_backups") is False
    assert is_unsafe_remote_backup_path("/var/lib/pgsql/db_autopro_backups") is False
    assert is_unsafe_remote_backup_path("/var/lib/postgresql/backups") is False


def test_ensure_remote_backup_dir_skips_var_lib(monkeypatch):
    from backend.services import ssh_client

    calls: list[str] = []

    def fake_run(*, command: str, timeout: int = 60, **kwargs):
        del timeout, kwargs
        calls.append(command)
        if 'printf %s "$HOME"' in command:
            return 0, "/root", ""
        if "mkdir -p '/mnt/backup'" in command or 'mkdir -p "/mnt/backup"' in command or "mkdir -p /mnt/backup" in command:
            return 0, "ok", ""
        # Exact system dir /var/lib (not /var/lib/pgsql/...) must never be used.
        if "mkdir -p '/var/lib'" in command or 'mkdir -p "/var/lib"' in command or command.endswith("mkdir -p /var/lib"):
            raise AssertionError("unsafe /var/lib must not be mkdir'd as backup root")
        if "mkdir -p" in command and "/mnt/backup" in command:
            return 0, "ok", ""
        return 1, "", "denied"

    monkeypatch.setattr(ssh_client, "run_ssh_command", fake_run)

    path = ssh_client.ensure_remote_backup_dir(
        {
            "ssh_host": "192.168.1.159",
            "fallback_host": "192.168.1.159",
            "ssh_port": 22,
            "username": "root",
            "password": "x",
        },
        "/var/lib",
    )
    assert path == "/mnt/backup"
    assert any("/mnt/backup" in cmd for cmd in calls)


def test_user_selected_path_is_not_silently_replaced(monkeypatch):
    from backend.services import ssh_client

    def fake_run(*, command: str, timeout: int = 60, **kwargs):
        del timeout, kwargs
        if "/data/my_backups" in command and "mkdir -p" in command:
            return 0, "ok", ""
        if "/mnt/backup" in command:
            raise AssertionError("must not fall back to /mnt/backup for an explicit user path")
        return 1, "", "denied"

    monkeypatch.setattr(ssh_client, "run_ssh_command", fake_run)

    path = ssh_client.ensure_remote_backup_dir(
        {
            "ssh_host": "192.168.1.159",
            "fallback_host": "192.168.1.159",
            "ssh_port": 22,
            "username": "root",
            "password": "x",
        },
        "/data/my_backups",
        allow_fallback=False,
    )
    assert path == "/data/my_backups"


def test_user_selected_path_fails_clearly_when_unwritable(monkeypatch):
    from backend.services import ssh_client

    def fake_run(*, command: str, timeout: int = 60, **kwargs):
        del timeout, kwargs, command
        return 1, "", "Permission denied"

    monkeypatch.setattr(ssh_client, "run_ssh_command", fake_run)

    with pytest.raises(RuntimeError, match="selected folder"):
        ssh_client.ensure_remote_backup_dir(
            {
                "ssh_host": "192.168.1.159",
                "fallback_host": "192.168.1.159",
                "ssh_port": 22,
                "username": "root",
                "password": "x",
            },
            "/data/locked",
            allow_fallback=False,
        )


def test_ensure_postgres_writable_falls_back_to_tmp(monkeypatch):
    from backend.services import ssh_client

    def fake_run(*, command: str, timeout: int = 60, **kwargs):
        del timeout, kwargs
        if "/tmp/db_autopro_backups" in command and "printf ok" in command:
            return 0, "ok", ""
        return 1, "", "Permission denied"

    monkeypatch.setattr(ssh_client, "run_ssh_command", fake_run)

    path = ssh_client.ensure_remote_dir_writable_by_postgres(
        {
            "ssh_host": "192.168.1.159",
            "fallback_host": "192.168.1.159",
            "ssh_port": 22,
            "username": "root",
            "password": "x",
        },
        "/var/lib",
    )
    assert path == "/tmp/db_autopro_backups"


def test_postgres_writable_keeps_user_path_without_fallback(monkeypatch):
    from backend.services import ssh_client

    def fake_run(*, command: str, timeout: int = 60, **kwargs):
        del timeout, kwargs
        if "/data/my_backups" in command and "printf ok" in command:
            return 0, "ok", ""
        return 1, "", "Permission denied"

    monkeypatch.setattr(ssh_client, "run_ssh_command", fake_run)

    path = ssh_client.ensure_remote_dir_writable_by_postgres(
        {
            "ssh_host": "192.168.1.159",
            "fallback_host": "192.168.1.159",
            "ssh_port": 22,
            "username": "root",
            "password": "x",
        },
        "/data/my_backups",
        allow_fallback=False,
    )
    assert path == "/data/my_backups"


def test_backup_view_uses_parent_folder_when_file_selected():
    from desktop.views.backup_view import BackupView

    assert (
        BackupView._remote_backup_folder(
            "/mnt/backup/postgresql_postgres_full_20261112_145907.sql"
        )
        == "/mnt/backup"
    )
    assert BackupView._remote_backup_folder("/data/my_backups") == "/data/my_backups"


_SSH = {
    "ssh_host": "192.168.1.73",
    "fallback_host": "192.168.1.73",
    "ssh_port": 22,
    "username": "mongodb",
    "password": "linux-secret",
}


def test_prepare_uses_the_ssh_user_when_the_folder_is_writable(monkeypatch):
    from backend.services import ssh_client

    calls: list[str] = []

    def fake_run(*, command: str, timeout: int = 60, stdin_text=None, **kwargs):
        del timeout, kwargs
        calls.append(command)
        assert stdin_text is None
        if command.startswith("mkdir -p --"):
            return 0, "ok", ""
        raise AssertionError(command)

    monkeypatch.setattr(ssh_client, "run_ssh_command", fake_run)
    path = ssh_client.prepare_remote_output_dir(
        _SSH, "/riya/standalone/whole_backup_20261210"
    )
    assert path == "/riya/standalone/whole_backup_20261210"
    assert len(calls) == 1
    assert "sudo" not in calls[0]


def test_prepare_creates_only_the_backup_folder_with_sudo(monkeypatch):
    from backend.services import ssh_client

    calls: list[str] = []

    def fake_run(*, command: str, timeout: int = 60, stdin_text=None, **kwargs):
        del timeout, kwargs, stdin_text
        calls.append(command)
        if command.startswith("mkdir -p --"):
            return 1, "", "Permission denied"
        if command.startswith("sudo -n "):
            return 0, "ok", ""
        raise AssertionError(command)

    monkeypatch.setattr(ssh_client, "run_ssh_command", fake_run)
    child = "/riya/standalone/whole_backup_20261210"
    assert ssh_client.prepare_remote_output_dir(_SSH, child) == child
    sudo = calls[-1]
    assert "sudo -n " in sudo
    assert child in sudo
    assert f"chown -- mongodb {child}" in sudo
    assert "chmod" not in sudo
    assert "linux-secret" not in sudo


def test_prepare_sends_the_linux_password_only_on_stdin(monkeypatch):
    from backend.services import ssh_client

    seen: list[tuple[str, str | None]] = []

    def fake_run(*, command: str, timeout: int = 60, stdin_text=None, **kwargs):
        del timeout, kwargs
        seen.append((command, stdin_text))
        if command.startswith("sudo -S "):
            return 0, "ok", ""
        return 1, "", "a password is required"

    monkeypatch.setattr(ssh_client, "run_ssh_command", fake_run)
    child = "/riya/standalone/whole_backup_20261210"
    assert ssh_client.prepare_remote_output_dir(_SSH, child) == child
    command, stdin_text = seen[-1]
    assert command.startswith("sudo -S -p '' ")
    assert "linux-secret" not in command
    assert stdin_text == "linux-secret\n"
    assert child in command


def test_prepare_hides_the_password_when_sudo_fails(monkeypatch):
    from backend.services import ssh_client

    def fake_run(*, command: str, timeout: int = 60, stdin_text=None, **kwargs):
        del timeout, kwargs, stdin_text
        return 1, "", "sudo: linux-secret is not accepted"

    monkeypatch.setattr(ssh_client, "run_ssh_command", fake_run)
    with pytest.raises(RuntimeError, match="REDACTED") as raised:
        ssh_client.prepare_remote_output_dir(_SSH, "/riya/standalone/whole_backup_20261210")
    assert "linux-secret" not in str(raised.value)
    assert "parent folder was not changed" in str(raised.value)
