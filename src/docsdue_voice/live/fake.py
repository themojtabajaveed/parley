"""FakeLiveSession for offline tests: replays scripted server messages, records sends.

`turns` is one list per receive() call. A list item may be an async callable (a "pause"):
it is awaited before the next message, so a test can gate the script on its own events.
When the script runs out, receive() blocks like an idle socket and `exhausted` is set.
"""

from __future__ import annotations

import asyncio
from collections import deque
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from google.genai import types


class FakeLiveSession:
    def __init__(self, turns: list[list] | None = None) -> None:
        self._turns = deque(turns or [])
        self.sent: list[tuple[str, dict]] = []
        self.exhausted = asyncio.Event()
        self.handle: str | None = None

    async def send_realtime_input(self, **kwargs) -> None:
        self.sent.append(("realtime_input", kwargs))

    async def send_tool_response(self, **kwargs) -> None:
        self.sent.append(("tool_response", kwargs))

    async def send_client_content(self, **kwargs) -> None:
        self.sent.append(("client_content", kwargs))

    async def receive(self) -> AsyncIterator[types.LiveServerMessage]:
        if not self._turns:
            self.exhausted.set()
            await asyncio.Event().wait()  # idle forever, until cancelled
        for item in self._turns.popleft():
            if callable(item):
                await item()
                continue
            await asyncio.sleep(0)
            yield item

    def sent_of(self, kind: str) -> list[dict]:
        return [kw for k, kw in self.sent if k == kind]


def fake_connect(sessions: list[FakeLiveSession]):
    """A connect_fn that yields successive fakes and records the resumption handle used."""
    remaining = deque(sessions)

    @asynccontextmanager
    async def _connect(settings, ctx, handle=None):
        _connect.handles.append(handle)
        if not remaining:
            raise ConnectionError("no more fake sessions")
        session = remaining.popleft()
        session.handle = handle
        yield session

    _connect.handles = []
    return _connect


# ---- message builders ------------------------------------------------------------------
def audio(pcm: bytes, mime: str = "audio/pcm;rate=24000") -> types.LiveServerMessage:
    part = types.Part(inline_data=types.Blob(data=pcm, mime_type=mime))
    return types.LiveServerMessage(
        server_content=types.LiveServerContent(model_turn=types.Content(role="model", parts=[part]))
    )


def transcript(role: str, text: str) -> types.LiveServerMessage:
    field = "input_transcription" if role == "user" else "output_transcription"
    return types.LiveServerMessage(
        server_content=types.LiveServerContent(**{field: types.Transcription(text=text)})
    )


def tool_call(*calls: tuple[str, str, dict]) -> types.LiveServerMessage:
    fcs = [types.FunctionCall(id=i, name=n, args=a) for i, n, a in calls]
    return types.LiveServerMessage(tool_call=types.LiveServerToolCall(function_calls=fcs))


def cancellation(*ids: str) -> types.LiveServerMessage:
    return types.LiveServerMessage(
        tool_call_cancellation=types.LiveServerToolCallCancellation(ids=list(ids))
    )


def interrupted() -> types.LiveServerMessage:
    return types.LiveServerMessage(server_content=types.LiveServerContent(interrupted=True))


def turn_complete() -> types.LiveServerMessage:
    return types.LiveServerMessage(server_content=types.LiveServerContent(turn_complete=True))


def resumption(handle: str) -> types.LiveServerMessage:
    return types.LiveServerMessage(
        session_resumption_update=types.LiveServerSessionResumptionUpdate(
            new_handle=handle, resumable=True
        )
    )


def go_away(time_left: str = "5s") -> types.LiveServerMessage:
    return types.LiveServerMessage(go_away=types.LiveServerGoAway(time_left=time_left))


def usage(audio_in: int, audio_out: int) -> types.LiveServerMessage:
    return types.LiveServerMessage(
        usage_metadata=types.UsageMetadata(
            prompt_tokens_details=[
                types.ModalityTokenCount(modality=types.MediaModality.AUDIO, token_count=audio_in)
            ],
            response_tokens_details=[
                types.ModalityTokenCount(modality=types.MediaModality.AUDIO, token_count=audio_out)
            ],
        )
    )
