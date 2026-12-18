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
    assert "their own words for when in client_said" in rule
    assert "different dates for different documents, record each one separately" in rule
    assert "never say a document has arrived or been received" in rule


def test_never_read_tool_output_aloud():
    rule = _rule(6)
    assert "never read tool results aloud" in rule
    assert "field names, ids, statuses" in rule and "only the readback sentence" in rule


def test_readback_rule_keeps_the_later_yes():
    rule = _rule(3)
    assert "propose_action" in rule and "clear yes in the client's next turn" in rule
    assert '"confirm?"' not in rule  # the readback sentence asks; no UI word is spoken


def test_closing_rule():
    rule = _rule(11)
    assert "nothing further" in rule and "one short goodbye and end the call" in rule
    assert "never repeat a goodbye" in rule and "never start a new topic after it" in rule


def test_fallback_prompt_carries_the_same_rules_and_numbers_on():
    full = TEXT + FALLBACK_ADDENDUM
    for n in range(1, 16):
        _rule(n, full)
    assert "record_promise" in full and "never read tool results aloud" in full.lower()
    assert '"confirm?"' not in FALLBACK_ADDENDUM.lower()


def test_language_rule_keeps_an_english_call_in_english():
    rule = _rule(1)
    assert "reply in the language the client is using in this call" in rule
    assert "if they speak english, every reply is in english" in rule
    assert "mirror hinglish only after the client has used hindi or urdu words" in rule
    assert "never mix hindi words into an english reply" in rule
    assert "the readback sentence is english: say it exactly as written" in rule
    assert "if they mix hindi or urdu with english, reply in natural hinglish" not in LOW


def test_no_update_is_its_own_outcome_never_not_applying():
    rule = _rule(5)
    assert "no update" in rule and "doesn't know yet" in rule
    assert "that is its own outcome: use record_client_no_update" in rule
    assert (
        "never describe a document as not applying unless the client said it does not apply" in rule
    )
    # "no update" maps to record_client_no_update, and only "does not apply" to says_none
    no_update, says_none = (
        rule.index("record_client_no_update"),
        rule.index("record_client_says_none"),
    )
    assert no_update < says_none and "only then use record_client_says_none" in rule
    for n in range(1, 12):
        other = _rule(n)
        if n != 5:
            assert "no update" not in other or "record_client_says_none" not in other


def test_the_tool_description_maps_no_update_to_its_own_kind():
    from docsdue_voice.tools.declarations import declarations

    desc = next(d for d in declarations() if d.name == "propose_action").description
    assert "record_client_no_update when they have no update" in desc
    assert "record_client_says_none only if they say it does not apply" in desc


def test_open_proposal_is_resolved_before_the_next_item():
    rule = _rule(3)
    assert "before proposing another item" in rule
    assert "confirm the open proposal" in rule
    assert "don't file it yet" in rule
    assert "refusal to record" in rule
