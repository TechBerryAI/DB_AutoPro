"""Offline checks for Oracle and MongoDB outbound migration plans."""

from backend.services.mongo_out_migration.precheck import assess_mongo_to_mysql, assess_mongo_to_sql, document_row
from backend.services.mongo_out_migration.schema import mysql_document_table, sql_document_table
from backend.services.oracle_out_migration.mapping import map_oracle_to_mssql, map_oracle_to_mysql
from backend.services.oracle_out_migration.precheck import assess_oracle_to_mysql, assess_oracle_to_sql


def test_oracle_types_map_to_mysql_and_sql_server():
    number = {"data_type": "NUMBER", "data_precision": 10, "data_scale": 0}
    text = {"data_type": "VARCHAR2", "data_length": 40}
    clob = {"data_type": "CLOB"}
    assert map_oracle_to_mysql(number)[0] == "BIGINT"
    assert map_oracle_to_mysql(text)[0] == "VARCHAR(40)"
    assert map_oracle_to_mysql(clob)[0] == "LONGTEXT"
    assert map_oracle_to_mssql(number)[0] == "BIGINT"
    assert map_oracle_to_mssql(clob)[0] == "NVARCHAR(MAX)"


def test_mongo_collection_becomes_a_two_column_table():
    mysql = mysql_document_table("customers")
    mssql = sql_document_table("mssql", "customers")
    oracle = sql_document_table("oracle", "customers")
    assert mysql.blocked == "" and [column.name for column in mysql.columns] == ["_id", "doc"]
    assert mysql.primary_key == ["_id"] and mysql.columns[1].mysql_type == "LONGTEXT"
    assert mssql.columns[1].target_type == "NVARCHAR(MAX)"
    assert oracle.columns[1].target_type == "CLOB"
    assert mysql_document_table("bad name").blocked
    ident, payload = document_row({"_id": "a1", "name": "Ada"})
    assert ident == "a1" and "Ada" in payload


def _mysql_target(sql: str):
    text = sql.lower()
    if "version()" in text:
        return [{"version": "8.4.11", "version_comment": "MySQL Community Server", "database_name": "qa_copy", "server_uuid": "u"}]
    if "show grants" in text:
        return [{"grants": "GRANT ALL PRIVILEGES ON *.* TO 'qa'@'%'"}]
    if "show databases" in text:
        return [{"database": "qa_copy"}]
    if "information_schema.tables" in text:
        return []
    return []


def test_mongo_to_mysql_plan_is_ready_without_a_live_server():
    report = assess_mongo_to_mysql(
        _mysql_target,
        collections=["customers"],
        source_database="banking_db",
        scope="schema_and_data",
        selected_tables=None,
        strategy="skip_existing",
        confirm_replace=False,
        accept_unproven_backup=True,
        batch_size=100,
        statement_timeout_ms=0,
        expected_database="qa_copy",
    )
    assert report.ready, report.stop_reason
    assert report.engine == "mongodb_to_mysql"
    assert report.tables == ["customers"]


def _mssql_target(sql: str):
    text = sql.lower()
    if "@@version" in text:
        return [{"version": "Microsoft SQL Server 2022", "database_name": "qa_copy"}]
    if "sys.databases" in text:
        return [{"name": "qa_copy"}]
    if "information_schema.tables" in text:
        return []
    return []


def test_mongo_to_sql_server_plan_is_ready_without_a_live_server():
    report = assess_mongo_to_sql(
        _mssql_target,
        target_kind="mssql",
        collections=["customers"],
        source_database="banking_db",
        scope="schema_and_data",
        selected_tables=None,
        strategy="skip_existing",
        confirm_replace=False,
        accept_unproven_backup=True,
        batch_size=100,
        statement_timeout_ms=0,
        expected_database="qa_copy",
    )
    assert report.ready, report.stop_reason
    assert report.engine == "mongodb_to_mssql"


def _oracle_source(sql: str):
    text = sql.lower()
    if "current_schema" in text and "oracle database" in text:
        return [{"database_name": "BANKDB", "version": "Oracle Database"}]
    if "from user_tables" in text:
        return [{"table_name": "ACCOUNTS"}]
    if "user_tab_columns" in text:
        return [
            {"column_name": "ID", "data_type": "NUMBER", "data_precision": 10, "data_scale": 0, "nullable": "N"},
            {"column_name": "NAME", "data_type": "VARCHAR2", "data_length": 40, "nullable": "Y"},
        ]
    if "user_constraints" in text:
        return [{"column_name": "ID"}]
    return []


def test_oracle_to_mysql_plan_reads_user_tables():
    report = assess_oracle_to_mysql(
        _oracle_source,
        _mysql_target,
        scope="schema_and_data",
        selected_tables=None,
        strategy="skip_existing",
        confirm_replace=False,
        accept_unproven_backup=True,
        batch_size=100,
        statement_timeout_ms=0,
        expected_database="qa_copy",
    )
    assert report.ready, report.stop_reason
    assert report.engine == "oracle_to_mysql"
    assert report.tables == ["ACCOUNTS"]
    assert report.table_specs[0].primary_key == ["ID"]


def test_oracle_to_sql_server_plan_reads_user_tables():
    report = assess_oracle_to_sql(
        _oracle_source,
        _mssql_target,
        target_kind="mssql",
        scope="schema_and_data",
        selected_tables=None,
        strategy="skip_existing",
        confirm_replace=False,
        accept_unproven_backup=True,
        batch_size=100,
        statement_timeout_ms=0,
        expected_database="qa_copy",
    )
    assert report.ready, report.stop_reason
    assert report.engine == "oracle_to_mssql"
    assert report.table_specs[0].columns[0].target_type == "BIGINT"
