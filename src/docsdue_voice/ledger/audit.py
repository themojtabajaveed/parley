"""Append-only audit chain: hash = sha256(prev_hash + canonical_json(row without hash))."""

from __future__ import annotations

import hashlib
import json
import sqlite3
import threading
import time
from collections.abc import Callable
from datetime import UTC, datetime

GENESIS = "0" * 64
COLUMNS = ("seq", "ts", "session_id", "actor", "event", "action_id", "payload_json", "prev_hash")


def canonical_json(obj) -> str:
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


def row_hash(row: dict) -> str:
    body = {k: row[k] for k in COLUMNS}
    return hashlib.sha256((row["prev_hash"] + canonical_json(body)).encode("utf-8")).hexdigest()


class AuditLog:
    def __init__(self, conn: sqlite3.Connection, clock: Callable[[], float] = time.time) -> None:
        self.conn = conn
        self.clock = clock
        self._lock = threading.Lock()

    def append(
        self, session_id: str, actor: str, event: str, action_id: str | None, payload: dict
    ) -> dict:
        with self._lock:
            last = self.conn.execute(
                "SELECT seq, hash FROM audit ORDER BY seq DESC LIMIT 1"
            ).fetchone()
            row = {
                "seq": (last["seq"] + 1) if last else 1,
                "ts": datetime.fromtimestamp(self.clock(), UTC).isoformat(timespec="milliseconds"),
                "session_id": session_id,
                "actor": actor,
                "event": event,
                "action_id": action_id,
                "payload_json": canonical_json(payload),
                "prev_hash": last["hash"] if last else GENESIS,
            }
            row["hash"] = row_hash(row)
            self.conn.execute(
                f"INSERT INTO audit ({', '.join(COLUMNS)}, hash) VALUES "
                f"({', '.join('?' * (len(COLUMNS) + 1))})",
                [row[k] for k in COLUMNS] + [row["hash"]],
            )
            return row

    def verify(self) -> dict:
        prev = GENESIS
        n = 0
        for r in self.conn.execute("SELECT * FROM audit ORDER BY seq"):
            row = dict(r)
            n += 1
            if row["prev_hash"] != prev or row_hash(row) != row["hash"]:
                return {"ok": False, "length": n, "first_bad_seq": row["seq"]}
            prev = row["hash"]
        return {"ok": True, "length": n, "first_bad_seq": None}
