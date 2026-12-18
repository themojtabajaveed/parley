"""DocsBackend protocol. The voice layer talks to documents only through this."""

from __future__ import annotations

from typing import Protocol

ITEM_STATUSES = (
    "missing",
    "received_pending_review",
    "client_says_none_pending_review",
    "accepted",
    "rejected",
)
ACCOUNTANT_ONLY = frozenset({"accepted", "rejected"})


class UnknownItem(KeyError):
    pass


class UnknownClient(KeyError):
    pass


class DocsBackend(Protocol):
    def list_clients(self) -> list[dict]: ...

    def get_checklist(self, client_id: str, period: str) -> dict: ...

    def get_item(self, item_id: str) -> dict: ...

    def set_item_status(self, item_id: str, status: str, actor: str) -> str:
        """Set status; return the previous status."""
        ...
