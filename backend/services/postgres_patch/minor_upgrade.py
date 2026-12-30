"""PostgreSQL minor-version patch upgrade review.

A patch upgrade stays inside one major version, copies the cluster with
pg_basebackup, and does not use pg_upgrade. This module reads the live server
and builds the review. It does not stop the server, install packages, or
change a data directory.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Callable

QueryFunc = Callable[[str], list[dict]]

_VERSION = re.compile(r"(?:PostgreSQL\s+)?(\d+)(?:\.(\d+))?", re.IGNORECASE)
_CONFIG_FILES = ("postgresql.conf", "pg_hba.conf", "pg_ident.conf")

CURRENT_SERVER_SQL = """
SELECT current_setting('server_version') AS server_version,
       current_setting('data_directory') AS data_directory,
       current_setting('port') AS port,
       pg_is_in_recovery() AS in_recovery
"""

VERIFY_SQL = """
SELECT current_setting('server_version') AS server_version,
       current_setting('data_directory') AS data_directory,
       current_setting('port') AS port,
       pg_is_in_recovery() AS in_recovery,
       (SELECT count(*) FROM pg_database WHERE datallowconn) AS database_count,
       (SELECT count(*) FROM pg_roles) AS role_count
"""


@dataclass(frozen=True)
class Version:
    major: int
    minor: int

    def label(self) -> str:
        return f"{self.major}.{self.minor}"


@dataclass
class CurrentServer:
    version_text: str = ""
    version: Version | None = None
    data_directory: str = ""
    port: int = 0
    in_recovery: bool = False
    error: str = ""


@dataclass
class UpgradeReview:
    ready: bool
    blockers: list[str] = field(default_factory=list)
    steps: list[str] = field(default_factory=list)
    current_version: str = ""
    target_version: str = ""
    method: str = "pg_basebackup"
    pg_upgrade_required: bool = False


def parse_version(text: str) -> Version | None:
    match = _VERSION.search(text or "")
    if not match:
        return None
    major = int(match.group(1))
    minor = int(match.group(2) or 0)
    if major <= 0:
        return None
    return Version(major, minor)


def read_current_server(query: QueryFunc) -> CurrentServer:
    """Read version, data directory, port, and recovery state. Read-only."""
    current = CurrentServer()
    try:
        rows = query(CURRENT_SERVER_SQL)
    except Exception as exc:
        current.error = str(exc).strip() or "The current PostgreSQL server could not be read."
        return current
    row = rows[0] if rows else {}
    current.version_text = str(row.get("server_version") or "").strip()
    current.version = parse_version(current.version_text)
    current.data_directory = str(row.get("data_directory") or "").strip()
    current.in_recovery = bool(row.get("in_recovery"))
    try:
        current.port = int(str(row.get("port") or "0"))
    except ValueError:
        current.port = 0
    if current.version is None:
        current.error = "The current PostgreSQL version could not be read."
    elif not current.data_directory:
        current.error = "The current data directory could not be read."
    elif current.port <= 0:
        current.error = "The current port could not be read."
    return current


def review_minor_upgrade(
    current: CurrentServer,
    *,
    target_version: str,
    new_data_directory: str,
    test_port: str = "",
    backup_confirmed: bool = False,
    compatibility_confirmed: bool = False,
    rollback_confirmed: bool = False,
    maintenance_confirmed: bool = False,
) -> UpgradeReview:
    """Return the patch-upgrade review. Blockers keep the upgrade closed."""
    review = UpgradeReview(ready=False)
    if current.error:
        review.blockers.append(current.error)
        return review
    if current.version is None:
        review.blockers.append("The current PostgreSQL version could not be read.")
        return review

    review.current_version = current.version.label()
    target = parse_version(target_version)
    if target is None:
        review.blockers.append("Enter the target version as major.minor, for example 16.14.")
    else:
        review.target_version = target.label()
        if target.major != current.version.major:
            review.blockers.append(
                f"PostgreSQL {current.version.label()} to {target.label()} is a major upgrade. "
                "This patch upgrade stays within the same major version and does not use pg_upgrade."
            )
        elif (target.major, target.minor) <= (current.version.major, current.version.minor):
            review.blockers.append(
                f"Target version {target.label()} is not newer than the current version {current.version.label()}."
            )

    if current.in_recovery:
        review.blockers.append("This server is in recovery. Run the patch upgrade on the primary.")

    new_dir = (new_data_directory or "").strip()
    path_error = _data_directory_error(current.data_directory, new_dir)
    if path_error:
        review.blockers.append(path_error)

    final_port, port_error = _final_port(current.port, test_port)
    if port_error:
        review.blockers.append(port_error)

    if not backup_confirmed:
        review.blockers.append("Confirm that a current backup exists before the patch upgrade.")
    if not compatibility_confirmed:
        review.blockers.append("Confirm the compatibility checks for this minor version.")
    if not rollback_confirmed:
        review.blockers.append("Confirm that the old cluster is kept until the new server is verified.")
    if not maintenance_confirmed:
        review.blockers.append("Confirm the approved maintenance window. Final cutover needs downtime.")

    if review.blockers:
        return review

    review.ready = True
    review.steps = _steps(current, target or current.version, new_dir, final_port)
    return review


def format_upgrade_review(review: UpgradeReview) -> str:
    lines = [
        "PostgreSQL patch upgrade review",
        f"Current version: {review.current_version or '—'}",
        f"Target version: {review.target_version or '—'}",
        "Upgrade type: minor/patch upgrade",
        f"Method: {review.method}",
        "pg_upgrade required: no",
        "",
    ]
    if review.blockers:
        lines.append("The patch upgrade stays closed:")
        lines.extend(f"- {item}" for item in review.blockers)
        return "\n".join(lines)
    lines.append("Reviewed steps:")
    lines.extend(f"{index}. {step}" for index, step in enumerate(review.steps, start=1))
    lines.extend(
        [
            "",
            "This review does not stop the server, install packages, or change the data directory.",
            "Keep the old cluster until the new server is verified.",
        ]
    )
    return "\n".join(lines)


def verify_upgraded_server(query: QueryFunc, *, target_version: str, data_directory: str, port: int) -> str:
    """Read the server after cutover. Does not change the database."""
    target = parse_version(target_version)
    if target is None:
        return "Enter the target version before verifying the upgraded server."
    try:
        rows = query(VERIFY_SQL)
    except Exception as exc:
        return f"The upgraded server could not be read: {exc}"
    row = rows[0] if rows else {}
    version = parse_version(str(row.get("server_version") or ""))
    directory = str(row.get("data_directory") or "").strip()
    try:
        live_port = int(str(row.get("port") or "0"))
    except ValueError:
        live_port = 0
    lines = [
        "PostgreSQL patch upgrade verification",
        f"Version: {version.label() if version else 'unreadable'}",
        f"Data directory: {directory or 'unreadable'}",
        f"Port: {live_port or 'unreadable'}",
        f"Databases: {row.get('database_count', 'unreadable')}",
        f"Roles: {row.get('role_count', 'unreadable')}",
    ]
    problems: list[str] = []
    if version is None or (version.major, version.minor) != (target.major, target.minor):
        problems.append(f"Version is not {target.label()}.")
    if directory != data_directory.strip():
        problems.append(f"Data directory is not {data_directory.strip()}.")
    if live_port != port:
        problems.append(f"Port is not {port}.")
    if bool(row.get("in_recovery")):
        problems.append("The server is in recovery.")
    if problems:
        lines.append("")
        lines.append("Verification did not pass:")
        lines.extend(f"- {item}" for item in problems)
    else:
        lines.append("")
        lines.append("Version, data directory, and port match the reviewed patch upgrade.")
    return "\n".join(lines)


def _data_directory_error(current: str, new_dir: str) -> str:
    if not new_dir:
        return "Enter the new data directory."
    if not _absolute(new_dir):
        return "The new data directory must be an absolute path."
    current_norm = _normalize(current)
    new_norm = _normalize(new_dir)
    if new_norm == current_norm:
        return "The new data directory must be different from the current data directory."
    if new_norm.startswith(current_norm + "/") or current_norm.startswith(new_norm + "/"):
        return "The new data directory must not sit inside the current data directory, or contain it."
    return ""


def _final_port(current_port: int, test_port: str) -> tuple[int, str]:
    text = (test_port or "").strip()
    if not text:
        return current_port, ""
    try:
        port = int(text)
    except ValueError:
        return 0, "The temporary test port must be a whole number."
    if port < 1 or port > 65535:
        return 0, "The temporary test port must be between 1 and 65535."
    if port == current_port:
        return 0, "A temporary test port must be different from the current port."
    return port, ""


def _steps(current: CurrentServer, target: Version, new_dir: str, final_port: int) -> list[str]:
    old_dir = current.data_directory
    return [
        f"Verify the current server: version {current.version.label() if current.version else current.version_text}, data directory {old_dir}, port {current.port}.",
        f"Stop the old server for data directory {old_dir} and confirm no postgres process is still running.",
        f"Install PostgreSQL {target.label()} binaries for major version {target.major}. Do not use pg_upgrade.",
        f"Create {new_dir}, owned by the database owner, with mode 700.",
        f"Initialize {new_dir} with initdb, start it once, stop it, and leave that new directory empty before the base backup.",
        f"Start the old {current.version.label() if current.version else ''} server again on port {current.port}.",
        f"Take the base backup from the old server into {new_dir} with pg_basebackup, progress, and WAL streaming.",
        f"Confirm {new_dir} contains PG_VERSION, base, global, pg_wal, and pg_xact.",
        "Copy " + ", ".join(_CONFIG_FILES) + f" from {old_dir} to {new_dir} and review them.",
        f"Set data_directory to {new_dir} and port to {final_port}.",
        f"Stop the old server in {old_dir}. Keep that directory for rollback.",
        f"Start PostgreSQL {target.label()} from {new_dir}.",
        "Verify version, databases, tables, roles, data directory, port, and WAL.",
        "Check the server log for readiness to accept connections.",
    ]


def _absolute(path: str) -> bool:
    return path.startswith("/") or (len(path) > 2 and path[1] == ":" and path[2] in "\\/")


def _normalize(path: str) -> str:
    return path.strip().replace("\\", "/").rstrip("/").lower()
