"""Oracle database connector."""

from __future__ import annotations

import re
from typing import Any

from backend.connectors.base import BaseConnector
from backend.core.exceptions import ConnectorError
from backend.models.schemas import DatabaseType


class OracleConnector(BaseConnector):
    """Oracle connector using oracledb."""

    db_type = DatabaseType.ORACLE

    def _format_connect_error(self, detail: str, user: str, host: str, port: int) -> str:
        opts = self.config.extra_options or {}
        display_host = str(opts.get("db_host") or host).strip()
        display_port = int(opts.get("db_port") or port)
        endpoint = f"{display_host}:{display_port}"
        low = detail.lower()
        service = (self.config.database or "").strip() or "(unset)"

        if "ora-12541" in low or "no listener" in low:
            return (
                f"No Oracle listener on {endpoint}. "
                "On the Linux host run: lsnrctl start  (then ALTER SYSTEM REGISTER;)."
            )
        if "connection refused" in low or "10061" in low:
            return (
                f"Oracle port closed on {endpoint}. "
                "Start the listener (lsnrctl start) or enable SSH tunnel if 1521 is firewalled."
            )
        if "dpy-4011" in low or "forcibly closed" in low or "10054" in low or "10053" in low:
            msg = (
                f"Oracle closed the connection to {endpoint} (service {service}). "
                "Confirm the TNS listener is running (lsnrctl status) and Db name is the "
                "service name (e.g. BANKDB)."
            )
            if user.lower() in {"oracle", "grid", "root", "postgres", "mongodb", "user"}:
                msg += (
                    f" '{user}' looks like an OS login — use the schema user in "
                    "DB username (e.g. BANKING, SYSTEM)."
                )
            return msg
        if "ora-01017" in low or "invalid username" in low:
            return (
                f"Oracle login failed for user '{user}' on {endpoint} "
                f"(service {service}). Check DB username/password."
            )
        if "ora-12514" in low or "listener does not currently know" in low:
            return (
                f"Oracle service '{service}' was not found on {endpoint}. "
                "Check Database / Service (e.g. BANKDB, orclpdb1)."
            )
        if (
            "ora-12505" in low
            or "dpy-6003" in low
            or "is not registered with the listener" in low
            or ("sid" in low and "not registered" in low)
        ):
            return (
                f"Oracle SID/service '{service}' is not registered with the listener on {endpoint}. "
                "On Migration, set 'Oracle service / SID' to the real service name from "
                "`lsnrctl status` (for example ORCL, XE, FREEPDB1) — not the PostgreSQL "
                "database name. Use the same Database/Service value that works on the Servers page."
            )
        return f"Oracle connection failed ({endpoint}): {detail}"

    def _dsn_candidates(self, oracledb: Any) -> list[tuple[str, str]]:
        """Build service_name and SID DSNs for the configured database name."""
        host = self.config.host
        port = int(self.config.port)
        name = (self.config.database or "").strip()
        if not name:
            raise ConnectorError("Oracle Db name / service name is required.")
        candidates: list[tuple[str, str]] = [
            ("service_name", oracledb.makedsn(host, port, service_name=name)),
            ("sid", oracledb.makedsn(host, port, sid=name)),
        ]
        # Deduplicate if makedsn forms collide
        seen: set[str] = set()
        unique: list[tuple[str, str]] = []
        for label, dsn in candidates:
            if dsn in seen:
                continue
            seen.add(dsn)
            unique.append((label, dsn))
        return unique

    def _connect(self) -> Any:
        try:
            import oracledb

            last_error: Exception | None = None
            for _label, dsn in self._dsn_candidates(oracledb):
                try:
                    conn = oracledb.connect(
                        user=self.config.username,
                        password=self.config.password,
                        dsn=dsn,
                        tcp_connect_timeout=10,
                    )
                except Exception as exc:
                    last_error = exc
                    low = str(exc).lower()
                    if "ora-01017" in low or "ora-28000" in low or "ora-01031" in low:
                        raise
                    continue
                try:
                    self._enter_container(conn)
                    return conn
                except Exception:
                    conn.close()
                    raise
            assert last_error is not None
            raise last_error
        except ImportError as exc:
            raise ConnectorError("oracledb not installed") from exc
        except ConnectorError:
            raise
        except Exception as exc:
            raise ConnectorError(
                self._format_connect_error(
                    str(exc),
                    self.config.username,
                    self.config.host,
                    self.config.port,
                )
            ) from exc

    def _enter_container(self, conn: Any) -> None:
        """Switch into a container after the listener service has already connected.

        CDB$ROOT and PDB$SEED are not listener service names. The DSN stays on
        the registered service (BANKDB); this session then enters the container
        the user picked.
        """
        container = str((self.config.extra_options or {}).get("oracle_container") or "").strip()
        if not container:
            return
        if not re.fullmatch(r"[A-Za-z][A-Za-z0-9_$#]*", container):
            raise ConnectorError(f"Oracle container name '{container}' is not valid.")
        cursor = conn.cursor()
        try:
            cursor.execute(f"ALTER SESSION SET CONTAINER = {container}")
        except Exception as exc:
            raise ConnectorError(
                f"Could not open Oracle container {container}. "
                f"The listener stays on service {self.config.database or '(unset)'}. "
                "Choose the PDB service (for example BANKDB), or connect with a common "
                f"user that can switch containers. {exc}"
            ) from exc
        finally:
            cursor.close()

    def test_connection(self) -> bool:
        conn = self._connect()
        try:
            cursor = conn.cursor()
            cursor.execute("SELECT 1 FROM DUAL")
            result = cursor.fetchone()
            cursor.close()
            return result[0] == 1
        finally:
            conn.close()

    def execute_query(
        self, query: str, params: tuple[Any, ...] | None = None
    ) -> list[dict[str, Any]]:
        conn = self._connect()
        try:
            cursor = conn.cursor()
            cursor.execute(query, params or ())
            if not cursor.description:
                return []
            # Oracle drivers often return uppercase column names even with aliases.
            columns = [str(col[0]).lower() for col in cursor.description]
            rows: list[dict[str, Any]] = []
            for row in cursor.fetchall():
                item: dict[str, Any] = {}
                for idx, col in enumerate(columns):
                    value = row[idx]
                    if value is not None and hasattr(value, "read"):
                        value = value.read()
                    item[col] = value
                rows.append(item)
            return rows
        finally:
            conn.close()

    def open_connection(self) -> Any:
        """Open one Oracle connection. The caller closes it."""
        return self._connect()

    def execute_script(self, script: str) -> None:
        conn = self._connect()
        try:
            cursor = conn.cursor()
            for statement in script.split(";"):
                stmt = statement.strip()
                if stmt:
                    cursor.execute(stmt)
            conn.commit()
            cursor.close()
        except Exception as exc:
            conn.rollback()
            raise ConnectorError(f"Script execution failed: {exc}") from exc
        finally:
            conn.close()

    def open_session(self) -> Any:
        """Return a live connection the caller must close."""
        return self._connect()

    @staticmethod
    def _fetch_dicts(
        conn: Any,
        setup_statements: list[str],
        query: str,
        params: tuple[Any, ...] | None = None,
    ) -> list[dict[str, Any]]:
        cursor = conn.cursor()
        try:
            for statement in setup_statements:
                stmt = statement.strip()
                if stmt:
                    cursor.execute(stmt)
            cursor.execute(query, params or ())
            if not cursor.description:
                return []
            columns = [str(col[0]).lower() for col in cursor.description]
            rows: list[dict[str, Any]] = []
            for row in cursor.fetchall():
                item: dict[str, Any] = {}
                for idx, col in enumerate(columns):
                    value = row[idx]
                    if value is not None and hasattr(value, "read"):
                        value = value.read()
                    item[col] = value
                rows.append(item)
            return rows
        finally:
            cursor.close()

    def execute_with_setup(
        self,
        setup_statements: list[str],
        query: str,
        params: tuple[Any, ...] | None = None,
    ) -> list[dict[str, Any]]:
        """Run setup DDL/DCL on the same session before a query (e.g. ALTER SESSION SET CONTAINER)."""
        conn = self._connect()
        try:
            return self._fetch_dicts(conn, setup_statements, query, params)
        finally:
            conn.close()

    def get_version(self) -> str:
        rows = self.execute_query(
            "SELECT BANNER AS version FROM v$version WHERE ROWNUM = 1"
        )
        if not rows:
            return "unknown"
        row = rows[0]
        for key in ("version", "banner"):
            value = row.get(key)
            if value is not None and str(value).strip():
                return str(value).strip()
        first = next(iter(row.values()), None)
        return str(first).strip() if first is not None else "unknown"
