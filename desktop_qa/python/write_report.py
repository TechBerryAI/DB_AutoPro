"""Write a timestamped markdown report from this run's result log."""

from __future__ import annotations

import json
from datetime import datetime

from common import run_dir


def main() -> int:
    folder = run_dir()
    rows: list[dict] = []
    path = folder / "results.jsonl"
    if path.exists():
        for line in path.read_text(encoding="utf-8").splitlines():
            if line.strip():
                rows.append(json.loads(line))
    counts = {"PASS": 0, "FAIL": 0, "BLOCKED": 0, "SKIP": 0}
    for row in rows:
        counts[row.get("status", "FAIL")] = counts.get(row.get("status", "FAIL"), 0) + 1
    shots = sorted(p.name for p in (folder / "screenshots").glob("*.png"))
    stamp = folder.name
    lines = [
        f"# Desktop QA report {stamp}",
        "",
        f"Generated: {datetime.now().isoformat(timespec='seconds')}",
        "",
        f"- Passed: {counts['PASS']}",
        f"- Failed: {counts['FAIL']}",
        f"- Blocked: {counts['BLOCKED']}",
        f"- Skipped: {counts['SKIP']}",
        "",
        "| Step | Status | Detail |",
        "|---|---|---|",
    ]
    for row in rows:
        detail = str(row.get("detail", "")).replace("|", "/")
        lines.append(f"| {row.get('step')} | {row.get('status')} | {detail} |")
    lines.extend(["", "## Screenshots", ""])
    if shots:
        lines.extend(f"- {name}" for name in shots)
    else:
        lines.append("- none")
    report = folder / "report.md"
    report.write_text("\n".join(lines) + "\n", encoding="utf-8")
    print(report, flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
