"""Remote Linux backup paths must stay POSIX on Windows clients."""

from pathlib import PurePosixPath

from backend.models.schemas import DatabaseType, RestoreRequest
from backend.services.restore_service import _resolve_remote_restore_source
from backend.services.ssh_client import remote_posix_path


def test_remote_posix_path_keeps_forward_slashes():
    path = remote_posix_path("/mnt/backup/postgresql_demo_full_20260101.sql")
    assert isinstance(path, PurePosixPath)
    assert str(path) == "/mnt/backup/postgresql_demo_full_20260101.sql"
    assert path.as_posix() == "/mnt/backup/postgresql_demo_full_20260101.sql"
    assert "\\" not in path.as_posix()


def test_remote_posix_path_normalizes_windows_separators():
    path = remote_posix_path(r"\mnt\backup\demo.sql")
    assert path.as_posix() == "/mnt/backup/demo.sql"


def test_restore_prefers_sql_file_over_parent_dir():
    request = RestoreRequest(
        db_type=DatabaseType.POSTGRESQL,
        backup_path="/mnt/backup/demo.sql",
        remote_source_dir="/mnt/backup",
    )
    assert _resolve_remote_restore_source(request) == "/mnt/backup/demo.sql"


def test_restore_joins_filename_with_remote_dir():
    request = RestoreRequest(
        db_type=DatabaseType.POSTGRESQL,
        backup_path="demo.sql",
        remote_source_dir="/mnt/backup",
    )
    assert _resolve_remote_restore_source(request) == "/mnt/backup/demo.sql"
