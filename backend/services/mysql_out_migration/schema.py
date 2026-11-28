"""Read MySQL / MariaDB base tables and describe them for SQL Server, Oracle, and MongoDB."""

from __future__ import annotations

from dataclasses import dataclass, field

from backend.services.migration_framework.registry import MSSQL, _norm
from backend.services.mysql_out_migration.mapping import (
    LOB_TARGETS,
    _GEOMETRY_TYPES,
    get,
    map_mysql_column,
    source_type,
)
from backend.services.pg_mongo_migration.schema import CollectionSpec
from backend.services.pg_sql_migration.schema import ColumnSpec, TableSpec, _identity_type

MAX_IDENTIFIER = 128  # SQL Server limit. Oracle 12.2+ allows 128 as well.

TABLES_SQL = (
    "SELECT table_name AS table_name FROM information_schema.tables "
    "WHERE table_schema = DATABASE() AND table_type = 'BASE TABLE' ORDER BY 1"
)
IDENTITY_SQL = "SELECT VERSION() AS version, DATABASE() AS database_name"


@dataclass
class MysqlColumnSpec(ColumnSpec):
    source_type: str = ""


@dataclass
class MysqlCollectionSpec(CollectionSpec):
    # column name -> MySQL data type ("bit1" marks BIT(1), which becomes a boolean)
    column_types: dict[str, str] = field(default_factory=dict)


def list_mysql_tables(source_query) -> list[str]:
    names: list[str] = []
    for row in source_query(TABLES_SQL) or []:
        value = str(get(row, "table_name") or "")
        if value:
            names.append(value)
    return names


def _literal(value: str) -> str:
    return "'" + str(value).replace("\\", "\\\\").replace("'", "''") + "'"


def _columns(source_query, name: str) -> list[dict]:
    return source_query(
        "SELECT column_name AS column_name, data_type AS data_type, column_type AS column_type, "
        "character_maximum_length AS character_maximum_length, numeric_precision AS numeric_precision, "
        "numeric_scale AS numeric_scale, datetime_precision AS datetime_precision, "
        "is_nullable AS is_nullable, extra AS extra "
        "FROM information_schema.columns "
        f"WHERE table_schema = DATABASE() AND table_name = {_literal(name)} ORDER BY ordinal_position"
    ) or []


def _primary_key(source_query, name: str) -> list[str]:
    rows = source_query(
        "SELECT column_name AS column_name FROM information_schema.key_column_usage "
        f"WHERE table_schema = DATABASE() AND table_name = {_literal(name)} "
        "AND constraint_name = 'PRIMARY' ORDER BY ordinal_position"
    )
    return [str(get(row, "column_name")) for row in rows or [] if get(row, "column_name")]


def load_mysql_table(kind: str, source_query, name: str) -> TableSpec:
    """Describe one MySQL table as a SQL Server or Oracle table."""
    kind = _norm(kind)
    spec = TableSpec(name=name)
    if len(name) > MAX_IDENTIFIER:
        spec.blocked = f"Table name {name} is longer than {MAX_IDENTIFIER} characters."
        return spec
    columns = _columns(source_query, name)
    if not columns:
        spec.blocked = f"Table {name} has no columns in the selected MySQL database."
        return spec
    for column in columns:
        column_name = str(get(column, "column_name") or "")
        if not column_name:
            spec.blocked = f"Table {name} has an unnamed column."
            return spec
        if len(column_name) > MAX_IDENTIFIER:
            spec.blocked = f"{name}.{column_name} is longer than {MAX_IDENTIFIER} characters."
            return spec
        target_type, lossy, error = map_mysql_column(kind, column)
        if error or not target_type:
            spec.blocked = f"{name}.{column_name} was not mapped: {error}"
            return spec
        auto = "auto_increment" in str(get(column, "extra") or "").lower()
        if auto and not _identity_type(kind, target_type):
            spec.blocked = f"{name}.{column_name} is AUTO_INCREMENT, and {kind} can apply identity only to a numeric column."
            return spec
        if lossy:
            spec.conversions.append(f"{name}.{column_name}: {lossy}")
        spec.columns.append(
            MysqlColumnSpec(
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
        spec.blocked = f"{name} has more than one AUTO_INCREMENT column. {kind} allows one identity column."
        return spec
    spec.primary_key = _primary_key(source_query, name)
    if autos and autos[0] not in spec.primary_key:
        spec.blocked = (
            f"{name}.{autos[0]} is AUTO_INCREMENT but not part of the primary key. "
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
                f"which {kind} cannot use as a key. Nothing was copied."
            )
            return spec
        if kind == MSSQL and _key_bytes(column.target_type) > 900:
            spec.conversions.append(
                f"{name}.{key}: key values above 900 bytes will be rejected by SQL Server."
            )
    if autos:
        spec.conversions.append(f"{name}: AUTO_INCREMENT becomes an identity column. Source values are kept.")
    return spec


def _key_bytes(target_type: str) -> int:
    head, _, rest = target_type.upper().partition("(")
    size = rest.split(")")[0].split(",")[0].strip()
    if not size.isdigit():
        return 0
    if head in {"NVARCHAR", "NCHAR"}:
        return int(size) * 2
    if head in {"VARBINARY", "BINARY", "VARCHAR", "CHAR"}:
        return int(size)
    return 0


def load_mysql_collection(source_query, name: str) -> MysqlCollectionSpec:
    """Describe one MySQL table as a MongoDB collection."""
    spec = MysqlCollectionSpec(name=name)
    columns = _columns(source_query, name)
    if not columns:
        spec.blocked = f"Table {name} has no columns in the selected MySQL database."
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
        if data_type in _GEOMETRY_TYPES:
            spec.blocked = f"{name}.{column_name} ({data_type}) cannot be stored as a MongoDB document field."
            return spec
        key = data_type
        if data_type == "bit" and int(get(column, "numeric_precision") or 1) == 1:
            key = "bit1"
        spec.column_types[column_name] = key
        if data_type == "json":
            spec.conversions.append(f"{name}.{column_name}: JSON is stored as a MongoDB document field.")
        elif data_type == "set":
            spec.conversions.append(f"{name}.{column_name}: SET is stored as an array of strings.")
        elif data_type == "bit":
            kind_text = "boolean" if key == "bit1" else "integer"
            spec.conversions.append(f"{name}.{column_name}: BIT is stored as a {kind_text}.")
        elif data_type == "time":
            spec.conversions.append(f"{name}.{column_name}: TIME is stored as text.")
        elif data_type in {"decimal", "numeric"}:
            spec.conversions.append(f"{name}.{column_name}: DECIMAL is stored as Decimal128.")
        elif data_type in {"blob", "tinyblob", "mediumblob", "longblob", "binary", "varbinary"}:
            spec.conversions.append(f"{name}.{column_name}: binary data is stored as BSON binary.")
        spec.columns.append(column_name)
    spec.primary_key = _primary_key(source_query, name)
    if spec.primary_key:
        spec.conversions.append(f"{name}: primary key becomes MongoDB _id.")
    else:
        spec.conversions.append(f"{name}: no primary key. MongoDB will assign _id for each document.")
    return spec
