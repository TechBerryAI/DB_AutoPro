"""SSH command execution for remote database operations."""

from __future__ import annotations

import shlex
import shutil
import socket
import stat
import threading
from pathlib import Path, PurePosixPath
from typing import Any, Callable


def remote_posix_path(remote_path: str) -> PurePosixPath:
    """Build a POSIX path for a Linux server location.

    Using ``pathlib.Path`` on Windows turns ``/mnt/backup/x.sql`` into
    ``\\mnt\\backup\\x.sql``, which breaks UI messages, restore lookups, and
    follow-up SSH commands. Always keep remote paths as PurePosixPath.
    """
    normalized = (remote_path or "").strip().replace("\\", "/")
    if not normalized:
        raise ValueError("remote path is required")
    return PurePosixPath(normalized)


def format_ssh_connect_error(
    host: str,
    port: int,
    username: str,
    exc: Exception,
    *,
    hint_hosts: list[str] | None = None,
) -> str:
    """Turn a Paramiko/network error into an actionable message for the UI."""
    detail = str(exc).strip() or exc.__class__.__name__
    lower = detail.lower()
    lines = [f"SSH connection failed to {username}@{host}:{port}.", detail]

    if "timed out" in lower or isinstance(exc, TimeoutError):
        lines = [
            f"SSH connection timed out to {host}:{port}.",
            "The server may be offline, on a different network, or blocking port 22.",
            "Verify the IP address, ping the host, and confirm SSH (sshd) is running.",
        ]
    elif (
        "error reading ssh protocol banner" in lower
        or "protocol banner" in lower
        or "10054" in lower
        or "forcibly closed" in lower
        or "connection reset" in lower
    ):
        lines = [
            f"The server is not connecting over SSH ({username}@{host}:{port}).",
            "The remote host closed the SSH handshake before login completed.",
            "Typical causes: the machine is offline, sshd is stopped, port 22 is blocked,",
            "or something else is answering on that port.",
            "Check that the server is powered on, reachable on the LAN, and SSH is running.",
        ]
    elif "authentication" in lower:
        lines = [
            f"SSH authentication failed for Linux user '{username}' on {host}:{port}.",
            "Use the Linux SSH login (not the database password unless they match).",
        ]
    elif "connection refused" in lower:
        lines = [
            f"SSH connection refused on {host}:{port}.",
            "SSH may not be running on that host, or a firewall is blocking port 22.",
        ]
    elif "no route" in lower or "unreachable" in lower:
        lines = [
            f"Network unreachable: cannot connect to {host}:{port}.",
            "Check VPN, Wi-Fi, and that this PC can reach the server IP.",
        ]

    if hint_hosts:
        unique = [h for h in hint_hosts if h and h != host]
        if unique:
            lines.append(f"Known working SSH host for this connection: {unique[0]}")

    return "\n".join(lines)


def resolve_ssh_host(ssh_host: str | None, fallback_host: str) -> str:
    """Resolve SSH hostname, falling back to the database host IP if needed."""
    candidates: list[str] = []
    for host in (ssh_host, fallback_host):
        if host and host.strip() and host.strip() not in candidates:
            candidates.append(host.strip())

    last_error: Exception | None = None
    for host in candidates:
        try:
            socket.getaddrinfo(host, 22, type=socket.SOCK_STREAM)
            return host
        except socket.gaierror as exc:
            last_error = exc

    tried = ", ".join(candidates) if candidates else "empty"
    raise RuntimeError(
        f"Cannot resolve Linux host ({tried}). "
        f"Use the server IP address (e.g. {fallback_host}) in the Linux host field."
    ) from last_error


def run_ssh_command(
    *,
    ssh_host: str | None,
    fallback_host: str,
    ssh_port: int,
    username: str,
    password: str,
    command: str,
    timeout: int = 600,
    on_progress: Callable[[int], None] | None = None,
    stdin_text: str | None = None,
) -> tuple[int, str, str]:
    """Run a command on a remote Linux host over SSH.

    on_progress receives elapsed seconds while the remote command is still running.
    """
    import select
    import time

    try:
        import paramiko
    except ImportError as exc:
        raise RuntimeError("paramiko is not installed. Run: pip install paramiko") from exc

    from backend.services.ssh_host_keys import SshHostKeyError, connect_verified_client

    resolved_host = resolve_ssh_host(ssh_host, fallback_host)
    client = paramiko.SSHClient()
    try:
        connect_verified_client(
            client,
            hostname=resolved_host,
            port=ssh_port,
            username=username,
            password=password,
            timeout=15,
            banner_timeout=30,
            auth_timeout=30,
        )
        _stdin, stdout, stderr = client.exec_command(command, timeout=timeout)
        if stdin_text:
            try:
                _stdin.write(stdin_text)
                _stdin.flush()
                _stdin.channel.shutdown_write()
            except Exception as exc:
                raise RuntimeError("The remote command did not accept input") from exc
        channel = stdout.channel
        stdout_chunks: list[bytes] = []
        stderr_chunks: list[bytes] = []
        started = time.monotonic()
        deadline = started + max(1, timeout)
        last_progress_at = 0.0

        # Drain both streams while waiting so full buffers cannot deadlock
        # recv_exit_status() (common Paramiko hang with long commands).
        while True:
            now = time.monotonic()
            if now > deadline:
                try:
                    channel.close()
                except Exception:
                    pass
                raise RuntimeError(
                    f"SSH command timed out after {timeout}s. "
                    "The remote command may still be running on the server."
                )

            if channel.recv_ready():
                chunk = channel.recv(65536)
                if chunk:
                    stdout_chunks.append(chunk)
            if channel.recv_stderr_ready():
                chunk = channel.recv_stderr(65536)
                if chunk:
                    stderr_chunks.append(chunk)

            if on_progress and (now - last_progress_at) >= 1.5:
                on_progress(int(now - started))
                last_progress_at = now

            if channel.exit_status_ready():
                while channel.recv_ready():
                    chunk = channel.recv(65536)
                    if not chunk:
                        break
                    stdout_chunks.append(chunk)
                while channel.recv_stderr_ready():
                    chunk = channel.recv_stderr(65536)
                    if not chunk:
                        break
                    stderr_chunks.append(chunk)
                break

            transport = channel.get_transport()
            if transport is not None:
                try:
                    select.select([channel], [], [], 0.5)
                except (OSError, ValueError, TypeError):
                    time.sleep(0.25)
            else:
                time.sleep(0.25)

        exit_code = channel.recv_exit_status()
        out_text = b"".join(stdout_chunks).decode("utf-8", errors="replace")
        err_text = b"".join(stderr_chunks).decode("utf-8", errors="replace")
        return exit_code, out_text, err_text
    except SshHostKeyError:
        raise
    except paramiko.AuthenticationException as exc:
        raise RuntimeError(
            format_ssh_connect_error(resolved_host, ssh_port, username, exc)
        ) from exc
    except RuntimeError:
        raise
    except Exception as exc:
        raise RuntimeError(
            format_ssh_connect_error(resolved_host, ssh_port, username, exc)
        ) from exc
    finally:
        client.close()


def ssh_options_from_connection(conn: Any) -> dict[str, Any]:
    """Extract SSH settings stored on a resolved connection profile."""
    from backend.services.mongo_tools import is_placeholder_remote_mongo_path

    opts = conn.extra_options or {}
    if not opts.get("ssh_enabled"):
        return {}
    db_host = opts.get("db_host") or opts.get("mongo_host") or conn.host
    raw_dump = str(opts.get("mongodump_path") or "").strip()
    return {
        "ssh_host": opts.get("ssh_host") or db_host,
        "fallback_host": db_host,
        "ssh_port": int(opts.get("ssh_port", 22)),
        "username": opts.get("linux_username", ""),
        "password": opts.get("linux_password", ""),
        # Never inject the stale /mnt/...100.17.0 default — discovery finds the real binary.
        "mongodump_path": "" if is_placeholder_remote_mongo_path(raw_dump) else raw_dump,
        "remote_backup_dir": opts.get("remote_backup_dir", "/mnt/backup"),
    }


# System paths that look writable as root but are unsafe / unusable for postgres dumps.
_REMOTE_BACKUP_DENIED_PATHS = frozenset(
    {
        "",
        "/",
        "/bin",
        "/boot",
        "/dev",
        "/etc",
        "/lib",
        "/lib64",
        "/proc",
        "/root",
        "/run",
        "/sbin",
        "/sys",
        "/usr",
        "/var",
        "/var/lib",
        "/var/log",
        "/var/run",
    }
)


def is_unsafe_remote_backup_path(path: str | None) -> bool:
    """True for OS system directories that must not be used as backup targets."""
    normalized = (path or "").strip().rstrip("/") or "/"
    if normalized in _REMOTE_BACKUP_DENIED_PATHS:
        return True
    # Also block bare /var/lib/* parents that are not dedicated backup folders.
    if normalized in {"/var/lib/pgsql", "/var/lib/postgresql"}:
        return False
    return False


def ensure_remote_backup_dir(
    ssh: dict[str, Any],
    preferred: str | None = None,
    *,
    allow_fallback: bool = True,
) -> str:
    """Create a writable folder on the Linux host for remote backups.

    When ``preferred`` is set and ``allow_fallback`` is False (user-selected
    Server path), only that folder is used — never silently switched to
    ``/mnt/backup``. Soft fallbacks apply only when no explicit path was chosen.
    """
    import shlex

    preferred_path = (preferred or ssh.get("remote_backup_dir") or "").strip().rstrip("/")
    if preferred_path and is_unsafe_remote_backup_path(preferred_path):
        if not allow_fallback:
            raise RuntimeError(
                f"'{preferred_path}' is a system directory and cannot be used for backups. "
                "Choose another folder in Server path (for example /mnt/backup or a folder "
                "under your home directory)."
            )
        preferred_path = ""

    def _try_path(path: str) -> tuple[bool, str]:
        cmd = (
            f"mkdir -p {shlex.quote(path)} && "
            f"test -w {shlex.quote(path)} && "
            f"printf ok"
        )
        try:
            code, out, err = run_ssh_command(
                command=cmd,
                timeout=60,
                **_ssh_kwargs(ssh),
            )
        except Exception as exc:
            return False, str(exc)
        if code == 0 and "ok" in (out or ""):
            return True, ""
        return False, (err or out or f"exit {code}").strip()

    if preferred_path:
        ok, detail = _try_path(preferred_path)
        if ok:
            return preferred_path
        if not allow_fallback:
            raise RuntimeError(
                f"Could not create or write to your selected folder '{preferred_path}' "
                f"on the Linux server ({detail or 'permission denied'}). "
                "Fix permissions for that folder, or choose a different Server path."
            )

    if not allow_fallback:
        raise RuntimeError(
            "Choose a Server path folder where the backup should be written."
        )

    home = ""
    try:
        code, home_out, _err = run_ssh_command(
            command='printf %s "$HOME"',
            timeout=30,
            **_ssh_kwargs(ssh),
        )
        if code == 0:
            home = (home_out or "").strip()
    except Exception:
        home = ""
    if not home:
        user = str(ssh.get("username") or "user").strip() or "user"
        home = f"/home/{user}" if user != "root" else "/root"
    fallback = f"{home.rstrip('/')}/db_autopro_backups"
    postgres_fallbacks = (
        "/mnt/backup",
        "/var/lib/pgsql/db_autopro_backups",
        "/var/lib/postgresql/db_autopro_backups",
        "/tmp/db_autopro_backups",
    )

    candidates: list[str] = []
    for path in (preferred_path, fallback, *postgres_fallbacks):
        if not path or path in candidates:
            continue
        if is_unsafe_remote_backup_path(path):
            continue
        candidates.append(path)

    errors: list[str] = []
    for path in candidates:
        ok, detail = _try_path(path)
        if ok:
            return path
        errors.append(f"{path}: {detail}")

    raise RuntimeError(
        "Could not create a writable backup folder on the Linux server. Tried:\n  - "
        + "\n  - ".join(errors)
        + "\n\nChoose a folder you can write to in Server path "
        "(for example /mnt/backup or your home directory), not /var/lib."
    )


def remote_directory_exists(ssh: dict[str, Any], path: str) -> bool:
    """True when ``path`` is an existing directory on the Linux host."""
    target = (path or "").strip().rstrip("/")
    if not target.startswith("/"):
        return False
    try:
        code, out, _err = run_ssh_command(
            command=f"test -d {shlex.quote(target)} && printf ok",
            timeout=30,
            **_ssh_kwargs(ssh),
        )
    except Exception:
        return False
    return code == 0 and "ok" in (out or "")


def prepare_remote_output_dir(ssh: dict[str, Any], path: str) -> str:
    """Create ``path`` so the SSH user can write a backup inside it.

    A selected Server path such as ``/riya/standalone`` is often readable but
    owned by root. This creates only the backup folder. When the SSH user
    cannot create it, sudo creates that folder and gives it to the SSH user.
    The parent directory is not chmod'd or chowned.
    """
    target = (path or "").strip().rstrip("/")
    parent, _sep, leaf = target.rpartition("/")
    if (
        not target.startswith("/")
        or not parent
        or not leaf
        or leaf in {".", ".."}
        or ".." in target.split("/")
        or is_unsafe_remote_backup_path(target)
    ):
        raise RuntimeError(f"Backup folder '{path or '(empty)'}' cannot be used.")

    kwargs = _ssh_kwargs(ssh)
    user = str(kwargs.get("username") or "").strip()
    password = str(kwargs.get("password") or "")
    if not user or any(char in user for char in "\r\n"):
        raise RuntimeError("SSH username is required to create the backup folder.")
    quoted = shlex.quote(target)

    def _hide(text: str) -> str:
        if password and password in text:
            return text.replace(password, "[REDACTED]")
        return text

    def _ready(command: str, *, stdin_text: str | None = None) -> tuple[bool, str]:
        try:
            code, out, err = run_ssh_command(
                command=command,
                timeout=60,
                stdin_text=stdin_text,
                **kwargs,
            )
        except Exception as exc:
            return False, _hide(str(exc))
        if code == 0 and "ok" in (out or ""):
            return True, ""
        return False, _hide((err or out or f"exit {code}").strip())

    ok, _detail = _ready(f"mkdir -p -- {quoted} && test -w {quoted} && printf ok")
    if ok:
        return target

    owned = f"mkdir -p -- {quoted} && chown -- {shlex.quote(user)} {quoted}"
    elevated = f"bash -c {shlex.quote(owned)}"
    ok, detail = _ready(f"sudo -n {elevated} && test -w {quoted} && printf ok")
    if ok:
        return target

    usable_password = bool(password) and "\n" not in password and "\r" not in password
    if usable_password and user != "root":
        ok, detail = _ready(
            f"sudo -S -p '' {elevated} && test -w {quoted} && printf ok",
            stdin_text=password + "\n",
        )
        if ok:
            return target

    raise RuntimeError(
        f"Could not create backup folder '{target}' on the Linux server "
        f"({detail or 'permission denied'}). The Linux user cannot write in the "
        "selected folder, and sudo could not create the backup folder. "
        "The parent folder was not changed."
    )


def ensure_remote_dir_writable_by_postgres(
    ssh: dict[str, Any],
    path: str,
    *,
    allow_fallback: bool = True,
) -> str:
    """Ensure ``path`` is writable by the postgres OS user (peer-auth pg_dump).

    Root can write to many system folders that postgres cannot. When peer auth
    runs pg_dump as OS user postgres, the output directory must be writable by
    that user. With ``allow_fallback=False`` (user-selected Server path), only
    that folder is used — never silently moved to /tmp or another default.
    """
    import shlex

    requested = (path or "").strip().rstrip("/")
    target = requested
    if not target or is_unsafe_remote_backup_path(target):
        if not allow_fallback:
            raise RuntimeError(
                f"Backup folder '{path or '(empty)'}' cannot be used. "
                "Choose a dedicated folder in Server path."
            )
        target = "/tmp/db_autopro_backups"

    kwargs = _ssh_kwargs(ssh)
    ssh_user = str(kwargs.get("username") or "").strip()

    def _probe(dir_path: str) -> bool:
        quoted = shlex.quote(dir_path)
        marker = f"{dir_path.rstrip('/')}/.db_autopro_write_test"
        quoted_marker = shlex.quote(marker)
        inner = (
            f"mkdir -p {quoted} && "
            f"touch {quoted_marker} && rm -f {quoted_marker} && printf ok"
        )
        if ssh_user == "postgres":
            cmd = inner
        elif ssh_user == "root":
            cmd = (
                f"mkdir -p {quoted}; "
                f"chown postgres:postgres {quoted} 2>/dev/null || "
                f"chmod 1777 {quoted} 2>/dev/null || true; "
                f"if command -v runuser >/dev/null 2>&1; then "
                f"runuser -u postgres -- bash -lc {shlex.quote(inner)}; "
                f"else su -s /bin/bash postgres -c {shlex.quote(inner)}; fi"
            )
        else:
            cmd = (
                f"mkdir -p {quoted}; "
                f"chmod 1777 {quoted} 2>/dev/null || true; "
                f"sudo -n -u postgres -- bash -lc {shlex.quote(inner)}"
            )
        try:
            code, out, _err = run_ssh_command(command=cmd, timeout=60, **kwargs)
        except Exception:
            return False
        return code == 0 and "ok" in (out or "")

    if _probe(target):
        return target

    # Keep under the selected folder when possible (subdir), before any global fallback.
    local_subdir = f"{target}/db_autopro_backups"
    if not is_unsafe_remote_backup_path(local_subdir) and _probe(local_subdir):
        return local_subdir

    if not allow_fallback:
        raise RuntimeError(
            f"Your selected folder '{requested or target}' is not writable by the "
            "postgres OS user. Fix ownership/permissions on that folder, or choose "
            "another Server path."
        )

    for fallback in (
        "/var/lib/pgsql/db_autopro_backups",
        "/var/lib/postgresql/db_autopro_backups",
        "/tmp/db_autopro_backups",
    ):
        if is_unsafe_remote_backup_path(fallback):
            continue
        if _probe(fallback):
            return fallback

    raise RuntimeError(
        f"Backup folder '{path}' is not writable by the postgres OS user. "
        "Choose a dedicated backup directory (for example /mnt/backup or "
        "~/db_autopro_backups), not a system path like /var/lib."
    )


def ssh_options_for_backup(request: Any, conn: Any) -> dict[str, Any]:
    """Resolve SSH settings for a backup (connected profile or external Linux server)."""
    from backend.models.schemas import BackupSourceType
    from backend.services.mongo_tools import is_placeholder_remote_mongo_path

    if (
        request.use_remote_exec
        and getattr(request, "backup_source", None) == BackupSourceType.OTHER_SERVER
    ):
        host = (request.external_ssh_host or "").strip()
        user = (request.external_ssh_username or "").strip()
        if not host or not user:
            return {}
        raw_dump = str(getattr(request, "remote_binary_path", None) or "").strip()
        return {
            "ssh_host": host,
            "fallback_host": host,
            "ssh_port": int(request.external_ssh_port or 22),
            "username": user,
            "password": request.external_ssh_password or "",
            "mongodump_path": "" if is_placeholder_remote_mongo_path(raw_dump) else raw_dump,
            "remote_backup_dir": request.remote_output_dir or "/mnt/backup",
        }
    return ssh_options_from_connection(conn)


def pg_endpoint_from_connection(conn: Any) -> tuple[str, int]:
    """PostgreSQL host/port as seen from the Linux SSH server."""
    opts = conn.extra_options or {}
    db_host = str(opts.get("db_host") or opts.get("mongo_host") or conn.host)
    db_port = int(opts.get("db_port") or opts.get("mongo_port") or conn.port)
    ssh_host = str(opts.get("ssh_host") or db_host)
    if db_host in ("127.0.0.1", "localhost") or ssh_host == db_host:
        return "127.0.0.1", db_port
    return db_host, db_port


def mongo_endpoint_from_connection(conn: Any) -> tuple[str, int]:
    """Return the real MongoDB host/port (not the local SSH tunnel endpoint)."""
    opts = conn.extra_options or {}
    host = opts.get("mongo_host") or conn.host
    port = int(opts.get("mongo_port", conn.port))
    return str(host), port


def resolve_remote_mongo_endpoint(
    conn: Any, ssh: dict[str, Any], *, prefer_loopback: bool = False
) -> tuple[str, int]:
    """MongoDB host/port as the Linux SSH server must dial it.

    mongodump and mongorestore run on the SSH server. When that server is the MongoDB server, its own
    LAN address can time out from the inside (firewall or bind address), so 127.0.0.1 is tried first.
    Each candidate is tested from the SSH server before the tool runs, so an unreachable MongoDB gives a
    clear message instead of a mongodump timeout.
    """
    host, port = mongo_endpoint_from_connection(conn)
    ssh_host = str(ssh.get("ssh_host") or "").strip()
    candidates: list[str] = []
    if prefer_loopback and (host in ("127.0.0.1", "localhost") or (ssh_host and ssh_host == host)):
        candidates.append("127.0.0.1")
    if host not in candidates:
        candidates.append(host)
    kwargs = _ssh_kwargs(ssh)
    failures: list[str] = []
    for candidate in candidates:
        probe = f"timeout 6 bash -c {shlex.quote(f'exec 3<>/dev/tcp/{candidate}/{port}')}"
        try:
            code, _out, _err = run_ssh_command(command=probe, timeout=30, **kwargs)
        except Exception:
            return host, port
        if code == 0:
            return candidate, port
        if code == 127:
            return host, port
        failures.append(candidate)
    shown_ssh = ssh_host or "the Linux server"
    raise RuntimeError(
        f"The Linux server {shown_ssh} cannot reach MongoDB at {' or '.join(f'{c}:{port}' for c in failures)}.\n"
        "mongodump runs on that server, so it must be able to connect to MongoDB itself. Confirm that:\n"
        "  1. mongod is running and listening on that port (ss -ltnp | grep " + str(port) + ").\n"
        "  2. If the SSH server is a different machine from MongoDB, it can route to the MongoDB IP "
        "(same subnet or an allowed route) and its firewall allows the port.\n"
        "  3. Otherwise choose the MongoDB server itself as the SSH server for this backup."
    )


def remote_backup_folder_name(custom_name: str | None = None, db_name: str = "all") -> str:
    """Build a timestamped backup folder name, optionally using a custom prefix."""
    from datetime import datetime
    import re

    timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    if custom_name and custom_name.strip():
        raw = custom_name.strip()
        if re.search(r"<timestamp>", raw, re.IGNORECASE):
            named = re.sub(r"<timestamp>", timestamp, raw, flags=re.IGNORECASE)
            return re.sub(r'[<>:"/\\|?*]+', "_", named)
        base = re.sub(r'[<>:"/\\|?*\s]+', "_", raw).strip("._")
        base = base or "db_backup"
        return f"{base}_{timestamp}"
    return f"db_backup_{timestamp}"


def _ssh_kwargs(ssh: dict[str, Any]) -> dict[str, Any]:
    return {
        "ssh_host": ssh["ssh_host"],
        "fallback_host": ssh["fallback_host"],
        "ssh_port": ssh["ssh_port"],
        "username": ssh["username"],
        "password": ssh["password"],
    }


def resolve_remote_mongodump_path(ssh: dict[str, Any], preferred_path: str | None = None) -> str:
    """Locate a working mongodump binary on the Linux server over SSH.

    The configured path is tried first when it is a real install. The old
    /mnt/...100.17.0 default is ignored so discovery can find tools under a
    home directory, /opt, /usr, or another prefix.
    """
    from backend.services.mongo_tools import (
        is_placeholder_remote_mongo_path,
        sibling_mongo_tool_path,
    )

    kwargs = _ssh_kwargs(ssh)
    candidates: list[str] = []
    preferred = sibling_mongo_tool_path(preferred_path, "mongodump")
    if preferred:
        candidates.append(preferred)
    known_dump = (
        "/riya/standalone/mongodb-database-tools-ubuntu2204-x86_64-100.19.1/bin/mongodump"
    )
    if known_dump not in candidates:
        candidates.append(known_dump)

    for candidate in candidates:
        cmd = f"test -x {shlex.quote(candidate)} && echo {shlex.quote(candidate)}"
        exit_code, stdout, _stderr = run_ssh_command(command=cmd, timeout=30, **kwargs)
        if exit_code != 0:
            continue
        found = _first_remote_binary_path(stdout)
        if found:
            return found

    discovery_cmds = (
        "command -v mongodump 2>/dev/null",
        (
            "ls -1 "
            "$HOME/mongodb-database-tools-*/bin/mongodump "
            "$HOME/*/mongodb-database-tools-*/bin/mongodump "
            "$HOME/*/*/mongodb-database-tools-*/bin/mongodump "
            "/mnt/mongodb-database-tools-*/bin/mongodump "
            "/opt/mongodb-database-tools-*/bin/mongodump "
            "/usr/bin/mongodump /usr/local/bin/mongodump "
            "2>/dev/null | head -n 1"
        ),
        (
            "find $HOME /home /riya /opt /usr /usr/local /mnt /srv /data "
            "-maxdepth 8 -name mongodump -type f -perm -111 "
            "2>/dev/null | head -n 1"
        ),
    )
    for cmd in discovery_cmds:
        exit_code, stdout, _stderr = run_ssh_command(command=cmd, timeout=60, **kwargs)
        if exit_code != 0:
            continue
        found = _first_remote_binary_path(stdout)
        if found:
            return found

    tried = (preferred_path or "").strip() or "(not set)"
    if is_placeholder_remote_mongo_path(tried):
        tried = "(auto-detect; previous /mnt Database Tools default is not used)"
    host = str(ssh.get("ssh_host") or "the Linux server")
    raise RuntimeError(
        f"mongodump was not found on the Linux server ({host}).\n"
        f"Tried path: {tried}\n"
        "Install MongoDB Database Tools on that server, or set the correct "
        "'Mongodump binary' path in Backup."
    )


def mongo_tools_config_document(
    *,
    host: str,
    port: int,
    username: str,
    password: str,
    auth_database: str,
) -> str:
    """YAML settings for mongodump and mongorestore 100.x.

    That config file only accepts ``password``, ``uri``, and the TLS password
    fields. Host, port, username, and the authentication database are command
    arguments. The password stays in this document and is not placed on the
    command line.
    """
    del host, port, username, auth_database

    def _quote(value: str) -> str:
        escaped = str(value).replace("\\", "\\\\").replace('"', '\\"')
        return f'"{escaped}"'

    return f"password: {_quote(password)}\n"


def redact_secret(text: str, secret: str | None) -> str:
    if secret and secret in (text or ""):
        return text.replace(secret, "[REDACTED]")
    return text or ""


def install_remote_mongo_config(
    ssh: dict[str, Any],
    *,
    host: str,
    port: int,
    username: str,
    password: str,
    auth_database: str,
) -> str:
    """Write MongoDB tool settings on the Linux host. Returns the file path."""
    import secrets

    path = f"/tmp/db_autopro_mongo_{secrets.token_hex(8)}.yaml"
    body = mongo_tools_config_document(
        host=host,
        port=port,
        username=username,
        password=password,
        auth_database=auth_database,
    )
    code, out, err = run_ssh_command(
        command=f"umask 077 && cat > {shlex.quote(path)}",
        timeout=30,
        stdin_text=body,
        **_ssh_kwargs(ssh),
    )
    if code != 0:
        detail = redact_secret((err or out or f"exit {code}").strip(), password)
        raise RuntimeError(
            "Could not prepare MongoDB tool settings on the Linux server"
            + (f" ({detail})" if detail else "")
            + "."
        )
    return path


def remote_dump_contains_backup_files(ssh: dict[str, Any], path: str) -> bool:
    """True when a directory contains mongodump BSON, metadata, or an archive."""
    target = (path or "").strip().rstrip("/")
    if not target.startswith("/"):
        return False
    quoted = shlex.quote(target)
    command = (
        f"find {quoted} -type f \\( "
        "-name '*.bson' -o -name '*.bson.gz' -o -name '*.metadata.json' "
        "-o -name '*.metadata.json.gz' -o -name '*.archive' -o -name '*.archive.gz' "
        "\\) | head -n 1"
    )
    try:
        code, out, _err = run_ssh_command(command=command, timeout=60, **_ssh_kwargs(ssh))
    except Exception:
        return False
    if code != 0:
        return False
    return any(line.strip().startswith("/") for line in (out or "").splitlines())


def mongorestore_outcome_error(stdout: str, stderr: str) -> str | None:
    """Return a failure reason when mongorestore exited without restoring data."""
    import re

    text = f"{stdout or ''}\n{stderr or ''}"
    lowered = text.lower()
    summary = re.search(
        r"(\d+) document\(s\) restored successfully\. (\d+) document\(s\) failed to restore\.",
        lowered,
    )
    restored = int(summary.group(1)) if summary else None
    failed = int(summary.group(2)) if summary else None
    duplicate_only = ("e11000" in lowered or "duplicate key" in lowered) and not any(
        "failed:" in line.lower()
        and "duplicate" not in line.lower()
        and "e11000" not in line.lower()
        for line in text.splitlines()
    )
    if summary and failed == 0:
        if restored == 0:
            return (
                "mongorestore finished but restored 0 documents. "
                "The backup folder has no dump files for the selected database."
            )
        return None
    if summary and restored == 0 and failed and duplicate_only:
        return (
            "The backup was read, and those documents are already in this database "
            f"({failed} duplicates were not inserted again). "
            "Check Drop existing collections before restore (--drop) and run Restore again "
            "to replace the current collections."
        )
    if "failed:" in lowered or "error scanning filesystem" in lowered:
        detail = (stderr or stdout or "mongorestore failed").strip()
        return detail.splitlines()[0][:500]
    if summary and failed:
        return (
            f"mongorestore restored {restored} documents and {failed} failed. "
            "Check the restore log for the first error."
        )
    if "0 document(s) restored" in lowered:
        return (
            "mongorestore finished but restored 0 documents. "
            "The backup folder has no dump files for the selected database."
        )
    return None


def build_mongodump_remote_command(
    *,
    mongodump_path: str,
    mongo_host: str,
    mongo_port: int,
    username: str,
    password: str,
    auth_database: str,
    output_dir: str,
    database: str | None = None,
    collection: str | None = None,
    gzip: bool = False,
    config_path: str | None = None,
) -> str:
    """Build a mongodump command from an argument list.

    When ``config_path`` is set, the password stays in that file and is not
    placed on the command line.
    """
    argv = [mongodump_path]
    if config_path:
        argv.extend(["--config", config_path])
    argv.extend(["--host", mongo_host, "--port", str(mongo_port)])
    if username:
        argv.extend(["--username", username, "--authenticationDatabase", auth_database or "admin"])
        if not config_path:
            argv.extend(["--password", password])
    if database:
        argv.extend(["--db", database])
    if collection:
        argv.extend(["--collection", collection])
    if gzip:
        argv.append("--gzip")
    argv.extend(["--out", output_dir])
    return shlex.join(argv)


def build_mongorestore_remote_command(
    *,
    mongorestore_path: str,
    mongo_host: str,
    mongo_port: int,
    username: str,
    password: str,
    auth_database: str,
    input_dir: str,
    database: str | None = None,
    collection: str | None = None,
    drop_existing: bool = False,
    extra_args: list[str] | None = None,
    config_path: str | None = None,
) -> str:
    """Build a mongorestore command from an argument list.

    A selected database is passed with ``--nsInclude``, not the deprecated ``--db``.
    """
    argv = [mongorestore_path]
    if config_path:
        argv.extend(["--config", config_path])
    argv.extend(["--host", mongo_host, "--port", str(mongo_port)])
    if username:
        argv.extend(["--username", username, "--authenticationDatabase", auth_database or "admin"])
        if not config_path:
            argv.extend(["--password", password])
    flags = list(extra_args or [])
    if drop_existing and "--drop" not in flags:
        flags.append("--drop")
    if not any(flag.startswith("--nsInclude") for flag in flags):
        if database and collection:
            flags.append(f"--nsInclude={database}.{collection}")
        elif database:
            flags.append(f"--nsInclude={database}.*")
    argv.extend(flags)
    has_archive = any(flag.startswith("--archive=") for flag in flags)
    if not has_archive:
        argv.append(input_dir)
    return shlex.join(argv)


def _first_remote_binary_path(stdout: str) -> str | None:
    for line in stdout.splitlines():
        path = line.strip()
        if path.startswith("/") and " " not in path:
            return path
    return None


def resolve_remote_mongorestore_path(ssh: dict[str, Any], preferred_path: str | None = None) -> str:
    """Locate a working mongorestore binary on the Linux server over SSH.

    The configured path is tried first when it is a real install. The old
    /mnt/...100.17.0 default is ignored so discovery can find tools installed
    under a home directory, /opt, /usr, or another prefix.
    """
    from backend.services.mongo_tools import (
        is_placeholder_remote_mongo_path,
        sibling_mongo_tool_path,
    )

    kwargs = _ssh_kwargs(ssh)
    candidates: list[str] = []
    preferred = sibling_mongo_tool_path(preferred_path, "mongorestore")
    if preferred:
        candidates.append(preferred)
    known_restore = (
        "/riya/standalone/mongodb-database-tools-ubuntu2204-x86_64-100.19.1/bin/mongorestore"
    )
    if known_restore not in candidates:
        candidates.append(known_restore)

    for candidate in candidates:
        cmd = f"test -x {shlex.quote(candidate)} && echo {shlex.quote(candidate)}"
        exit_code, stdout, _stderr = run_ssh_command(command=cmd, timeout=30, **kwargs)
        if exit_code != 0:
            continue
        found = _first_remote_binary_path(stdout)
        if found:
            return found

    discovery_cmds = (
        "command -v mongorestore 2>/dev/null",
        (
            "ls -1 "
            "$HOME/mongodb-database-tools-*/bin/mongorestore "
            "$HOME/*/mongodb-database-tools-*/bin/mongorestore "
            "$HOME/*/*/mongodb-database-tools-*/bin/mongorestore "
            "/mnt/mongodb-database-tools-*/bin/mongorestore "
            "/opt/mongodb-database-tools-*/bin/mongorestore "
            "/usr/bin/mongorestore /usr/local/bin/mongorestore "
            "2>/dev/null | head -n 1"
        ),
        (
            "find $HOME /home /riya /opt /usr /usr/local /mnt /srv /data "
            "-maxdepth 8 -name mongorestore -type f -perm -111 "
            "2>/dev/null | head -n 1"
        ),
    )
    for cmd in discovery_cmds:
        exit_code, stdout, _stderr = run_ssh_command(command=cmd, timeout=60, **kwargs)
        if exit_code != 0:
            continue
        found = _first_remote_binary_path(stdout)
        if found:
            return found

    tried = (preferred_path or "").strip() or "(not set)"
    if is_placeholder_remote_mongo_path(tried):
        tried = "(auto-detect; previous /mnt Database Tools default is not used)"
    raise RuntimeError(
        "mongorestore was not found on the Linux server.\n"
        f"Tried path: {tried}\n"
        "Install MongoDB Database Tools on the server, or set the correct "
        "'Mongorestore binary' path in Restore."
    )


def flatten_mongodump_output(output_dir: Path, database: str) -> None:
    """Move collection files from output_dir/database/ into output_dir/."""
    nested = output_dir / database
    if not nested.is_dir():
        return
    for item in nested.iterdir():
        target = output_dir / item.name
        if target.exists():
            if target.is_dir():
                shutil.rmtree(target)
            else:
                target.unlink()
        shutil.move(str(item), str(output_dir))
    try:
        nested.rmdir()
    except OSError:
        shutil.rmtree(nested, ignore_errors=True)


def flatten_remote_mongodump_output(ssh: dict[str, Any], remote_dir: str, database: str) -> None:
    """Hoist mongodump files from remote_dir/database/ into remote_dir/ on the server."""
    remote_dir = remote_dir.rstrip("/")
    nested = f"{remote_dir}/{database}"
    cmd = (
        f"nested={shlex.quote(nested)}; "
        f"out={shlex.quote(remote_dir)}; "
        f'if [ -d "$nested" ]; then cp -a "$nested"/. "$out"/ && rm -rf "$nested"; fi'
    )
    exit_code, _stdout, stderr = run_ssh_command(command=cmd, timeout=120, **_ssh_kwargs(ssh))
    if exit_code != 0:
        raise RuntimeError(f"Could not flatten remote mongodump output: {stderr.strip()}")


def _open_ssh_client(ssh: dict[str, Any]):
    try:
        import paramiko
    except ImportError as exc:
        raise RuntimeError("paramiko is not installed. Run: pip install paramiko") from exc

    host = str(ssh.get("ssh_host") or "").strip()
    fallback = str(ssh.get("fallback_host") or host).strip()
    username = str(ssh.get("username") or "").strip()
    password = str(ssh.get("password") or "")
    try:
        port = int(ssh.get("ssh_port") or 22)
    except (TypeError, ValueError) as exc:
        raise RuntimeError("SSH port must be a number (default 22).") from exc

    if not host:
        raise RuntimeError("SSH host / IP is required.")
    if not username:
        raise RuntimeError("SSH username is required.")

    from backend.services.ssh_host_keys import SshHostKeyError, connect_verified_client

    resolved_host = resolve_ssh_host(host, fallback or host)
    client = paramiko.SSHClient()
    try:
        connect_verified_client(
            client,
            hostname=resolved_host,
            port=port,
            username=username,
            password=password,
            timeout=15,
            banner_timeout=30,
            auth_timeout=30,
        )
    except SshHostKeyError:
        client.close()
        raise
    except paramiko.AuthenticationException as exc:
        client.close()
        raise RuntimeError(
            format_ssh_connect_error(resolved_host, port, username, exc)
        ) from exc
    except Exception as exc:
        client.close()
        raise RuntimeError(
            format_ssh_connect_error(resolved_host, port, username, exc)
        ) from exc
    return client


def list_remote_directory(ssh: dict[str, Any], remote_path: str) -> list[dict[str, Any]]:
    """List files and folders in a remote Linux directory via SFTP."""
    path = remote_path.rstrip("/") or "/"
    client = _open_ssh_client(ssh)
    try:
        sftp = client.open_sftp()
        entries: list[dict[str, Any]] = []
        for attr in sftp.listdir_attr(path):
            name = attr.filename
            if name in (".", ".."):
                continue
            full_path = f"{path.rstrip('/')}/{name}"
            is_dir = stat.S_ISDIR(attr.st_mode)
            if stat.S_ISLNK(attr.st_mode):
                try:
                    is_dir = stat.S_ISDIR(sftp.stat(full_path).st_mode)
                except OSError:
                    is_dir = False
            entries.append({
                "name": name,
                "path": full_path,
                "is_dir": is_dir,
                "size": 0 if is_dir else attr.st_size,
            })
        entries.sort(key=lambda item: (not item["is_dir"], item["name"].lower()))
        return entries
    except FileNotFoundError as exc:
        raise RuntimeError(f"Remote path not found: {path}") from exc
    except OSError as exc:
        raise RuntimeError(f"Could not list remote directory {path}: {exc}") from exc
    finally:
        client.close()


def _sftp_download_tree(sftp, remote_path: str, local_path: Path) -> None:
    local_path.mkdir(parents=True, exist_ok=True)
    for entry in sftp.listdir_attr(remote_path):
        remote_item = f"{remote_path.rstrip('/')}/{entry.filename}"
        local_item = local_path / entry.filename
        if stat.S_ISDIR(entry.st_mode):
            _sftp_download_tree(sftp, remote_item, local_item)
        else:
            sftp.get(remote_item, str(local_item))


def _sftp_upload_tree(sftp, local_path: Path, remote_path: str) -> None:
    try:
        sftp.mkdir(remote_path)
    except OSError:
        pass
    for item in local_path.iterdir():
        remote_item = f"{remote_path.rstrip('/')}/{item.name}"
        if item.is_dir():
            _sftp_upload_tree(sftp, item, remote_item)
        else:
            sftp.put(str(item), remote_item)


def upload_remote_directory(ssh: dict[str, Any], local_path: Path, remote_path: str) -> None:
    """Upload a local directory tree to a remote folder via SFTP."""
    client = _open_ssh_client(ssh)
    try:
        sftp = client.open_sftp()
        _sftp_upload_tree(sftp, local_path, remote_path)
    finally:
        client.close()


def upload_remote_file(ssh: dict[str, Any], local_path: Path, remote_path: str) -> None:
    """Upload a single local file to a remote path via SFTP."""
    client = _open_ssh_client(ssh)
    try:
        sftp = client.open_sftp()
        remote_parent = remote_path.rsplit("/", 1)[0]
        if remote_parent:
            try:
                sftp.mkdir(remote_parent)
            except OSError:
                pass
        sftp.put(str(local_path), remote_path)
    finally:
        client.close()


def _run_sftp_with_timeout(client: Any, work: Callable[[], None], timeout: float, description: str) -> None:
    """Run an SFTP transfer and close the session when ``timeout`` seconds elapse."""
    error: list[BaseException] = []
    finished = threading.Event()

    def _run() -> None:
        try:
            work()
        except BaseException as exc:
            error.append(exc)
        finally:
            finished.set()

    threading.Thread(target=_run, name="sftp-transfer", daemon=True).start()
    if finished.wait(timeout):
        if error:
            raise error[0]
        return

    try:
        client.close()
    except Exception:
        pass
    finished.wait(5)
    raise TimeoutError(
        f"Download timed out after {int(timeout)} seconds and was stopped: {description}"
    )


def download_remote_directory(
    ssh: dict[str, Any],
    remote_path: str,
    local_path: Path,
    timeout: float | None = None,
) -> None:
    """Download a remote directory tree to a local folder via SFTP.

    ``timeout`` is the maximum number of seconds for the whole copy. When it
    elapses the SSH session is closed so the transfer stops.
    """
    client = _open_ssh_client(ssh)
    try:
        def _copy() -> None:
            sftp = client.open_sftp()
            _sftp_download_tree(sftp, remote_path, local_path)

        if timeout is None:
            _copy()
        else:
            _run_sftp_with_timeout(client, _copy, timeout, remote_path)
    finally:
        try:
            client.close()
        except Exception:
            pass


def download_remote_file(
    ssh: dict[str, Any],
    remote_path: str,
    local_path: Path,
    on_progress: Callable[[int, int], None] | None = None,
    timeout: float | None = None,
) -> None:
    """Download a single remote file to the local PC via SFTP.

    on_progress(transferred_bytes, total_bytes) is invoked periodically.
    Uses SFTP prefetch + large reads for multi-GB dumps.
    """
    import time

    client = _open_ssh_client(ssh)

    def _copy() -> None:
        transport = client.get_transport()
        if transport is not None:
            # Enlarge the SSH window so large SFTP transfers stay pipelined.
            try:
                transport.default_window_size = 64 * 1024 * 1024
                transport.packetizer.REKEY_BYTES = pow(2, 40)
                transport.packetizer.REKEY_PACKETS = pow(2, 40)
            except Exception:
                pass

        sftp = client.open_sftp()
        local_path.parent.mkdir(parents=True, exist_ok=True)
        try:
            total = int(sftp.stat(remote_path).st_size)
        except OSError:
            total = 0

        transferred = 0
        last_report = 0.0
        chunk_size = 1024 * 1024  # 1 MiB

        with sftp.open(remote_path, "rb") as remote_file:
            try:
                # Prefetch dramatically speeds multi-GB downloads over Paramiko.
                if total > 0 and hasattr(remote_file, "prefetch"):
                    remote_file.prefetch(total)
            except Exception:
                pass
            with open(local_path, "wb") as local_file:
                while True:
                    data = remote_file.read(chunk_size)
                    if not data:
                        break
                    local_file.write(data)
                    transferred += len(data)
                    now = time.monotonic()
                    if on_progress and (now - last_report) >= 0.75:
                        on_progress(transferred, total or transferred)
                        last_report = now

        if on_progress:
            on_progress(transferred, total or transferred)

    try:
        if timeout is None:
            _copy()
        else:
            _run_sftp_with_timeout(client, _copy, timeout, remote_path)
    finally:
        try:
            client.close()
        except Exception:
            pass


def stream_ssh_stdout_to_file(
    ssh: dict[str, Any],
    command: str,
    local_path: Path,
    *,
    timeout: int = 7200,
    on_progress: Callable[[int, int, str], None] | None = None,
    gzip_decompress: bool = False,
) -> tuple[int, str]:
    """Run a remote command and stream its stdout to a local file.

    Faster than dump-to-/tmp then SFTP for large pg_dump archives: one transfer.
    When gzip_decompress=True, stdout is treated as gzip and written decompressed
    (used to speed Plain SQL over SSH while still saving a .sql file).
    on_progress(bytes_written, elapsed_seconds, latest_stderr_tail).
    Returns (exit_code, stderr_text).
    """
    import select
    import time
    import zlib

    try:
        import paramiko
    except ImportError as exc:
        raise RuntimeError("paramiko is not installed. Run: pip install paramiko") from exc

    from backend.services.ssh_host_keys import SshHostKeyError, connect_verified_client

    kwargs = _ssh_kwargs(ssh)
    resolved_host = resolve_ssh_host(kwargs["ssh_host"], kwargs["fallback_host"])
    client = paramiko.SSHClient()
    local_path.parent.mkdir(parents=True, exist_ok=True)

    stderr_chunks: list[bytes] = []
    written = 0
    started = time.monotonic()
    deadline = started + max(1, timeout)
    last_progress_at = 0.0
    decompressor = zlib.decompressobj(16 + zlib.MAX_WBITS) if gzip_decompress else None

    def _write_payload(raw: bytes, local_file) -> None:
        nonlocal written
        if not raw:
            return
        if decompressor is not None:
            data = decompressor.decompress(raw)
        else:
            data = raw
        if data:
            local_file.write(data)
            written += len(data)

    try:
        connect_verified_client(
            client,
            hostname=resolved_host,
            port=kwargs["ssh_port"],
            username=kwargs["username"],
            password=kwargs["password"],
            timeout=15,
            banner_timeout=30,
            auth_timeout=30,
        )
        transport = client.get_transport()
        if transport is not None:
            try:
                transport.default_window_size = 64 * 1024 * 1024
                transport.packetizer.REKEY_BYTES = pow(2, 40)
                transport.packetizer.REKEY_PACKETS = pow(2, 40)
            except Exception:
                pass

        _stdin, stdout, stderr = client.exec_command(command, timeout=timeout, bufsize=0)
        channel = stdout.channel
        # Request a large receive window for high-throughput streaming.
        try:
            channel.set_combine_stderr(False)
        except Exception:
            pass

        with open(local_path, "wb", buffering=1024 * 1024) as local_file:
            while True:
                now = time.monotonic()
                if now > deadline:
                    try:
                        channel.close()
                    except Exception:
                        pass
                    raise RuntimeError(
                        f"SSH stream timed out after {timeout}s while receiving the backup."
                    )

                got_data = False
                # Drain stdout first and as aggressively as possible (backup payload).
                while channel.recv_ready():
                    chunk = channel.recv(1024 * 1024)
                    if not chunk:
                        break
                    _write_payload(chunk, local_file)
                    got_data = True

                # Drain stderr lightly; keep a small rolling tail for error reporting only.
                while channel.recv_stderr_ready():
                    err_chunk = channel.recv_stderr(65536)
                    if not err_chunk:
                        break
                    stderr_chunks.append(err_chunk)
                    total_err = sum(len(c) for c in stderr_chunks)
                    while total_err > 65536 and len(stderr_chunks) > 1:
                        total_err -= len(stderr_chunks.pop(0))

                if on_progress and (now - last_progress_at) >= 0.75:
                    tail = b"".join(stderr_chunks[-2:]).decode("utf-8", errors="replace")
                    on_progress(written, int(now - started), tail[-240:])
                    last_progress_at = now

                if channel.exit_status_ready():
                    while channel.recv_ready():
                        chunk = channel.recv(1024 * 1024)
                        if not chunk:
                            break
                        _write_payload(chunk, local_file)
                    while channel.recv_stderr_ready():
                        err_chunk = channel.recv_stderr(65536)
                        if err_chunk:
                            stderr_chunks.append(err_chunk)
                    break

                if got_data:
                    # Keep the read loop hot while data is flowing.
                    continue

                if transport is not None:
                    try:
                        select.select([channel], [], [], 0.2)
                    except (OSError, ValueError, TypeError):
                        time.sleep(0.05)
                else:
                    time.sleep(0.05)

            if decompressor is not None:
                leftover = decompressor.flush()
                if leftover:
                    local_file.write(leftover)
                    written += len(leftover)

        exit_code = channel.recv_exit_status()
        err_text = b"".join(stderr_chunks).decode("utf-8", errors="replace")
        if on_progress:
            on_progress(written, int(time.monotonic() - started), err_text[-240:])
        return exit_code, err_text
    except SshHostKeyError:
        raise
    except paramiko.AuthenticationException as exc:
        raise RuntimeError(
            f"SSH authentication failed for Linux user '{kwargs['username']}'."
        ) from exc
    except RuntimeError:
        raise
    except Exception as exc:
        raise RuntimeError(f"SSH stream failed: {exc}") from exc
    finally:
        client.close()


def remote_file_size(ssh: dict[str, Any], remote_path: str) -> int:
    """Return remote file or directory size in bytes, or 0 when missing.

    Only measures the exact dump path — never a parent like /tmp.
    """
    path = (remote_path or "").strip()
    if not path or path in ("/", "/tmp", "/tmp/", "/var", "/var/tmp", "/var/tmp/"):
        return 0

    # Prefer a single-file size; for directories sum contents of that path only.
    cmd = (
        f"path={shlex.quote(path)}; "
        f"if [ -f \"$path\" ]; then stat -c%s \"$path\"; "
        f"elif [ -d \"$path\" ]; then du -sb \"$path\" | cut -f1; "
        f"else echo 0; fi"
    )
    exit_code, stdout, _stderr = run_ssh_command(command=cmd, timeout=30, **_ssh_kwargs(ssh))
    if exit_code != 0:
        return 0
    try:
        # Take the last numeric token only (ignore banners / warnings).
        for line in reversed(stdout.splitlines()):
            token = line.strip().split()[0] if line.strip() else ""
            if token.isdigit():
                return int(token)
    except (ValueError, IndexError):
        return 0
    return 0


def resolve_remote_pg_dump_path(ssh: dict[str, Any], preferred_path: str | None = None) -> str:
    """Locate pg_dump on the Linux server over SSH."""
    kwargs = _ssh_kwargs(ssh)
    candidates: list[str] = []
    if preferred_path and preferred_path.strip():
        candidates.append(preferred_path.strip())

    for candidate in candidates:
        cmd = f"test -x {shlex.quote(candidate)} && echo {shlex.quote(candidate)}"
        exit_code, stdout, _stderr = run_ssh_command(command=cmd, timeout=30, **kwargs)
        if exit_code == 0:
            for line in stdout.splitlines():
                if line.strip():
                    return line.strip()

    discovery_cmds = (
        "command -v pg_dump 2>/dev/null",
        "ls -1 /usr/lib/postgresql/*/bin/pg_dump 2>/dev/null | tail -n 1",
        "find /usr/bin /usr/local/bin /usr/lib/postgresql -maxdepth 4 -name pg_dump -type f 2>/dev/null | head -n 1",
    )
    for cmd in discovery_cmds:
        exit_code, stdout, _stderr = run_ssh_command(command=cmd, timeout=45, **kwargs)
        if exit_code != 0:
            continue
        for line in stdout.splitlines():
            path = line.strip()
            if path:
                return path

    raise RuntimeError(
        "pg_dump was not found on the Linux server. "
        "Install PostgreSQL client tools on the server (e.g. sudo apt install postgresql-client)."
    )


def can_use_postgres_peer_auth(ssh: dict[str, Any]) -> bool:
    """True when the SSH session can run pg_dump as the postgres OS user."""
    kwargs = _ssh_kwargs(ssh)
    username = str(kwargs.get("username") or "").strip()
    if username == "postgres":
        return True
    # root can usually switch user without a password prompt
    if username == "root":
        exit_code, _out, _err = run_ssh_command(
            command="id -u postgres >/dev/null 2>&1",
            timeout=20,
            **kwargs,
        )
        return exit_code == 0
    # passwordless sudo to postgres
    exit_code, _out, _err = run_ssh_command(
        command="sudo -n -u postgres true",
        timeout=20,
        **kwargs,
    )
    return exit_code == 0


def wrap_command_as_postgres_os_user(ssh_username: str, command: str) -> str:
    """Run a shell command as the postgres OS user on the Linux server."""
    user = (ssh_username or "").strip()
    if user == "postgres":
        return command
    if user == "root":
        # Prefer runuser/su so we do not depend on sudoers configuration.
        return (
            f"if command -v runuser >/dev/null 2>&1; then "
            f"runuser -u postgres -- bash -lc {shlex.quote(command)}; "
            f"else su -s /bin/bash postgres -c {shlex.quote(command)}; fi"
        )
    return f"sudo -n -u postgres -- bash -lc {shlex.quote(command)}"


def _sanitize_pg_dump_extra_args_for_plain(extra_args: list[str] | None) -> list[str]:
    """Drop format/compress flags that would turn a .sql file into a binary archive."""
    if not extra_args:
        return []
    cleaned: list[str] = []
    skip_next = False
    for arg in extra_args:
        if skip_next:
            skip_next = False
            continue
        text = str(arg or "")
        lower = text.lower()
        # Strip archive formats only (-Fc / --format=custom). Never strip plain -f <file>.
        if lower in {"-fc", "-ft", "-fd", "--format=custom", "--format=c", "--format=tar", "--format=directory"}:
            continue
        if lower.startswith("--format=") and "plain" not in lower:
            continue
        if lower == "--format":
            skip_next = True
            continue
        if lower.startswith("--compress") or lower in {"-z", "-Z"}:
            continue
        cleaned.append(text)
    return cleaned


def build_pg_dump_remote_command(
    *,
    pg_dump_path: str,
    pg_host: str,
    pg_port: int,
    username: str,
    password: str,
    output_path: str,
    database: str | None = None,
    dumpall: bool = False,
    compress_level: int = 1,
    custom_format: bool | None = None,
    format_args: list[str] | None = None,
    extra_args: list[str] | None = None,
    peer_auth: bool = False,
    ssh_username: str | None = None,
    pipe_gzip: bool = False,
) -> str:
    """Build a shell-safe pg_dump / pg_dumpall command for the Linux server.

    peer_auth=True runs as the postgres OS user over the local socket (superuser),
    which avoids permission-denied errors from limited DB roles.

    Use output_path='-' to write the archive to stdout (streamed over SSH).
    When pipe_gzip=True with stdout streaming, compress on the wire with gzip so
    Plain SQL transfers faster; the client decompresses to a .sql file locally.

    Any ``.sql`` output path is forced to ``--format=plain`` so ``cat`` shows
    readable CREATE/COPY text (never a PGDMP custom archive).
    """
    out = (output_path or "").strip()
    to_stdout = out == "-"
    force_plain = (not dumpall) and (to_stdout or out.lower().endswith(".sql"))

    if force_plain:
        resolved_format = "--format=plain"
        safe_extra = _sanitize_pg_dump_extra_args_for_plain(extra_args)
    elif format_args is not None:
        resolved_format = " ".join(shlex.quote(arg) for arg in format_args)
        safe_extra = list(extra_args or [])
    elif custom_format is True:
        resolved_format = f"--format=custom --compress={compress_level}"
        safe_extra = list(extra_args or [])
    elif custom_format is False:
        resolved_format = "--format=plain"
        safe_extra = _sanitize_pg_dump_extra_args_for_plain(extra_args)
    else:
        # Default to plain SQL text so remote .sql files are readable.
        resolved_format = "--format=plain"
        safe_extra = _sanitize_pg_dump_extra_args_for_plain(extra_args)
    extra = " ".join(shlex.quote(arg) for arg in safe_extra)
    extra = f"{extra} " if extra else ""

    def _maybe_gzip(dump_cmd: str) -> str:
        if to_stdout and pipe_gzip:
            return f"set -o pipefail; {dump_cmd} | gzip -1"
        return dump_cmd

    if peer_auth:
        # Local socket / peer authentication as OS user postgres (DB superuser).
        if dumpall:
            dump_cmd = f"{shlex.quote(pg_dump_path)} -f {shlex.quote(output_path)}"
        else:
            if not database:
                raise ValueError("database is required for pg_dump")
            # Match preview order: -d, format/data flags, then -f path.
            fmt = f"{extra}{resolved_format}".strip()
            dump_cmd = (
                f"{shlex.quote(pg_dump_path)} -d {shlex.quote(database)}"
                f"{(' ' + fmt) if fmt else ''} "
                f"-f {shlex.quote(output_path)}"
            )
        dump_cmd = _maybe_gzip(dump_cmd)
        user = (ssh_username or "").strip()
        # pipefail requires bash; postgres-user path returns the command bare.
        if to_stdout and pipe_gzip and user == "postgres":
            return f"bash -lc {shlex.quote(dump_cmd)}"
        wrapped = wrap_command_as_postgres_os_user(user, dump_cmd)
        if to_stdout:
            return wrapped
        # Make the dump readable for SFTP download by the SSH login user.
        # Keep dump exit status (do not mask failures with `|| true` on the whole chain).
        chmod_cmd = (
            f"status=$?; chmod -R a+rX {shlex.quote(output_path)} 2>/dev/null || true; "
            f"exit $status"
        )
        return f"{wrapped}; {chmod_cmd}"

    env = (
        f"PGPASSWORD={shlex.quote(password)} "
        f"PGCONNECT_TIMEOUT=20"
    )
    base = (
        f"{env} {shlex.quote(pg_dump_path)} "
        f"-h {shlex.quote(pg_host)} -p {pg_port} -U {shlex.quote(username)} "
        f"--no-password "
    )
    if dumpall:
        dump_cmd = f"{base}-f {shlex.quote(output_path)}"
    else:
        if not database:
            raise ValueError("database is required for pg_dump")
        fmt = f"{extra}{resolved_format}".strip()
        dump_cmd = (
            f"{base}-d {shlex.quote(database)}"
            f"{(' ' + fmt) if fmt else ''} "
            f"-f {shlex.quote(output_path)}"
        )
    dump_cmd = _maybe_gzip(dump_cmd)
    if to_stdout and pipe_gzip:
        return f"bash -lc {shlex.quote(dump_cmd)}"
    return dump_cmd


def remove_remote_path(ssh: dict[str, Any], remote_path: str) -> None:
    """Remove a remote file or directory."""
    cmd = f"rm -rf {shlex.quote(remote_path)}"
    exit_code, _stdout, stderr = run_ssh_command(command=cmd, timeout=120, **_ssh_kwargs(ssh))
    if exit_code != 0:
        raise RuntimeError(f"Could not remove remote path {remote_path}: {stderr.strip()}")


def move_remote_path(ssh: dict[str, Any], source: str, destination: str) -> str:
    """Move a remote file/dir into ``destination`` (creates parent folders).

    Used when pg_dump must stage under a postgres-writable folder (e.g. /tmp)
    and the finished backup should still land in the Server path the user chose.
    """
    src = (source or "").strip()
    dst = (destination or "").strip()
    if not src or not dst:
        raise RuntimeError("source and destination are required to move a remote backup")
    if src.rstrip("/") == dst.rstrip("/"):
        return dst
    parent = str(PurePosixPath(dst).parent)
    cmd = (
        f"mkdir -p {shlex.quote(parent)} && "
        f"mv -f {shlex.quote(src)} {shlex.quote(dst)} && "
        f"(chmod a+rX {shlex.quote(dst)} 2>/dev/null || true) && "
        f"printf ok"
    )
    exit_code, stdout, stderr = run_ssh_command(
        command=cmd, timeout=600, **_ssh_kwargs(ssh)
    )
    if exit_code != 0 or "ok" not in (stdout or ""):
        detail = (stderr or stdout or f"exit {exit_code}").strip()
        raise RuntimeError(
            f"Could not move backup into '{dst}': {detail}"
        )
    return dst


def ssh_options_from_external(
    *,
    host: str,
    port: int = 22,
    username: str,
    password: str = "",
) -> dict[str, Any]:
    """Build an SSH options dict for a standalone Linux server (not the DB connection)."""
    host = host.strip()
    return {
        "ssh_host": host,
        "fallback_host": host,
        "ssh_port": int(port or 22),
        "username": username.strip(),
        "password": password or "",
    }


def resolve_remote_pg_tool_path(ssh: dict[str, Any], tool: str) -> str:
    """Locate pg_restore, psql, or another PostgreSQL CLI next to pg_dump on the server."""
    pg_dump = resolve_remote_pg_dump_path(ssh, None)
    from pathlib import PurePosixPath

    candidate = str(PurePosixPath(pg_dump).parent / tool)
    kwargs = _ssh_kwargs(ssh)
    cmd = f"test -x {shlex.quote(candidate)} && echo {shlex.quote(candidate)}"
    exit_code, stdout, _stderr = run_ssh_command(command=cmd, timeout=30, **kwargs)
    if exit_code == 0:
        for line in stdout.splitlines():
            if line.strip():
                return line.strip()
    discovery = f"command -v {shlex.quote(tool)} 2>/dev/null"
    exit_code, stdout, _stderr = run_ssh_command(command=discovery, timeout=30, **kwargs)
    if exit_code == 0:
        for line in stdout.splitlines():
            if line.strip():
                return line.strip()
    raise RuntimeError(
        f"{tool} was not found on the Linux server. "
        "Install PostgreSQL client tools (e.g. sudo apt install postgresql-client)."
    )


def resolve_remote_mysql_path(ssh: dict[str, Any]) -> str:
    """Locate mysql client on the Linux server."""
    kwargs = _ssh_kwargs(ssh)
    for cmd in (
        "command -v mysql 2>/dev/null",
        "ls -1 /usr/bin/mysql /usr/local/bin/mysql 2>/dev/null | head -n 1",
    ):
        exit_code, stdout, _stderr = run_ssh_command(command=cmd, timeout=30, **kwargs)
        if exit_code != 0:
            continue
        for line in stdout.splitlines():
            if line.strip():
                return line.strip()
    raise RuntimeError(
        "mysql client was not found on the Linux server. "
        "Install it (e.g. sudo apt install mysql-client)."
    )


def build_pg_restore_remote_command(
    *,
    pg_restore_path: str,
    pg_host: str,
    pg_port: int,
    username: str,
    password: str,
    database: str,
    backup_path: str,
    peer_auth: bool = False,
    ssh_username: str | None = None,
) -> str:
    """Build pg_restore for a custom-format dump already on the Linux server."""
    restore_cmd = (
        f"{shlex.quote(pg_restore_path)} "
        f"-h {shlex.quote(pg_host)} -p {pg_port} "
        f"-U {shlex.quote(username)} -d {shlex.quote(database)} "
        f"--clean --if-exists --no-owner "
        f"{shlex.quote(backup_path)}"
    )
    if peer_auth:
        return wrap_command_as_postgres_os_user(ssh_username or "", restore_cmd)
    env = f"PGPASSWORD={shlex.quote(password)} PGCONNECT_TIMEOUT=20"
    return f"{env} {restore_cmd}"


def build_psql_restore_remote_command(
    *,
    psql_path: str,
    pg_host: str,
    pg_port: int,
    username: str,
    password: str,
    database: str,
    backup_path: str,
    peer_auth: bool = False,
    ssh_username: str | None = None,
) -> str:
    """Build psql -f for a plain SQL dump already on the Linux server."""
    restore_cmd = (
        f"{shlex.quote(psql_path)} "
        f"-h {shlex.quote(pg_host)} -p {pg_port} "
        f"-U {shlex.quote(username)} -d {shlex.quote(database)} "
        f"-f {shlex.quote(backup_path)}"
    )
    if peer_auth:
        return wrap_command_as_postgres_os_user(ssh_username or "", restore_cmd)
    env = f"PGPASSWORD={shlex.quote(password)} PGCONNECT_TIMEOUT=20"
    return f"{env} {restore_cmd}"


def build_mysql_restore_remote_command(
    *,
    mysql_path: str,
    mysql_host: str,
    mysql_port: int,
    username: str,
    password: str,
    database: str,
    backup_path: str,
) -> str:
    """Build mysql import for a .sql file already on the Linux server."""
    return (
        f"{shlex.quote(mysql_path)} "
        f"-h {shlex.quote(mysql_host)} -P {mysql_port} "
        f"-u {shlex.quote(username)} -p{shlex.quote(password)} "
        f"{shlex.quote(database)} < {shlex.quote(backup_path)}"
    )
