"""Backup service with multi-database support, compression, and retention."""

from __future__ import annotations

import gzip
import shlex
import shutil
import subprocess
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Callable

from backend.connectors.base import get_connector, resolve_connection
from backend.core.config import get_settings
from backend.core.exceptions import BackupError
from backend.core.logging import get_audit_logger, get_logger
from backend.services.backup_mode_handlers import (
    backup_mysql,
    backup_oracle,
    backup_postgresql,
)
from backend.models.schemas import (
    BackupCategory,
    BackupMethod,
    BackupMode,
    BackupRequest,
    DatabaseType,
    OperationResult,
    OperationStatus,
    backup_method_category,
    backup_modes_for,
)
from backend.services.backup_chain import load_chain, record_backup

logger = get_logger("services.backup")
audit = get_audit_logger()

# In-memory operation tracking (production would use Redis/DB)
_operations: dict[str, OperationResult] = {}


def _mongo_backup_storage_dir(path: str) -> str:
    """Keep dumps out of the MongoDB install directory.

    ``/riya/standalone`` holds data, logs, and the database tools. Backups
    belong in ``/riya/standalone/backups``. Any other selected folder is kept.
    """
    cleaned = (path or "").strip().replace("\\", "/").rstrip("/")
    if cleaned == "/riya/standalone":
        return "/riya/standalone/backups"
    return cleaned


def _directory_has_dump_files(path: Path) -> bool:
    suffixes = (
        ".bson",
        ".bson.gz",
        ".metadata.json",
        ".metadata.json.gz",
        ".archive",
        ".archive.gz",
    )
    return any(
        item.is_file() and item.name.lower().endswith(suffixes) for item in path.rglob("*")
    )


def _write_local_mongo_config(conn, auth_database: str) -> Path:
    import os
    import tempfile

    from backend.services.ssh_client import mongo_tools_config_document

    descriptor, name = tempfile.mkstemp(prefix="db_autopro_mongo_", suffix=".yaml")
    os.close(descriptor)
    path = Path(name)
    path.write_text(
        mongo_tools_config_document(
            host=str(conn.host),
            port=int(conn.port),
            username=str(conn.username or ""),
            password=str(conn.password or ""),
            auth_database=auth_database or "admin",
        ),
        encoding="utf-8",
    )
    try:
        os.chmod(path, 0o600)
    except OSError:
        pass
    return path


def _require_mongo_connection(conn, error_type: type[Exception]) -> None:
    from backend.connectors.base import get_connector_from_info
    from backend.core.exceptions import ConnectorError
    from backend.services.ssh_client import redact_secret

    try:
        get_connector_from_info(DatabaseType.MONGODB, conn).test_connection()
    except ConnectorError as exc:
        message = redact_secret(str(exc), getattr(conn, "password", "") or "")
        raise error_type(f"MongoDB connection check failed: {message}") from exc


def _cli_not_found_error(tool: str) -> BackupError:
    install_hints = {
        "pg_dump": "Install PostgreSQL for Windows and add its bin folder to PATH.",
        "pg_dumpall": "Install PostgreSQL for Windows and add its bin folder to PATH.",
        "pg_basebackup": "Install PostgreSQL for Windows and add its bin folder to PATH.",
        "pg_receivewal": "Install PostgreSQL for Windows and add its bin folder to PATH.",
        "mongodump": (
            "Install MongoDB Database Tools for Windows from mongodb.com/try/download/database-tools "
            "and add the bin folder to PATH."
        ),
        "mysqldump": "Install MySQL client tools and add them to PATH.",
        "mysqlbinlog": "Install MySQL client tools and add them to PATH.",
    }
    hint = install_hints.get(tool, "Install the database client tools and add them to PATH.")
    return BackupError(f"'{tool}' was not found on this PC. {hint}")


class BackupService:
    """Orchestrates database backup operations."""

    def __init__(self) -> None:
        self.settings = get_settings()
        # Do not auto-create PROJECT_ROOT/backups — destination is chosen in the UI.
        self.output_dir = Path(self.settings.backup.output_dir)

    def create_backup(
        self,
        request: BackupRequest,
        user: str = "system",
        progress_callback: Callable[[float, str], None] | None = None,
    ) -> OperationResult:
        """Execute backup based on database type and method."""
        operation_id = str(uuid.uuid4())
        started_at = datetime.now(timezone.utc)

        result = OperationResult(
            operation_id=operation_id,
            status=OperationStatus.RUNNING,
            message="Backup started",
            started_at=started_at,
            details={
                "profile": request.profile,
                "database": request.database or request.profile,
                "db_type": request.db_type.value,
                "method": request.method.value,
                "progress": 0.0,
            },
        )
        _operations[operation_id] = result

        def _track_progress(pct: float, msg: str) -> None:
            result.message = msg or result.message
            result.details = {**(result.details or {}), "progress": float(pct)}
            _operations[operation_id] = result
            if progress_callback:
                progress_callback(pct, msg)

        try:
            _track_progress(0.1, "Preparing backup...")

            self._validate_backup_mode(request)
            if request.db_type == DatabaseType.MSSQL:
                self._create_mssql_backup(request, result, _track_progress)
                audit.log("backup", user, result.output_path or request.profile, "success", result.details)
                logger.info("SQL Server backup completed: %s", result.output_path)
                return result
            output_path = self._resolve_output_path(request)
            handlers = {
                DatabaseType.POSTGRESQL: self._backup_postgresql,
                DatabaseType.MYSQL: self._backup_mysql,
                DatabaseType.MONGODB: self._backup_mongodb,
                DatabaseType.ORACLE: self._backup_oracle,
            }
            handler = handlers.get(request.db_type)
            if not handler:
                raise BackupError(f"Unsupported database type: {request.db_type}")

            final_path = handler(request, output_path, _track_progress)

            physical = backup_method_category(request.method) == BackupCategory.PHYSICAL
            remote = bool(request.use_remote_exec)

            from backend.services.backup_catalog import mysql_wants_gzip, resolve_pg_dump_format
            from backend.models.schemas import PgDumpFormat

            # MySQL: gzip only when user selected Compressed SQL (.sql.gz).
            if (
                not physical
                and not remote
                and final_path.is_file()
                and request.db_type == DatabaseType.MYSQL
                and request.method == BackupMethod.MYSQLDUMP
                and mysql_wants_gzip(request)
                and not final_path.name.endswith(".gz")
            ):
                _track_progress(0.88, "Compressing MySQL dump with gzip (.sql.gz)...")
                final_path = self._compress(final_path)

            # Keep output matching the selected Backup Format (e.g. Plain SQL → .sql, not .sql.gz).
            pg_plain = (
                request.db_type == DatabaseType.POSTGRESQL
                and request.method in (BackupMethod.PG_DUMP, BackupMethod.PG_DUMPALL)
                and (
                    request.method == BackupMethod.PG_DUMPALL
                    or resolve_pg_dump_format(request) == PgDumpFormat.PLAIN
                )
            )
            mysql_plain = (
                request.db_type == DatabaseType.MYSQL
                and request.method == BackupMethod.MYSQLDUMP
                and not mysql_wants_gzip(request)
            )

            if (
                request.compress
                and self.settings.backup.compression
                and not physical
                and not remote
                and not pg_plain
                and not mysql_plain
                and final_path.is_file()
                and not final_path.name.endswith(".gz")
            ):
                _track_progress(0.8, "Compressing backup...")
                final_path = self._compress(final_path)

            _track_progress(1.0, "Backup completed")

            result.status = OperationStatus.COMPLETED
            result.message = "Backup completed successfully"
            # Keep Linux paths POSIX even when this PC is Windows.
            result.output_path = (
                final_path.as_posix()
                if remote
                else str(final_path)
            )
            result.completed_at = datetime.now(timezone.utc)
            if remote:
                result.message = (
                    f"Remote backup completed on Linux server: {result.output_path}"
                )
                size_bytes = 0
                try:
                    from backend.services.ssh_client import (
                        remote_file_size,
                        ssh_options_for_backup,
                    )

                    conn = resolve_connection(request.profile)
                    ssh = ssh_options_for_backup(request, conn)
                    if ssh and result.output_path:
                        size_bytes = int(
                            remote_file_size(ssh, result.output_path) or 0
                        )
                except Exception:
                    size_bytes = 0
            else:
                size_bytes = (
                    sum(f.stat().st_size for f in final_path.rglob("*") if f.is_file())
                    if final_path.is_dir()
                    else final_path.stat().st_size
                )
            result.details = {
                "size_bytes": size_bytes,
                "method": request.method.value,
                "backup_mode": request.backup_mode.value,
                "category": backup_method_category(request.method).value,
                "db_type": request.db_type.value,
                "remote": remote,
                "profile": request.profile,
                "database": request.database or request.profile,
                "progress": 1.0,
            }

            audit.log("backup", user, str(final_path), "success", result.details)
            logger.info("Backup completed: %s", final_path)

        except Exception as exc:
            result.status = OperationStatus.FAILED
            result.message = str(exc)
            result.completed_at = datetime.now(timezone.utc)
            audit.log("backup", user, request.profile, "failed", {
                "error": str(exc),
                "db_type": request.db_type.value,
            })
            logger.error("Backup failed: %s", exc)
            raise BackupError(str(exc)) from exc
        finally:
            _operations[operation_id] = result

        return result

    @staticmethod
    def _validate_backup_mode(request: BackupRequest) -> None:
        category = backup_method_category(request.method)
        allowed = backup_modes_for(request.db_type, category)
        if request.backup_mode not in allowed:
            raise BackupError(
                f"Backup mode '{request.backup_mode.value}' is not supported for "
                f"{request.db_type.value} {category.value} backups."
            )

    @staticmethod
    def _mongo_target_database(request: BackupRequest) -> str | None:
        """Explicit database from backup form; None dumps all databases on the server."""
        if request.database and str(request.database).strip():
            return str(request.database).strip()
        return None

    def _resolve_output_path(self, request: BackupRequest) -> Path:
        if request.use_remote_exec:
            # Filename only — handler writes under remote_output_dir on the Linux host.
            timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
            db_name = self._mongo_target_database(request) or request.database or "all"
            if request.method == BackupMethod.MONGODUMP:
                from backend.services.ssh_client import remote_backup_folder_name

                return Path(remote_backup_folder_name(request.backup_folder_name, db_name))
            if request.db_type == DatabaseType.POSTGRESQL:
                from backend.services.backup_catalog import (
                    resolve_pg_dump_format,
                    resolve_pg_file_extension,
                )
                from backend.models.schemas import PgDumpFormat

                if request.method == BackupMethod.PG_DUMPALL:
                    return Path(f"all_db_backup_{timestamp}.sql")
                fmt = resolve_pg_dump_format(request)
                if fmt == PgDumpFormat.DIRECTORY:
                    return Path(f"{request.db_type.value}_{db_name}_full_{timestamp}")
                # Keep extension aligned with format (plain→.sql, custom→.dump).
                ext = resolve_pg_file_extension(request) or (
                    "sql" if fmt == PgDumpFormat.PLAIN else "dump"
                )
                return Path(f"{request.db_type.value}_{db_name}_full_{timestamp}.{ext}")
            if request.db_type == DatabaseType.MYSQL:
                return Path(f"{request.db_type.value}_{db_name}_full_{timestamp}.sql")
            if request.db_type == DatabaseType.ORACLE:
                return Path(f"{request.db_type.value}_{db_name}_full_{timestamp}.dmp")
            if request.db_type == DatabaseType.MSSQL:
                return Path(f"{request.db_type.value}_{db_name}_full_{timestamp}.bak")
            return Path(f"{request.db_type.value}_{db_name}_{timestamp}")

        if request.output_path:
            path = Path(request.output_path)
            path.parent.mkdir(parents=True, exist_ok=True)
            return path
        base_dir = Path(request.local_output_dir) if request.local_output_dir else self.output_dir
        base_dir.mkdir(parents=True, exist_ok=True)
        timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        db_name = self._mongo_target_database(request) or "all"
        category = backup_method_category(request.method)
        mode_tag = request.backup_mode.value

        if request.method == BackupMethod.PG_BASEBACKUP:
            return base_dir / f"{request.db_type.value}_physical_{mode_tag}_{timestamp}"
        if request.method == BackupMethod.MYSQL_PHYSICAL:
            return base_dir / f"{request.db_type.value}_{db_name}_physical_{mode_tag}_{timestamp}.tar.gz"
        if request.method == BackupMethod.MSSQL_BACKUP:
            ext = ".trn" if request.backup_mode == BackupMode.INCREMENTAL else ".bak"
            return base_dir / f"{request.db_type.value}_{db_name}_{mode_tag}_{timestamp}{ext}"
        if request.method == BackupMethod.MONGODUMP:
            from backend.services.ssh_client import remote_backup_folder_name

            folder = remote_backup_folder_name(request.backup_folder_name, db_name)
            return base_dir / folder
        if request.method == BackupMethod.PG_DUMPALL:
            return base_dir / f"all_db_backup_{timestamp}.sql"

        if (
            request.db_type == DatabaseType.POSTGRESQL
            and request.method == BackupMethod.PG_DUMP
            and request.backup_mode == BackupMode.FULL
        ):
            from backend.services.backup_catalog import resolve_pg_dump_format, resolve_pg_file_extension
            from backend.models.schemas import PgDumpFormat

            if resolve_pg_dump_format(request) == PgDumpFormat.DIRECTORY:
                return base_dir / f"{request.db_type.value}_{db_name}_full_{timestamp}"
            ext = resolve_pg_file_extension(request)
            return base_dir / f"{request.db_type.value}_{db_name}_full_{timestamp}.{ext}"

        if (
            request.db_type == DatabaseType.MYSQL
            and request.method == BackupMethod.MYSQLDUMP
            and request.backup_mode == BackupMode.FULL
        ):
            # Always stage as .sql; BackupService gzips when Compressed SQL is selected.
            return base_dir / f"{request.db_type.value}_{db_name}_full_{timestamp}.sql"

        if request.backup_mode != BackupMode.FULL:
            if request.db_type == DatabaseType.POSTGRESQL:
                return base_dir / f"{request.db_type.value}_{db_name}_{mode_tag}_{timestamp}_wal"
            suffix = "sql"
            return base_dir / f"{request.db_type.value}_{db_name}_{mode_tag}_{timestamp}.{suffix}"

        suffix = "sql" if category.value == "logical" else "backup"
        return base_dir / f"{request.db_type.value}_{db_name}_full_{timestamp}.{suffix}"

    def _backup_postgresql(
        self,
        request: BackupRequest,
        output_path: Path,
        progress_callback: Callable[[float, str], None] | None,
    ) -> Path:
        return backup_postgresql(
            request,
            output_path,
            progress_callback,
            cli_not_found_error=_cli_not_found_error,
        )

    def _backup_mysql(
        self,
        request: BackupRequest,
        output_path: Path,
        progress_callback: Callable[[float, str], None] | None,
    ) -> Path:
        return backup_mysql(request, output_path, progress_callback)

    def _backup_mongodb(
        self,
        request: BackupRequest,
        output_path: Path,
        progress_callback: Callable[[float, str], None] | None,
    ) -> Path:
        conn = resolve_connection(request.profile)
        if progress_callback:
            progress_callback(0.05, "Checking the MongoDB connection...")
        _require_mongo_connection(conn, BackupError)
        db = self._mongo_target_database(request)
        if request.collection and not db:
            raise BackupError("Select a database when backing up a single collection.")
        opts = conn.extra_options or {}
        use_remote = request.use_remote_exec
        if use_remote:
            return self._backup_mongodb_remote(request, conn, progress_callback)
        return self._backup_mongodb_local(request, conn, output_path, progress_callback)

    def _backup_mongodb_local(
        self,
        request: BackupRequest,
        conn,
        output_path: Path,
        progress_callback: Callable[[float, str], None] | None,
    ) -> Path:
        from backend.services.ssh_client import ssh_options_from_connection

        ssh = ssh_options_from_connection(conn)
        if ssh:
            return self._backup_mongodb_local_via_ssh(
                request, conn, output_path, ssh, progress_callback
            )
        return self._backup_mongodb_local_subprocess(
            request, conn, output_path, progress_callback
        )

    def _backup_mongodb_local_subprocess(
        self,
        request: BackupRequest,
        conn,
        output_path: Path,
        progress_callback: Callable[[float, str], None] | None,
    ) -> Path:
        dump_dir = output_path.with_suffix("")
        dump_dir.mkdir(parents=True, exist_ok=True)
        opts = conn.extra_options or {}
        auth_db = opts.get("auth_source") or opts.get("authSource") or "admin"
        db = self._mongo_target_database(request)
        from backend.services.mongo_tools import resolve_local_mongo_tool
        from backend.services.ssh_client import redact_secret

        preferred = request.remote_binary_path or opts.get("mongodump_path")
        try:
            mongodump_bin = resolve_local_mongo_tool("mongodump", preferred)
        except FileNotFoundError as exc:
            shutil.rmtree(dump_dir, ignore_errors=True)
            raise _cli_not_found_error("mongodump") from exc
        cmd = [
            mongodump_bin,
            "--config",
            "",
            "--host",
            conn.host,
            "--port",
            str(conn.port),
            "--username",
            conn.username,
            "--authenticationDatabase",
            auth_db,
        ]
        if db:
            cmd.extend(["--db", db])
        if request.collection:
            cmd.extend(["--collection", request.collection])
        if request.gzip_archive:
            cmd.append("--gzip")
        cmd.extend(["--out", str(dump_dir)])
        config_path: Path | None = None
        try:
            config_path = _write_local_mongo_config(conn, auth_db)
            cmd[2] = str(config_path)
            result = subprocess.run(cmd, capture_output=True, text=True)
        except FileNotFoundError as exc:
            shutil.rmtree(dump_dir, ignore_errors=True)
            raise _cli_not_found_error("mongodump") from exc
        finally:
            if config_path is not None:
                config_path.unlink(missing_ok=True)
        if result.returncode != 0:
            shutil.rmtree(dump_dir, ignore_errors=True)
            detail = redact_secret(
                result.stderr.strip() or result.stdout.strip() or "unknown error",
                conn.password,
            )
            raise BackupError(f"mongodump failed: {detail}")
        if not _directory_has_dump_files(dump_dir):
            shutil.rmtree(dump_dir, ignore_errors=True)
            raise BackupError("mongodump finished but no backup files were created.")
        if progress_callback:
            progress_callback(1.0, f"Backup verified in {dump_dir}")
        return dump_dir

    def _backup_mongodb_local_via_ssh(
        self,
        request: BackupRequest,
        conn,
        output_path: Path,
        ssh: dict,
        progress_callback: Callable[[float, str], None] | None,
    ) -> Path:
        """Run mongodump on Linux, then download the dump to the local output folder."""
        from backend.services.ssh_client import (
            build_mongodump_remote_command,
            download_remote_directory,
            install_remote_mongo_config,
            resolve_remote_mongo_endpoint,
            remote_backup_folder_name,
            remote_dump_contains_backup_files,
            redact_secret,
            remove_remote_path,
            resolve_remote_mongodump_path,
            run_ssh_command,
        )

        dump_dir = output_path.with_suffix("")
        dump_dir.mkdir(parents=True, exist_ok=True)

        from backend.services.mongo_tools import is_placeholder_remote_mongo_path

        preferred_dump = request.remote_binary_path or ssh.get("mongodump_path") or None
        if preferred_dump and is_placeholder_remote_mongo_path(str(preferred_dump)):
            preferred_dump = None
        if progress_callback:
            progress_callback(0.2, "Locating mongodump on Linux server...")
        try:
            mongodump_path = resolve_remote_mongodump_path(ssh, preferred_dump)
        except RuntimeError as exc:
            shutil.rmtree(dump_dir, ignore_errors=True)
            raise BackupError(str(exc)) from exc

        opts = conn.extra_options or {}
        auth_db = opts.get("auth_source") or opts.get("authSource") or "admin"
        db = self._mongo_target_database(request)
        try:
            mongo_host, mongo_port = resolve_remote_mongo_endpoint(conn, ssh, prefer_loopback=True)
        except RuntimeError as exc:
            shutil.rmtree(dump_dir, ignore_errors=True)
            raise BackupError(str(exc)) from exc
        remote_stage = f"/tmp/{remote_backup_folder_name(request.backup_folder_name, db or 'all')}"

        config_path = ""
        exit_code = 1
        stdout = ""
        stderr = ""
        try:
            if progress_callback:
                progress_callback(0.35, f"Running mongodump on Linux server ({mongodump_path})...")
            config_path = install_remote_mongo_config(
                ssh,
                host=mongo_host,
                port=mongo_port,
                username=conn.username,
                password=conn.password,
                auth_database=str(auth_db),
            )
            remote_cmd = build_mongodump_remote_command(
                mongodump_path=mongodump_path,
                mongo_host=mongo_host,
                mongo_port=mongo_port,
                username=conn.username,
                password=conn.password,
                auth_database=str(auth_db),
                database=db,
                output_dir=remote_stage,
                collection=request.collection,
                gzip=bool(request.gzip_archive),
                config_path=config_path,
            )
            exit_code, stdout, stderr = run_ssh_command(
                ssh_host=ssh["ssh_host"],
                fallback_host=ssh["fallback_host"],
                ssh_port=ssh["ssh_port"],
                username=ssh["username"],
                password=ssh["password"],
                command=remote_cmd,
                timeout=1800,
            )
        finally:
            if config_path:
                try:
                    remove_remote_path(ssh, config_path)
                except RuntimeError:
                    logger.warning("Could not remove MongoDB tool settings file")
        if exit_code != 0:
            shutil.rmtree(dump_dir, ignore_errors=True)
            detail = redact_secret(stderr.strip() or stdout.strip() or "unknown error", conn.password)
            raise BackupError(f"Remote mongodump failed: {detail}")
        if not remote_dump_contains_backup_files(ssh, remote_stage):
            shutil.rmtree(dump_dir, ignore_errors=True)
            try:
                remove_remote_path(ssh, remote_stage)
            except RuntimeError:
                pass
            raise BackupError("mongodump finished but no backup files were created on the Linux server.")

        try:
            if progress_callback:
                progress_callback(0.7, f"Downloading backup to {dump_dir}...")
            download_remote_directory(ssh, remote_stage, dump_dir)
        except Exception as exc:
            shutil.rmtree(dump_dir, ignore_errors=True)
            raise BackupError(f"Could not download backup to this PC: {exc}") from exc
        finally:
            try:
                remove_remote_path(ssh, remote_stage)
            except RuntimeError:
                logger.warning("Could not remove remote staging folder: %s", remote_stage)

        if not _directory_has_dump_files(dump_dir):
            shutil.rmtree(dump_dir, ignore_errors=True)
            raise BackupError("Backup download finished but the local folder is empty.")

        if progress_callback:
            progress_callback(1.0, "Backup saved on this PC and the dump files were verified")
        return dump_dir

    def _backup_mongodb_remote(
        self,
        request: BackupRequest,
        conn,
        progress_callback: Callable[[float, str], None] | None,
    ) -> Path:
        import tempfile

        from backend.models.schemas import BackupSourceType
        from backend.services.mongo_tools import is_placeholder_remote_mongo_path
        from backend.services.ssh_client import (
            build_mongodump_remote_command,
            download_remote_directory,
            ensure_remote_backup_dir,
            install_remote_mongo_config,
            prepare_remote_output_dir,
            remote_backup_folder_name,
            remote_directory_exists,
            remote_dump_contains_backup_files,
            redact_secret,
            remote_posix_path,
            remove_remote_path,
            resolve_remote_mongo_endpoint,
            resolve_remote_mongodump_path,
            run_ssh_command,
            ssh_options_for_backup,
            ssh_options_from_connection,
            upload_remote_directory,
        )

        dest_ssh = ssh_options_for_backup(request, conn)
        if not dest_ssh:
            raise BackupError(
                "Remote MongoDB backup requires Linux SSH credentials. "
                "Use Linux Server (connection SSH) or Remote Linux Server (enter SSH below)."
            )

        preferred_dump = (
            request.remote_binary_path
            or dest_ssh.get("mongodump_path")
            or None
        )
        if preferred_dump and is_placeholder_remote_mongo_path(str(preferred_dump)):
            preferred_dump = None

        # Remote Linux Server is often just storage. Prefer mongodump on the
        # MongoDB connection SSH host, then copy the dump to the destination.
        exec_ssh = dest_ssh
        discovery_errors: list[str] = []
        mongodump_path: str | None = None
        ssh_candidates: list[tuple[str, dict]] = []
        conn_ssh = ssh_options_from_connection(conn)
        other = getattr(request, "backup_source", None) == BackupSourceType.OTHER_SERVER
        if (
            other
            and conn_ssh
            and str(conn_ssh.get("ssh_host") or "").strip()
            and str(conn_ssh.get("ssh_host")) != str(dest_ssh.get("ssh_host"))
        ):
            ssh_candidates.append(("MongoDB server", conn_ssh))
        ssh_candidates.append(("backup destination", dest_ssh))

        if progress_callback:
            progress_callback(0.15, "Locating mongodump on Linux...")
        for label, ssh_try in ssh_candidates:
            try:
                mongodump_path = resolve_remote_mongodump_path(ssh_try, preferred_dump)
                exec_ssh = ssh_try
                if progress_callback:
                    progress_callback(
                        0.22,
                        f"Using mongodump on {label} ({ssh_try.get('ssh_host')}): {mongodump_path}",
                    )
                break
            except RuntimeError as exc:
                discovery_errors.append(f"{label} ({ssh_try.get('ssh_host')}): {exc}")
        if not mongodump_path:
            raise BackupError(
                "mongodump was not found on any reachable Linux host.\n"
                + "\n".join(discovery_errors)
            )

        selected_dir = _mongo_backup_storage_dir((request.remote_output_dir or "").strip())
        backup_root = selected_dir or _mongo_backup_storage_dir(
            str(dest_ssh.get("remote_backup_dir") or "")
        )
        opts = conn.extra_options or {}
        auth_db = opts.get("auth_source") or opts.get("authSource") or "admin"
        db = self._mongo_target_database(request)
        try:
            mongo_host, mongo_port = resolve_remote_mongo_endpoint(
                conn, exec_ssh, prefer_loopback=True
            )
        except RuntimeError as exc:
            raise BackupError(str(exc)) from exc

        try:
            backup_root = ensure_remote_backup_dir(
                dest_ssh,
                backup_root or None,
                allow_fallback=not bool(selected_dir),
            )
        except RuntimeError as exc:
            selected = (backup_root or "").rstrip("/")
            if selected and remote_directory_exists(dest_ssh, selected):
                backup_root = selected
            elif (
                selected == "/riya/standalone/backups"
                and remote_directory_exists(dest_ssh, "/riya/standalone")
            ):
                backup_root = selected
            else:
                raise BackupError(str(exc)) from exc

        folder = remote_backup_folder_name(request.backup_folder_name, db or "all")
        remote_out = f"{backup_root.rstrip('/')}/{folder}"
        same_host = str(exec_ssh.get("ssh_host")) == str(dest_ssh.get("ssh_host"))
        dump_target = remote_out if same_host else f"/tmp/{folder}"
        try:
            prepare_remote_output_dir(exec_ssh if same_host else dest_ssh, dump_target)
            if not same_host:
                prepare_remote_output_dir(dest_ssh, remote_out)
        except RuntimeError as exc:
            raise BackupError(str(exc)) from exc

        config_path = ""
        exit_code = 1
        stdout = ""
        stderr = ""
        try:
            if progress_callback:
                progress_callback(
                    0.3,
                    f"Running mongodump on {exec_ssh.get('ssh_host')} → {dump_target}...",
                )
            config_path = install_remote_mongo_config(
                exec_ssh,
                host=mongo_host,
                port=mongo_port,
                username=conn.username,
                password=conn.password,
                auth_database=str(auth_db),
            )
            remote_cmd = build_mongodump_remote_command(
                mongodump_path=mongodump_path,
                mongo_host=mongo_host,
                mongo_port=mongo_port,
                username=conn.username,
                password=conn.password,
                auth_database=str(auth_db),
                database=db,
                output_dir=dump_target,
                collection=request.collection,
                gzip=bool(request.gzip_archive),
                config_path=config_path,
            )
            exit_code, stdout, stderr = run_ssh_command(
                ssh_host=exec_ssh["ssh_host"],
                fallback_host=exec_ssh["fallback_host"],
                ssh_port=exec_ssh["ssh_port"],
                username=exec_ssh["username"],
                password=exec_ssh["password"],
                command=remote_cmd,
                timeout=1800,
            )
        finally:
            if config_path:
                try:
                    remove_remote_path(exec_ssh, config_path)
                except RuntimeError:
                    logger.warning("Could not remove MongoDB tool settings file")
        if exit_code != 0:
            detail = redact_secret(stderr.strip() or stdout.strip() or "unknown error", conn.password)
            if "No such file or directory" in detail and "mongodump" in detail:
                detail += (
                    "\n\nThe mongodump binary path is wrong on the Linux server. "
                    "Update 'Mongodump binary' in Backup, or install MongoDB Database Tools."
                )
            raise BackupError(f"Remote mongodump failed: {detail}")
        if not remote_dump_contains_backup_files(exec_ssh, dump_target):
            raise BackupError(
                f"mongodump finished but no backup files were found in {dump_target}."
            )

        if not same_host:
            if progress_callback:
                progress_callback(
                    0.7,
                    f"Copying backup to Remote Linux Server {dest_ssh.get('ssh_host')}:{remote_out}...",
                )
            try:
                with tempfile.TemporaryDirectory(prefix="db_autopro_mongo_") as tmp:
                    local_dump = Path(tmp) / folder
                    download_remote_directory(exec_ssh, dump_target, local_dump)
                    upload_remote_directory(dest_ssh, local_dump, remote_out)
            except Exception as exc:
                raise BackupError(
                    f"mongodump succeeded on {exec_ssh.get('ssh_host')}, but copying "
                    f"to {dest_ssh.get('ssh_host')}:{remote_out} failed: {exc}"
                ) from exc
            finally:
                try:
                    remove_remote_path(exec_ssh, dump_target)
                except RuntimeError:
                    logger.warning("Could not remove staging folder: %s", dump_target)
            if not remote_dump_contains_backup_files(dest_ssh, remote_out):
                raise BackupError(
                    f"The backup was created on {exec_ssh.get('ssh_host')} but no dump files "
                    f"were found at {remote_out}."
                )

        if progress_callback:
            progress_callback(1.0, f"Backup verified on {dest_ssh.get('ssh_host')}: {remote_out}")

        return remote_posix_path(remote_out)

    def _create_mssql_backup(
        self,
        request: BackupRequest,
        result: OperationResult,
        track: Callable[[float, str], None],
    ) -> None:
        """Native SQL Server BACKUP DATABASE / BACKUP LOG run by the server itself."""
        from backend.services.mssql_native import (
            MssqlBackupOptions,
            MssqlNativeError,
            run_mssql_backup,
        )

        conn = resolve_connection(request.profile)
        database = (request.database or conn.database or "").strip()
        raw = (request.output_path or request.local_output_dir or "").strip()
        is_file = raw.lower().endswith((".bak", ".trn", ".bkp"))
        options = MssqlBackupOptions(
            database=database,
            mode=request.backup_mode,
            path=raw if is_file else "",
            folder="" if is_file else raw,
            compression=request.mssql_compression,
            checksum=request.mssql_checksum,
            copy_only=request.mssql_copy_only,
            verify=request.mssql_verify,
        )
        try:
            outcome = run_mssql_backup(conn, options, progress=track)
        except MssqlNativeError as exc:
            raise BackupError(str(exc)) from exc

        result.status = OperationStatus.COMPLETED
        result.message = f"{outcome.kind} backup of {outcome.database} completed on the SQL Server machine."
        result.output_path = outcome.path
        result.completed_at = datetime.now(timezone.utc)
        result.details = {
            "size_bytes": outcome.size_bytes,
            "method": request.method.value,
            "backup_mode": request.backup_mode.value,
            "category": BackupCategory.PHYSICAL.value,
            "db_type": request.db_type.value,
            "remote": False,
            "server_side": True,
            "profile": request.profile,
            "database": outcome.database,
            "progress": 1.0,
            "verified": outcome.verified,
            "compressed": outcome.compressed,
            "checksum": outcome.checksum,
            "copy_only": outcome.copy_only,
            "summary": outcome.summary_lines(),
        }

    def mssql_server_info(self, profile: str = "default") -> dict:
        """Default backup folder, edition and locality of the connected SQL Server."""
        from backend.services.mssql_native import MssqlNativeError, describe_server

        try:
            return describe_server(resolve_connection(profile))
        except MssqlNativeError as exc:
            raise BackupError(str(exc)) from exc

    def list_mssql_backups(
        self, profile: str = "default", database: str | None = None, limit: int = 50
    ) -> list[dict]:
        """Recent disk backups recorded by SQL Server (msdb), newest first."""
        from backend.services.mssql_native import MssqlNativeError, list_backup_history

        try:
            return list_backup_history(resolve_connection(profile), database, limit=limit)
        except MssqlNativeError as exc:
            raise BackupError(str(exc)) from exc

    def list_mssql_directory(self, profile: str = "default", path: str = "") -> dict:
        """List folders/files on the SQL Server machine for the Backup path picker."""
        from backend.services.mssql_native import MssqlNativeError, list_server_directory

        try:
            return list_server_directory(resolve_connection(profile), path)
        except MssqlNativeError as exc:
            raise BackupError(str(exc)) from exc

    def _backup_oracle(
        self,
        request: BackupRequest,
        output_path: Path,
        progress_callback: Callable[[float, str], None] | None,
    ) -> Path:
        return backup_oracle(request, output_path, progress_callback)

    def _compress(self, path: Path) -> Path:
        if self.settings.backup.compression_format == "gzip":
            compressed = path.with_suffix(path.suffix + ".gz")
            with path.open("rb") as f_in, gzip.open(compressed, "wb") as f_out:
                shutil.copyfileobj(f_in, f_out)
            path.unlink(missing_ok=True)
            return compressed
        return path

    def apply_retention_policy(self) -> int:
        """Delete backups older than retention_days. Returns count deleted."""
        retention = self.settings.backup.retention_days
        cutoff = datetime.now() - timedelta(days=retention)
        deleted = 0
        for item in self.output_dir.iterdir():
            if item.is_file() or item.is_dir():
                mtime = datetime.fromtimestamp(item.stat().st_mtime)
                if mtime < cutoff:
                    if item.is_dir():
                        shutil.rmtree(item)
                    else:
                        item.unlink()
                    deleted += 1
                    logger.info("Retention: deleted %s", item)
        return deleted

    def list_remote_backups(
        self,
        profile: str = "default",
        remote_dir: str | None = None,
        ssh_override: dict | None = None,
    ) -> list[dict]:
        """List MongoDB backups stored on the remote Linux server."""
        import shlex as _shlex

        from backend.services.ssh_client import run_ssh_command, ssh_options_from_connection

        conn = resolve_connection(profile)
        ssh = ssh_override or ssh_options_from_connection(conn)
        if not ssh:
            return []

        remote_root = remote_dir or ssh.get("remote_backup_dir", "/mnt/backup")
        quoted_root = _shlex.quote(remote_root.rstrip("/"))
        list_cmd = (
            f"find {quoted_root} -mindepth 1 -maxdepth 1 "
            f"\\( -type d -o -type f \\) -printf '%T@ %s %p\\n' 2>/dev/null | sort -rn"
        )
        exit_code, stdout, _stderr = run_ssh_command(
            ssh_host=ssh["ssh_host"],
            fallback_host=ssh["fallback_host"],
            ssh_port=ssh["ssh_port"],
            username=ssh["username"],
            password=ssh["password"],
            command=list_cmd,
        )
        if exit_code != 0:
            return []

        backups: list[dict] = []
        for line in stdout.splitlines():
            line = line.strip()
            if not line:
                continue
            parts = line.split(maxsplit=2)
            if len(parts) < 3:
                continue
            try:
                mtime = float(parts[0])
                size_bytes = int(parts[1])
            except ValueError:
                continue
            path = parts[2].strip()
            if not path:
                continue
            name = path.rstrip("/").split("/")[-1]
            backups.append({
                "name": name,
                "path": path,
                "size_bytes": size_bytes,
                "created_at": datetime.fromtimestamp(mtime).isoformat(),
                "remote": True,
            })
        return backups

    def _resolve_local_backup_dir(self, local_dir: str | None = None) -> Path:
        scan_dir = Path(local_dir) if local_dir else self.output_dir
        if not scan_dir.is_absolute():
            scan_dir = (Path.cwd() / scan_dir).resolve()
        else:
            scan_dir = scan_dir.resolve()
        return scan_dir

    def _folder_size_bytes(self, path: Path) -> int:
        if path.is_file():
            return path.stat().st_size
        return sum(f.stat().st_size for f in path.rglob("*") if f.is_file())

    def list_local_backups(self, local_dir: str | None = None) -> list[dict]:
        """List backup files and folders stored on this PC."""
        scan_dir = self._resolve_local_backup_dir(local_dir)
        if not scan_dir.exists():
            return []

        skip_names = {".db_autopro_chain", "__pycache__", ".git"}
        local: list[dict] = []
        for item in sorted(scan_dir.iterdir(), key=lambda p: p.stat().st_mtime, reverse=True):
            if item.name in skip_names or item.name.startswith("."):
                continue
            stat = item.stat()
            local.append({
                "name": item.name,
                "path": str(item),
                "size_bytes": self._folder_size_bytes(item),
                "created_at": datetime.fromtimestamp(stat.st_mtime).isoformat(),
                "remote": False,
            })
        return local

    def list_backups(
        self,
        profile: str = "default",
        local_dir: str | None = None,
        remote_dir: str | None = None,
        *,
        list_remote: bool = False,
        ssh_override: dict | None = None,
    ) -> list[dict]:
        """List backups from the remote Linux server or from this PC."""
        if list_remote:
            return self.list_remote_backups(
                profile, remote_dir=remote_dir, ssh_override=ssh_override
            )
        return self.list_local_backups(local_dir)

    def get_operation(self, operation_id: str) -> OperationResult | None:
        return _operations.get(operation_id)

    def validate_backup(self, backup_path: str) -> bool:
        """Validate backup file integrity."""
        path = Path(backup_path)
        if not path.exists():
            raise BackupError(f"Backup file not found: {backup_path}")
        if path.suffix == ".gz":
            try:
                with gzip.open(path, "rb") as f:
                    f.read(1024)
                return True
            except Exception as exc:
                raise BackupError(f"Invalid gzip backup: {exc}") from exc
        return path.stat().st_size > 0
