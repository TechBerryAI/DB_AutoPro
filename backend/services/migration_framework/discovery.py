"""List accessible databases on a live connection. This is not a migration."""

from __future__ import annotations

from backend.services.migration_framework.registry import MONGODB, MSSQL, MYSQL, ORACLE, POSTGRESQL, _norm

_MYSQL_SYSTEM = {"information_schema", "performance_schema", "mysql", "sys"}
_PG_SYSTEM = {"template0", "template1"}
_MSSQL_SYSTEM = {"master", "tempdb", "model", "msdb"}
_MONGO_SYSTEM = {"admin", "local", "config"}
_ORACLE_CONTAINER_SQL = (
    "SELECT name AS name FROM v$containers WHERE con_id > 0 ORDER BY con_id",
    "SELECT name AS name FROM v$pdbs ORDER BY name",
)


def oracle_container_names(discovered: list[str] | None = None, service: str = "") -> list[str]:
    """Order Oracle containers the way the Databases page does.

    CDB$ROOT and PDB$SEED stay first, then the listener service (BANKDB), then
    any other container the session can see. A schema name such as BANKING is
    not a database and is not added here.
    """
    by_upper: dict[str, str] = {}
    for name in discovered or []:
        text = str(name or "").strip()
        if text:
            by_upper.setdefault(text.upper(), text)
    ordered: list[str] = []

    def take(name: str) -> None:
        text = (name or "").strip()
        if not text:
            return
        chosen = by_upper.pop(text.upper(), text)
        if all(chosen.upper() != item.upper() for item in ordered):
            ordered.append(chosen)

    take("CDB$ROOT")
    take("PDB$SEED")
    service_name = (service or "").strip()
    if service_name.upper() not in {"CDB$ROOT", "PDB$SEED"}:
        take(service_name)
    for name in list(discovered or []):
        take(str(name or ""))
    return ordered


def oracle_listener_service(selected: str, session_service: str) -> tuple[str, str | None]:
    """Return the listener service and, when needed, the container to enter.

    CDB$ROOT and PDB$SEED are container names. The listener stays on the
    service that already connects (for example BANKDB). A PDB name such as
    BANKDB is itself the service, so no container switch is required.
    """
    chosen = (selected or "").strip()
    service = (session_service or "").strip()
    if chosen.upper() in {"CDB$ROOT", "PDB$SEED"}:
        if not service:
            raise ValueError(
                "Oracle service name is required to open "
                f"{chosen}. Connect with the registered service (for example BANKDB)."
            )
        return service, chosen
    if chosen:
        return chosen, None
    if service:
        return service, None
    raise ValueError("Enter the Oracle service name (for example BANKDB).")


def list_accessible_databases(db_type: str, query) -> list[str]:
    """Return database names the current connection can see.

    `query` is a read callback(sql) -> list[dict]. Failures return an empty list.
    """
    kind = _norm(db_type)
    try:
        if kind == POSTGRESQL:
            rows = query(
                "SELECT datname AS name FROM pg_database "
                "WHERE datistemplate = false ORDER BY 1"
            )
            return _names(rows, skip=_PG_SYSTEM)
        if kind == MYSQL:
            rows = query("SHOW DATABASES")
            return _names(rows, skip=_MYSQL_SYSTEM)
        if kind == MSSQL:
            rows = query(
                "SELECT name FROM sys.databases WHERE name NOT IN ('master','tempdb','model','msdb') ORDER BY 1"
            )
            return _names(rows, skip=_MSSQL_SYSTEM)
        if kind == ORACLE:
            found: list[str] = []
            for sql in _ORACLE_CONTAINER_SQL:
                try:
                    rows = query(sql)
                except Exception:
                    continue
                found = _names(rows, skip=set())
                if found:
                    break
            if not found:
                return []
            return oracle_container_names(found)
        if kind == MONGODB:
            return []
    except Exception:
        return []
    return []


def _names(rows: list[dict] | None, *, skip: set[str]) -> list[str]:
    found: list[str] = []
    for row in rows or []:
        value = ""
        for key in ("name", "datname", "Database", "database", "SCHEMA_NAME", "schema_name"):
            if row.get(key):
                value = str(row.get(key)).strip()
                break
        if not value and len(row) == 1:
            value = str(next(iter(row.values())) or "").strip()
        if value and value not in skip and value not in found:
            found.append(value)
    return found
