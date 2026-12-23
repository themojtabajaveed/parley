"""A promise to provide a document is recorded as a promise, never as a receipt."""

import sqlite3
from datetime import UTC, date, datetime

import pytest

from docsdue_voice import db
from docsdue_voice.ledger.service import LedgerError
from docsdue_voice.metrics import SessionMetrics
from docsdue_voice.tools.router import SessionContext, ToolRouter
from tests.conftest import BANK, FakeClock

TODAY = date(2026, 12, 18)  # a Friday


@pytest.fixture
def clock() -> FakeClock:
    return FakeClock(datetime(2026, 12, 18, 12, tzinfo=UTC).timestamp())


@pytest.fixture
def router(backend, ledger, guard):
    ctx = SessionContext("s1", "rehan-traders", "2026-11", "Rehan Traders")
    return ToolRouter(ctx, backend, ledger, guard, SessionMetrics("s1"), today=lambda: TODAY)


def _said_yes(guard, clock):
    clock.advance(1)
    guard.observe("agent", "Just to confirm. Is that right?")
    clock.advance(1)
    guard.observe("user", "haan, sahi hai")


async def _confirm(router, guard, clock, action_id):
    _said_yes(guard, clock)
    return await router.dispatch("confirm_action", {"action_id": action_id}, "c2")


async def test_promise_is_promised_pending_with_its_date_not_received(router, guard, clock,
                                                                       backend, audit):  # fmt: skip
    res = await router.dispatch("propose_action", {
        "kind": "record_promise", "item_id": "bank_statement_business",
        "summary": "Priya will get it to us today", "client_said": "today",
        "promised_for": "2026-12-18"}, "c1")  # fmt: skip
    assert res["readback"] == (  # her own word first, then the date it means
        "Just to confirm: you'll send the business bank statement today, so by Friday "
        "18 December. Is that right?"
    )
    done = await _confirm(router, guard, clock, res["action_id"])
    assert done["status"] == "executed"
    assert "never say it was received" in done["instruction"]
    item = backend.get_item(BANK)
    assert item["status"] == "promised_pending" and item["promised_for"] == "2026-12-18"
    assert item["status"] != "received_pending_review"
    assert audit.verify()["ok"]

    listed = await router.dispatch("get_checklist", {}, "c3")
    bank = next(i for i in listed["items"] if i["item_id"] == "bank_statement_business")
    assert bank == {"item_id": "bank_statement_business", "label": "Business bank statement",
                    "status": "promised_pending", "promised_for": "2026-12-18"}  # fmt: skip
    others = [i for i in listed["items"] if i["item_id"] != "bank_statement_business"]
    assert all(i["promised_for"] is None for i in others)


async def test_promised_item_can_be_received_later_and_undo_restores_the_promise(
    router, guard, clock, backend
):
    p = await router.dispatch("propose_action", {
        "kind": "record_promise", "item_id": "bank_statement_business",
        "summary": "by Monday", "promised_for": "2026-12-21",
        "client_said": "Monday"}, "c1")  # fmt: skip
    await _confirm(router, guard, clock, p["action_id"])
    r = await router.dispatch("propose_action", {
        "kind": "record_receipt", "item_id": "bank_statement_business",
        "summary": "client handed it over"}, "c3")  # fmt: skip
    assert "action_id" in r, r
    done = await _confirm(router, guard, clock, r["action_id"])
    assert done["status"] == "executed"
    item = backend.get_item(BANK)
    assert item["status"] == "received_pending_review" and item["promised_for"] is None

    undone = await router.dispatch("undo_action", {"action_id": r["action_id"]}, "c5")
    assert undone["status"] == "undone"
    item = backend.get_item(BANK)
    assert item["status"] == "promised_pending" and item["promised_for"] == "2026-12-21"


async def test_different_dates_for_different_documents_are_separate_promises(
    router, guard, clock, backend
):
    readbacks = []
    for key, when, said in (("bank_statement_business", "2026-12-18", "today"),
                            ("purchase_invoices", "2026-12-21", "Monday")):  # fmt: skip
        p = await router.dispatch("propose_action", {
            "kind": "record_promise", "item_id": key, "summary": "promised",
            "promised_for": when, "client_said": said}, "c")  # fmt: skip
        readbacks.append(p["readback"])
        await _confirm(router, guard, clock, p["action_id"])
    assert "you'll send the purchase invoices on Monday, so by Monday 21 December." in readbacks[1]
    assert backend.get_item(BANK)["promised_for"] == "2026-12-18"
    inv = backend.get_item("rehan-traders:2026-11:purchase_invoices")
    assert inv["status"] == "promised_pending" and inv["promised_for"] == "2026-12-21"


@pytest.mark.parametrize(
    ("args", "reason"),
    [
        ({"kind": "record_promise", "client_said": "today"}, "record_promise needs promised_for"),
        (
            {"kind": "record_promise", "promised_for": "Monday", "client_said": "Monday"},
            "promised_for",
        ),
        (
            {"kind": "record_promise", "promised_for": "2026-12-17", "client_said": "yesterday"},
            "in the past",
        ),
        ({"kind": "record_promise", "promised_for": "2026-12-21"}, "needs client_said"),
        (
            {"kind": "record_promise", "promised_for": "2026-12-21", "client_said": "x" * 41},
            "client_said",
        ),
        ({"kind": "record_receipt", "promised_for": "2026-12-21"}, "only for record_promise"),
    ],
)
async def test_promise_dates_are_checked(router, backend, args, reason):
    res = await router.dispatch(
        "propose_action", {"item_id": "bank_statement_business", "summary": "x", **args}, "c"
    )
    assert res["status"] == "error" and reason in res["reason"]
    assert backend.get_item(BANK)["status"] == "missing"


def test_ledger_refuses_a_promise_without_a_date_and_a_date_without_a_promise(ledger):
    with pytest.raises(LedgerError):
        ledger.propose("s1", "record_promise", BANK, "Business bank statement", "x", "voice")
    with pytest.raises(LedgerError):
        ledger.propose("s1", "record_receipt", BANK, "Business bank statement", "x", "voice",
                       promised_for="2026-12-21")  # fmt: skip


def test_backend_keeps_the_date_only_with_a_promise(backend):
    with pytest.raises(ValueError):
        backend.set_item_status(BANK, "promised_pending", "voice")
    with pytest.raises(ValueError):
        backend.set_item_status(BANK, "received_pending_review", "voice", promised_for="2026-12-21")
    backend.set_item_status(BANK, "promised_pending", "voice", promised_for="2026-12-21")
    assert backend.get_item(BANK)["promised_for"] == "2026-12-21"
    backend.set_item_status(BANK, "received_pending_review", "voice")
    assert backend.get_item(BANK)["promised_for"] is None


def test_an_existing_database_gains_the_promise_columns(tmp_path):
    path = tmp_path / "old.db"
    old = sqlite3.connect(path)
    old.executescript(
        "CREATE TABLE items (item_id TEXT PRIMARY KEY, client_id TEXT, period TEXT, key TEXT, "
        "label TEXT, status TEXT, updated_by TEXT, position INTEGER);"
        "CREATE TABLE actions (id TEXT PRIMARY KEY, session_id TEXT, kind TEXT, item_id TEXT, "
        "summary TEXT, readback TEXT, status TEXT, proposed_at REAL, executed_at REAL, "
        "prev_item_status TEXT, actor TEXT, reason TEXT, seq INTEGER);"
    )
    old.close()
    conn = db.connect(path)
    cols = {
        t: {r[1] for r in conn.execute(f"PRAGMA table_info({t})")} for t in ("items", "actions")
    }
    assert "promised_for" in cols["items"]
    assert {"promised_for", "prev_promised_for"} <= cols["actions"]
    db.migrate(conn)  # idempotent
    conn.close()


async def test_client_said_is_stored_on_the_action_and_in_the_audit_row(router, ledger, audit):
    res = await router.dispatch("propose_action", {
        "kind": "record_promise", "item_id": "purchase_invoices", "summary": "next week",
        "promised_for": "2026-12-21", "client_said": "  Monday. "}, "c1")  # fmt: skip
    a = ledger.get(res["action_id"])
    assert a.client_said == "Monday" and a.promised_for == "2026-12-21"
    rows = [r["payload_json"] for r in audit.conn.execute("SELECT payload_json FROM audit")]
    assert '"client_said":"Monday"' in rows[-1]


def test_ledger_falls_back_to_the_date_only_readback_without_client_said(ledger):
    a, _, _ = ledger.propose("s1", "record_promise", BANK, "Business bank statement", "x",
                             "voice", promised_for="2026-12-18")  # fmt: skip
    assert a.readback == (
        "Just to confirm: you'll send the business bank statement by Friday 18 December. "
        "Is that right?"
    )


async def test_no_update_is_its_own_outcome_and_stays_outstanding(router, guard, clock, backend):
    notes = "rehan-traders:2026-11:credit_debit_notes"
    res = await router.dispatch("propose_action", {
        "kind": "record_client_no_update", "item_id": "credit_debit_notes",
        "summary": "no update on notes", "client_said": "not right now"}, "c1")  # fmt: skip
    assert res["readback"] == (
        "Just to confirm: not right now, so you don't have an update on the credit and debit "
        "notes yet. Is that right?"
    )
    done = await _confirm(router, guard, clock, res["action_id"])
    assert "never say it was received or does not apply" in done["instruction"]
    item = backend.get_item(notes)
    assert item["status"] == "client_no_update_pending_review"
    assert item["status"] not in {"received_pending_review", "client_says_none_pending_review"}
    # still outstanding: it can be promised or received later
    p = await router.dispatch("propose_action", {
        "kind": "record_promise", "item_id": "credit_debit_notes", "summary": "later",
        "promised_for": "2026-12-21", "client_said": "Monday"}, "c3")  # fmt: skip
    assert "action_id" in p, p


async def test_monday_readback_uses_checklist_plural_and_normalizes_date_fragment(router):
    proposed = await router.dispatch("propose_action", {
        "kind": "record_promise", "item_id": "purchase_invoices", "summary": "Monday",
        "promised_for": "2026-12-21", "client_said": "is Monday",
    }, "c1")  # fmt: skip
    assert proposed["readback"] == (
        "Just to confirm: you'll send the purchase invoices on Monday, so by Monday 21 December. "
        "Is that right?"
    )


async def test_a_second_item_is_refused_and_names_the_open_proposal(router, backend):
    first = await router.dispatch("propose_action", {
        "kind": "record_promise", "item_id": "bank_statement_business",
        "summary": "promised today", "promised_for": "2026-12-18",
        "client_said": "today"}, "c1")  # fmt: skip
    second = await router.dispatch("propose_action", {
        "kind": "record_promise", "item_id": "purchase_invoices",
        "summary": "promised Monday", "promised_for": "2026-12-21",
        "client_said": "Monday"}, "c2")  # fmt: skip
    assert second["status"] == "error"
    assert "confirmed or cancelled" in second["reason"]
    assert second["open_proposal"]["action_id"] == first["action_id"]
    assert backend.get_item("rehan-traders:2026-11:purchase_invoices")["status"] == "missing"


async def test_repeating_the_same_proposal_keeps_one_open_action(router, guard, clock, backend):
    # A model that repeats itself must not restart the confirm window, or a yes that
    # arrived between the two proposals is thrown away.
    first = await router.dispatch("propose_action", {
        "kind": "record_promise", "item_id": "bank_statement_business",
        "summary": "promised today", "promised_for": "2026-12-18",
        "client_said": "today"}, "c1")  # fmt: skip
    clock.advance(1)
    guard.observe("agent", first["readback"])
    clock.advance(1)
    guard.observe("user", "haan, sahi hai")
    again = await router.dispatch("propose_action", {
        "kind": "record_promise", "item_id": "bank_statement_business",
        "summary": "promised today", "promised_for": "2026-12-18",
        "client_said": "today"}, "c2")  # fmt: skip
    assert again["action_id"] == first["action_id"] and again.get("already_open") is True
    done = await router.dispatch("confirm_action", {"action_id": first["action_id"]}, "c3")
    assert done["status"] == "executed"
    assert backend.get_item(BANK)["status"] == "promised_pending"


async def test_refused_second_item_then_confirming_the_first_still_executes(
    router, guard, clock, backend
):
    first = await router.dispatch("propose_action", {
        "kind": "record_promise", "item_id": "bank_statement_business",
        "summary": "promised today", "promised_for": "2026-12-18",
        "client_said": "today"}, "c1")  # fmt: skip
    clock.advance(1)
    guard.observe("agent", first["readback"])
    clock.advance(1)
    guard.observe("user", "haan, sahi hai")
    refused = await router.dispatch("propose_action", {
        "kind": "record_promise", "item_id": "purchase_invoices",
        "summary": "promised Monday", "promised_for": "2026-12-21",
        "client_said": "Monday"}, "c2")  # fmt: skip
    assert refused["status"] == "error"
    done = await router.dispatch("confirm_action", {"action_id": first["action_id"]}, "c3")
    assert done["status"] == "executed"
    assert backend.get_item(BANK)["status"] == "promised_pending"


async def test_the_same_proposal_returns_with_reworded_words_and_keeps_the_yes(
    router, guard, clock, backend
):
    first = await router.dispatch("propose_action", {
        "kind": "record_promise", "item_id": "bank_statement_business",
        "summary": "promised today", "promised_for": "2026-12-18",
        "client_said": "today"}, "c1")  # fmt: skip
    clock.advance(1)
    guard.observe("agent", first["readback"])
    clock.advance(1)
    guard.observe("user", "haan, sahi hai")
    again = await router.dispatch("propose_action", {
        "kind": "record_promise", "item_id": "bank_statement_business",
        "summary": "she said today again", "promised_for": "2026-12-18",
        "client_said": "Today, she said"}, "c2")  # fmt: skip
    assert again["action_id"] == first["action_id"] and again["already_open"] is True
    assert "readback" not in again  # already said, so it is not handed back to be repeated
    assert "already open" in again["instruction"]
    done = await router.dispatch("confirm_action", {"action_id": first["action_id"]}, "c3")
    assert done["status"] == "executed"
    assert backend.get_item(BANK)["status"] == "promised_pending"


async def test_repeats_past_the_limit_force_one_closed_question(router, guard, clock):
    args = {
        "kind": "record_promise", "item_id": "bank_statement_business",
        "summary": "promised today", "promised_for": "2026-12-18",
        "client_said": "today",
    }  # fmt: skip
    first = await router.dispatch("propose_action", args, "c1")
    second = await router.dispatch("propose_action", args, "c2")
    third = await router.dispatch("propose_action", args, "c3")
    assert "already open" in second["instruction"] and second["repeat_streak"] == 1
    assert "Do not read the proposal back again" in third["instruction"]
    assert third["repeat_streak"] == 2 and third["action_id"] == first["action_id"]
    assert router.metrics.proposal_repeats == 2 and router.metrics.proposal_repeat_max == 2


async def test_the_repeat_streak_starts_again_after_a_new_proposal(router, guard, clock):
    args = {
        "kind": "record_promise", "item_id": "bank_statement_business",
        "summary": "promised today", "promised_for": "2026-12-18",
        "client_said": "today",
    }  # fmt: skip
    first = await router.dispatch("propose_action", args, "c1")
    await router.dispatch("propose_action", args, "c2")
    await router.dispatch(
        "cancel_action", {"action_id": first["action_id"], "reason": "test"}, "c3"
    )
    fresh = await router.dispatch("propose_action", args, "c4")
    again = await router.dispatch("propose_action", args, "c5")
    assert fresh["action_id"] != first["action_id"]
    assert again["repeat_streak"] == 1  # the streak did not carry over
