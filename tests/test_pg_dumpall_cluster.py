"""pg_dumpall cluster-level Plain SQL backup: tooling, SSH, validation, filenames."""

from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest

from backend.models.schemas import (
    BackupMethod,
    BackupMode,
    BackupRequest,
    DatabaseType,
    PgDataExportMethod,
    PgDumpFormat,
)
from backend.services.backup_catalog import (
    build_pg_dump_extra_args,
    describe_backup_command,
    pg_dump_output_basename,
    resolve_pg_file_extension,
)
from backend.services.pg_tools import assert_pg_dumpall_cluster_sql, assert_readable_sql_dump
from backend.services.ssh_client import build_pg_dump_remote_command


SAMPLE_CLUSTER_SQL = """\
--
-- PostgreSQL database cluster dump
--

\\connect postgres

SET default_transaction_read_only = off;

--
-- Roles
--

CREATE ROLE postgres;
ALTER ROLE postgres WITH SUPERUSER INHERIT CREATEROLE CREATEDB LOGIN REPLICATION BYPASSRLS;

--
-- Databases
--

CREATE DATABASE company_db WITH TEMPLATE = template0 OWNER = postgres;

\\connect company_db

CREATE TABLE public.employees (
    id integer NOT NULL,
    name text,
    dept text
);

COPY public.employees (id, name, dept) FROM stdin;
1\tRahul\tIT
2\tPriya\tHR
\\.

ALTER TABLE ONLY public.employees
    ADD CONSTRAINT employees_pkey PRIMARY KEY (id);

--
-- PostgreSQL database cluster dump complete
--
"""


def _cluster_request(**kwargs) -> BackupRequest:
    base = dict(
        profile="default",
        db_type=DatabaseType.POSTGRESQL,
        method=BackupMethod.PG_DUMPALL,
        backup_mode=BackupMode.FULL,
        database=None,
    )
    base.update(kwargs)
    return BackupRequest(**base)


def _single_db_request(**kwargs) -> BackupRequest:
    base = dict(
        profile="default",
        db_type=DatabaseType.POSTGRESQL,
        method=BackupMethod.PG_DUMP,
        backup_mode=BackupMode.FULL,
        database="company_db",
        pg_dump_format=PgDumpFormat.PLAIN,
        pg_data_export_method=PgDataExportMethod.COPY,
    )
    base.update(kwargs)
    return BackupRequest(**base)


def test_single_database_uses_pg_dump_not_dumpall():
    request = _single_db_request()
    assert request.method == BackupMethod.PG_DUMP
    assert build_pg_dump_extra_args(request)
    assert "--format=plain" in build_pg_dump_extra_args(request)
    assert resolve_pg_file_extension(request) == "sql"
    name = pg_dump_output_basename(request, database="company_db", timestamp="20260101_120000")
    assert name == "postgresql_company_db_full_20260101_120000.sql"
    assert "all_db_backup" not in name


def test_entire_cluster_uses_pg_dumpall_plain_sql_filename():
    request = _cluster_request()
    assert request.method == BackupMethod.PG_DUMPALL
    assert resolve_pg_file_extension(request) == "sql"
    # Extra format/data args are for pg_dump only.
    assert build_pg_dump_extra_args(request) == []
    name = pg_dump_output_basename(request, database="cluster", timestamp="20260101_120000")
    assert name == "all_db_backup_20260101_120000.sql"


def test_remote_dumpall_command_is_plain_sql_no_custom_format():
    cmd = build_pg_dump_remote_command(
        pg_dump_path="/usr/bin/pg_dumpall",
        pg_host="127.0.0.1",
        pg_port=5432,
        username="postgres",
        password="secret",
        output_path="/mnt/backup/all_db_backup.sql",
        database=None,
        dumpall=True,
        peer_auth=True,
        ssh_username="root",
    )
    assert "pg_dumpall" in cmd
    assert "-f /mnt/backup/all_db_backup.sql" in cmd or "-f '/mnt/backup/all_db_backup.sql'" in cmd
    assert "--format=custom" not in cmd
    assert "-Fc" not in cmd
    # Peer-auth as root wraps with runuser/su to postgres OS user.
    assert "postgres" in cmd


def test_remote_dumpall_non_peer_uses_tcp_auth():
    cmd = build_pg_dump_remote_command(
        pg_dump_path="/usr/bin/pg_dumpall",
        pg_host="192.168.1.159",
        pg_port=5432,
        username="postgres",
        password="secret",
        output_path="/mnt/backup/all_db_backup.sql",
        dumpall=True,
        peer_auth=False,
    )
    assert "pg_dumpall" in cmd
    assert "-h" in cmd
    assert "192.168.1.159" in cmd
    assert "--format=" not in cmd


def test_assert_pg_dumpall_cluster_sql_accepts_reference_shape(tmp_path):
    path = tmp_path / "all_db_backup.sql"
    path.write_text(SAMPLE_CLUSTER_SQL, encoding="utf-8")
    assert_pg_dumpall_cluster_sql(path)
    assert_readable_sql_dump(path)


def test_assert_pg_dumpall_rejects_empty_and_binary(tmp_path):
    empty = tmp_path / "empty.sql"
    empty.write_text("", encoding="utf-8")
    with pytest.raises(ValueError, match="empty"):
        assert_pg_dumpall_cluster_sql(empty)

    binary = tmp_path / "fake.sql"
    binary.write_bytes(b"PGDMP" + b"\x00" * 20)
    with pytest.raises(ValueError):
        assert_pg_dumpall_cluster_sql(binary)

    single_db = tmp_path / "single.sql"
    single_db.write_text(
        "--\n-- PostgreSQL database dump\n--\nCREATE TABLE t (id int);\n",
        encoding="utf-8",
    )
    with pytest.raises(ValueError, match="cluster dump"):
        assert_pg_dumpall_cluster_sql(single_db)


def test_assert_pg_dumpall_rejects_missing_complete_marker(tmp_path):
    path = tmp_path / "incomplete.sql"
    path.write_text(
        "--\n-- PostgreSQL database cluster dump\n--\n"
        "-- Roles\nCREATE ROLE postgres;\n"
        "CREATE DATABASE company_db;\n"
        "\\connect company_db\n"
        "CREATE TABLE public.t (id int);\n",
        encoding="utf-8",
    )
    with pytest.raises(ValueError, match="cluster dump complete"):
        assert_pg_dumpall_cluster_sql(path)


def test_local_dumpall_invokes_pg_dumpall_and_validates(tmp_path):
    from backend.services.backup_mode_handlers import _postgresql_logical_full

    out = tmp_path / "all_db_backup_test.sql"
    request = _cluster_request(local_output_dir=str(tmp_path), output_path=str(out))
    conn = MagicMock()
    conn.host = "192.168.1.159"
    conn.port = 5432
    conn.username = "postgres"
    conn.password = "secret"
    conn.database = "postgres"

    def fake_run(tool, args, env, output_path, **kwargs):
        assert tool == "pg_dumpall"
        assert "-f" in args
        assert str(out) in args
        assert "-d" not in args  # dumpall is cluster-wide
        Path(output_path).write_text(SAMPLE_CLUSTER_SQL, encoding="utf-8")

    with patch(
        "backend.services.backup_mode_handlers.resolve_connection",
        return_value=conn,
    ), patch(
        "backend.services.backup_mode_handlers._run_pg_dump_command",
        side_effect=fake_run,
    ), patch(
        "backend.services.backup_mode_handlers._record_postgresql_chain",
    ):
        result = _postgresql_logical_full(
            request,
            out,
            cli_not_found_error=lambda t: RuntimeError(t),
        )

    assert result == out
    assert out.is_file() and out.stat().st_size > 0


def test_local_dumpall_fails_validation_on_non_cluster_sql(tmp_path):
    from backend.core.exceptions import BackupError
    from backend.services.backup_mode_handlers import _postgresql_logical_full

    out = tmp_path / "all_db_backup_bad.sql"
    request = _cluster_request(output_path=str(out))
    conn = MagicMock()
    conn.host = "127.0.0.1"
    conn.port = 5432
    conn.username = "postgres"
    conn.password = "x"
    conn.database = "postgres"

    def fake_run(tool, args, env, output_path, **kwargs):
        Path(output_path).write_text(
            "-- PostgreSQL database dump\nCREATE TABLE t(id int);\n",
            encoding="utf-8",
        )

    with patch(
        "backend.services.backup_mode_handlers.resolve_connection",
        return_value=conn,
    ), patch(
        "backend.services.backup_mode_handlers._run_pg_dump_command",
        side_effect=fake_run,
    ), patch(
        "backend.services.backup_mode_handlers._record_postgresql_chain",
    ):
        with pytest.raises(BackupError, match="cluster dump"):
            _postgresql_logical_full(
                request,
                out,
                cli_not_found_error=lambda t: RuntimeError(t),
            )


def test_remote_dumpall_use_remote_exec_writes_on_server(tmp_path):
    from backend.services.backup_mode_handlers import _postgresql_logical_full_via_ssh

    request = _cluster_request(
        use_remote_exec=True,
        remote_output_dir="/mnt/backup",
    )
    conn = MagicMock()
    conn.host = "192.168.1.159"
    conn.port = 5432
    conn.username = "postgres"
    conn.password = "secret"
    conn.database = "postgres"
    conn.extra_options = {}
    ssh = {
        "ssh_host": "192.168.1.159",
        "fallback_host": "192.168.1.159",
        "ssh_port": 22,
        "username": "root",
        "password": "x",
        "remote_backup_dir": "/mnt/backup",
    }
    output = tmp_path / "all_db_backup_remote.sql"
    dump_cmds: list[str] = []

    def fake_run_ssh_command(command=None, timeout=None, on_progress=None, **kwargs):
        cmd = command or ""
        dump_cmds.append(cmd)
        # Validation probes and dump command succeed.
        return 0, "2d2d0a2d2d", ""

    with patch(
        "backend.services.ssh_client.resolve_remote_pg_tool_path",
        return_value="/usr/bin/pg_dumpall",
    ), patch(
        "backend.services.ssh_client.can_use_postgres_peer_auth",
        return_value=True,
    ), patch(
        "backend.services.ssh_client.pg_endpoint_from_connection",
        return_value=("127.0.0.1", 5432),
    ), patch(
        "backend.services.ssh_client.ensure_remote_backup_dir",
        return_value="/mnt/backup",
    ), patch(
        "backend.services.ssh_client.ensure_remote_dir_writable_by_postgres",
        return_value="/mnt/backup",
    ), patch(
        "backend.services.ssh_client.remove_remote_path",
    ), patch(
        "backend.services.ssh_client.remote_file_size",
        return_value=len(SAMPLE_CLUSTER_SQL),
    ), patch(
        "backend.services.ssh_client.move_remote_path",
        side_effect=lambda _ssh, src, _dst: src,
    ), patch(
        "backend.services.ssh_client.run_ssh_command",
        side_effect=fake_run_ssh_command,
    ), patch(
        "backend.services.backup_mode_handlers._record_postgresql_chain",
    ):
        result = _postgresql_logical_full_via_ssh(
            request,
            output,
            conn,
            ssh,
            cli_not_found_error=lambda t: RuntimeError(t),
        )

    assert any("pg_dumpall" in c for c in dump_cmds)
    assert any("/mnt/backup" in c and "all_db_backup" in c for c in dump_cmds)
    assert not any(
        "pg_dump " in c.replace("pg_dumpall", "TOOL") and "--format=custom" in c
        for c in dump_cmds
    )
    # Path returned is the remote destination marker / local placeholder for remote-exec.
    assert result is not None


def test_single_db_ssh_still_uses_pg_dump(tmp_path):
    from backend.services.backup_mode_handlers import _postgresql_logical_full_via_ssh

    request = _single_db_request(use_remote_exec=True, remote_output_dir="/mnt/backup")
    conn = MagicMock()
    conn.host = "192.168.1.159"
    conn.port = 5432
    conn.username = "postgres"
    conn.password = "secret"
    conn.database = "company_db"
    conn.extra_options = {}
    ssh = {
        "ssh_host": "192.168.1.159",
        "fallback_host": "192.168.1.159",
        "ssh_port": 22,
        "username": "root",
        "password": "x",
        "remote_backup_dir": "/mnt/backup",
    }
    output = tmp_path / "postgresql_company_db_full_test.sql"
    tool_paths: list[str] = []

    def fake_resolve_pg_dump(ssh_cfg, override=None):
        tool_paths.append("pg_dump")
        return "/usr/bin/pg_dump"

    def fake_run_ssh_command(command=None, timeout=None, on_progress=None, **kwargs):
        return 0, "2d2d0a2d2d", ""

    with patch(
        "backend.services.ssh_client.resolve_remote_pg_dump_path",
        side_effect=fake_resolve_pg_dump,
    ), patch(
        "backend.services.ssh_client.can_use_postgres_peer_auth",
        return_value=False,
    ), patch(
        "backend.services.ssh_client.pg_endpoint_from_connection",
        return_value=("127.0.0.1", 5432),
    ), patch(
        "backend.services.ssh_client.ensure_remote_backup_dir",
        return_value="/mnt/backup",
    ), patch(
        "backend.services.ssh_client.remove_remote_path",
    ), patch(
        "backend.services.ssh_client.remote_file_size",
        return_value=64,
    ), patch(
        "backend.services.ssh_client.run_ssh_command",
        side_effect=fake_run_ssh_command,
    ), patch(
        "backend.services.backup_mode_handlers._record_postgresql_chain",
    ):
        _postgresql_logical_full_via_ssh(
            request,
            output,
            conn,
            ssh,
            cli_not_found_error=lambda t: RuntimeError(t),
        )

    assert tool_paths == ["pg_dump"]


def test_preview_cluster_remote_not_confused_with_single_db():
    from backend.connectors.base import ConnectionInfo

    conn = ConnectionInfo(
        host="192.168.1.159",
        port=5432,
        database="postgres",
        username="postgres",
        password="secret",
        extra_options={
            "ssh_enabled": True,
            "ssh_host": "192.168.1.159",
            "linux_username": "postgres",
            "db_host": "192.168.1.159",
            "db_port": 5432,
        },
    )
    cluster = _cluster_request(use_remote_exec=True, remote_output_dir="/mnt/backup")
    single = _single_db_request(use_remote_exec=True, remote_output_dir="/mnt/backup")
    with patch("backend.services.backup_catalog.resolve_connection", return_value=conn):
        cluster_preview = describe_backup_command(cluster)
        single_preview = describe_backup_command(single)

    assert "pg_dumpall" in cluster_preview
    assert "all_db_backup_" in cluster_preview
    assert "pg_dump " in single_preview.replace("pg_dumpall", "")
    assert "company_db" in single_preview
    assert "--inserts" not in cluster_preview
