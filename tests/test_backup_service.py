"""Backup service tests."""

from pathlib import Path
from unittest.mock import patch

import pytest

from backend.core.exceptions import BackupError
from backend.models.schemas import (
    BackupCategory,
    BackupMethod,
    BackupMode,
    BackupRequest,
    DatabaseType,
    backup_methods_for,
)
from backend.services.backup_service import BackupService


@pytest.fixture
def backup_service(tmp_path):
    with patch("backend.services.backup_service.get_settings") as mock_settings:
        settings = mock_settings.return_value
        settings.backup.output_dir = tmp_path
        settings.backup.compression = False
        settings.backup.compression_format = "none"
        settings.backup.retention_days = 7
        yield BackupService()


def test_list_backups_empty(backup_service):
    assert backup_service.list_backups() == []


def test_validate_backup_missing(backup_service):
    with pytest.raises(BackupError):
        backup_service.validate_backup("/nonexistent/path.sql")


def test_validate_backup_valid_file(backup_service, tmp_path):
    backup_file = tmp_path / "test.sql"
    backup_file.write_text("SELECT 1;")
    assert backup_service.validate_backup(str(backup_file)) is True


def test_apply_retention_policy(backup_service, tmp_path):
    old_file = tmp_path / "old_backup.sql"
    old_file.write_text("data")
    import os
    import time
    old_time = time.time() - (40 * 86400)
    os.utime(old_file, (old_time, old_time))
    deleted = backup_service.apply_retention_policy()
    assert deleted >= 1


def test_postgresql_logical_methods_include_dumpall():
    methods = backup_methods_for(DatabaseType.POSTGRESQL, BackupCategory.LOGICAL)
    assert BackupMethod.PG_DUMP in methods
    assert BackupMethod.PG_DUMPALL in methods


def test_pg_dumpall_local_output_uses_cluster_filename(backup_service, tmp_path):
    request = BackupRequest(
        profile="default",
        db_type=DatabaseType.POSTGRESQL,
        method=BackupMethod.PG_DUMPALL,
        backup_mode=BackupMode.FULL,
        database=None,
        local_output_dir=str(tmp_path),
    )
    path = backup_service._resolve_output_path(request)
    assert path.parent == tmp_path
    assert path.name.startswith("all_db_backup_")
    assert path.suffix == ".sql"


def test_pg_dump_single_db_output_unchanged(backup_service, tmp_path):
    request = BackupRequest(
        profile="default",
        db_type=DatabaseType.POSTGRESQL,
        method=BackupMethod.PG_DUMP,
        backup_mode=BackupMode.FULL,
        database="company_db",
        local_output_dir=str(tmp_path),
    )
    path = backup_service._resolve_output_path(request)
    assert path.name.startswith("postgresql_company_db_full_")
    assert path.suffix == ".sql"
