"""Deterministic end of a call: a goodbye from the agent after the client is done.

The prompt asks the model to say one goodbye and stop, but a real call showed it can carry
on. So the transport decides: the call ends when the agent's completed turn is a farewell
AND the client's last turn was a farewell or "nothing else". A goodbye from the agent alone
never ends the call, and neither does a client who says goodbye and then "wait, one more
thing". Fragments are tested joined both with and without spaces, as the guard does.
"""

from __future__ import annotations

from docsdue_voice.ledger import lexicon

FAREWELL_RAW = [
    "bye", "goodbye", "good bye", "bye bye", "byebye", "take care", "good night",
    "have a good day", "have a nice day", "have a great day", "have a good one",
    "khuda hafiz", "khudahafiz", "allah hafiz", "alvida", "phir milenge", "phir milte hain",
    "बाय", "अलविदा", "ख़ुदा हाफ़िज़", "खुदा हाफिज", "अल्लाह हाफिज",
    "خدا حافظ", "اللہ حافظ", "الوداع",
]  # fmt: skip

DONE_RAW = [
    "nothing else", "nothing more", "that's all", "thats all", "that is all", "that's it",
    "thats it", "that's everything", "that is everything", "no thanks", "no thank you",
    "aur kuch nahi", "aur kuch nahin", "kuch aur nahi", "kuch aur nahin", "bas itna hi",
    "bas yahi", "और कुछ नहीं", "बस इतना ही", "اور کچھ نہیں", "بس اتنا ہی",
]  # fmt: skip

# The client is not done if any of these follow or precede the goodbye.
HOLD_RAW = [
    "wait", "hold on", "one more", "another thing", "one second", "one minute", "not yet",
    "but", "actually", "ek minute", "ek second", "ek aur", "ruko", "ruk", "abhi nahi",
    "lekin", "रुको", "एक मिनट", "लेकिन", "رکو", "ایک منٹ", "لیکن",
]  # fmt: skip

FAREWELL = lexicon.compile_phrases(FAREWELL_RAW)
DONE = lexicon.compile_phrases(DONE_RAW)
HOLD = lexicon.compile_phrases(HOLD_RAW)


def _joins(parts: list[str]) -> tuple[str, str]:
    return "".join(parts), " ".join(parts)


def _any(parts: list[str], phrases) -> bool:
    return any(lexicon.has_phrase(t, phrases) for t in _joins(parts))


def client_is_done(parts: list[str]) -> bool:
    """The client's turn says goodbye or "nothing else", and holds nothing back."""
    if not parts or _any(parts, HOLD):
        return False
    return _any(parts, FAREWELL) or _any(parts, DONE)


def agent_says_goodbye(parts: list[str]) -> bool:
    """The agent's turn is a farewell, not a question ("anything else before you go?")."""
    if not parts or any("?" in p or "؟" in p for p in parts) or _any(parts, HOLD):
        return False
    return _any(parts, FAREWELL)


class FarewellTracker:
    """Follows one call's transcripts and turns; says when the call has ended.

    The client's turn is what they said since the agent's last completed turn. An agent
    transcript that arrives after its turn completed (before any new agent audio or client
    speech) still belongs to that turn, so a late "bye" can end the call too.
    """

    def __init__(self) -> None:
        self._client: list[str] = []
        self._client_open = False
        self._agent: list[str] = []
        self._completed = False  # the agent's last turn completed and nothing has followed

    def client(self, text: str) -> None:
        if not self._client_open:
            self._client, self._client_open = [], True
        self._client.append(text)
        if self._completed:
            self._agent, self._completed = [], False

    def agent(self, text: str) -> bool:
        self._agent.append(text)
        return self._completed and self._ended()

    def agent_audio(self) -> None:
        """First audio of a new agent turn."""
        if self._completed:
            self._agent, self._completed = [], False

    def interrupted(self) -> None:
        self._agent, self._completed, self._client_open = [], False, False

    def turn_complete(self) -> bool:
        self._client_open = False
        self._completed = True
        return self._ended()

    def _ended(self) -> bool:
        return agent_says_goodbye(self._agent) and client_is_done(self._client)
