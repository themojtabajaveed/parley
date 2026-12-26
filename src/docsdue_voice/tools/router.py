"""ToolRouter: validates args, binds identity from the WS handshake, times calls, emits events.

The model never supplies client_id or period (PLAN A4). It sees short item keys such as
"bank_statement_business"; the router maps them to this session's items only.
"""

from __future__ import annotations

import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import date
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationError, model_validator

from docsdue_voice.backends.base import DocsBackend, UnknownItem
from docsdue_voice.backends.sandbox import item_id_for
from docsdue_voice.ledger.guard import ReadbackGuard
from docsdue_voice.ledger.models import Action
from docsdue_voice.ledger.service import (
    ASK_FOR_YES_INSTRUCTION,
    CLOSED_QUESTION_INSTRUCTION,
    EXECUTED_INSTRUCTION,
    READBACK_INSTRUCTION,
    Ledger,
    LedgerError,
)
from docsdue_voice.metrics import SessionMetrics

Emit = Callable[..., Awaitable[None]]
ACTOR = "voice"


@dataclass(frozen=True)
class SessionContext:
    session_id: str
    client_id: str
    period: str
    client_name: str


class _Args(BaseModel):
    model_config = ConfigDict(extra="forbid")


class NoArgs(_Args):
    pass


class ProposeArgs(_Args):
    kind: Literal[
        "record_receipt", "record_promise", "record_client_says_none", "record_client_no_update"
    ]
    item_id: str = Field(min_length=1, max_length=120)
    summary: str = Field(min_length=1, max_length=120)
    promised_for: date | None = None  # ISO yyyy-mm-dd; record_promise only
    client_said: str | None = Field(default=None, max_length=40)  # their words: "today"

    @model_validator(mode="after")
    def _promise_has_date(self) -> ProposeArgs:
        if self.kind == "record_promise" and self.promised_for is None:
            raise ValueError("record_promise needs promised_for")
        if self.kind == "record_promise" and not (self.client_said or "").strip():
            raise ValueError("record_promise needs client_said: the client's own words for when")
        if self.kind != "record_promise" and self.promised_for is not None:
            raise ValueError("promised_for is only for record_promise")
        return self


# How many times the same proposal may come back before the model is forced to ask one
# closed question instead of reading it back again.
REPEAT_LIMIT = 2


class ActionArgs(_Args):
    action_id: str = Field(min_length=1, max_length=64)


class CancelArgs(ActionArgs):
    reason: str = Field(min_length=1, max_length=200)


async def _no_emit(*_a, **_k) -> None:
    return None


def item_key(item_id: str) -> str:
    return item_id.rsplit(":", 1)[-1]


class ToolRouter:
    def __init__(
        self,
        ctx: SessionContext,
        backend: DocsBackend,
        ledger: Ledger,
        guard: ReadbackGuard,
        metrics: SessionMetrics,
        emit: Emit | None = None,
        timer: Callable[[], float] = time.perf_counter,
        today: Callable[[], date] = date.today,
    ) -> None:
        self.ctx = ctx
        self.backend = backend
        self.ledger = ledger
        self.guard = guard
        self.metrics = metrics
        self.emit = emit or _no_emit
        self.timer = timer
        self.today = today
        # Consecutive repeats of the same proposal in this session, by item_id.
        self._proposal_streak: dict[str, int] = {}
        self._handlers = {
            "get_checklist": (NoArgs, self._get_checklist),
            "propose_action": (ProposeArgs, self._propose),
            "confirm_action": (ActionArgs, self._confirm),
            "cancel_action": (CancelArgs, self._cancel),
            "undo_action": (ActionArgs, self._undo),
        }

    async def dispatch(
        self, name: str, args: dict | None, call_id: str | None, *, source: str | None = None
    ) -> dict:
        """Run one tool. `source` marks a call the server made itself, such as a prefetch."""
        t0 = self.timer()
        extra = {"source": source} if source else {}
        await self.emit("tool", phase="start", name=name, call_id=call_id, args=args or {}, **extra)
        try:
            if name not in self._handlers:
                result = {"status": "error", "reason": f"unknown tool {name}"}
            else:
                model, handler = self._handlers[name]
                result = await handler(model.model_validate(args or {}))
        except ValidationError as e:
            fields = ", ".join(".".join(map(str, err["loc"])) or "args" for err in e.errors())
            hints = "; ".join(
                err["msg"].removeprefix("Value error, ") for err in e.errors() if not err["loc"]
            )
            result = {"status": "error", "reason": f"bad arguments: {fields}"
                      + (f" ({hints})" if hints else "")}  # fmt: skip
        except Exception as e:  # a tool failure must never take the call down
            result = {"status": "error", "reason": f"{type(e).__name__}: {e}"}
        ms = round((self.timer() - t0) * 1000, 1)
        self.metrics.record_tool(name, ms)
        await self.emit(
            "tool", phase="end", name=name, call_id=call_id, result=result, ms=ms, **extra
        )
        return result

    # ---- helpers ---------------------------------------------------------------------
    def _resolve(self, item: str) -> str:
        prefix = item_id_for(self.ctx.client_id, self.ctx.period, "")
        full = item if item.startswith(prefix) else prefix + item
        self.backend.get_item(full)  # raises UnknownItem for other clients' or bad ids
        return full

    def _head(self) -> list[dict]:
        return [
            {**h, "item_id": item_key(h["item_id"])} for h in self.ledger.head(self.ctx.session_id)
        ]

    def _open_proposal(self) -> dict:
        """The proposal still waiting for a yes, so a refused call can name what to settle."""
        for a in self.ledger.list(self.ctx.session_id):
            if a.status == "PROPOSED":
                return {"open_proposal": {"action_id": a.id, "readback": a.readback}}
        return {}

    async def _emit_action(self, a: Action | None, row: dict | None) -> None:
        if a is None or row is None:
            return
        self.metrics.actions_by_status[a.status] += 1
        view = a.model_dump()
        view["item_id"] = item_key(a.item_id)
        view["hash"] = row["hash"]
        await self.emit("ledger", action=view)

    # ---- handlers --------------------------------------------------------------------
    async def _get_checklist(self, _args: NoArgs) -> dict:
        cl = self.backend.get_checklist(self.ctx.client_id, self.ctx.period)
        # promised_pending is outstanding: a promise is never shown as received.
        items = [
            {"item_id": i["key"], "label": i["label"], "status": i["status"],
             "promised_for": i.get("promised_for")}
            for i in cl["items"]
        ]  # fmt: skip
        await self.emit("checklist", items=items)
        return {
            "client": cl["client"],
            "period": cl["period"],
            "items": items,
            "ledger_head": self._head(),
        }

    async def _propose(self, args: ProposeArgs) -> dict:
        try:
            full = self._resolve(args.item_id)
        except UnknownItem:
            return {"status": "error", "reason": "unknown item_id; call get_checklist"}
        label = self.backend.get_item(full)["label"]
        promised_for = args.promised_for.isoformat() if args.promised_for else None
        if args.promised_for is not None and args.promised_for < self.today():
            return {"status": "error", "reason": "promised_for is in the past; ask the client "
                    f"for the date (today is {self.today().isoformat()})"}  # fmt: skip
        try:
            a, row, superseded = self.ledger.propose(
                self.ctx.session_id, args.kind, full, label, args.summary, ACTOR,
                promised_for=promised_for, client_said=args.client_said,
            )  # fmt: skip
        except LedgerError as e:
            return {
                "status": "error",
                "reason": str(e),
                "ledger_head": self._head(),
                **self._open_proposal(),
            }
        for old, old_row in superseded:
            await self._emit_action(old, old_row)
        if row is not None:
            await self._emit_action(a, row)
            # The client renders the pending card on this event; its emit time is the
            # "card shown" time the guard uses (PLAN A7).
            self.guard.mark_card_shown(a.id)
        if row is None:
            # The proposal is already open: do not read it back again. The repeat is
            # counted per item and in the session metrics, and past the limit the model is
            # told to ask one closed question instead, so a loop leaves a trace and a way out.
            streak = self._proposal_streak.get(full, 0) + 1
            self._proposal_streak[full] = streak
            self.metrics.proposal_repeats += 1
            self.metrics.proposal_repeat_max = max(self.metrics.proposal_repeat_max, streak)
            instruction = (
                CLOSED_QUESTION_INSTRUCTION if streak >= REPEAT_LIMIT else ASK_FOR_YES_INSTRUCTION
            )
            return {
                "action_id": a.id,
                "instruction": instruction,
                "already_open": True,
                "repeat_streak": streak,
            }
        self._proposal_streak.pop(full, 0)
        return {
            "action_id": a.id,
            "readback": a.readback,
            "instruction": READBACK_INSTRUCTION,
        }

    async def _confirm(self, args: ActionArgs) -> dict:
        result, a, row = await self.ledger.confirm(
            self.ctx.session_id, args.action_id, self.guard, ACTOR
        )
        if result.get("overlap") is not None:
            self.metrics.readback_overlap.append(result["overlap"])
        await self._emit_action(a, row)
        result = {k: v for k, v in result.items() if k != "overlap"}
        if result["status"] == "executed" and a is not None:
            result["instruction"] = EXECUTED_INSTRUCTION[a.kind]
        return {**result, "ledger_head": self._head()}

    async def _cancel(self, args: CancelArgs) -> dict:
        result, a, row = self.ledger.cancel(self.ctx.session_id, args.action_id, args.reason, ACTOR)
        await self._emit_action(a, row)
        return {**result, "ledger_head": self._head()}

    async def _undo(self, args: ActionArgs) -> dict:
        result, a, row = self.ledger.undo(self.ctx.session_id, args.action_id, ACTOR)
        await self._emit_action(a, row)
        return {**result, "ledger_head": self._head()}
