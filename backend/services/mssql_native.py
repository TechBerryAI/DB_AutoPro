"""Native SQL Server BACKUP / RESTORE workflow (T-SQL executed by the server).

SQL Server writes and reads backup files on its own machine, so every path in
this module is a path on the SQL Server host. When the server is this PC that is
an ordinary local path. For a remote server the folder must exist there and be
writable by the SQL Server service account.

The workflow talks to the server through a small ``MssqlServer`` session so the
logic can be tested with a fake session.
"""

from __future__ import annotations

import re
import socket
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, Callable

from backend.connectors.base import ConnectionInfo
from backend.models.schemas import BackupMode

ProgressFn = Callable[[float, str], None]

SYSTEM_NO_BACKUP = {"tempdb"}
LOCAL_HOSTS = {"localhost", "127.0.0.1", "::1", ".", "(local)", "0.0.0.0"}

_BACKUP_TYPE_LABELS = {
    "D": "Full",
    "I": "Differential",
    "L": "Log",
    "F": "File or filegroup",
    "G": "Differential file",
    "P": "Partial",
    "Q": "Differential partial",
}
_HEADER_TYPES = {1: "Full", 2: "Log", 4: "File", 5: "Differential", 6: "Differential file", 7: "Partial", 8: "Differential partial"}


class MssqlNativeError(Exception):
    """A SQL Server backup or restore problem with a user-facing message."""


# ---------------------------------------------------------------------------
# Session
# ---------------------------------------------------------------------------

_PREFIX = re.compile(r"^(\[[^\]]*\])+\s*")


def clean_sql_message(text: str) -> str:
    """Remove ODBC driver prefixes so the message reads like the SQL Server error."""
    lines = []
    for line in str(text or "").splitlines():
        line = _PREFIX.sub("", line.strip())
        if line:
            lines.append(line)
    return " ".join(lines)


def explain_error(message: str) -> str:
    """Add a plain-language hint for the failures people hit most often."""
    text = clean_sql_message(message)
    low = text.lower()
    hints = []
    if "operating system error 5" in low or "access is denied" in low:
        hints.append(
            "The SQL Server service account has no permission on that folder. "
            "Grant it read/write access, or choose another folder."
        )
    if "operating system error 3" in low or "path specified" in low or "cannot find the path" in low:
        hints.append("The folder does not exist on the SQL Server machine. Create it there or pick an existing one.")
    if "operating system error 2" in low:
        hints.append("The file was not found on the SQL Server machine.")
    if "operating system error 112" in low or "not enough space" in low:
        hints.append("The disk on the SQL Server machine is full.")
    if "exclusive access could not be obtained" in low:
        hints.append("Other sessions are using the database. Close them and try again.")
    if "permission denied" in low or "not allowed" in low and "backup" in low:
        hints.append("This login needs the sysadmin, dbcreator or db_backupoperator role.")
    if "compression is not supported" in low:
        hints.append("Turn off backup compression for this edition of SQL Server.")
    if hints:
        return f"{text} {' '.join(hints)}"
    return text


class MssqlServer:
    """One autocommit SQL Server session (BACKUP and RESTORE cannot run in a transaction)."""

    def __init__(self, info: ConnectionInfo, database: str = "master") -> None:
        from backend.connectors.mssql import MSSQLConnector

        self._info = info
        self._connector = MSSQLConnector(info)
        self._conn = self._connector.open_admin_connection(database)

    def query(self, sql: str, params: tuple = ()) -> list[dict[str, Any]]:
        cursor = self._conn.cursor()
        try:
            if params:
                cursor.execute(sql, params)
            else:
                cursor.execute(sql)
            # Multi-statement batches (and some procedures) expose rows only after
            # advancing past empty result sets.
            while True:
                if cursor.description:
                    names = [col[0] for col in cursor.description]
                    return [dict(zip(names, row)) for row in cursor.fetchall()]
                if not cursor.nextset():
                    return []
        except Exception as exc:
            raise MssqlNativeError(explain_error(str(exc))) from exc
        finally:
            try:
                cursor.close()
            except Exception:
                pass

    def run(self, sql: str, on_message: Callable[[str], None] | None = None) -> list[str]:
        """Run one statement and drain every result set so it really finishes.

        BACKUP and RESTORE report progress as informational messages; the
        statement is only complete once ``nextset`` is exhausted.
        """
        cursor = self._conn.cursor()
        messages: list[str] = []

        def pump() -> None:
            raw = getattr(cursor, "messages", None)
            if not raw:
                return
            for item in list(raw):
                text = clean_sql_message(item[1] if isinstance(item, (tuple, list)) and len(item) > 1 else item)
                if text:
                    messages.append(text)
                    if on_message:
                        on_message(text)
            try:
                del raw[:]
            except Exception:
                pass

        try:
            cursor.execute(sql)
            pump()
            while cursor.nextset():
                pump()
            pump()
            return messages
        except Exception as exc:
            raise MssqlNativeError(explain_error(str(exc))) from exc
        finally:
            try:
                cursor.close()
            except Exception:
                pass

    def close(self) -> None:
        try:
            self._conn.close()
        except Exception:
            pass


ServerFactory = Callable[[ConnectionInfo, str], Any]


def default_server_factory(info: ConnectionInfo, database: str = "master") -> MssqlServer:
    try:
        return MssqlServer(info, database)
    except MssqlNativeError:
        raise
    except Exception as exc:
        raise MssqlNativeError(f"Could not connect to SQL Server: {clean_sql_message(str(exc))}") from exc


# ---------------------------------------------------------------------------
# Small helpers
# ---------------------------------------------------------------------------

def quote_name(name: str) -> str:
    return "[" + str(name).replace("]", "]]") + "]"


def quote_literal(value: str) -> str:
    return "N'" + str(value).replace("'", "''") + "'"


def is_local_server(info: ConnectionInfo) -> bool:
    """True when SQL Server runs on this PC (so local file dialogs make sense)."""
    opts = info.extra_options or {}
    if opts.get("ssh_enabled"):
        return False
    host = str(info.host or "").strip().lower()
    if host in LOCAL_HOSTS:
        return True
    try:
        mine = {socket.gethostname().lower(), socket.getfqdn().lower()}
    except Exception:
        mine = set()
    return host.split(",")[0].split("\\")[0] in mine


def path_style(path: str, platform: str = "") -> str:
    """Return the separator used by the server's file system."""
    if platform.lower() == "linux":
        return "/"
    if platform.lower() == "windows":
        return "\\"
    if path.startswith("/") and not path.startswith("//"):
        return "/"
    return "\\"


def join_server_path(folder: str, name: str, sep: str) -> str:
    folder = folder.rstrip("/\\")
    return f"{folder}{sep}{name}" if folder else name


def server_dirname(path: str) -> str:
    cut = max(path.rfind("\\"), path.rfind("/"))
    return path[:cut] if cut > 0 else ""


def server_basename(path: str) -> str:
    return path[max(path.rfind("\\"), path.rfind("/")) + 1 :]


def _safe_file_part(name: str) -> str:
    return re.sub(r"[^\w.\-]+", "_", name).strip("_") or "database"


def _check_path_text(path: str, what: str) -> None:
    if any(ord(ch) < 32 for ch in path):
        raise MssqlNativeError(f"The {what} contains control characters.")


def _first(rows: list[dict], key: str, default: Any = None) -> Any:
    if not rows:
        return default
    row = rows[0]
    if key in row:
        return row[key]
    lowered = {str(k).lower(): v for k, v in row.items()}
    return lowered.get(key.lower(), default)


def _get(row: dict, key: str, default: Any = None) -> Any:
    if key in row:
        return row[key]
    lowered = {str(k).lower(): v for k, v in row.items()}
    return lowered.get(key.lower(), default)


@dataclass
class ServerFacts:
    edition: str = ""
    engine_edition: int = 0
    version: str = ""
    server_name: str = ""
    platform: str = "Windows"
    backup_dir: str = ""
    data_dir: str = ""
    log_dir: str = ""

    @property
    def is_express(self) -> bool:
        return self.engine_edition == 4 or "express" in self.edition.lower()

    @property
    def sep(self) -> str:
        return "/" if self.platform.lower() == "linux" else "\\"


def read_server_facts(server) -> ServerFacts:
    facts = ServerFacts()
    try:
        rows = server.query(
            "SELECT CAST(SERVERPROPERTY('Edition') AS nvarchar(128)) AS edition, "
            "CAST(SERVERPROPERTY('EngineEdition') AS int) AS engine_edition, "
            "CAST(SERVERPROPERTY('ProductVersion') AS nvarchar(32)) AS version, "
            "CAST(SERVERPROPERTY('InstanceDefaultBackupPath') AS nvarchar(512)) AS backup_dir, "
            "CAST(SERVERPROPERTY('InstanceDefaultDataPath') AS nvarchar(512)) AS data_dir, "
            "CAST(SERVERPROPERTY('InstanceDefaultLogPath') AS nvarchar(512)) AS log_dir, "
            "CAST(@@SERVERNAME AS nvarchar(256)) AS server_name"
        )
        facts.edition = str(_first(rows, "edition", "") or "")
        facts.engine_edition = int(_first(rows, "engine_edition", 0) or 0)
        facts.version = str(_first(rows, "version", "") or "")
        facts.server_name = str(_first(rows, "server_name", "") or "")
        facts.backup_dir = str(_first(rows, "backup_dir", "") or "")
        facts.data_dir = str(_first(rows, "data_dir", "") or "")
        facts.log_dir = str(_first(rows, "log_dir", "") or "")
    except MssqlNativeError:
        pass
    try:
        facts.platform = str(_first(server.query("SELECT host_platform FROM sys.dm_os_host_info"), "host_platform", "Windows") or "Windows")
    except MssqlNativeError:
        facts.platform = "Windows"
    return facts


def default_backup_dir(server, facts: ServerFacts) -> str:
    if facts.backup_dir:
        return facts.backup_dir
    try:
        rows = server.query(
            "DECLARE @d nvarchar(512); "
            "EXEC master.dbo.xp_instance_regread N'HKEY_LOCAL_MACHINE', "
            "N'Software\\Microsoft\\MSSQLServer\\MSSQLServer', N'BackupDirectory', @d OUTPUT; "
            "SELECT @d AS backup_dir"
        )
        found = str(_first(rows, "backup_dir", "") or "")
        if found:
            return found
    except MssqlNativeError:
        pass
    return "/var/opt/mssql/data" if facts.platform.lower() == "linux" else ""


def default_data_dirs(server, facts: ServerFacts) -> tuple[str, str]:
    """Return the (data, log) folders new databases are created in."""
    data_dir, log_dir = facts.data_dir, facts.log_dir
    if not data_dir or not log_dir:
        try:
            rows = server.query(
                "SELECT file_id, physical_name FROM sys.master_files WHERE database_id = 1 AND file_id IN (1, 2)"
            )
            for row in rows:
                folder = server_dirname(str(_get(row, "physical_name", "") or ""))
                if int(_get(row, "file_id", 0) or 0) == 1:
                    data_dir = data_dir or folder
                else:
                    log_dir = log_dir or folder
        except MssqlNativeError:
            pass
    data_dir = data_dir.rstrip("/\\")
    log_dir = (log_dir or data_dir).rstrip("/\\")
    return data_dir, log_dir


def file_status(server, path: str) -> tuple[bool, bool, bool] | None:
    """Return (file_exists, is_directory, parent_exists) or None if it cannot be checked."""
    try:
        rows = server.query(f"EXEC master.dbo.xp_fileexist {quote_literal(path)}")
    except MssqlNativeError:
        return None
    if not rows:
        return None
    values = list(rows[0].values())
    if len(values) < 3:
        return None
    return bool(values[0]), bool(values[1]), bool(values[2])


def database_info(server, name: str) -> dict | None:
    rows = server.query(
        "SELECT name, state_desc, recovery_model_desc, is_read_only, source_database_id, "
        "user_access_desc FROM sys.databases WHERE name = ?",
        (name,),
    )
    return rows[0] if rows else None


_PERCENT = re.compile(r"(\d+)\s+percent", re.I)


def _percent_reporter(progress: ProgressFn | None, start: float, end: float, label: str):
    def on_message(text: str) -> None:
        if progress is None:
            return
        match = _PERCENT.search(text)
        if match:
            pct = min(100, int(match.group(1))) / 100.0
            progress(start + (end - start) * pct, f"{label} {int(pct * 100)}%")

    return on_message


# ---------------------------------------------------------------------------
# Backup
# ---------------------------------------------------------------------------

@dataclass
class MssqlBackupOptions:
    database: str
    mode: BackupMode = BackupMode.FULL
    path: str = ""            # file path on the SQL Server host, or ""
    folder: str = ""          # folder on the SQL Server host, or ""
    compression: bool = False
    checksum: bool = True
    copy_only: bool = False
    verify: bool = True


@dataclass
class MssqlBackupOutcome:
    path: str
    database: str
    kind: str
    size_bytes: int = 0
    compressed: bool = False
    checksum: bool = False
    copy_only: bool = False
    verified: bool = False
    finished: str = ""
    server_name: str = ""
    first_lsn: str = ""
    last_lsn: str = ""
    notes: list[str] = field(default_factory=list)
    messages: list[str] = field(default_factory=list)

    def summary_lines(self) -> list[str]:
        lines = [f"Database: {self.database} ({self.kind} backup)", f"File on SQL Server: {self.path}"]
        if self.size_bytes:
            lines.append(f"Size: {_format_size(self.size_bytes)}" + (" (compressed)" if self.compressed else ""))
        flags = []
        flags.append("checksums on" if self.checksum else "checksums off")
        if self.copy_only:
            flags.append("copy-only")
        flags.append("verified with RESTORE VERIFYONLY" if self.verified else "not verified")
        lines.append("Options: " + ", ".join(flags))
        if self.finished:
            lines.append(f"Finished: {self.finished}")
        lines.extend(self.notes)
        return lines


def _format_size(size: int) -> str:
    value = float(size)
    for unit in ("bytes", "KB", "MB", "GB", "TB"):
        if value < 1024 or unit == "TB":
            return f"{int(value)} bytes" if unit == "bytes" else f"{value:.1f} {unit}"
        value /= 1024
    return f"{size} bytes"


def backup_kind(mode: BackupMode) -> str:
    if mode == BackupMode.DIFFERENTIAL:
        return "Differential"
    if mode == BackupMode.INCREMENTAL:
        return "Transaction log"
    return "Full"


def build_backup_sql(
    database: str,
    path: str,
    mode: BackupMode,
    *,
    compression: bool,
    checksum: bool,
    copy_only: bool,
    name: str = "",
) -> str:
    log = mode == BackupMode.INCREMENTAL
    head = f"BACKUP LOG {quote_name(database)}" if log else f"BACKUP DATABASE {quote_name(database)}"
    options: list[str] = []
    if mode == BackupMode.DIFFERENTIAL:
        options.append("DIFFERENTIAL")
    options.append("INIT")
    if name:
        options.append(f"NAME = {quote_literal(name[:128])}")
    if compression:
        options.append("COMPRESSION")
    if checksum:
        options.append("CHECKSUM")
    if copy_only:
        options.append("COPY_ONLY")
    options.append("STATS = 10")
    return f"{head} TO DISK = {quote_literal(path)} WITH {', '.join(options)}"


def build_backup_filename(database: str, mode: BackupMode, when: datetime | None = None) -> str:
    stamp = (when or datetime.now()).strftime("%Y%m%d_%H%M%S")
    tag = {BackupMode.FULL: "full", BackupMode.DIFFERENTIAL: "diff", BackupMode.INCREMENTAL: "log"}.get(mode, "full")
    ext = "trn" if mode == BackupMode.INCREMENTAL else "bak"
    return f"{_safe_file_part(database)}_{tag}_{stamp}.{ext}"


def _resolve_backup_target(server, facts: ServerFacts, options: MssqlBackupOptions) -> str:
    """Return the final file path on the server and check the folder is usable."""
    sep = facts.sep
    raw_file = (options.path or "").strip()
    raw_folder = (options.folder or "").strip()
    _check_path_text(raw_file + raw_folder, "backup path")

    if raw_file:
        target = raw_file
        status = file_status(server, target)
        if status is not None:
            exists, is_dir, parent_ok = status
            if is_dir:
                target = join_server_path(raw_file, build_backup_filename(options.database, options.mode), sep)
                status = file_status(server, target)
                if status is not None and status[0]:
                    raise MssqlNativeError(f"{target} already exists. Choose a different file name.")
            elif exists:
                raise MssqlNativeError(
                    f"{target} already exists on the SQL Server machine. Choose a different file name "
                    "so the existing backup is not overwritten."
                )
            elif not parent_ok:
                raise MssqlNativeError(
                    f"The folder {server_dirname(target) or target} does not exist on the SQL Server machine."
                )
        return target

    folder = raw_folder or default_backup_dir(server, facts)
    if not folder:
        raise MssqlNativeError(
            "Enter a backup folder. SQL Server could not report a default backup folder."
        )
    status = file_status(server, folder)
    if status is not None and not status[1]:
        raise MssqlNativeError(
            f"The folder {folder} does not exist on the SQL Server machine. "
            "Create it there or choose an existing folder."
        )
    target = join_server_path(folder, build_backup_filename(options.database, options.mode), sep)
    status = file_status(server, target)
    if status is not None and status[0]:
        raise MssqlNativeError(f"{target} already exists. Try again in a moment or choose another name.")
    return target


def _check_backup_preconditions(server, options: MssqlBackupOptions) -> dict:
    name = options.database.strip()
    if not name:
        raise MssqlNativeError("Select the database to back up.")
    info = database_info(server, name)
    if info is None:
        raise MssqlNativeError(f"Database {name} was not found on this SQL Server.")
    state = str(_get(info, "state_desc", "") or "")
    if state.upper() != "ONLINE":
        raise MssqlNativeError(f"Database {name} is {state or 'not online'}. Only online databases can be backed up.")
    if name.lower() in SYSTEM_NO_BACKUP:
        raise MssqlNativeError(f"{name} cannot be backed up.")
    if _get(info, "source_database_id"):
        raise MssqlNativeError(f"{name} is a database snapshot and cannot be backed up.")
    if name.lower() == "master" and options.mode != BackupMode.FULL:
        raise MssqlNativeError("The master database supports Full backups only.")
    if options.mode == BackupMode.DIFFERENTIAL:
        if options.copy_only:
            raise MssqlNativeError("A differential backup cannot be copy-only. Untick Copy-only backup.")
        base = _first(
            server.query(
                "SELECT differential_base_lsn FROM sys.master_files WHERE database_id = DB_ID(?) AND file_id = 1",
                (name,),
            ),
            "differential_base_lsn",
        )
        if base is None:
            raise MssqlNativeError(
                f"Run a Full backup of {name} first. A differential backup needs a full backup as its base "
                "(copy-only full backups do not count)."
            )
    if options.mode == BackupMode.INCREMENTAL:
        recovery = str(_get(info, "recovery_model_desc", "") or "").upper()
        if recovery == "SIMPLE":
            raise MssqlNativeError(
                f"{name} uses the SIMPLE recovery model, so it has no transaction log backups. "
                "Switch it to FULL recovery (ALTER DATABASE ... SET RECOVERY FULL) and take a Full backup first."
            )
        last_log = _first(
            server.query(
                "SELECT last_log_backup_lsn FROM sys.database_recovery_status WHERE database_id = DB_ID(?)",
                (name,),
            ),
            "last_log_backup_lsn",
        )
        if last_log is None:
            raise MssqlNativeError(
                f"Take a Full backup of {name} first. A transaction log backup needs a full backup before it."
            )
    return info


def _backup_history_row(server, database: str, path: str) -> dict | None:
    try:
        rows = server.query(
            "SELECT TOP 1 bs.backup_size, bs.compressed_backup_size, bs.backup_finish_date, bs.is_copy_only, "
            "bs.has_backup_checksums, bs.first_lsn, bs.last_lsn, bs.server_name "
            "FROM msdb.dbo.backupset bs "
            "JOIN msdb.dbo.backupmediafamily bmf ON bmf.media_set_id = bs.media_set_id "
            "WHERE bs.database_name = ? AND bmf.physical_device_name = ? "
            "ORDER BY bs.backup_set_id DESC",
            (database, path),
        )
    except MssqlNativeError:
        return None
    return rows[0] if rows else None


def run_mssql_backup(
    info: ConnectionInfo,
    options: MssqlBackupOptions,
    *,
    progress: ProgressFn | None = None,
    server_factory: ServerFactory | None = None,
) -> MssqlBackupOutcome:
    """Back up one database with native T-SQL and verify the result."""
    report = progress or (lambda _p, _m: None)
    report(0.05, "Connecting to SQL Server...")
    server = (server_factory or default_server_factory)(info, "master")
    try:
        report(0.1, "Checking the database...")
        _check_backup_preconditions(server, options)
        facts = read_server_facts(server)
        target = _resolve_backup_target(server, facts, options)

        notes: list[str] = []
        compression = options.compression
        if compression and facts.is_express:
            compression = False
            notes.append("Backup compression is not available on SQL Server Express, so the backup is uncompressed.")

        label = backup_kind(options.mode)
        stamp = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        sql = build_backup_sql(
            options.database,
            target,
            options.mode,
            compression=compression,
            checksum=options.checksum,
            copy_only=options.copy_only,
            name=f"{options.database} {label} backup {stamp}",
        )
        report(0.15, f"Running {label} backup of {options.database}...")
        reporter = _percent_reporter(progress, 0.15, 0.8, f"{label} backup")
        try:
            messages = server.run(sql, reporter)
        except MssqlNativeError as exc:
            if compression and "compression" in str(exc).lower():
                notes.append("This server rejected backup compression, so the backup was retried without it.")
                compression = False
                sql = build_backup_sql(
                    options.database, target, options.mode, compression=False, checksum=options.checksum,
                    copy_only=options.copy_only, name=f"{options.database} {label} backup {stamp}",
                )
                messages = server.run(sql, reporter)
            else:
                raise

        outcome = MssqlBackupOutcome(
            path=target,
            database=options.database,
            kind=label,
            checksum=options.checksum,
            copy_only=options.copy_only,
            compressed=compression,
            notes=notes,
            messages=messages,
        )
        report(0.82, "Reading the backup record...")
        row = _backup_history_row(server, options.database, target)
        if row:
            size = int(_get(row, "compressed_backup_size", 0) or 0) or int(_get(row, "backup_size", 0) or 0)
            outcome.size_bytes = size
            outcome.finished = str(_get(row, "backup_finish_date", "") or "")
            outcome.server_name = str(_get(row, "server_name", "") or "")
            outcome.first_lsn = str(_get(row, "first_lsn", "") or "")
            outcome.last_lsn = str(_get(row, "last_lsn", "") or "")
        else:
            notes.append("The backup finished but SQL Server's backup history could not be read.")

        if options.verify:
            report(0.88, "Verifying the backup file (RESTORE VERIFYONLY)...")
            verify_sql = f"RESTORE VERIFYONLY FROM DISK = {quote_literal(target)}"
            if options.checksum:
                verify_sql += " WITH CHECKSUM"
            try:
                server.run(verify_sql)
            except MssqlNativeError as exc:
                raise MssqlNativeError(
                    f"The backup file {target} was written but failed verification: {exc}"
                ) from exc
            outcome.verified = True
        report(1.0, "Backup completed")
        return outcome
    finally:
        server.close()


# ---------------------------------------------------------------------------
# Server description (used by the UI to set sensible defaults)
# ---------------------------------------------------------------------------

def describe_server(info: ConnectionInfo, *, server_factory: ServerFactory | None = None) -> dict:
    """Facts the Backup/Restore pages need: default folder, edition, local or remote."""
    server = (server_factory or default_server_factory)(info, "master")
    try:
        facts = read_server_facts(server)
        return {
            "backup_dir": default_backup_dir(server, facts),
            "edition": facts.edition,
            "version": facts.version,
            "platform": facts.platform,
            "is_express": facts.is_express,
            "is_local": is_local_server(info),
            "server_name": facts.server_name,
        }
    finally:
        server.close()


def list_server_directory(
    info: ConnectionInfo,
    path: str = "",
    *,
    server_factory: ServerFactory | None = None,
) -> dict:
    """List folders and files on the SQL Server machine for the Backup path picker.

    Paths are always server-side. An empty ``path`` returns Windows drive letters
    (or ``/`` on Linux SQL Server). Uses ``xp_dirtree`` / ``xp_fixeddrives``.
    """
    server = (server_factory or default_server_factory)(info, "master")
    try:
        facts = read_server_facts(server)
        platform = facts.platform or "Windows"
        sep = "/" if platform.lower() == "linux" else "\\"
        backup_dir = default_backup_dir(server, facts)
        raw = (path or "").strip()
        if not raw:
            return {
                "path": "",
                "parent": "",
                "platform": platform,
                "server_name": facts.server_name,
                "backup_dir": backup_dir,
                "entries": _list_roots(server, platform),
            }
        _check_path_text(raw, "folder path")
        current = _normalize_server_folder(raw, sep)
        entries = _list_dirtree(server, current, sep)
        parent = _parent_server_folder(current, sep)
        return {
            "path": current,
            "parent": parent,
            "platform": platform,
            "server_name": facts.server_name,
            "backup_dir": backup_dir,
            "entries": entries,
        }
    finally:
        server.close()


def _normalize_server_folder(path: str, sep: str) -> str:
    text = path.strip().replace("/", sep).replace("\\", sep)
    if re.fullmatch(r"[A-Za-z]:", text):
        return text + sep
    if re.fullmatch(r"[A-Za-z]:\\", text.replace("/", "\\")):
        return text[0].upper() + ":\\"
    if text in {"/", "\\"}:
        return sep
    return text.rstrip("/\\")


def _parent_server_folder(path: str, sep: str) -> str:
    if not path or path in {"/", "\\"}:
        return ""
    if re.fullmatch(r"[A-Za-z]:\\?", path):
        return ""
    parent = server_dirname(path.rstrip("/\\"))
    if re.fullmatch(r"[A-Za-z]:", parent or ""):
        return parent + "\\"
    return parent


def _list_roots(server, platform: str) -> list[dict]:
    if platform.lower() == "linux":
        return [{"name": "/", "path": "/", "is_dir": True, "size": None}]
    try:
        rows = server.query("EXEC master.dbo.xp_fixeddrives")
    except MssqlNativeError as exc:
        raise MssqlNativeError(
            "Could not list drives on the SQL Server machine. "
            "The login needs permission to run xp_fixeddrives. "
            f"({exc})"
        ) from exc
    entries = []
    for row in rows or []:
        values = list(row.values())
        drive = str(_get(row, "drive", "") or _get(row, "Drive", "") or (values[0] if values else "") or "").strip()
        if not drive:
            continue
        letter = drive[0].upper()
        if not letter.isalpha():
            continue
        free = _get(row, "MB free")
        if free is None and len(values) > 1:
            free = values[1]
        entries.append(
            {
                "name": f"{letter}:",
                "path": f"{letter}:\\",
                "is_dir": True,
                "size": int(free) * 1024 * 1024 if free is not None else None,
            }
        )
    entries.sort(key=lambda item: item["name"])
    return entries


def _list_dirtree(server, folder: str, sep: str) -> list[dict]:
    """List one level of folders/files under ``folder`` on the SQL Server host.

    Prefer a direct ``xp_dirtree`` call (single result set). Fall back to
    ``sys.dm_os_enumerate_filesystem`` on newer engines when needed.
    """
    target = folder
    if re.fullmatch(r"[A-Za-z]:", target):
        target = target + "\\"
    errors: list[str] = []
    rows: list[dict] = []
    try:
        # depth=1 = immediate children only; file=1 includes files.
        rows = server.query(f"EXEC master.dbo.xp_dirtree {quote_literal(target)}, 1, 1")
    except MssqlNativeError as exc:
        errors.append(str(exc))
        rows = []
    if not rows:
        try:
            rows = _list_enumerate_filesystem(server, target)
        except MssqlNativeError as exc:
            errors.append(str(exc))
            rows = []
    if not rows and errors:
        raise MssqlNativeError(
            f"Could not list {target} on the SQL Server machine. "
            "The login needs permission to run xp_dirtree (or sys.dm_os_enumerate_filesystem), "
            f"and the SQL Server service account must be able to read that folder. ({errors[-1]})"
        )
    if re.fullmatch(r"[A-Za-z]:\\?", target):
        prefix = target.rstrip("\\") + "\\"
    else:
        prefix = target.rstrip("/\\") + sep
    entries: list[dict] = []
    seen: set[str] = set()
    for row in rows or []:
        name = str(
            _get(row, "subdirectory", "")
            or _get(row, "file_or_directory_name", "")
            or _get(row, "name", "")
            or ""
        ).strip()
        # dm_os_enumerate_filesystem may return relative paths like "Windows\..." — keep the leaf.
        if sep in name or "\\" in name or "/" in name:
            name = server_basename(name.replace("/", sep).replace("\\", sep))
        if not name or name in seen:
            continue
        seen.add(name)
        if "is_directory" in {str(k).lower() for k in row.keys()}:
            is_dir = bool(int(_get(row, "is_directory", 0) or 0))
            is_file = not is_dir
        else:
            is_file = bool(int(_get(row, "file", 0) or 0))
            is_dir = not is_file
        entries.append(
            {
                "name": name,
                "path": prefix + name,
                "is_dir": is_dir,
                "size": None,
            }
        )
    entries.sort(key=lambda item: (not item["is_dir"], item["name"].lower()))
    return entries


def _list_enumerate_filesystem(server, folder: str) -> list[dict]:
    """SQL Server 2017+ filesystem listing as a fallback for xp_dirtree."""
    root = folder.rstrip("/\\")
    if re.fullmatch(r"[A-Za-z]:", root):
        root = root + "\\"
    # One row per immediate child: top-level relative name only.
    sql = (
        "SELECT "
        "CASE "
        "  WHEN CHARINDEX('\\', relative_file_path) > 0 "
        "    THEN LEFT(relative_file_path, CHARINDEX('\\', relative_file_path) - 1) "
        "  WHEN CHARINDEX('/', relative_file_path) > 0 "
        "    THEN LEFT(relative_file_path, CHARINDEX('/', relative_file_path) - 1) "
        "  ELSE relative_file_path "
        "END AS subdirectory, "
        "MAX(CAST(is_directory AS int)) AS is_directory, "
        "CASE WHEN MAX(CAST(is_directory AS int)) = 1 THEN 0 ELSE 1 END AS [file] "
        f"FROM sys.dm_os_enumerate_filesystem({quote_literal(root)}, N'*') "
        "GROUP BY "
        "CASE "
        "  WHEN CHARINDEX('\\', relative_file_path) > 0 "
        "    THEN LEFT(relative_file_path, CHARINDEX('\\', relative_file_path) - 1) "
        "  WHEN CHARINDEX('/', relative_file_path) > 0 "
        "    THEN LEFT(relative_file_path, CHARINDEX('/', relative_file_path) - 1) "
        "  ELSE relative_file_path "
        "END"
    )
    return server.query(sql)


# ---------------------------------------------------------------------------
# History
# ---------------------------------------------------------------------------

def list_backup_history(
    info: ConnectionInfo,
    database: str | None = None,
    *,
    limit: int = 50,
    server_factory: ServerFactory | None = None,
) -> list[dict]:
    """Recent disk backups recorded by SQL Server (newest first)."""
    server = (server_factory or default_server_factory)(info, "master")
    try:
        name = (database or "").strip()
        rows = server.query(
            f"SELECT TOP ({int(limit)}) bs.database_name, bs.type, bs.backup_finish_date, bs.backup_size, "
            "bs.compressed_backup_size, bs.is_copy_only, bmf.physical_device_name "
            "FROM msdb.dbo.backupset bs "
            "JOIN msdb.dbo.backupmediafamily bmf ON bmf.media_set_id = bs.media_set_id "
            "WHERE bmf.device_type IN (2, 102) AND (? = '' OR bs.database_name = ?) "
            "ORDER BY bs.backup_finish_date DESC",
            (name, name),
        )
    finally:
        server.close()
    items = []
    for row in rows:
        path = str(_get(row, "physical_device_name", "") or "")
        finished = _get(row, "backup_finish_date")
        size = int(_get(row, "compressed_backup_size", 0) or 0) or int(_get(row, "backup_size", 0) or 0)
        items.append(
            {
                "name": server_basename(path) or path,
                "path": path,
                "database": str(_get(row, "database_name", "") or ""),
                "type": _BACKUP_TYPE_LABELS.get(str(_get(row, "type", "") or ""), "Backup"),
                "copy_only": bool(_get(row, "is_copy_only", False)),
                "size_bytes": size,
                "created_at": finished.isoformat() if hasattr(finished, "isoformat") else str(finished or ""),
                "remote": False,
            }
        )
    return items


# ---------------------------------------------------------------------------
# Restore
# ---------------------------------------------------------------------------

@dataclass
class MssqlRestoreOptions:
    path: str
    database: str = ""        # target database; blank = name stored in the backup
    replace: bool = False
    norecovery: bool = False
    stopat: str = ""
    verify: bool = True


@dataclass
class BackupSetInfo:
    position: int
    type_code: int
    database: str
    finished: str = ""
    has_checksums: bool = False
    compressed: bool = False
    size_bytes: int = 0
    recovery_model: str = ""
    server_name: str = ""

    @property
    def kind(self) -> str:
        return _HEADER_TYPES.get(self.type_code, f"type {self.type_code}")


@dataclass
class MssqlRestoreOutcome:
    database: str
    source_database: str
    kind: str
    state: str
    path: str
    moved_files: list[tuple[str, str]] = field(default_factory=list)
    replaced: bool = False
    verified: bool = False
    norecovery: bool = False
    notes: list[str] = field(default_factory=list)
    messages: list[str] = field(default_factory=list)

    def summary_lines(self) -> list[str]:
        lines = [
            f"Restored {self.kind} backup of {self.source_database} into {self.database}",
            f"Backup file on SQL Server: {self.path}",
            f"Database state: {self.state}",
        ]
        if self.replaced:
            lines.append("The existing database was replaced.")
        if self.verified:
            lines.append("The backup was checked with RESTORE VERIFYONLY before restoring.")
        for logical, physical in self.moved_files:
            lines.append(f"File {logical} -> {physical}")
        if self.norecovery:
            lines.append("The database is left RESTORING so you can restore the next differential or log backup.")
        lines.extend(self.notes)
        return lines


def read_backup_sets(server, path: str) -> list[BackupSetInfo]:
    rows = server.query(f"RESTORE HEADERONLY FROM DISK = {quote_literal(path)}")
    sets = []
    for row in rows:
        sets.append(
            BackupSetInfo(
                position=int(_get(row, "Position", 1) or 1),
                type_code=int(_get(row, "BackupType", 1) or 1),
                database=str(_get(row, "DatabaseName", "") or ""),
                finished=str(_get(row, "BackupFinishDate", "") or ""),
                has_checksums=bool(_get(row, "HasBackupChecksums", False)),
                compressed=bool(_get(row, "Compressed", False)),
                size_bytes=int(_get(row, "BackupSize", 0) or 0),
                recovery_model=str(_get(row, "RecoveryModel", "") or ""),
                server_name=str(_get(row, "ServerName", "") or ""),
            )
        )
    return sets


def read_backup_files(server, path: str, position: int) -> list[dict]:
    return server.query(f"RESTORE FILELISTONLY FROM DISK = {quote_literal(path)} WITH FILE = {int(position)}")


def parse_stopat(value: str) -> str:
    text = (value or "").strip()
    if not text:
        return ""
    for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M", "%Y-%m-%dT%H:%M:%S", "%Y-%m-%dT%H:%M"):
        try:
            return datetime.strptime(text, fmt).strftime("%Y-%m-%d %H:%M:%S")
        except ValueError:
            continue
    raise MssqlNativeError("Stop-at time must look like 2026-11-19 14:30:00.")


def _target_files(
    server,
    facts: ServerFacts,
    target: str,
    source_db: str,
    backup_files: list[dict],
    existing: dict | None,
) -> list[tuple[str, str]]:
    """Choose where each backup file is restored on this server."""
    sep = facts.sep
    moves: list[tuple[str, str]] = []

    existing_files: dict[str, str] = {}
    if existing is not None:
        rows = server.query(
            "SELECT name, physical_name FROM sys.master_files WHERE database_id = DB_ID(?)", (target,)
        )
        existing_files = {str(_get(r, "name", "")).lower(): str(_get(r, "physical_name", "")) for r in rows}

    logicals = [str(_get(f, "LogicalName", "")) for f in backup_files]
    if existing is not None and existing_files and all(name.lower() in existing_files for name in logicals):
        return [(name, existing_files[name.lower()]) for name in logicals]

    data_dir, log_dir = default_data_dirs(server, facts)
    if not data_dir:
        raise MssqlNativeError(
            "SQL Server did not report a default data folder, so the database files cannot be placed."
        )
    seen_data = 0
    for item in backup_files:
        logical = str(_get(item, "LogicalName", ""))
        kind = str(_get(item, "Type", "D")).upper()
        if kind == "S":
            raise MssqlNativeError(
                "This backup contains FILESTREAM data, which this restore page cannot relocate. "
                "Restore it with SSMS."
            )
        original = server_basename(str(_get(item, "PhysicalName", "")))
        if kind == "L":
            ext, folder = "ldf", log_dir
        else:
            ext, folder = ("mdf" if seen_data == 0 else "ndf"), data_dir
            seen_data += 1
        if target.lower() == source_db.lower() and original:
            filename = original
        else:
            filename = f"{_safe_file_part(target)}_{_safe_file_part(logical)}.{ext}"
        moves.append((logical, join_server_path(folder, filename, sep)))

    for logical, physical in moves:
        status = file_status(server, physical)
        if status is not None and status[0]:
            raise MssqlNativeError(
                f"The file {physical} already exists on the SQL Server machine. "
                "Choose a different database name so the restore does not overwrite it."
            )
    return moves


def build_restore_sql(
    database: str,
    path: str,
    *,
    kind: str,
    position: int,
    replace: bool,
    moves: list[tuple[str, str]],
    norecovery: bool,
    stopat: str = "",
    multiple_sets: bool = False,
) -> str:
    head = f"RESTORE LOG {quote_name(database)}" if kind == "Log" else f"RESTORE DATABASE {quote_name(database)}"
    options: list[str] = []
    if multiple_sets or position > 1:
        options.append(f"FILE = {int(position)}")
    if replace and kind == "Full":
        options.append("REPLACE")
    for logical, physical in moves:
        options.append(f"MOVE {quote_literal(logical)} TO {quote_literal(physical)}")
    options.append("NORECOVERY" if norecovery else "RECOVERY")
    if stopat:
        options.append(f"STOPAT = {quote_literal(stopat)}")
    options.append("STATS = 10")
    return f"{head} FROM DISK = {quote_literal(path)} WITH {', '.join(options)}"


def run_mssql_restore(
    info: ConnectionInfo,
    options: MssqlRestoreOptions,
    *,
    progress: ProgressFn | None = None,
    server_factory: ServerFactory | None = None,
) -> MssqlRestoreOutcome:
    """Restore a native .bak / .trn file with the safety checks SSMS would not do for you."""
    report = progress or (lambda _p, _m: None)
    path = (options.path or "").strip()
    if not path:
        raise MssqlNativeError("Enter the backup file path on the SQL Server machine.")
    _check_path_text(path, "backup path")
    stopat = parse_stopat(options.stopat)

    report(0.05, "Connecting to SQL Server...")
    server = (server_factory or default_server_factory)(info, "master")
    single_user_set = False
    target = ""
    try:
        facts = read_server_facts(server)

        report(0.1, "Looking for the backup file...")
        status = file_status(server, path)
        if status is not None:
            exists, is_dir, _parent = status
            if is_dir:
                raise MssqlNativeError(f"{path} is a folder. Choose the .bak or .trn file inside it.")
            if not exists:
                raise MssqlNativeError(
                    f"SQL Server cannot find {path}. The file must be on the SQL Server machine "
                    "and readable by the SQL Server service account."
                )

        report(0.15, "Reading the backup header...")
        sets = read_backup_sets(server, path)
        if not sets:
            raise MssqlNativeError("SQL Server found no backup sets in that file.")
        chosen = max(sets, key=lambda item: item.position)
        kind = chosen.kind
        if kind not in {"Full", "Differential", "Log"}:
            raise MssqlNativeError(
                f"This is a {kind.lower()} backup. This page restores Full, Differential and Log backups."
            )
        source_db = chosen.database
        target = (options.database or "").strip() or source_db
        if not target:
            raise MssqlNativeError("Enter the database to restore into.")
        if len(target) > 128 or any(ord(ch) < 32 for ch in target):
            raise MssqlNativeError("The database name is not valid.")
        if target.lower() in {"master", "model", "msdb", "tempdb"}:
            raise MssqlNativeError(f"{target} is a system database and cannot be restored from this page.")
        if stopat and kind != "Log":
            raise MssqlNativeError("Stop-at applies to transaction log restores only.")

        existing = database_info(server, target)
        state = str(_get(existing, "state_desc", "") or "").upper() if existing else ""

        if kind == "Full":
            if existing is not None and state != "RESTORING" and not options.replace:
                raise MssqlNativeError(
                    f"Database {target} already exists. Tick 'Replace the existing database' to overwrite it, "
                    "or enter a new database name."
                )
        else:
            if existing is None or state != "RESTORING":
                raise MssqlNativeError(
                    f"A {kind.lower()} backup can only be applied to a database that is RESTORING. "
                    "Restore the full backup first with 'Leave the database restoring' ticked, "
                    "then restore this file."
                )

        if options.verify:
            report(0.2, "Verifying the backup (RESTORE VERIFYONLY)...")
            verify_sql = f"RESTORE VERIFYONLY FROM DISK = {quote_literal(path)} WITH FILE = {chosen.position}"
            if chosen.has_checksums:
                verify_sql += ", CHECKSUM"
            try:
                server.run(verify_sql)
            except MssqlNativeError as exc:
                raise MssqlNativeError(f"The backup file failed verification, nothing was restored: {exc}") from exc

        moves: list[tuple[str, str]] = []
        if kind == "Full":
            files = read_backup_files(server, path, chosen.position)
            moves = _target_files(server, facts, target, source_db, files, existing)

        replaced = existing is not None and kind == "Full"
        if existing is not None and kind == "Full" and state == "ONLINE":
            report(0.3, f"Disconnecting other sessions from {target}...")
            server.run(f"ALTER DATABASE {quote_name(target)} SET SINGLE_USER WITH ROLLBACK IMMEDIATE")
            single_user_set = True

        sql = build_restore_sql(
            target,
            path,
            kind=kind,
            position=chosen.position,
            replace=options.replace or (existing is not None and state == "RESTORING"),
            moves=moves,
            norecovery=options.norecovery,
            stopat=stopat,
            multiple_sets=len(sets) > 1,
        )
        report(0.35, f"Restoring {kind.lower()} backup into {target}...")
        messages = server.run(sql, _percent_reporter(progress, 0.35, 0.9, f"Restoring {target}"))

        single_user_set = False  # the restore itself resets user access; only failures need cleanup

        report(0.92, "Checking the restored database...")
        after = database_info(server, target)
        final_state = str(_get(after, "state_desc", "") or "UNKNOWN").upper() if after else "NOT FOUND"
        expected = "RESTORING" if options.norecovery else "ONLINE"
        outcome = MssqlRestoreOutcome(
            database=target,
            source_database=source_db,
            kind=kind,
            state=final_state,
            path=path,
            moved_files=moves,
            replaced=replaced,
            verified=options.verify,
            norecovery=options.norecovery,
            messages=messages,
        )
        if after is None:
            raise MssqlNativeError(f"The restore finished but {target} was not found afterwards.")
        if final_state != expected:
            outcome.notes.append(f"Expected the database to be {expected} but SQL Server reports {final_state}.")
        if final_state == "ONLINE" and str(_get(after, "user_access_desc", "")).upper() != "MULTI_USER":
            try:
                server.run(f"ALTER DATABASE {quote_name(target)} SET MULTI_USER")
            except MssqlNativeError:
                outcome.notes.append("The database is in single-user mode. Run ALTER DATABASE ... SET MULTI_USER.")
        report(1.0, "Restore completed")
        return outcome
    except Exception:
        if single_user_set and target:
            try:
                server.run(f"ALTER DATABASE {quote_name(target)} SET MULTI_USER")
            except Exception:
                pass
        raise
    finally:
        server.close()


# ---------------------------------------------------------------------------
# Previews
# ---------------------------------------------------------------------------

def preview_backup(options: MssqlBackupOptions) -> str:
    path = options.path or ((options.folder.rstrip("/\\") + "\\") if options.folder else "<default backup folder>\\")
    if not options.path:
        path += build_backup_filename(options.database or "database", options.mode)
    sql = build_backup_sql(
        options.database or "<database>",
        path,
        options.mode,
        compression=options.compression,
        checksum=options.checksum,
        copy_only=options.copy_only,
    )
    lines = [sql]
    if options.verify:
        lines.append(f"RESTORE VERIFYONLY FROM DISK = N'{path}'" + (" WITH CHECKSUM" if options.checksum else ""))
    lines.append("# SQL Server writes this file on the SQL Server machine.")
    return "\n".join(lines)


def preview_restore(options: MssqlRestoreOptions) -> str:
    target = options.database or "<database in backup>"
    path = options.path or "<backup file on SQL Server>"
    parts = ["REPLACE"] if options.replace else []
    parts.append("MOVE <logical> TO <data folder> (chosen from the backup)")
    parts.append("NORECOVERY" if options.norecovery else "RECOVERY")
    if options.stopat:
        parts.append(f"STOPAT = N'{options.stopat}'")
    parts.append("STATS = 10")
    lines = []
    if options.verify:
        lines.append(f"RESTORE VERIFYONLY FROM DISK = N'{path}'")
    if options.replace:
        lines.append(f"ALTER DATABASE [{target}] SET SINGLE_USER WITH ROLLBACK IMMEDIATE   -- only if it is online")
    lines.append(f"RESTORE DATABASE [{target}] FROM DISK = N'{path}' WITH {', '.join(parts)}")
    return "\n".join(lines)
