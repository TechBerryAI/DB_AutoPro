"""Tests for restore planning gaps (Mongo gzip, catalog methods)."""

from __future__ import annotations

from pathlib import Path

import pytest

from unittest.mock import MagicMock, patch

from backend.models.schemas import (
    BackupCategory,
    BackupMethod,
    DatabaseType,
    MongoRestoreScope,
    RestoreRequest,
)
from backend.connectors.base import ConnectionInfo
from backend.core.exceptions import RestoreError
from backend.services.mongo_restore import plan_mongorestore
from backend.services.restore_catalog import (
    describe_restore_command,
    restore_method_label,
    restore_methods_for,
)
from backend.services.restore_service import RestoreService


def test_mongo_folder_gzip_dump_adds_gzip_flag(tmp_path: Path) -> None:
    dump = tmp_path / "db_backup"
    coll = dump / "mydb"
    coll.mkdir(parents=True)
    (coll / "users.bson.gz").write_bytes(b"fake")
    (coll / "users.metadata.json.gz").write_text("{}", encoding="utf-8")

    plan = plan_mongorestore(
        RestoreRequest(
            backup_path=str(dump),
            mongo_restore_scope=MongoRestoreScope.ALL_DATABASES,
        ),
        dump,
    )
    assert "--gzip" in plan.extra_flags
    assert plan.source_path == str(dump)


def test_mongo_specific_db_honors_gzip_checkbox(tmp_path: Path) -> None:
    dump = tmp_path / "dump"
    dump.mkdir()
    plan = plan_mongorestore(
        RestoreRequest(
            backup_path=str(dump),
            database="sales",
            mongo_restore_scope=MongoRestoreScope.SPECIFIC_DATABASE,
            gzip_archive=True,
        ),
        dump,
    )
    assert "--gzip" in plan.extra_flags
    assert "--nsInclude=sales.*" in plan.extra_flags
    assert not any(flag.startswith("--db") for flag in plan.extra_flags)


def test_mongo_single_collection_accepts_bson_gz(tmp_path: Path) -> None:
    bson_gz = tmp_path / "users.bson.gz"
    bson_gz.write_bytes(b"fake")
    plan = plan_mongorestore(
        RestoreRequest(
            backup_path=str(bson_gz),
            database="sales",
            collection="users",
            mongo_restore_scope=MongoRestoreScope.SINGLE_COLLECTION,
        ),
        bson_gz,
    )
    assert "--gzip" in plan.extra_flags
    assert plan.collection == "users"


def test_mongo_plain_bson_folder_does_not_add_gzip(tmp_path: Path) -> None:
    dump = tmp_path / "plain"
    coll = dump / "mydb"
    coll.mkdir(parents=True)
    (coll / "users.bson").write_bytes(b"fake")
    (coll / "users.metadata.json").write_text("{}", encoding="utf-8")

    plan = plan_mongorestore(
        RestoreRequest(
            backup_path=str(dump),
            mongo_restore_scope=MongoRestoreScope.ALL_DATABASES,
        ),
        dump,
    )
    assert "--gzip" not in plan.extra_flags


def test_mongo_single_collection_rejects_non_bson(tmp_path: Path) -> None:
    source = tmp_path / "users.json"
    source.write_text("{}", encoding="utf-8")
    with pytest.raises(RestoreError, match=r"\.bson"):
        plan_mongorestore(
            RestoreRequest(
                backup_path=str(source),
                database="sales",
                collection="users",
                mongo_restore_scope=MongoRestoreScope.SINGLE_COLLECTION,
            ),
            source,
        )


def test_restore_catalog_exposes_mssql_and_oracle() -> None:
    assert restore_methods_for(DatabaseType.MSSQL, BackupCategory.PHYSICAL) == [
        BackupMethod.MSSQL_BACKUP
    ]
    assert restore_methods_for(DatabaseType.ORACLE, BackupCategory.LOGICAL) == [
        BackupMethod.ORACLE_IMPDP
    ]
    assert "RESTORE DATABASE" in restore_method_label(BackupMethod.MSSQL_BACKUP)
    assert "impdp" in restore_method_label(BackupMethod.ORACLE_IMPDP)


def test_restore_catalog_exposes_physical_pg_mysql() -> None:
    assert BackupMethod.PG_BASEBACKUP in restore_methods_for(
        DatabaseType.POSTGRESQL, BackupCategory.PHYSICAL
    )
    assert BackupMethod.MYSQL_PHYSICAL in restore_methods_for(
        DatabaseType.MYSQL, BackupCategory.PHYSICAL
    )


def test_describe_restore_command_pg_all_databases() -> None:
    conn = ConnectionInfo(
        host="192.168.1.159",
        port=5432,
        database="postgres",
        username="postgres",
        password="secret",
    )
    request = RestoreRequest(
        profile="default",
        db_type=DatabaseType.POSTGRESQL,
        backup_path=r"C:\Backups\postgresql_cluster_full.sql",
        database=None,
        pg_restore_all_databases=True,
    )
    with patch("backend.services.restore_catalog.resolve_connection", return_value=conn):
        preview = describe_restore_command(request)
    assert "all databases (pg_dumpall SQL via maintenance DB)" in preview
    assert "psql" in preview


def test_pg_all_databases_rejects_custom_dump(tmp_path: Path) -> None:
    dump = tmp_path / "single.dump"
    dump.write_bytes(b"PGDMP" + b"\x00" * 20)
    conn = ConnectionInfo(
        host="127.0.0.1",
        port=5432,
        database="postgres",
        username="postgres",
        password="secret",
    )
    request = RestoreRequest(
        profile="default",
        db_type=DatabaseType.POSTGRESQL,
        backup_path=str(dump),
        pg_restore_all_databases=True,
        validate_backup=False,
    )
    service = RestoreService()
    with patch("backend.services.restore_service.resolve_connection", return_value=conn), patch(
        "backend.services.restore_service.is_pg_custom_dump", return_value=True
    ):
        with pytest.raises(RestoreError, match="pg_dumpall"):
            service._restore_postgresql(request, dump, None)


def test_pg_all_databases_uses_postgres_maintenance_db(tmp_path: Path) -> None:
    sql = tmp_path / "cluster.sql"
    sql.write_text("-- dumpall\n", encoding="utf-8")
    conn = ConnectionInfo(
        host="127.0.0.1",
        port=5432,
        database="appdb",
        username="postgres",
        password="secret",
    )
    request = RestoreRequest(
        profile="default",
        db_type=DatabaseType.POSTGRESQL,
        backup_path=str(sql),
        pg_restore_all_databases=True,
        validate_backup=False,
    )
    captured: dict = {}

    def fake_run(cmd, env=None, capture_output=True, text=True):
        captured["cmd"] = list(cmd)
        return MagicMock(returncode=0, stderr="", stdout="")

    service = RestoreService()
    with patch("backend.services.restore_service.resolve_connection", return_value=conn), patch(
        "backend.services.restore_service.is_pg_custom_dump", return_value=False
    ), patch(
        "backend.services.restore_service.resolve_local_pg_tool", return_value="psql"
    ), patch("backend.services.restore_service.subprocess.run", side_effect=fake_run):
        service._restore_postgresql(request, sql, None)

    assert captured["cmd"][captured["cmd"].index("-d") + 1] == "postgres"
    assert str(sql) in captured["cmd"]
