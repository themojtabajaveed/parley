"""The call ends only when the agent says goodbye after the client is done."""

import pytest

from docsdue_voice.live.closing import FarewellTracker, agent_says_goodbye, client_is_done


@pytest.mark.parametrize("said", [
    ["No, that's all. Thanks, bye!"], ["nothing else"], ["Okay bye"], ["bye bye"],
    ["Bas itna hi, shukriya"], ["aur kuch nahi, khuda hafiz"], ["Good", "bye"],
    ["और कुछ नहीं"], ["خدا حافظ"], ["No thank you, have a good day"],
])  # fmt: skip
def test_client_is_done(said):
    assert client_is_done(said)


@pytest.mark.parametrize("said", [
    [], ["Okay"], ["I'll send the purchase invoices on Monday"],
    ["bye — wait, one more thing"], ["Bye, but the sales invoices"], ["haan theek hai"],
    ["Ek minute, ek aur cheez"], ["Thank you"],
])  # fmt: skip
def test_client_is_not_done(said):
    assert not client_is_done(said)


def test_agent_goodbye_is_a_farewell_not_a_question():
    assert agent_says_goodbye(["Thank you Priya, goodbye!"])
    assert agent_says_goodbye(["Theek hai, Khuda Hafiz."])
    assert agent_says_goodbye(["Thanks, take care."])
    assert not agent_says_goodbye(["Anything else before you go? Bye for now"])
    assert not agent_says_goodbye(["Noted. Is there anything else?"])
    assert not agent_says_goodbye(["Thanks, noted."])
    assert not agent_says_goodbye([])


def _turn(t: FarewellTracker, client: str | None, agent: str) -> bool:
    if client is not None:
        t.client(client)
    t.agent_audio()
    t.agent(agent)
    return t.turn_complete()


def test_farewell_exchange_ends_the_call():
    t = FarewellTracker()
    assert not _turn(t, "Bank statement aaj bhej dungi", "Thanks, noted. Anything else?")
    assert _turn(t, "No, that's all. Bye!", "Thank you Priya, goodbye!")


def test_a_bye_from_the_agent_alone_does_not_end_the_call():
    t = FarewellTracker()
    assert not _turn(t, "I'll send the purchase invoices on Monday", "Okay, bye!")
    assert not _turn(t, None, "Bye!")  # still the same client turn: they never said goodbye


def test_the_client_saying_bye_then_more_keeps_the_call():
    t = FarewellTracker()
    t.client("Okay bye")
    t.client("wait, one more thing")
    assert not _turn(t, None, "Sure, goodbye.")


def test_an_interrupted_goodbye_does_not_end_the_call():
    t = FarewellTracker()
    t.client("nothing else, bye")
    t.agent_audio()
    t.agent("Thank you, good")
    t.interrupted()
    assert not t.turn_complete()


def test_a_late_agent_transcript_of_a_completed_turn_still_ends_the_call():
    t = FarewellTracker()
    t.client("That's all, bye")
    t.agent_audio()
    assert not t.turn_complete()  # the transcript lags the audio
    assert t.agent("Thank you Priya, goodbye!")


def test_client_speech_after_the_turn_cancels_a_late_goodbye():
    t = FarewellTracker()
    t.client("That's all, bye")
    t.agent_audio()
    assert not t.turn_complete()
    t.client("Oh wait, one more thing")
    assert not t.agent("Goodbye!")
