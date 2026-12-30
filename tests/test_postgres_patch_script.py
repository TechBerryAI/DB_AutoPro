"""PostgreSQL script execution without a database server."""

from backend.services.postgres_patch.script_runner import (
    PostgresScriptError,
    execute_statements,
    split_sql,
    split_sql_with_lines,
)
from backend.services.postgres_patch.sql_patch import inspect_sql_patch, validate_timeouts


class _FakeDbError(RuntimeError):
    def __init__(self, message: str, pgcode: str = "") -> None:
        super().__init__(message)
        self.pgcode = pgcode


class _Cursor:
    def __init__(self, connection) -> None:
        self.connection = connection
        self._last = None

    def __enter__(self):
        return self

    def __exit__(self, *_args) -> bool:
        return False

    def execute(self, statement: str, params=None) -> None:
        text = statement if isinstance(statement, str) else str(statement)
        # Mimic psycopg2: any execute while autocommit is False opens a transaction.
        if not self.connection.autocommit:
            self.connection.in_transaction = True
        if "set_config" in text.lower():
            self.connection.timeouts.append((text, params))
            self._last = ("ok",)
            return
        if "pg_backend_pid" in text.lower():
            self._last = (4242,)
            return
        if "to_regclass" in text.lower():
            self._last = (self.connection.regclass_value,)
            return
        self.connection.statements.append(text)
        fail_on = self.connection.fail_on
        # Count only script statements (not session setup).
        if fail_on is not None and len(self.connection.statements) == fail_on:
            raise _FakeDbError(
                self.connection.fail_message,
                pgcode=self.connection.fail_pgcode,
            )

    def fetchone(self):
        return self._last

    def fetchall(self):
        return self.connection.fetchall_rows


class _Connection:
    def __init__(
        self,
        fail_on: int | None = None,
        fail_pgcode: str = "",
        fail_message: str = "syntax error at or near 'NOTSQL' password=secret",
        *,
        refuse_autocommit_in_transaction: bool = True,
    ) -> None:
        self.statements: list[str] = []
        self.timeouts: list[tuple] = []
        self.commits = 0
        self.rollbacks = 0
        self.fail_on = fail_on
        self.fail_pgcode = fail_pgcode
        self.fail_message = fail_message
        self._autocommit = False
        self.in_transaction = False
        self.refuse_autocommit_in_transaction = refuse_autocommit_in_transaction
        self.backend_pids: list[int] = []
        self.regclass_value = None
        self.fetchall_rows: list = []

    @property
    def autocommit(self) -> bool:
        return self._autocommit

    @autocommit.setter
    def autocommit(self, value: bool) -> None:
        if (
            self.refuse_autocommit_in_transaction
            and value
            and self.in_transaction
            and not self._autocommit
        ):
            raise _FakeDbError("set_session cannot be used inside a transaction")
        self._autocommit = bool(value)
        if value:
            self.in_transaction = False

    def cursor(self) -> _Cursor:
        return _Cursor(self)

    def commit(self) -> None:
        self.commits += 1
        self.in_transaction = False

    def rollback(self) -> None:
        self.rollbacks += 1
        self.in_transaction = False


def test_semicolons_inside_quotes_and_dollar_quotes_stay_in_one_statement():
    script = "SELECT 'a;b';\nDO $$ BEGIN PERFORM 1; END $$;\nSELECT 2;"
    statements = split_sql(script)

    assert len(statements) == 3
    assert "a;b" in statements[0]
    assert "PERFORM 1;" in statements[1]


def test_a_transactional_script_commits_once():
    connection = _Connection()
    pids: list[int] = []
    execute_statements(
        connection,
        "CREATE TABLE patch_demo (id int);\nINSERT INTO patch_demo VALUES (1);",
        on_backend_pid=pids.append,
        lock_timeout_seconds=5,
        statement_timeout_minutes=15,
    )

    assert len(connection.statements) == 2
    assert connection.commits == 1
    assert connection.rollbacks == 0
    assert len(connection.timeouts) == 2
    assert connection.timeouts[0][1] == ("5000",)
    assert connection.timeouts[1][1] == ("900000",)
    assert pids == [4242]


def test_lock_timeout_sqlstate_message():
    connection = _Connection(fail_on=1, fail_pgcode="55P03", fail_message="canceling statement due to lock timeout")
    try:
        execute_statements(connection, "UPDATE t SET x = 1;", lock_timeout_seconds=7)
    except PostgresScriptError as exc:
        assert "could not get a lock within 7 seconds" in str(exc)
        assert exc.apply_result == "rolled_back"
        assert exc.sqlstate == "55P03"
    else:
        raise AssertionError("lock timeout was not raised")


def test_statement_timeout_sqlstate_message():
    connection = _Connection(fail_on=1, fail_pgcode="57014", fail_message="canceling statement due to statement timeout")
    try:
        execute_statements(connection, "SELECT 1;", statement_timeout_minutes=3)
    except PostgresScriptError as exc:
        assert "longer than 3 minutes" in str(exc)
        assert not exc.cancelled
    else:
        raise AssertionError("statement timeout was not raised")


def test_cancel_flag_marks_transactional_cancel():
    connection = _Connection(fail_on=1, fail_pgcode="57014", fail_message="canceling statement due to user request")
    try:
        execute_statements(connection, "SELECT 1;", cancel_requested=lambda: True)
    except PostgresScriptError as exc:
        assert exc.apply_result == "cancelled"
        assert exc.cancelled is True
        assert "cancelled" in str(exc).lower() or "operator cancelled" in str(exc).lower()
    else:
        raise AssertionError("cancel was not raised")


def test_split_sql_with_lines_reports_start_lines():
    script = "SELECT 1;\n\nSELECT 2;"
    items = split_sql_with_lines(script)
    assert [item.start_line for item in items] == [1, 3]
    assert split_sql(script) == [item.text for item in items]


def test_validate_timeouts_rules():
    assert validate_timeouts(5, 15) is None
    assert validate_timeouts(0, 15) is not None
    assert validate_timeouts(5, -1) is not None


def test_non_transactional_sets_autocommit_before_any_query():
    """VACUUM must not open a transaction via timeouts/pid before autocommit=True."""
    connection = _Connection()
    execute_statements(
        connection,
        "VACUUM ANALYZE t;",
        allow_non_transactional=True,
        lock_timeout_seconds=5,
        statement_timeout_minutes=15,
    )
    assert connection.autocommit is True
    assert connection.statements == ["VACUUM ANALYZE t"]
    assert len(connection.timeouts) == 2


def test_autocommit_failure_is_not_swallowed():
    connection = _Connection()
    # Open a transaction first, then force execute_statements to try setting autocommit.
    connection.in_transaction = True
    try:
        execute_statements(connection, "VACUUM ANALYZE t;", allow_non_transactional=True)
    except PostgresScriptError as exc:
        assert exc.apply_result == "not_committed"
        assert "autocommit" in str(exc).lower()
    else:
        raise AssertionError("autocommit failure was ignored")
    assert connection.statements == []


def test_cancel_between_statements_rolls_back_transactional_script():
    connection = _Connection()
    calls = {"n": 0}

    def cancel_after_first() -> bool:
        calls["n"] += 1
        # First check is before statement 1 (False), after statement 1 completes
        # the next check before statement 2 returns True.
        return len(connection.statements) >= 1

    try:
        execute_statements(
            connection,
            "SELECT 1;\nSELECT 2;",
            cancel_requested=cancel_after_first,
        )
    except PostgresScriptError as exc:
        assert exc.apply_result == "cancelled"
        assert exc.cancelled is True
        assert connection.rollbacks == 1
        assert connection.commits == 0
    else:
        raise AssertionError("cancel between statements was ignored")


def test_cancel_between_statements_partial_for_non_transactional():
    connection = _Connection()

    def cancel_after_first() -> bool:
        return len(connection.statements) >= 1

    try:
        execute_statements(
            connection,
            "VACUUM t;\nVACUUM u;",
            allow_non_transactional=True,
            cancel_requested=cancel_after_first,
        )
    except PostgresScriptError as exc:
        assert exc.apply_result == "partial"
        assert exc.completed_count == 1
    else:
        raise AssertionError("non-transactional cancel was ignored")


def test_inspect_includes_statement_previews_and_counts(tmp_path):
    path = tmp_path / "demo.sql"
    path.write_text("SELECT 1;\nVACUUM demo;\n", encoding="utf-8")
    review = inspect_sql_patch(
        str(path),
        description="",
        target_database="postgres",
        system_identifier="1001",
        database_oid="2002",
        configured_endpoint="192.168.1.113:5432",
        completed_identities=set(),
        allow_non_transactional=True,
    )
    assert review.valid is True
    assert review.statement_count == 2
    assert review.transactional_count == 1
    assert review.non_transactional_count == 1
    assert review.statements[0].start_line == 1
    assert "1 transactional" in __import__("backend.services.postgres_patch.sql_patch", fromlist=["format_patch_review"]).format_patch_review(review)


def test_invalid_sql_rolls_the_transaction_back():
    connection = _Connection(fail_on=2)
    try:
        execute_statements(connection, "CREATE TABLE patch_demo (id int);\nNOTSQL;")
    except PostgresScriptError as exc:
        assert exc.apply_result == "rolled_back"
        assert exc.statement_index == 2
        assert "secret" not in str(exc)
    else:
        raise AssertionError("invalid SQL was accepted")

    assert connection.rollbacks == 1
    assert connection.commits == 0


def test_non_transactional_sql_is_refused_until_confirmed():
    connection = _Connection()
    try:
        execute_statements(connection, "VACUUM patch_demo;")
    except PostgresScriptError as exc:
        assert exc.apply_result == "not_committed"
    else:
        raise AssertionError("VACUUM ran without confirmation")
    assert connection.statements == []


def test_a_confirmed_non_transactional_failure_reports_a_partial_apply():
    connection = _Connection(fail_on=2)
    try:
        execute_statements(
            connection,
            "VACUUM patch_demo;\nVACUUM missing_table;",
            allow_non_transactional=True,
        )
    except PostgresScriptError as exc:
        assert exc.apply_result == "partial"
        assert exc.completed_count == 1
    else:
        raise AssertionError("the second VACUUM should fail")

    assert connection.commits == 1
    assert connection.rollbacks == 0


def test_an_explicit_commit_is_not_executed():
    connection = _Connection()
    try:
        execute_statements(connection, "SELECT 1;\nCOMMIT;")
    except PostgresScriptError as exc:
        assert exc.apply_result == "not_committed"
    else:
        raise AssertionError("COMMIT was executed")
    assert connection.statements == []


def test_vacuum_requires_an_explicit_review_flag(tmp_path):
    path = tmp_path / "vacuum.sql"
    path.write_text("VACUUM patch_demo;\n", encoding="utf-8")
    blocked = inspect_sql_patch(
        str(path),
        description="",
        target_database="postgres",
        system_identifier="1001",
        database_oid="2002",
        configured_endpoint="192.168.1.113:5432",
        completed_identities=set(),
    )
    allowed = inspect_sql_patch(
        str(path),
        description="",
        target_database="postgres",
        system_identifier="1001",
        database_oid="2002",
        configured_endpoint="192.168.1.113:5432",
        completed_identities=set(),
        allow_non_transactional=True,
    )

    assert blocked.valid is False
    assert blocked.needs_non_transactional is True
    assert allowed.valid is True
    assert allowed.allow_non_transactional is True


def test_non_transactional_statements_are_rejected_before_execution():
    from backend.services.postgres_patch.script_runner import statement_effect

    samples = {
        "CREATE INDEX CONCURRENTLY idx ON patch_demo (id)": "non_transactional",
        "DROP INDEX CONCURRENTLY idx": "non_transactional",
        "REINDEX TABLE CONCURRENTLY patch_demo": "non_transactional",
        "VACUUM patch_demo": "non_transactional",
        "CLUSTER patch_demo USING idx": "non_transactional",
        "CHECKPOINT": "non_transactional",
        "ALTER SYSTEM SET work_mem = '8MB'": "non_transactional",
        "CREATE DATABASE patch_copy": "non_transactional",
        "DROP DATABASE patch_copy": "non_transactional",
        "CREATE TABLESPACE patch_space LOCATION '/tmp/patch-space'": "non_transactional",
        "DROP TABLESPACE patch_space": "non_transactional",
        "BEGIN": "explicit_transaction",
        "START TRANSACTION": "explicit_transaction",
        "COMMIT": "explicit_transaction",
        "ROLLBACK": "explicit_transaction",
        "END": "explicit_transaction",
        "CREATE INDEX idx ON patch_demo (id)": "transactional",
    }
    for sql, effect in samples.items():
        assert statement_effect(sql) == effect, sql

    connection = _Connection()
    try:
        execute_statements(
            connection,
            "SELECT 1;\nCREATE INDEX CONCURRENTLY idx ON patch_demo (id);",
        )
    except PostgresScriptError as exc:
        assert exc.apply_result == "not_committed"
    else:
        raise AssertionError("CREATE INDEX CONCURRENTLY was allowed")
    assert connection.statements == []

