from docsdue_voice.backends.base import ACCOUNTANT_ONLY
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


def test_new_proposal_supersedes_open_one(ledger):
    a, _ = _propose(ledger, BANK)
    b, superseded = _propose(ledger, PURCHASE)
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
    for item in (BANK, PURCHASE, NOTES, BANK):
        a, _ = _propose(ledger, item)
        ids.append(a.id)
    head = ledger.head("s1")
    assert len(head) == 3 and head[-1]["id"] == ids[-1]
    assert all(a.actor == "voice" for a in ledger.list("s1"))
    _said_yes(guard, clock)  # another session cannot confirm s1's action
    res, _, _ = await ledger.confirm("s2", ids[-1], guard, "voice")
    assert res["status"] == "rejected"
