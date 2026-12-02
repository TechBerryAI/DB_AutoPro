"""Safe end-to-end check against the first reachable saved profile.

Reads a version or collection list, and for MongoDB writes a mongodump only into
this run's temp folder. That folder is deleted afterward. Nothing is restored
or deleted on the database server.
"""

from __future__ import annotations

import shutil
import time
from pathlib import Path

from common import log, record, run_dir


def _connector(server):
    from backend.connectors.base import get_connector_from_info

    result = server.to_connection_result()
    return get_connector_from_info(result.db_type, result.to_connection_info()), result


def _first_healthy(servers):
    for server in servers:
        try:
            connector, _result = _connector(server)
            health = connector.health_check()
        except Exception:
            continue
        if health.get("status") == "healthy":
            return server, connector
    return None, None


def _read_only(server, connector) -> str:
    engine = server.db_type
    if engine == "mongodb":
        client = connector._get_client()
        try:
            names = [n for n in client.list_database_names() if n not in {"local", "config"}]
            return f"databases={names[:12]}"
        finally:
            client.close()
    queries = {
        "postgresql": "SELECT current_database() AS db",
        "mysql": "SELECT DATABASE() AS db",
        "mssql": "SELECT DB_NAME() AS db",
        "oracle": "SELECT 1 AS ok FROM dual",
    }
    sql = queries.get(engine)
    if not sql:
        return f"health-only; no read-only probe for {engine}"
    rows = connector.execute_query(sql)
    return f"rows={rows[:1]}"


def _mongo_isolated_backup(server, connector) -> str:
    from backend.models.schemas import BackupMethod, BackupMode, BackupRequest, BackupSourceType, DatabaseType
    from backend.services.backup_service import BackupService
    from desktop.connection import apply_connection

    client = connector._get_client()
    database = None
    try:
        for name in client.list_database_names():
            if name in {"admin", "local", "config"}:
                continue
            user_cols = [c for c in client[name].list_collection_names() if not c.startswith("system.")]
            if user_cols:
                database = name
                break
    finally:
        client.close()
    if not database:
        return "no user database to export"

    apply_connection(server.to_connection_result(), profile="desktop_qa")
    out = run_dir() / "isolated_backup"
    if out.exists():
        shutil.rmtree(out, ignore_errors=True)
    out.mkdir(parents=True, exist_ok=True)
    request = BackupRequest(
        profile="desktop_qa",
        db_type=DatabaseType.MONGODB,
        method=BackupMethod.MONGODUMP,
        backup_mode=BackupMode.FULL,
        database=database,
        backup_source=BackupSourceType.LOCAL,
        use_remote_exec=False,
        local_output_dir=str(out),
        backup_folder_name=f"qa_{int(time.time())}",
    )
    try:
        result = BackupService().create_backup(request)
        produced = Path(result.output_path or "")
        files = [p for p in produced.rglob("*") if p.is_file()] if produced.exists() else []
        if not files:
            raise RuntimeError("backup finished with no files")
        return f"db={database} files={len(files)} status={result.status}"
    finally:
        shutil.rmtree(out, ignore_errors=True)


def main() -> int:
    from desktop.connection_store import load_saved_servers

    server, connector = _first_healthy(load_saved_servers())
    if server is None or connector is None:
        record("E2E workflow", "BLOCKED", "No saved database accepted a connection")
        return 0
    try:
        detail = _read_only(server, connector)
        record(f"E2E read {server.name}", "PASS", detail)
    except Exception as exc:
        record(f"E2E read {server.name}", "FAIL", str(exc).split("\n")[0])
        return 1

    if server.db_type != "mongodb":
        record("E2E isolated backup", "SKIP", f"{server.db_type} read-only check only; no dump was written")
        return 0
    try:
        detail = _mongo_isolated_backup(server, connector)
        record("E2E isolated backup", "PASS", detail + "; temp copy removed")
        return 0
    except Exception as exc:
        log(f"isolated backup error: {exc}")
        record("E2E isolated backup", "FAIL", str(exc).split("\n")[0])
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
