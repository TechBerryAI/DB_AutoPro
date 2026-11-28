"""Map MySQL / MariaDB columns and values onto SQL Server, Oracle, and MongoDB."""

from __future__ import annotations

import datetime as dt
import json

from backend.services.migration_framework.registry import MSSQL, ORACLE, _norm
from backend.services.pg_sql_migration.mapping import adapt_value

_INT_TYPES = {"tinyint", "smallint", "mediumint", "int", "integer", "bigint"}
_TEXT_TYPES = {"tinytext", "text", "mediumtext", "longtext"}
_BLOB_TYPES = {"tinyblob", "blob", "mediumblob", "longblob"}
_GEOMETRY_TYPES = {
    "geometry", "point", "linestring", "polygon", "multipoint", "multilinestring",
    "multipolygon", "geometrycollection",
}

# Target types whose values are text and may arrive as bytes from the MySQL driver.
_TEXT_TARGET_PREFIXES = ("NVARCHAR", "NCHAR", "VARCHAR2", "CHAR", "CLOB")
LOB_TARGETS = {"NVARCHAR(MAX)", "VARBINARY(MAX)", "CLOB", "BLOB"}


def get(row: dict, key: str, default=None):
    """Read a column from a row regardless of key case (MySQL 8 upper-cases some names)."""
    if key in row:
        value = row[key]
    elif key.upper() in row:
        value = row[key.upper()]
    else:
        return default
    # Some MySQL drivers return information_schema text as bytes.
    if isinstance(value, (bytes, bytearray)):
        return bytes(value).decode("utf-8", errors="replace")
    return value


def _int(value, default: int | None = None) -> int | None:
    if value is None or value == "":
        return default
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


def is_unsigned(column: dict) -> bool:
    return "unsigned" in str(get(column, "column_type") or "").lower()


def source_type(column: dict) -> str:
    return str(get(column, "data_type") or "").lower()


def _fractional(column: dict) -> int:
    precision = _int(get(column, "datetime_precision"), 0) or 0
    return max(0, min(6, precision))


def map_mysql_column(kind: str, column: dict) -> tuple[str | None, str | None, str | None]:
    """Return ``(target_type, lossy_note, error)`` for one MySQL column."""
    kind = _norm(kind)
    if kind not in {MSSQL, ORACLE}:
        return None, None, f"{kind} is not a SQL target"
    key = source_type(column)
    unsigned = is_unsigned(column)
    mssql = kind == MSSQL

    if key in _INT_TYPES:
        return _map_integer(mssql, key, unsigned)
    if key == "bit":
        width = _int(get(column, "numeric_precision"), 1) or 1
        if width == 1:
            return ("BIT" if mssql else "NUMBER(1)"), None, None
        if width <= 63:
            return ("BIGINT" if mssql else "NUMBER(19)"), f"BIT({width}) is stored as an integer.", None
        return ("DECIMAL(20,0)" if mssql else "NUMBER(20)"), f"BIT({width}) is stored as an integer.", None
    if key == "float":
        return ("REAL" if mssql else "BINARY_FLOAT"), None, None
    if key in {"double", "real", "double precision"}:
        return ("FLOAT" if mssql else "BINARY_DOUBLE"), None, None
    if key in {"decimal", "numeric", "dec", "fixed"}:
        precision = _int(get(column, "numeric_precision"), 10) or 10
        scale = _int(get(column, "numeric_scale"), 0) or 0
        if precision > 38:
            return None, None, f"DECIMAL({precision},{scale}) exceeds the {kind} limit of 38 digits"
        if scale > precision:
            return None, None, f"DECIMAL({precision},{scale}) is outside the supported range"
        return (f"DECIMAL({precision},{scale})" if mssql else f"NUMBER({precision},{scale})"), None, None
    if key == "date":
        return "DATE", None, None
    if key in {"datetime", "timestamp"}:
        fraction = _fractional(column)
        note = "TIMESTAMP values are copied as stored, without time zone conversion." if key == "timestamp" else None
        return (f"DATETIME2({fraction})" if mssql else f"TIMESTAMP({fraction})"), note, None
    if key == "time":
        if mssql:
            return (
                f"TIME({_fractional(column)})",
                "TIME values outside 00:00:00 to 23:59:59 cannot be stored and stop the table.",
                None,
            )
        return "VARCHAR2(32)", "Oracle has no TIME type. Values are stored as VARCHAR2(32).", None
    if key == "year":
        return ("SMALLINT" if mssql else "NUMBER(4)"), None, None
    if key in {"char", "varchar"}:
        return _map_character(mssql, key, _int(get(column, "character_maximum_length")))
    if key in _TEXT_TYPES:
        return ("NVARCHAR(MAX)" if mssql else "CLOB"), None, None
    if key == "json":
        return ("NVARCHAR(MAX)" if mssql else "CLOB"), f"JSON is stored as {'NVARCHAR(MAX)' if mssql else 'CLOB'} text.", None
    if key == "enum":
        return (
            ("NVARCHAR(255)" if mssql else "VARCHAR2(255 CHAR)"),
            "ENUM is stored as text. The list of allowed values is not enforced.",
            None,
        )
    if key == "set":
        return (
            ("NVARCHAR(1000)" if mssql else "VARCHAR2(1000 CHAR)"),
            "SET is stored as comma-separated text.",
            None,
        )
    if key in {"binary", "varbinary"}:
        return _map_binary(mssql, key, _int(get(column, "character_maximum_length")))
    if key in _BLOB_TYPES:
        return ("VARBINARY(MAX)" if mssql else "BLOB"), None, None
    if key in _GEOMETRY_TYPES:
        return None, None, f"{key} cannot be mapped to a {kind} column type"
    return None, None, f"{key or 'unknown'} cannot be mapped to a {kind} column type"


def _map_integer(mssql: bool, key: str, unsigned: bool):
    if key == "tinyint":
        return ("SMALLINT" if mssql else "NUMBER(5)"), None, None
    if key == "smallint":
        if mssql:
            return ("INT", "SMALLINT UNSIGNED is widened to INT.", None) if unsigned else ("SMALLINT", None, None)
        return "NUMBER(5)", None, None
    if key == "mediumint":
        return ("INT" if mssql else "NUMBER(8)"), None, None
    if key in {"int", "integer"}:
        if mssql:
            return ("BIGINT", "INT UNSIGNED is widened to BIGINT.", None) if unsigned else ("INT", None, None)
        return ("NUMBER(10)", None, None)
    if unsigned:
        return ("DECIMAL(20,0)" if mssql else "NUMBER(20)"), "BIGINT UNSIGNED is widened to a 20 digit number.", None
    return ("BIGINT" if mssql else "NUMBER(19)"), None, None


def _map_character(mssql: bool, key: str, length: int | None):
    if length is None or length < 1:
        return None, None, f"{key} length is invalid"
    if key == "char":
        if mssql:
            if length > 4000:
                return None, None, f"CHAR({length}) is not mapped"
            return f"NCHAR({length})", None, None
        if length > 2000:
            return None, None, f"CHAR({length}) is not mapped"
        return f"CHAR({length} CHAR)", None, None
    if mssql:
        if length > 4000:
            return "NVARCHAR(MAX)", f"VARCHAR({length}) is mapped to NVARCHAR(MAX).", None
        return f"NVARCHAR({length})", None, None
    if length > 4000:
        return "CLOB", f"VARCHAR({length}) is mapped to CLOB.", None
    return f"VARCHAR2({length} CHAR)", None, None


def _map_binary(mssql: bool, key: str, length: int | None):
    if length is None or length < 1:
        return None, None, f"{key} length is invalid"
    if mssql:
        if key == "binary":
            return (f"BINARY({length})", None, None) if length <= 8000 else (None, None, f"BINARY({length}) is not mapped")
        if length > 8000:
            return "VARBINARY(MAX)", f"VARBINARY({length}) is mapped to VARBINARY(MAX).", None
        return f"VARBINARY({length})", None, None
    if length > 2000:
        return "BLOB", f"{key.upper()}({length}) is mapped to BLOB.", None
    return f"RAW({length})", None, None


# ---------------------------------------------------------------------------
# SQL Server / Oracle values
# ---------------------------------------------------------------------------

def make_sql_adapter(kind: str):
    """Return ``adapter(value, column)`` converting MySQL driver values for the target."""
    kind = _norm(kind)

    def adapter(value, column):
        if value is None:
            return None
        src = str(getattr(column, "source_type", "") or "").lower()
        target = str(column.target_type).upper()
        nullable = bool(getattr(column, "nullable", True))
        name = getattr(column, "name", "?")

        if isinstance(value, (set, frozenset)):
            value = ",".join(sorted(str(item) for item in value))
        if isinstance(value, (memoryview, bytearray)):
            value = bytes(value)
        if isinstance(value, bytes):
            if src == "bit":
                value = int.from_bytes(value, "big")
            elif target.startswith(_TEXT_TARGET_PREFIXES):
                try:
                    value = value.decode("utf-8")
                except UnicodeDecodeError as exc:
                    raise ValueError(f"{name} contains bytes that are not valid UTF-8 text ({exc.reason}).") from exc
            else:
                return value
        if src == "bit":
            number = int(value)
            return (1 if number else 0) if target in {"BIT", "NUMBER(1)"} else number
        if isinstance(value, dt.timedelta):
            return _time_value(kind, value, name)
        if isinstance(value, str):
            if value.startswith("0000-00-00"):
                if nullable:
                    return None
                raise ValueError(f"{name} holds a zero date that {kind} cannot store in a NOT NULL column.")
            if kind == ORACLE and value == "":
                if nullable:
                    return None
                raise ValueError(f"{name} holds an empty string. Oracle treats it as NULL and the column is NOT NULL.")
        if src == "json" and isinstance(value, (dict, list)):
            return json.dumps(value, default=str)
        if src == "year" and value is not None:
            return int(value)
        return adapt_value(value, column.target_type)

    return adapter


def _time_value(kind: str, value: dt.timedelta, name: str):
    total = value.total_seconds()
    if kind == MSSQL:
        if total < 0 or total >= 86400:
            raise ValueError(f"{name} holds TIME {format_time(value)}, which is outside the SQL Server TIME range.")
        micros = int(round((total - int(total)) * 1_000_000))
        seconds = int(total)
        return dt.time(seconds // 3600, (seconds % 3600) // 60, seconds % 60, micros)
    return format_time(value)


def format_time(value: dt.timedelta) -> str:
    total_micro = int(round(value.total_seconds() * 1_000_000))
    sign = "-" if total_micro < 0 else ""
    total_micro = abs(total_micro)
    seconds, micros = divmod(total_micro, 1_000_000)
    text = f"{sign}{seconds // 3600:02d}:{(seconds % 3600) // 60:02d}:{seconds % 60:02d}"
    return f"{text}.{micros:06d}" if micros else text


# ---------------------------------------------------------------------------
# MongoDB values
# ---------------------------------------------------------------------------

def mongo_value(source: str, value):
    """Convert one MySQL value into a document field value (before ``adapt_mongo``)."""
    if value is None:
        return None
    source = (source or "").lower()
    if isinstance(value, (memoryview, bytearray)):
        value = bytes(value)
    if source in {"bit", "bit1"}:
        if isinstance(value, bytes):
            value = int.from_bytes(value, "big")
        number = int(value)
        return bool(number) if source == "bit1" else number
    if isinstance(value, (set, frozenset)):
        return sorted(str(item) for item in value)
    if source == "set" and isinstance(value, str):
        return [item for item in value.split(",") if item] if value else []
    if isinstance(value, dt.timedelta):
        return format_time(value)
    if source == "json":
        if isinstance(value, bytes):
            value = value.decode("utf-8", errors="replace")
        if isinstance(value, str):
            try:
                return json.loads(value)
            except ValueError:
                return value
        return value
    if isinstance(value, bytes) and source in {
        "char", "varchar", "tinytext", "text", "mediumtext", "longtext", "enum", "set", "decimal",
    }:
        return value.decode("utf-8", errors="replace")
    if isinstance(value, str) and value.startswith("0000-00-00"):
        return None
    if source == "year":
        return int(value)
    return value
