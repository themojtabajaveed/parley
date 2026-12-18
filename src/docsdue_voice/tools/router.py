"""ToolRouter: validates args, binds identity from the WS handshake, times calls, emits events.

The model never supplies client_id or period (PLAN A4). It sees short item keys such as
"bank_statement_business"; the router maps them to this session's items only.
"""

from __future__ import annotations

import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationError

from docsdue_voice.backends.base import DocsBackend, UnknownItem
from docsdue_voice.backends.sandbox import item_id_for
from docsdue_voice.ledger.guard import ReadbackGuard
from docsdue_voice.ledger.models import Action
from docsdue_voice.ledger.service import READBACK_INSTRUCTION, Ledger, LedgerError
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
    kind: Literal["record_receipt", "record_client_says_none"]
    item_id: str = Field(min_length=1, max_length=120)
    summary: str = Field(min_length=1, max_length=120)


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
    ) -> None:
        self.ctx = ctx
        self.backend = backend
        self.ledger = ledger
        self.guard = guard
        self.metrics = metrics
        self.emit = emit or _no_emit
        self.timer = timer
        self._handlers = {
            "get_checklist": (NoArgs, self._get_checklist),
            "propose_action": (ProposeArgs, self._propose),
            "confirm_action": (ActionArgs, self._confirm),
            "cancel_action": (CancelArgs, self._cancel),
            "undo_action": (ActionArgs, self._undo),
        }

    async def dispatch(self, name: str, args: dict | None, call_id: str | None) -> dict:
        t0 = self.timer()
        await self.emit("tool", phase="start", name=name, call_id=call_id, args=args or {})
        try:
            if name not in self._handlers:
                result = {"status": "error", "reason": f"unknown tool {name}"}
            else:
                model, handler = self._handlers[name]
                result = await handler(model.model_validate(args or {}))
        except ValidationError as e:
            fields = ", ".join(".".join(map(str, err["loc"])) or "args" for err in e.errors())
            result = {"status": "error", "reason": f"bad arguments: {fields}"}
        except Exception as e:  # a tool failure must never take the call down
            result = {"status": "error", "reason": f"{type(e).__name__}: {e}"}
        ms = round((self.timer() - t0) * 1000, 1)
        self.metrics.record_tool(name, ms)
        await self.emit("tool", phase="end", name=name, call_id=call_id, result=result, ms=ms)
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
        items = [
            {"item_id": i["key"], "label": i["label"], "status": i["status"]} for i in cl["items"]
        ]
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
        try:
            a, row, superseded = self.ledger.propose(
                self.ctx.session_id, args.kind, full, label, args.summary, ACTOR
            )
        except LedgerError as e:
            return {"status": "error", "reason": str(e), "ledger_head": self._head()}
        for old, old_row in superseded:
            await self._emit_action(old, old_row)
        await self._emit_action(a, row)
        # The client renders the pending card on this event; its emit time is the
        # "card shown" time the guard uses (PLAN A7).
        self.guard.mark_card_shown(a.id)
        return {"action_id": a.id, "readback": a.readback, "instruction": READBACK_INSTRUCTION}

    async def _confirm(self, args: ActionArgs) -> dict:
        result, a, row = await self.ledger.confirm(
            self.ctx.session_id, args.action_id, self.guard, ACTOR
        )
        if result.get("overlap") is not None:
            self.metrics.readback_overlap.append(result["overlap"])
        await self._emit_action(a, row)
        result = {k: v for k, v in result.items() if k != "overlap"}
        return {**result, "ledger_head": self._head()}

    async def _cancel(self, args: CancelArgs) -> dict:
        result, a, row = self.ledger.cancel(self.ctx.session_id, args.action_id, args.reason, ACTOR)
        await self._emit_action(a, row)
        return {**result, "ledger_head": self._head()}

    async def _undo(self, args: ActionArgs) -> dict:
        result, a, row = self.ledger.undo(self.ctx.session_id, args.action_id, ACTOR)
        await self._emit_action(a, row)
        return {**result, "ledger_head": self._head()}
