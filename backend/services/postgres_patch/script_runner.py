"""Run a PostgreSQL script in one transaction when every statement can be rolled back.

Statement boundaries follow quotes, dollar quotes, and comments. That is enough to
execute a script. It is not a SQL parser and it is not an access-control check.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Callable

from backend.core.exceptions import ConnectorError

ProgressFunc = Callable[[int, int], None]
PidFunc = Callable[[int], None]
BeforeCommitFunc = Callable[[], None]

_EXPLICIT_TX = re.compile(r"^(commit|rollback|begin|start\s+transaction|end)\b", re.IGNORECASE)
_NON_TX = re.compile(
    r"^(vacuum|cluster|checkpoint|alter\s+system|create\s+database|drop\s+database|"
    r"create\s+tablespace|drop\s+tablespace)\b",
    re.IGNORECASE,
)
_CONCURRENT = re.compile(
    r"^(create|drop|reindex)\b.*\bconcurrently\b",
    re.IGNORECASE,
)


class PostgresScriptError(ConnectorError):
    """A script stopped before a normal commit. apply_result says what remains."""

    def __init__(
        self,
        message: str,
        *,
        apply_result: str,
        statement_index: int = 0,
        statement_count: int = 0,
        completed_count: int = 0,
        sqlstate: str = "",
        cancelled: bool = False,
    ) -> None:
        super().__init__(message)
        self.apply_result = apply_result
        self.statement_index = statement_index
        self.statement_count = statement_count
        self.completed_count = completed_count
        self.sqlstate = sqlstate
        self.cancelled = cancelled


@dataclass(frozen=True)
class SplitStatement:
    """One statement from split_sql_with_lines."""

    text: str
    start_line: int


def split_sql(script: str) -> list[str]:
    """Split a script on semicolons that are outside quotes, dollar quotes, and comments."""
    return [item.text for item in split_sql_with_lines(script)]


def split_sql_with_lines(script: str) -> list[SplitStatement]:
    """Like split_sql, but also returns the 1-based starting line of each statement."""
    statements: list[SplitStatement] = []
    buffer: list[str] = []
    index = 0
    length = len(script)
    statement_start = 0
    started = False
    while index < length:
        char = script[index]
        nxt = script[index + 1] if index + 1 < length else ""
        if char == "-" and nxt == "-":
            end = script.find("\n", index)
            if end < 0:
                break
            index = end + 1
            continue
        if char == "/" and nxt == "*":
            index = _skip_block_comment(script, index + 2)
            continue
        if char == "'":
            if not started:
                statement_start = index
                started = True
            token, index = _quoted(script, index, "'")
            buffer.append(token)
            continue
        if char == '"':
            if not started:
                statement_start = index
                started = True
            token, index = _quoted(script, index, '"')
            buffer.append(token)
            continue
        if char == "$":
            if not started:
                statement_start = index
                started = True
            token, index = _dollar(script, index)
            buffer.append(token)
            continue
        if char == ";":
            text = "".join(buffer).strip()
            if text:
                statements.append(SplitStatement(text=text, start_line=_line_at(script, statement_start)))
            buffer = []
            started = False
            index += 1
            continue
        if not started and not char.isspace():
            statement_start = index
            started = True
        buffer.append(char)
        index += 1
    tail = "".join(buffer).strip()
    if tail:
        statements.append(SplitStatement(text=tail, start_line=_line_at(script, statement_start)))
    return statements


def statement_effect(sql: str) -> str:
    """Classify rollback support from the leading words. This is not a full parse."""
    compact = re.sub(r"\s+", " ", sql).strip()
    if _EXPLICIT_TX.match(compact):
        return "explicit_transaction"
    if _NON_TX.match(compact) or _CONCURRENT.match(compact):
        return "non_transactional"
    return "transactional"


def execute_statements(
    connection,
    script: str,
    *,
    allow_non_transactional: bool = False,
    on_progress: ProgressFunc | None = None,
    on_backend_pid: PidFunc | None = None,
    before_commit: BeforeCommitFunc | None = None,
    lock_timeout_seconds: int = 5,
    statement_timeout_minutes: int = 15,
    cancel_requested: Callable[[], bool] | None = None,
) -> None:
    """Execute every statement. Transactional scripts commit once, or roll back entirely."""
    statements = split_sql(script)
    if not statements:
        raise PostgresScriptError("The SQL file has no statements.", apply_result="not_committed")
    effects = [statement_effect(item) for item in statements]
    if "explicit_transaction" in effects:
        raise PostgresScriptError(
            "The script contains BEGIN, COMMIT, or ROLLBACK. "
            "This page cannot track a transaction the script controls, so it was not executed.",
            apply_result="not_committed",
            statement_count=len(statements),
        )
    if "non_transactional" in effects and not allow_non_transactional:
        raise PostgresScriptError(
            "The script contains a statement PostgreSQL cannot roll back, such as VACUUM "
            "or CREATE INDEX CONCURRENTLY. Confirm a non-transactional run before execution.",
            apply_result="not_committed",
            statement_count=len(statements),
        )
    transactional = "non_transactional" not in effects
    # psycopg2: any query before autocommit=True opens a transaction and VACUUM fails.
    _set_autocommit(connection, not transactional)
    _apply_session_timeouts(
        connection,
        lock_timeout_seconds=lock_timeout_seconds,
        statement_timeout_minutes=statement_timeout_minutes,
    )
    _report_backend_pid(connection, on_backend_pid)
    _run_each(
        connection,
        statements,
        on_progress,
        transactional=transactional,
        before_commit=None if not transactional else before_commit,
        lock_timeout_seconds=lock_timeout_seconds,
        statement_timeout_minutes=statement_timeout_minutes,
        cancel_requested=cancel_requested,
    )


def _apply_session_timeouts(
    connection,
    *,
    lock_timeout_seconds: int,
    statement_timeout_minutes: int,
) -> None:
    """SET lock_timeout / statement_timeout on the dedicated patch connection (session-level)."""
    lock_ms = max(0, int(lock_timeout_seconds)) * 1000
    stmt_ms = max(0, int(statement_timeout_minutes)) * 60_000
    with connection.cursor() as cursor:
        # Interval literals via parameters — no string concatenation of user values.
        cursor.execute("SELECT set_config('lock_timeout', %s, false)", (f"{lock_ms}",))
        cursor.execute("SELECT set_config('statement_timeout', %s, false)", (f"{stmt_ms}",))


def _report_backend_pid(connection, on_backend_pid: PidFunc | None) -> None:
    if on_backend_pid is None:
        return
    with connection.cursor() as cursor:
        cursor.execute("SELECT pg_backend_pid()")
        row = cursor.fetchone()
    pid = int(row[0] if not isinstance(row, dict) else next(iter(row.values())))
    on_backend_pid(pid)


def _set_autocommit(connection, enabled: bool) -> None:
    """Require a clean session mode. Never ignore failures (psycopg2 VACUUM needs this)."""
    try:
        connection.autocommit = enabled
    except Exception as exc:
        raise PostgresScriptError(
            f"Could not set connection.autocommit={enabled}. The patch was not executed. {_safe_db_error(exc)}",
            apply_result="not_committed",
        ) from exc


def _raise_if_cancelled(
    *,
    cancel_requested: Callable[[], bool] | None,
    transactional: bool,
    completed: int,
    total: int,
    connection,
) -> None:
    if not (cancel_requested and cancel_requested()):
        return
    if transactional:
        apply_result = "cancelled" if _rollback(connection) else "rollback_unconfirmed"
        raise PostgresScriptError(
            "The operator cancelled the patch before the next statement. The transaction was rolled back.",
            apply_result=apply_result if apply_result == "cancelled" else "rollback_unconfirmed",
            statement_count=total,
            completed_count=0,
            cancelled=True,
        )
    apply_result = "partial" if completed else "cancelled"
    raise PostgresScriptError(
        (
            f"The operator cancelled the patch after {completed} statement(s) had already been committed."
            if completed
            else "The operator cancelled the patch before any statement was committed."
        ),
        apply_result=apply_result,
        statement_count=total,
        completed_count=completed,
        cancelled=True,
    )


def _run_each(
    connection,
    statements: list[str],
    on_progress: ProgressFunc | None,
    *,
    transactional: bool,
    before_commit: BeforeCommitFunc | None,
    lock_timeout_seconds: int,
    statement_timeout_minutes: int,
    cancel_requested: Callable[[], bool] | None,
) -> None:
    total = len(statements)
    completed = 0
    for index, statement in enumerate(statements, start=1):
        _raise_if_cancelled(
            cancel_requested=cancel_requested,
            transactional=transactional,
            completed=completed,
            total=total,
            connection=connection,
        )
        if on_progress is not None:
            on_progress(index, total)
        try:
            with connection.cursor() as cursor:
                cursor.execute(statement)
            if not transactional:
                _commit(connection)
            completed += 1
        except PostgresScriptError:
            raise
        except Exception as exc:
            cancelled = bool(cancel_requested and cancel_requested())
            sqlstate = _sqlstate(exc)
            if transactional:
                apply_result = "rolled_back" if _rollback(connection) else "rollback_unconfirmed"
                if cancelled and apply_result == "rolled_back":
                    apply_result = "cancelled"
                completed = 0
            else:
                apply_result = "partial" if completed else "not_committed"
                if cancelled and completed == 0:
                    apply_result = "cancelled"
            detail = _timeout_or_safe_error(
                exc,
                sqlstate=sqlstate,
                cancelled=cancelled,
                lock_timeout_seconds=lock_timeout_seconds,
                statement_timeout_minutes=statement_timeout_minutes,
            )
            if apply_result == "partial":
                message = (
                    f"Statement {index} of {total} failed after {completed} statement(s) had already been committed. "
                    f"Those statements were not rolled back. {detail}"
                )
            elif apply_result == "cancelled":
                message = f"Statement {index} of {total} was cancelled. {detail}"
            elif apply_result == "rolled_back":
                message = f"Statement {index} of {total} failed. The transaction was rolled back. {detail}"
            elif apply_result == "rollback_unconfirmed":
                message = (
                    f"Statement {index} of {total} failed and rollback could not be confirmed. {detail}"
                )
            else:
                message = f"Statement {index} of {total} failed. No statement was committed. {detail}"
            raise PostgresScriptError(
                message,
                apply_result=apply_result,
                statement_index=index,
                statement_count=total,
                completed_count=completed,
                sqlstate=sqlstate,
                cancelled=cancelled,
            ) from exc
    if transactional:
        _raise_if_cancelled(
            cancel_requested=cancel_requested,
            transactional=True,
            completed=0,
            total=total,
            connection=connection,
        )
        if before_commit is not None:
            _raise_if_cancelled(
                cancel_requested=cancel_requested,
                transactional=True,
                completed=0,
                total=total,
                connection=connection,
            )
            try:
                before_commit()
            except Exception as exc:
                apply_result = "rolled_back" if _rollback(connection) else "rollback_unconfirmed"
                raise PostgresScriptError(
                    f"History could not be written before commit. The SQL was not committed. {_safe_db_error(exc)}",
                    apply_result=apply_result,
                    statement_count=total,
                    completed_count=0,
                ) from exc
        if not _commit(connection):
            raise PostgresScriptError(
                "The script ran but the commit could not be confirmed.",
                apply_result="rollback_unconfirmed",
                statement_count=total,
                completed_count=0,
            )


def _timeout_or_safe_error(
    exc: Exception,
    *,
    sqlstate: str,
    cancelled: bool,
    lock_timeout_seconds: int,
    statement_timeout_minutes: int,
) -> str:
    if sqlstate == "55P03":
        return (
            f"The patch could not get a lock within {int(lock_timeout_seconds)} seconds. "
            "Nothing was committed."
        )
    if sqlstate == "57014" and not cancelled:
        return f"A statement ran longer than {int(statement_timeout_minutes)} minutes and was stopped."
    if sqlstate == "57014" and cancelled:
        return "The operator cancelled the patch."
    return _safe_db_error(exc)


def _sqlstate(exc: Exception) -> str:
    for attr in ("pgcode", "sqlstate"):
        value = getattr(exc, attr, None)
        if value:
            return str(value)
    cause = getattr(exc, "__cause__", None) or getattr(exc, "__context__", None)
    if cause is not None and cause is not exc:
        return _sqlstate(cause)
    return ""


def _commit(connection) -> bool:
    try:
        connection.commit()
        return True
    except Exception:
        return False


def _rollback(connection) -> bool:
    try:
        connection.rollback()
        return True
    except Exception:
        return False


def _safe_db_error(exc: Exception) -> str:
    text = str(exc).split("\n", 1)[0]
    text = re.sub(r"(?i)\b(password|passwd|pwd)\b(\s*[:=]\s*)\S+", r"\1\2[REDACTED]", text)
    text = re.sub(r"'(?:[^']|'')*'", "'[value]'", text)
    return text[:300]


def _line_at(script: str, index: int) -> int:
    return script.count("\n", 0, max(0, index)) + 1


def _skip_block_comment(script: str, index: int) -> int:
    depth = 1
    while index < len(script):
        if script.startswith("/*", index):
            depth += 1
            index += 2
            continue
        if script.startswith("*/", index):
            depth -= 1
            index += 2
            if depth == 0:
                return index
            continue
        index += 1
    return index


def _quoted(script: str, index: int, quote: str) -> tuple[str, int]:
    start = index
    index += 1
    while index < len(script):
        if script[index] == quote:
            if index + 1 < len(script) and script[index + 1] == quote:
                index += 2
                continue
            return script[start : index + 1], index + 1
        index += 1
    return script[start:], index


def _dollar(script: str, index: int) -> tuple[str, int]:
    match = re.match(r"\$[A-Za-z0-9_]*\$", script[index:])
    if match is None:
        return script[index], index + 1
    tag = match.group(0)
    end = script.find(tag, index + len(tag))
    if end < 0:
        return script[index:], len(script)
    return script[index : end + len(tag)], end + len(tag)
