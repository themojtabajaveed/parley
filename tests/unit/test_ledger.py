import pytest

from docsdue_voice.backends.base import ACCOUNTANT_ONLY
from docsdue_voice.ledger.service import LedgerError
from tests.conftest import BANK

PURCHASE = "rehan-traders:2026-11:purchase_invoices"
NOTES = "rehan-traders:2026-11:credit_debit_notes"


def _propose(ledger, item=BANK, kind="record_receipt", session="s1"):
    a, _, superseded = ledger.propose(session, kind, item, "Label", "shown on camera", "voice")
    return a, superseded


def _said_yes(guard, clock):
    clock.advance(1)
    guard.observe("agent", "Record karun? Confirm?")
    guard.observe("user", "haan kar do")


async def test_confirm_executes_and_moves_item(ledger, guard, clock, backend, audit):
    a, _ = _propose(ledger)
    _said_yes(guard, clock)
    res, act, row = await ledger.confirm("s1", a.id, guard, "voice")
    assert res["status"] == "executed" and act.status == "EXECUTED"
    assert act.prev_item_status == "missing" and len(row["hash"]) == 64
    assert backend.get_item(BANK)["status"] == "received_pending_review"
    assert audit.verify()["ok"] and audit.verify()["length"] == 2


async def test_needs_confirmation_without_yes(ledger, guard, clock, backend):
    a, _ = _propose(ledger)
    clock.advance(1)
    guard.observe("agent", "Confirm?")
    res, _, _ = await ledger.confirm("s1", a.id, guard, "voice")
    assert res["status"] == "needs_confirmation" and res["readback"] == a.readback
    assert backend.get_item(BANK)["status"] == "missing"  # nothing executed without a yes


async def test_already_executed(ledger, guard, clock):
    a, _ = _propose(ledger)
    _said_yes(guard, clock)
    await ledger.confirm("s1", a.id, guard, "voice")
    res, _, _ = await ledger.confirm("s1", a.id, guard, "voice")
    assert res["status"] == "already_executed"


async def test_cancel_then_confirm_rejected(ledger, guard, clock, backend):
    a, _ = _propose(ledger, NOTES, "record_client_says_none")
    res, act, _ = ledger.cancel("s1", a.id, "client found one", "voice")
    assert res["status"] == "cancelled" and act.status == "CANCELLED"
    _said_yes(guard, clock)
    res, _, _ = await ledger.confirm("s1", a.id, guard, "voice")
    assert res["status"] == "rejected" and backend.get_item(NOTES)["status"] == "missing"


def test_a_second_item_cannot_replace_an_open_proposal(ledger):
    # The live call on 18 December proposed the next item before the client's yes to the
    # open one was recorded. Superseding it threw that yes away and the call looped.
    a, _ = _propose(ledger, BANK)
    with pytest.raises(LedgerError, match="confirmed or cancelled"):
        _propose(ledger, PURCHASE)
    assert ledger.get(a.id).status == "PROPOSED"


def test_repeating_the_same_proposal_keeps_the_open_one(ledger):
    # A model that repeats itself must not restart the confirm window.
    a, _ = _propose(ledger, BANK)
    b, superseded = _propose(ledger, BANK)
    assert b.id == a.id and superseded == []
    assert ledger.get(a.id).status == "PROPOSED"


def test_reproposing_the_same_item_with_a_new_date_replaces_the_open_one(ledger):
    # A corrected date changes what the client hears, so it is a new proposal.
    a, _, _ = ledger.propose(
        "s1", "record_promise", BANK, "Business bank statement", "promised",
        "voice", promised_for="2026-12-18", client_said="today",
    )  # fmt: skip
    b, _, superseded = ledger.propose(
        "s1", "record_promise", BANK, "Business bank statement", "promised",
        "voice", promised_for="2026-12-21", client_said="Monday",
    )  # fmt: skip
    assert [s.id for s, _ in superseded] == [a.id]
    assert ledger.get(a.id).status == "CANCELLED" and ledger.get(a.id).reason == "superseded"
    assert ledger.get(b.id).status == "PROPOSED"


async def test_undo_restores_then_refuses_second_undo(ledger, guard, clock, backend):
    a, _ = _propose(ledger)
    _said_yes(guard, clock)
    await ledger.confirm("s1", a.id, guard, "voice")
    res, act, _ = ledger.undo("s1", a.id, "voice")
    assert res["status"] == "undone" and act.status == "UNDONE"
    assert backend.get_item(BANK)["status"] == "missing"
    assert ledger.undo("s1", a.id, "voice")[0]["status"] == "refused"


async def test_undo_after_window_refused(ledger, guard, clock, backend):
    a, _ = _propose(ledger)
    _said_yes(guard, clock)
    await ledger.confirm("s1", a.id, guard, "voice")
    clock.advance(601)
    res, _, _ = ledger.undo("s1", a.id, "voice")
    assert res == {"status": "refused", "reason": "undo window has passed"}
    assert backend.get_item(BANK)["status"] == "received_pending_review"


def test_voice_cannot_set_accountant_statuses(backend):
    for status in ACCOUNTANT_ONLY:
        try:
            backend.set_item_status(BANK, status, "voice")
        except PermissionError:
            continue
        raise AssertionError(f"voice set {status}")
    assert backend.set_item_status(BANK, "accepted", "accountant") == "missing"


async def test_ledger_head_and_actor_and_session_isolation(ledger, guard, clock):
    ids = []
    open_id = None
    for item in (BANK, PURCHASE, NOTES, BANK):
        if open_id is not None:  # an open proposal must be settled before the next item
            ledger.cancel("s1", open_id, "test", "voice")
        a, _ = _propose(ledger, item)
        ids.append(a.id)
        open_id = a.id
    head = ledger.head("s1")
    assert len(head) == 3 and head[-1]["id"] == ids[-1]
    assert all(a.actor == "voice" for a in ledger.list("s1"))
    _said_yes(guard, clock)  # another session cannot confirm s1's action
    res, _, _ = await ledger.confirm("s2", ids[-1], guard, "voice")
    assert res["status"] == "rejected"
