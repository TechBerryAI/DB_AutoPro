"""Read rows and counts from an Oracle source connection."""

from __future__ import annotations

import threading

from backend.services.oracle_out_migration.mapping import read_lob


def quote_oracle(name: str) -> str:
    text = str(name or "")
    if not text or "\x00" in text:
        raise ValueError("Invalid identifier")
    return '"' + text.replace('"', '""') + '"'


def count_sql(table: str) -> str:
    return f"SELECT COUNT(*) AS row_count FROM {quote_oracle(table)}"


def select_sql(table: str, columns: list[str]) -> str:
    column_sql = ", ".join(quote_oracle(name) for name in columns)
    return f"SELECT {column_sql} FROM {quote_oracle(table)}"


def make_fetch_batches(connection):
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
                yield [tuple(read_lob(value) for value in row) for row in rows]
        finally:
            try:
                cursor.close()
            except Exception:
                pass

    return fetch_batches


def make_count_source(source_query):
    def count_source(table: str) -> int:
        rows = source_query(count_sql(table))
        row = (rows or [{}])[0]
        for key in ("row_count", "ROW_COUNT", "COUNT(*)"):
            if row.get(key) is not None:
                return int(row[key])
        if row:
            return int(next(iter(row.values())))
        return 0

    return count_source
