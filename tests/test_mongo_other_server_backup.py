"""MongoDB Remote Linux Server backup: dump on DB host, copy to destination."""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

from backend.models.schemas import (
    BackupMethod,
    BackupMode,
    BackupRequest,
    BackupSourceType,
    DatabaseType,
)
from backend.services.backup_service import BackupService


CONN_SSH = {
    "ssh_host": "192.168.1.73",
    "fallback_host": "192.168.1.73",
    "ssh_port": 22,
    "username": "mongodb",
    "password": "ssh-secret",
    "mongodump_path": "",
    "remote_backup_dir": "/mnt/backup",
}

DEST_SSH = {
    "ssh_host": "192.168.1.159",
    "fallback_host": "192.168.1.159",
    "ssh_port": 22,
    "username": "ubuntu",
    "password": "dest-secret",
    "mongodump_path": "",
    "remote_backup_dir": "/mnt",
}


def _conn() -> SimpleNamespace:
    return SimpleNamespace(
        host="127.0.0.1",
        port=55000,
        username="riya",
        password="mongo-secret",
        database="amazon_db",
        extra_options={
            "auth_source": "admin",
            "mongo_host": "192.168.1.73",
            "mongo_port": 27018,
            "ssh_enabled": True,
            "ssh_host": "192.168.1.73",
            "linux_username": "mongodb",
            "linux_password": "ssh-secret",
        },
    )


def test_other_server_runs_mongodump_on_db_host_then_copies(monkeypatch, tmp_path: Path) -> None:
    dump_cmds: list[str] = []
    downloads: list[tuple] = []
    uploads: list[tuple] = []
    removed: list[str] = []

    monkeypatch.setattr(
        "backend.services.ssh_client.ssh_options_for_backup",
        lambda request, conn: dict(DEST_SSH),
    )
    monkeypatch.setattr(
        "backend.services.ssh_client.ssh_options_from_connection",
        lambda conn: dict(CONN_SSH),
    )

    def fake_resolve_dump(ssh, preferred=None):
        host = ssh["ssh_host"]
        if host == "192.168.1.73":
            return "/opt/bin/mongodump"
        raise RuntimeError(f"mongodump was not found on the Linux server ({host}).")

    monkeypatch.setattr(
        "backend.services.ssh_client.resolve_remote_mongodump_path",
        fake_resolve_dump,
    )
    monkeypatch.setattr(
        "backend.services.ssh_client.resolve_remote_mongo_endpoint",
        lambda conn, ssh, prefer_loopback=False: ("127.0.0.1", 27018),
    )
    monkeypatch.setattr(
        "backend.services.ssh_client.ensure_remote_backup_dir",
        lambda ssh, preferred=None, allow_fallback=True: "/mnt",
    )
    monkeypatch.setattr(
        "backend.services.ssh_client.prepare_remote_output_dir",
        lambda ssh, path: path,
    )
    monkeypatch.setattr(
        "backend.services.ssh_client.flatten_remote_mongodump_output",
        lambda *_args, **_kwargs: None,
    )

    def fake_run_ssh(**kwargs):
        command = kwargs.get("command", "")
        dump_cmds.append(command)
        if "find " not in command:
            assert kwargs["ssh_host"] == "192.168.1.73"
        if "find " in command:
            return 0, "/tmp/mongo_backup_x/amazon_db/users.bson\n", ""
        return 0, "", ""

    monkeypatch.setattr("backend.services.ssh_client.run_ssh_command", fake_run_ssh)

    def fake_download(ssh, remote, local):
        downloads.append((ssh["ssh_host"], remote, str(local)))
        Path(local).mkdir(parents=True, exist_ok=True)
        (Path(local) / "users.bson").write_bytes(b"bson")

    def fake_upload(ssh, local, remote):
        uploads.append((ssh["ssh_host"], str(local), remote))

    monkeypatch.setattr(
        "backend.services.ssh_client.download_remote_directory",
        fake_download,
    )
    monkeypatch.setattr(
        "backend.services.ssh_client.upload_remote_directory",
        fake_upload,
    )
    monkeypatch.setattr(
        "backend.services.ssh_client.remove_remote_path",
        lambda ssh, path: removed.append(path),
    )

    request = BackupRequest(
        profile="Mongodb_Test1",
        db_type=DatabaseType.MONGODB,
        method=BackupMethod.MONGODUMP,
        backup_mode=BackupMode.FULL,
        database="amazon_db",
        backup_source=BackupSourceType.OTHER_SERVER,
        use_remote_exec=True,
        remote_output_dir="/mnt",
        external_ssh_host="192.168.1.159",
        external_ssh_username="ubuntu",
        external_ssh_password="dest-secret",
        backup_folder_name="mongo_backup_<timestamp>",
    )

    result = BackupService()._backup_mongodb_remote(request, _conn(), None)
    assert str(result).startswith("/mnt/mongo_backup_")
    dump_cmd = next(cmd for cmd in dump_cmds if "mongodump" in cmd)
    assert "/tmp/" in dump_cmd
    assert "mongo-secret" not in dump_cmd
    assert "--config" in dump_cmd
    assert downloads and downloads[0][0] == "192.168.1.73"
    assert uploads and uploads[0][0] == "192.168.1.159"
    assert removed and removed[0].startswith("/tmp/")


def test_other_server_falls_back_to_destination_when_db_host_missing_tools(
    monkeypatch,
) -> None:
    used_hosts: list[str] = []

    monkeypatch.setattr(
        "backend.services.ssh_client.ssh_options_for_backup",
        lambda request, conn: dict(DEST_SSH),
    )
    monkeypatch.setattr(
        "backend.services.ssh_client.ssh_options_from_connection",
        lambda conn: dict(CONN_SSH),
    )

    def fake_resolve_dump(ssh, preferred=None):
        used_hosts.append(ssh["ssh_host"])
        if ssh["ssh_host"] == "192.168.1.159":
            return "/usr/bin/mongodump"
        raise RuntimeError("not on db host")

    monkeypatch.setattr(
        "backend.services.ssh_client.resolve_remote_mongodump_path",
        fake_resolve_dump,
    )
    monkeypatch.setattr(
        "backend.services.ssh_client.resolve_remote_mongo_endpoint",
        lambda conn, ssh, prefer_loopback=False: ("192.168.1.73", 27018),
    )
    monkeypatch.setattr(
        "backend.services.ssh_client.ensure_remote_backup_dir",
        lambda ssh, preferred=None, allow_fallback=True: "/mnt",
    )
    monkeypatch.setattr(
        "backend.services.ssh_client.prepare_remote_output_dir",
        lambda ssh, path: path,
    )
    monkeypatch.setattr(
        "backend.services.ssh_client.flatten_remote_mongodump_output",
        lambda *_args, **_kwargs: None,
    )
    monkeypatch.setattr(
        "backend.services.ssh_client.run_ssh_command",
        lambda **kwargs: (
            0,
            "/tmp/mongo_backup_x/amazon_db/users.bson\n" if "find " in kwargs.get("command", "") else "",
            "",
        ),
    )
    monkeypatch.setattr(
        "backend.services.ssh_client.download_remote_directory",
        MagicMock(),
    )
    monkeypatch.setattr(
        "backend.services.ssh_client.upload_remote_directory",
        MagicMock(),
    )

    request = BackupRequest(
        profile="Mongodb_Test1",
        db_type=DatabaseType.MONGODB,
        method=BackupMethod.MONGODUMP,
        backup_mode=BackupMode.FULL,
        database="amazon_db",
        backup_source=BackupSourceType.OTHER_SERVER,
        use_remote_exec=True,
        remote_output_dir="/mnt",
        external_ssh_host="192.168.1.159",
        external_ssh_username="ubuntu",
        external_ssh_password="dest-secret",
    )

    BackupService()._backup_mongodb_remote(request, _conn(), None)
    assert used_hosts == ["192.168.1.73", "192.168.1.159"]


def test_unwritable_linux_folder_still_receives_the_backup(monkeypatch) -> None:
    commands: list[str] = []
    prepared: list[str] = []

    monkeypatch.setattr(
        "backend.services.ssh_client.ssh_options_for_backup",
        lambda request, conn: dict(CONN_SSH),
    )
    monkeypatch.setattr(
        "backend.services.ssh_client.ssh_options_from_connection",
        lambda conn: dict(CONN_SSH),
    )
    monkeypatch.setattr(
        "backend.services.ssh_client.resolve_remote_mongodump_path",
        lambda ssh, preferred=None: "/usr/bin/mongodump",
    )
    monkeypatch.setattr(
        "backend.services.ssh_client.resolve_remote_mongo_endpoint",
        lambda conn, ssh, prefer_loopback=False: ("127.0.0.1", 27018),
    )
    monkeypatch.setattr(
        "backend.services.ssh_client.ensure_remote_backup_dir",
        lambda ssh, preferred=None, allow_fallback=True: (_ for _ in ()).throw(
            RuntimeError(
                "Could not create or write to your selected folder '/riya/standalone' "
                "on the Linux server (exit 1)."
            )
        ),
    )
    monkeypatch.setattr(
        "backend.services.ssh_client.remote_directory_exists",
        lambda ssh, path: path == "/riya/standalone",
    )

    def fake_prepare(ssh, path):
        prepared.append(path)
        assert ssh["username"] == "mongodb"
        return path

    monkeypatch.setattr("backend.services.ssh_client.prepare_remote_output_dir", fake_prepare)
    monkeypatch.setattr(
        "backend.services.ssh_client.flatten_remote_mongodump_output",
        lambda *_args, **_kwargs: None,
    )
    monkeypatch.setattr(
        "backend.services.ssh_client.run_ssh_command",
        lambda **kwargs: commands.append(kwargs["command"])
        or (
            0,
            "/riya/standalone/backups/whole_backup_x/admin/users.bson\n"
            if "find " in kwargs.get("command", "")
            else "",
            "",
        ),
    )

    request = BackupRequest(
        profile="Mongodb_Test1",
        db_type=DatabaseType.MONGODB,
        method=BackupMethod.MONGODUMP,
        backup_mode=BackupMode.FULL,
        database="admin",
        backup_source=BackupSourceType.CONNECTED_SERVER,
        use_remote_exec=True,
        remote_output_dir="/riya/standalone",
        backup_folder_name="whole_backup",
    )

    result = BackupService()._backup_mongodb_remote(request, _conn(), None)
    assert str(result).startswith("/riya/standalone/backups/whole_backup_")
    assert prepared == [str(result)]
    assert any(str(result) in cmd for cmd in commands)
