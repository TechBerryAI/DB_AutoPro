"""PostgreSQL logical backups default to readable Plain SQL (.sql)."""

from backend.models.schemas import (
    BackupMethod,
    BackupMode,
    BackupRequest,
    DatabaseType,
    PgDumpFormat,
)
from backend.services.backup_catalog import (
    build_pg_dump_format_args,
    resolve_pg_dump_format,
    resolve_pg_file_extension,
)


def test_unset_format_defaults_to_plain_sql():
    request = BackupRequest(
        profile="default",
        db_type=DatabaseType.POSTGRESQL,
        method=BackupMethod.PG_DUMP,
        backup_mode=BackupMode.FULL,
        database="postgres",
    )
    assert resolve_pg_dump_format(request) == PgDumpFormat.PLAIN
    assert resolve_pg_file_extension(request) == "sql"
    assert build_pg_dump_format_args(request) == ["--format=plain"]


def test_custom_format_uses_dump_extension():
    request = BackupRequest(
        profile="default",
        db_type=DatabaseType.POSTGRESQL,
        method=BackupMethod.PG_DUMP,
        backup_mode=BackupMode.FULL,
        database="postgres",
        pg_dump_format=PgDumpFormat.CUSTOM,
    )
    assert resolve_pg_file_extension(request) == "dump"
    assert build_pg_dump_format_args(request) == ["--format=custom", "--compress=6"]


def test_sql_output_path_forces_plain_even_if_custom_selected():
    request = BackupRequest(
        profile="default",
        db_type=DatabaseType.POSTGRESQL,
        method=BackupMethod.PG_DUMP,
        backup_mode=BackupMode.FULL,
        database="postgres",
        pg_dump_format=PgDumpFormat.CUSTOM,
        output_path="/mnt/backup/demo.sql",
    )
    assert resolve_pg_dump_format(request) == PgDumpFormat.PLAIN
    assert resolve_pg_file_extension(request) == "sql"


def test_remote_server_backup_always_plain_sql():
    """Files kept on Linux must be cat-readable Plain SQL, never PGDMP custom."""
    request = BackupRequest(
        profile="default",
        db_type=DatabaseType.POSTGRESQL,
        method=BackupMethod.PG_DUMP,
        backup_mode=BackupMode.FULL,
        database="postgres",
        pg_dump_format=PgDumpFormat.CUSTOM,
        use_remote_exec=True,
        remote_output_dir="/var/lib/postgresql/pg_dumpall_backup",
    )
    assert resolve_pg_dump_format(request) == PgDumpFormat.PLAIN
    assert resolve_pg_file_extension(request) == "sql"
    assert build_pg_dump_format_args(request) == ["--format=plain"]


def test_assert_readable_sql_dump_rejects_custom_magic(tmp_path):
    from backend.services.pg_tools import assert_readable_sql_dump

    plain = tmp_path / "ok.sql"
    plain.write_text("--\n-- PostgreSQL database cluster dump\n--\n", encoding="utf-8")
    assert_readable_sql_dump(plain)

    bad = tmp_path / "bad.sql"
    bad.write_bytes(b"PGDMP" + b"\x00" * 20)
    try:
        assert_readable_sql_dump(bad)
        raise AssertionError("expected ValueError")
    except ValueError as exc:
        assert "Plain SQL" in str(exc) or "custom-format" in str(exc)


def test_remote_sql_path_command_never_includes_custom_format():
    from backend.services.ssh_client import build_pg_dump_remote_command

    cmd = build_pg_dump_remote_command(
        pg_dump_path="/usr/bin/pg_dump",
        pg_host="127.0.0.1",
        pg_port=5432,
        username="postgres",
        password="secret",
        output_path="/var/lib/postgresql/backups/demo.sql",
        database="postgres",
        format_args=["--format=custom", "--compress=6"],
        extra_args=["-Fc"],
        peer_auth=True,
        ssh_username="postgres",
    )
    assert "--format=plain" in cmd
    assert "--format=custom" not in cmd
    assert "-Fc" not in cmd
    assert "--compress" not in cmd
