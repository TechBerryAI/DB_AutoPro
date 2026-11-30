"""Inbound PostgreSQL migration mapping and copy path."""

from __future__ import annotations

import json
import threading

from backend.services.pg_migration.precheck import (
    SCOPE_DATA,
    SCOPE_SCHEMA,
    SCOPE_SCHEMA_AND_DATA,
    STRATEGY_SKIP,
)
from backend.services.to_pg_migration.mapping import (
    adapt_value,
    format_copy_rows,
    map_column,
    mongo_doc_payload,
    quote_pg,
)
from backend.services.to_pg_migration.schema import TableSpec, ColumnSpec, create_table_sql, insert_sql, mongo_spec
from backend.services.to_pg_migration.engine import run_to_pg_migration
from backend.services.to_pg_migration.precheck import assess_to_pg
from backend.services.to_pg_migration.workflow import build_to_pg_plan, start_to_pg_migration


def test_mysql_and_mssql_types_map_into_postgresql():
    pg_type, lossy, error = map_column("mysql", "bigint")
    assert pg_type == "BIGINT" and error is None
    varchar, _note, error = map_column("mysql", "varchar", length=40)
    assert varchar == "VARCHAR(40)" and error is None
    enum_type, lossy, error = map_column("mariadb", "enum")
    assert enum_type == "TEXT" and lossy and error is None
    bit, lossy, error = map_column("mssql", "bit")
    assert bit == "BOOLEAN" and error is None
    xml, lossy, error = map_column("mssql", "xml")
    assert xml == "TEXT" and lossy and error is None
    number, _note, error = map_column("oracle", "number", precision=10, scale=2)
    assert number == "NUMERIC(10,2)" and error is None
    unknown, _note, error = map_column("mysql", "geometry")
    assert unknown is None and "cannot be mapped" in error
    assert quote_pg('ord"ers') == '"ord""ers"'
    assert json.loads(adapt_value({"a": 1}, "JSONB")) == {"a": 1}
    # MySQL SET (e.g. tables_priv.Table_priv) must become TEXT, not a Python set.
    assert adapt_value({"Select", "Insert"}, "TEXT") == "Insert,Select"
    assert adapt_value(frozenset({"Update"}), "TEXT") == "Update"
    set_type, lossy, error = map_column("mysql", "set")
    assert set_type == "TEXT" and lossy and error is None
    assert format_copy_rows([(1, None, "a\tb")]) == "1\t\\N\ta\\tb\n"


def test_mysql_char_keeps_length_and_never_emits_bare_char():
    """PostgreSQL CHAR without length is CHAR(1); employees.dept_no is CHAR(4)."""
    from backend.services.to_pg_migration.schema import load_relational_table

    char4, _note, error = map_column("mysql", "char", length=4)
    assert char4 == "CHAR(4)" and error is None
    from_type, _note, error = map_column("mysql", "char(4)")
    assert from_type == "CHAR(4)" and error is None
    bare, lossy, error = map_column("mysql", "char")
    assert bare == "TEXT" and lossy and error is None
    bare_varchar, lossy, error = map_column("mysql", "varchar")
    assert bare_varchar == "TEXT" and lossy and error is None

    def source_query(sql: str):
        if "information_schema.columns" in sql.lower():
            return [
                {
                    "COLUMN_NAME": "dept_no",
                    "DATA_TYPE": "char",
                    "COLUMN_TYPE": "char(4)",
                    "CHARACTER_MAXIMUM_LENGTH": None,
                    "IS_NULLABLE": "NO",
                    "EXTRA": "",
                },
                {
                    "column_name": "dept_name",
                    "data_type": "varchar",
                    "column_type": "varchar(40)",
                    "character_maximum_length": 40,
                    "is_nullable": "NO",
                    "extra": "",
                },
            ]
        if "key_column_usage" in sql.lower() or "PRIMARY" in sql:
            return [{"COLUMN_NAME": "dept_no"}]
        return []

    spec = load_relational_table("mysql", source_query, "departments")
    assert not spec.blocked
    by_name = {column.name: column.pg_type for column in spec.columns}
    assert by_name["dept_no"] == "CHAR(4)"
    assert by_name["dept_name"] == "VARCHAR(40)"
    assert 'CREATE TABLE "departments"' in create_table_sql(spec)
    assert '"dept_no" CHAR(4)' in create_table_sql(spec)


def test_mongo_collection_becomes_id_and_jsonb():
    spec = mongo_spec("orders")
    sql = create_table_sql(spec)
    assert '"_id" TEXT NOT NULL' in sql
    assert '"doc" JSONB NOT NULL' in sql
    assert "PRIMARY KEY" in sql
    assert insert_sql(spec).startswith('INSERT INTO "orders"')


class _Target:
    def __init__(self):
        self.statements = []
        self.batches = []
        self.commits = 0

    def execute(self, sql, params=None):
        self.statements.append(sql)

    def executemany(self, sql, rows):
        self.batches.append(list(rows))

    def copy_rows(self, table, columns, rows):
        self.batches.append(list(rows))

    def query(self, sql, params=None):
        return [{"row_count": sum(len(batch) for batch in self.batches)}]

    def commit(self):
        self.commits += 1

    def rollback(self):
        pass


def test_mysql_table_copy_inserts_into_postgresql():
    spec = TableSpec(
        "orders",
        columns=[ColumnSpec("id", "INTEGER", False, True), ColumnSpec("note", "TEXT", True)],
        primary_key=["id"],
    )
    target = _Target()

    def fetch(_table, _columns, _batch, _cancel):
        yield [(1, "a"), (2, None)]

    result = run_to_pg_migration(
        [spec], [], scope=SCOPE_SCHEMA_AND_DATA, strategy=STRATEGY_SKIP, batch_size=2,
        fetch_batches=fetch, target=target, count_source=lambda _name: 2,
        cancel=threading.Event(), migration_id="to-pg-1",
    )
    assert result.status == "Completed and verified"
    assert any(sql.startswith('CREATE TABLE "orders"') for sql in target.statements)
    assert target.batches == [[(1, "a"), (2, None)]]


def test_existing_postgresql_table_can_be_skipped():
    spec = TableSpec("orders", columns=[ColumnSpec("id", "INTEGER", False)], primary_key=["id"])
    target = _Target()
    result = run_to_pg_migration(
        [spec], ["orders"], scope=SCOPE_SCHEMA_AND_DATA, strategy=STRATEGY_SKIP, batch_size=10,
        fetch_batches=lambda *_args: iter(()), target=target, count_source=lambda _name: 0,
        cancel=threading.Event(), migration_id="to-pg-skip",
    )
    assert result.status == "Completed with warnings"
    assert result.outcomes[0].action == "skipped"
    assert target.statements == []


def test_precheck_accepts_mongodb_collections_and_builds_a_plan():
    def target_query(sql):
        if "version()" in sql:
            return [{"version": "PostgreSQL 16", "database_name": "app"}]
        return []

    report = assess_to_pg(
        lambda _sql: [],
        target_query,
        source_kind="mongodb",
        scope=SCOPE_SCHEMA,
        selected_tables=None,
        strategy=STRATEGY_SKIP,
        confirm_replace=False,
        accept_unproven_backup=True,
        batch_size=100,
        statement_timeout_ms=0,
        expected_database="app",
        mongo_collections=["orders", "items"],
        source_database="shop",
    )
    assert report.ready
    assert report.tables == ["orders", "items"]
    plan = build_to_pg_plan(report, scope=SCOPE_SCHEMA, strategy=STRATEGY_SKIP, batch_size=100, statement_timeout_ms=0)
    assert "mongodb to PostgreSQL" in plan.text
    started = start_to_pg_migration(
        plan, confirmed=True, operator="tester",
        fetch_batches=lambda *_args: iter(()), target=_Target(),
        count_source=lambda _name: 0, cancel=threading.Event(),
    )
    assert started.status == "Completed and verified"


def test_precheck_rejects_unknown_mongodb_collection_names():
    def target_query(sql):
        if "version()" in sql:
            return [{"version": "PostgreSQL 16", "database_name": "app"}]
        return []

    report = assess_to_pg(
        lambda _sql: [],
        target_query,
        source_kind="mongodb",
        scope=SCOPE_SCHEMA,
        selected_tables=["orders", "nope"],
        strategy=STRATEGY_SKIP,
        confirm_replace=False,
        accept_unproven_backup=True,
        batch_size=100,
        statement_timeout_ms=0,
        expected_database="app",
        mongo_collections=["orders", "items"],
        source_database="shop",
    )
    assert not report.ready
    assert any(
        check.code == "tables" and "nope" in check.summary
        for check in report.checks
    )


def test_data_only_skip_leaves_existing_postgresql_table_unchanged():
    spec = mongo_spec("orders")
    target = _Target()
    result = run_to_pg_migration(
        [spec],
        ["orders"],
        scope=SCOPE_DATA,
        strategy=STRATEGY_SKIP,
        batch_size=10,
        fetch_batches=lambda *_args: iter(()),
        target=target,
        count_source=lambda _name: 0,
        cancel=threading.Event(),
        migration_id="to-pg-data-skip",
    )
    assert result.status == "Completed with warnings"
    assert result.outcomes[0].action == "skipped"
    assert target.statements == []
    assert target.batches == []


def test_mongo_documents_copy_into_jsonb_and_verify_with_exact_count():
    """Simulated Mongo fetch → _id TEXT + doc JSONB, verified with exact count."""
    class FakeObjectId:
        def __str__(self) -> str:
            return "507f1f77bcf86cd799439011"

    docs = [
        {"_id": FakeObjectId(), "sku": "A1", "nested": {"qty": 2}},
        {"_id": "legacy-2", "sku": "B2", "tags": ["x", "y"]},
    ]

    def fetch(_table, _columns, batch_size, _cancel):
        batch = []
        for document in docs:
            batch.append((str(document["_id"]), mongo_doc_payload(document)))
            if len(batch) >= batch_size:
                yield batch
                batch = []
        if batch:
            yield batch

    spec = mongo_spec("orders")
    target = _Target()
    result = run_to_pg_migration(
        [spec],
        [],
        scope=SCOPE_SCHEMA_AND_DATA,
        strategy=STRATEGY_SKIP,
        batch_size=10,
        fetch_batches=fetch,
        target=target,
        count_source=lambda _name: len(docs),
        cancel=threading.Event(),
        migration_id="to-pg-mongo-docs",
    )
    assert result.status == "Completed and verified"
    assert len(target.batches) == 1
    assert len(target.batches[0]) == 2
    first_id, first_doc = target.batches[0][0]
    assert first_id == "507f1f77bcf86cd799439011"
    # adapt_value turns dict into JSON text for JSONB
    assert isinstance(first_doc, str)
    parsed = json.loads(first_doc)
    assert parsed["sku"] == "A1"
    assert parsed["nested"] == {"qty": 2}
    assert parsed["_id"] == "507f1f77bcf86cd799439011"

    payload = mongo_doc_payload({"_id": FakeObjectId(), "ok": True})
    assert payload["_id"] == "507f1f77bcf86cd799439011"
    assert payload["ok"] is True
