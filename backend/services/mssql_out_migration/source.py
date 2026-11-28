"""Read rows and counts from a SQL Server source connection."""

from __future__ import annotations

import threading


def quote_mssql(name: str) -> str:
    text = str(name or "")
    if not text or "\x00" in text:
        raise ValueError("Invalid identifier")
    return "[" + text.replace("]", "]]") + "]"


def count_sql(table: str) -> str:
    return f"SELECT COUNT(*) AS row_count FROM dbo.{quote_mssql(table)}"


def select_sql(table: str, columns: list[str]) -> str:
    column_sql = ", ".join(quote_mssql(name) for name in columns)
    return f"SELECT {column_sql} FROM dbo.{quote_mssql(table)}"


def make_fetch_batches(connection):
    """Return ``fetch_batches(table, columns, batch_size, cancel)`` reading from ``connection``."""

    def fetch_batches(table: str, columns: list[str], batch_size: int, cancel: threading.Event):
        cursor = connection.cursor()
        try:
            cursor.execute(select_sql(table, columns))
            while True:
                if cancel.is_set():
                    return
                rows = cursor.fetchmany(batch_size)
                if not rows:
                    return
                yield [tuple(row) for row in rows]
        finally:
            try:
                cursor.close()
            except Exception:
                pass

    return fetch_batches


def make_count_source(source_query):
    """Return ``count_source(table)`` using a ``source_query(sql) -> rows`` callable."""

    def count_source(table: str) -> int:
        rows = source_query(count_sql(table))
        row = (rows or [{}])[0]
        for key in ("row_count", "ROW_COUNT", "COUNT(*)"):
            if row.get(key) is not None:
                return int(row[key])
        # pyodbc may return the first column under an unnamed / ordinal key
        if row:
            return int(next(iter(row.values())))
        return 0

    return count_source
