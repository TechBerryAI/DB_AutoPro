"""Plain SQL COPY vs INSERT data export flags for pg_dump."""

from pathlib import Path
from unittest.mock import patch

from backend.connectors.base import ConnectionInfo
from backend.models.schemas import (
    BackupMethod,
    BackupMode,
    BackupRequest,
    BackupSourceType,
    DatabaseType,
    PgDataExportMethod,
    PgDumpFormat,
)
from backend.services.backup_catalog import (
    build_pg_dump_data_args,
    build_pg_dump_extra_args,
    describe_backup_command,
    pg_dump_output_basename,
    resolve_pg_dump_database,
)
from backend.services.pg_tools import assert_pg_plain_sql_data_style


def _plain_request(**kwargs) -> BackupRequest:
    base = dict(
        profile="default",
        db_type=DatabaseType.POSTGRESQL,
        method=BackupMethod.PG_DUMP,
        backup_mode=BackupMode.FULL,
        database="company_db",
        pg_dump_format=PgDumpFormat.PLAIN,
    )
    base.update(kwargs)
    return BackupRequest(**base)


def test_copy_mode_has_format_plain_without_inserts():
    request = _plain_request(pg_data_export_method=PgDataExportMethod.COPY)
    assert build_pg_dump_data_args(request) == []
    args = build_pg_dump_extra_args(request)
    assert "--format=plain" in args
    assert "--inserts" not in args
    assert "--rows-per-insert=100" not in args


def test_insert_mode_adds_inserts_and_rows_per_insert():
    request = _plain_request(pg_data_export_method=PgDataExportMethod.INSERT)
    assert build_pg_dump_data_args(request) == ["--inserts", "--rows-per-insert=100"]
    args = build_pg_dump_extra_args(request)
    assert "--format=plain" in args
    assert "--inserts" in args
    assert "--rows-per-insert=100" in args


def test_insert_flags_not_applied_to_custom_format():
    request = _plain_request(
        pg_dump_format=PgDumpFormat.CUSTOM,
        pg_data_export_method=PgDataExportMethod.INSERT,
    )
    assert build_pg_dump_data_args(request) == []
    assert "--inserts" not in build_pg_dump_extra_args(request)


def test_resolve_database_prefers_request_not_connection_default():
    assert resolve_pg_dump_database(_plain_request(database="student_db"), "postgres") == "student_db"
    assert resolve_pg_dump_database(_plain_request(database=None), "labdb") == "labdb"


def test_output_basename_uses_selected_database():
    name = pg_dump_output_basename(_plain_request(database="company_db"), database="company_db")
    assert name.startswith("postgresql_company_db_full_")
    assert name.endswith(".sql")


def test_remote_preview_uses_selected_database_and_insert_flags():
    conn = ConnectionInfo(
        host="127.0.0.1",
        port=5432,
        database="postgres",
        username="postgres",
        password="secret",
        extra_options={
            "ssh_enabled": True,
            "ssh_host": "192.168.1.159",
            "linux_username": "root",
            "db_host": "192.168.1.159",
            "db_port": 5432,
        },
    )
    request = _plain_request(
        database="company_db",
        use_remote_exec=True,
        backup_source=BackupSourceType.CONNECTED_SERVER,
        remote_output_dir="/mnt/backup",
        pg_data_export_method=PgDataExportMethod.INSERT,
    )
    with patch("backend.services.backup_catalog.resolve_connection", return_value=conn):
        preview = describe_backup_command(request)

    assert 'ssh root@192.168.1.159 "' in preview
    assert "-d company_db" in preview
    assert "--format=plain" in preview
    assert "--inserts" in preview
    assert "--rows-per-insert=100" in preview
    assert "/mnt/backup/postgresql_company_db_full_<timestamp>.sql" in preview
    assert "output.sql" not in preview
    # Must not fall back to the connection default database name.
    assert "-d postgres " not in preview and not preview.rstrip('"\n').endswith("-d postgres")


def test_remote_preview_copy_mode_omits_inserts():
    conn = ConnectionInfo(
        host="127.0.0.1",
        port=5432,
        database="postgres",
        username="postgres",
        password="secret",
        extra_options={
            "ssh_enabled": True,
            "ssh_host": "192.168.1.159",
            "linux_username": "root",
            "db_host": "192.168.1.159",
            "db_port": 5432,
        },
    )
    request = _plain_request(
        database="student_db",
        use_remote_exec=True,
        backup_source=BackupSourceType.CONNECTED_SERVER,
        remote_output_dir="/mnt/backup",
        pg_data_export_method=PgDataExportMethod.COPY,
    )
    with patch("backend.services.backup_catalog.resolve_connection", return_value=conn):
        preview = describe_backup_command(request)

    assert "-d student_db" in preview
    assert "--format=plain" in preview
    assert "--inserts" not in preview
    assert "/mnt/backup/postgresql_student_db_full_<timestamp>.sql" in preview


def test_assert_copy_and_insert_data_styles(tmp_path: Path):
    copy_sql = tmp_path / "copy.sql"
    copy_sql.write_text(
        "--\n-- PostgreSQL database dump\n--\n"
        "CREATE TABLE public.t (id int);\n"
        "COPY public.t (id) FROM stdin;\n1\n\\.\n",
        encoding="utf-8",
    )
    assert_pg_plain_sql_data_style(copy_sql, "copy")

    insert_sql = tmp_path / "insert.sql"
    insert_sql.write_text(
        "--\n-- PostgreSQL database dump\n--\n"
        "CREATE TABLE public.t (id int);\n"
        "INSERT INTO public.t VALUES (1);\n",
        encoding="utf-8",
    )
    assert_pg_plain_sql_data_style(insert_sql, "insert")

    try:
        assert_pg_plain_sql_data_style(copy_sql, "insert")
        raise AssertionError("expected mismatch")
    except ValueError as exc:
        assert "INSERT" in str(exc)

    try:
        assert_pg_plain_sql_data_style(insert_sql, "copy")
        raise AssertionError("expected mismatch")
    except ValueError as exc:
        assert "COPY" in str(exc)
