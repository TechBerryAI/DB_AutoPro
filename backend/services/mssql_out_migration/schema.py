"""Read SQL Server dbo tables and describe them for MySQL, Oracle, and MongoDB."""

from __future__ import annotations

from dataclasses import dataclass, field

from backend.services.mssql_out_migration.mapping import (
    LOB_TARGETS,
    get,
    map_mssql_to_mysql,
    map_mssql_to_oracle,
    source_type,
)
from backend.services.pg_mongo_migration.schema import CollectionSpec
from backend.services.pg_mysql_migration.schema import ColumnSpec as MysqlColumnSpec
from backend.services.pg_mysql_migration.schema import TableSpec as MysqlTableSpec
from backend.services.pg_sql_migration.schema import ColumnSpec, TableSpec, _identity_type
from backend.services.migration_framework.registry import ORACLE, _norm

MAX_IDENTIFIER = 128

IDENTITY_SQL = "SELECT @@VERSION AS version, DB_NAME() AS database_name"
TABLES_SQL = (
    "SELECT TABLE_NAME AS table_name FROM INFORMATION_SCHEMA.TABLES "
    "WHERE TABLE_TYPE = 'BASE TABLE' AND TABLE_SCHEMA = 'dbo' ORDER BY 1"
)

_GEOMETRY = {"geography", "geometry", "hierarchyid"}


@dataclass
class MssqlColumnSpec(ColumnSpec):
    source_type: str = ""


@dataclass
class MssqlMysqlColumnSpec(MysqlColumnSpec):
    source_type: str = ""


@dataclass
class MssqlCollectionSpec(CollectionSpec):
    column_types: dict[str, str] = field(default_factory=dict)


def list_mssql_tables(source_query) -> list[str]:
    names: list[str] = []
    for row in source_query(TABLES_SQL) or []:
        value = str(get(row, "table_name") or "")
        if value:
            names.append(value)
    return names


def _literal(value: str) -> str:
    return "'" + str(value).replace("'", "''") + "'"


def _columns(source_query, name: str) -> list[dict]:
    return (
        source_query(
            "SELECT c.COLUMN_NAME AS column_name, c.DATA_TYPE AS data_type, "
            "c.CHARACTER_MAXIMUM_LENGTH AS character_maximum_length, "
            "c.NUMERIC_PRECISION AS numeric_precision, c.NUMERIC_SCALE AS numeric_scale, "
            "c.IS_NULLABLE AS is_nullable, "
            "COLUMNPROPERTY(OBJECT_ID(c.TABLE_SCHEMA + '.' + c.TABLE_NAME), c.COLUMN_NAME, 'IsIdentity') AS is_identity "
            "FROM INFORMATION_SCHEMA.COLUMNS c "
            f"WHERE c.TABLE_NAME = {_literal(name)} AND c.TABLE_SCHEMA = 'dbo' ORDER BY c.ORDINAL_POSITION"
        )
        or []
    )


def _primary_key(source_query, name: str) -> list[str]:
    try:
        rows = source_query(
            "SELECT kcu.COLUMN_NAME AS column_name FROM INFORMATION_SCHEMA.TABLE_CONSTRAINTS tc "
            "JOIN INFORMATION_SCHEMA.KEY_COLUMN_USAGE kcu ON kcu.CONSTRAINT_NAME = tc.CONSTRAINT_NAME "
            "AND kcu.TABLE_SCHEMA = tc.TABLE_SCHEMA AND kcu.TABLE_NAME = tc.TABLE_NAME "
            f"WHERE tc.CONSTRAINT_TYPE = 'PRIMARY KEY' AND tc.TABLE_NAME = {_literal(name)} "
            "AND tc.TABLE_SCHEMA = 'dbo' ORDER BY kcu.ORDINAL_POSITION"
        )
    except Exception:
        return []
    return [str(get(row, "column_name")) for row in rows or [] if get(row, "column_name")]


def load_mssql_oracle_table(kind: str, source_query, name: str) -> TableSpec:
    """Describe one SQL Server table as an Oracle table."""
    kind = _norm(kind)
    if kind != ORACLE:
        spec = TableSpec(name=name)
        spec.blocked = f"{kind} is not a supported SQL target for SQL Server outbound migration."
        return spec
    spec = TableSpec(name=name)
    if len(name) > MAX_IDENTIFIER:
        spec.blocked = f"Table name {name} is longer than {MAX_IDENTIFIER} characters."
        return spec
    columns = _columns(source_query, name)
    if not columns:
        spec.blocked = f"Table {name} has no columns in schema dbo."
        return spec
    for column in columns:
        column_name = str(get(column, "column_name") or "")
        if not column_name:
            spec.blocked = f"Table {name} has an unnamed column."
            return spec
        if len(column_name) > MAX_IDENTIFIER:
            spec.blocked = f"{name}.{column_name} is longer than {MAX_IDENTIFIER} characters."
            return spec
        target_type, lossy, error = map_mssql_to_oracle(column)
        if error or not target_type:
            spec.blocked = f"{name}.{column_name} was not mapped: {error}"
            return spec
        auto = str(get(column, "is_identity") or "").lower() in {"1", "yes", "true"}
        if auto and not _identity_type(kind, target_type):
            spec.blocked = (
                f"{name}.{column_name} is an identity column, and {kind} can apply identity "
                "only to a numeric column."
            )
            return spec
        if lossy:
            spec.conversions.append(f"{name}.{column_name}: {lossy}")
        spec.columns.append(
            MssqlColumnSpec(
                name=column_name,
                target_type=target_type,
                nullable=str(get(column, "is_nullable") or "YES").upper() == "YES",
                identity=auto,
                lossy=lossy,
                source_type=source_type(column),
            )
        )
    autos = [column.name for column in spec.columns if column.identity]
    if len(autos) > 1:
        spec.blocked = f"{name} has more than one identity column. Oracle allows one identity column."
        return spec
    spec.primary_key = _primary_key(source_query, name)
    if autos and autos[0] not in spec.primary_key:
        spec.blocked = (
            f"{name}.{autos[0]} is an identity column but not part of the primary key. "
            "Identity was not applied, and the table was not migrated."
        )
        return spec
    by_name = {column.name: column for column in spec.columns}
    for key in spec.primary_key:
        column = by_name.get(key)
        if column is None:
            continue
        if column.target_type.upper() in LOB_TARGETS:
            spec.blocked = (
                f"{name}.{key} is part of the primary key but maps to {column.target_type}, "
                f"which Oracle cannot use as a key. Nothing was copied."
            )
            return spec
    if autos:
        spec.conversions.append(f"{name}: identity becomes GENERATED BY DEFAULT AS IDENTITY. Source values are kept.")
    return spec


def load_mssql_mysql_table(_kind: str, source_query, name: str) -> MysqlTableSpec:
    """Describe one SQL Server table as a MySQL table (pg_mysql TableSpec)."""
    spec = MysqlTableSpec(name=name)
    if len(name) > 64:
        spec.blocked = f"Table name {name} is longer than 64 characters."
        return spec
    columns = _columns(source_query, name)
    if not columns:
        spec.blocked = f"Table {name} has no columns in schema dbo."
        return spec
    for column in columns:
        column_name = str(get(column, "column_name") or "")
        if not column_name:
            spec.blocked = f"Table {name} has an unnamed column."
            return spec
        if len(column_name) > 64:
            spec.blocked = f"{name}.{column_name} is longer than 64 characters."
            return spec
        mysql_type, lossy, error = map_mssql_to_mysql(column)
        if error or not mysql_type:
            spec.blocked = f"{name}.{column_name} was not mapped: {error}"
            return spec
        auto = str(get(column, "is_identity") or "").lower() in {"1", "yes", "true"}
        head = mysql_type.upper().split("(")[0]
        if auto and head not in {"TINYINT", "SMALLINT", "INT", "BIGINT", "DECIMAL"}:
            spec.blocked = (
                f"{name}.{column_name} is an identity column that MySQL cannot store as AUTO_INCREMENT."
            )
            return spec
        if lossy:
            spec.conversions.append(f"{name}.{column_name}: {lossy}")
        spec.columns.append(
            MssqlMysqlColumnSpec(
                name=column_name,
                mysql_type=mysql_type,
                nullable=str(get(column, "is_nullable") or "YES").upper() == "YES",
                default_sql=None,
                auto_increment=auto,
                lossy=lossy,
                source_type=source_type(column),
            )
        )
    autos = [column.name for column in spec.columns if column.auto_increment]
    if len(autos) > 1:
        spec.blocked = f"{name} has more than one identity column. MySQL allows one AUTO_INCREMENT column."
        return spec
    spec.primary_key = _primary_key(source_query, name)
    if autos and autos[0] not in spec.primary_key:
        spec.blocked = (
            f"{name}.{autos[0]} is an identity column but not part of the primary key. "
            "AUTO_INCREMENT was not applied, and the table was not migrated."
        )
        return spec
    if autos:
        spec.conversions.append(f"{name}: identity becomes AUTO_INCREMENT. Source values are kept.")
    return spec


def load_mssql_collection(source_query, name: str) -> MssqlCollectionSpec:
    """Describe one SQL Server table as a MongoDB collection."""
    spec = MssqlCollectionSpec(name=name)
    columns = _columns(source_query, name)
    if not columns:
        spec.blocked = f"Table {name} has no columns in schema dbo."
        return spec
    seen: set[str] = set()
    for column in columns:
        column_name = str(get(column, "column_name") or "")
        data_type = source_type(column)
        if not column_name:
            spec.blocked = f"Table {name} has an unnamed column."
            return spec
        if "\x00" in column_name or column_name.startswith("$"):
            spec.blocked = f"{name}.{column_name} is not a valid MongoDB field name."
            return spec
        if column_name in seen:
            spec.blocked = f"{name} repeats column {column_name}."
            return spec
        seen.add(column_name)
        if data_type in _GEOMETRY or data_type in {"sql_variant", "cursor", "table"}:
            spec.blocked = f"{name}.{column_name} ({data_type}) cannot be stored as a MongoDB document field."
            return spec
        if data_type == "timestamp":
            spec.blocked = f"{name}.{column_name} (timestamp/rowversion) cannot be stored as a MongoDB document field."
            return spec
        spec.column_types[column_name] = data_type
        if data_type == "bit":
            spec.conversions.append(f"{name}.{column_name}: BIT is stored as a boolean.")
        elif data_type == "uniqueidentifier":
            spec.conversions.append(f"{name}.{column_name}: UNIQUEIDENTIFIER is stored as a string.")
        elif data_type == "xml":
            spec.conversions.append(f"{name}.{column_name}: XML is stored as text.")
        elif data_type == "time":
            spec.conversions.append(f"{name}.{column_name}: TIME is stored as text.")
        elif data_type in {"binary", "varbinary", "image"}:
            spec.conversions.append(f"{name}.{column_name}: binary data is stored as BSON binary.")
        elif data_type in {"decimal", "numeric", "money", "smallmoney"}:
            spec.conversions.append(f"{name}.{column_name}: decimal is stored as Decimal128.")
        spec.columns.append(column_name)
    spec.primary_key = _primary_key(source_query, name)
    if spec.primary_key:
        spec.conversions.append(f"{name}: primary key becomes MongoDB _id.")
    else:
        spec.conversions.append(f"{name}: no primary key. MongoDB will assign _id for each document.")
    return spec
