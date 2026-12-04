"""MongoDB source checks for MySQL, SQL Server, and Oracle targets."""

from __future__ import annotations

import json

from backend.services.migration_framework.registry import MSSQL, MYSQL, ORACLE, _norm
from backend.services.mongo_out_migration.schema import mysql_document_table, sql_document_table
from backend.services.pg_mysql_migration.precheck import MysqlSourceProfile, PgMysqlPrecheck, assess_pg_mysql
from backend.services.pg_sql_migration.precheck import PgSqlPrecheck, SqlSourceProfile, assess_pg_sql
from backend.services.to_pg_migration.mapping import mongo_doc_payload

MONGO_OUT_TARGETS = (MYSQL, MSSQL, ORACLE)
IDENTITY_SQL = "MONGO_IDENTITY"


def document_row(document: dict) -> tuple[str, str]:
    """Return (_id text, JSON text) for one MongoDB document."""
    payload = mongo_doc_payload(document)
    return str(document.get("_id")), json.dumps(payload, default=str)


def _identity(database: str):
    def source_query(sql: str):
        if sql == IDENTITY_SQL:
            return [{"version": "mongodb", "database_name": database}]
        raise RuntimeError("MongoDB collections are not read with SQL catalog queries.")

    return source_query


def _is_mongo(version: str) -> bool:
    return "mongodb" in (version or "").lower()


def assess_mongo_to_mysql(target_query, *, collections: list[str], source_database: str, **options) -> PgMysqlPrecheck:
    names = list(collections)

    def list_tables(_query) -> list[str]:
        return names

    profile = MysqlSourceProfile(
        label="MongoDB",
        engine="mongodb_to_mysql",
        identity_sql=IDENTITY_SQL,
        version_ok=_is_mongo,
        list_tables=list_tables,
        load_table=lambda _query, name: mysql_document_table(name),
        tables_word="collections",
        require_database=True,
        skip_pg_inventory=True,
    )
    return assess_pg_mysql(_identity(source_database), target_query, source=profile, **options)


def assess_mongo_to_sql(
    target_query,
    *,
    target_kind: str,
    collections: list[str],
    source_database: str,
    **options,
) -> PgSqlPrecheck:
    names = list(collections)
    kind = _norm(target_kind)

    def list_tables(_query) -> list[str]:
        return names

    profile = SqlSourceProfile(
        label="MongoDB",
        engine_prefix="mongodb",
        identity_sql=IDENTITY_SQL,
        version_ok=_is_mongo,
        list_tables=list_tables,
        load_table=lambda target, _query, name: sql_document_table(target, name),
        tables_word="collections",
        require_database=True,
    )
    if kind not in {MSSQL, ORACLE}:
        report = assess_pg_sql(_identity(source_database), target_query, target_kind=target_kind, source=profile, **options)
        return report
    return assess_pg_sql(_identity(source_database), target_query, target_kind=target_kind, source=profile, **options)


def is_mongo_outbound(source_kind: str, target_kind: str) -> bool:
    return _norm(source_kind) == "mongodb" and _norm(target_kind) in MONGO_OUT_TARGETS
