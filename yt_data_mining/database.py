"""Plugin-owned rebuildable cache, with atomic replacement of complete exports."""

from __future__ import annotations

import json
import sqlite3
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Iterator

SCHEMA_VERSION = 1


@contextmanager
def connection(path: Path) -> Iterator[sqlite3.Connection]:
    conn = sqlite3.connect(path, timeout=30)
    conn.row_factory = sqlite3.Row
    try:
        with conn:
            yield conn
    finally:
        conn.close()


def initialize(path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with connection(path) as conn:
        version = conn.execute("PRAGMA user_version").fetchone()[0]
        if version > SCHEMA_VERSION:
            raise ValueError("This cache requires a newer YTDM version")
        if version == 0:
            conn.executescript("""BEGIN;
                CREATE TABLE IF NOT EXISTS cache_meta(key TEXT PRIMARY KEY, value TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS events(event_id TEXT PRIMARY KEY, data TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS first_watches(fact_id TEXT PRIMARY KEY, data TEXT NOT NULL);
                PRAGMA user_version=1; COMMIT;""")


def metadata(path: Path) -> dict[str, Any]:
    with connection(path) as conn:
        return {row["key"]: json.loads(row["value"]) for row in conn.execute("SELECT * FROM cache_meta")}


def write_metadata(conn: sqlite3.Connection, values: dict[str, Any]) -> None:
    conn.executemany("INSERT INTO cache_meta VALUES (?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                     ((key, json.dumps(value, ensure_ascii=False)) for key, value in values.items()))


def read_cache(path: Path) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    with connection(path) as conn:
        conn.execute("BEGIN")
        events = [json.loads(row[0]) for row in conn.execute("SELECT data FROM events ORDER BY event_id")]
        first = [json.loads(row[0]) for row in conn.execute("SELECT data FROM first_watches ORDER BY fact_id")]
    return events, first


def replace_cache(path: Path, events: list[dict[str, Any]], first: list[dict[str, Any]], meta: dict[str, Any]) -> None:
    with connection(path) as conn:
        conn.execute("DELETE FROM events")
        conn.execute("DELETE FROM first_watches")
        conn.executemany("INSERT INTO events VALUES (?,?)",
                         ((row["event_id"], json.dumps(row, ensure_ascii=False)) for row in events))
        conn.executemany("INSERT INTO first_watches VALUES (?,?)",
                         ((row["fact_id"], json.dumps(row, ensure_ascii=False)) for row in first))
        write_metadata(conn, meta)
