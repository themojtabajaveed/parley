import re

import pytest
import yaml

from docsdue_voice.backends.base import UnknownItem
from docsdue_voice.backends.sandbox import SEED_DIR
from tests.conftest import BANK

NOTICE = (
    "Records a firm may request for this period. Illustrative, not tax advice; "
    "the accountant decides what applies."
)


def test_seed_is_synthetic_and_carries_notice(backend):
    seed = yaml.safe_load((SEED_DIR / "clients.yaml").read_text())
    for c in seed["clients"]:
        assert c["name"].endswith(" (SYN)")
        assert c["email"].endswith("@example.invalid")
        assert "SYNTH" in c["tax_id"]
    assert "SYNTH" in next(c for c in seed["clients"] if c["regime"] == "gst")["tax_id"]
    for name in ("gst_monthly", "uk_vat_quarterly"):
        assert yaml.safe_load((SEED_DIR / f"{name}.yaml").read_text())["notice"] == NOTICE
    emails = re.findall(
        r"[\w.+-]+@[\w.-]+", "".join(p.read_text() for p in SEED_DIR.glob("*.yaml"))
    )
    assert emails and all(e.endswith("@example.invalid") for e in emails)


def test_rehan_and_kestrel_checklists(backend):
    gst = backend.get_checklist("rehan-traders", "2026-11")
    status = {i["key"]: i["status"] for i in gst["items"]}
    assert status == {
        "sales_invoices": "accepted", "purchase_invoices": "missing",
        "bank_statement_business": "missing", "credit_debit_notes": "missing",
        "expense_bills": "accepted",
    }  # fmt: skip
    uk = backend.get_checklist("kestrel-joinery", "2026-05")
    assert [i["key"] for i in uk["items"]] == [
        "sales_invoices",
        "purchase_invoices",
        "bank_statements",
    ]


def test_transitions_unknown_item_and_reset(backend):
    assert backend.set_item_status(BANK, "received_pending_review", "voice") == "missing"
    with pytest.raises(UnknownItem):
        backend.set_item_status("nope:2026-11:x", "missing", "voice")
    with pytest.raises(ValueError):
        backend.set_item_status(BANK, "lost_in_post", "voice")
    backend.reset()
    assert backend.get_item(BANK)["status"] == "missing"
