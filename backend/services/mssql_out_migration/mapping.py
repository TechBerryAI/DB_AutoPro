"""Map SQL Server columns and values onto MySQL, Oracle, and MongoDB."""

from __future__ import annotations

import datetime as dt
import json
import uuid
from decimal import Decimal

from backend.services.migration_framework.registry import ORACLE, _norm
from backend.services.pg_mysql_migration.mapping import adapt_value as adapt_mysql_value
from backend.services.pg_sql_migration.mapping import adapt_value as adapt_sql_value

_BLOCKED = {
    "geography",
    "geometry",
    "hierarchyid",
    "sql_variant",
    "cursor",
    "table",
    "rowversion",
    "timestamp",  # SQL Server rowversion alias — not a datetime
}

_TEXT_TARGET_PREFIXES = ("VARCHAR2", "CHAR", "CLOB", "NVARCHAR", "NCHAR")
LOB_TARGETS = {"CLOB", "BLOB", "NVARCHAR(MAX)", "VARBINARY(MAX)", "LONGTEXT", "LONGBLOB", "TEXT", "BLOB"}


def get(row: dict, key: str, default=None):
    if key in row:
        return row[key]
    upper = key.upper()
    if upper in row:
        return row[upper]
    return default


def _int(value, default: int | None = None) -> int | None:
    if value is None or value == "":
        return default
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


def source_type(column: dict) -> str:
    return str(get(column, "data_type") or "").lower()


def map_mssql_to_oracle(column: dict) -> tuple[str | None, str | None, str | None]:
    """Return ``(target_type, lossy_note, error)`` for Oracle."""
    key = source_type(column)
    if key in _BLOCKED or key == "timestamp":
        # INFORMATION_SCHEMA reports rowversion as timestamp.
        if key == "timestamp":
            return None, None, "timestamp/rowversion cannot be mapped to an Oracle column type"
        return None, None, f"{key} cannot be mapped to an Oracle column type"
    if key == "bit":
        return "NUMBER(1)", "BIT is stored as NUMBER(1).", None
    if key == "tinyint":
        return "NUMBER(3)", None, None
    if key == "smallint":
        return "NUMBER(5)", None, None
    if key == "int":
        return "NUMBER(10)", None, None
    if key == "bigint":
        return "NUMBER(19)", None, None
    if key in {"decimal", "numeric"}:
        precision = _int(get(column, "numeric_precision"), 18) or 18
        scale = _int(get(column, "numeric_scale"), 0) or 0
        if precision > 38 or scale > precision or scale < 0:
            return None, None, f"DECIMAL({precision},{scale}) exceeds the Oracle NUMBER limit"
        return f"NUMBER({precision},{scale})", None, None
    if key in {"money", "smallmoney"}:
        return ("NUMBER(19,4)", "MONEY is stored as NUMBER(19,4).", None) if key == "money" else (
            "NUMBER(10,4)",
            "SMALLMONEY is stored as NUMBER(10,4).",
            None,
        )
    if key == "float":
        return "BINARY_DOUBLE", None, None
    if key == "real":
        return "BINARY_FLOAT", None, None
    if key == "date":
        return "DATE", None, None
    if key in {"datetime", "datetime2", "smalldatetime"}:
        return "TIMESTAMP(6)", f"{key.upper()} is stored as TIMESTAMP(6).", None
    if key == "datetimeoffset":
        return "TIMESTAMP(6) WITH TIME ZONE", "DATETIMEOFFSET becomes TIMESTAMP WITH TIME ZONE.", None
    if key == "time":
        return "VARCHAR2(32)", "Oracle has no TIME type. Values are stored as VARCHAR2(32).", None
    if key in {"char", "nchar"}:
        length = _int(get(column, "character_maximum_length"), 1) or 1
        if length < 1 or length > 2000:
            return None, None, f"{key.upper()}({length}) is not mapped"
        return f"CHAR({length} CHAR)", None, None
    if key in {"varchar", "nvarchar"}:
        length = _int(get(column, "character_maximum_length"))
        if length is None or length < 0:
            return "CLOB", f"{key.upper()}(MAX) is mapped to CLOB.", None
        if length < 1:
            return None, None, f"{key} length is invalid"
        if length > 4000:
            return "CLOB", f"{key.upper()}({length}) is mapped to CLOB.", None
        return f"VARCHAR2({length} CHAR)", None, None
    if key in {"text", "ntext"}:
        return "CLOB", f"{key.upper()} is mapped to CLOB.", None
    if key == "xml":
        return "CLOB", "XML is stored as CLOB text.", None
    if key == "uniqueidentifier":
        return "VARCHAR2(36)", "UNIQUEIDENTIFIER is stored as VARCHAR2(36).", None
    if key in {"binary", "varbinary", "image"}:
        length = _int(get(column, "character_maximum_length"))
        if key == "image" or length is None or length < 0 or length > 2000:
            return "BLOB", None, None
        if length < 1:
            return None, None, f"{key} length is invalid"
        return f"RAW({length})", None, None
    return None, None, f"{key or 'unknown'} cannot be mapped to an Oracle column type"


def map_mssql_to_mysql(column: dict) -> tuple[str | None, str | None, str | None]:
    """Return ``(mysql_type, lossy_note, error)`` for MySQL / MariaDB."""
    key = source_type(column)
    if key in _BLOCKED or key == "timestamp":
        if key == "timestamp":
            return None, None, "timestamp/rowversion cannot be mapped to a MySQL column type"
        return None, None, f"{key} cannot be mapped to a MySQL column type"
    if key == "bit":
        return "TINYINT(1)", "BIT is stored as TINYINT(1).", None
    if key == "tinyint":
        return "TINYINT", None, None
    if key == "smallint":
        return "SMALLINT", None, None
    if key == "int":
        return "INT", None, None
    if key == "bigint":
        return "BIGINT", None, None
    if key in {"decimal", "numeric"}:
        precision = _int(get(column, "numeric_precision"), 18) or 18
        scale = _int(get(column, "numeric_scale"), 0) or 0
        if precision < 1 or precision > 65 or scale < 0 or scale > 30 or scale > precision:
            return None, None, f"DECIMAL({precision},{scale}) is outside the MySQL DECIMAL range"
        return f"DECIMAL({precision},{scale})", None, None
    if key == "money":
        return "DECIMAL(19,4)", "MONEY is stored as DECIMAL(19,4).", None
    if key == "smallmoney":
        return "DECIMAL(10,4)", "SMALLMONEY is stored as DECIMAL(10,4).", None
    if key == "float":
        return "DOUBLE", None, None
    if key == "real":
        return "FLOAT", None, None
    if key == "date":
        return "DATE", None, None
    if key in {"datetime", "datetime2", "smalldatetime"}:
        return "DATETIME(6)", f"{key.upper()} is stored as DATETIME(6).", None
    if key == "datetimeoffset":
        return "DATETIME(6)", "The time zone offset is not stored. Values are written as UTC DATETIME(6).", None
    if key == "time":
        return "TIME(6)", None, None
    if key in {"char", "nchar"}:
        length = _int(get(column, "character_maximum_length"), 1) or 1
        if length < 1 or length > 255:
            return None, None, f"CHAR({length}) is not mapped"
        return f"CHAR({length})", None, None
    if key in {"varchar", "nvarchar"}:
        length = _int(get(column, "character_maximum_length"))
        if length is None or length < 0:
            return "TEXT", f"{key.upper()}(MAX) is mapped to TEXT.", None
        if length < 1:
            return None, None, f"{key} length is invalid"
        if length > 16383:
            return "TEXT", f"{key.upper()}({length}) exceeds the MySQL row limit and is mapped to TEXT.", None
        return f"VARCHAR({length})", None, None
    if key in {"text", "ntext"}:
        return "TEXT", None, None
    if key == "xml":
        return "TEXT", "XML is stored as TEXT.", None
    if key == "uniqueidentifier":
        return "CHAR(36)", "UNIQUEIDENTIFIER is stored as a 36-character string.", None
    if key in {"binary", "varbinary", "image"}:
        return "BLOB", None, None
    return None, None, f"{key or 'unknown'} cannot be mapped to a MySQL column type"


def make_oracle_adapter():
    """Return ``adapter(value, column)`` converting SQL Server driver values for Oracle."""

    def adapter(value, column):
        if value is None:
            return None
        src = str(getattr(column, "source_type", "") or "").lower()
        target = str(column.target_type).upper()
        nullable = bool(getattr(column, "nullable", True))
        name = getattr(column, "name", "?")

        if isinstance(value, (memoryview, bytearray)):
            value = bytes(value)
        if isinstance(value, uuid.UUID):
            value = str(value)
        if isinstance(value, bool) or (src == "bit" and isinstance(value, int)):
            return 1 if value else 0
        if isinstance(value, dt.time):
            return value.strftime("%H:%M:%S.%f").rstrip("0").rstrip(".") if src == "time" else value
        if isinstance(value, dt.datetime) and value.tzinfo is not None and "TIME ZONE" not in target:
            value = value.astimezone(dt.timezone.utc).replace(tzinfo=None)
        if isinstance(value, str):
            if value == "":
                if nullable:
                    return None
                raise ValueError(f"{name} holds an empty string. Oracle treats it as NULL and the column is NOT NULL.")
        if src == "xml" and not isinstance(value, str):
            return str(value)
        if isinstance(value, bytes) and target.startswith(_TEXT_TARGET_PREFIXES):
            try:
                return value.decode("utf-8")
            except UnicodeDecodeError as exc:
                raise ValueError(f"{name} contains bytes that are not valid UTF-8 text ({exc.reason}).") from exc
        return adapt_sql_value(value, column.target_type)

    return adapter


def make_mysql_adapter():
    """Return ``adapter(value, column)`` converting SQL Server driver values for MySQL."""

    def adapter(value, column):
        if value is None:
            return None
        mysql_type = str(getattr(column, "mysql_type", "") or "")
        src = str(getattr(column, "source_type", "") or "").lower()
        name = getattr(column, "name", "?")

        if isinstance(value, (memoryview, bytearray)):
            value = bytes(value)
        if isinstance(value, uuid.UUID):
            value = str(value)
        if src == "bit":
            return 1 if value else 0
        if isinstance(value, bool) and mysql_type == "TINYINT(1)":
            return 1 if value else 0
        if isinstance(value, dt.datetime) and value.tzinfo is not None:
            value = value.astimezone(dt.timezone.utc).replace(tzinfo=None)
        if src == "xml" and not isinstance(value, (str, bytes, bytearray)):
            value = str(value)
        if isinstance(value, bytes) and mysql_type.upper().split("(")[0] in {"CHAR", "VARCHAR", "TEXT", "JSON"}:
            try:
                value = value.decode("utf-8")
            except UnicodeDecodeError as exc:
                raise ValueError(f"{name} contains bytes that are not valid UTF-8 text ({exc.reason}).") from exc
        return adapt_mysql_value(value, mysql_type)

    return adapter


def mongo_value(source: str, value):
    """Convert one SQL Server value into a document field value."""
    if value is None:
        return None
    source = (source or "").lower()
    if isinstance(value, (memoryview, bytearray)):
        value = bytes(value)
    if source == "bit":
        return bool(value)
    if isinstance(value, uuid.UUID):
        return str(value)
    if isinstance(value, dt.time):
        return value.isoformat()
    if isinstance(value, Decimal):
        return value
    if source == "xml" and not isinstance(value, str):
        return str(value)
    if isinstance(value, bytes) and source in {
        "char",
        "nchar",
        "varchar",
        "nvarchar",
        "text",
        "ntext",
        "xml",
        "uniqueidentifier",
    }:
        return value.decode("utf-8", errors="replace")
    return value
