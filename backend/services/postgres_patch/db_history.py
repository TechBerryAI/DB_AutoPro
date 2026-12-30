"""Optional patch history table inside the target PostgreSQL database."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any

from backend.models.schemas import OperationStatus, PatchHistoryEntry
from backend.services.mysql_patch.redaction import redact_text
from backend.services.postgres_patch.identity import patch_identity_key

SCHEMA = "dbautopro"
TABLE = "patch_history"
FQN = f"{SCHEMA}.{TABLE}"

_ENSURE_SCHEMA = f"CREATE SCHEMA IF NOT EXISTS {SCHEMA}"
_ENSURE_TABLE = f"""
CREATE TABLE IF NOT EXISTS {FQN} (
    patch_id uuid PRIMARY KEY,
    checksum_sha256 text NOT NULL,
    patch_name text,
    description text,
    system_identifier text,
    database_oid text,
    database_name text,
    target_host text,
    operator text,
    confirmed_by text,
    status text,
    apply_result text,
    verification_status text,
    started_at timestamptz,
    finished_at timestamptz,
    duration_seconds numeric,
    lock_timeout_seconds int,
    statement_timeout_minutes int,
    rollback_of uuid NULL,
    rollback_checksum text NULL,
    app_version text
)
"""

_INSERT_SQL = f"""
INSERT INTO {FQN} (
    patch_id, checksum_sha256, patch_name, description, system_identifier, database_oid,
    database_name, target_host, operator, confirmed_by, status, apply_result,
    verification_status, started_at, finished_at, duration_seconds,
    lock_timeout_seconds, statement_timeout_minutes, rollback_of, rollback_checksum, app_version
) VALUES (
    %(patch_id)s::uuid, %(checksum_sha256)s, %(patch_name)s, %(description)s,
    %(system_identifier)s, %(database_oid)s, %(database_name)s, %(target_host)s,
    %(operator)s, %(confirmed_by)s, %(status)s, %(apply_result)s, %(verification_status)s,
    %(started_at)s, %(finished_at)s, %(duration_seconds)s,
    %(lock_timeout_seconds)s, %(statement_timeout_minutes)s,
    %(rollback_of)s, %(rollback_checksum)s, %(app_version)s
)
ON CONFLICT (patch_id) DO UPDATE SET
    status = EXCLUDED.status,
    apply_result = EXCLUDED.apply_result,
    verification_status = EXCLUDED.verification_status,
    finished_at = EXCLUDED.finished_at,
    duration_seconds = EXCLUDED.duration_seconds
"""

_UPDATE_SQL = f"""
UPDATE {FQN}
SET status = %(status)s,
    apply_result = %(apply_result)s,
    verification_status = %(verification_status)s,
    finished_at = %(finished_at)s,
    duration_seconds = %(duration_seconds)s
WHERE patch_id = %(patch_id)s::uuid
"""

_SELECT_IDENTITIES_SQL = f"""
SELECT checksum_sha256, system_identifier, database_oid, status
FROM {FQN}
WHERE checksum_sha256 IS NOT NULL
  AND system_identifier IS NOT NULL
  AND database_oid IS NOT NULL
"""

_TABLE_EXISTS_SQL = "SELECT to_regclass(%s)"


class DatabaseHistoryError(Exception):
    """The target-database patch history table could not be used."""


@dataclass
class DatabaseHistoryIdentities:
    completed: set[tuple[str, str, str]]
    running: set[tuple[str, str, str]]


def _require_autocommit(connection, enabled: bool = True) -> None:
    try:
        connection.autocommit = enabled
    except Exception as exc:
        raise DatabaseHistoryError(
            redact_text(f"Could not set connection.autocommit={enabled} ({exc})")
            or f"Could not set connection.autocommit={enabled}."
        ) from exc


def ensure_history_table(connection) -> None:
    """Create schema/table if missing. Raises DatabaseHistoryError on failure."""
    try:
        previous = bool(getattr(connection, "autocommit", False))
        _require_autocommit(connection, True)
        with connection.cursor() as cursor:
            cursor.execute(_ENSURE_SCHEMA)
            cursor.execute(_ENSURE_TABLE)
        _require_autocommit(connection, previous)
    except DatabaseHistoryError:
        raise
    except Exception as exc:
        raise DatabaseHistoryError(
            redact_text(f"Could not create {FQN} ({exc})")
            or f"Could not create {FQN}."
        ) from exc


def history_table_exists(connection) -> bool:
    """Read-only check. Does not create schema or table."""
    try:
        with connection.cursor() as cursor:
            cursor.execute(_TABLE_EXISTS_SQL, (FQN,))
            row = cursor.fetchone()
    except Exception as exc:
        raise DatabaseHistoryError(
            redact_text(f"Could not check {FQN} ({exc})") or f"Could not check {FQN}."
        ) from exc
    if row is None:
        return False
    value = row[0] if not isinstance(row, dict) else next(iter(row.values()))
    return value is not None


def read_history_identities(connection) -> DatabaseHistoryIdentities:
    """Read completed/running identities. Does not create the table (validation-safe)."""
    try:
        if not history_table_exists(connection):
            return DatabaseHistoryIdentities(completed=set(), running=set())
        with connection.cursor() as cursor:
            cursor.execute(_SELECT_IDENTITIES_SQL)
            rows = cursor.fetchall() or []
    except DatabaseHistoryError:
        raise
    except Exception as exc:
        raise DatabaseHistoryError(
            redact_text(f"Could not read {FQN} ({exc})") or f"Could not read {FQN}."
        ) from exc
    completed: set[tuple[str, str, str]] = set()
    running: set[tuple[str, str, str]] = set()
    for row in rows:
        data = _row_dict(row, ("checksum_sha256", "system_identifier", "database_oid", "status"))
        checksum = str(data.get("checksum_sha256") or "").strip().lower()
        system_identifier = str(data.get("system_identifier") or "").strip()
        database_oid = str(data.get("database_oid") or "").strip()
        status = str(data.get("status") or "").strip().lower()
        if not checksum or not system_identifier or not database_oid:
            continue
        key = patch_identity_key(checksum, system_identifier, database_oid)
        if status == OperationStatus.COMPLETED.value:
            completed.add(key)
        elif status == OperationStatus.RUNNING.value:
            running.add(key)
    return DatabaseHistoryIdentities(completed=completed, running=running)


def insert_history_row(connection, entry: PatchHistoryEntry, *, app_version: str = "") -> None:
    """Insert or upsert one history row using the current connection (may be mid-transaction)."""
    params = _entry_params(entry, app_version=app_version)
    try:
        with connection.cursor() as cursor:
            cursor.execute(_INSERT_SQL, params)
    except Exception as exc:
        raise DatabaseHistoryError(
            redact_text(f"Could not write {FQN} ({exc})") or f"Could not write {FQN}."
        ) from exc


def update_history_row(connection, entry: PatchHistoryEntry) -> None:
    """Update status fields after a non-transactional or cancelled run."""
    params = {
        "patch_id": entry.patch_id,
        "status": entry.status.value if hasattr(entry.status, "value") else str(entry.status),
        "apply_result": entry.apply_result or "",
        "verification_status": entry.verification_status or "",
        "finished_at": entry.finished_at,
        "duration_seconds": entry.duration_seconds,
    }
    try:
        with connection.cursor() as cursor:
            cursor.execute(_UPDATE_SQL, params)
        if not getattr(connection, "autocommit", False):
            connection.commit()
    except Exception as exc:
        raise DatabaseHistoryError(
            redact_text(f"Could not update {FQN} ({exc})") or f"Could not update {FQN}."
        ) from exc


def insert_running_row_committed(connection, entry: PatchHistoryEntry, *, app_version: str = "") -> None:
    """Insert a running row and commit it (non-transactional scripts)."""
    previous = bool(getattr(connection, "autocommit", False))
    _require_autocommit(connection, True)
    try:
        ensure_history_table(connection)
        insert_history_row(connection, entry, app_version=app_version)
    finally:
        _require_autocommit(connection, previous)


def mark_failed_on_fresh_connection(
    open_connection,
    entry: PatchHistoryEntry,
    *,
    apply_result: str,
    app_version: str = "",
) -> str | None:
    """Update a running DB row to failed using a fresh autocommit connection.

    Returns an error note when the update fails, otherwise None.
    """
    connection = None
    try:
        connection = open_connection()
        _require_autocommit(connection, True)
        if not history_table_exists(connection):
            return None
        entry.status = OperationStatus.FAILED
        entry.apply_result = apply_result
        entry.finished_at = entry.finished_at or datetime.now(timezone.utc)
        update_history_row(connection, entry)
        return None
    except Exception as exc:
        return redact_text(f"Could not update {FQN} after failure ({exc})") or f"Could not update {FQN}."
    finally:
        if connection is not None:
            try:
                connection.close()
            except Exception:
                pass


def _entry_params(entry: PatchHistoryEntry, *, app_version: str) -> dict[str, Any]:
    rollback_of = (entry.rollback_of or "").strip() or None
    return {
        "patch_id": entry.patch_id,
        "checksum_sha256": (entry.checksum_sha256 or "").strip().lower(),
        "patch_name": entry.patch_name or "",
        "description": entry.description or "",
        "system_identifier": entry.system_identifier or "",
        "database_oid": entry.database_oid or "",
        "database_name": entry.target_database or "",
        "target_host": entry.target_host or "",
        "operator": entry.executed_by or "",
        "confirmed_by": entry.confirmed_by or "",
        "status": entry.status.value if hasattr(entry.status, "value") else str(entry.status),
        "apply_result": entry.apply_result or "",
        "verification_status": entry.verification_status or "",
        "started_at": entry.executed_at or datetime.now(timezone.utc),
        "finished_at": entry.finished_at,
        "duration_seconds": entry.duration_seconds,
        "lock_timeout_seconds": int(entry.lock_timeout_seconds or 0),
        "statement_timeout_minutes": int(entry.statement_timeout_minutes or 0),
        "rollback_of": rollback_of,
        "rollback_checksum": (entry.rollback_checksum or "").strip() or None,
        "app_version": app_version or "",
    }


def _row_dict(row: Any, columns: tuple[str, ...]) -> dict[str, Any]:
    if isinstance(row, dict):
        return {str(k).lower(): v for k, v in row.items()}
    if hasattr(row, "keys"):
        return {str(k).lower(): row[k] for k in row.keys()}
    return {columns[i]: row[i] for i in range(min(len(columns), len(row)))}
