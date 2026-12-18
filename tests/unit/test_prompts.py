"""The system instruction carries today's date and the promise, speech and closing rules."""

import re
from datetime import date

from docsdue_voice.config import Settings
from docsdue_voice.fallback.brain import FALLBACK_ADDENDUM
from docsdue_voice.live import prompts
from docsdue_voice.live.connect import build_config
from docsdue_voice.tools.router import SessionContext
from tests.conftest import PLACEHOLDER_KEY

CTX = SessionContext("s1", "rehan-traders", "2026-11", "Rehan Traders (SYN)")
TEXT = prompts.system(CTX, today=date(2026, 12, 18))
LOW = TEXT.lower()


def _rule(n: int, text: str = TEXT) -> str:
    m = re.search(rf"^{n}\. (.+)$", text, re.M)
    assert m, f"rule {n} missing"
    return m.group(1).lower()


def test_today_is_in_the_instruction():
    assert "Today is Friday 18 December 2026." in TEXT
    assert "about November 2026" in TEXT and "Rehan Traders (SYN)" in TEXT


def test_live_config_uses_the_current_date(tmp_path):
    settings = Settings(gemini_api_key=PLACEHOLDER_KEY, db_path=str(tmp_path / "v.db"),
                        _env_file=None)  # fmt: skip
    text = build_config(settings, CTX).system_instruction.parts[0].text
    assert f"Today is {prompts.today_label(date.today())}." in text


def test_promise_is_not_a_receipt():
    rule = _rule(4)
    assert "record_receipt" in rule and "already sent it or handed it over" in rule
    assert "that is a promise, not a receipt" in rule and "record_promise" in rule
    assert "if they give no date, ask one short question for it" in rule
    assert "different dates for different documents, record each one separately" in rule
    assert "never say a document has arrived or been received" in rule


def test_never_read_tool_output_aloud():
    rule = _rule(5)
    assert "never read tool results aloud" in rule
    assert "field names, ids, statuses" in rule and "only the readback sentence" in rule


def test_readback_rule_keeps_the_later_yes():
    rule = _rule(3)
    assert "propose_action" in rule and "clear yes in the client's next turn" in rule
    assert '"confirm?"' not in rule  # the readback sentence asks; no UI word is spoken


def test_closing_rule():
    rule = _rule(10)
    assert "nothing further" in rule and "one short goodbye and end the call" in rule
    assert "never repeat a goodbye" in rule and "never start a new topic after it" in rule


def test_fallback_prompt_carries_the_same_rules_and_numbers_on():
    full = TEXT + FALLBACK_ADDENDUM
    for n in range(1, 15):
        _rule(n, full)
    assert "record_promise" in full and "never read tool results aloud" in full.lower()
    assert '"confirm?"' not in FALLBACK_ADDENDUM.lower()
