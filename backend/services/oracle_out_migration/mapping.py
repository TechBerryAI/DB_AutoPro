"""Map Oracle columns and values onto MySQL, SQL Server, and MongoDB."""

from __future__ import annotations


def get(row: dict, key: str, default=None):
    if not row:
        return default
    if key in row and row[key] is not None:
        return row[key]
    upper = key.upper()
    if upper in row and row[upper] is not None:
        return row[upper]
    lower = key.lower()
    if lower in row and row[lower] is not None:
        return row[lower]
    return default


def _int(value, default: int | None = None) -> int | None:
    if value is None or value == "":
        return default
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


def map_oracle_to_mysql(column: dict) -> tuple[str | None, str | None, str | None]:
    """Return (mysql_type, lossy_note, error)."""
    kind = str(get(column, "data_type", "") or "").upper()
    length = _int(get(column, "data_length"))
    precision = _int(get(column, "data_precision"))
    scale = _int(get(column, "data_scale"), 0)
    if kind in {"VARCHAR2", "NVARCHAR2", "CHAR", "NCHAR"}:
        size = min(max(length or 255, 1), 16383)
        return f"VARCHAR({size})", None, None
    if kind in {"CLOB", "NCLOB", "LONG"}:
        return "LONGTEXT", f"Oracle {kind} is stored as LONGTEXT.", None
    if kind == "NUMBER":
        if scale in (None, 0) and precision is not None and precision <= 18:
            return "BIGINT", None, None
        return f"DECIMAL({precision or 38},{scale or 0})", None, None
    if kind == "DATE":
        return "DATETIME", None, None
    if kind.startswith("TIMESTAMP"):
        return "DATETIME(6)", "Oracle TIMESTAMP fractional seconds are kept up to microseconds.", None
    if kind in {"BLOB", "RAW", "LONG RAW"}:
        return "LONGBLOB", None, None
    if kind in {"BINARY_FLOAT", "BINARY_DOUBLE", "FLOAT"}:
        return "DOUBLE", None, None
    return None, None, f"Oracle type {kind or '(empty)'} is not mapped to MySQL."


def map_oracle_to_mssql(column: dict) -> tuple[str | None, str | None, str | None]:
    """Return (sqlserver_type, lossy_note, error)."""
    kind = str(get(column, "data_type", "") or "").upper()
    length = _int(get(column, "data_length"))
    precision = _int(get(column, "data_precision"))
    scale = _int(get(column, "data_scale"), 0)
    if kind in {"VARCHAR2", "NVARCHAR2", "CHAR", "NCHAR"}:
        size = length or 255
        if size > 4000:
            return "NVARCHAR(MAX)", f"Oracle {kind}({size}) is stored as NVARCHAR(MAX).", None
        return f"NVARCHAR({max(size, 1)})", None, None
    if kind in {"CLOB", "NCLOB", "LONG"}:
        return "NVARCHAR(MAX)", f"Oracle {kind} is stored as NVARCHAR(MAX).", None
    if kind == "NUMBER":
        if scale in (None, 0) and precision is not None and precision <= 18:
            return "BIGINT", None, None
        return f"DECIMAL({min(precision or 38, 38)},{scale or 0})", None, None
    if kind == "DATE" or kind.startswith("TIMESTAMP"):
        return "DATETIME2", None, None
    if kind in {"BLOB", "RAW", "LONG RAW"}:
        return "VARBINARY(MAX)", None, None
    if kind in {"BINARY_FLOAT", "BINARY_DOUBLE", "FLOAT"}:
        return "FLOAT", None, None
    return None, None, f"Oracle type {kind or '(empty)'} is not mapped to SQL Server."


def read_lob(value):
    if value is None:
        return None
    if hasattr(value, "read"):
        return value.read()
    return value
