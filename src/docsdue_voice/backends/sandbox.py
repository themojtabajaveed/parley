"""SandboxBackend: SQLite tables seeded from YAML. Synthetic data only; nothing leaves."""

from __future__ import annotations

import sqlite3
import threading
from datetime import date
from pathlib import Path

import yaml

from docsdue_voice.backends.base import ACCOUNTANT_ONLY, ITEM_STATUSES, UnknownClient, UnknownItem

SEED_DIR = Path(__file__).parent / "seed"


def item_id_for(client_id: str, period: str, key: str) -> str:
    return f"{client_id}:{period}:{key}"


class SandboxBackend:
    def __init__(self, conn: sqlite3.Connection, seed_dir: Path = SEED_DIR) -> None:
        self.conn = conn
        self.seed_dir = seed_dir
        self._lock = threading.Lock()

    # ---- seed ----------------------------------------------------------------------
    def load_seed(self) -> dict:
        clients = yaml.safe_load((self.seed_dir / "clients.yaml").read_text("utf-8"))
        templates = {
            name: yaml.safe_load((self.seed_dir / f"{name}.yaml").read_text("utf-8"))
            for name in {c["template"] for c in clients["clients"]}
        }
        return {"clients": clients["clients"], "templates": templates}

    def seed_if_empty(self) -> None:
        if self.conn.execute("SELECT COUNT(*) FROM clients").fetchone()[0] == 0:
            self.reset()

    def reset(self) -> None:
        seed = self.load_seed()
        with self._lock:
            self.conn.execute("BEGIN")
            try:
                self.conn.execute("DELETE FROM items")
                self.conn.execute("DELETE FROM clients")
                for c in seed["clients"]:
                    tpl = seed["templates"][c["template"]]
                    self.conn.execute(
                        "INSERT INTO clients VALUES (?,?,?,?,?,?,?,?,?,?)",
                        (c["client_id"], c["name"], c["regime"], c["tax_id"], c["email"],
                         c["template"], c["period"], c["period_start"], c["period_end"],
                         tpl["notice"]),
                    )  # fmt: skip
                    statuses = c.get("statuses", {})
                    for pos, it in enumerate(tpl["items"]):
                        status = statuses.get(it["key"], "missing")
                        assert status in ITEM_STATUSES, status
                        self.conn.execute(
                            "INSERT INTO items (item_id, client_id, period, key, label, status, "
                            "updated_by, position) VALUES (?,?,?,?,?,?,?,?)",
                            (item_id_for(c["client_id"], c["period"], it["key"]), c["client_id"],
                             c["period"], it["key"], it["label"], status, "seed", pos),
                        )  # fmt: skip
                self.conn.execute("COMMIT")
            except Exception:
                self.conn.execute("ROLLBACK")
                raise

    # ---- reads ---------------------------------------------------------------------
    def list_clients(self) -> list[dict]:
        rows = self.conn.execute(
            "SELECT client_id, name, regime, period, period_start, period_end FROM clients "
            "ORDER BY rowid"  # seed order: the demo client first
        )
        return [dict(r) for r in rows]

    def get_client(self, client_id: str) -> dict:
        row = self.conn.execute(
            "SELECT * FROM clients WHERE client_id = ?", (client_id,)
        ).fetchone()
        if row is None:
            raise UnknownClient(client_id)
        return dict(row)

    def get_checklist(self, client_id: str, period: str) -> dict:
        client = self.get_client(client_id)
        if client["period"] != period:
            raise UnknownClient(f"{client_id} has no checklist for {period}")
        rows = self.conn.execute(
            "SELECT item_id, key, label, status, promised_for FROM items "
            "WHERE client_id = ? AND period = ? "
            "ORDER BY position",
            (client_id, period),
        )
        return {
            "client": client["name"],
            "client_id": client_id,
            "period": period,
            "notice": client["notice"],
            "items": [dict(r) for r in rows],
        }

    def get_item(self, item_id: str) -> dict:
        row = self.conn.execute("SELECT * FROM items WHERE item_id = ?", (item_id,)).fetchone()
        if row is None:
            raise UnknownItem(item_id)
        return dict(row)

    # ---- writes --------------------------------------------------------------------
    def set_item_status(
        self, item_id: str, status: str, actor: str, promised_for: str | None = None
    ) -> str:
        if status not in ITEM_STATUSES:
            raise ValueError(f"unknown status {status!r}")
        if status in ACCOUNTANT_ONLY and actor != "accountant":
            raise PermissionError(f"only the accountant may set {status}")
        if status == "promised_pending":
            if promised_for is None:
                raise ValueError("promised_pending needs a promised_for date")
            promised_for = date.fromisoformat(promised_for).isoformat()
        elif promised_for is not None:
            raise ValueError(f"promised_for applies only to promised_pending, not {status}")
        with self._lock:
            prev = self.get_item(item_id)["status"]
            # Any status but promised_pending clears the date: a receipt ends the promise.
            self.conn.execute(
                "UPDATE items SET status = ?, updated_by = ?, promised_for = ? WHERE item_id = ?",
                (status, actor, promised_for, item_id),
            )
            return prev


def main() -> None:
    """`make seed`: reset the sandbox DB. Needs only DB_PATH, never the API key."""
    import os

    from docsdue_voice import db

    path = os.environ.get("DB_PATH", "var/voice.db")
    SandboxBackend(db.connect(path)).reset()
    print(f"seeded {path}")


if __name__ == "__main__":
    main()
