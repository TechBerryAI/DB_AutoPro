"""Map source column types to PostgreSQL types for a reviewed copy."""

from __future__ import annotations

import datetime as dt
import json
import uuid
from decimal import Decimal

MYSQL_TYPES = {
    "tinyint": "SMALLINT",
    "smallint": "SMALLINT",
    "mediumint": "INTEGER",
    "int": "INTEGER",
    "integer": "INTEGER",
    "bigint": "BIGINT",
    "float": "REAL",
    "double": "DOUBLE PRECISION",
    "double precision": "DOUBLE PRECISION",
    "decimal": "NUMERIC",
    "numeric": "NUMERIC",
    "bit": "BOOLEAN",
    "bool": "BOOLEAN",
    "boolean": "BOOLEAN",
    "date": "DATE",
    "datetime": "TIMESTAMP",
    "timestamp": "TIMESTAMP",
    "time": "TIME",
    "year": "SMALLINT",
    "char": "CHAR",
    "varchar": "VARCHAR",
    "tinytext": "TEXT",
    "text": "TEXT",
    "mediumtext": "TEXT",
    "longtext": "TEXT",
    "json": "JSONB",
    "tinyblob": "BYTEA",
    "blob": "BYTEA",
    "mediumblob": "BYTEA",
    "longblob": "BYTEA",
    "binary": "BYTEA",
    "varbinary": "BYTEA",
    "uuid": "UUID",
    "enum": "TEXT",
    "set": "TEXT",
}

MSSQL_TYPES = {
    "bit": "BOOLEAN",
    "tinyint": "SMALLINT",
    "smallint": "SMALLINT",
    "int": "INTEGER",
    "bigint": "BIGINT",
    "real": "REAL",
    "float": "DOUBLE PRECISION",
    "decimal": "NUMERIC",
    "numeric": "NUMERIC",
    "money": "NUMERIC",
    "smallmoney": "NUMERIC",
    "date": "DATE",
    "datetime": "TIMESTAMP",
    "datetime2": "TIMESTAMP",
    "smalldatetime": "TIMESTAMP",
    "datetimeoffset": "TIMESTAMPTZ",
    "time": "TIME",
    "char": "CHAR",
    "varchar": "VARCHAR",
    "nchar": "CHAR",
    "nvarchar": "VARCHAR",
    "text": "TEXT",
    "ntext": "TEXT",
    "uniqueidentifier": "UUID",
    "binary": "BYTEA",
    "varbinary": "BYTEA",
    "image": "BYTEA",
    "xml": "TEXT",
    "sysname": "VARCHAR",
}

ORACLE_TYPES = {
    "number": "NUMERIC",
    "float": "DOUBLE PRECISION",
    "binary_float": "REAL",
    "binary_double": "DOUBLE PRECISION",
    "varchar2": "VARCHAR",
    "nvarchar2": "VARCHAR",
    "char": "CHAR",
    "nchar": "CHAR",
    "clob": "TEXT",
    "nclob": "TEXT",
    "long": "TEXT",
    "blob": "BYTEA",
    "raw": "BYTEA",
    "long raw": "BYTEA",
    "date": "TIMESTAMP",
    "timestamp": "TIMESTAMP",
    "timestamp with time zone": "TIMESTAMPTZ",
    "timestamp with local time zone": "TIMESTAMPTZ",
    "xmltype": "TEXT",
}


def quote_pg(name: str) -> str:
    if not isinstance(name, str) or not name or "\x00" in name:
        raise ValueError("Invalid PostgreSQL identifier")
    return '"' + name.replace('"', '""') + '"'


def _positive_int(value) -> int | None:
    if value is None or value == "":
        return None
    try:
        size = int(value)
    except (TypeError, ValueError):
        return None
    return size if size > 0 else None


def map_column(kind: str, data_type: str, *, length=None, precision=None, scale=None) -> tuple[str | None, str | None, str | None]:
    """Return PostgreSQL type, lossy note, and a blocking error.

    PostgreSQL ``CHAR`` without a length is ``CHAR(1)``. Missing source lengths
    therefore become ``TEXT`` so values like MySQL ``CHAR(4)`` department codes
    are not truncated or rejected.
    """
    from backend.services.migration_framework.registry import _norm

    kind = _norm(kind)
    raw = str(data_type or "").strip().lower()
    key = raw.split("(")[0].strip()
    # Allow length embedded in the type string, e.g. char(4) / varchar(40).
    if length is None and "(" in raw:
        inside = raw.split("(", 1)[1].split(")", 1)[0].split(",")[0].strip()
        length = _positive_int(inside)
    table = {"mysql": MYSQL_TYPES, "mssql": MSSQL_TYPES, "oracle": ORACLE_TYPES}.get(kind, {})
    if key not in table:
        return None, None, f"{data_type or 'unknown'} cannot be mapped to a PostgreSQL column type"
    pg_type = table[key]
    lossy = None
    if key in {"tinyint", "year"} and kind == "mysql":
        lossy = f"{key} becomes {pg_type}."
    if pg_type in {"VARCHAR", "CHAR"}:
        size = _positive_int(length)
        if size is not None:
            # MySQL VARCHAR can exceed PostgreSQL's practical row limits; keep large values as TEXT.
            if pg_type == "VARCHAR" and size > 10485760:
                pg_type = "TEXT"
                lossy = f"VARCHAR({size}) is stored as TEXT."
            else:
                pg_type = f"{pg_type}({size})"
        else:
            # Bare CHAR is CHAR(1) in PostgreSQL and rejects longer values.
            pg_type = "TEXT"
            lossy = f"{key} without a usable length is stored as TEXT."
    if pg_type == "NUMERIC" and precision:
        try:
            prec = int(precision)
            sc = int(scale or 0)
            pg_type = f"NUMERIC({prec},{sc})"
        except (TypeError, ValueError):
            pass
    if key in {"datetimeoffset", "timestamp with time zone"}:
        lossy = "Time zone values are stored as TIMESTAMPTZ."
    if key in {"xml", "xmltype"}:
        lossy = "XML is stored as TEXT."
    if key in {"enum", "set"}:
        lossy = f"{key} is stored as TEXT."
    return pg_type, lossy, None


def mongo_doc_payload(document: object) -> dict | list | str | None:
    """Return a JSON-round-trippable copy of a Mongo document for JSONB storage.

    ObjectId, datetime, Binary, and other BSON types become strings (or nested
    JSON) so PostgreSQL COPY never sees raw pymongo types.
    """
    if document is None:
        return None
    if isinstance(document, (dict, list)):
        return json.loads(json.dumps(document, default=str))
    return json.loads(json.dumps(document, default=str))


def adapt_value(value: object, pg_type: str) -> object:
    if value is None:
        return None
    # MySQL SET columns arrive as Python set/frozenset; PostgreSQL stores them as TEXT.
    if isinstance(value, (set, frozenset)):
        return ",".join(sorted(str(item) for item in value))
    if isinstance(value, (memoryview, bytearray)):
        return bytes(value)
    if pg_type.startswith("JSONB"):
        if isinstance(value, (bytes, bytearray)):
            return bytes(value).decode("utf-8")
        if isinstance(value, str):
            return value
        return json.dumps(value, default=str)
    if pg_type == "UUID" and isinstance(value, uuid.UUID):
        return str(value)
    if pg_type == "BOOLEAN":
        if isinstance(value, bool):
            return value
        if isinstance(value, (int,)):
            return bool(value)
        if isinstance(value, (bytes, bytearray)) and value:
            return value[0] != 0
    if isinstance(value, Decimal):
        return value
    if isinstance(value, dt.datetime) and value.tzinfo is not None and pg_type == "TIMESTAMP":
        return value.replace(tzinfo=None)
    # TEXT/VARCHAR/CHAR cannot bind raw list/dict; serialize when needed.
    if pg_type.split("(")[0] in {"TEXT", "VARCHAR", "CHAR", "JSONB"} and isinstance(value, (dict, list, tuple)):
        return json.dumps(value, default=str)
    return value


def format_copy_cell(value: object) -> str:
    """Encode one adapted value for PostgreSQL ``COPY ... FROM STDIN`` text format."""
    if value is None:
        return "\\N"
    if isinstance(value, bool):
        return "t" if value else "f"
    if isinstance(value, bytes):
        # Hex bytea input; double the leading backslash for text-format escaping.
        return "\\\\x" + value.hex()
    if isinstance(value, memoryview):
        return format_copy_cell(value.tobytes())
    if isinstance(value, Decimal):
        return format(value, "f")
    if isinstance(value, dt.datetime):
        return value.isoformat(sep=" ", timespec="microseconds")
    if isinstance(value, dt.date):
        return value.isoformat()
    if isinstance(value, dt.time):
        return value.isoformat(timespec="microseconds")
    if isinstance(value, uuid.UUID):
        return str(value)
    text = value if isinstance(value, str) else str(value)
    return (
        text.replace("\\", "\\\\")
        .replace("\t", "\\t")
        .replace("\n", "\\n")
        .replace("\r", "\\r")
    )


def format_copy_rows(rows: list[tuple]) -> str:
    """Build a PostgreSQL text-format payload for one COPY batch."""
    lines = ["\t".join(format_copy_cell(cell) for cell in row) for row in rows]
    return "\n".join(lines) + ("\n" if lines else "")
