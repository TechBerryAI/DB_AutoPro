"""Health-check every saved database profile. Passwords are never printed."""

from __future__ import annotations

import json

from common import log, record, run_dir


def main() -> int:
    from backend.connectors.base import get_connector_from_info
    from desktop.connection_store import load_saved_servers

    servers = load_saved_servers()
    log(f"saved profiles: {len(servers)}")
    rows: list[dict] = []
    if not servers:
        record("Database profiles", "BLOCKED", "No saved connections in var/data")
        return 0

    healthy = 0
    for server in servers:
        label = f"{server.name} ({server.db_type} {server.host}:{server.port})"
        try:
            result = server.to_connection_result()
            connector = get_connector_from_info(result.db_type, result.to_connection_info())
            health = connector.health_check()
            if health.get("status") == "healthy":
                healthy += 1
                detail = f"version={health.get('version')} latency_ms={health.get('latency_ms')}"
                record(f"DB {server.name}", "PASS", detail)
                rows.append({"name": server.name, "engine": server.db_type, "status": "PASS", "detail": detail})
            else:
                detail = str(health.get("error") or health).split("\n")[0][:240]
                record(f"DB {server.name}", "FAIL", detail)
                rows.append({"name": server.name, "engine": server.db_type, "status": "FAIL", "detail": detail})
        except Exception as exc:
            detail = str(exc).split("\n")[0][:240]
            record(f"DB {server.name}", "FAIL", detail)
            rows.append({"name": server.name, "engine": server.db_type, "status": "FAIL", "detail": detail})
        log(f"checked {label}")

    summary = {"healthy": healthy, "total": len(servers), "databases": rows}
    (run_dir() / "health.json").write_text(json.dumps(summary, indent=2), encoding="utf-8")
    record("Database health summary", "PASS" if healthy else "FAIL", f"{healthy}/{len(servers)} reachable")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
