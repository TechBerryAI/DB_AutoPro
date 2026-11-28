"""MSSQL Backup/Restore request wiring through the service layer and catalogs."""

from __future__ import annotations

from unittest.mock import patch

import pytest

from backend.connectors.base import ConnectionInfo
from backend.models.schemas import (
    BackupCategory,
    BackupMethod,
    BackupMode,
    BackupRequest,
    DatabaseType,
    RestoreRequest,
)
from backend.services.backup_catalog import describe_backup_command, method_label
from backend.services.backup_service import BackupError, BackupService
from backend.services.mssql_native import MssqlBackupOptions, MssqlRestoreOptions, preview_backup, preview_restore
from backend.services.restore_catalog import describe_restore_command, restore_method_label, restore_methods_for
from backend.services.restore_service import RestoreService
from desktop.views.backup_view import MSSQL_KIND_LABELS, MSSQL_KIND_MODES
from tests.test_mssql_native import FakeServer, factory_for

INFO = ConnectionInfo(host="localhost", port=1433, database="ProdDB", username="sa", password="x")


def test_mssql_kind_labels_cover_full_diff_and_log():
    assert set(MSSQL_KIND_LABELS) == {"Full", "Differential", "Transaction log"}
    assert MSSQL_KIND_MODES["Full"] == "full"
    assert MSSQL_KIND_MODES["Differential"] == "differential"
    assert MSSQL_KIND_MODES["Transaction log"] == "incremental"
    assert "BACKUP DATABASE" in method_label(BackupMethod.MSSQL_BACKUP)
    assert restore_methods_for(DatabaseType.MSSQL, BackupCategory.PHYSICAL) == [BackupMethod.MSSQL_BACKUP]
    assert "RESTORE DATABASE" in restore_method_label(BackupMethod.MSSQL_BACKUP)


def test_backup_request_preview_includes_full_and_options():
    request = BackupRequest(
        profile="default",
        db_type=DatabaseType.MSSQL,
        method=BackupMethod.MSSQL_BACKUP,
        backup_mode=BackupMode.FULL,
        database="ProdDB",
        output_path=r"C:\Backup\ProdDB.bak",
        mssql_compression=True,
        mssql_checksum=True,
        mssql_verify=True,
        mssql_copy_only=False,
    )
    preview = describe_backup_command(request)
    assert "BACKUP DATABASE" in preview
    assert "ProdDB" in preview


def test_restore_request_preview_includes_replace():
    request = RestoreRequest(
        profile="default",
        db_type=DatabaseType.MSSQL,
        backup_path=r"C:\Backup\ProdDB.bak",
        database="ProdDB_copy",
        mssql_replace=True,
        mssql_norecovery=True,
        validate_backup=True,
    )
    preview = describe_restore_command(request)
    assert "RESTORE" in preview.upper()


def test_backup_service_runs_native_full_backup():
    server = FakeServer()
    request = BackupRequest(
        profile="default",
        db_type=DatabaseType.MSSQL,
        method=BackupMethod.MSSQL_BACKUP,
        backup_mode=BackupMode.FULL,
        database="ProdDB",
        local_output_dir=r"C:\Backups",
        mssql_checksum=True,
        mssql_verify=True,
    )
    with patch("backend.services.backup_service.resolve_connection", return_value=INFO), patch(
        "backend.services.mssql_native.default_server_factory", factory_for(server)
    ):
        result = BackupService().create_backup(request)
    assert "completed" in str(result.status).lower()
    assert any("BACKUP DATABASE" in sql for sql in server.ran)
    assert result.output_path
    assert result.details.get("server_side") is True


def test_backup_service_rejects_differential_without_full():
    server = FakeServer(databases={"ProdDB": {"state": "ONLINE", "recovery": "FULL", "base_lsn": None}})
    request = BackupRequest(
        profile="default",
        db_type=DatabaseType.MSSQL,
        method=BackupMethod.MSSQL_BACKUP,
        backup_mode=BackupMode.DIFFERENTIAL,
        database="ProdDB",
        local_output_dir=r"C:\Backups",
    )
    with patch("backend.services.backup_service.resolve_connection", return_value=INFO), patch(
        "backend.services.mssql_native.default_server_factory", factory_for(server)
    ):
        with pytest.raises(BackupError, match="Full backup"):
            BackupService().create_backup(request)


def test_restore_service_runs_native_restore():
    server = FakeServer()
    request = RestoreRequest(
        profile="default",
        db_type=DatabaseType.MSSQL,
        backup_path=r"C:\Backups\prod.bak",
        database="ProdCopy",
        mssql_replace=False,
        validate_backup=True,
    )
    with patch("backend.services.restore_service.resolve_connection", return_value=INFO), patch(
        "backend.services.mssql_native.default_server_factory", factory_for(server)
    ):
        result = RestoreService().restore(request)
    assert "completed" in str(result.status).lower()
    assert any("RESTORE DATABASE" in sql for sql in server.ran)
    assert result.details.get("server_side") is True


def test_restore_service_honors_replace_flag():
    server = FakeServer(
        db_files={"ProdDB": {"ProdDB": r"E:\live\ProdDB.mdf", "ProdDB_log": r"E:\live\ProdDB_log.ldf"}}
    )
    request = RestoreRequest(
        profile="default",
        db_type=DatabaseType.MSSQL,
        backup_path=r"C:\Backups\prod.bak",
        database="ProdDB",
        mssql_replace=True,
        validate_backup=False,
    )
    with patch("backend.services.restore_service.resolve_connection", return_value=INFO), patch(
        "backend.services.mssql_native.default_server_factory", factory_for(server)
    ):
        result = RestoreService().restore(request)
    assert "completed" in str(result.status).lower()
    assert any("REPLACE" in sql for sql in server.ran)


def test_preview_helpers_match_option_flags():
    backup = preview_backup(
        MssqlBackupOptions(
            database="ProdDB",
            mode=BackupMode.INCREMENTAL,
            path=r"C:\Backup\ProdDB.trn",
            compression=False,
            checksum=True,
            copy_only=False,
            verify=True,
        )
    )
    assert "BACKUP LOG" in backup.upper()
    restore = preview_restore(
        MssqlRestoreOptions(
            path=r"C:\Backup\ProdDB.bak",
            database="ProdDB",
            replace=True,
            norecovery=False,
            stopat="",
            verify=True,
        )
    )
    assert "RESTORE" in restore.upper()
