"""Oracle source checks for MySQL, SQL Server, and MongoDB targets."""

from __future__ import annotations

from backend.services.migration_framework.registry import MONGODB, MSSQL, MYSQL, _norm
from backend.services.oracle_out_migration.mapping import read_lob
from backend.services.oracle_out_migration.schema import (
    IDENTITY_SQL,
    list_oracle_tables,
    load_oracle_collection,
    load_oracle_mysql,
    load_oracle_sql_table,
)
from backend.services.pg_mongo_migration.mapping import row_document
from backend.services.pg_mongo_migration.precheck import MongoSourceProfile, PgMongoPrecheck, assess_pg_mongo
from backend.services.pg_mysql_migration.precheck import MysqlSourceProfile, PgMysqlPrecheck, assess_pg_mysql
from backend.services.pg_sql_migration.precheck import PgSqlPrecheck, SqlSourceProfile, assess_pg_sql

ORACLE_OUT_TARGETS = (MYSQL, MSSQL, MONGODB)


def _is_oracle(version: str) -> bool:
    return "oracle" in (version or "").lower()


def oracle_document(spec, row) -> dict:
    values = [read_lob(value) for value in row]
    return row_document(spec.columns, values, spec.primary_key)


def _mysql_adapter():
    def adapter(value, _column):
        return read_lob(value)

    return adapter


def _sql_adapter(_kind):
    def adapter(value, _column):
        return read_lob(value)

    return adapter


ORACLE_MYSQL_SOURCE = MysqlSourceProfile(
    label="Oracle",
    engine="oracle_to_mysql",
    identity_sql=IDENTITY_SQL,
    version_ok=_is_oracle,
    list_tables=list_oracle_tables,
    load_table=load_oracle_mysql,
    tables_word="tables",
    require_database=True,
    value_adapter=_mysql_adapter,
    skip_pg_inventory=True,
)

ORACLE_SQL_SOURCE = SqlSourceProfile(
    label="Oracle",
    engine_prefix="oracle",
    identity_sql=IDENTITY_SQL,
    version_ok=_is_oracle,
    list_tables=list_oracle_tables,
    load_table=load_oracle_sql_table,
    tables_word="tables",
    require_database=True,
    value_adapter=_sql_adapter,
)

ORACLE_MONGO_SOURCE = MongoSourceProfile(
    label="Oracle",
    engine="oracle_to_mongodb",
    identity_sql=IDENTITY_SQL,
    version_ok=_is_oracle,
    list_tables=list_oracle_tables,
    load_collection=load_oracle_collection,
    tables_word="tables",
    require_database=True,
    document_builder=oracle_document,
)


def assess_oracle_to_mysql(source_query, target_query, **options) -> PgMysqlPrecheck:
    return assess_pg_mysql(source_query, target_query, source=ORACLE_MYSQL_SOURCE, **options)


def assess_oracle_to_sql(source_query, target_query, *, target_kind: str, **options) -> PgSqlPrecheck:
    return assess_pg_sql(
        source_query,
        target_query,
        target_kind=target_kind,
        source=ORACLE_SQL_SOURCE,
        **options,
    )


def assess_oracle_to_mongo(source_query, **options) -> PgMongoPrecheck:
    return assess_pg_mongo(source_query, source=ORACLE_MONGO_SOURCE, **options)


def is_oracle_outbound(source_kind: str, target_kind: str) -> bool:
    return _norm(source_kind) == "oracle" and _norm(target_kind) in ORACLE_OUT_TARGETS
