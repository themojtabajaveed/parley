"""Exactly five voice tools, each with an explicit behavior. Identity never comes from args."""

from __future__ import annotations

from google.genai import types

KINDS = ["record_receipt", "record_promise", "record_client_says_none", "record_client_no_update"]

_S = types.Schema
_T = types.Type


def declarations(*, live: bool = True) -> list[types.FunctionDeclaration]:
    """`behavior` is a Live-only field; generateContent (fallback) omits it."""
    blocking = types.Behavior.BLOCKING if live else None
    return [
        types.FunctionDeclaration(
            name="get_checklist",
            description=(
                "Get this client's document checklist for the current period: each item's "
                "item_id, label and status, plus the last few ledger actions. Call it before "
                "talking about what is missing."
            ),
            behavior=blocking,
        ),
        types.FunctionDeclaration(
            name="propose_action",
            description=(
                "Propose recording one item: record_receipt once the client says it was handed "
                "over; record_promise (promised_for, client_said) when they will provide it; "
                "record_client_no_update when they have no update; record_client_says_none only "
                "if they say it does not apply. Say only the returned readback."
            ),
            behavior=blocking,
            parameters=_S(
                type=_T.OBJECT,
                properties={
                    "kind": _S(type=_T.STRING, enum=KINDS),
                    "item_id": _S(type=_T.STRING, description="item_id from get_checklist"),
                    "summary": _S(
                        type=_T.STRING,
                        description="What was shown or said, at most 120 characters. For the "
                        "audit record only; never spoken.",
                    ),
                    "promised_for": _S(
                        type=_T.STRING,
                        description="record_promise only: the date the client gave, worked out "
                        "from today's date, as yyyy-mm-dd.",
                    ),
                    "client_said": _S(
                        type=_T.STRING,
                        description="The client's own words for when, at most 40 characters, "
                        "e.g. today, Monday, the 21st, not right now. Required for "
                        "record_promise; optional for record_client_no_update.",
                    ),
                },
                required=["kind", "item_id", "summary"],
            ),
        ),
        types.FunctionDeclaration(
            name="confirm_action",
            description=(
                "Execute a proposed action after the client clearly said yes to its readback. "
                "May return needs_confirmation: then repeat the readback and ask again."
            ),
            behavior=blocking,
            parameters=_S(
                type=_T.OBJECT,
                properties={"action_id": _S(type=_T.STRING)},
                required=["action_id"],
            ),
        ),
        types.FunctionDeclaration(
            name="cancel_action",
            description=(
                "Cancel a proposed action that has not been executed, for example when the "
                "client corrects you or says no or wait."
            ),
            behavior=blocking,
            parameters=_S(
                type=_T.OBJECT,
                properties={"action_id": _S(type=_T.STRING), "reason": _S(type=_T.STRING)},
                required=["action_id", "reason"],
            ),
        ),
        types.FunctionDeclaration(
            name="undo_action",
            description=(
                "Undo an executed action within the undo window, restoring the item's "
                "previous status. Use when the client asks to undo."
            ),
            behavior=blocking,
            parameters=_S(
                type=_T.OBJECT,
                properties={"action_id": _S(type=_T.STRING)},
                required=["action_id"],
            ),
        ),
    ]


TOOL_NAMES = tuple(d.name for d in declarations())


def tools(*, live: bool = True) -> list[types.Tool]:
    return [types.Tool(function_declarations=declarations(live=live))]
