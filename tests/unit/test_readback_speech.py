"""Readbacks are said aloud to the client: natural sentences, never UI labels or tool output."""

import re
from datetime import date

import pytest
import yaml

from docsdue_voice.backends.sandbox import SEED_DIR
from docsdue_voice.ledger.models import TARGET_STATUS
from docsdue_voice.ledger.service import READBACK_INSTRUCTION, readback
from tests.conftest import BANK

TODAY = date(2026, 12, 18)
SUMMARY = "Deccan statement zx-quartz shown on camera"
LABELS = sorted({
    it["label"]
    for f in SEED_DIR.glob("*.yaml") if f.name != "clients.yaml"
    for it in yaml.safe_load(f.read_text("utf-8"))["items"]
})  # fmt: skip
KEYS = sorted({
    it["key"]
    for f in SEED_DIR.glob("*.yaml") if f.name != "clients.yaml"
    for it in yaml.safe_load(f.read_text("utf-8"))["items"]
})  # fmt: skip
BANNED = ["marked received", "pending review", "review pending", "provided", "status",
          "ca review", "pending", "confirm?", "item_id", "action_id", "act_",
          "rehan-traders"]  # fmt: skip
SNAKE = re.compile(r"\b[a-z0-9]+_[a-z0-9_]+\b", re.I)


def _all_readbacks():
    for kind in TARGET_STATUS:
        for label in LABELS:
            when = "2026-12-21" if kind == "record_promise" else None
            for said in (None, "Monday", "not right now"):
                yield kind, label, readback(kind, label, when, TODAY, said)


def test_promise_echoes_the_clients_own_words_before_the_date():
    assert readback("record_promise", "Business bank statement", "2026-12-18", TODAY,
                    "today") == (
        "Just to confirm: you'll send the business bank statement today, so by Friday "
        "18 December. Is that right?"
    )  # fmt: skip
    assert readback("record_promise", "Purchase invoices", "2026-12-21", TODAY, "Monday") == (
        "Just to confirm: you'll send the purchase invoices on Monday, so by Monday 21 December. "
        "Is that right?"
    )


def test_no_update_readback_with_and_without_the_clients_words():
    assert readback("record_client_no_update", "Credit and debit notes", None, TODAY) == (
        "Just to confirm: you don't have an update on the credit and debit notes yet. "
        "Is that right?"
    )
    assert readback("record_client_no_update", "Credit and debit notes", None, TODAY,
                    "not right now") == (
        "Just to confirm: not right now, so you don't have an update on the credit and debit "
        "notes yet. Is that right?"
    )  # fmt: skip


def test_no_update_has_its_own_target_status():
    assert TARGET_STATUS["record_client_no_update"] == "client_no_update_pending_review"
    assert TARGET_STATUS["record_client_no_update"] not in {
        TARGET_STATUS["record_receipt"], TARGET_STATUS["record_client_says_none"]}  # fmt: skip


def test_the_shapes_without_client_said():
    assert readback("record_promise", "Business bank statement", "2026-12-18", TODAY) == (
        "Just to confirm: you'll send the business bank statement by Friday 18 December. "
        "Is that right?"
    )  # the fallback when client_said is missing
    assert readback("record_receipt", "Business bank statement", None, TODAY) == (
        "Just to confirm: the business bank statement is with us now, and I've noted it for "
        "the accountant to review. Is that right?"
    )
    assert readback("record_client_says_none", "Credit notes", None, TODAY) == (
        "Just to confirm: you're telling me the credit notes don't apply this period. "
        "Is that right?"
    )


def test_plurals_and_other_years_read_naturally():
    assert "the purchase invoices are with us now, and I've noted them" in readback(
        "record_receipt", "Purchase invoices", None, TODAY)  # fmt: skip
    assert "the business bank statement doesn't apply" in readback(
        "record_client_says_none", "Business bank statement", None, TODAY)  # fmt: skip
    assert "by Monday 4 January 2027." in readback(
        "record_promise", "Sales invoices", "2027-01-04", TODAY)  # fmt: skip


@pytest.mark.parametrize(("kind", "label", "spoken"), list(_all_readbacks()))
def test_no_ui_or_status_vocabulary_is_spoken(kind, label, spoken):
    low = spoken.lower()
    for word in BANNED:
        assert word not in low, f"{kind}/{label}: {word!r} in {spoken!r}"
    assert not SNAKE.search(spoken), spoken  # no snake_case identifiers or statuses
    assert ":" not in spoken.split(":", 1)[1]  # one "Just to confirm:" and no item ids
    for key in KEYS:
        assert key not in low
    assert spoken.startswith("Just to confirm: ") and spoken.endswith("Is that right?")


async def test_the_summary_stays_in_the_audit_row_and_out_of_speech(ledger, audit):
    a, row, _ = ledger.propose("s1", "record_receipt", BANK, "Business bank statement", SUMMARY,
                               "voice")  # fmt: skip
    assert "zx-quartz" not in a.readback.lower() and a.summary == SUMMARY
    assert audit.verify()["ok"]
    payload = audit.conn.execute("SELECT payload_json FROM audit WHERE seq = ?", (row["seq"],))
    assert "zx-quartz" in payload.fetchone()[0]


def test_instruction_forbids_reading_tool_output_aloud():
    low = READBACK_INSTRUCTION.lower()
    assert "exactly as written" in low and "no ids, field names or statuses" in low
    assert "next turn" in low  # the yes-in-a-later-turn rule is kept


@pytest.mark.parametrize("bad", ["bank_statement_business", "status: received", "x" * 41])
def test_client_said_cannot_smuggle_ids_or_long_text_into_speech(bad):
    with pytest.raises(ValueError):
        readback("record_promise", "Sales invoices", "2026-12-21", TODAY, bad)
