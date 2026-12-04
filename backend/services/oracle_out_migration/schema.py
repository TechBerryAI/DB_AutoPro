"""Read Oracle user tables and describe them for MySQL, SQL Server, and MongoDB."""

from __future__ import annotations

from backend.services.migration_framework.registry import MSSQL, _norm
from backend.services.oracle_out_migration.mapping import get, map_oracle_to_mssql, map_oracle_to_mysql
from backend.services.pg_mongo_migration.schema import CollectionSpec
from backend.services.pg_mysql_migration.schema import ColumnSpec as MysqlColumnSpec
from backend.services.pg_mysql_migration.schema import TableSpec as MysqlTableSpec
from backend.services.pg_sql_migration.schema import ColumnSpec, TableSpec

IDENTITY_SQL = (
    "SELECT sys_context('USERENV','CURRENT_SCHEMA') AS database_name, "
    "'Oracle Database' AS version FROM dual"
)
TABLES_SQL = "SELECT table_name FROM user_tables ORDER BY 1"


def list_oracle_tables(source_query) -> list[str]:
    names: list[str] = []
    for row in source_query(TABLES_SQL) or []:
        value = str(get(row, "table_name") or "")
        if value:
            names.append(value)
    return names


def _literal(value: str) -> str:
    return "'" + str(value).replace("'", "''") + "'"


def _columns(source_query, name: str) -> list[dict]:
    sql = (
        "SELECT column_name, data_type, data_length, data_precision, data_scale, nullable "
        "FROM user_tab_columns "
        f"WHERE table_name = {_literal(name)} ORDER BY column_id"
    )
    return source_query(sql) or []


def _primary_key(source_query, name: str) -> list[str]:
    try:
        rows = source_query(
            "SELECT cols.column_name FROM user_constraints cons "
            "JOIN user_cons_columns cols ON cons.constraint_name = cols.constraint_name "
            f"WHERE cons.constraint_type = 'P' AND cons.table_name = {_literal(name)} "
            "ORDER BY cols.position"
        )
    except Exception:
        return []
    return [str(get(row, "column_name")) for row in rows or [] if get(row, "column_name")]


def load_oracle_mysql(source_query, name: str) -> MysqlTableSpec:
    spec = MysqlTableSpec(name=name)
    if len(name) > 64:
        spec.blocked = f"Table name {name} is longer than 64 characters."
        return spec
    columns = _columns(source_query, name)
    if not columns:
        spec.blocked = f"Table {name} has no columns in the Oracle schema."
        return spec
    for column in columns:
        column_name = str(get(column, "column_name") or "")
        if not column_name:
            spec.blocked = f"Table {name} has an unnamed column."
            return spec
        if len(column_name) > 64:
            spec.blocked = f"{name}.{column_name} is longer than 64 characters."
            return spec
        mysql_type, lossy, error = map_oracle_to_mysql(column)
        if error or not mysql_type:
            spec.blocked = f"{name}.{column_name} was not mapped: {error}"
            return spec
        if lossy:
            spec.conversions.append(f"{name}.{column_name}: {lossy}")
        spec.columns.append(
            MysqlColumnSpec(
                name=column_name,
                mysql_type=mysql_type,
                nullable=str(get(column, "nullable") or "Y").upper() == "Y",
                default_sql=None,
                auto_increment=False,
                lossy=lossy,
            )
        )
    spec.primary_key = _primary_key(source_query, name)
    return spec


def load_oracle_sql_table(kind: str, source_query, name: str) -> TableSpec:
    kind = _norm(kind)
    spec = TableSpec(name=name)
    if kind != MSSQL:
        spec.blocked = f"{kind} is not a supported SQL target for Oracle outbound migration."
        return spec
    if len(name) > 128:
        spec.blocked = f"Table name {name} is longer than 128 characters."
        return spec
    columns = _columns(source_query, name)
    if not columns:
        spec.blocked = f"Table {name} has no columns in the Oracle schema."
        return spec
    for column in columns:
        column_name = str(get(column, "column_name") or "")
        if not column_name:
            spec.blocked = f"Table {name} has an unnamed column."
            return spec
        target_type, lossy, error = map_oracle_to_mssql(column)
        if error or not target_type:
            spec.blocked = f"{name}.{column_name} was not mapped: {error}"
            return spec
        if lossy:
            spec.conversions.append(f"{name}.{column_name}: {lossy}")
        spec.columns.append(
            ColumnSpec(
                name=column_name,
                target_type=target_type,
                nullable=str(get(column, "nullable") or "Y").upper() == "Y",
                identity=False,
                lossy=lossy,
            )
        )
    spec.primary_key = _primary_key(source_query, name)
    return spec


def load_oracle_collection(source_query, name: str) -> CollectionSpec:
    spec = CollectionSpec(name=name)
    columns = _columns(source_query, name)
    if not columns:
        spec.blocked = f"Table {name} has no columns in the Oracle schema."
        return spec
    names: list[str] = []
    for column in columns:
        column_name = str(get(column, "column_name") or "")
        if not column_name:
            spec.blocked = f"Table {name} has an unnamed column."
            return spec
        names.append(column_name)
    spec.columns = names
    spec.primary_key = _primary_key(source_query, name)
    spec.conversions.append(f"{name}: each Oracle row becomes one MongoDB document.")
    return spec
