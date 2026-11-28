"""MySQL / MariaDB to SQL Server, Oracle, and MongoDB mapping, checks, and copy path."""

from __future__ import annotations

import datetime as dt
import threading
from decimal import Decimal

import pytest

from backend.services.mysql_out_migration.mapping import (
    make_sql_adapter,
    map_mysql_column,
    mongo_value,
)
from backend.services.mysql_out_migration.precheck import (
    assess_mysql_to_mongo,
    assess_mysql_to_sql,
    is_mysql_outbound,
    mysql_document,
)
from backend.services.mysql_out_migration.schema import (
    MysqlColumnSpec,
    load_mysql_collection,
    load_mysql_table,
)
from backend.services.mysql_out_migration.source import (
    count_sql,
    make_count_source,
    make_fetch_batches,
    quote_mysql,
)
from backend.services.pg_migration.precheck import SCOPE_SCHEMA, SCOPE_SCHEMA_AND_DATA, STRATEGY_SKIP
from backend.services.pg_mongo_migration.workflow import build_pg_mongo_plan, start_pg_mongo_migration
from backend.services.pg_sql_migration.engine import run_pg_sql_migration
from backend.services.pg_sql_migration.schema import TableSpec
from backend.services.pg_sql_migration.workflow import build_pg_sql_plan, start_pg_sql_migration


def col(data_type, column_type=None, **extra):
    row = {"data_type": data_type, "column_type": column_type or data_type}
    row.update(extra)
    return row


def test_mysql_types_map_to_sql_server():
    cases = [
        (col("tinyint", "tinyint(1)"), "SMALLINT"),
        (col("int", "int"), "INT"),
        (col("int", "int unsigned"), "BIGINT"),
        (col("bigint", "bigint unsigned"), "DECIMAL(20,0)"),
        (col("decimal", numeric_precision=10, numeric_scale=2), "DECIMAL(10,2)"),
        (col("double"), "FLOAT"),
        (col("float"), "REAL"),
        (col("bit", "bit(1)", numeric_precision=1), "BIT"),
        (col("bit", "bit(8)", numeric_precision=8), "BIGINT"),
        (col("datetime", datetime_precision=0), "DATETIME2(0)"),
        (col("timestamp", datetime_precision=6), "DATETIME2(6)"),
        (col("time", datetime_precision=0), "TIME(0)"),
        (col("year"), "SMALLINT"),
        (col("char", character_maximum_length=3), "NCHAR(3)"),
        (col("varchar", character_maximum_length=100), "NVARCHAR(100)"),
        (col("varchar", character_maximum_length=16000), "NVARCHAR(MAX)"),
        (col("longtext"), "NVARCHAR(MAX)"),
        (col("json"), "NVARCHAR(MAX)"),
        (col("enum", "enum('a','b')"), "NVARCHAR(255)"),
        (col("varbinary", character_maximum_length=16), "VARBINARY(16)"),
        (col("longblob"), "VARBINARY(MAX)"),
    ]
    for column, expected in cases:
        mapped, _note, error = map_mysql_column("mssql", column)
        assert error is None, column
        assert mapped == expected, column


def test_mysql_types_map_to_oracle():
    cases = [
        (col("tinyint"), "NUMBER(5)"),
        (col("int", "int"), "NUMBER(10)"),
        (col("bigint", "bigint"), "NUMBER(19)"),
        (col("bigint", "bigint unsigned"), "NUMBER(20)"),
        (col("decimal", numeric_precision=12, numeric_scale=4), "NUMBER(12,4)"),
        (col("double"), "BINARY_DOUBLE"),
        (col("bit", "bit(1)", numeric_precision=1), "NUMBER(1)"),
        (col("datetime", datetime_precision=3), "TIMESTAMP(3)"),
        (col("date"), "DATE"),
        (col("time"), "VARCHAR2(32)"),
        (col("varchar", character_maximum_length=50), "VARCHAR2(50 CHAR)"),
        (col("varchar", character_maximum_length=9000), "CLOB"),
        (col("text"), "CLOB"),
        (col("json"), "CLOB"),
        (col("binary", character_maximum_length=16), "RAW(16)"),
        (col("blob"), "BLOB"),
    ]
    for column, expected in cases:
        mapped, _note, error = map_mysql_column("oracle", column)
        assert error is None, column
        assert mapped == expected, column


def test_unmappable_mysql_types_are_blocked():
    for kind in ("mssql", "oracle"):
        _, _, error = map_mysql_column(kind, col("geometry"))
        assert error and "cannot be mapped" in error
        _, _, error = map_mysql_column(kind, col("decimal", numeric_precision=65, numeric_scale=30))
        assert error and "38" in error


def test_value_adapter_converts_mysql_driver_values():
    mssql = make_sql_adapter("mssql")
    oracle = make_sql_adapter("oracle")

    def spec(target, source="", nullable=True):
        return MysqlColumnSpec("c", target, nullable, source_type=source)

    assert mssql(None, spec("INT")) is None
    assert mssql(dt.timedelta(hours=13, minutes=5, seconds=7), spec("TIME(0)", "time")) == dt.time(13, 5, 7)
    with pytest.raises(ValueError, match="outside the SQL Server TIME range"):
        mssql(dt.timedelta(hours=30), spec("TIME(0)", "time"))
    assert oracle(dt.timedelta(hours=30, minutes=1), spec("VARCHAR2(32)", "time")) == "30:01:00"
    assert mssql(b"\x01", spec("BIT", "bit")) == 1
    assert mssql(0, spec("BIT", "bit")) == 0
    assert oracle(b"\x00\x05", spec("NUMBER(19)", "bit")) == 5
    assert mssql({"b", "a"}, spec("NVARCHAR(1000)", "set")) == "a,b"
    assert mssql(b"caf\xc3\xa9", spec("NVARCHAR(10)", "varchar")) == "café"
    assert mssql(b"\x00\x01", spec("VARBINARY(MAX)", "blob")) == b"\x00\x01"
    assert mssql("0000-00-00", spec("DATE", "date")) is None
    with pytest.raises(ValueError, match="zero date"):
        mssql("0000-00-00", spec("DATE", "date", nullable=False))
    assert oracle("", spec("VARCHAR2(10 CHAR)", "varchar")) is None
    with pytest.raises(ValueError, match="empty string"):
        oracle("", spec("VARCHAR2(10 CHAR)", "varchar", nullable=False))
    assert mssql("", spec("NVARCHAR(10)", "varchar", nullable=False)) == ""
    assert mssql(Decimal("1.50"), spec("DECIMAL(5,2)", "decimal")) == Decimal("1.50")
    with pytest.raises(ValueError, match="not valid UTF-8"):
        mssql(b"\xff\xfe", spec("NVARCHAR(10)", "varchar"))


def test_mongo_values_follow_mysql_types():
    assert mongo_value("bit1", b"\x01") is True
    assert mongo_value("bit1", 0) is False
    assert mongo_value("bit", b"\x00\x07") == 7
    assert mongo_value("json", '{"a": [1, 2]}') == {"a": [1, 2]}
    assert mongo_value("json", "not json") == "not json"
    assert mongo_value("set", "a,b") == ["a", "b"]
    assert mongo_value("set", {"b", "a"}) == ["a", "b"]
    assert mongo_value("time", dt.timedelta(hours=26)) == "26:00:00"
    assert mongo_value("date", "0000-00-00") is None
    assert mongo_value("year", 2024) == 2024


class _Rows:
    """Answers information_schema queries for a fake MySQL database."""

    def __init__(self, tables):
        self.tables = tables  # name -> (columns, primary_key)

    def __call__(self, sql):
        text = sql.lower()
        if "version()" in text:
            return [{"version": "8.0.36", "database_name": "shop"}]
        if "from information_schema.tables" in text:
            return [{"table_name": name} for name in self.tables]
        for name, (columns, primary_key) in self.tables.items():
            if f"table_name = '{name.lower()}'" in text:
                if "key_column_usage" in text:
                    return [{"column_name": key} for key in primary_key]
                return columns
        return []


ORDERS = (
    [
        {"column_name": "id", "data_type": "int", "column_type": "int unsigned", "is_nullable": "NO", "extra": "auto_increment"},
        {"column_name": "note", "data_type": "varchar", "column_type": "varchar(40)", "character_maximum_length": 40, "is_nullable": "YES", "extra": ""},
        {"column_name": "paid", "data_type": "bit", "column_type": "bit(1)", "numeric_precision": 1, "is_nullable": "YES", "extra": ""},
    ],
    ["id"],
)


def test_load_table_builds_identity_and_primary_key():
    spec = load_mysql_table("mssql", _Rows({"orders": ORDERS}), "orders")
    assert not spec.blocked
    assert [c.target_type for c in spec.columns] == ["BIGINT", "NVARCHAR(40)", "BIT"]
    assert spec.columns[0].identity and spec.primary_key == ["id"]
    assert spec.columns[2].source_type == "bit"
    assert any("AUTO_INCREMENT" in item for item in spec.conversions)


def test_load_table_blocks_unsafe_tables():
    geometry = ([{"column_name": "g", "data_type": "geometry", "column_type": "geometry", "is_nullable": "YES", "extra": ""}], [])
    assert "was not mapped" in load_mysql_table("oracle", _Rows({"places": geometry}), "places").blocked
    text_key = (
        [{"column_name": "k", "data_type": "text", "column_type": "text", "is_nullable": "NO", "extra": ""}],
        ["k"],
    )
    blocked = load_mysql_table("mssql", _Rows({"tags": text_key}), "tags").blocked
    assert "primary key" in blocked
    two_auto = (
        [
            {"column_name": "a", "data_type": "int", "column_type": "int", "is_nullable": "NO", "extra": "auto_increment"},
            {"column_name": "b", "data_type": "int", "column_type": "int", "is_nullable": "NO", "extra": "auto_increment"},
        ],
        ["a", "b"],
    )
    assert "more than one" in load_mysql_table("mssql", _Rows({"t": two_auto}), "t").blocked
    assert "has no columns" in load_mysql_table("mssql", _Rows({}), "ghost").blocked
    assert "longer than" in load_mysql_table("mssql", _Rows({}), "x" * 200).blocked


def _target_query(sql):
    text = sql.lower()
    if "@@version" in text:
        return [{"version": "Microsoft SQL Server 2019", "database_name": "master"}]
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


def test_precheck_accepts_mysql_source_for_sql_server():
    report = assess_mysql_to_sql(_Rows({"orders": ORDERS}), _target_query, target_kind="mssql", **_options())
    assert report.ready, report.stop_reason
    assert report.engine == "mysql_to_mssql"
    assert report.source_label == "MySQL"
    assert report.tables == ["orders"]
    assert report.dest_will_create
    plan = build_pg_sql_plan(report, scope=SCOPE_SCHEMA_AND_DATA, strategy=STRATEGY_SKIP, batch_size=100, statement_timeout_ms=0)
    assert "MySQL to SQL Server" in plan.text
    assert "public tables" not in plan.text
    assert plan.engine == "mysql_to_mssql"


def test_precheck_blocks_wrong_source_and_missing_database():
    def postgres(sql):
        return [{"version": "PostgreSQL 16", "database_name": "shop"}]

    report = assess_mysql_to_sql(postgres, _target_query, target_kind="mssql", **_options())
    assert not report.ready and "not MySQL" in report.stop_reason

    def no_database(sql):
        return [{"version": "8.0.36", "database_name": None}]

    report = assess_mysql_to_sql(no_database, _target_query, target_kind="mssql", **_options())
    assert not report.ready and "No MySQL database is selected" in report.stop_reason

    report = assess_mysql_to_sql(
        _Rows({"orders": ORDERS}), _target_query, target_kind="mssql", **_options(selected_tables=["missing"])
    )
    assert not report.ready and "not base tables" in report.stop_reason


def test_precheck_accepts_mysql_source_for_oracle():
    def oracle_target(sql):
        text = sql.lower()
        if "v$version" in text:
            return [{"version": "Oracle Database 19c", "database_name": "APP"}]
        return []

    report = assess_mysql_to_sql(
        _Rows({"orders": ORDERS}), oracle_target, target_kind="oracle", **_options(expected_database="ORCLPDB1")
    )
    assert report.ready, report.stop_reason
    assert report.engine == "mysql_to_oracle"
    assert all("public tables" not in item.summary for item in report.checks)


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


def test_mysql_rows_copy_into_sql_server_with_the_mysql_adapter():
    report = assess_mysql_to_sql(_Rows({"orders": ORDERS}), _target_query, target_kind="mssql", **_options())
    plan = build_pg_sql_plan(report, scope=SCOPE_SCHEMA_AND_DATA, strategy=STRATEGY_SKIP, batch_size=100, statement_timeout_ms=0)
    target = _Target()

    def fetch(_table, _columns, _batch, _cancel):
        yield [(1, "first", b"\x01"), (2, "", b"\x00")]

    result = start_pg_sql_migration(
        plan, confirmed=True, operator="tester", fetch_batches=fetch, target=target,
        count_source=lambda _name: 2, cancel=threading.Event(),
    )
    assert result.status == "Completed and verified", result.summary
    assert "MySQL source" in result.summary
    assert any(sql.startswith("CREATE TABLE [orders]") for sql in target.statements)
    assert any("IDENTITY_INSERT [orders] ON" in sql for sql in target.statements)
    assert target.batches == [[(1, "first", 1), (2, "", 0)]]


def test_a_bad_mysql_value_stops_the_table_with_a_clear_message():
    spec = TableSpec(
        "t",
        columns=[MysqlColumnSpec("d", "DATE", False, source_type="date")],
        primary_key=[],
    )
    target = _Target()
    result = run_pg_sql_migration(
        [spec], [], target_kind="mssql", scope=SCOPE_SCHEMA_AND_DATA, strategy=STRATEGY_SKIP,
        batch_size=10, fetch_batches=lambda *_a: iter([[("0000-00-00",)]]), target=target,
        count_source=lambda _n: 1, cancel=threading.Event(), migration_id="m1",
        source_label="MySQL", adapter=make_sql_adapter("mssql"),
    )
    assert result.status in {"Failed", "Partially completed"}
    assert "zero date" in result.summary or any("zero date" in item.detail for item in result.outcomes)


def test_mongo_precheck_and_documents_from_mysql():
    tables = {
        "orders": (
            [
                {"column_name": "id", "data_type": "int", "column_type": "int", "is_nullable": "NO", "extra": "auto_increment"},
                {"column_name": "paid", "data_type": "bit", "column_type": "bit(1)", "numeric_precision": 1, "is_nullable": "YES", "extra": ""},
                {"column_name": "meta", "data_type": "json", "column_type": "json", "is_nullable": "YES", "extra": ""},
                {"column_name": "tags", "data_type": "set", "column_type": "set('a','b')", "is_nullable": "YES", "extra": ""},
            ],
            ["id"],
        )
    }
    spec = load_mysql_collection(_Rows(tables), "orders")
    assert spec.column_types == {"id": "int", "paid": "bit1", "meta": "json", "tags": "set"}
    document = mysql_document(spec, (7, b"\x01", '{"k": 1}', "a,b"))
    assert document == {"id": 7, "paid": True, "meta": {"k": 1}, "tags": ["a", "b"], "_id": 7}

    report = assess_mysql_to_mongo(
        _Rows(tables),
        list_databases=lambda: ["admin"],
        list_collections=lambda _db: [],
        get_version=lambda: "7.0.0",
        **_options(),
    )
    assert report.ready, report.stop_reason
    assert report.engine == "mysql_to_mongodb" and report.dest_will_create
    plan = build_pg_mongo_plan(report, scope=SCOPE_SCHEMA_AND_DATA, strategy=STRATEGY_SKIP, batch_size=100, statement_timeout_ms=0)
    assert "MySQL to MongoDB" in plan.text and "public table" not in plan.text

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
        plan, confirmed=True, operator="tester",
        fetch_batches=lambda *_a: iter([[(1, b"\x00", "{}", "")]]), target=session,
        count_source=lambda _n: 1, cancel=threading.Event(),
    )
    assert result.status == "Completed and verified", result.summary
    assert "MySQL source" in result.summary
    assert session.docs == [{"id": 1, "paid": False, "meta": {}, "tags": [], "_id": 1}]


def test_mongo_blocks_geometry_columns():
    geometry = ([{"column_name": "g", "data_type": "point", "column_type": "point", "is_nullable": "YES", "extra": ""}], [])
    assert "cannot be stored" in load_mysql_collection(_Rows({"p": geometry}), "p").blocked


def test_source_helpers_quote_and_stream():
    assert quote_mysql("a`b") == "`a``b`"
    assert count_sql("orders") == "SELECT COUNT(*) AS row_count FROM `orders`"
    with pytest.raises(ValueError):
        quote_mysql("")

    class Cursor:
        def __init__(self, connection):
            self.connection = connection
            self.sql = None
            self.params = None
            self.closed = False

        def execute(self, sql, params=None):
            self.sql = sql
            self.params = params
            self.connection.statements.append((sql, params))

        def fetchall(self):
            return self.connection.chunk_rows.pop(0)

        def close(self):
            self.closed = True

    class Connection:
        def __init__(self):
            self.statements = []
            self.chunk_rows = [[(1, "a")], [(2, "b")], []]
            self.cursors = []

        def cursor(self):
            cursor = Cursor(self)
            self.cursors.append(cursor)
            return cursor

    connection = Connection()
    fetch = make_fetch_batches(connection)
    assert any("wait_timeout" in str(sql) for sql, _params in connection.statements)
    batches = list(fetch("orders", ["id", "name"], 1, threading.Event()))
    assert batches == [[(1, "a")], [(2, "b")]]
    assert connection.statements[-3][0] == "SELECT `id`, `name` FROM `orders` LIMIT %s OFFSET %s"
    assert connection.statements[-3][1] == (1, 0)
    assert connection.statements[-2][1] == (1, 1)
    assert connection.cursors[-1].closed
    assert make_count_source(lambda _sql: [{"row_count": 5}])("orders") == 5
    assert make_count_source(lambda _sql: [{"ROW_COUNT": "7"}])("orders") == 7


def test_mysql_fetch_batches_reconnects_after_lost_connection():
    from backend.services.mysql_out_migration.source import make_fetch_batches

    class LostConnection(Exception):
        errno = 2013

    class Cursor:
        def __init__(self, connection):
            self.connection = connection

        def execute(self, sql, params=None):
            if "wait_timeout" in str(sql) or "net_" in str(sql) or "interactive_timeout" in str(sql):
                return
            if params == (1, 0) and self.connection.fail_once:
                self.connection.fail_once = False
                raise LostConnection("2013: Lost connection to MySQL server during query")
            self.connection.calls.append(params)
            self.rows = {(1, 0): [(1,)], (1, 1): [(2,)], (1, 2): []}.get(params, [])

        def fetchall(self):
            return list(getattr(self, "rows", []))

        def close(self):
            pass

    class Connection:
        def __init__(self):
            self.fail_once = True
            self.calls = []
            self.reconnects = 0

        def cursor(self):
            return Cursor(self)

        def reconnect(self, attempts=3, delay=1):
            self.reconnects += 1

    connection = Connection()
    batches = list(make_fetch_batches(connection)("orders", ["id"], 1, threading.Event()))
    assert batches == [[(1,)], [(2,)]]
    assert connection.reconnects == 1
    assert connection.calls == [(1, 0), (1, 1), (1, 2)]


def test_is_mysql_outbound_matches_registered_targets():
    assert is_mysql_outbound("mysql", "mssql")
    assert is_mysql_outbound("MySQL", "oracle")
    assert is_mysql_outbound("mysql", "mongodb")
    assert not is_mysql_outbound("mysql", "postgresql")
    assert not is_mysql_outbound("postgresql", "mssql")
