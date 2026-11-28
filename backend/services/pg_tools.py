"""Locate PostgreSQL client binaries on the local machine."""

from __future__ import annotations

import os
import shutil
import sys
from pathlib import Path


def resolve_local_pg_tool(tool: str, preferred_path: str | None = None) -> str:
    """
    Find pg_dump and related PostgreSQL CLI tools on this PC.

    Checks PATH, a configured path, sibling binaries, and common Windows
    install folders (e.g. C:\\Program Files\\PostgreSQL\\18\\bin).
    """
    name = tool.strip()
    if not name:
        raise ValueError("tool name is required")

    candidates: list[Path] = []

    if preferred_path and preferred_path.strip():
        pref = Path(preferred_path.strip())
        if name not in pref.name.lower():
            pref = pref.parent / (f"{name}.exe" if sys.platform == "win32" else name)
        candidates.append(pref)

    for lookup in (name, f"{name}.exe"):
        found = shutil.which(lookup)
        if found:
            candidates.append(Path(found))

    if sys.platform == "win32":
        program_files = [
            os.environ.get("ProgramFiles", r"C:\Program Files"),
            os.environ.get("ProgramFiles(x86)", r"C:\Program Files (x86)"),
        ]
        for root in program_files:
            if not root:
                continue
            pg_root = Path(root) / "PostgreSQL"
            if pg_root.is_dir():
                for bin_dir in sorted(pg_root.glob("*/bin"), reverse=True):
                    candidates.append(bin_dir / f"{name}.exe")

    if name != "pg_dump":
        try:
            sibling = resolve_local_pg_tool("pg_dump")
            candidates.append(
                Path(sibling).with_name(f"{name}.exe" if sys.platform == "win32" else name)
            )
        except FileNotFoundError:
            pass

    seen: set[str] = set()
    for path in candidates:
        key = str(path).lower()
        if key in seen:
            continue
        seen.add(key)
        if path.is_file():
            return str(path)

    raise FileNotFoundError(name)


def is_pg_custom_dump(path: Path | str) -> bool:
    """True when the file is a pg_dump custom-format archive (magic PGDMP)."""
    target = Path(path)
    if not target.is_file():
        return False
    try:
        with target.open("rb") as handle:
            return handle.read(5) == b"PGDMP"
    except OSError:
        return False


def assert_readable_sql_dump(path: Path | str) -> None:
    """Raise if a ``.sql`` backup is actually a custom/binary archive (not cat-readable)."""
    target = Path(path)
    name = target.name.lower()
    if not name.endswith(".sql"):
        return
    if is_pg_custom_dump(target):
        raise ValueError(
            f"{target} looks like a PostgreSQL custom-format archive (PGDMP), not Plain SQL. "
            "Choose Backup Format 'Plain SQL' so the file is readable with cat "
            "(CREATE TABLE / COPY ...)."
        )
    try:
        with target.open("rb") as handle:
            head = handle.read(64)
    except OSError:
        return
    if not head:
        return
    # Gzip or other binary mistaken for .sql
    if head.startswith(b"\x1f\x8b") or b"\x00" in head[:32]:
        raise ValueError(
            f"{target} is not Plain SQL text. Re-run the backup with Backup Format "
            "'Plain SQL' so cat shows readable SQL."
        )


def assert_pg_dumpall_cluster_sql(path: Path | str) -> None:
    """Verify a file is a readable pg_dumpall cluster-level Plain SQL dump."""
    target = Path(path)
    if not target.is_file():
        raise ValueError(f"Cluster backup file is missing: {target}")
    size = target.stat().st_size
    if size <= 0:
        raise ValueError(f"Cluster backup file is empty: {target}")
    assert_readable_sql_dump(target)

    try:
        with target.open("r", encoding="utf-8", errors="replace") as handle:
            head = handle.read(512 * 1024)
            # Seek near the end for the completion marker on large dumps.
            if size > 64 * 1024:
                handle.seek(max(0, size - 64 * 1024))
                tail = handle.read()
            else:
                tail = head
    except OSError as exc:
        raise ValueError(f"Could not read cluster backup {target}: {exc}") from exc

    head_l = head.lower()
    tail_l = tail.lower()
    if "postgresql database cluster dump" not in head_l:
        raise ValueError(
            f"{target} is not a pg_dumpall cluster dump (missing "
            "'PostgreSQL database cluster dump' header). "
            "Select Entire PostgreSQL Cluster / All databases so pg_dumpall is used."
        )
    if "create role" not in head_l and "roles" not in head_l:
        raise ValueError(f"{target} is missing Roles / CREATE ROLE sections from pg_dumpall.")
    if (
        "\\connect" not in head
        and "create database" not in head_l
        and "databases" not in head_l
    ):
        raise ValueError(
            f"{target} is missing Databases / CREATE DATABASE / \\connect sections."
        )
    # Data/schema content is present on non-empty clusters.
    if "create table" not in head_l and "create database" not in head_l:
        raise ValueError(f"{target} has no CREATE TABLE or CREATE DATABASE statements.")
    if "copy " in head_l and "from stdin" not in head_l:
        # Unusual; still allow schema-only clusters without COPY.
        pass
    if "cluster dump complete" not in tail_l and "cluster dump complete" not in head_l:
        raise ValueError(
            f"{target} is missing the 'PostgreSQL database cluster dump complete' marker."
        )


def assert_pg_plain_sql_data_style(path: Path | str, method: str) -> None:
    """Verify Plain SQL dump uses COPY or INSERT statements matching the export method.

    ``method`` is ``copy`` or ``insert`` (see PgDataExportMethod). Schema-only dumps
    with no data are accepted.
    """
    target = Path(path)
    if not target.is_file() or not target.name.lower().endswith(".sql"):
        return
    assert_readable_sql_dump(target)
    style = (method or "copy").strip().lower()
    sample = ""
    try:
        with target.open("r", encoding="utf-8", errors="replace") as handle:
            # Large dumps: scan up to 4 MiB for the first data statement.
            sample = handle.read(4 * 1024 * 1024)
    except OSError as exc:
        raise ValueError(f"Could not read backup file {target}: {exc}") from exc

    upper = sample.upper()
    has_copy = "COPY " in upper and "FROM STDIN" in upper
    has_insert = "INSERT INTO " in upper

    if style in {"insert", "inserts"}:
        if has_copy and not has_insert:
            raise ValueError(
                f"{target} contains COPY statements but Data Export Method is INSERT. "
                "Re-run the backup with INSERT export enabled."
            )
        if not has_insert and "CREATE TABLE" in sample:
            # Schema-only / empty tables — no data statements to verify.
            return
        if not has_insert:
            raise ValueError(
                f"{target} has no INSERT INTO statements. Expected INSERT data export."
            )
        return

    # COPY (default)
    if has_insert and not has_copy:
        raise ValueError(
            f"{target} contains INSERT INTO statements but Data Export Method is COPY. "
            "Re-run the backup with COPY export (default Plain SQL)."
        )
    if not has_copy and "CREATE TABLE" in sample:
        return
    if not has_copy and ("PostgreSQL database dump" in sample or "database cluster dump" in sample):
        # Empty database dump is still valid Plain SQL.
        return
