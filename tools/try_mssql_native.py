"""Live check of the native MSSQL backup/restore flow against a local SQL Server.

Uses Windows authentication on localhost and a throw-away database, so it never
touches real data.  Usage: python tools/try_mssql_native.py [server]
"""

from __future__ import annotations

import sys

import pyodbc

from backend.connectors.base import ConnectionInfo
from backend.models.schemas import BackupMode
from backend.services import mssql_native as ms

SERVER = sys.argv[1] if len(sys.argv) > 1 else "localhost"
DB = "DBAutoPro_NativeTest"
COPY = "DBAutoPro_NativeTest_Copy"


def conn_str(db="master"):
    driver = "ODBC Driver 17 for SQL Server" if "ODBC Driver 17 for SQL Server" in pyodbc.drivers() else "SQL Server"
    return f"DRIVER={{{driver}}};SERVER={SERVER};DATABASE={db};Trusted_Connection=yes;TrustServerCertificate=yes;"


class TrustedServer(ms.MssqlServer):
    def __init__(self, info, database="master"):
        self._conn = pyodbc.connect(conn_str(database), autocommit=True)


def factory(info, database="master"):
    return TrustedServer(info, database)


def admin(sql):
    conn = pyodbc.connect(conn_str(), autocommit=True)
    try:
        cur = conn.cursor()
        cur.execute(sql)
        while cur.nextset():
            pass
    finally:
        conn.close()


def drop(name):
    admin(f"IF DB_ID('{name}') IS NOT NULL BEGIN ALTER DATABASE [{name}] SET SINGLE_USER WITH ROLLBACK IMMEDIATE; DROP DATABASE [{name}]; END")


INFO = ConnectionInfo(host=SERVER, port=1433, database=DB, username="", password="")


def main():
    drop(DB)
    drop(COPY)
    admin(f"CREATE DATABASE [{DB}]; ALTER DATABASE [{DB}] SET RECOVERY FULL")
    admin(f"USE [{DB}]; CREATE TABLE t(id int); INSERT t VALUES (1),(2),(3)")
    try:
        srv = factory(INFO)
        facts = ms.read_server_facts(srv)
        print("facts:", facts.edition, facts.platform, facts.backup_dir, facts.data_dir)
        srv.close()

        def prog(p, m):
            pass

        diff_before = None
        try:
            ms.run_mssql_backup(INFO, ms.MssqlBackupOptions(database=DB, mode=BackupMode.DIFFERENTIAL), server_factory=factory)
        except ms.MssqlNativeError as exc:
            diff_before = str(exc)
        print("diff before full ->", diff_before)
        assert diff_before and "Full backup" in diff_before

        full = ms.run_mssql_backup(INFO, ms.MssqlBackupOptions(database=DB, compression=True), server_factory=factory, progress=prog)
        print("\n".join(full.summary_lines()))
        admin(f"USE [{DB}]; INSERT t VALUES (4)")
        diff = ms.run_mssql_backup(INFO, ms.MssqlBackupOptions(database=DB, mode=BackupMode.DIFFERENTIAL), server_factory=factory)
        print("diff:", diff.path, diff.size_bytes)
        log = ms.run_mssql_backup(INFO, ms.MssqlBackupOptions(database=DB, mode=BackupMode.INCREMENTAL), server_factory=factory)
        print("log:", log.path, log.size_bytes)

        hist = ms.list_backup_history(INFO, DB, server_factory=factory)
        print("history:", [(h["type"], h["name"]) for h in hist])
        assert {h["type"] for h in hist} >= {"Full", "Differential", "Log"}

        # Restore as new database: full NORECOVERY, differential NORECOVERY, then log with recovery.
        r1 = ms.run_mssql_restore(INFO, ms.MssqlRestoreOptions(path=full.path, database=COPY, norecovery=True), server_factory=factory)
        print("\n".join(r1.summary_lines()))
        assert r1.state == "RESTORING"
        r2 = ms.run_mssql_restore(INFO, ms.MssqlRestoreOptions(path=diff.path, database=COPY, norecovery=True), server_factory=factory)
        assert r2.state == "RESTORING"
        r3 = ms.run_mssql_restore(INFO, ms.MssqlRestoreOptions(path=log.path, database=COPY), server_factory=factory)
        assert r3.state == "ONLINE", r3.state
        conn = pyodbc.connect(conn_str(COPY))
        count = conn.cursor().execute("SELECT COUNT(*) FROM t").fetchone()[0]
        conn.close()
        print("rows in restored copy:", count)
        assert count == 4

        # Replace an existing database from the full backup.
        try:
            ms.run_mssql_restore(INFO, ms.MssqlRestoreOptions(path=full.path, database=COPY), server_factory=factory)
            raise SystemExit("expected refusal without replace")
        except ms.MssqlNativeError as exc:
            print("refusal ok:", exc)
        r4 = ms.run_mssql_restore(INFO, ms.MssqlRestoreOptions(path=full.path, database=COPY, replace=True), server_factory=factory)
        assert r4.state == "ONLINE"
        conn = pyodbc.connect(conn_str(COPY))
        count = conn.cursor().execute("SELECT COUNT(*) FROM t").fetchone()[0]
        conn.close()
        assert count == 3, count
        print("replace ok, rows:", count)

        try:
            ms.run_mssql_backup(INFO, ms.MssqlBackupOptions(database=DB, path=full.path), server_factory=factory)
            raise SystemExit("expected overwrite refusal")
        except ms.MssqlNativeError as exc:
            print("overwrite refusal ok")
        try:
            ms.run_mssql_restore(INFO, ms.MssqlRestoreOptions(path=r"C:\nope\missing.bak", database="X"), server_factory=factory)
        except ms.MssqlNativeError as exc:
            print("missing file ok:", exc)
        print("ALL LIVE CHECKS PASSED")
    finally:
        drop(COPY)
        drop(DB)
        for name in (DB, COPY):
            admin(f"EXEC msdb.dbo.sp_delete_database_backuphistory N'{name}'")


if __name__ == "__main__":
    main()
