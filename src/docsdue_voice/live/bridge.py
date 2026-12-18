"""LiveBridge: browser <-> relay <-> Gemini Live, with flush, latency stamps and resumption.

_uplink   inbound AudioIn -> send_realtime_input (buffers up to 2 s while reconnecting)
_downlink model audio -> sink; transcripts -> sink + guard; interrupted -> flush;
          tool_call -> router tasks -> send_tool_response; cancellation -> cancel, send nothing;
          resumption handle -> stored; go_away -> reconnect with the latest handle.
"""

from __future__ import annotations

import asyncio
import logging
import time
from collections import deque
from collections.abc import Awaitable, Callable
from typing import Protocol

from google.genai import types

from docsdue_voice.config import Settings
from docsdue_voice.live import protocol
from docsdue_voice.live.connect import AUDIO_IN_MIME, connect
from docsdue_voice.live.latency import rms_int16
from docsdue_voice.live.protocol import AudioIn, Stop
from docsdue_voice.tools.router import ToolRouter

log = logging.getLogger("docsdue_voice.bridge")

RETRY_DELAYS = (0.5, 1.0, 2.0)
UPLINK_BUFFER_BYTES = 2 * 16000 * 2  # 2 s of 16 kHz PCM16 mono
MAX_EMPTY_RECEIVES = 3


class Sink(Protocol):
    async def audio(self, pcm: bytes) -> None: ...

    async def event(self, kind: str, **fields) -> None: ...

    def flush_audio(self) -> int: ...


class WsSink:
    """Outgoing queue to one browser socket. flush_audio() drops audio not yet written."""

    def __init__(self, ws) -> None:
        self.ws = ws
        self._q: deque[tuple[str, bytes | str]] = deque()
        self._wake = asyncio.Event()

    async def audio(self, pcm: bytes) -> None:
        self._q.append(("b", protocol.encode_audio_out(pcm)))
        self._wake.set()

    async def event(self, kind: str, **fields) -> None:
        self._q.append(("t", protocol.event(kind, **fields)))
        self._wake.set()

    def flush_audio(self) -> int:
        kept = deque(x for x in self._q if x[0] != "b")
        dropped = len(self._q) - len(kept)
        self._q = kept
        return dropped

    async def drain(self, timeout: float = 0.5) -> None:
        """Give the writer a moment to send what is queued (used on shutdown)."""
        loop = asyncio.get_running_loop()
        deadline = loop.time() + timeout
        while self._q and loop.time() < deadline:
            await asyncio.sleep(0.01)

    async def run(self) -> None:
        while True:
            await self._wake.wait()
            self._wake.clear()
            while self._q:
                kind, payload = self._q.popleft()
                if kind == "b":
                    await self.ws.send_bytes(payload)
                else:
                    await self.ws.send_text(payload)


class LiveBridge:
    def __init__(
        self,
        settings: Settings,
        router: ToolRouter,
        sink: Sink,
        connect_fn=connect,
        clock: Callable[[], float] = time.monotonic,
        sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
    ) -> None:
        self.settings = settings
        self.router = router
        self.sink = sink
        self.connect_fn = connect_fn
        self.clock = clock
        self.sleep = sleep
        self.metrics = router.metrics
        self.guard = router.guard

        self.handle: str | None = None
        self._session = None
        self._closed = False
        self._buffer: deque[bytes] = deque()
        self._buffered = 0
        self._tools: dict[str, asyncio.Task] = {}
        self._anon = 0
        self._last_voiced_ts: float | None = None
        self._voiced_since_turn = False
        self._turn_open = False
        self._dropping = False
        self._session_task: asyncio.Task | None = None
        self._uplink_task: asyncio.Task | None = None

    # ---- lifecycle -------------------------------------------------------------------
    async def run(self, inbound: asyncio.Queue) -> None:
        try:
            async with asyncio.TaskGroup() as tg:
                self._session_task = tg.create_task(self._session_loop())
                self._uplink_task = tg.create_task(self._uplink(inbound))
        finally:
            self._closed = True
            for t in list(self._tools.values()):
                t.cancel()
            if self._tools:
                # wait, not gather: a cancelled caller must keep its own CancelledError
                # (gather would raise a tool task's bare one instead; see app.reap).
                await asyncio.wait(list(self._tools.values()))

    # ---- uplink ----------------------------------------------------------------------
    def _buffer_pcm(self, pcm: bytes) -> None:
        self._buffer.append(pcm)
        self._buffered += len(pcm)
        while self._buffered > UPLINK_BUFFER_BYTES:
            self._buffered -= len(self._buffer.popleft())

    async def _push_audio(self, session, pcm: bytes) -> None:
        await session.send_realtime_input(audio=types.Blob(data=pcm, mime_type=AUDIO_IN_MIME))

    async def _uplink(self, inbound: asyncio.Queue) -> None:
        try:
            while True:
                item = await inbound.get()
                if item is None or isinstance(item, Stop):
                    return
                if not isinstance(item, AudioIn):
                    continue
                if rms_int16(item.pcm) > self.settings.voiced_rms:
                    self._last_voiced_ts = self.clock()
                    self._voiced_since_turn = True
                session = self._session
                if session is None:
                    self._buffer_pcm(item.pcm)
                    continue
                try:
                    await self._push_audio(session, item.pcm)
                except Exception as e:  # connection dropping: keep it for the replay
                    log.warning("uplink send failed: %s", type(e).__name__)
                    self._buffer_pcm(item.pcm)
        finally:
            self._closed = True
            if self._session_task and not self._session_task.done():
                self._session_task.cancel()

    async def _replay(self, session) -> None:
        while self._buffer:
            pcm = self._buffer.popleft()
            self._buffered -= len(pcm)
            await self._push_audio(session, pcm)

    # ---- session + reconnect ---------------------------------------------------------
    async def _session_loop(self) -> None:
        failures = 0
        try:
            while not self._closed:
                try:
                    async with self.connect_fn(
                        self.settings, self.router.ctx, handle=self.handle
                    ) as session:
                        failures = 0
                        self._session = session
                        await self.sink.event("status", state="live")
                        await self._replay(session)
                        await self._downlink(session)
                except asyncio.CancelledError:
                    raise
                except Exception as e:  # type only: never risk logging secrets
                    log.warning("live session dropped: %s", type(e).__name__)
                finally:
                    self._session = None
                if self._closed:
                    return
                if failures >= len(RETRY_DELAYS):
                    await self.sink.event(
                        "error", code="live_unavailable", message="Could not reconnect."
                    )
                    return
                await self.sink.event("status", state="resuming")
                await self.sleep(RETRY_DELAYS[failures])
                failures += 1
        finally:
            self._closed = True
            if self._uplink_task and not self._uplink_task.done():
                self._uplink_task.cancel()

    # ---- downlink --------------------------------------------------------------------
    async def _downlink(self, session) -> None:
        empty = 0
        while not self._closed:
            got = 0
            async for msg in session.receive():
                got += 1
                if await self._on_message(session, msg) == "go_away":
                    return
            empty = 0 if got else empty + 1
            if empty >= MAX_EMPTY_RECEIVES:
                raise ConnectionError("live stream ended")

    async def _on_message(self, session, msg: types.LiveServerMessage) -> str | None:
        upd = msg.session_resumption_update
        if upd and upd.resumable and upd.new_handle:
            self.handle = upd.new_handle
        if msg.usage_metadata:
            self.metrics.record_usage(msg.usage_metadata)
        if msg.tool_call:
            for fc in msg.tool_call.function_calls or []:
                self._start_tool(session, fc)
        if msg.tool_call_cancellation:
            await self._cancel_tools(msg.tool_call_cancellation.ids or [])
        sc = msg.server_content
        if sc:
            await self._on_content(sc)
        if msg.go_away:
            return "go_away"
        return None

    async def _on_content(self, sc: types.LiveServerContent) -> None:
        if sc.interrupted:
            dropped = self.sink.flush_audio()
            self._dropping = True
            self._turn_open = False
            self.metrics.interruptions += 1
            await self.sink.event("interrupted", dropped_chunks=dropped)
        if sc.input_transcription and sc.input_transcription.text:
            text = sc.input_transcription.text
            self._dropping = False  # the user is speaking: what follows is a new reply
            self.guard.observe("user", text)
            await self.sink.event("transcript", role="user", text=text)
        if sc.model_turn:
            for part in sc.model_turn.parts or []:
                blob = part.inline_data
                if not blob or not blob.data or not (blob.mime_type or "").startswith("audio/"):
                    continue
                if self._dropping:
                    continue
                if not self._turn_open:
                    self._turn_open = True
                    latency_ms = None
                    if self._voiced_since_turn and self._last_voiced_ts is not None:
                        latency_ms = round((self.clock() - self._last_voiced_ts) * 1000, 1)
                    self._voiced_since_turn = False
                    self.metrics.record_turn(latency_ms)
                    await self.sink.event("turn", n=self.metrics.turns, latency_ms=latency_ms)
                await self.sink.audio(blob.data)
        if sc.output_transcription and sc.output_transcription.text:
            text = sc.output_transcription.text
            self.guard.observe("agent", text)
            await self.sink.event("transcript", role="agent", text=text)
        if sc.turn_complete:
            self._turn_open = False
            self._dropping = False
            await self.sink.event("turn", n=self.metrics.turns, complete=True)

    # ---- tools -----------------------------------------------------------------------
    def _start_tool(self, session, fc: types.FunctionCall) -> None:
        call_id = fc.id
        if not call_id:
            self._anon += 1
            call_id = f"anon-{self._anon}"
        task = asyncio.create_task(self._run_tool(session, fc.id, call_id, fc.name, fc.args))
        self._tools[call_id] = task

    async def _run_tool(self, session, wire_id, key, name, args) -> None:
        try:
            try:
                result = await self.router.dispatch(name, dict(args or {}), wire_id)
            except asyncio.CancelledError:
                raise
            except Exception as e:  # router already converts; this is the last net
                result = {"status": "error", "reason": type(e).__name__}
            response = types.FunctionResponse(id=wire_id, name=name, response=result)
            try:
                await session.send_tool_response(function_responses=[response])
            except Exception as e:
                log.warning("tool response failed: %s", type(e).__name__)
        finally:
            self._tools.pop(key, None)

    async def _cancel_tools(self, ids: list[str]) -> None:
        for call_id in ids:
            task = self._tools.pop(call_id, None)
            if task is not None:
                task.cancel()  # its response is never sent
            self.metrics.tool_cancellations += 1
            log.info("tool call cancelled by server: %s", call_id)
            await self.sink.event("tool", phase="cancelled", call_id=call_id)
