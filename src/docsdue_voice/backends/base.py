"""DocsBackend protocol. The voice layer talks to documents only through this."""

from __future__ import annotations

from typing import Protocol

ITEM_STATUSES = (
    "missing",
    "promised_pending",  # the client said they will provide it by promised_for; not received
    "received_pending_review",
    "client_says_none_pending_review",
    "client_no_update_pending_review",  # the client has no update yet; still outstanding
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

    def set_item_status(
        self, item_id: str, status: str, actor: str, promised_for: str | None = None
    ) -> str:
        """Set status; return the previous status.

        promised_for (ISO date) is required with promised_pending and stored with it; any
        other status clears it.
        """
        ...
