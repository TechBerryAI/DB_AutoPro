"""SQL Server source checks for MySQL, Oracle, and MongoDB targets.

Oracle and MongoDB reuse the shared outbound prechecks and copy engines.
MySQL uses the shared MySQL copy engine with a SQL Server source profile.
"""

from __future__ import annotations

from backend.services.migration_framework.registry import MONGODB, MYSQL, ORACLE, _norm
from backend.services.mssql_out_migration.mapping import make_mysql_adapter, make_oracle_adapter, mongo_value
from backend.services.mssql_out_migration.schema import (
    IDENTITY_SQL,
    list_mssql_tables,
    load_mssql_collection,
    load_mssql_mysql_table,
    load_mssql_oracle_table,
)
from backend.services.pg_mongo_migration.mapping import row_document
from backend.services.pg_mongo_migration.precheck import MongoSourceProfile, PgMongoPrecheck, assess_pg_mongo
from backend.services.pg_mysql_migration.precheck import MysqlSourceProfile, PgMysqlPrecheck, assess_pg_mysql
from backend.services.pg_sql_migration.precheck import PgSqlPrecheck, SqlSourceProfile, assess_pg_sql

MSSQL_OUT_TARGETS = (MYSQL, ORACLE, MONGODB)


def _is_mssql(version: str) -> bool:
    text = version.lower()
    return "microsoft sql server" in text or "sql server" in text


def mssql_document(spec, row) -> dict:
    """Build one MongoDB document from a SQL Server row."""
    types = getattr(spec, "column_types", {}) or {}
    values = [mongo_value(types.get(name, ""), value) for name, value in zip(spec.columns, row)]
    return row_document(spec.columns, values, spec.primary_key)


MSSQL_ORACLE_SOURCE = SqlSourceProfile(
    label="SQL Server",
    engine_prefix="mssql",
    identity_sql=IDENTITY_SQL,
    version_ok=_is_mssql,
    list_tables=list_mssql_tables,
    load_table=load_mssql_oracle_table,
    tables_word="dbo tables",
    require_database=True,
    value_adapter=lambda _kind: make_oracle_adapter(),
)

MSSQL_MONGO_SOURCE = MongoSourceProfile(
    label="SQL Server",
    engine="mssql_to_mongodb",
    identity_sql=IDENTITY_SQL,
    version_ok=_is_mssql,
    list_tables=list_mssql_tables,
    load_collection=load_mssql_collection,
    tables_word="dbo tables",
    require_database=True,
    document_builder=mssql_document,
)

MSSQL_MYSQL_SOURCE = MysqlSourceProfile(
    label="SQL Server",
    engine="mssql_to_mysql",
    identity_sql=IDENTITY_SQL,
    version_ok=_is_mssql,
    list_tables=list_mssql_tables,
    load_table=lambda source_query, name: load_mssql_mysql_table("mysql", source_query, name),
    tables_word="dbo tables",
    require_database=True,
    value_adapter=make_mysql_adapter,
    skip_pg_inventory=True,
)


def assess_mssql_to_sql(source_query, target_query, *, target_kind: str, **options) -> PgSqlPrecheck:
    """Check a SQL Server to Oracle migration."""
    return assess_pg_sql(
        source_query,
        target_query,
        target_kind=target_kind,
        source=MSSQL_ORACLE_SOURCE,
        **options,
    )


def assess_mssql_to_mongo(source_query, **options) -> PgMongoPrecheck:
    """Check a SQL Server to MongoDB migration."""
    return assess_pg_mongo(source_query, source=MSSQL_MONGO_SOURCE, **options)


def assess_mssql_to_mysql(source_query, target_query, **options) -> PgMysqlPrecheck:
    """Check a SQL Server to MySQL migration."""
    return assess_pg_mysql(source_query, target_query, source=MSSQL_MYSQL_SOURCE, **options)


def is_mssql_outbound(source_kind: str, target_kind: str) -> bool:
    return _norm(source_kind) == "mssql" and _norm(target_kind) in MSSQL_OUT_TARGETS
