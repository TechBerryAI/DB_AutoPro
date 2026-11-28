"""SQL Server to MySQL, Oracle, and MongoDB mapping, checks, and copy path."""

from __future__ import annotations

import datetime as dt
import threading
import uuid
from decimal import Decimal

import pytest

from backend.services.mssql_out_migration.mapping import (
    make_mysql_adapter,
    make_oracle_adapter,
    map_mssql_to_mysql,
    map_mssql_to_oracle,
    mongo_value,
)
from backend.services.mssql_out_migration.precheck import (
    assess_mssql_to_mongo,
    assess_mssql_to_mysql,
    assess_mssql_to_sql,
    is_mssql_outbound,
    mssql_document,
)
from backend.services.mssql_out_migration.schema import (
    MssqlColumnSpec,
    MssqlMysqlColumnSpec,
    load_mssql_collection,
    load_mssql_mysql_table,
    load_mssql_oracle_table,
)
from backend.services.mssql_out_migration.source import (
    count_sql,
    make_count_source,
    quote_mssql,
    select_sql,
)
from backend.services.pg_migration.precheck import SCOPE_SCHEMA, SCOPE_SCHEMA_AND_DATA, STRATEGY_SKIP
from backend.services.pg_mongo_migration.workflow import build_pg_mongo_plan, start_pg_mongo_migration
from backend.services.pg_mysql_migration.workflow import build_pg_mysql_plan, start_pg_mysql_migration
from backend.services.pg_sql_migration.engine import run_pg_sql_migration
from backend.services.pg_sql_migration.schema import TableSpec
from backend.services.pg_sql_migration.workflow import build_pg_sql_plan, start_pg_sql_migration


def col(data_type, **extra):
    row = {"data_type": data_type}
    row.update(extra)
    return row


def test_mssql_types_map_to_oracle():
    cases = [
        (col("bit"), "NUMBER(1)"),
        (col("tinyint"), "NUMBER(3)"),
        (col("int"), "NUMBER(10)"),
        (col("bigint"), "NUMBER(19)"),
        (col("decimal", numeric_precision=10, numeric_scale=2), "NUMBER(10,2)"),
        (col("money"), "NUMBER(19,4)"),
        (col("float"), "BINARY_DOUBLE"),
        (col("real"), "BINARY_FLOAT"),
        (col("date"), "DATE"),
        (col("datetime2"), "TIMESTAMP(6)"),
        (col("datetimeoffset"), "TIMESTAMP(6) WITH TIME ZONE"),
        (col("time"), "VARCHAR2(32)"),
        (col("varchar", character_maximum_length=50), "VARCHAR2(50 CHAR)"),
        (col("nvarchar", character_maximum_length=-1), "CLOB"),
        (col("uniqueidentifier"), "VARCHAR2(36)"),
        (col("varbinary", character_maximum_length=16), "RAW(16)"),
        (col("image"), "BLOB"),
    ]
    for column, expected in cases:
        mapped, _note, error = map_mssql_to_oracle(column)
        assert error is None, column
        assert mapped == expected, column


def test_mssql_types_map_to_mysql():
    cases = [
        (col("bit"), "TINYINT(1)"),
        (col("int"), "INT"),
        (col("bigint"), "BIGINT"),
        (col("decimal", numeric_precision=12, numeric_scale=4), "DECIMAL(12,4)"),
        (col("money"), "DECIMAL(19,4)"),
        (col("float"), "DOUBLE"),
        (col("datetime"), "DATETIME(6)"),
        (col("datetimeoffset"), "DATETIME(6)"),
        (col("time"), "TIME(6)"),
        (col("nvarchar", character_maximum_length=100), "VARCHAR(100)"),
        (col("nvarchar", character_maximum_length=-1), "TEXT"),
        (col("uniqueidentifier"), "CHAR(36)"),
        (col("varbinary", character_maximum_length=8), "BLOB"),
        (col("xml"), "TEXT"),
    ]
    for column, expected in cases:
        mapped, _note, error = map_mssql_to_mysql(column)
        assert error is None, column
        assert mapped == expected, column


def test_unmappable_mssql_types_are_blocked():
    for mapper in (map_mssql_to_oracle, map_mssql_to_mysql):
        _, _, error = mapper(col("geometry"))
        assert error and "cannot be mapped" in error
        _, _, error = mapper(col("timestamp"))
        assert error and "rowversion" in error


def test_is_mssql_outbound():
    assert is_mssql_outbound("mssql", "mysql")
    assert is_mssql_outbound("MSSQL", "oracle")
    assert is_mssql_outbound("mssql", "mongodb")
    assert not is_mssql_outbound("mssql", "postgresql")
    assert not is_mssql_outbound("mysql", "oracle")


def test_quote_and_select_sql():
    assert quote_mssql("orders") == "[orders]"
    assert quote_mssql("weird]name") == "[weird]]name]"
    assert select_sql("orders", ["id", "name"]) == "SELECT [id], [name] FROM dbo.[orders]"
    assert "dbo.[orders]" in count_sql("orders")


class _Rows:
    """Answers INFORMATION_SCHEMA queries for a fake SQL Server database."""

    def __init__(self, tables):
        self.tables = tables  # name -> (columns, primary_key)

    def __call__(self, sql):
        text = sql.lower()
        if "@@version" in text:
            return [{"version": "Microsoft SQL Server 2022", "database_name": "ProdDB"}]
        if "from information_schema.tables" in text:
            return [{"table_name": name} for name in self.tables]
        for name, (columns, primary_key) in self.tables.items():
            if f"table_name = '{name.lower()}'" in text or f"table_name = '{name}'" in text:
                if "key_column_usage" in text or "primary key" in text:
                    return [{"column_name": key} for key in primary_key]
                return columns
        return []


ORDERS = (
    [
        {
            "column_name": "id",
            "data_type": "int",
            "is_nullable": "NO",
            "is_identity": 1,
            "numeric_precision": 10,
            "numeric_scale": 0,
        },
        {
            "column_name": "note",
            "data_type": "nvarchar",
            "character_maximum_length": 40,
            "is_nullable": "YES",
            "is_identity": 0,
        },
        {
            "column_name": "paid",
            "data_type": "bit",
            "is_nullable": "YES",
            "is_identity": 0,
        },
    ],
    ["id"],
)


def test_load_oracle_table_builds_identity_and_primary_key():
    spec = load_mssql_oracle_table("oracle", _Rows({"orders": ORDERS}), "orders")
    assert not spec.blocked
    assert [c.target_type for c in spec.columns] == ["NUMBER(10)", "VARCHAR2(40 CHAR)", "NUMBER(1)"]
    assert spec.columns[0].identity and spec.primary_key == ["id"]
    assert spec.columns[2].source_type == "bit"
    assert any("identity" in item.lower() for item in spec.conversions)


def test_load_mysql_table_builds_auto_increment():
    spec = load_mssql_mysql_table("mysql", _Rows({"orders": ORDERS}), "orders")
    assert not spec.blocked
    assert [c.mysql_type for c in spec.columns] == ["INT", "VARCHAR(40)", "TINYINT(1)"]
    assert spec.columns[0].auto_increment and spec.primary_key == ["id"]
    assert isinstance(spec.columns[0], MssqlMysqlColumnSpec)
    assert spec.columns[0].source_type == "int"


def test_load_table_blocks_unsafe_tables():
    geometry = (
        [{"column_name": "g", "data_type": "geometry", "is_nullable": "YES", "is_identity": 0}],
        [],
    )
    assert "was not mapped" in load_mssql_oracle_table("oracle", _Rows({"places": geometry}), "places").blocked
    assert "was not mapped" in load_mssql_mysql_table("mysql", _Rows({"places": geometry}), "places").blocked
    assert "has no columns" in load_mssql_oracle_table("oracle", _Rows({}), "ghost").blocked


def _oracle_target(sql):
    text = sql.lower()
    if "v$version" in text:
        return [{"version": "Oracle Database 19c", "database_name": "APP"}]
    return []


def _mysql_target(sql):
    text = sql.lower()
    if "version()" in text or "@@version_comment" in text:
        return [
            {
                "version": "8.0.36",
                "version_comment": "MySQL Community Server",
                "database_name": "shop_copy",
                "server_uuid": "abc",
            }
        ]
    if "show databases" in text:
        return []
    if "show grants" in text:
        return [{"grants": "GRANT ALL PRIVILEGES ON *.* TO 'root'@'%'"}]
    if "information_schema.tables" in text:
        return []
    return []


def _options(**over):
    base = dict(
        scope=SCOPE_SCHEMA_AND_DATA,
        selected_tables=None,
        strategy=STRATEGY_SKIP,
        confirm_replace=False,
        accept_unproven_backup=True,
        batch_size=100,
        statement_timeout_ms=0,
        expected_database="shop_copy",
    )
    base.update(over)
    return base


def test_precheck_accepts_mssql_source_for_oracle():
    report = assess_mssql_to_sql(
        _Rows({"orders": ORDERS}),
        _oracle_target,
        target_kind="oracle",
        **_options(expected_database="ORCLPDB1"),
    )
    assert report.ready, report.stop_reason
    assert report.engine == "mssql_to_oracle"
    assert report.source_label == "SQL Server"
    assert report.tables == ["orders"]
    plan = build_pg_sql_plan(
        report, scope=SCOPE_SCHEMA_AND_DATA, strategy=STRATEGY_SKIP, batch_size=100, statement_timeout_ms=0
    )
    assert "SQL Server to Oracle" in plan.text
    assert plan.engine == "mssql_to_oracle"


def test_precheck_accepts_mssql_source_for_mysql():
    report = assess_mssql_to_mysql(_Rows({"orders": ORDERS}), _mysql_target, **_options())
    assert report.ready, report.stop_reason
    assert report.engine == "mssql_to_mysql"
    assert report.source_label == "SQL Server"
    plan = build_pg_mysql_plan(
        report, scope=SCOPE_SCHEMA_AND_DATA, strategy=STRATEGY_SKIP, batch_size=100, statement_timeout_ms=0
    )
    assert "SQL Server to MySQL" in plan.text
    assert plan.engine == "mssql_to_mysql"


def test_precheck_blocks_wrong_source():
    def postgres(sql):
        return [{"version": "PostgreSQL 16", "database_name": "shop"}]

    report = assess_mssql_to_sql(postgres, _oracle_target, target_kind="oracle", **_options(expected_database="X"))
    assert not report.ready and "not SQL Server" in report.stop_reason

    report = assess_mssql_to_mysql(postgres, _mysql_target, **_options())
    assert not report.ready and "not SQL Server" in report.stop_reason


class _Target:
    def __init__(self):
        self.statements = []
        self.batches = []

    def execute(self, sql, params=None):
        self.statements.append(sql)

    def executemany(self, sql, rows):
        self.batches.append(list(rows))

    def query(self, sql, params=None):
        return [{"row_count": sum(len(batch) for batch in self.batches)}]

    def commit(self):
        pass

    def rollback(self):
        pass


def test_oracle_adapter_converts_mssql_values():
    adapter = make_oracle_adapter()

    def spec(target, source="", nullable=True):
        return MssqlColumnSpec("c", target, nullable, source_type=source)

    assert adapter(None, spec("NUMBER(10)")) is None
    assert adapter(True, spec("NUMBER(1)", "bit")) == 1
    assert adapter(False, spec("NUMBER(1)", "bit")) == 0
    assert adapter(dt.time(13, 5, 7), spec("VARCHAR2(32)", "time")) == "13:05:07"
    assert adapter(uuid.UUID("12345678-1234-5678-1234-567812345678"), spec("VARCHAR2(36)", "uniqueidentifier")) == (
        "12345678-1234-5678-1234-567812345678"
    )
    assert adapter("", spec("VARCHAR2(10 CHAR)", "varchar")) is None
    with pytest.raises(ValueError, match="empty string"):
        adapter("", spec("VARCHAR2(10 CHAR)", "varchar", nullable=False))


def test_mysql_adapter_converts_mssql_values():
    adapter = make_mysql_adapter()

    def spec(mysql_type, source=""):
        return MssqlMysqlColumnSpec("c", mysql_type, True, None, False, source_type=source)

    assert adapter(True, spec("TINYINT(1)", "bit")) == 1
    assert adapter(uuid.UUID(int=1), spec("CHAR(36)", "uniqueidentifier")) == str(uuid.UUID(int=1))
    assert adapter(Decimal("1.50"), spec("DECIMAL(5,2)", "decimal")) == Decimal("1.50")
    aware = dt.datetime(2024, 1, 2, 3, 4, 5, tzinfo=dt.timezone.utc)
    assert adapter(aware, spec("DATETIME(6)", "datetimeoffset")) == aware.replace(tzinfo=None)


def test_mssql_rows_copy_into_oracle():
    report = assess_mssql_to_sql(
        _Rows({"orders": ORDERS}),
        _oracle_target,
        target_kind="oracle",
        **_options(expected_database="ORCLPDB1"),
    )
    plan = build_pg_sql_plan(
        report, scope=SCOPE_SCHEMA_AND_DATA, strategy=STRATEGY_SKIP, batch_size=100, statement_timeout_ms=0
    )
    target = _Target()

    def fetch(_table, _columns, _batch, _cancel):
        yield [(1, "first", True), (2, "second", False)]

    result = start_pg_sql_migration(
        plan,
        confirmed=True,
        operator="tester",
        fetch_batches=fetch,
        target=target,
        count_source=lambda _name: 2,
        cancel=threading.Event(),
    )
    assert result.status == "Completed and verified", result.summary
    assert "SQL Server source" in result.summary
    assert any("CREATE TABLE" in sql.upper() for sql in target.statements)
    assert target.batches == [[(1, "first", 1), (2, "second", 0)]]


def test_mssql_rows_copy_into_mysql():
    report = assess_mssql_to_mysql(_Rows({"orders": ORDERS}), _mysql_target, **_options())
    plan = build_pg_mysql_plan(
        report, scope=SCOPE_SCHEMA_AND_DATA, strategy=STRATEGY_SKIP, batch_size=100, statement_timeout_ms=0
    )
    target = _Target()

    def fetch(_table, _columns, _batch, _cancel):
        yield [(1, "first", True), (2, "second", False)]

    result = start_pg_mysql_migration(
        plan,
        confirmed=True,
        operator="tester",
        fetch_batches=fetch,
        target=target,
        count_source=lambda _name: 2,
        cancel=threading.Event(),
    )
    assert result.status == "Completed and verified", result.summary
    assert "SQL Server source" in result.summary
    assert any("CREATE TABLE" in sql.upper() for sql in target.statements)
    assert target.batches == [[(1, "first", 1), (2, "second", 0)]]


def test_mongo_precheck_and_documents_from_mssql():
    tables = {
        "orders": (
            [
                {"column_name": "id", "data_type": "int", "is_nullable": "NO", "is_identity": 1},
                {"column_name": "paid", "data_type": "bit", "is_nullable": "YES", "is_identity": 0},
                {"column_name": "code", "data_type": "uniqueidentifier", "is_nullable": "YES", "is_identity": 0},
            ],
            ["id"],
        )
    }
    source = _Rows(tables)
    spec = load_mssql_collection(source, "orders")
    assert not spec.blocked
    assert spec.primary_key == ["id"]
    assert spec.column_types["paid"] == "bit"

    doc = mssql_document(spec, (7, True, uuid.UUID(int=2)))
    assert doc["_id"] == 7
    assert doc["paid"] is True
    assert isinstance(doc["code"], str)

    assert mongo_value("bit", 0) is False
    assert mongo_value("time", dt.time(1, 2, 3)) == "01:02:03"

    report = assess_mssql_to_mongo(
        source,
        list_databases=lambda: ["shop_copy"],
        list_collections=lambda _db: [],
        get_version=lambda: "7.0.0",
        **_options(),
    )
    assert report.ready, report.stop_reason
    assert report.engine == "mssql_to_mongodb"
    plan = build_pg_mongo_plan(
        report, scope=SCOPE_SCHEMA_AND_DATA, strategy=STRATEGY_SKIP, batch_size=100, statement_timeout_ms=0
    )
    assert plan.engine == "mssql_to_mongodb"

    class Session:
        def __init__(self):
            self.docs = []

        def drop_collection(self, name):
            pass

        def ensure_collection(self, name):
            pass

        def insert_many(self, name, documents):
            self.docs.extend(documents)

        def count(self, name):
            return len(self.docs)

    session = Session()
    result = start_pg_mongo_migration(
        plan,
        confirmed=True,
        operator="tester",
        fetch_batches=lambda *_a: iter([[(1, True, uuid.UUID(int=1))]]),
        target=session,
        count_source=lambda _n: 1,
        cancel=threading.Event(),
    )
    assert result.status == "Completed and verified", result.summary
    assert "SQL Server source" in result.summary
    assert session.docs and session.docs[0]["_id"] == 1
