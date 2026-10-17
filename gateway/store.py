"""The request log: one SQLite row per tool request, and the aggregates /v1/status shows."""

import sqlite3
import threading
from pathlib import Path

SCHEMA = """
create table if not exists requests (
    id            text primary key,   -- the request_id in the response's info block
    time          text not null,      -- ISO 8601, UTC
    tool          text not null,
    environment   text,
    identity      text not null,      -- key:<id>, user:<id>, admin or anon:<ip>
    status        text not null,      -- ok, user_error, internal_error or error
    error_type    text,               -- LeanTimeout, LeanResourceExceeded or null
    okay          integer,            -- the response's okay field, when it has one
    queue_ms      integer not null,
    exec_ms       integer not null,
    total_ms      integer not null,
    content_bytes integer not null    -- size of the request body
);
create index if not exists requests_time on requests (time);
create index if not exists requests_tool on requests (tool, status);
"""

FATAL_KEYS = ("user_error", "internal_error", "error")


def status_of(result: dict) -> str:
    """ok, or the name of the fatal envelope key the worker's result carries."""
    return next((key for key in FATAL_KEYS if key in result), "ok")


class Store:
    def __init__(self, data_dir: Path):
        data_dir.mkdir(parents=True, exist_ok=True)
        self.lock = threading.Lock()
        self.db = sqlite3.connect(data_dir / "requests.sqlite", check_same_thread=False)
        self.db.execute("pragma journal_mode=wal")
        self.db.executescript(SCHEMA)

    def record(self, **row) -> None:
        columns = ", ".join(row)
        placeholders = ", ".join("?" for _ in row)
        with self.lock:
            self.db.execute(f"insert into requests ({columns}) values ({placeholders})", list(row.values()))
            self.db.commit()

    def stats(self) -> dict:
        """Request counts overall and per tool; verify_proof also gets proof outcome counts."""
        with self.lock:
            rows = self.db.execute(
                "select tool, status, okay, count(*) from requests group by tool, status, okay").fetchall()
        by_tool: dict[str, dict] = {}
        for tool, status, okay, count in rows:
            entry = by_tool.setdefault(tool, {"total_requests": 0, "successful_requests": 0, "failed_requests": 0})
            if tool == "verify_proof":
                entry.setdefault("okay_proof_count", 0)
                entry.setdefault("verification_error_count", 0)
            entry["total_requests"] += count
            if status == "ok":
                entry["successful_requests"] += count
                if tool == "verify_proof" and okay is not None:
                    entry["okay_proof_count" if okay else "verification_error_count"] += count
            else:
                entry["failed_requests"] += count
        return {
            "total_requests": sum(e["total_requests"] for e in by_tool.values()),
            "successful_requests": sum(e["successful_requests"] for e in by_tool.values()),
            "failed_requests": sum(e["failed_requests"] for e in by_tool.values()),
            "by_tool": by_tool,
        }

    def close(self) -> None:
        with self.lock:
            self.db.close()
