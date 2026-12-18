"""Ledger data model."""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel

ActionKind = Literal[
    "record_receipt", "record_promise", "record_client_says_none", "record_client_no_update"
]
ActionStatus = Literal["PROPOSED", "EXECUTED", "CANCELLED", "UNDONE", "EXPIRED"]

# What each kind moves an item to. Only the accountant sets accepted/rejected (M2).
# A promise is never a receipt: promised_pending stays outstanding until a record_receipt.
TARGET_STATUS: dict[str, str] = {
    "record_receipt": "received_pending_review",
    "record_promise": "promised_pending",
    "record_client_says_none": "client_says_none_pending_review",
    # "No update yet" is its own outcome: still outstanding, never received or not-applicable.
    "record_client_no_update": "client_no_update_pending_review",
}


class Action(BaseModel):
    id: str
    session_id: str
    kind: ActionKind
    item_id: str
    summary: str
    readback: str
    status: ActionStatus
    proposed_at: float
    executed_at: float | None = None
    prev_item_status: str | None = None
    promised_for: str | None = None  # record_promise only: ISO date the client gave
    prev_promised_for: str | None = None  # the item's promise before execution (for undo)
    client_said: str | None = None  # the client's own words for when ("today", "Monday")
    actor: str
    reason: str | None = None
    seq: int = 0

    def head(self) -> dict:
        return {"id": self.id, "kind": self.kind, "item_id": self.item_id, "status": self.status}
