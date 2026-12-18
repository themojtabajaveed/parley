import pytest

from docsdue_voice.ledger import lexicon
from docsdue_voice.ledger.guard import ReadbackGuard
from tests.conftest import BANK


@pytest.mark.parametrize(
    "text", ["Haan", "ji haan", "Theek hai.", "हाँ", "ہاں", "haan, kar do", "Okay, go ahead!"]
)
def test_affirmations(text):
    assert lexicon.classify(text) == "affirm"


@pytest.mark.parametrize(
    "text", ["haan... nahi ruko", "No, wait", "हाँ, नहीं रुको", "ہاں نہیں", "don't do it", "Hold on"]
)
def test_negation_wins(text):
    assert lexicon.classify(text) == "negate"


def test_neutral_speech_is_neither():
    assert lexicon.classify("Bank statement kal bhejunga") == "none"


def _propose(ledger):
    a, _, _ = ledger.propose("s1", "record_receipt", BANK, "Business bank statement",
                             "Deccan statement, November", "voice")  # fmt: skip
    return a


async def test_readback_then_yes_passes(ledger, guard, clock):
    a = _propose(ledger)
    clock.advance(1)
    guard.observe("agent", "Record karun: business bank statement. Confirm?")
    clock.advance(1)
    guard.observe("user", "haan, kar do")
    r = await guard.check(a)
    assert r.ok and r.overlap is not None and 0 < r.overlap <= 1


async def test_speech_before_proposal_ignored(ledger, guard, clock):
    guard.observe("user", "haan")  # said before the proposal existed
    clock.advance(1)
    a = _propose(ledger)
    clock.advance(1)
    guard.observe("agent", "Confirm?")
    r = await guard.check(a)
    assert not r.ok and r.reason == "no clear yes from the client"


async def test_no_readback_fails_but_card_shown_500ms_passes(ledger, guard, clock):
    a = _propose(ledger)
    clock.advance(10)  # agent read-back window [proposed_at - 5 s, now] holds nothing
    guard.observe("user", "haan")
    assert (await guard.check(a)).reason == "no read-back yet"
    guard.mark_card_shown(a.id)
    clock.advance(0.6)
    assert (await guard.check(a)).ok


async def test_readback_spoken_just_before_proposal_counts(ledger, guard, clock):
    guard.observe("agent", "Record karun: business bank statement?")  # model spoke first
    clock.advance(2)
    a = _propose(ledger)
    clock.advance(1)
    guard.observe("user", "ji haan")
    assert (await guard.check(a)).ok


async def test_expired(ledger, guard, clock):
    a = _propose(ledger)
    guard.observe("agent", "Confirm?")
    guard.observe("user", "haan")
    clock.advance(121)
    assert (await guard.check(a)).reason == "expired"


async def test_grace_picks_up_late_negation(ledger, clock):
    a = _propose(ledger)
    clock.advance(1)

    async def late_no(_s):  # the "nahi ruko" transcript lands during the grace wait
        g.observe("user", "nahi ruko")
        clock.advance(0.4)

    g = ReadbackGuard(ttl_s=120, grace_ms=400, clock=clock, sleep=late_no)
    g.observe("agent", "Credit notes: client says none. Confirm?")
    g.observe("user", "haan")
    r = await g.check(a)
    assert not r.ok and r.reason == "client said no or wait"


async def test_overlap_metric(ledger, guard, clock):
    a = _propose(ledger)
    guard.observe("agent", "Something unrelated entirely. Confirm?")
    guard.observe("user", "yes")
    low = (await guard.check(a)).overlap
    guard.observe("agent", a.readback)
    high = (await guard.check(a)).overlap
    assert low is not None and high == 1.0 and low < high


async def test_yes_at_the_same_instant_as_the_proposal_does_not_count(ledger, guard, clock):
    guard.observe("user", "record kar do")  # the request itself, same clock tick
    a = _propose(ledger)
    guard.mark_card_shown(a.id)
    clock.advance(1)
    assert (await guard.check(a)).reason == "no clear yes from the client"
