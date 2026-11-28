"""SQL Server native backup/restore workflow, exercised against a fake server session."""

from __future__ import annotations

import re
from datetime import datetime

import pytest

from backend.connectors.base import ConnectionInfo
from backend.models.schemas import BackupMode
from backend.services import mssql_native as ms
from backend.services.mssql_native import (
    MssqlBackupOptions,
    MssqlNativeError,
    MssqlRestoreOptions,
    build_backup_sql,
    build_restore_sql,
    clean_sql_message,
    explain_error,
    list_backup_history,
    parse_stopat,
    run_mssql_backup,
    run_mssql_restore,
)

INFO = ConnectionInfo(host="localhost", port=1433, database="ProdDB", username="sa", password="x")


class FakeServer:
    def __init__(self, **kw):
        self.edition = kw.get("edition", "Developer Edition (64-bit)")
        self.engine_edition = kw.get("engine_edition", 3)
        self.platform = kw.get("platform", "Windows")
        self.databases = kw.get(
            "databases",
            {"ProdDB": {"state": "ONLINE", "recovery": "FULL", "base_lsn": 100, "last_log_lsn": 200}},
        )
        self.existing_files = set(kw.get("files", {r"C:\Backups\prod.bak"}))
        self.dirs = set(kw.get("dirs", {r"C:\Backups", r"C:\Data"}))
        self.backup_dir = kw.get("backup_dir", r"C:\Backups")
        self.data_dir = kw.get("data_dir", r"C:\Data")
        self.header = kw.get(
            "header",
            [{"Position": 1, "BackupType": 1, "DatabaseName": "ProdDB", "HasBackupChecksums": True}],
        )
        self.filelist = kw.get(
            "filelist",
            [
                {"LogicalName": "ProdDB", "PhysicalName": r"D:\old\ProdDB.mdf", "Type": "D"},
                {"LogicalName": "ProdDB_log", "PhysicalName": r"D:\old\ProdDB_log.ldf", "Type": "L"},
            ],
        )
        self.db_files = kw.get("db_files", {})
        self.fail_on = kw.get("fail_on", {})
        self.dirtree = kw.get(
            "dirtree",
            {
                "C:": [("Backups", 0), ("Data", 0), ("Windows", 0)],
                r"C:\Backups": [("prod.bak", 1), ("Archive", 0)],
                r"C:\Backups\Archive": [("old.bak", 1)],
            },
        )
        self.ran: list[str] = []
        self.closed = False

    # -- helpers
    def _exists(self, path):
        return path in self.existing_files, path in self.dirs, self._parent(path) in self.dirs

    @staticmethod
    def _parent(path):
        return path[: max(path.rfind("\\"), path.rfind("/"))]

    def query(self, sql, params=()):
        if "SERVERPROPERTY('Edition')" in sql:
            return [
                {
                    "edition": self.edition,
                    "engine_edition": self.engine_edition,
                    "version": "17.0",
                    "backup_dir": self.backup_dir,
                    "data_dir": self.data_dir,
                    "log_dir": self.data_dir,
                    "server_name": "PC",
                }
            ]
        if "host_platform" in sql:
            return [{"host_platform": self.platform}]
        if "xp_fileexist" in sql:
            path = re.search(r"N'(.*)'", sql).group(1)
            e, d, p = self._exists(path)
            return [{"File Exists": int(e), "File is a Directory": int(d), "Parent Directory Exists": int(p)}]
        if "xp_fixeddrives" in sql:
            return [{"drive": "C", "MB free": 10240}, {"drive": "D", "MB free": 2048}]
        if "xp_dirtree" in sql:
            folder = re.search(r"xp_dirtree N'(.*?)'", sql, re.I)
            path = (folder.group(1) if folder else "").replace("''", "'")
            key = path.rstrip("\\/")
            children = self.dirtree.get(key, self.dirtree.get(path, self.dirtree.get(key + "\\", [])))
            return [{"subdirectory": name, "depth": 1, "file": int(is_file)} for name, is_file in children]
        if "dm_os_enumerate_filesystem" in sql:
            folder = re.search(r"dm_os_enumerate_filesystem\(N'(.*?)'", sql, re.I)
            path = (folder.group(1) if folder else "").replace("''", "'")
            key = path.rstrip("\\/")
            children = self.dirtree.get(key, self.dirtree.get(path, []))
            return [
                {"subdirectory": name, "is_directory": 0 if is_file else 1, "file": int(is_file)}
                for name, is_file in children
            ]
        if "FROM sys.databases" in sql:
            db = self.databases.get(params[0])
            if db is None:
                return []
            return [
                {
                    "name": params[0],
                    "state_desc": db["state"],
                    "recovery_model_desc": db.get("recovery", "FULL"),
                    "is_read_only": 0,
                    "source_database_id": None,
                    "user_access_desc": "MULTI_USER",
                }
            ]
        if "differential_base_lsn" in sql:
            return [{"differential_base_lsn": self.databases[params[0]].get("base_lsn")}]
        if "last_log_backup_lsn" in sql:
            return [{"last_log_backup_lsn": self.databases[params[0]].get("last_log_lsn")}]
        if "FROM msdb.dbo.backupset bs" in sql and "TOP 1" in sql:
            return [
                {
                    "backup_size": 4096,
                    "compressed_backup_size": 2048,
                    "backup_finish_date": datetime(2026, 11, 19, 10, 0, 0),
                    "is_copy_only": 0,
                    "has_backup_checksums": 1,
                    "first_lsn": 1,
                    "last_lsn": 2,
                    "server_name": "PC",
                }
            ]
        if "FROM msdb.dbo.backupset bs" in sql:
            return [
                {
                    "database_name": "ProdDB",
                    "type": "D",
                    "backup_finish_date": datetime(2026, 11, 19, 10, 0, 0),
                    "backup_size": 4096,
                    "compressed_backup_size": None,
                    "is_copy_only": 0,
                    "physical_device_name": r"C:\Backups\prod.bak",
                }
            ]
        if "RESTORE HEADERONLY" in sql:
            return list(self.header)
        if "RESTORE FILELISTONLY" in sql:
            return list(self.filelist)
        if "FROM sys.master_files WHERE database_id = DB_ID" in sql:
            return [{"name": k, "physical_name": v} for k, v in self.db_files.get(params[0], {}).items()]
        raise AssertionError(f"unexpected query: {sql}")

    def run(self, sql, on_message=None):
        self.ran.append(sql)
        for needle, message in self.fail_on.items():
            if needle in sql:
                raise MssqlNativeError(message)
        if on_message:
            on_message("50 percent processed.")
        # emulate state changes of a restore
        m = re.match(r"RESTORE (DATABASE|LOG) \[(.+?)\]", sql)
        if m:
            name = m.group(2)
            state = "RESTORING" if "NORECOVERY" in sql else "ONLINE"
            self.databases[name] = {**self.databases.get(name, {}), "state": state, "recovery": "FULL"}
        return ["ok"]

    def close(self):
        self.closed = True


def factory_for(server):
    return lambda info, database="master": server


# ---------------------------------------------------------------- SQL building

def test_build_backup_sql_variants():
    full = build_backup_sql("ProdDB", r"C:\B\p.bak", BackupMode.FULL, compression=True, checksum=True, copy_only=True)
    assert full.startswith("BACKUP DATABASE [ProdDB] TO DISK = N'C:\\B\\p.bak' WITH INIT")
    assert "COMPRESSION" in full and "CHECKSUM" in full and "COPY_ONLY" in full
    diff = build_backup_sql("ProdDB", "x.bak", BackupMode.DIFFERENTIAL, compression=False, checksum=False, copy_only=False)
    assert "DIFFERENTIAL" in diff and "CHECKSUM" not in diff
    log = build_backup_sql("ProdDB", "x.trn", BackupMode.INCREMENTAL, compression=False, checksum=True, copy_only=False)
    assert log.startswith("BACKUP LOG [ProdDB]")


def test_names_and_paths_are_escaped():
    sql = build_backup_sql("we]ird", "C:\\it's.bak", BackupMode.FULL, compression=False, checksum=True, copy_only=False)
    assert "[we]]ird]" in sql
    assert "N'C:\\it''s.bak'" in sql


def test_build_restore_sql_orders_options():
    sql = build_restore_sql(
        "Copy", r"C:\B\p.bak", kind="Full", position=2, replace=True,
        moves=[("ProdDB", r"C:\Data\Copy.mdf")], norecovery=True, multiple_sets=True,
    )
    assert "FILE = 2" in sql and "REPLACE" in sql and "NORECOVERY" in sql
    assert "MOVE N'ProdDB' TO N'C:\\Data\\Copy.mdf'" in sql
    log = build_restore_sql("Copy", "x.trn", kind="Log", position=1, replace=True, moves=[], norecovery=False,
                            stopat="2026-11-19 10:00:00")
    assert log.startswith("RESTORE LOG [Copy]") and "REPLACE" not in log and "STOPAT = N'2026-11-19 10:00:00'" in log


def test_parse_stopat():
    assert parse_stopat("2026-11-19 14:30") == "2026-11-19 14:30:00"
    assert parse_stopat("") == ""
    with pytest.raises(MssqlNativeError):
        parse_stopat("yesterday")


def test_error_cleanup_and_hints():
    raw = "('42000', '[42000] [Microsoft][ODBC Driver 18 for SQL Server][SQL Server]Cannot open backup device. Operating system error 5(Access is denied.).')"
    cleaned = clean_sql_message("[Microsoft][ODBC Driver 18 for SQL Server][SQL Server]Cannot open backup device.")
    assert cleaned == "Cannot open backup device."
    assert "service account" in explain_error(raw)
    assert "does not exist" in explain_error("Operating system error 3(The system cannot find the path specified.)")


# ---------------------------------------------------------------------- backup

def test_full_backup_into_default_folder_runs_verify_and_reports():
    server = FakeServer()
    progress = []
    outcome = run_mssql_backup(
        INFO, MssqlBackupOptions(database="ProdDB"), server_factory=factory_for(server),
        progress=lambda p, m: progress.append((p, m)),
    )
    assert outcome.path.startswith("C:\\Backups\\ProdDB_full_") and outcome.path.endswith(".bak")
    assert outcome.verified and outcome.size_bytes == 2048
    assert server.ran[0].startswith("BACKUP DATABASE [ProdDB]")
    assert server.ran[1].startswith("RESTORE VERIFYONLY") and server.ran[1].endswith("WITH CHECKSUM")
    assert progress[-1][0] == 1.0 and any("50%" in m for _, m in progress)
    assert server.closed


def test_backup_to_explicit_existing_file_is_refused():
    server = FakeServer()
    with pytest.raises(MssqlNativeError, match="already exists"):
        run_mssql_backup(
            INFO, MssqlBackupOptions(database="ProdDB", path=r"C:\Backups\prod.bak"),
            server_factory=factory_for(server),
        )
    assert server.ran == [] and server.closed


def test_backup_folder_must_exist():
    server = FakeServer()
    with pytest.raises(MssqlNativeError, match="does not exist"):
        run_mssql_backup(
            INFO, MssqlBackupOptions(database="ProdDB", folder=r"C:\Nope"), server_factory=factory_for(server),
        )


def test_backup_to_explicit_new_file_in_existing_folder():
    server = FakeServer()
    outcome = run_mssql_backup(
        INFO, MssqlBackupOptions(database="ProdDB", path=r"C:\Backups\new.bak", verify=False),
        server_factory=factory_for(server),
    )
    assert outcome.path == r"C:\Backups\new.bak" and not outcome.verified
    assert len(server.ran) == 1


def test_backup_missing_database_and_offline_database():
    with pytest.raises(MssqlNativeError, match="not found"):
        run_mssql_backup(INFO, MssqlBackupOptions(database="Nope"), server_factory=factory_for(FakeServer()))
    offline = FakeServer(databases={"ProdDB": {"state": "OFFLINE"}})
    with pytest.raises(MssqlNativeError, match="OFFLINE"):
        run_mssql_backup(INFO, MssqlBackupOptions(database="ProdDB"), server_factory=factory_for(offline))


def test_differential_requires_a_full_backup_first():
    server = FakeServer(databases={"ProdDB": {"state": "ONLINE", "recovery": "FULL", "base_lsn": None}})
    with pytest.raises(MssqlNativeError, match="Full backup"):
        run_mssql_backup(
            INFO, MssqlBackupOptions(database="ProdDB", mode=BackupMode.DIFFERENTIAL), server_factory=factory_for(server),
        )


def test_differential_cannot_be_copy_only():
    with pytest.raises(MssqlNativeError, match="copy-only"):
        run_mssql_backup(
            INFO,
            MssqlBackupOptions(database="ProdDB", mode=BackupMode.DIFFERENTIAL, copy_only=True),
            server_factory=factory_for(FakeServer()),
        )


def test_log_backup_needs_non_simple_recovery_and_prior_full():
    simple = FakeServer(databases={"ProdDB": {"state": "ONLINE", "recovery": "SIMPLE"}})
    with pytest.raises(MssqlNativeError, match="SIMPLE"):
        run_mssql_backup(INFO, MssqlBackupOptions(database="ProdDB", mode=BackupMode.INCREMENTAL), server_factory=factory_for(simple))
    no_full = FakeServer(databases={"ProdDB": {"state": "ONLINE", "recovery": "FULL", "last_log_lsn": None}})
    with pytest.raises(MssqlNativeError, match="Full backup"):
        run_mssql_backup(INFO, MssqlBackupOptions(database="ProdDB", mode=BackupMode.INCREMENTAL), server_factory=factory_for(no_full))


def test_log_backup_uses_trn_extension():
    server = FakeServer()
    outcome = run_mssql_backup(
        INFO, MssqlBackupOptions(database="ProdDB", mode=BackupMode.INCREMENTAL, verify=False),
        server_factory=factory_for(server),
    )
    assert outcome.path.endswith(".trn") and server.ran[0].startswith("BACKUP LOG [ProdDB]")


def test_master_supports_full_only():
    server = FakeServer(databases={"master": {"state": "ONLINE", "recovery": "SIMPLE", "base_lsn": 1}})
    with pytest.raises(MssqlNativeError, match="Full backups only"):
        run_mssql_backup(
            INFO, MssqlBackupOptions(database="master", mode=BackupMode.DIFFERENTIAL), server_factory=factory_for(server),
        )


def test_express_edition_drops_compression_with_a_note():
    server = FakeServer(edition="Express Edition (64-bit)", engine_edition=4)
    outcome = run_mssql_backup(
        INFO, MssqlBackupOptions(database="ProdDB", compression=True, verify=False), server_factory=factory_for(server),
    )
    assert "COMPRESSION" not in server.ran[0]
    assert any("Express" in n for n in outcome.notes)


def test_failed_verification_is_reported_as_failure():
    server = FakeServer(fail_on={"VERIFYONLY": "The backup set is damaged."})
    with pytest.raises(MssqlNativeError, match="failed verification"):
        run_mssql_backup(INFO, MssqlBackupOptions(database="ProdDB"), server_factory=factory_for(server))
    assert server.closed


def test_backup_error_from_server_passes_through():
    server = FakeServer(fail_on={"BACKUP DATABASE": "Cannot open backup device. Access is denied."})
    with pytest.raises(MssqlNativeError, match="Access is denied"):
        run_mssql_backup(INFO, MssqlBackupOptions(database="ProdDB"), server_factory=factory_for(server))


def test_linux_server_uses_forward_slashes():
    server = FakeServer(platform="Linux", backup_dir="/var/opt/mssql/data", dirs={"/var/opt/mssql/data"})
    outcome = run_mssql_backup(
        INFO, MssqlBackupOptions(database="ProdDB", verify=False), server_factory=factory_for(server),
    )
    assert outcome.path.startswith("/var/opt/mssql/data/ProdDB_full_")


# --------------------------------------------------------------------- restore

def test_restore_as_new_database_moves_files_and_recovers():
    server = FakeServer()
    outcome = run_mssql_restore(
        INFO, MssqlRestoreOptions(path=r"C:\Backups\prod.bak", database="ProdCopy"),
        server_factory=factory_for(server),
    )
    sql = [s for s in server.ran if s.startswith("RESTORE DATABASE")][0]
    assert "[ProdCopy]" in sql and "REPLACE" not in sql
    assert r"MOVE N'ProdDB' TO N'C:\Data\ProdCopy_ProdDB.mdf'" in sql
    assert r"MOVE N'ProdDB_log' TO N'C:\Data\ProdCopy_ProdDB_log.ldf'" in sql
    assert outcome.state == "ONLINE" and outcome.database == "ProdCopy"
    assert not any("SINGLE_USER" in s for s in server.ran)


def test_restore_over_existing_requires_replace():
    server = FakeServer()
    with pytest.raises(MssqlNativeError, match="already exists"):
        run_mssql_restore(INFO, MssqlRestoreOptions(path=r"C:\Backups\prod.bak"), server_factory=factory_for(server))
    assert not any(s.startswith("RESTORE DATABASE") for s in server.ran)


def test_restore_replace_reuses_existing_files_and_uses_single_user():
    server = FakeServer(db_files={"ProdDB": {"ProdDB": r"E:\live\ProdDB.mdf", "ProdDB_log": r"E:\live\ProdDB_log.ldf"}})
    outcome = run_mssql_restore(
        INFO, MssqlRestoreOptions(path=r"C:\Backups\prod.bak", replace=True), server_factory=factory_for(server),
    )
    assert "SET SINGLE_USER WITH ROLLBACK IMMEDIATE" in server.ran[1]
    restore = [s for s in server.ran if s.startswith("RESTORE DATABASE")][0]
    assert "REPLACE" in restore and r"TO N'E:\live\ProdDB.mdf'" in restore
    assert outcome.replaced and outcome.state == "ONLINE"


def test_restore_refuses_to_overwrite_unrelated_files():
    server = FakeServer(files={r"C:\Backups\prod.bak", r"C:\Data\ProdCopy_ProdDB.mdf"})
    with pytest.raises(MssqlNativeError, match="already exists"):
        run_mssql_restore(
            INFO, MssqlRestoreOptions(path=r"C:\Backups\prod.bak", database="ProdCopy"), server_factory=factory_for(server),
        )


def test_restore_failure_leaves_database_multi_user():
    server = FakeServer(
        db_files={"ProdDB": {"ProdDB": r"E:\a.mdf", "ProdDB_log": r"E:\a.ldf"}},
        fail_on={"RESTORE DATABASE": "boom"},
    )
    with pytest.raises(MssqlNativeError, match="boom"):
        run_mssql_restore(
            INFO, MssqlRestoreOptions(path=r"C:\Backups\prod.bak", replace=True, verify=False),
            server_factory=factory_for(server),
        )
    assert server.ran[-1].endswith("SET MULTI_USER") and server.closed


def test_restore_missing_file_and_folder():
    with pytest.raises(MssqlNativeError, match="cannot find"):
        run_mssql_restore(INFO, MssqlRestoreOptions(path=r"C:\Backups\gone.bak"), server_factory=factory_for(FakeServer()))
    with pytest.raises(MssqlNativeError, match="is a folder"):
        run_mssql_restore(INFO, MssqlRestoreOptions(path=r"C:\Backups"), server_factory=factory_for(FakeServer()))
    with pytest.raises(MssqlNativeError, match="Enter the backup file"):
        run_mssql_restore(INFO, MssqlRestoreOptions(path=" "), server_factory=factory_for(FakeServer()))


def test_restore_system_database_is_blocked():
    server = FakeServer()
    with pytest.raises(MssqlNativeError, match="system database"):
        run_mssql_restore(
            INFO, MssqlRestoreOptions(path=r"C:\Backups\prod.bak", database="master", replace=True),
            server_factory=factory_for(server),
        )


def test_restore_chain_full_norecovery_then_log_with_stopat():
    server = FakeServer(files={r"C:\Backups\prod.bak", r"C:\Backups\prod.trn"})
    first = run_mssql_restore(
        INFO, MssqlRestoreOptions(path=r"C:\Backups\prod.bak", database="Copy", norecovery=True, verify=False),
        server_factory=factory_for(server),
    )
    assert first.state == "RESTORING" and first.norecovery

    server.header = [{"Position": 1, "BackupType": 2, "DatabaseName": "ProdDB", "HasBackupChecksums": False}]
    second = run_mssql_restore(
        INFO,
        MssqlRestoreOptions(path=r"C:\Backups\prod.trn", database="Copy", stopat="2026-11-19 09:00", verify=False),
        server_factory=factory_for(server),
    )
    log_sql = server.ran[-1]
    assert log_sql.startswith("RESTORE LOG [Copy]") and "STOPAT = N'2026-11-19 09:00:00'" in log_sql
    assert "MOVE" not in log_sql and second.state == "ONLINE"


def test_log_restore_needs_restoring_database():
    server = FakeServer(files={r"C:\Backups\prod.trn"})
    server.header = [{"Position": 1, "BackupType": 2, "DatabaseName": "ProdDB"}]
    with pytest.raises(MssqlNativeError, match="RESTORING"):
        run_mssql_restore(INFO, MssqlRestoreOptions(path=r"C:\Backups\prod.trn"), server_factory=factory_for(server))


def test_stopat_only_for_log_backups():
    with pytest.raises(MssqlNativeError, match="transaction log"):
        run_mssql_restore(
            INFO, MssqlRestoreOptions(path=r"C:\Backups\prod.bak", database="X", stopat="2026-11-19 09:00:00"),
            server_factory=factory_for(FakeServer()),
        )


def test_restore_uses_the_last_backup_set_in_the_file():
    server = FakeServer()
    server.header = [
        {"Position": 1, "BackupType": 1, "DatabaseName": "ProdDB"},
        {"Position": 2, "BackupType": 1, "DatabaseName": "ProdDB"},
    ]
    run_mssql_restore(
        INFO, MssqlRestoreOptions(path=r"C:\Backups\prod.bak", database="Copy2", verify=False),
        server_factory=factory_for(server),
    )
    assert "FILE = 2" in [s for s in server.ran if s.startswith("RESTORE DATABASE")][0]


# --------------------------------------------------------------------- history

def test_history_lists_disk_backups():
    items = list_backup_history(INFO, "ProdDB", server_factory=factory_for(FakeServer()))
    assert items[0]["name"] == "prod.bak" and items[0]["type"] == "Full"
    assert items[0]["size_bytes"] == 4096 and items[0]["created_at"].startswith("2026-11-19")


def test_list_server_directory_shows_drives_and_folders():
    server = FakeServer()
    roots = ms.list_server_directory(INFO, "", server_factory=factory_for(server))
    assert {item["name"] for item in roots["entries"]} >= {"C:", "D:"}
    assert any(item["path"] == "C:\\" for item in roots["entries"])
    listing = ms.list_server_directory(INFO, r"C:\Backups", server_factory=factory_for(server))
    names = {item["name"]: item["is_dir"] for item in listing["entries"]}
    assert names["Archive"] is True
    assert names["prod.bak"] is False
    assert listing["path"].rstrip("\\") == r"C:\Backups"


def test_list_server_directory_uses_direct_xp_dirtree():
    """Regression: multi-statement INSERT…EXEC batches returned no rows via pyodbc."""
    server = FakeServer()
    calls: list[str] = []
    real_query = server.query

    def tracking_query(sql, params=()):
        calls.append(sql)
        return real_query(sql, params)

    server.query = tracking_query  # type: ignore[method-assign]
    ms.list_server_directory(INFO, "C:\\", server_factory=factory_for(server))
    dirtree_calls = [sql for sql in calls if "xp_dirtree" in sql.lower()]
    assert dirtree_calls, "expected an xp_dirtree call"
    assert "insert into" not in dirtree_calls[0].lower()
    assert dirtree_calls[0].lower().lstrip().startswith("exec ")


def test_backup_service_lists_mssql_directory():
    from unittest.mock import patch

    from backend.services.backup_service import BackupService

    server = FakeServer()
    with patch("backend.services.backup_service.resolve_connection", return_value=INFO), patch(
        "backend.services.mssql_native.default_server_factory", factory_for(server)
    ):
        listing = BackupService().list_mssql_directory("default", r"C:\Backups")
    assert any(item["name"] == "prod.bak" for item in listing["entries"])


def test_is_local_server():
    assert ms.is_local_server(INFO)
    remote = ConnectionInfo(host="10.1.2.3", port=1433, database="d", username="u", password="p")
    assert not ms.is_local_server(remote)
    tunneled = ConnectionInfo(host="localhost", port=1433, database="d", username="u", password="p",
                              extra_options={"ssh_enabled": True})
    assert not ms.is_local_server(tunneled)
