"""MySQL / MariaDB source checks for SQL Server, Oracle, and MongoDB targets.

The prechecks, plans, and copy engines are shared with the PostgreSQL outbound
migrations. This module only supplies the MySQL-specific source profile.
"""

from __future__ import annotations

from backend.services.migration_framework.registry import MONGODB, MSSQL, ORACLE, _norm
from backend.services.mysql_out_migration.mapping import make_sql_adapter, mongo_value
from backend.services.mysql_out_migration.schema import (
    IDENTITY_SQL,
    list_mysql_tables,
    load_mysql_collection,
    load_mysql_table,
)
from backend.services.pg_mongo_migration.mapping import row_document
from backend.services.pg_mongo_migration.precheck import MongoSourceProfile, PgMongoPrecheck, assess_pg_mongo
from backend.services.pg_sql_migration.precheck import PgSqlPrecheck, SqlSourceProfile, assess_pg_sql

MYSQL_OUT_TARGETS = (MSSQL, ORACLE, MONGODB)


def _is_mysql_family(version: str) -> bool:
    text = version.lower()
    # MySQL reports "8.0.36"; MariaDB reports "10.11.6-MariaDB". Both are accepted.
    # Reject text that clearly belongs to another engine.
    if any(word in text for word in ("postgresql", "microsoft sql server", "oracle database")):
        return False
    return bool(text.strip())


def mysql_document(spec, row) -> dict:
    """Build one MongoDB document from a MySQL row."""
    types = getattr(spec, "column_types", {}) or {}
    values = [mongo_value(types.get(name, ""), value) for name, value in zip(spec.columns, row)]
    return row_document(spec.columns, values, spec.primary_key)


MYSQL_SQL_SOURCE = SqlSourceProfile(
    label="MySQL",
    engine_prefix="mysql",
    identity_sql=IDENTITY_SQL,
    version_ok=_is_mysql_family,
    list_tables=list_mysql_tables,
    load_table=load_mysql_table,
    tables_word="base tables",
    require_database=True,
    value_adapter=make_sql_adapter,
)

MYSQL_MONGO_SOURCE = MongoSourceProfile(
    label="MySQL",
    engine="mysql_to_mongodb",
    identity_sql=IDENTITY_SQL,
    version_ok=_is_mysql_family,
    list_tables=list_mysql_tables,
    load_collection=lambda source_query, name: load_mysql_collection(source_query, name),
    tables_word="base tables",
    require_database=True,
    document_builder=mysql_document,
)


def assess_mysql_to_sql(source_query, target_query, *, target_kind: str, **options) -> PgSqlPrecheck:
    """Check a MySQL to SQL Server or Oracle migration."""
    return assess_pg_sql(source_query, target_query, target_kind=target_kind, source=MYSQL_SQL_SOURCE, **options)


def assess_mysql_to_mongo(source_query, **options) -> PgMongoPrecheck:
    """Check a MySQL to MongoDB migration."""
    return assess_pg_mongo(source_query, source=MYSQL_MONGO_SOURCE, **options)


def is_mysql_outbound(source_kind: str, target_kind: str) -> bool:
    return _norm(source_kind) == "mysql" and _norm(target_kind) in MYSQL_OUT_TARGETS
