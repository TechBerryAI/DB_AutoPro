"""Read rows and counts from a MySQL / MariaDB source connection."""

from __future__ import annotations

import threading

# MySQL drops idle/slow result streams (default net_write_timeout is often 60s).
# Long migrations insert into the target between reads, so keep sessions alive and
# prefer short LIMIT/OFFSET chunks that can resume after a reconnect.
_SESSION_SQL = (
    "SET SESSION wait_timeout = 28800",
    "SET SESSION interactive_timeout = 28800",
    "SET SESSION net_read_timeout = 3600",
    "SET SESSION net_write_timeout = 3600",
)
_LOST_ERRNOS = {2006, 2013, 4031}
_MAX_RECONNECTS = 5


def quote_mysql(name: str) -> str:
    text = str(name or "")
    if not text or "\x00" in text:
        raise ValueError("Invalid identifier")
    return "`" + text.replace("`", "``") + "`"


def count_sql(table: str) -> str:
    return f"SELECT COUNT(*) AS row_count FROM {quote_mysql(table)}"


def select_sql(table: str, columns: list[str]) -> str:
    column_sql = ", ".join(quote_mysql(name) for name in columns)
    return f"SELECT {column_sql} FROM {quote_mysql(table)}"


def prepare_mysql_source_session(connection) -> None:
    """Raise server-side timeouts so a slow target insert does not kill the source."""
    cursor = connection.cursor()
    try:
        for statement in _SESSION_SQL:
            cursor.execute(statement)
    finally:
        try:
            cursor.close()
        except Exception:
            pass


def _is_lost_connection(exc: BaseException) -> bool:
    errno = getattr(exc, "errno", None)
    if errno in _LOST_ERRNOS:
        return True
    text = str(exc)
    return any(
        marker in text
        for marker in (
            "2013",
            "2006",
            "4031",
            "Lost connection",
            "MySQL server has gone away",
            "Broken pipe",
            "Can't connect to MySQL",
            "Not connected",
        )
    )


def _reconnect(connection) -> None:
    if hasattr(connection, "reconnect"):
        connection.reconnect(attempts=3, delay=1)
    elif hasattr(connection, "ping"):
        connection.ping(reconnect=True, attempts=3, delay=1)
    else:
        raise RuntimeError("MySQL connection dropped and cannot reconnect")
    prepare_mysql_source_session(connection)


def _fetch_chunk(connection, table: str, columns: list[str], batch_size: int, offset: int) -> list[tuple]:
    cursor = connection.cursor()
    try:
        cursor.execute(
            f"{select_sql(table, columns)} LIMIT %s OFFSET %s",
            (int(batch_size), int(offset)),
        )
        rows = cursor.fetchall() or []
        return [tuple(row) for row in rows]
    finally:
        try:
            cursor.close()
        except Exception:
            pass


def make_fetch_batches(connection):
    """Return ``fetch_batches(table, columns, batch_size, cancel)`` reading from ``connection``.

    Rows are read in independent LIMIT/OFFSET chunks so a MySQL 2013/2006 drop can
    reconnect and continue from the next offset instead of failing the whole table.
    """
    prepare_mysql_source_session(connection)

    def fetch_batches(table: str, columns: list[str], batch_size: int, cancel: threading.Event):
        offset = 0
        reconnects = 0
        size = max(1, int(batch_size or 1))
        while True:
            if cancel.is_set():
                return
            try:
                rows = _fetch_chunk(connection, table, columns, size, offset)
            except Exception as exc:
                if cancel.is_set():
                    return
                if not _is_lost_connection(exc) or reconnects >= _MAX_RECONNECTS:
                    raise
                reconnects += 1
                _reconnect(connection)
                continue
            reconnects = 0
            if not rows:
                return
            yield rows
            offset += len(rows)
            if len(rows) < size:
                return

    return fetch_batches


def make_count_source(source_query):
    """Return ``count_source(table)`` using a ``source_query(sql) -> rows`` callable."""

    def count_source(table: str) -> int:
        rows = source_query(count_sql(table))
        row = (rows or [{}])[0]
        for key in ("row_count", "ROW_COUNT", "COUNT(*)"):
            if row.get(key) is not None:
                return int(row[key])
        return 0

    return count_source
