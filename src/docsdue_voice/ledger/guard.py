"""ReadbackGuard: a confirmation counts only after a read-back and a clear yes.

Rules (PLAN A7 / ADDENDUM 7):
  1. action is PROPOSED and age <= ACTION_TTL_S;
  2. an agent transcript segment in [proposed_at - 5 s, now], OR the pending card was
     shown to the client >= 500 ms ago;
  3. after waiting CONFIRM_GRACE_MS, user text since proposed_at has an AFFIRM token and
     no NEGATE token, except a clear yes to recording followed by a filing-only restriction.
readback_overlap (share of read-back tokens heard in agent speech) is a metric only.
"""

from __future__ import annotations

import asyncio
import re
import time
from collections import deque
from collections.abc import Awaitable, Callable
from dataclasses import dataclass

from docsdue_voice.ledger import lexicon

TRANSCRIPT_WINDOW_S = 60.0
READBACK_LEAD_S = 5.0
CARD_MIN_SHOWN_S = 0.5

# The exception is deliberately a whole-utterance match, not removal of negation
# tokens. Filing is distinct from recording a promise; anything else stays refused.
_YES_WITH_FILING_RESTRICTION = re.compile(
    r"(?:yes|yeah|yep|okay|ok)"
    r"(?: (?:that s|that is) (?:right|correct))?"
    r"(?: (?:please )?record (?:it|that) as promised"
    r"(?: for (?:today|tomorrow|monday|tuesday|wednesday|thursday|friday|saturday|sunday))?)?"
    r"(?: but| and)? (?:please )?(?:don t|dont|do not) file"
    r" (?:it|that|anything|anything else|the documents?)"
    r"(?: yet| for now)?(?: though| please)?"
)
_CONDITIONAL_OR_UNCERTAIN = lexicon.compile_phrases([
    "if", "unless", "provided that", "as long as", "only after", "once you", "on condition",
    "subject to", "depends", "maybe", "perhaps", "probably", "i guess", "i think",
])  # fmt: skip


@dataclass(frozen=True)
class Segment:
    role: str  # "user" | "agent"
    text: str
    ts: float


@dataclass(frozen=True)
class GuardResult:
    ok: bool
    reason: str | None
    overlap: float | None


class ReadbackGuard:
    def __init__(
        self,
        *,
        ttl_s: float,
        grace_ms: int,
        clock: Callable[[], float] = time.time,
        sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
    ) -> None:
        self.ttl_s = ttl_s
        self.grace_s = grace_ms / 1000.0
        self.clock = clock
        self.sleep = sleep
        self._segments: deque[Segment] = deque()
        self._card_shown: dict[str, float] = {}

    def observe(self, role: str, text: str, ts: float | None = None) -> None:
        if role not in ("user", "agent") or not text:
            return
        ts = self.clock() if ts is None else ts
        self._segments.append(Segment(role, text, ts))
        cutoff = ts - TRANSCRIPT_WINDOW_S
        while self._segments and self._segments[0].ts < cutoff:
            self._segments.popleft()

    def mark_card_shown(self, action_id: str, ts: float | None = None) -> None:
        self._card_shown[action_id] = self.clock() if ts is None else ts

    def _text(
        self, role: str, since: float, until: float, *, strict: bool = False
    ) -> tuple[str, str]:
        parts = [
            s.text
            for s in self._segments
            if s.role == role and (since < s.ts if strict else since <= s.ts) and s.ts <= until
        ]
        # Streaming transcripts arrive as fragments; test both joins so "kar"+" do" and
        # "haan"+"ji" are both caught. Negation is checked on both too (negation wins).
        return "".join(parts), " ".join(parts)

    def overlap(self, readback: str, since: float, until: float) -> float | None:
        want = set(lexicon.tokens(readback))
        if not want:
            return None
        heard: set[str] = set()
        for joined in self._text("agent", since, until):
            heard |= set(lexicon.tokens(joined))
        return len(want & heard) / len(want)

    async def check(self, action, now: float | None = None) -> GuardResult:
        now = self.clock() if now is None else now
        if action.status != "PROPOSED":
            return GuardResult(False, f"action is {action.status}", None)
        if now - action.proposed_at > self.ttl_s:
            return GuardResult(False, "expired", None)

        rb_since = action.proposed_at - READBACK_LEAD_S
        agent_said = any(s.role == "agent" and rb_since <= s.ts <= now for s in self._segments)
        shown_at = self._card_shown.get(action.id)
        card_ok = shown_at is not None and now - shown_at >= CARD_MIN_SHOWN_S
        if not (agent_said or card_ok):
            return GuardResult(False, "no read-back yet", None)

        if self.grace_s > 0:
            await self.sleep(self.grace_s)
        until = max(now, self.clock())
        # Strictly after the proposal: a yes in the same breath as the request never counts.
        user_texts = self._text("user", action.proposed_at, until, strict=True)
        overlap = self.overlap(action.readback, rb_since, until)
        negated = [t for t in user_texts if lexicon.has_negate(t)]
        if negated and not (
            action.kind == "record_promise"
            and all(_YES_WITH_FILING_RESTRICTION.fullmatch(lexicon.normalize(t)) for t in negated)
        ):
            return GuardResult(False, "client said no or wait", overlap)
        if action.kind == "record_promise" and any(
            lexicon.has_phrase(t, _CONDITIONAL_OR_UNCERTAIN) for t in user_texts
        ):
            return GuardResult(False, "no clear yes from the client", overlap)
        if not any(lexicon.has_affirm(t) for t in user_texts):
            return GuardResult(False, "no clear yes from the client", overlap)
        return GuardResult(True, None, overlap)
