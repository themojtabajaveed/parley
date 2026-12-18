"""ChirpSink: the LiveBridge Sink for one CHIRP socket (Cekura).

Live audio (24 kHz) is resampled to 16 kHz and cut into 640-byte binary frames. Bridge
events are translated, never forwarded: Cekura would answer the bridge's own JSON types
with INVALID_MESSAGE.

  first audio of a turn       -> speech.started {utterance_id} (fresh uuid4, kept for the turn)
  turn complete               -> audio tail, then speech.completed with the same id
  interrupted                 -> queued audio dropped, speech.completed for the open utterance
  error live_unavailable or protocol -> session.error INTERNAL_ERROR, then close 1011
  transcript                  -> the log at INFO with the session id (Cekura returns nothing)
  everything else (status, turn start, tool, ledger, checklist) -> dropped

End of call (live/closing.py): when a completed agent turn is a goodbye and the client's last
turn was a goodbye or "nothing else", the turn's audio and speech.completed are written, then
the socket is closed with 1000 and on_farewell runs (the route ends the Live session there).
After that decision, audio and events from the bridge are ignored.
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
import uuid
from collections import deque
from collections.abc import Callable

from docsdue_voice.chirp import protocol
from docsdue_voice.chirp.audio import Reframer, Resampler24to16
from docsdue_voice.live.closing import FarewellTracker

log = logging.getLogger("docsdue_voice.chirp")

FATAL_BRIDGE_ERRORS = frozenset({"live_unavailable", "protocol"})


class ChirpSink:
    def __init__(self, ws, session_id: str) -> None:
        self.ws = ws
        self.session_id = session_id
        self.utterance_id: str | None = None
        self.close_code: int | None = None  # set once we have decided to close
        self.farewell = False  # the call ended with a goodbye (close 1000)
        self.on_farewell: Callable[[], None] | None = None  # runs once the 1000 close is sent
        self.frames_out = 0
        self.bytes_out = 0
        self._q: deque[tuple[str, bytes | str | int]] = deque()
        self._wake = asyncio.Event()
        self._idle = asyncio.Event()
        self._idle.set()
        self._resampler = Resampler24to16()
        self._reframer = Reframer()
        self._farewell = FarewellTracker()

    # ---- queueing --------------------------------------------------------------------
    def _put(self, kind: str, payload: bytes | str | int) -> None:
        self._q.append((kind, payload))
        self._idle.clear()
        self._wake.set()

    def _frames(self, frames: list[bytes]) -> None:
        for f in frames:
            self._put("b", f)

    def _text(self, kind: str, **data) -> None:
        self._put("t", protocol.event(kind, **data))

    def _end_utterance(self) -> None:
        if self.utterance_id is not None:
            self._text(protocol.SPEECH_COMPLETED, utterance_id=self.utterance_id)
            self.utterance_id = None

    # ---- Sink protocol ---------------------------------------------------------------
    async def audio(self, pcm: bytes) -> None:
        if self.close_code is not None:
            return
        if self.utterance_id is None:
            self._farewell.agent_audio()
            self.utterance_id = str(uuid.uuid4())
            self._text(protocol.SPEECH_STARTED, utterance_id=self.utterance_id)
        self._frames(self._reframer.push(self._resampler.process(pcm)))

    async def event(self, kind: str, **fields) -> None:
        if self.close_code is not None:
            return
        if kind == "transcript":
            role, text = fields.get("role"), fields.get("text") or ""
            log.info("chirp %s %s: %s", self.session_id, role, text)
            if role == "user":
                self._farewell.client(text)
            elif role == "agent" and self._farewell.agent(text):
                self._say_goodbye()  # a late transcript of a turn already fully queued
        elif kind == "turn" and fields.get("complete"):
            self._frames(self._reframer.push(self._resampler.flush()))
            tail = self._reframer.flush()
            if tail:
                self._put("b", tail)
            self._end_utterance()
            if self._farewell.turn_complete():
                self._say_goodbye()
        elif kind == "interrupted":
            self._farewell.interrupted()
            self._end_utterance()  # the bridge has already called flush_audio()
        elif kind == "error":
            if fields.get("code") in FATAL_BRIDGE_ERRORS:
                self.fail("The voice agent is unavailable.")
            else:
                log.warning("chirp %s bridge error %s", self.session_id, fields.get("code"))

    def flush_audio(self) -> int:
        kept = deque(x for x in self._q if x[0] != "b")
        dropped = len(self._q) - len(kept)
        self._q = kept
        self._resampler.reset()
        self._reframer.reset()
        return dropped

    # ---- end of call -----------------------------------------------------------------
    def _say_goodbye(self) -> None:
        """Close 1000 after everything queued (the goodbye's audio) has been written."""
        if self.close_code is not None:
            return
        self._end_utterance()
        log.info("chirp %s farewell: closing 1000", self.session_id)
        self.farewell = True
        self.close_code = protocol.NORMAL_CLOSE
        self._put("close", protocol.NORMAL_CLOSE)

    # ---- errors ----------------------------------------------------------------------
    def client_error(self, code: str, message: str) -> None:
        """A recoverable CHIRP error: tell Cekura, keep the connection."""
        self._text(protocol.SESSION_ERROR, code=code, message=message)

    def fail(self, message: str) -> None:
        """INTERNAL_ERROR, then close 1011. Queued audio is dropped; nothing follows."""
        if self.close_code is not None:
            return
        self.flush_audio()
        self._end_utterance()
        self._text(protocol.SESSION_ERROR, code=protocol.INTERNAL_ERROR, message=message)
        self.close_code = protocol.INTERNAL_CLOSE
        self._put("close", protocol.INTERNAL_CLOSE)

    # ---- writer ----------------------------------------------------------------------
    async def drain(self, timeout: float = 0.5) -> None:
        """Give the writer a moment to write what is queued (used on shutdown)."""
        with contextlib.suppress(TimeoutError):
            await asyncio.wait_for(self._idle.wait(), timeout)

    async def run(self) -> None:
        try:
            while True:
                await self._wake.wait()
                self._wake.clear()
                while self._q:
                    kind, payload = self._q.popleft()
                    if kind == "b":
                        await self.ws.send_bytes(payload)
                        self.frames_out += 1
                        self.bytes_out += len(payload)
                    elif kind == "t":
                        await self.ws.send_text(payload)
                    else:
                        await self.ws.close(code=payload)
                        self._q.clear()
                        if self.farewell and self.on_farewell is not None:
                            self.on_farewell()
                        return
                self._idle.set()
        except asyncio.CancelledError:
            raise
        except Exception as e:  # the peer went away; the route's reader ends the bridge
            log.info("chirp %s writer stopped: %s", self.session_id, type(e).__name__)
        finally:
            self._idle.set()
