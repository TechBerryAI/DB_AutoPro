"""Describe a MongoDB collection as a two-column relational table."""

from __future__ import annotations

import re

from backend.services.migration_framework.registry import MSSQL, ORACLE, _norm
from backend.services.pg_mysql_migration.schema import ColumnSpec as MysqlColumnSpec
from backend.services.pg_mysql_migration.schema import TableSpec as MysqlTableSpec
from backend.services.pg_sql_migration.schema import ColumnSpec, TableSpec

_NAME = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")
NOTE = "MongoDB documents are stored as text in column doc. Nested documents are not split into tables."


def _safe(name: str, limit: int) -> str:
    if not _NAME.match(name):
        return f"Collection {name} cannot be a table name. Use letters, digits, and underscores."
    if len(name) > limit:
        return f"Collection {name} is longer than {limit} characters."
    return ""


def mysql_document_table(name: str) -> MysqlTableSpec:
    spec = MysqlTableSpec(name=name)
    error = _safe(name, 64)
    if error:
        spec.blocked = error
        return spec
    spec.columns = [
        MysqlColumnSpec(name="_id", mysql_type="VARCHAR(512)", nullable=False, default_sql=None, auto_increment=False),
        MysqlColumnSpec(name="doc", mysql_type="LONGTEXT", nullable=False, default_sql=None, auto_increment=False),
    ]
    spec.primary_key = ["_id"]
    spec.conversions.append(f"{name}: {NOTE}")
    return spec


def sql_document_table(kind: str, name: str) -> TableSpec:
    kind = _norm(kind)
    spec = TableSpec(name=name)
    error = _safe(name, 128)
    if error:
        spec.blocked = error
        return spec
    if kind == MSSQL:
        id_type, doc_type = "NVARCHAR(512)", "NVARCHAR(MAX)"
    elif kind == ORACLE:
        id_type, doc_type = "VARCHAR2(512)", "CLOB"
    else:
        spec.blocked = f"{kind} is not a supported SQL target for MongoDB outbound migration."
        return spec
    spec.columns = [
        ColumnSpec(name="_id", target_type=id_type, nullable=False),
        ColumnSpec(name="doc", target_type=doc_type, nullable=False),
    ]
    spec.primary_key = ["_id"]
    spec.conversions.append(f"{name}: {NOTE}")
    return spec
