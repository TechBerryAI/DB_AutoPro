"""Copy mapped PostgreSQL tables into SQL Server or Oracle."""

from __future__ import annotations

import re
import threading
from dataclasses import dataclass, field

from backend.services.migration_framework.registry import MSSQL, _norm
from backend.services.mysql_patch.redaction import redact_text
from backend.services.pg_migration.precheck import SCOPE_DATA, SCOPE_SCHEMA, STRATEGY_REPLACE, STRATEGY_SKIP
from backend.services.pg_sql_migration.mapping import adapt_value, quote_ident
from backend.services.pg_sql_migration.schema import TableSpec, create_table_sql, drop_table_sql, insert_sql

COMMIT_BYTES = 16_000_000
# The legacy SQL Server ODBC driver drops the connection when one executemany
# holds tens of thousands of rows open for many minutes. Smaller chunks finish
# each round-trip before that happens. Driver 18 sends each chunk in bulk.
MSSQL_INSERT_CHUNK = 2_000


@dataclass
class Outcome:
    name: str
    action: str
    detail: str
    source_rows: int | None = None
    target_rows: int | None = None


@dataclass
class SqlMigrationRun:
    status: str
    summary: str
    outcomes: list[Outcome] = field(default_factory=list)
    migration_id: str = ""


def run_pg_sql_migration(
    specs: list[TableSpec],
    conflicts: list[str],
    *,
    target_kind: str,
    scope: str,
    strategy: str,
    batch_size: int,
    fetch_batches,
    target,
    count_source,
    cancel: threading.Event,
    migration_id: str,
    on_progress=None,
    source_label: str = "PostgreSQL",
    adapter=None,
) -> SqlMigrationRun:
    """Copy specs into SQL Server or Oracle.

    ``adapter(value, column)`` converts one source value. The default converts
    PostgreSQL values; other sources (for example MySQL) pass their own.
    """
    kind = _norm(target_kind)
    label = "SQL Server" if kind == MSSQL else "Oracle"
    outcomes: list[Outcome] = []
    committed: list[str] = []
    total = len(specs)
    done = 0
    for spec in specs:
        if cancel.is_set():
            return _finish("Cancelled", f"Cancellation was requested before this table. Committed {label} tables were not rolled back.", outcomes, migration_id)
        if spec.name in conflicts and strategy == STRATEGY_SKIP and scope != SCOPE_DATA:
            outcomes.append(Outcome(spec.name, "skipped", f"The existing {label} table was left unchanged."))
            done += 1
            _progress(on_progress, done, total, spec.name)
            continue
        space_retried = False
        securefile = kind != MSSQL
        while True:
            try:
                replaced_already = any(item.name == spec.name and item.action == "dropped" for item in outcomes)
                if spec.name in conflicts and strategy == STRATEGY_REPLACE and not replaced_already:
                    target.execute(drop_table_sql(kind, spec.name))
                    target.commit()
                    outcomes.append(Outcome(spec.name, "dropped", f"The existing {label} table was dropped because replacement was confirmed."))
                if scope != SCOPE_DATA:
                    target.execute(create_table_sql(kind, spec, compressed=space_retried, securefile=securefile))
                    target.commit()
                    if spec.name not in committed:
                        committed.append(spec.name)
                inserted = 0
                if scope != SCOPE_SCHEMA:
                    identity_on = _begin_identity(kind, target, spec)
                    statement = insert_sql(kind, spec)
                    pending = 0
                    for batch in fetch_batches(spec.name, [column.name for column in spec.columns], batch_size, cancel):
                        if cancel.is_set():
                            target.rollback()
                            _end_identity(kind, target, spec, identity_on)
                            outcomes.append(Outcome(spec.name, "rolled_back", "The open insert was rolled back."))
                            return _finish("Cancelled", f"Cancellation stopped the open {label} insert. Earlier committed tables were not rolled back.", outcomes, migration_id)
                        if adapter is None:
                            values = [
                                tuple(adapt_value(value, column.target_type) for value, column in zip(row, spec.columns))
                                for row in batch
                            ]
                        else:
                            values = [
                                tuple(adapter(value, column) for value, column in zip(row, spec.columns))
                                for row in batch
                            ]
                        if values:
                            target.executemany(statement, values)
                            inserted += len(values)
                            pending += sum(len(str(item)) if item is not None else 0 for row in values for item in row)
                        if pending >= COMMIT_BYTES:
                            target.commit()
                            pending = 0
                        _progress(on_progress, done, total, f"{spec.name}: {inserted:,} rows copied")
                    target.commit()
                    _end_identity(kind, target, spec, identity_on)
                    if spec.name not in committed:
                        committed.append(spec.name)
                outcomes.append(Outcome(spec.name, "data_copied" if scope != SCOPE_SCHEMA else "schema_created", f"Rows written: {inserted}.", source_rows=inserted))
                break
            except Exception as exc:
                try:
                    target.rollback()
                except Exception:
                    pass
                if kind != MSSQL and securefile and _securefile_unsupported(exc) and scope != SCOPE_DATA:
                    securefile = False
                    _drop_partial(target, kind, spec.name)
                    outcomes.append(Outcome(spec.name, "retry", "SECUREFILE LOBs are not available in this tablespace. The table is being created with basic LOB storage."))
                    continue
                if (
                    kind != MSSQL
                    and _oracle_space_error(exc)
                    and not space_retried
                    and scope != SCOPE_DATA
                    and spec.name in committed
                ):
                    space_retried = True
                    securefile = True
                    _drop_partial(target, kind, spec.name)
                    outcomes.append(Outcome(
                        spec.name,
                        "retry",
                        "Oracle could not extend the LOB segment. The partial table is being rebuilt with compressed SECUREFILE storage.",
                    ))
                    continue
                message = redact_text(str(exc)) or "The table failed."
                if _oracle_space_error(exc):
                    message += " " + _oracle_space_hint(str(exc))
                outcomes.append(Outcome(spec.name, "failed", message))
                if committed or any(item.action == "dropped" for item in outcomes):
                    return _finish("Partially completed", f"Earlier {label} changes stayed committed. This attempt was not rolled back. " + message, outcomes, migration_id)
                return _finish("Failed", message, outcomes, migration_id)
        done += 1
        _progress(on_progress, done, total, spec.name)

    mismatched = []
    for spec in specs:
        if scope == SCOPE_SCHEMA or spec.name not in [item.name for item in outcomes if item.action == "data_copied"]:
            continue
        source_rows = int(count_source(spec.name))
        target_rows = _count(kind, target, spec.name)
        for item in outcomes:
            if item.name == spec.name and item.action == "data_copied":
                item.source_rows = source_rows
                item.target_rows = target_rows
        if target_rows != source_rows:
            mismatched.append(spec.name)
    if mismatched:
        return _finish("Verification failed", "Row counts do not match for: " + ", ".join(mismatched) + ".", outcomes, migration_id)
    replaced = any(item.action == "dropped" for item in outcomes)
    status = "Completed with warnings" if any(item.action == "skipped" for item in outcomes) else "Completed and verified"
    if status == "Completed and verified" and replaced:
        summary = f"Existing tables were replaced. {label} row counts match the {source_label} source."
    elif status == "Completed and verified":
        summary = f"{label} row counts match the {source_label} source."
    else:
        summary = f"The {label} migration finished with tables skipped. Existing tables were left unchanged."
    if scope == SCOPE_SCHEMA and status == "Completed and verified":
        summary = (
            f"Existing {label} tables were replaced. No rows were copied."
            if replaced
            else f"{label} tables were created. No rows were copied."
        )
    return _finish(status, summary, outcomes, migration_id)


def _begin_identity(kind: str, target, spec: TableSpec) -> bool:
    if kind != MSSQL or not any(column.identity for column in spec.columns):
        return False
    try:
        target.execute(f"SET IDENTITY_INSERT {quote_ident(kind, spec.name)} ON")
        return True
    except Exception:
        return False


def _end_identity(kind: str, target, spec: TableSpec, enabled: bool) -> None:
    if not enabled:
        return
    try:
        target.execute(f"SET IDENTITY_INSERT {quote_ident(kind, spec.name)} OFF")
    except Exception:
        pass


def _drop_partial(target, kind: str, name: str) -> None:
    try:
        target.execute(drop_table_sql(kind, name))
        target.commit()
    except Exception:
        try:
            target.rollback()
        except Exception:
            pass


def _oracle_space_error(exc: BaseException) -> bool:
    text = str(exc).lower()
    if "unable to extend" in text:
        return True
    return any(code in text for code in ("ora-01691", "ora-01653", "ora-01654", "ora-01683", "ora-01688"))


def _securefile_unsupported(exc: BaseException) -> bool:
    text = str(exc).lower()
    return any(code in text for code in ("ora-43853", "ora-00439", "ora-64307"))


def _oracle_space_hint(text: str) -> str:
    match = re.search(r"tablespace\s+([A-Za-z0-9_$#]+)", text, re.IGNORECASE)
    name = match.group(1) if match else "the destination tablespace"
    return (
        f"Tablespace {name} has no free extent for this LOB. "
        f"Add a datafile or turn on AUTOEXTEND for {name}, then run the migration again with Replace existing tables. "
        "Rows already written were committed and were not rolled back."
    )


def _count(kind: str, target, table: str) -> int:
    rows = target.query(f"SELECT COUNT(*) AS row_count FROM {quote_ident(kind, table)}")
    row = rows[0] if rows else {}
    return int(row.get("row_count") or row.get("ROW_COUNT") or row.get("COUNT(*)") or 0)


def _progress(on_progress, done, total, name) -> None:
    if on_progress is not None:
        on_progress(done, total, name)


def _finish(status: str, summary: str, outcomes: list[Outcome], migration_id: str) -> SqlMigrationRun:
    return SqlMigrationRun(status, summary, outcomes, migration_id)


class SqlTargetSession:
    """SQL Server or Oracle statements for one outbound PostgreSQL migration."""

    def __init__(self, connection, kind: str) -> None:
        self._connection = connection
        self.kind = _norm(kind)

    def execute(self, sql: str, params=None) -> None:
        cursor = self._connection.cursor()
        try:
            cursor.execute(sql, params or [])
        finally:
            cursor.close()

    def executemany(self, sql: str, rows) -> None:
        pending = list(rows)
        if not pending:
            return
        chunk = MSSQL_INSERT_CHUNK if self.kind == MSSQL else len(pending)
        for start in range(0, len(pending), chunk):
            cursor = self._connection.cursor()
            try:
                if self.kind == MSSQL:
                    try:
                        cursor.fast_executemany = True
                    except Exception:
                        pass
                cursor.executemany(sql, pending[start : start + chunk])
            finally:
                cursor.close()

    def query(self, sql: str, params=None) -> list[dict]:
        cursor = self._connection.cursor()
        try:
            cursor.execute(sql, params or [])
            if not cursor.description:
                return []
            columns = [str(col[0]).lower() if isinstance(col[0], str) else str(getattr(col, "name", col[0])).lower() for col in cursor.description]
            return [dict(zip(columns, row)) for row in cursor.fetchall()]
        finally:
            cursor.close()

    def commit(self) -> None:
        self._connection.commit()

    def rollback(self) -> None:
        self._connection.rollback()
