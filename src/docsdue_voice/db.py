"""SQLite connection and schema (WAL). One file: var/voice.db."""

from __future__ import annotations

import sqlite3
from pathlib import Path

SCHEMA = """
CREATE TABLE IF NOT EXISTS clients (
    client_id TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    regime TEXT NOT NULL,
    tax_id TEXT NOT NULL,
    email TEXT NOT NULL,
    template TEXT NOT NULL,
    period TEXT NOT NULL,
    period_start TEXT NOT NULL,
    period_end TEXT NOT NULL,
    notice TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS items (
    item_id TEXT PRIMARY KEY,
    client_id TEXT NOT NULL REFERENCES clients(client_id),
    period TEXT NOT NULL,
    key TEXT NOT NULL,
    label TEXT NOT NULL,
    status TEXT NOT NULL,
    updated_by TEXT NOT NULL,
    position INTEGER NOT NULL,
    promised_for TEXT
);
CREATE TABLE IF NOT EXISTS actions (
    id TEXT PRIMARY KEY,
    session_id TEXT NOT NULL,
    kind TEXT NOT NULL,
    item_id TEXT NOT NULL,
    summary TEXT NOT NULL,
    readback TEXT NOT NULL,
    status TEXT NOT NULL,
    proposed_at REAL NOT NULL,
    executed_at REAL,
    prev_item_status TEXT,
    actor TEXT NOT NULL,
    reason TEXT,
    seq INTEGER NOT NULL,
    promised_for TEXT,
    prev_promised_for TEXT,
    client_said TEXT
);
CREATE INDEX IF NOT EXISTS actions_session ON actions(session_id, seq);
CREATE TABLE IF NOT EXISTS audit (
    seq INTEGER PRIMARY KEY,
    ts TEXT NOT NULL,
    session_id TEXT NOT NULL,
    actor TEXT NOT NULL,
    event TEXT NOT NULL,
    action_id TEXT,
    payload_json TEXT NOT NULL,
    prev_hash TEXT NOT NULL,
    hash TEXT NOT NULL
);
"""

# Columns added after the first release: (table, column, type). An existing DB gets them
# by ALTER TABLE; CREATE TABLE above already has them for a new one.
ADDED_COLUMNS = (
    ("items", "promised_for", "TEXT"),
    ("actions", "promised_for", "TEXT"),
    ("actions", "prev_promised_for", "TEXT"),
    ("actions", "client_said", "TEXT"),
)


def migrate(conn: sqlite3.Connection) -> None:
    for table, column, kind in ADDED_COLUMNS:
        have = {r[1] for r in conn.execute(f"PRAGMA table_info({table})")}
        if column not in have:
            conn.execute(f"ALTER TABLE {table} ADD COLUMN {column} {kind}")


def connect(path: str | Path) -> sqlite3.Connection:
    path = str(path)
    if path != ":memory:":
        Path(path).parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(path, check_same_thread=False, isolation_level=None)
    conn.row_factory = sqlite3.Row
    if path != ":memory:":
        conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA foreign_keys=ON")
    conn.executescript(SCHEMA)
    migrate(conn)
    return conn
