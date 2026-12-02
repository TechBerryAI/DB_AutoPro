"""Shared helpers for the desktop QA runner. No secrets are written to logs."""

from __future__ import annotations

import json
import os
import sys
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))


def run_dir() -> Path:
    raw = os.environ.get("QA_RUN_DIR", "").strip()
    if not raw:
        raise RuntimeError("QA_RUN_DIR is not set")
    path = Path(raw)
    path.mkdir(parents=True, exist_ok=True)
    (path / "screenshots").mkdir(exist_ok=True)
    return path


def log(message: str) -> None:
    line = f"{datetime.now().isoformat(timespec='seconds')} {message}"
    print(line, flush=True)
    with (run_dir() / "runner.log").open("a", encoding="utf-8") as handle:
        handle.write(line + "\n")


def record(step: str, status: str, detail: str) -> None:
    status = status.upper()
    if status not in {"PASS", "FAIL", "BLOCKED", "SKIP"}:
        status = "FAIL"
    row = {
        "time": datetime.now().isoformat(timespec="seconds"),
        "step": step,
        "status": status,
        "detail": " ".join(str(detail).split())[:500],
    }
    with (run_dir() / "results.jsonl").open("a", encoding="utf-8") as handle:
        handle.write(json.dumps(row) + "\n")
    log(f"[{status}] {step}: {row['detail']}")


def python_exe() -> Path:
    candidate = ROOT / "venv" / "Scripts" / "python.exe"
    if candidate.is_file():
        return candidate
    return Path(sys.executable)
