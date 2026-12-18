"""Ledger: propose -> (read-back + yes) -> confirm -> execute; cancel; undo; expire.

Every transition writes one audit-chain row. One open proposal per session.
"""

from __future__ import annotations

import sqlite3
import threading
import time
import uuid
from collections.abc import Callable

from docsdue_voice.backends.base import DocsBackend
from docsdue_voice.ledger.audit import AuditLog
from docsdue_voice.ledger.guard import ReadbackGuard
from docsdue_voice.ledger.models import TARGET_STATUS, Action

READBACK_TEMPLATES = {
    "record_receipt": "{label}: {summary}. Marked received, CA review pending.",
    "record_client_says_none": "{label}: client says none this period ({summary}). "
    "CA review pending.",
}

READBACK_INSTRUCTION = (
    "Speak this readback aloud to the client now, word for word, then ask 'Confirm?' and "
    "wait silently for their answer. Call confirm_action only after a clear yes; if they "
    "correct anything, call cancel_action."
)

PROPOSABLE_FROM = {"missing"}


class LedgerError(Exception):
    pass


class Ledger:
    def __init__(
        self,
        conn: sqlite3.Connection,
        backend: DocsBackend,
        audit: AuditLog,
        *,
        ttl_s: float,
        undo_window_s: float,
        clock: Callable[[], float] = time.time,
    ) -> None:
        self.conn = conn
        self.backend = backend
        self.audit = audit
        self.ttl_s = ttl_s
        self.undo_window_s = undo_window_s
        self.clock = clock
        self._lock = threading.Lock()

    # ---- persistence -------------------------------------------------------------
    def get(self, action_id: str) -> Action | None:
        row = self.conn.execute("SELECT * FROM actions WHERE id = ?", (action_id,)).fetchone()
        return Action(**dict(row)) if row else None

    def list(self, session_id: str) -> list[Action]:
        rows = self.conn.execute(
            "SELECT * FROM actions WHERE session_id = ? ORDER BY seq", (session_id,)
        )
        return [Action(**dict(r)) for r in rows]

    def head(self, session_id: str) -> list[dict]:
        return [a.head() for a in self.list(session_id)[-3:]]

    def _save(self, a: Action) -> None:
        self.conn.execute(
            "INSERT OR REPLACE INTO actions (id, session_id, kind, item_id, summary, readback, "
            "status, proposed_at, executed_at, prev_item_status, actor, reason, seq) "
            "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (a.id, a.session_id, a.kind, a.item_id, a.summary, a.readback, a.status,
             a.proposed_at, a.executed_at, a.prev_item_status, a.actor, a.reason, a.seq),
        )  # fmt: skip

    def _transition(self, a: Action, status: str, actor: str, event: str, **extra) -> dict:
        a.status = status  # type: ignore[assignment]
        a.actor = actor
        for k, v in extra.items():
            setattr(a, k, v)
        self._save(a)
        row = self.audit.append(
            a.session_id, actor, event, a.id,
            {"status": status, "kind": a.kind, "item_id": a.item_id, "reason": a.reason,
             "prev_item_status": a.prev_item_status},
        )  # fmt: skip
        return row

    # ---- operations ----------------------------------------------------------------
    def propose(
        self, session_id: str, kind: str, item_id: str, label: str, summary: str, actor: str
    ) -> tuple[Action, dict, list[tuple[Action, dict]]]:
        """Create a PROPOSED action. Returns (action, audit_row, [(superseded, audit_row)])."""
        if kind not in TARGET_STATUS:
            raise LedgerError(f"unknown kind {kind!r}")
        current = self.backend.get_item(item_id)["status"]
        if current not in PROPOSABLE_FROM:
            raise LedgerError(f"item is already {current}")
        with self._lock:
            superseded = []
            for open_a in self.list(session_id):
                if open_a.status == "PROPOSED":
                    row = self._transition(
                        open_a, "CANCELLED", actor, "superseded", reason="superseded"
                    )
                    superseded.append((open_a, row))
            seq = (self.conn.execute(
                "SELECT COALESCE(MAX(seq), 0) FROM actions").fetchone()[0]) + 1  # fmt: skip
            a = Action(
                id=f"act_{uuid.uuid4().hex[:10]}",
                session_id=session_id,
                kind=kind,  # type: ignore[arg-type]
                item_id=item_id,
                summary=summary,
                readback=READBACK_TEMPLATES[kind].format(label=label, summary=summary),
                status="PROPOSED",
                proposed_at=self.clock(),
                actor=actor,
                seq=seq,
            )
            self._save(a)
            row = self.audit.append(
                session_id, actor, "proposed", a.id,
                {"status": "PROPOSED", "kind": kind, "item_id": item_id, "summary": summary},
            )  # fmt: skip
            return a, row, superseded

    def _owned(self, session_id: str, action_id: str) -> Action | None:
        a = self.get(action_id)
        return a if a and a.session_id == session_id else None

    async def confirm(
        self, session_id: str, action_id: str, guard: ReadbackGuard, actor: str
    ) -> tuple[dict, Action | None, dict | None]:
        """Returns (result, action, audit_row-or-None)."""
        a = self._owned(session_id, action_id)
        if a is None:
            return {"status": "rejected", "reason": "unknown action_id"}, None, None
        if a.status == "EXECUTED":
            return {"status": "already_executed"}, a, None
        if a.status != "PROPOSED":
            return {"status": "rejected", "reason": f"action is {a.status}"}, a, None
        now = self.clock()
        if now - a.proposed_at > self.ttl_s:
            row = self._transition(a, "EXPIRED", "system", "expired", reason="ttl")
            return {"status": "rejected", "reason": "expired; propose again"}, a, row

        verdict = await guard.check(a, now)
        a = self.get(action_id)  # re-read: may have been cancelled during the grace wait
        if a is None or a.status != "PROPOSED":
            status = a.status if a else "missing"
            return {"status": "rejected", "reason": f"action is {status}"}, a, None
        if not verdict.ok:
            return (
                {"status": "needs_confirmation", "readback": a.readback, "reason": verdict.reason,
                 "overlap": verdict.overlap},
                a,
                None,
            )  # fmt: skip
        with self._lock:
            prev = self.backend.set_item_status(a.item_id, TARGET_STATUS[a.kind], actor)
            row = self._transition(
                a, "EXECUTED", actor, "executed", executed_at=self.clock(), prev_item_status=prev
            )
        return {"status": "executed", "overlap": verdict.overlap}, a, row

    def cancel(
        self, session_id: str, action_id: str, reason: str, actor: str
    ) -> tuple[dict, Action | None, dict | None]:
        a = self._owned(session_id, action_id)
        if a is None:
            return {"status": "rejected", "reason": "unknown action_id"}, None, None
        if a.status == "CANCELLED":
            return {"status": "cancelled"}, a, None
        if a.status != "PROPOSED":
            return {"status": "rejected", "reason": f"action is {a.status}; use undo"}, a, None
        row = self._transition(a, "CANCELLED", actor, "cancelled", reason=reason[:200])
        return {"status": "cancelled"}, a, row

    def undo(
        self, session_id: str, action_id: str, actor: str
    ) -> tuple[dict, Action | None, dict | None]:
        a = self._owned(session_id, action_id)
        if a is None:
            return {"status": "refused", "reason": "unknown action_id"}, None, None
        if a.status != "EXECUTED":
            return {"status": "refused", "reason": f"action is {a.status}"}, a, None
        if a.executed_at is None or self.clock() - a.executed_at > self.undo_window_s:
            return {"status": "refused", "reason": "undo window has passed"}, a, None
        with self._lock:
            self.backend.set_item_status(a.item_id, a.prev_item_status or "missing", actor)
            row = self._transition(a, "UNDONE", actor, "undone")
        return {"status": "undone"}, a, row
