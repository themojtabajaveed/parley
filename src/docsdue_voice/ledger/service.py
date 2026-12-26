"""Ledger: propose -> (read-back + yes) -> confirm -> execute; cancel; undo; expire.

Every transition writes one audit-chain row. One open proposal per session.
"""

from __future__ import annotations

import re
import sqlite3
import threading
import time
import uuid
from collections.abc import Callable
from datetime import date

from docsdue_voice.backends.base import DocsBackend
from docsdue_voice.ledger.audit import AuditLog
from docsdue_voice.ledger.guard import ReadbackGuard
from docsdue_voice.ledger.models import TARGET_STATUS, Action

# Spoken to the client, so plain conversational English built only from the item's label,
# the client's own words for when (client_said) and, for a promise, the date. Never the
# model's summary (that stays in the audit row), never a status, id or field name.
# The client's words come first, so a misheard "today" is caught before the date is read.
ECHO_TEMPLATES = {
    "record_promise": "Just to confirm: you'll send {thing} {said}, so by {when}. Is that right?",
    "record_client_no_update": "Just to confirm: {said}, so you don't have an update on {thing} "
    "yet. Is that right?",
}
# Without client_said (the router requires it for a promise; these are the fallback).
READBACK_TEMPLATES = {
    "record_promise": "Just to confirm: you'll send {thing} by {when}. Is that right?",
    "record_receipt": "Just to confirm: {thing} {be} with us now, and I've noted {it} for the "
    "accountant to review. Is that right?",
    "record_client_says_none": "Just to confirm: you're telling me {thing} {do} apply this "
    "period. Is that right?",
    "record_client_no_update": "Just to confirm: you don't have an update on {thing} yet. "
    "Is that right?",
}
CLIENT_SAID_MAX = 40
_BARE_WEEKDAY = re.compile(
    r"(?:is )?(Monday|Tuesday|Wednesday|Thursday|Friday|Saturday|Sunday)", re.IGNORECASE
)

# Returned when the same proposal has been repeated past the limit: the model is not
# reading the softer instruction, so the next turn is one closed question and nothing else.
CLOSED_QUESTION_INSTRUCTION = (
    "Do not read the proposal back again. Ask one closed question that the client can answer "
    "yes or no, in a few words, then wait. If the answer is not a clear yes, cancel the "
    "proposal and tell the client the accountant will follow up."
)

# Returned when the same proposal is repeated: the readback has already been said.
ASK_FOR_YES_INSTRUCTION = (
    "This proposal is already open and the readback has been said. Do not say it again. "
    "Ask the client once, in a few words, whether it is right, then wait for their answer."
)

READBACK_INSTRUCTION = (
    "Say this readback sentence to the client now, exactly as written; it already asks "
    "whether it is right. Say nothing else from this result: no ids, field names or "
    "statuses. Then wait silently for their answer. Call confirm_action only after a clear "
    "yes in their next turn; if they correct anything, call cancel_action."
)

# Returned with an executed confirm_action, so the model's thank-you matches what happened.
EXECUTED_INSTRUCTION = {
    "record_promise": "Noted as a promise only: nothing has arrived yet. Thank the client in a "
    "few words and never say it was received.",
    "record_receipt": "Noted as received, for the accountant to review. Thank the client in a "
    "few words.",
    "record_client_says_none": "Noted as not applying this period, for the accountant to "
    "review. Thank the client in a few words.",
    "record_client_no_update": "Noted that there is no update yet; it is still outstanding. "
    "Thank the client in a few words and never say it was received or does not apply.",
}

# Outstanding items: a promised item, or one with no update yet, can still be recorded later.
PROPOSABLE_FROM = {"missing", "promised_pending", "client_no_update_pending_review"}


def spoken_label(label: str) -> str:
    """'Business bank statement' -> 'the business bank statement'; acronyms keep case."""
    words = [w if w.isupper() and len(w) > 1 else w.lower() for w in label.split()]
    return "the " + " ".join(words)


def is_plural(label: str) -> bool:
    last = label.split()[-1].lower() if label.split() else ""
    return last.endswith("s") and not last.endswith("ss")


def spoken_date(iso: str, today: date) -> str:
    """'2026-12-18' -> 'Friday 18 December'; the year is said only when it is not this one."""
    d = date.fromisoformat(iso)
    out = f"{d:%A} {d.day} {d:%B}"
    return out if d.year == today.year else f"{out} {d.year}"


def clean_client_said(text: str | None) -> str | None:
    """The client's words as spoken back: one line, no trailing punctuation; None if empty."""
    if text is None:
        return None
    text = " ".join(text.split()).strip(" .,;:!?")
    if not text:
        return None
    if len(text) > CLIENT_SAID_MAX:
        raise ValueError(f"client_said is longer than {CLIENT_SAID_MAX} characters")
    if any(c in text for c in "_:{}[]<>"):
        raise ValueError("client_said must be the client's own words, not an id or a field")
    return text


def readback(
    kind: str, label: str, promised_for: str | None, today: date, client_said: str | None = None
) -> str:
    plural = is_plural(label)
    said = clean_client_said(client_said)
    if kind == "record_promise" and said and (weekday := _BARE_WEEKDAY.fullmatch(said)):
        said = f"on {weekday[1].capitalize()}"
    template = ECHO_TEMPLATES.get(kind) if said else None
    return (template or READBACK_TEMPLATES[kind]).format(
        said=said or "",
        thing=spoken_label(label),
        be="are" if plural else "is",
        it="them" if plural else "it",
        do="don't" if plural else "doesn't",
        when=spoken_date(promised_for, today) if promised_for else "",
    )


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
            "status, proposed_at, executed_at, prev_item_status, actor, reason, seq, "
            "promised_for, prev_promised_for, client_said) "
            "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (a.id, a.session_id, a.kind, a.item_id, a.summary, a.readback, a.status,
             a.proposed_at, a.executed_at, a.prev_item_status, a.actor, a.reason, a.seq,
             a.promised_for, a.prev_promised_for, a.client_said),
        )  # fmt: skip

    def _transition(self, a: Action, status: str, actor: str, event: str, **extra) -> dict:
        a.status = status  # type: ignore[assignment]
        a.actor = actor
        for k, v in extra.items():
            setattr(a, k, v)
        self._save(a)
        payload = {"status": status, "kind": a.kind, "item_id": a.item_id, "reason": a.reason,
                   "prev_item_status": a.prev_item_status}  # fmt: skip
        if a.promised_for is not None:
            payload["promised_for"] = a.promised_for
        if a.client_said is not None:
            payload["client_said"] = a.client_said
        row = self.audit.append(a.session_id, actor, event, a.id, payload)
        return row

    # ---- operations ----------------------------------------------------------------
    def propose(
        self,
        session_id: str,
        kind: str,
        item_id: str,
        label: str,
        summary: str,
        actor: str,
        promised_for: str | None = None,
        client_said: str | None = None,
    ) -> tuple[Action, dict, list[tuple[Action, dict]]]:
        """Create a PROPOSED action. Returns (action, audit_row, [(superseded, audit_row)]).

        summary is for the audit record only; it is never part of the spoken readback.
        """
        if kind not in TARGET_STATUS:
            raise LedgerError(f"unknown kind {kind!r}")
        if (kind == "record_promise") != (promised_for is not None):
            raise LedgerError("promised_for is required with record_promise and only with it")
        if promised_for is not None:
            try:
                promised_for = date.fromisoformat(promised_for).isoformat()
            except ValueError:
                raise LedgerError("promised_for must be a date as yyyy-mm-dd") from None
        try:
            client_said = clean_client_said(client_said)
        except ValueError as e:
            raise LedgerError(str(e)) from None
        current = self.backend.get_item(item_id)["status"]
        if current not in PROPOSABLE_FROM:
            raise LedgerError(f"item is already {current}")
        with self._lock:
            superseded = []
            for open_a in self.list(session_id):
                if (
                    open_a.status == "PROPOSED"
                    and open_a.item_id == item_id
                    and open_a.kind == kind
                    and open_a.promised_for == promised_for
                ):
                    # The same proposal again: keep the open one. A new action would
                    # restart the confirm window and throw away a yes that arrived just
                    # before the model repeated itself. Matched on item, kind and date
                    # only, so reworded client_said does not fork the proposal.
                    if self.clock() - open_a.proposed_at > self.ttl_s:
                        # Never hand back a proposal that would fail at confirm.
                        row = self._transition(
                            open_a, "EXPIRED", "system", "expired", reason="ttl"
                        )
                        superseded.append((open_a, row))
                        continue
                    return open_a, None, []
                if open_a.status == "PROPOSED":
                    if open_a.item_id != item_id:
                        # A live call showed the model proposing the next item while the
                        # client's yes to the open one was still unanswered: the open
                        # proposal was cancelled, the yes was lost, and the call looped
                        # until it timed out. Confirm or cancel first.
                        raise LedgerError(
                            "an open proposal must be confirmed or cancelled before "
                            "proposing another item"
                        )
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
                readback=readback(
                    kind, label, promised_for, date.fromtimestamp(self.clock()), client_said
                ),
                promised_for=promised_for,
                client_said=client_said,
                status="PROPOSED",
                proposed_at=self.clock(),
                actor=actor,
                seq=seq,
            )
            self._save(a)
            row = self.audit.append(
                session_id, actor, "proposed", a.id,
                {"status": "PROPOSED", "kind": kind, "item_id": item_id, "summary": summary}
                | ({"promised_for": promised_for} if promised_for else {})
                | ({"client_said": client_said} if client_said else {}),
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
            prev_promise = self.backend.get_item(a.item_id).get("promised_for")
            prev = self.backend.set_item_status(
                a.item_id, TARGET_STATUS[a.kind], actor, promised_for=a.promised_for
            )
            row = self._transition(
                a, "EXECUTED", actor, "executed", executed_at=self.clock(), prev_item_status=prev,
                prev_promised_for=prev_promise,
            )  # fmt: skip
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
            restore = a.prev_item_status or "missing"
            self.backend.set_item_status(
                a.item_id, restore, actor,
                promised_for=a.prev_promised_for if restore == "promised_pending" else None,
            )  # fmt: skip
            row = self._transition(a, "UNDONE", actor, "undone")
        return {"status": "undone"}, a, row
