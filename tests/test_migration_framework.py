"""Unit tests for the shared migration registry and discovery helpers."""

from __future__ import annotations

from backend.services.migration_framework.discovery import list_accessible_databases
from backend.services.migration_framework.registry import (
    implemented_pairs,
    pair_capability,
    servers_matching_type,
    source_types,
    target_types_for,
    unsupported_pair_reason,
)
from desktop.pg_migration_flow import (
    SOURCE_TYPES,
    TARGET_TYPES,
    pair_summary,
    servers_for_type,
    unsupported_migration_reason,
)


class _Server:
    def __init__(self, name: str, db_type: str) -> None:
        self.name = name
        self.db_type = db_type


def test_only_implemented_pairs_are_registered():
    pairs = {(item.source, item.target) for item in implemented_pairs()}
    assert ("postgresql", "postgresql") in pairs
    assert ("postgresql", "mysql") in pairs
    assert ("postgresql", "mssql") in pairs
    assert ("postgresql", "oracle") in pairs
    assert ("postgresql", "mongodb") in pairs
    assert ("mysql", "postgresql") in pairs
    assert ("mssql", "postgresql") in pairs
    assert ("oracle", "postgresql") in pairs
    assert ("mongodb", "postgresql") in pairs
    assert source_types()[0] == "postgresql"
    assert SOURCE_TYPES == source_types()
    assert "mysql" in source_types() and "mongodb" in source_types() and "mssql" in source_types() and "oracle" in source_types()
    assert target_types_for("postgresql") == ("postgresql", "mysql", "mssql", "oracle", "mongodb")
    assert target_types_for("mysql") == ("postgresql", "mssql", "oracle", "mongodb")
    assert target_types_for("mssql") == ("postgresql", "mysql", "oracle", "mongodb")
    assert pair_capability("mysql", "mssql").engine == "mysql_to_mssql"
    assert pair_capability("mysql", "oracle").engine == "mysql_to_oracle"
    assert pair_capability("mysql", "mongodb").engine == "mysql_to_mongodb"
    assert pair_capability("mssql", "mysql").engine == "mssql_to_mysql"
    assert pair_capability("mssql", "oracle").engine == "mssql_to_oracle"
    assert pair_capability("mssql", "mongodb").engine == "mssql_to_mongodb"
    assert target_types_for("mongodb") == ("postgresql", "mysql", "mssql", "oracle")
    assert target_types_for("oracle") == ("postgresql", "mysql", "mssql", "mongodb")
    assert pair_capability("mongodb", "mysql").engine == "mongodb_to_mysql"
    assert pair_capability("mongodb", "mssql").engine == "mongodb_to_mssql"
    assert pair_capability("mongodb", "oracle").engine == "mongodb_to_oracle"
    assert pair_capability("oracle", "mysql").engine == "oracle_to_mysql"
    assert pair_capability("oracle", "mssql").engine == "oracle_to_mssql"
    assert pair_capability("oracle", "mongodb").engine == "oracle_to_mongodb"
    assert TARGET_TYPES == ("postgresql", "mysql", "mssql", "oracle", "mongodb")


def test_pair_capability_reports_limitations():
    pg = pair_capability("postgresql", "postgresql")
    mysql = pair_capability("PostgreSQL", "MySQL")
    assert pg is not None and pg.implemented
    assert mysql is not None and mysql.implemented
    assert pg.views is False
    assert mysql.type_conversion is True
    assert mysql.views is False
    assert mysql.programmable_objects is False
    assert "MySQL DDL commits immediately" in mysql.summary()
    inbound = pair_capability("mysql", "postgresql")
    mongo = pair_capability("mongodb", "postgresql")
    mssql = pair_capability("postgresql", "mssql")
    oracle = pair_capability("postgresql", "oracle")
    assert inbound is not None and inbound.engine == "mysql_to_postgresql"
    assert mongo is not None and "JSONB" in mongo.summary()
    assert mssql is not None and mssql.engine == "postgresql_to_mssql"
    assert oracle is not None and oracle.engine == "postgresql_to_oracle"
    outbound_mongo = pair_capability("postgresql", "mongodb")
    assert outbound_mongo is not None and outbound_mongo.engine == "postgresql_to_mongodb"


def test_unsupported_pairs_are_blocked_with_an_explanation():
    assert unsupported_pair_reason("mssql", "oracle") is None
    assert unsupported_pair_reason("mssql", "mysql") is None
    assert unsupported_pair_reason("mssql", "mongodb") is None
    mongo = unsupported_pair_reason("mongodb", "mongodb")
    redis = unsupported_pair_reason("redis", "postgresql")
    same_engine = unsupported_pair_reason("oracle", "oracle")
    assert unsupported_pair_reason("mysql", "postgresql") is None
    assert unsupported_pair_reason("oracle", "mssql") is None
    assert unsupported_pair_reason("mongodb", "mysql") is None
    assert mongo and "MongoDB" in mongo and "not treated as a relational" in mongo
    assert redis and "Redis keys are not mapped" in redis
    assert same_engine and "oracle-to-oracle" in same_engine
    assert unsupported_migration_reason("postgresql", "mysql") is None
    assert unsupported_migration_reason("postgresql", "mssql") is None
    assert unsupported_migration_reason("postgresql", "oracle") is None
    assert unsupported_migration_reason("postgresql", "mongodb") is None
    assert "postgresql to mysql" in pair_summary("postgresql", "mysql").lower()
    assert "not implemented" in pair_summary("sqlite", "postgresql")


def test_saved_servers_filter_by_stored_type_not_display_name():
    servers = [
        _Server("mysql-prod", "postgresql"),
        _Server("postgres", "postgresql"),
        _Server("app", "mysql"),
        _Server("Maria", "mariadb"),
        _Server("docs", "mongodb"),
    ]
    postgres = servers_matching_type(servers, "postgresql")
    mysql = servers_for_type(servers, "mysql")
    assert [item.name for item in postgres] == ["mysql-prod", "postgres"]
    assert [item.name for item in mysql] == ["app", "Maria"]
    assert servers_matching_type(servers, "mongodb")[0].name == "docs"
    assert servers_matching_type(servers, "oracle") == []


def test_list_accessible_databases_skips_system_catalogs():
    def pg(_sql: str):
        return [
            {"name": "postgres"},
            {"name": "template0"},
            {"name": "template1"},
            {"name": "app"},
        ]

    def mysql(_sql: str):
        return [
            {"Database": "mysql"},
            {"Database": "information_schema"},
            {"Database": "employees"},
            {"Database": "sys"},
        ]

    def broken(_sql: str):
        raise RuntimeError("disconnected")

    assert list_accessible_databases("postgresql", pg) == ["postgres", "app"]
    assert list_accessible_databases("mysql", mysql) == ["employees"]
    assert list_accessible_databases("mongodb", pg) == []
    assert list_accessible_databases("postgresql", broken) == []


def test_oracle_database_list_is_containers_not_the_schema():
    def query(sql: str):
        if "CURRENT_SCHEMA" in sql:
            return [{"name": "BANKING"}]
        if "v$containers" in sql:
            return [{"name": "CDB$ROOT"}, {"name": "PDB$SEED"}, {"name": "BANKDB"}]
        raise AssertionError(sql)

    assert list_accessible_databases("oracle", query) == ["CDB$ROOT", "PDB$SEED", "BANKDB"]
    assert "BANKING" not in list_accessible_databases("oracle", query)


def test_postgresql_connector_falls_back_to_disable_not_require_when_prefer_fails(monkeypatch):
    import types

    from backend.connectors.base import ConnectionInfo
    from backend.connectors.postgresql import PostgreSQLConnector

    tried: list[str] = []

    def connect(**kwargs):
        tried.append(str(kwargs.get("sslmode")))
        raise RuntimeError(f"server does not support SSL, but SSL was required ({kwargs.get('sslmode')})")

    fake = types.SimpleNamespace(
        connect=connect,
        extras=types.SimpleNamespace(RealDictCursor=object),
    )
    monkeypatch.setitem(__import__("sys").modules, "psycopg2", fake)
    monkeypatch.setitem(__import__("sys").modules, "psycopg2.extras", fake.extras)

    connector = PostgreSQLConnector(
        ConnectionInfo(
            host="127.0.0.1",
            port=5432,
            database="postgres",
            username="postgres",
            password="x",
            ssl_mode="prefer",
        )
    )
    try:
        connector._connect()
    except Exception:
        pass
    assert tried == ["prefer", "allow", "disable"]
    assert "require" not in tried


def test_postgresql_connector_uses_disable_first_over_ssh_tunnel(monkeypatch):
    import types

    from backend.connectors.base import ConnectionInfo
    from backend.connectors.postgresql import PostgreSQLConnector

    tried: list[str] = []

    def connect(**kwargs):
        tried.append(str(kwargs.get("sslmode")))
        raise RuntimeError("rejected")

    fake = types.SimpleNamespace(
        connect=connect,
        extras=types.SimpleNamespace(RealDictCursor=object),
    )
    monkeypatch.setitem(__import__("sys").modules, "psycopg2", fake)
    monkeypatch.setitem(__import__("sys").modules, "psycopg2.extras", fake.extras)

    connector = PostgreSQLConnector(
        ConnectionInfo(
            host="127.0.0.1",
            port=51780,
            database="postgres",
            username="postgres",
            password="x",
            ssl_mode="disable",
            extra_options={"ssh_enabled": True, "db_host": "192.168.1.159", "db_port": 5432},
        )
    )
    try:
        connector._connect()
    except Exception:
        pass
    assert tried[0] == "disable"
    assert "require" not in tried


def test_destination_copy_is_named_from_the_source_and_not_a_saved_default():
    from backend.services.migration_framework.destination import (
        create_mysql_destination,
        destination_copy_name,
        destination_identity_error,
        destination_name_error,
        mysql_destination_exists,
        server_probe_database,
    )

    assert destination_copy_name("postgres", "mysql") == "postgres"
    assert destination_copy_name("sales-app", "mysql") == "sales_app"
    assert destination_copy_name("mysql", "mysql") == "mysql_copy"
    assert destination_copy_name("postgres", "postgresql") == "postgres"
    assert destination_copy_name("sales-app", "mssql") == "sales_app"
    assert destination_copy_name("master", "mssql") == "master_copy"
    assert destination_name_error("employees", "mysql") is None
    assert destination_name_error("app_copy", "mssql") is None
    assert destination_name_error("master", "mssql") is not None
    assert destination_name_error("orclpdb1", "oracle") is None
    assert destination_name_error("postgres", "oracle") is not None
    # Never map a PostgreSQL source DB name into Oracle service/SID.
    assert destination_copy_name("company_db", "oracle") == ""
    assert destination_copy_name("sales-app", "oracle") == ""
    assert destination_copy_name("sales-app", "mongodb") == "sales_app"
    assert destination_copy_name("admin", "mongodb") == "admin_copy"
    assert destination_name_error("shop_copy", "mongodb") is None
    assert destination_name_error("admin", "mongodb") is not None
    assert destination_name_error("sys", "mysql") is not None
    assert destination_name_error("", "mysql") is not None
    assert server_probe_database("mysql") == ""
    assert server_probe_database("postgresql") == "postgres"
    assert server_probe_database("mssql") == "master"
    assert server_probe_database("mongodb") == ""
    assert destination_identity_error("postgres", "", dest_exists=False) is None
    assert destination_identity_error("postgres", "employees", dest_exists=True, discovered=["employees"]) is not None
    assert destination_identity_error("postgres", "", dest_exists=True, discovered=["postgres", "app"]) is None

    created = []
    assert mysql_destination_exists(lambda _sql: [{"Database": "app"}], "postgres") is False
    assert mysql_destination_exists(lambda _sql: [{"Database": "postgres"}], "postgres") is True
    create_mysql_destination(created.append, "postgres")
    assert created == ["CREATE DATABASE IF NOT EXISTS `postgres` CHARACTER SET utf8mb4 COLLATE utf8mb4_unicode_ci"]


def test_changing_target_type_changes_the_plan_key():
    from desktop.pg_migration_flow import MigrationFormState

    postgres = MigrationFormState(
        source_type="postgresql",
        source_server="postgres · postgresql",
        source_database="postgres",
        target_type="postgresql",
        target_server="postgres · postgresql",
        target_database="postgres",
        scope="Schema and data",
        strategy="Skip existing tables",
        tables="",
        batch_size="1000",
        timeout_ms="0",
    )
    mysql = MigrationFormState(
        source_type="postgresql",
        source_server="postgres · postgresql",
        source_database="postgres",
        target_type="mysql",
        target_server="mysql · mysql",
        target_database="app",
        scope="Schema and data",
        strategy="Skip existing tables",
        tables="",
        batch_size="1000",
        timeout_ms="0",
    )
    assert postgres.plan_key() != mysql.plan_key()
    assert postgres.target_key() != mysql.target_key()
