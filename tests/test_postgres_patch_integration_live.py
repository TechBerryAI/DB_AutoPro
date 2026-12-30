"""Opt-in checks against a disposable PostgreSQL database.

The normal test suite does not connect to PostgreSQL. These tests run only when
all of the following are true:

- ``DB_AUTOPRO_POSTGRES_PATCH_IT`` is exactly ``1``.
- ``DB_AUTOPRO_POSTGRES_PATCH_DSN`` is a libpq URI whose database path is exactly
  ``/db_autopro_patch_it``, with no query string. Example:
  ``postgresql://db_autopro_patch_it:<password>@127.0.0.1:5432/db_autopro_patch_it``.
- The connected database name returned by PostgreSQL is exactly ``db_autopro_patch_it``.
- The login can read ``pg_control_system()`` (membership in ``pg_monitor`` is enough).

Do not point the DSN at an application-saved server or at any other database name.
The tests create one temporary table, ``patch_it_probe``, and remove it before
disconnecting.

Run (PowerShell)::

    $env:DB_AUTOPRO_POSTGRES_PATCH_IT = "1"
    $env:DB_AUTOPRO_POSTGRES_PATCH_DSN = "postgresql://USER:PASS@127.0.0.1:5432/db_autopro_patch_it"
    python -m pytest tests/test_postgres_patch_integration_live.py -q
"""

from __future__ import annotations

import os
from pathlib import Path

import pytest

_DSN = os.environ.get("DB_AUTOPRO_POSTGRES_PATCH_DSN", "")
_ENABLED = os.environ.get("DB_AUTOPRO_POSTGRES_PATCH_IT") == "1" and _DSN.endswith("/db_autopro_patch_it")


pytestmark = pytest.mark.skipif(
    not _ENABLED,
    reason=(
        "No isolated database named db_autopro_patch_it was configured. "
        "The normal suite does not connect to PostgreSQL."
    ),
)


def test_isolated_postgres_commit_rollback_and_identity():
    psycopg2 = pytest.importorskip("psycopg2")
    from backend.services.postgres_patch.admin_check import verify_after_patch
    from backend.services.postgres_patch.identity import read_database_identity
    from backend.services.postgres_patch.script_runner import PostgresScriptError, execute_statements

    connection = psycopg2.connect(_DSN)
    try:
        identity = read_database_identity(_cursor_query(connection))
        assert identity.database_name == "db_autopro_patch_it"
        assert identity.system_identifier
        assert identity.database_oid
        execute_statements(
            connection,
            "CREATE TEMP TABLE patch_it_probe (id int);\nINSERT INTO patch_it_probe VALUES (1);",
        )
        with connection.cursor() as cursor:
            cursor.execute("SELECT count(*) FROM patch_it_probe")
            assert cursor.fetchone()[0] == 1
        verification_status, verification_summary = verify_after_patch(
            _cursor_query(connection),
            "db_autopro_patch_it",
        )
        assert verification_status == "passed"
        assert "do not prove the SQL patch changed" in verification_summary
        try:
            execute_statements(connection, "INSERT INTO patch_it_probe VALUES (2);\nNOTSQL;")
        except PostgresScriptError as exc:
            assert exc.apply_result == "rolled_back"
        else:
            raise AssertionError("invalid SQL was committed")
        with connection.cursor() as cursor:
            cursor.execute("SELECT count(*) FROM patch_it_probe")
            assert cursor.fetchone()[0] == 1
            cursor.execute("DROP TABLE IF EXISTS patch_it_probe")
        with psycopg2.connect(_DSN) as other:
            with other.cursor() as cursor:
                cursor.execute("SELECT to_regclass('public.patch_it_probe')")
                assert cursor.fetchone()[0] is None
    finally:
        connection.close()


def test_live_transactional_and_non_transactional_with_db_history(tmp_path, monkeypatch):
    """End-to-end: transactional + VACUUM non-tx patches write dbautopro.patch_history."""
    psycopg2 = pytest.importorskip("psycopg2")
    from backend.services.patch_service import PatchService
    from backend.services.postgres_patch.admin_check import assess_administrator
    from backend.services.postgres_patch.db_history import FQN, history_table_exists, read_history_identities
    from backend.services.postgres_patch.identity import read_database_identity
    from backend.services.postgres_patch.sql_patch import inspect_sql_patch
    from backend.services.postgres_patch.workflow import run_reviewed_patch

    monkeypatch.setattr("backend.services.patch_service.HISTORY_FILE", tmp_path / "patch_history.json")
    service = PatchService()

    connection = psycopg2.connect(_DSN)
    try:
        connection.autocommit = True
        with connection.cursor() as cursor:
            cursor.execute("DROP TABLE IF EXISTS public.patch_it_probe")
            cursor.execute("CREATE TABLE public.patch_it_probe (id int)")
            cursor.execute("INSERT INTO public.patch_it_probe VALUES (1)")
        identity = read_database_identity(_cursor_query(connection))
        report = assess_administrator(_cursor_query(connection), backup_count=0)
        assert report.ready_to_patch, report.checks

        def open_connection():
            return psycopg2.connect(_DSN)

        class _LiveConnector:
            def open_connection(self):
                return open_connection()

            def execute_query(self, sql, params=None):
                conn = open_connection()
                try:
                    with conn.cursor() as cur:
                        cur.execute(sql, params)
                        if cur.description:
                            cols = [c[0] for c in cur.description]
                            return [dict(zip(cols, row)) for row in cur.fetchall()]
                        return []
                finally:
                    conn.close()

        monkeypatch.setattr(
            "backend.services.postgres_patch.workflow.get_connector",
            lambda *_a, **_k: _LiveConnector(),
        )
        monkeypatch.setattr(
            "backend.services.postgres_patch.admin_check.get_connector",
            lambda *_a, **_k: _LiveConnector(),
        )

        # --- transactional patch ---
        tx_sql = tmp_path / "tx_patch.sql"
        tx_sql.write_text(
            "INSERT INTO public.patch_it_probe VALUES (2);\n",
            encoding="utf-8",
        )
        tx_review = inspect_sql_patch(
            str(tx_sql),
            description="live tx",
            target_database=identity.database_name,
            system_identifier=identity.system_identifier,
            database_oid=identity.database_oid,
            configured_endpoint="live-it",
            completed_identities=service.completed_patch_identities(),
            record_history_in_database=True,
        )
        assert tx_review.valid
        tx_result = run_reviewed_patch(
            report=report,
            review=tx_review,
            confirmed=True,
            operator="live-it",
            service=service,
            target_host="live-it",
            verify_query=_cursor_query(connection),
            profile="default",
        )
        assert tx_result.executed is True
        assert tx_result.verification_status == "passed"

        # --- non-transactional VACUUM ---
        nt_sql = tmp_path / "vacuum_patch.sql"
        nt_sql.write_text("VACUUM ANALYZE public.patch_it_probe;\n", encoding="utf-8")
        nt_review = inspect_sql_patch(
            str(nt_sql),
            description="live vacuum",
            target_database=identity.database_name,
            system_identifier=identity.system_identifier,
            database_oid=identity.database_oid,
            configured_endpoint="live-it",
            completed_identities=service.completed_patch_identities(),
            allow_non_transactional=True,
            record_history_in_database=True,
        )
        assert nt_review.valid
        assert nt_review.needs_non_transactional
        nt_result = run_reviewed_patch(
            report=report,
            review=nt_review,
            confirmed=True,
            operator="live-it",
            service=service,
            target_host="live-it",
            verify_query=_cursor_query(connection),
            profile="default",
        )
        assert nt_result.executed is True
        assert nt_result.verification_status == "passed"

        assert history_table_exists(connection)
        db_ids = read_history_identities(connection)
        assert (tx_review.checksum_sha256, identity.system_identifier, identity.database_oid) in db_ids.completed
        assert (nt_review.checksum_sha256, identity.system_identifier, identity.database_oid) in db_ids.completed
        with connection.cursor() as cursor:
            cursor.execute(f"SELECT count(*) FROM {FQN} WHERE status = %s", ("completed",))
            assert cursor.fetchone()[0] >= 2
            cursor.execute("DROP TABLE IF EXISTS public.patch_it_probe")
    finally:
        connection.close()


def _cursor_query(connection):
    def query(sql: str):
        with connection.cursor() as cursor:
            cursor.execute(sql)
            columns = [item[0] for item in cursor.description]
            return [dict(zip(columns, row)) for row in cursor.fetchall()]

    return query
